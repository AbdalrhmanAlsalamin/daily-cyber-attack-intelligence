"""Attack title + summary generation.

Two strategies, both restricted to what the sources actually say:

* extractive (default, no API key): the publisher's own description plus the most
  informative sentence(s) from the article (what happened / how / impact).
* llm (optional, ANTHROPIC_API_KEY): Claude rewrites the facts from the supplied
  article text only, and also acts as a second filter ("is this an actual attack?").
  Any API error falls back to the extractive summary.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass

from src.classify import EVIDENCE, status_of
from src.textutil import clean_title, jaccard, rare_tokens, sentences, title_set, truncate

log = logging.getLogger("cdi.summary")

MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
DAYS = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday"
DATE_RE = re.compile(
    rf"\b(?:(?:on|since|between|from|in|during|by|until|starting|beginning)\s+(?:early\s+|mid-?|late\s+)?(?:(?:{DAYS})(?:,?\s+(?:{MONTHS})\s+\d{{1,2}})?|(?:{MONTHS})(?:\s+\d{{1,2}}(?:st|nd|rd|th)?)?(?:,?\s+\d{{4}})?|\d{{1,2}}\s+(?:{MONTHS})(?:\s+\d{{4}})?)"
    rf"|(?:earlier|late|last|this|over the)\s+(?:this\s+)?(?:week|weekend|month|year)|(?:last|this past)\s+(?:{DAYS}|weekend|night)|(?:{DAYS})\s+(?:morning|night|evening))\b")
IMPACT_RE = re.compile(r"\b(?:\d[\d,.]*\s*(?:million|billion|thousand|tb|gb)|records|customers|patients|users|employees|accounts|"
                       r"systems|servers|outage|offline|encrypted|ransom|\$\s?\d|shut down|disrupt\w*|exfiltrat\w*|stolen|leaked)\b", re.I)
METHOD_RE = re.compile(r"\b(?:via|through|using|by exploiting|exploit\w*|phishing|compromised|credentials|vulnerability|flaw|"
                       r"malicious|abus\w+|impersonat\w+|social engineering|backdoor|malware|token|misconfigur\w+)\b", re.I)
JUNK_RE = re.compile(r"(?:subscribe|newsletter|cookie|sign up|advertis|click here|read more|related:|all rights reserved|©|"
                     r"follow us|share this|log in|javascript|your browser|podcast|webinar|sponsored)", re.I)
DEV_RE = re.compile(r"\b(?:confirm(?:s|ed)|arrest(?:s|ed)?|charg(?:es|ed)|indict(?:ed|ment)|sentenc(?:ed|e)|extradit\w+|lawsuit|sue[sd]?|"
                    r"class action|fine[sd]?|settle(?:s|d|ment)|paid (?:the )?ransom|ransom paid|restor(?:es|ed)|recover(?:s|ed)|"
                    r"(?:rises|grows|climbs|jumps) to|now says|more than previously|new details|update[sd]?|leak(?:s|ed) (?:the )?(?:stolen )?data|"
                    r"publish(?:es|ed) (?:stolen )?data|takedown|seized|dismantled)\b", re.I)


@dataclass
class Summary:
    title: str
    text: str
    status: str
    incident_date: str | None
    method: str
    is_attack: bool = True


def incident_date_phrase(text: str) -> str | None:
    for s in sentences(text)[:80]:
        if not EVIDENCE.search(s):
            continue
        m = DATE_RE.search(s)
        if m:
            return m.group(0).strip()
    return None


BACKGROUND_RE = re.compile(r"\b(?:notable cases|other (?:incidents|attacks|breaches|companies)|previous(?:ly)?|in the past|last year|"
                           r"such as|similar (?:attacks|incidents)|include[sd]?|including|recent years|historically|in 20[01]\d)\b", re.I)


def _score(s: str, idx: int, key_tokens: frozenset[str]) -> float:
    if JUNK_RE.search(s) or len(s) < 50 or len(s) > 400 or s.endswith("?"):
        return -1
    if key_tokens and not (key_tokens & rare_tokens(s)):
        return -1          # sentence is not about this incident
    if BACKGROUND_RE.search(s):
        return -1
    score = 2 * len(EVIDENCE.findall(s)) + 1.5 * len(IMPACT_RE.findall(s)) + len(METHOD_RE.findall(s))
    score += len(key_tokens & rare_tokens(s))
    score += max(0, 3 - idx * 0.5)
    return score


def _fits(parts: list[str], extra: str, max_chars: int) -> bool:
    return len(" ".join(parts + [extra])) <= max_chars


def extractive(title: str, description: str, text: str, max_chars: int = 700) -> str:
    """Whole sentences only: the lede (publisher's opening) + the best sentence on method/impact."""
    key = rare_tokens(title)
    parts: list[str] = []
    desc = (description or "").strip()
    if len(desc) >= 60 and jaccard(title_set(desc), title_set(title)) < 0.8 and not JUNK_RE.search(desc):
        for sent in sentences(desc)[:2]:
            if not sent.endswith((".", "!", "?", '"', "”", ")")):
                continue   # cut-off fragment

            if parts and not _fits(parts, sent, max_chars):
                break
            parts.append(sent)
    sents = sentences(text or "")[:60]
    scored = sorted(((_score(s, i, key), i, s) for i, s in enumerate(sents)), reverse=True)
    chosen: list[tuple[int, str]] = []
    for sc, i, s in scored:
        if sc < 3 or len(chosen) >= (0 if len(parts) >= 2 else 1 if parts else 2):
            break
        if s[:1] in "\"“'‘" or not s.endswith((".", "!", '"', "”")):
            continue   # skip quotations and sentence fragments
        if any(s in p or p in s or jaccard(title_set(s), title_set(p)) > 0.6 for p in parts + [c for _, c in chosen]):
            continue   # already said (e.g. the sentence is part of the lede)
        if not _fits(parts + [c for _, c in chosen], s, max_chars):
            continue
        chosen.append((i, s))
    parts += [s for _, s in sorted(chosen)]
    out = " ".join(parts)
    return out if len(out) <= max_chars else truncate(out, max_chars)


def _llm(title: str, sources_text: str, conf: dict) -> dict | None:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return None
    import requests

    system = (
        "You write entries for a daily cyber-attack intelligence report. Use ONLY facts stated in the supplied source text. "
        "Never add details, numbers, names, dates or attributions that are not in the text. Distinguish confirmed facts "
        "(confirmed by the victim, authorities or the investigating firm) from claims (attacker claims, unverified reports) "
        "by wording such as 'claims' or 'reportedly'. Respond with a single JSON object only."
    )
    user = (
        f"Headline: {title}\n\nSource text:\n{sources_text[:14000]}\n\n"
        "Return JSON with keys:\n"
        '  "is_cyberattack": true only if the text reports an actual cyberattack or security incident (not a tutorial, product, '
        "opinion, or a vulnerability disclosure without evidence of exploitation/attack),\n"
        '  "attack_title": at most 14 words naming the target and attack type when stated,\n'
        '  "summary": at most 80 words: what happened, how it happened (if stated), known impact (if stated),\n'
        '  "status": one of "Confirmed", "Claimed / unverified", "Reported",\n'
        '  "incident_date": when the attack happened as stated in the text (e.g. "November 26" or "last week"), or null if not stated.'
    )
    try:
        resp = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": conf.get("llm_model", "claude-sonnet-5-5"), "max_tokens": 600, "system": system,
                  "messages": [{"role": "user", "content": user}]},
            timeout=90,
        )
        resp.raise_for_status()
        text = "".join(b.get("text", "") for b in resp.json().get("content", []) if b.get("type") == "text")
        m = re.search(r"\{.*\}", text, re.S)
        data = json.loads(m.group(0)) if m else None
        if not isinstance(data, dict) or "summary" not in data:
            raise ValueError("unexpected response")
        return data
    except Exception as exc:  # never fail the run because of the optional LLM
        log.warning("LLM summary failed (%s); using extractive summary", type(exc).__name__)
        return None


def summarize(primary_title: str, description: str, text: str, other_text: str, conf: dict) -> Summary:
    mode = conf.get("mode", "auto")
    max_chars = int(conf.get("max_chars", 700))
    use_llm = mode == "llm" or (mode == "auto" and os.environ.get("ANTHROPIC_API_KEY"))
    title = clean_title(primary_title)
    if use_llm:
        data = _llm(title, f"{description}\n{text}\n{other_text}", conf)
        if data:
            status = data.get("status") if data.get("status") in ("Confirmed", "Claimed / unverified", "Reported") else status_of(title, text)
            return Summary(title=clean_title(data.get("attack_title") or title), text=truncate(str(data["summary"]), max_chars),
                           status=status, incident_date=data.get("incident_date") or None, method="llm",
                           is_attack=bool(data.get("is_cyberattack", True)))
    body = extractive(title, description, text, max_chars)
    if not body:
        body = "Only the headline is available: the linked article could not be retrieved, so no further details are reported."
    return Summary(title=title, text=body, status=status_of(title, f"{description} {text}"),
                   incident_date=incident_date_phrase(f"{description} {text}"), method="extractive")
