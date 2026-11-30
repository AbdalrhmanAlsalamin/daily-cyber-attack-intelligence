"""Fetch an article page (used when a feed entry carries only a teaser) and extract its text and metadata."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from src.http_client import HttpClient, HttpError
from src.textutil import strip_html

log = logging.getLogger("cdi.article")

ARTICLE_UA = "Mozilla/5.0 (compatible; DailyCyberAttackIntelligence/1.0; +https://github.com)"


@dataclass
class Article:
    url: str
    ok: bool
    title: str = ""
    description: str = ""
    published: str | None = None   # article publication timestamp as given by the publisher
    site_name: str = ""
    text: str = ""
    error: str | None = None


def _meta(html: str, *names: str) -> str:
    for n in names:
        for pat in (rf'<meta[^>]+(?:property|name)=["\']{re.escape(n)}["\'][^>]*content=["\']([^"\']*)["\']',
                    rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']{re.escape(n)}["\']'):
            m = re.search(pat, html, re.I)
            if m and m.group(1).strip():
                return strip_html(m.group(1))
    return ""


def _jsonld_date(html: str) -> str | None:
    for m in re.finditer(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html):
        try:
            data = json.loads(m.group(1).strip())
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for it in items:
            if isinstance(it, dict) and it.get("datePublished"):
                return str(it["datePublished"])
    return None


CONTAINER_RE = re.compile(r"""(?is)<div[^>]+(?:id|class)=["'][^"']*(?:articlebody|post-body|entry-content|article-content|article-body|story-body)[^"']*["'][^>]*>""")
END_RE = re.compile(r"""(?is)<(?:div|section|aside)[^>]+(?:id|class)=["'][^"']*(?:sidebar|footer|comments|related|share|newsletter|author-box|post-footer)""")


def _body_text(html: str) -> str:
    # 1) a known article container (e.g. The Hacker News' "articlebody", Blogger's "post-body")
    m = CONTAINER_RE.search(html)
    if m:
        rest = html[m.end():]
        end = END_RE.search(rest)
        region = rest[: end.start() if end else 60000]
        text = strip_html(re.sub(r"(?i)<br\s*/?>", "\n", region))
        if len(text) > 500:
            return text
    # 2) <article> paragraphs
    m = re.search(r"(?is)<article\b.*?</article>", html)
    region = m.group(0) if m else html
    paras = re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", region)
    text = " ".join(strip_html(p) for p in paras if len(strip_html(p)) > 40)
    return text or strip_html(region)


def fetch(http: HttpClient, url: str, timeout: int = 20, max_chars: int = 60000) -> Article:
    try:
        resp = http.get(url, timeout=timeout, headers={"User-Agent": ARTICLE_UA, "Accept": "text/html,application/xhtml+xml"})
    except HttpError as exc:
        return Article(url=url, ok=False, error=str(exc))
    except Exception as exc:  # malformed URLs, SSL errors, etc.
        return Article(url=url, ok=False, error=f"{type(exc).__name__}")
    ctype = resp.headers.get("Content-Type", "")
    if "html" not in ctype and "xml" not in ctype and ctype:
        return Article(url=url, ok=False, error=f"unsupported content type {ctype.split(';')[0]}")
    html = resp.text[: max_chars * 4]
    title = _meta(html, "og:title", "twitter:title")
    if not title:
        m = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
        title = strip_html(m.group(1)) if m else ""
    return Article(
        url=url, ok=True, title=title,
        description=_meta(html, "og:description", "description", "twitter:description"),
        published=_meta(html, "article:published_time", "og:article:published_time", "datePublished", "pubdate",
                        "publish-date", "parsely-pub-date", "sailthru.date") or _jsonld_date(html),
        site_name=_meta(html, "og:site_name"),
        text=_body_text(html)[:max_chars],
    )
