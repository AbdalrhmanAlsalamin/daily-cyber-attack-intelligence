"""Markdown + CSV daily reports. Historical reports are never overwritten."""
from __future__ import annotations

import calendar
import csv
import html
import io
import re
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
        "[⬅ All reports](../../README.md) · [Month overview](README.md)",
        "",
        f"- **Report date:** {report_date:%Y-%m-%d}",
        f"- **Collection period:** {_fmt(start, tz)} → {_fmt(end, tz)}",
        f"- **Total unique attacks identified:** {len(incidents)}",
        f"- **Source:** [The Hacker News](https://thehackernews.com/): {stats.get('stories', 0)} articles published in this period, "
        f"{stats.get('relevant', 0)} about attacks, merged into {len(incidents)} unique incidents"
        + (f"; {stats.get('repeats_skipped', 0)} previously reported incident(s) without new developments omitted" if stats.get('repeats_skipped') else ""),
        "",
        "Status labels: **Confirmed** = confirmed by the victim, authorities or investigators · "
        "**Claimed / unverified** = attacker claims or unverified reports · **Reported** = media report, not yet confirmed.",
        "",
    ]
    if not incidents:
        out += ["_The Hacker News reported no cyberattacks or security incidents in this period._", ""]
    if incidents:
        out += ["Click an attack to expand its summary and sources.", ""]
    for n, inc in enumerate(incidents, 1):
        links = " · ".join(f"[Read the article]({x['url']})" if x.get("primary") or len(inc.sources) == 1 else f"[Related article]({x['url']})"
                           for x in inc.sources)
        title = html.escape(("Update: " if inc.is_update else "") + _md_escape(inc.title), quote=False)
        when = (f"Published on The Hacker News: {inc.article_published or 'not stated'} · Incident date: "
                + (f"“{inc.incident_date}” (as stated in the article)" if inc.incident_date else "not stated in the article"))
        out += [
            f'<details id="{inc.id.lower()}">',
            f"<summary><b>{n}. Attack:</b> {title}</summary>",
            "",
            f"**Summary:** [{inc.status}] {_md_escape(inc.summary)}",
            "",
            f"<sub>{when} · {links}</sub>",
            "",
            "</details>",
            "",
        ]
    errs = stats.get("errors") or []
    if errs:
        out += ["---", "", "Data source issues during this run (the report may be incomplete):", ""] + [f"- {e}" for e in errs] + [""]
    return "\n".join(out).rstrip() + "\n"


CSV_FIELDS = ["Incident ID", "Report Date", "Attack", "Summary", "Status", "Article Published", "Incident Date (as stated)",
              "Attack Type", "Primary Source", "Other Sources", "Update To Earlier Incident"]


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
            "Update To Earlier Incident": "Yes" if inc.is_update else "No",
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


# ------------------------------------------------------------------ browsing pages
_REPORT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-rev(\d+))?\.csv$")


def _latest_reports(reports_dir: Path) -> dict[str, dict[str, Path]]:
    """{YYYY-MM: {date: csv of the latest revision}}. Earlier revisions stay on disk, untouched."""
    best: dict[str, tuple[int, Path]] = {}
    for p in reports_dir.glob("[0-9][0-9][0-9][0-9]/*/*.csv"):
        m = _REPORT_RE.match(p.name)
        if not m:
            continue
        rev = int(m.group(2) or 1)
        if m.group(1) not in best or rev > best[m.group(1)][0]:
            best[m.group(1)] = (rev, p)
    months: dict[str, dict[str, Path]] = {}
    for d, (_, p) in best.items():
        months.setdefault(d[:7], {})[d] = p
    return months


def _rows(csv_path: Path) -> list[dict]:
    with open(csv_path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _day_block(day: str, csv_path: Path, prefix: str, opened: bool = False) -> str:
    rows = _rows(csv_path)
    md_name = csv_path.with_suffix(".md").name
    revised = " (revised)" if "-rev" in csv_path.stem else ""
    items = "\n".join(f"{i}. [{html.escape(r['Attack'], quote=False)}]({prefix}{md_name}#{r['Incident ID'].lower()}) "
                      f"<sub>{html.escape(r['Status'])} · {html.escape(r['Attack Type'].split(';')[0])}</sub>"
                      for i, r in enumerate(rows, 1)) or "_No attacks reported._"
    plural = "s" if len(rows) != 1 else ""
    return (f"<details{' open' if opened else ''}>\n<summary>📅 <b>{day}</b> — {len(rows)} attack{plural}{revised}</summary>\n\n"
            f"{items}\n\n[Open the full report]({prefix}{md_name}) · [CSV]({prefix}{csv_path.name})\n\n</details>\n")


def build_browse_pages(reports_dir: Path) -> list[Path]:
    """reports/README.md (all months) and reports/YYYY/MM-Month/README.md, built from the daily reports."""
    months = _latest_reports(reports_dir)
    written = []
    total = sum(len(_rows(p)) for days in months.values() for p in days.values())
    out = ["# Daily Cyber Attack Intelligence — Reports", "",
           "Attacks reported by [The Hacker News](https://thehackernews.com/).", "",
           f"{sum(len(d) for d in months.values())} daily report(s) · {total} attacks. "
           "Click a month, then a day, to list its attacks; click an attack to open its summary.", ""]
    for i, mk in enumerate(sorted(months, reverse=True)):
        y, m = int(mk[:4]), int(mk[5:7])
        days = months[mk]
        folder = f"{y}/{m:02d}-{calendar.month_name[m]}/"
        n = sum(len(_rows(p)) for p in days.values())
        order = sorted(days, reverse=True)
        blocks = "\n".join(_day_block(d, days[d], folder, opened=(i == 0 and j == 0)) for j, d in enumerate(order))
        out.append(f"<details{' open' if i == 0 else ''}>\n<summary><b>{calendar.month_name[m]} {y}</b> — "
                   f"{len(days)} report(s) · {n} attacks</summary>\n\n[Month overview]({folder}README.md)\n\n{blocks}\n</details>\n")
        types: dict[str, int] = {}
        for p in days.values():
            for r in _rows(p):
                for t in filter(None, (x.strip() for x in r["Attack Type"].split(";"))):
                    types[t] = types.get(t, 0) + 1
        type_table = "".join(f"| {t} | {c} |\n" for t, c in sorted(types.items(), key=lambda kv: -kv[1]))
        month_md = (f"# Cyber attacks — {calendar.month_name[m]} {y}\n\n[⬅ All reports](../../README.md)\n\n"
                    f"Collected from this month's daily reports: **{len(days)} report(s)**, **{n} attacks**.\n\n"
                    + (f"| Attack type | Attacks |\n|---|---|\n{type_table}\n" if types else "")
                    + "\n".join(_day_block(d, days[d], "", opened=(j == 0)) for j, d in enumerate(order)))
        mp = reports_dir / f"{y}" / f"{m:02d}-{calendar.month_name[m]}" / "README.md"
        mp.write_text(month_md, encoding="utf-8")
        written.append(mp)
    idx = reports_dir / "README.md"
    idx.write_text("\n".join(out) + "\n", encoding="utf-8")
    written.append(idx)
    return written
