"""The Hacker News (https://thehackernews.com) collector.

Primary: the site's Blogger Atom feed, which supports a publication-date range,
pagination and returns the full article text and labels:
    https://thehackernews.com/feeds/posts/default?published-min=...&published-max=...&max-results=...
Fallback: the public RSS feed (https://feeds.feedburner.com/TheHackersNews), filtered by date.
If an entry carries only a short teaser, the article page itself is fetched.
"""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from src import article as article_mod
from src.http_client import HttpClient, HttpError
from src.textutil import canonical_url, short_hash, strip_html

log = logging.getLogger("cdi.thn")
ATOM = "{http://www.w3.org/2005/Atom}"
OS = "{http://a9.com/-/spec/opensearchrss/1.0/}"


@dataclass
class Post:
    """One The Hacker News article (attribute names shared with the rest of the pipeline)."""
    id: str
    title: str
    url: str
    created_at: datetime
    labels: list[str] = field(default_factory=list)
    text: str = ""            # full article text (plain)
    lede: str = ""            # first paragraph(s): the publisher's own summary
    points: int = 0

    @property
    def hn_url(self) -> str:  # kept for compatibility: the article itself
        return self.url


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        from email.utils import parsedate_to_datetime
        try:
            return parsedate_to_datetime(s)
        except (TypeError, ValueError):
            return None


