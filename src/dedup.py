"""Incident clustering (same attack reported by several stories) and cross-day memory.

Two stories describe the SAME incident when any of these holds:
* their links canonicalise to the same URL (mirrors, tracking parameters, AMP pages)
* their titles are near-identical (Jaccard >= dedup.title_similarity)
* they share >= 2 distinctive tokens (victim / product / group names) plus some
  title overlap, or 1 distinctive token + a common attack category + more overlap.

Generic words (country names, "hospital", "ransomware", ...) are not distinctive,
so two different ransomware attacks on two hospitals are NOT merged.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from src.textutil import canonical_url, jaccard, rare_tokens, short_hash, title_set


@dataclass
class Item:
    """A relevant story after classification and article retrieval."""
    story: Any
    article: Any
    categories: list[str]
    titles: list[str] = field(default_factory=list)

    @property
    def link(self) -> str:
        return self.story.url or self.story.hn_url

    @property
    def canon(self) -> str:
        return canonical_url(self.link)

    @property
    def tokens(self) -> frozenset[str]:
        out: frozenset[str] = frozenset()
        for t in self.titles:
            out |= title_set(t)
        return out

    @property
    def rare(self) -> frozenset[str]:
        out: frozenset[str] = frozenset()
        for t in self.titles + [url_slug(self.link)]:
            out |= rare_tokens(t)
        return out

    @property
    def acronyms(self) -> frozenset[str]:
        return acronyms_of(self.titles + [url_slug(self.link)], self.titles)


COMMON_ACRONYMS = {"ai", "us", "uk", "eu", "un", "ceo", "cto", "ciso", "vpn", "api", "it", "iot", "ot", "pc", "os", "cve", "rce",
                   "apt", "ddos", "fbi", "cisa", "nsa", "ncsc", "doj", "sec", "ftc", "gdpr", "hn", "usb", "dns", "ssh", "sql",
                   "xss", "mfa", "sso", "saas", "llm", "gpu", "cpu", "nhs", "ics", "scada", "ransomware", "new"}


def url_slug(url: str | None) -> str:
    """Words from the article URL path (slugs often name the victim when the headline does not)."""
    from urllib.parse import urlsplit
    try:
        path = urlsplit(url or "").path
    except ValueError:
        return ""
    words = re.split(r"[/\-_.]+", path)
    return " ".join(w for w in words if w.isalpha() and len(w) > 1)


def acronyms_of(texts: list[str], titles: list[str]) -> frozenset[str]:
    """Distinctive ALL-CAPS names (e.g. DWP, NHS trust codes) written in a headline, also found via slugs."""
    caps = {m.lower() for t in titles for m in re.findall(r"\b[A-Z][A-Z0-9]{2,6}\b", t)}
    words = {w for t in texts for w in rare_tokens(t)}
    return frozenset(w for w in words if w in caps and w not in COMMON_ACRONYMS) | frozenset(
        w for w in caps if w not in COMMON_ACRONYMS)


def same_incident(a_canon: set[str], a_tok: frozenset, a_rare: frozenset, a_cats: set[str],
                  b_canon: set[str], b_tok: frozenset, b_rare: frozenset, b_cats: set[str], sim: float,
                  a_acr: frozenset = frozenset(), b_acr: frozenset = frozenset()) -> bool:
    if a_canon & b_canon:
        return True
    # A distinctive acronym (e.g. "DWP") named by one story and present in the other's headline/URL
    if ((a_acr & b_rare) or (b_acr & a_rare)) and (a_cats & b_cats):
        return True
    j = jaccard(a_tok, b_tok)
    if j >= sim:
        return True
    shared = a_rare & b_rare
    if len(shared) >= 2 and j >= 0.15:
        return True
    return bool(len(shared) == 1 and (a_cats & b_cats) and j >= 0.25)


def cluster(items: list[Item], sim: float) -> list[list[Item]]:
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = items[i], items[j]
            if same_incident({a.canon}, a.tokens, a.rare, set(a.categories),
                             {b.canon}, b.tokens, b.rare, set(b.categories), sim, a.acronyms, b.acronyms):
                parent[find(i)] = find(j)
    groups: dict[int, list[Item]] = {}
    for i, it in enumerate(items):
        groups.setdefault(find(i), []).append(it)
    return list(groups.values())


def fingerprint(primary_title: str, categories: list[str]) -> str:
    toks = sorted(rare_tokens(primary_title)) or sorted(title_set(primary_title))
    return short_hash("|".join(toks[:6]) + "#" + (categories[0] if categories else ""), 12)


class History:
    """data/incidents.json — every incident ever reported, for cross-day deduplication."""

    def __init__(self, path: Path):
        self.path = path
        self.incidents: dict[str, dict] = {}
        self.stories: dict[str, str] = {}        # HN story id -> incident id
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            self.incidents = data.get("incidents", {})
            self.stories = data.get("stories", {})

    def match(self, canon: set[str], tok: frozenset, rare: frozenset, cats: set[str], since: datetime,
              sim: float, acr: frozenset = frozenset(), exclude: set[str] | None = None) -> dict | None:
        for inc in self.incidents.values():
            if exclude and inc["id"] in exclude:
                continue
            last = datetime.fromisoformat(inc["last_reported"])
            if last < since:
                continue
            inc_rare = frozenset().union(*(rare_tokens(x) for x in inc["titles"] + [url_slug(u) for u in inc["urls"]]))
            inc_acr = acronyms_of(inc["titles"], inc["titles"])
            for t in inc["titles"]:
                if same_incident(canon, tok, rare, cats, set(inc["urls"]), title_set(t), inc_rare,
                                 set(inc["categories"]), sim, acr, inc_acr):
                    return inc
        return None

    def record(self, inc_id: str, fp: str, title: str, titles: list[str], urls: list[str], cats: list[str],
               story_ids: list[str], report_date: str, now: datetime, is_update: bool) -> None:
        cur = self.incidents.get(inc_id)
        if cur is None:
            cur = {"id": inc_id, "fingerprint": fp, "title": title, "titles": [], "urls": [], "categories": [],
                   "first_reported": now.isoformat(), "report_dates": [], "story_ids": [], "updates": 0}
            self.incidents[inc_id] = cur
        for key, vals in (("titles", titles), ("urls", urls), ("categories", cats), ("story_ids", story_ids)):
            for v in vals:
                if v and v not in cur[key]:
                    cur[key].append(v)
        cur["titles"] = cur["titles"][-12:]
        if report_date not in cur["report_dates"]:
            cur["report_dates"].append(report_date)
        cur["last_reported"] = now.isoformat()
        cur["updates"] += 1 if is_update else 0
        for sid in story_ids:
            self.stories[sid] = inc_id

    def prune(self, keep_days: int, now: datetime) -> None:
        cutoff = now - timedelta(days=keep_days * 4)   # keep a long tail for identifiers, compact after that
        for k in [k for k, v in self.incidents.items() if datetime.fromisoformat(v["last_reported"]) < cutoff]:
            for sid in self.incidents[k]["story_ids"]:
                self.stories.pop(sid, None)
            del self.incidents[k]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"incidents": dict(sorted(self.incidents.items())),
                                   "stories": dict(sorted(self.stories.items()))}, indent=1, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        tmp.replace(self.path)
