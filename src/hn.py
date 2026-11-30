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


def collect(http: HttpClient, conf: dict, start: datetime, end: datetime) -> tuple[list[Story], list[str]]:
    """Return all stories created in [start, end) matching any configured query.

    Uses search_by_date with a created_at_i numeric filter, paginating every query.
    """
    api = conf.get("api", "https://hn.algolia.com/api/v1/search_by_date")
    per_page = int(conf.get("hits_per_page", 100))
    max_pages = int(conf.get("max_pages_per_query", 10))
    lo, hi = int(start.timestamp()), int(end.timestamp())
    stories: dict[str, Story] = {}
    errors: list[str] = []
    for q in conf.get("queries", []):
        page, pages = 0, 1
        while page < pages and page < max_pages:
            try:
                data = http.get_json(api, params={
                    "query": q, "tags": "story", "hitsPerPage": per_page, "page": page,
                    "numericFilters": f"created_at_i>={lo},created_at_i<{hi}",
                })
            except HttpError as exc:
                errors.append(f"Hacker News query '{q}' page {page}: {exc}")
                log.warning("HN query %r failed: %s", q, exc)
                break
            for h in data.get("hits", []) or []:
                sid = str(h.get("objectID") or h.get("story_id") or "")
                title = h.get("title") or h.get("story_title") or ""
                if not sid or not title:
                    continue
                ts = h.get("created_at_i")
                created = datetime.fromtimestamp(ts, timezone.utc) if ts else None
                if created is None or not (lo <= ts < hi):
                    continue
                st = stories.get(sid)
                if st is None:
                    st = Story(id=sid, title=title.strip(), url=h.get("url") or None, created_at=created,
                               points=int(h.get("points") or 0), comments=int(h.get("num_comments") or 0),
                               author=h.get("author"), text=strip_html(h.get("story_text")))
                    stories[sid] = st
                st.matched_queries.append(q)
            pages = int(data.get("nbPages", 0) or 0)
            page += 1
    log.info("Hacker News: %d unique stories in window from %d queries", len(stories), len(conf.get("queries", [])))
    return sorted(stories.values(), key=lambda s: s.created_at), errors
