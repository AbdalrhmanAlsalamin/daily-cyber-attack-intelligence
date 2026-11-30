"""CLI.

    python -m src.main run --mode daily                    # [yesterday 08:00, today 08:00) Asia/Amman
    python -m src.main run --mode daily --date 2026-12-05  # a specific report date
    python -m src.main run --mode range --start "2026-11-29 08:00" --end now
    python -m src.main notify --kind auto|failure|test
    python -m src.main schedule-check --cron "0 5 * * *" --event schedule
"""
from __future__ import annotations

import argparse
import html
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from src.logsetup import setup_logging
from src.settings import load_settings

# 08:00 Asia/Amman. Jordan has used permanent UTC+3 since 2022 -> 05:00 UTC.
# The 04:00 UTC entry only matters if a UTC+4 summer time is ever reintroduced;
# the guard lets exactly one of them run.
SCHEDULES = {"0 5 * * *": 3, "0 4 * * *": 4}


def _out(**kv) -> None:
    lines = [f"{k}={v}" for k, v in kv.items()]
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))


def cmd_schedule_check(a, s) -> int:
    if a.event != "schedule":
        _out(should_run="true", reason="manual")
        return 0
    now = datetime.now(timezone.utc)
    local = now.astimezone(ZoneInfo(s.tz))
    offset = int(local.utcoffset() / timedelta(hours=1))
    expected = SCHEDULES.get(a.cron.strip())
    if expected != offset:
        _out(should_run="false", reason=f"cron '{a.cron}' is for UTC+{expected}, Amman is UTC+{offset}")
        return 0
    state = s.data_dir / "state.json"
    if state.exists() and json.loads(state.read_text()).get("last_report_date") == local.date().isoformat():
        _out(should_run="false", reason="today's report already exists")
        return 0
    _out(should_run="true", reason=f"Amman local time {local:%Y-%m-%d %H:%M}")
    return 0


def cmd_run(a, s) -> int:
    from src.pipeline import daily_window, parse_local, run

    tz = ZoneInfo(s.tz)
    if a.mode == "daily":
        d = datetime.strptime(a.date, "%Y-%m-%d").date() if a.date else datetime.now(tz).date()
        start, end = daily_window(s, d)
        if end > datetime.now(timezone.utc) + timedelta(minutes=1):
            raise SystemExit(f"The period for {d} ends at {end.astimezone(tz):%Y-%m-%d %H:%M} local time, which is in the future.")
    else:
        if not a.start:
            raise SystemExit("--start is required for --mode range")
        start, end = parse_local(a.start, s.tz), parse_local(a.end or "now", s.tz)
        end = min(end, datetime.now(timezone.utc).replace(microsecond=0))
        d = end.astimezone(tz).date()
    summary = run(s, start, end, d, force=a.force)
    _out(total=summary["total"], md=summary["md"], csv=summary["csv"])
    return 0


