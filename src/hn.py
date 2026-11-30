"""Hacker News collection via the Algolia HN Search API (https://hn.algolia.com/api)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from src.http_client import HttpClient, HttpError
from src.textutil import strip_html

log = logging.getLogger("cdi.hn")


@dataclass
class Story:
    id: str
    title: str
    url: str | None
    created_at: datetime
    points: int = 0
    comments: int = 0
    author: str | None = None
    text: str = ""
    matched_queries: list[str] = field(default_factory=list)

    @property
    def hn_url(self) -> str:
        return f"https://news.ycombinator.com/item?id={self.id}"


def _hit_to_story(h: dict) -> Story | None:
    sid = str(h.get("objectID") or h.get("story_id") or "")
    title = h.get("title") or h.get("story_title") or ""
    ts = h.get("created_at_i")
    if not sid or not title or not ts:
        return None
    return Story(id=sid, title=title.strip(), url=h.get("url") or None,
                 created_at=datetime.fromtimestamp(ts, timezone.utc), points=int(h.get("points") or 0),
                 comments=int(h.get("num_comments") or 0), author=h.get("author"), text=strip_html(h.get("story_text")))


def _search(http: HttpClient, api: str, query: str, lo: int, hi: int, per_page: int, max_pages: int,
            errors: list[str]) -> tuple[list[dict], int]:
    """All hits for one query in [lo, hi). Returns (hits, nbHits reported by Algolia)."""
    hits: list[dict] = []
    page, pages, nb = 0, 1, 0
    while page < pages and page < max_pages:
        try:
            data = http.get_json(api, params={
                "query": query, "tags": "story", "hitsPerPage": per_page, "page": page,
                "numericFilters": f"created_at_i>={lo},created_at_i<{hi}",
            })
        except HttpError as exc:
            errors.append(f"Hacker News query '{query or '*'}' {datetime.fromtimestamp(lo, timezone.utc):%Y-%m-%d %H:%M}Z page {page}: {exc}")
            log.warning("HN query %r failed: %s", query, exc)
            break
        hits.extend(data.get("hits", []) or [])
        nb = int(data.get("nbHits", 0) or 0)
        pages = int(data.get("nbPages", 0) or 0)
        page += 1
    return hits, nb


def collect(http: HttpClient, conf: dict, start: datetime, end: datetime) -> tuple[list[Story], list[str]]:
    """Return every Hacker News story created in [start, end) that may report an attack.

    full_scan (default): download ALL stories in the period (empty query, time slices small
    enough for Algolia's 1,000-result pagination cap, split further when a slice is too busy),
    so nothing depends on keyword matching. Keyword queries are also run as a safety net.
    """
    api = conf.get("api", "https://hn.algolia.com/api/v1/search_by_date")
    lo, hi = int(start.timestamp()), int(end.timestamp())
    stories: dict[str, Story] = {}
    errors: list[str] = []

    def add(hits: list[dict], label: str) -> None:
        for h in hits:
            st = _hit_to_story(h)
            if st is None or not (lo <= h["created_at_i"] < hi):
                continue
            stories.setdefault(st.id, st).matched_queries.append(label)

    if conf.get("full_scan", True):
        slice_s = int(float(conf.get("slice_hours", 3)) * 3600)
        queue = [(a, min(a + slice_s, hi)) for a in range(lo, hi, slice_s)]
        while queue:
            a, b = queue.pop(0)
            hits, nb = _search(http, api, "", a, b, 1000, 1, errors)
            if nb > len(hits) and b - a > 600:          # too many for one request: split the slice
                mid = (a + b) // 2
                queue[:0] = [(a, mid), (mid, b)]
                continue
            add(hits, "*")
        log.info("Hacker News full scan: %d stories in period", len(stories))
    per_page = int(conf.get("hits_per_page", 100))
    max_pages = int(conf.get("max_pages_per_query", 10))
    for q in conf.get("queries", []):
        hits, _ = _search(http, api, q, lo, hi, per_page, max_pages, errors)
        add(hits, q)
    log.info("Hacker News: %d unique stories in window", len(stories))
    return sorted(stories.values(), key=lambda s: s.created_at), errors
