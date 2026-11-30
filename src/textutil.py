"""Text helpers: HTML stripping, sentences, tokens, URL canonicalisation."""
from __future__ import annotations

import hashlib
import html as htmllib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id", "fbclid", "gclid",
            "ref", "ref_src", "source", "cmpid", "mc_cid", "mc_eid", "taid", "mkt_tok", "guccounter", "rss"}

# Generic words that never identify a specific victim / incident.
STOP = set("""
a an the of in on for to and or with by is are was were be been as at from new via after before its it this that these those
has have had says said say report reports reported over into out up down about than more most less least amid against
how why what who when where which while just now still also not no yes all any some many much one two three four five
first last latest week weeks month months year years day days today yesterday hours hour million billion thousands hundreds
us u.s uk eu china chinese russia russian iran iranian north korea korean israel israeli ukraine ukrainian india indian
global world worldwide international national federal state states government governments agency agencies company companies
firm firms customer customers user users people data information system systems network networks service services online
cyber cyberattack cyberattacks attack attacks attacked attacker attackers hack hacks hacked hacker hackers hacking breach
breaches breached leak leaks leaked leaking stolen steal steals theft compromise compromised compromises security secure
ransomware ransom malware botnet botnets phishing espionage spy spying apt campaign campaigns threat threats actor actors
group groups gang gangs criminal criminals exploit exploits exploited exploitation exploiting vulnerability vulnerabilities
flaw flaws bug bugs zero-day zero day 0-day zeroday rce remote code execution ddos denial credential credentials password
passwords account accounts takeover supply chain package packages malicious backdoor backdoored infostealer stealer trojan
spyware wiper worm loader incident incidents outage outages disrupted disruption disrupts claims claimed claim alleged allegedly
confirms confirmed confirm hit hits target targets targeted targeting victim victims impact impacted affects affected warns
warning critical infrastructure hospital hospitals health healthcare bank banks school schools university city county
millions records record personal sensitive internal employees employee major big large huge massive biggest
""".split())


def strip_html(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|aside|form)\b.*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = htmllib.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def tokens(text: str | None) -> list[str]:
    t = (text or "").lower().replace("’", "'")
    t = re.sub(r"'s\b", "", t)
    return [w for w in re.findall(r"[a-z0-9][a-z0-9\-\.]*[a-z0-9]|[a-z0-9]", t)]


def title_set(title: str | None) -> frozenset[str]:
    return frozenset(w for w in tokens(title) if w not in {"the", "a", "an", "of", "in", "on", "for", "to", "and", "or", "by", "with", "as", "at", "is", "are"})


def rare_tokens(title: str | None) -> frozenset[str]:
    """Tokens likely to name a specific victim, product, group or place-specific entity."""
    return frozenset(w for w in tokens(title) if w not in STOP and len(w) > 2 and not w.isdigit())


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])[\"”’)]?\s+(?=[A-Z0-9\"“(])", text)
    return [p.strip() for p in parts if p.strip()]


def host(url: str | None) -> str:
    try:
        h = (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def canonical_url(url: str | None) -> str:
    if not url:
        return ""
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return url
    h = (p.hostname or "").lower()
    h = h[4:] if h.startswith("www.") else h
    if h.startswith(("m.", "amp.")):
        h = h.split(".", 1)[1]
    path = re.sub(r"/+", "/", p.path or "/")
    path = re.sub(r"/amp/?$", "", path).rstrip("/") or "/"
    q = sorted((k, v) for k, v in parse_qsl(p.query) if k.lower() not in TRACKING)
    return urlunsplit(("https", h, path, urlencode(q), ""))


def clean_url(url: str | None) -> str | None:
    if not url:
        return url
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return url
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k.lower() not in TRACKING]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


def domain_matches(h: str, domains: list[str]) -> bool:
    return any(h == d or h.endswith("." + d) for d in domains)


def short_hash(s: str, n: int = 10) -> str:
    return hashlib.sha1(s.encode()).hexdigest()[:n]


def clean_title(title: str | None) -> str:
    t = strip_html(title)
    # drop trailing " | Site Name" / " - Site Name"
    t = re.sub(r"\s+[|\-–—]\s+[A-Z][\w .&']{2,40}$", "", t)
    return t.strip()


def truncate(s: str, n: int) -> str:
    s = (s or "").strip()
    if len(s) <= n:
        return s
    cut = s[: n - 1]
    dot = cut.rfind(". ")
    return (cut[: dot + 1] if dot > n * 0.6 else cut.rstrip() + "…")
