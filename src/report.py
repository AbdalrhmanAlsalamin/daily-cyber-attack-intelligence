"""Markdown + CSV daily reports. Historical reports are never overwritten."""
from __future__ import annotations

import calendar
import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass
class Incident:
    id: str
    fingerprint: str
    title: str
    summary: str
    status: str
    categories: list[str]
    article_published: str | None
    incident_date: str | None
    sources: list[dict]               # [{"name", "url", "primary": bool}]
    hn_links: list[str]
    is_update: bool = False
    summary_method: str = "extractive"
    story_ids: list[str] = field(default_factory=list)


class ReportExistsError(RuntimeError):
    pass


def report_paths(reports_dir: Path, d: date, revision: int = 1) -> tuple[Path, Path]:
    base = reports_dir / f"{d:%Y}" / f"{d.month:02d}-{calendar.month_name[d.month]}"
    stem = f"{d:%Y-%m-%d}" + (f"-rev{revision}" if revision > 1 else "")
    return base / f"{stem}.md", base / f"{stem}.csv"


def next_free_paths(reports_dir: Path, d: date, allow_revision: bool) -> tuple[Path, Path]:
    md, csv_p = report_paths(reports_dir, d)
    if not md.exists() and not csv_p.exists():
        return md, csv_p
    if not allow_revision:
        raise ReportExistsError(f"A report for {d} already exists ({md.name}); historical reports are never overwritten. "
                                "Use --force to write an additional revision file.")
    rev = 2
    while any(p.exists() for p in report_paths(reports_dir, d, rev)):
        rev += 1
    return report_paths(reports_dir, d, rev)


def _md_escape(s: str) -> str:
    return (s or "").replace("\r", " ").replace("\n", " ").strip()


def _fmt(dt: datetime, tz: str) -> str:
    loc = dt.astimezone(ZoneInfo(tz))
    return f"{loc:%Y-%m-%d %H:%M} {tz} ({dt.astimezone(ZoneInfo('UTC')):%Y-%m-%d %H:%M} UTC)"


def summary_cell(inc: Incident) -> str:
    """Summary text + status + the two different dates, kept clearly apart."""
    dates = [f"Article published: {inc.article_published or 'not stated'}",
             f"Incident date: {('“' + inc.incident_date + '” (as stated in the source)') if inc.incident_date else 'not stated in the source'}"]
    return f"[{inc.status}] {_md_escape(inc.summary)} ({'; '.join(dates)})"


def render_markdown(report_date: date, start: datetime, end: datetime, tz: str, incidents: list[Incident],
                    stats: dict) -> str:
    out = [
        f"# Daily Cyber Attack Intelligence – {report_date:%Y-%m-%d}",
        "",
        f"- **Report date:** {report_date:%Y-%m-%d}",
        f"- **Collection period:** {_fmt(start, tz)} → {_fmt(end, tz)}",
        f"- **Total unique attacks identified:** {len(incidents)}",
        f"- **Source:** Hacker News (Algolia API): {stats.get('stories', 0)} stories scanned, {stats.get('relevant', 0)} attack reports, "
        f"merged into {len(incidents)} unique incidents"
        + (f"; {stats.get('repeats_skipped', 0)} previously reported incident(s) without new developments omitted" if stats.get('repeats_skipped') else ""),
        "",
        "Status labels: **Confirmed** = confirmed by the victim, authorities or investigators · "
        "**Claimed / unverified** = attacker claims or unverified reports · **Reported** = media report, not yet confirmed.",
        "",
    ]
    if not incidents:
        out += ["_No cyberattacks or security incidents were reported on Hacker News in this period._", ""]
    for n, inc in enumerate(incidents, 1):
        srcs = " · ".join(f"[{_md_escape(s['name'])}]({s['url']})" + (" (primary)" if s.get("primary") and len(inc.sources) > 1 else "")
                          for s in inc.sources)
        hn = " · ".join(f"[HN discussion]({u})" for u in inc.hn_links[:3])
        out += [
            f"## {n}. Attack: {_md_escape(('Update: ' if inc.is_update else '') + inc.title)}",
            "",
            f"**Summary:** {summary_cell(inc)}",
            "",
            f"**Source:** {srcs}" + (f" · {hn}" if hn else ""),
            "",
            f"<sub>Incident ID `{inc.id}` · {', '.join(inc.categories)}</sub>",
            "",
        ]
    errs = stats.get("errors") or []
    if errs:
        out += ["---", "", "Data source issues during this run (the report may be incomplete):", ""] + [f"- {e}" for e in errs] + [""]
    return "\n".join(out).rstrip() + "\n"


CSV_FIELDS = ["Incident ID", "Report Date", "Attack", "Summary", "Status", "Article Published", "Incident Date (as stated)",
              "Attack Type", "Primary Source", "Other Sources", "Hacker News Discussion", "Update To Earlier Incident"]


def render_csv(report_date: date, incidents: list[Incident]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, lineterminator="\n")
    w.writeheader()
    for inc in incidents:
        prim = next((s for s in inc.sources if s.get("primary")), inc.sources[0] if inc.sources else {"url": ""})
        w.writerow({
            "Incident ID": inc.id, "Report Date": f"{report_date:%Y-%m-%d}",
            "Attack": ("Update: " if inc.is_update else "") + inc.title, "Summary": inc.summary, "Status": inc.status,
            "Article Published": inc.article_published or "Not stated",
            "Incident Date (as stated)": inc.incident_date or "Not stated in source",
            "Attack Type": "; ".join(inc.categories), "Primary Source": prim["url"],
            "Other Sources": " ".join(s["url"] for s in inc.sources if s is not prim),
            "Hacker News Discussion": " ".join(inc.hn_links), "Update To Earlier Incident": "Yes" if inc.is_update else "No",
        })
    return buf.getvalue()


def validate(incidents: list[Incident]) -> list[str]:
    problems = []
    ids = [i.id for i in incidents]
    if len(ids) != len(set(ids)):
        problems.append("duplicate incident ids in report")
    urls = [s["url"] for i in incidents for s in i.sources]
    if len(urls) != len(set(urls)):
        problems.append("the same source link appears under two incidents")
    for i in incidents:
        if not i.title or not i.summary or not i.sources:
            problems.append(f"{i.id}: missing title, summary or source")
    return problems