def _rev_sha() -> str | None:
    sha = os.environ.get("CDI_COMMIT_SHA")
    if sha:
        return sha
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def cmd_notify(a, s) -> int:
    import logging

    from src.emailer import SmtpConfig, send_email

    log = logging.getLogger("cdi.notify")
    cfg = SmtpConfig.from_env()
    if cfg is None:
        log.warning("Email is not configured (SMTP_HOST / EMAIL_TO / EMAIL_FROM or SMTP_USERNAME missing); no email sent.")
        return 1 if a.strict else 0
    repo = s.repo_url
    if a.kind == "test":
        send_email(cfg, "Daily Cyber Attack Intelligence – SMTP test", "SMTP configuration works.\n")
        return 0
    if a.kind == "failure":
        stage_file = s.run_dir / "stage"
        stage = a.stage or (stage_file.read_text().strip() if stage_file.exists() else "unknown")
        run_url = f"{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}" if repo and os.environ.get("GITHUB_RUN_ID") else None
        today = datetime.now(ZoneInfo(s.tz)).date().isoformat()
        text = (f"The Daily Cyber Attack Intelligence run failed.\n\nFailed stage: {stage}\n"
                f"Workflow run: {run_url or 'not available'}\n\nNo report was committed by this run, so no report email was sent.\n")
        send_email(cfg, f"Daily Cyber Attack Intelligence – {today} – FAILED ({stage})", text,
                   f"<p>The run failed at stage <b>{html.escape(stage)}</b>.</p>"
                   + (f"<p><a href='{run_url}'>Open the workflow run</a></p>" if run_url else "")
                   + "<p>No report was committed by this run.</p>")
        return 0
    summ = json.loads((s.run_dir / "summary.json").read_text(encoding="utf-8"))
    sha = _rev_sha()
    link = (lambda p: f"{repo}/blob/{sha or 'main'}/{p}") if repo else (lambda p: p)
    subject = s.get("email.subject", "Daily Cyber Attack Intelligence – {date}").format(date=summ["report_date"])
    lines = [f"Reporting date: {summ['report_date']}", f"Collection period: {summ['period_text']}",
             f"Total unique attacks identified: {summ['total']}", ""]
    items_html = []
    for n, inc in enumerate(summ["incidents"], 1):
        lines += [f"{n}. {inc['title']}", f"   [{inc['status']}] {inc['summary']}", f"   Source: {inc['url']}", ""]
        items_html.append(f"<li style='margin-bottom:12px'><b>{html.escape(inc['title'])}</b><br>"
                          f"<i>[{html.escape(inc['status'])}]</i> {html.escape(inc['summary'])}<br>"
                          f"<a href='{html.escape(inc['url'])}'>Source</a></li>")
    if not summ["incidents"]:
        lines.append("No cyberattacks or security incidents were reported on Hacker News in this period.\n")
    lines += [f"Markdown report: {link(summ['md'])}", f"CSV report: {link(summ['csv'])}",
              f"All reports: {link(summ.get('index', 'reports/README.md'))}", f"GitHub repository: {repo or 'not available'}"]
    body = (f"<html><body style='font-family:Segoe UI,Arial,sans-serif;color:#222'><h2>{html.escape(subject)}</h2>"
            f"<p><b>Reporting date:</b> {summ['report_date']}<br><b>Collection period:</b> {html.escape(summ['period_text'])}<br>"
            f"<b>Total unique attacks identified:</b> {summ['total']}</p>"
            + (f"<ol>{''.join(items_html)}</ol>" if items_html else "<p><i>No cyberattacks or security incidents were reported on Hacker News in this period.</i></p>")
            + f"<p><a href='{link(summ['md'])}'>Markdown report</a> · <a href='{link(summ['csv'])}'>CSV report</a>"
            + f" · <a href='{link(summ.get('index', 'reports/README.md'))}'>All reports</a>"
            + (f" · <a href='{repo}'>GitHub repository</a>" if repo else "") + "</p></body></html>")
    send_email(cfg, subject, "\n".join(lines) + "\n", body)
    return 0


def main(argv=None) -> int:
    s = load_settings()
    setup_logging(s.secret_values())
    p = argparse.ArgumentParser(prog="cdi")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--mode", choices=["daily", "range"], default="daily")
    r.add_argument("--date", help="daily: report date YYYY-MM-DD (default: today in Asia/Amman)")
    r.add_argument("--start", help="range: 'YYYY-MM-DD HH:MM' Asia/Amman")
    r.add_argument("--end", help="range: 'YYYY-MM-DD HH:MM' Asia/Amman or 'now' (default)")
    r.add_argument("--force", action="store_true", help="if a report for that date exists, write an extra -revN file")
    n = sub.add_parser("notify")
    n.add_argument("--kind", choices=["auto", "failure", "test"], default="auto")
    n.add_argument("--stage")
    n.add_argument("--strict", action="store_true")
    c = sub.add_parser("schedule-check")
    c.add_argument("--cron", default="")
    c.add_argument("--event", default="schedule")
    a = p.parse_args(argv)
    return {"run": cmd_run, "notify": cmd_notify, "schedule-check": cmd_schedule_check}[a.cmd](a, s)


if __name__ == "__main__":
    sys.exit(main())