def _lede(html: str) -> str:
    import re
    paras = [strip_html(p) for p in re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", html or "")]
    paras = [p for p in paras if len(p) > 60]
    if not paras:
        # no <p> markup (Blogger often uses <br>/<div>): the first whole sentences of the text
        from src.textutil import sentences
        out = ""
        for sent in sentences(strip_html(html))[:3]:
            if len(out) + len(sent) > 600 and out:
                break
            out = f"{out} {sent}".strip()
        return out
    return paras[0]


def _strip_header(article_text: str, teaser: str, labels: list[str] | None = None) -> str:
    """Drop the byline / date / labels line in front of the article body.

    The Hacker News pages start with "<Author>  Nov 30, 2026  Label / Label", where the labels are
    the same as the feed's categories."""
    import re
    probe = re.sub(r"\s+", " ", (teaser or "")).strip()[:40]
    text = re.sub(r"[ \t]+", " ", article_text).strip()
    if len(probe) >= 20:
        i = text.find(probe)
        if 0 < i < 400:
            return text[i:]
    m = re.match(r"^.{0,80}?\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{1,2}, \d{4}\s*", text)
    if m:
        text = text[m.end():]
        for n in range(len(labels or []), 0, -1):          # "Network Security / Vulnerability"
            for combo in (" / ".join((labels or [])[:n]), " / ".join(sorted((labels or [])[:n]))):
                if combo and text.startswith(combo):
                    return text[len(combo):].lstrip()
        m2 = re.match(r"^(?:[A-Z][\w&.()-]*(?: [A-Z][\w&.()-]*)?(?: / |\s+(?=[A-Z][a-z]+ [a-z])))+", text)
        if m2 and " / " in m2.group(0):
            return text[m2.end():].lstrip()
    return text


def _whole_sentences(text: str, n: int) -> str:
    """First n complete sentences; a trailing cut-off fragment (feed teasers end mid-sentence) is dropped."""
    from src.textutil import sentences
    sents = sentences(text or "")
    if sents and not sents[-1].rstrip().endswith((".", "!", "?", '"', "”", ")")):
        sents = sents[:-1]
    return " ".join(sents[:n])


def _post(title: str, url: str, published: datetime, labels: list[str], html: str) -> Post:
    return Post(id=short_hash(canonical_url(url), 12), title=strip_html(title), url=url, created_at=published,
                labels=labels, text=strip_html(html), lede=_lede(html))


def _blogger(http: HttpClient, base: str, start: datetime, end: datetime, errors: list[str]) -> list[Post] | None:
    """Date-range query on the Blogger feed. Returns None if the feed is unusable."""
    posts: list[Post] = []
    per, idx = 150, 1
    fmt = lambda d: d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")  # noqa: E731
    while idx < 5000:
        try:
            resp = http.get(f"{base}/feeds/posts/default", params={
                "published-min": fmt(start - timedelta(hours=1)), "published-max": fmt(end + timedelta(hours=1)),
                "max-results": per, "start-index": idx, "orderby": "published"}, timeout=60)
            root = ET.fromstring(resp.text.lstrip("﻿"))
        except (HttpError, ET.ParseError) as exc:
            errors.append(f"The Hacker News Blogger feed: {exc}")
            return None
        entries = root.findall(f"{ATOM}entry")
        for e in entries:
            link = next((l.get("href") for l in e.findall(f"{ATOM}link") if l.get("rel") == "alternate"), None)
            pub = _parse_dt((e.findtext(f"{ATOM}published") or ""))
            if not link or not pub:
                continue
            html = e.findtext(f"{ATOM}content") or e.findtext(f"{ATOM}summary") or ""
            labels = [c.get("term", "") for c in e.findall(f"{ATOM}category") if c.get("term")]
            posts.append(_post(e.findtext(f"{ATOM}title") or "", link, pub, labels, html))
        if len(entries) < per:
            break
        idx += per
    return posts


def _rss(http: HttpClient, url: str, errors: list[str]) -> list[Post]:
    try:
        root = ET.fromstring(http.get(url, timeout=60).text.lstrip("﻿"))
    except (HttpError, ET.ParseError) as exc:
        errors.append(f"The Hacker News RSS feed: {exc}")
        return []
    posts = []
    for it in root.iter("item"):
        link = (it.findtext("link") or "").strip()
        pub = _parse_dt(it.findtext("pubDate"))
        if not link or not pub:
            continue
        html = it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or it.findtext("description") or ""
        labels = [c.text for c in it.findall("category") if c.text]
        posts.append(_post(it.findtext("title") or "", link, pub, labels, html))
    return posts


def collect(http: HttpClient, conf: dict, start: datetime, end: datetime) -> tuple[list[Post], list[str]]:
    base = conf.get("site", "https://thehackernews.com").rstrip("/")
    errors: list[str] = []
    posts = _blogger(http, base, start, end, errors) if conf.get("use_blogger_feed", True) else None
    source = "Blogger feed"
    rss_posts = _rss(http, conf.get("rss", "https://feeds.feedburner.com/TheHackersNews"), errors)
    if not posts:
        posts, source = rss_posts, "RSS feed"
    else:  # merge anything the RSS has that the Blogger feed missed
        have = {canonical_url(p.url) for p in posts}
        posts += [p for p in rss_posts if canonical_url(p.url) not in have]
    posts = [p for p in posts if start <= p.created_at < end]
    seen, unique = set(), []
    for p in sorted(posts, key=lambda p: p.created_at):
        c = canonical_url(p.url)
        if c not in seen:
            seen.add(c)
            unique.append(p)
    # Teaser-only entries: read the article page for the facts
    budget = int(conf.get("max_article_fetches", 60))
    for p in unique:
        if len(p.text) < 1200 and budget > 0:      # feed carries a teaser, not the article
            budget -= 1
            art = article_mod.fetch(http, p.url)
            if art.ok and len(art.text) > len(p.text):
                p.text = _strip_header(art.text, p.text, p.labels)
                p.lede = _whole_sentences(p.text, 2) or p.lede
                log.info("Read full article (%d chars): %s", len(art.text), p.url)
            else:
                log.info("Article page not readable (%s); using the feed teaser: %s", art.error or "short", p.url)
        p.lede = _whole_sentences(p.lede, 3)
    if not unique and errors:
        log.warning("No articles collected: %s", "; ".join(errors))
    log.info("The Hacker News: %d articles in period (via %s)", len(unique), source)
    return unique, errors
