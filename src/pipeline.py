"""collect (The Hacker News) → classify → deduplicate → summarise → report → save."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from src import thn
from src.classify import classify
from src.dedup import History, Item, cluster, fingerprint
from src.http_client import HttpClient
from src.report import Incident, build_browse_pages, next_free_paths, render_csv, render_markdown, validate
from src.settings import Settings
from src.summarize import DEV_RE, summarize
from src.textutil import canonical_url, clean_title, clean_url

log = logging.getLogger("cdi.pipeline")


class Stage:
    def __init__(self, settings: Settings):
        settings.run_dir.mkdir(parents=True, exist_ok=True)
        self.path = settings.run_dir / "stage"

    def __call__(self, name: str) -> None:
        log.info("=== stage: %s ===", name)
        self.path.write_text(name, encoding="utf-8")


def parse_local(value: str, tz: str) -> datetime:
    """'YYYY-MM-DD HH:MM' (or 'YYYY-MM-DDTHH:MM') in the configured timezone, or 'now'."""
    if value.strip().lower() == "now":
        return datetime.now(timezone.utc).replace(microsecond=0)
    v = value.strip().replace("T", " ")
    try:
        dt = datetime.strptime(v, "%Y-%m-%d %H:%M")
    except ValueError:
        raise ValueError(f"Invalid local datetime {value!r}; expected 'YYYY-MM-DD HH:MM' or 'now'") from None
    return dt.replace(tzinfo=ZoneInfo(tz)).astimezone(timezone.utc)


def daily_window(settings: Settings, report_date: date) -> tuple[datetime, datetime]:
    """[yesterday 08:00, today 08:00) in Asia/Amman, converted to UTC (DST-safe)."""
    hh, mm = (int(x) for x in str(settings.get("daily_cutoff_local", "08:00")).split(":"))
    tz = ZoneInfo(settings.tz)
    end = datetime.combine(report_date, time(hh, mm), tz)
    start = datetime.combine(report_date - timedelta(days=1), time(hh, mm), tz)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def _pub_date(it: Item, tz: str = "Asia/Amman") -> str:
    return f"{it.story.created_at.astimezone(ZoneInfo(tz)):%Y-%m-%d}"


def run(settings: Settings, start: datetime, end: datetime, report_date: date, force: bool = False,
        http: HttpClient | Any | None = None) -> dict[str, Any]:
    stage = Stage(settings)
    http = http or HttpClient(timeout=30, max_retries=4)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    if end <= start:
        raise ValueError("collection period end must be after its start")
    stage("check-existing-report")
    md_path, csv_path = next_free_paths(settings.reports_dir, report_date, allow_revision=force)

    stage("collect")
    stories, errors = thn.collect(http, settings.get("source", {}), start, end)
    history = History(settings.data_dir / "incidents.json")
    # A forced revision of a date re-evaluates that date's own incidents (they are not "previously reported")
    redo = {k for k, v in history.incidents.items() if force and v.get("report_dates", [None])[0] == report_date.isoformat()}
    redo_stories = {sid for sid, inc in history.stories.items() if inc in redo}

    stage("classify")
    cconf = settings.get("classification", {})
    skip_labels = {x.lower() for x in settings.get("source.exclude_labels", []) or []}
    items: list[Item] = []
    already = 0
    for st in stories:
        if st.id in history.stories and st.id not in redo_stories:
            already += 1
            continue
        if skip_labels & {x.lower() for x in st.labels}:
            log.info("Skipped (label %s): %s", ", ".join(st.labels), st.title)
            continue
        v = classify(st.title, f"{st.lede} {st.text}", cconf, security_outlet=True)
        if not v.relevant:
            log.info("Not an attack report (%s): %s", v.reason, st.title)
            continue
        log.info("Attack report [%s] %s: %s", ", ".join(v.categories), v.reason, st.title)
        items.append(Item(story=st, article=None, categories=v.categories, titles=[st.title]))

    stage("deduplicate")
    sim = float(settings.get("dedup.title_similarity", 0.5))
    groups = cluster(items, sim)
    since = now - timedelta(days=int(settings.get("dedup.history_days", 45)))
    incidents: list[Incident] = []
    repeats = 0
    seen_ids: set[str] = set()
    for grp in groups:
        grp.sort(key=lambda it: it.story.created_at)       # earliest article = original report
        primary = grp[0]
        cats = list(dict.fromkeys(c for it in grp for c in it.categories))
        all_titles = [t for it in grp for t in it.titles]
        canon = {it.canon for it in grp}
        toks = frozenset().union(*(it.tokens for it in grp))
        rare = frozenset().union(*(it.rare for it in grp))
        fp = fingerprint(primary.titles[-1], cats)
        acr = frozenset().union(*(it.acronyms for it in grp))
        prev = history.match(canon, toks, rare, set(cats), since, sim, acr, exclude=redo) or (
            history.incidents.get(f"INC-{fp}") if f"INC-{fp}" not in redo else None)
        is_update = False
        if prev:
            if not any(DEV_RE.search(t) for t in all_titles):
                repeats += 1
                for it in grp:   # remember these stories so they are not re-evaluated
                    history.stories[it.story.id] = prev["id"]
                log.info("Already reported (%s), no significant new development: %s", prev["id"], primary.story.title)
                continue
            is_update = True
            inc_id = prev["id"]
        else:
            inc_id = f"INC-{fp}"
        if inc_id in seen_ids:     # two clusters resolved to one earlier incident: keep the first
            continue
        seen_ids.add(inc_id)

        stage("summarise")
        others = " ".join(it.story.lede for it in grp[1:4])
        s = summarize(primary.story.title, primary.story.lede, primary.story.text, others, settings.get("summary", {}))
        if not s.is_attack:
            log.info("LLM check: not an actual attack, dropped: %s", primary.story.title)
            continue
        sources = [{"name": "The Hacker News", "url": clean_url(it.link), "primary": it is primary} for it in grp]
        incidents.append(Incident(
            id=inc_id, fingerprint=fp, title=clean_title(s.title), summary=s.text, status=s.status, categories=cats,
            article_published=_pub_date(primary), incident_date=s.incident_date, sources=sources,
            hn_links=[], is_update=is_update, summary_method=s.method,
            story_ids=[it.story.id for it in grp]))
        stage("deduplicate")

    incidents.sort(key=lambda i: (-len(i.sources), -max((it.story.points for g in groups for it in g if it.story.id in i.story_ids), default=0)))

    stage("report")
    problems = validate(incidents)
    if problems:
        raise RuntimeError("Report validation failed: " + "; ".join(problems))
    stats = {"stories": len(stories), "relevant": len(items), "repeats_skipped": repeats, "already_seen": already,
             "errors": errors}
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(render_markdown(report_date, start, end, settings.tz, incidents, stats), encoding="utf-8")
    csv_path.write_text(render_csv(report_date, incidents), encoding="utf-8")
    build_browse_pages(settings.reports_dir)

    stage("save-history")
    for inc in incidents:
        history.record(inc.id, inc.fingerprint, inc.title, [t for g in groups for it in g if it.story.id in inc.story_ids for t in it.titles],
                       [canonical_url(s["url"]) for s in inc.sources], inc.categories, inc.story_ids,
                       report_date.isoformat(), now, inc.is_update)
    history.prune(int(settings.get("dedup.history_days", 45)), now)
    history.save()
    state_path = settings.data_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    state.update({"last_report_date": report_date.isoformat(), "last_run_utc": now.isoformat(),
                  "last_period": [start.isoformat(), end.isoformat()]})
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    summary = {
        "report_date": report_date.isoformat(), "period_start": start.isoformat(), "period_end": end.isoformat(),
        "period_text": f"{start.astimezone(ZoneInfo(settings.tz)):%Y-%m-%d %H:%M} → {end.astimezone(ZoneInfo(settings.tz)):%Y-%m-%d %H:%M} {settings.tz}",
        "md": str(md_path.relative_to(settings.root)), "csv": str(csv_path.relative_to(settings.root)),
        "index": "reports/README.md",
        "total": len(incidents), "stats": stats,
        "incidents": [{"id": i.id, "title": ("Update: " if i.is_update else "") + i.title, "summary": i.summary,
                       "status": i.status, "url": i.sources[0]["url"]} for i in incidents],
    }
    (settings.run_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    stage("done")
    log.info("Report %s: %d unique incidents from %d stories (%d attack reports, %d repeats skipped)",
             md_path.name, len(incidents), len(stories), len(items), repeats)
    return summary
