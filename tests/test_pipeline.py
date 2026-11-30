"""Offline end-to-end tests (fake Hacker News API + fake article pages)."""
from __future__ import annotations

import csv
import json
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from src.classify import classify, status_of
from src.http_client import HttpError
from src.pipeline import daily_window, parse_local, run
from src.report import ReportExistsError
from src.settings import load_settings

ROOT = Path(__file__).resolve().parents[1]
API = "https://hn.algolia.com/api/v1/search_by_date"


class Resp:
    def __init__(self, body, ctype="text/html"):
        self._b = body
        self.text = body if isinstance(body, str) else json.dumps(body)
        self.headers = {"Content-Type": ctype}

    def json(self):
        return self._b


class FakeHttp:
    def __init__(self, hits, pages):
        self.hits, self.pages, self.calls = hits, pages, []

    def get(self, url, params=None, **kw):
        self.calls.append(url)
        if url.startswith(API):
            q = (params or {}).get("query", "").lower()
            lo, hi = [int(x.split(">=")[-1].split("<")[-1]) for x in params["numericFilters"].split(",")]
            hits = [h for h in self.hits if (not q or any(w in h["title"].lower() for w in q.split())) and lo <= h["created_at_i"] < hi]
            per = int(params.get("hitsPerPage", 100))
            return Resp({"hits": hits[:per], "nbHits": len(hits), "nbPages": 1}, "application/json")
        for prefix, body in self.pages.items():
            if url.startswith(prefix):
                if isinstance(body, Exception):
                    raise body
                return Resp(body)
        raise HttpError(f"HTTP 404 from {url}", 404)

    def get_json(self, url, **kw):
        return self.get(url, **kw).json()


def page(title, desc, paras, published="2026-11-29T10:00:00Z", site="Example News"):
    ps = "".join(f"<p>{p}</p>" for p in paras)
    return (f'<html><head><title>{title} | {site}</title><meta property="og:title" content="{title}">'
            f'<meta property="og:description" content="{desc}"><meta property="og:site_name" content="{site}">'
            f'<meta property="article:published_time" content="{published}"></head>'
            f"<body><nav><p>Subscribe to our newsletter for the latest news and offers today</p></nav><article>{ps}</article></body></html>")


def hit(i, title, url, ts, points=50):
    return {"objectID": str(i), "title": title, "url": url, "created_at_i": ts, "points": points, "num_comments": 10, "author": "x"}


T0 = int(datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc).timestamp())

HITS = [
    hit(1, "Ransomware attack disrupts Acme Hospital network", "https://www.bleepingcomputer.com/news/security/acme-hospital-ransomware/?utm_source=hn", T0),
    hit(2, "Acme Hospital hit by ransomware, systems offline", "https://www.theregister.com/2026/11/29/acme_hospital/", T0 + 3600),
    hit(3, "How to protect your company against ransomware", "https://blog.example.com/ransomware-guide", T0),
    hit(4, "Critical RCE vulnerability found in FooLib", "https://research.example.org/foolib", T0),
    hit(5, "Hackers claim breach of MegaCorp, leak 10M records", "https://databreaches.net/megacorp-claim/", T0 + 7200),
    hit(6, "Show HN: My phishing simulator for teams", "https://github.com/x/phish", T0),
    hit(7, "Chinese hackers exploited Ivanti zero-day to breach government agencies", "https://therecord.media/ivanti-zero-day-agencies", T0 + 600),
    hit(8, "Ransomware attack disrupts Acme Hospital network (mirror)", "https://bleepingcomputer.com/news/security/acme-hospital-ransomware", T0 + 9000),
]

PAGES = {
    "https://www.bleepingcomputer.com/news/security/acme-hospital-ransomware": page(
        "Ransomware attack disrupts Acme Hospital network",
        "Acme Hospital says a ransomware attack forced it to divert ambulances and take systems offline.",
        ["Acme Hospital confirmed in a statement that a ransomware attack on Thursday encrypted servers and disrupted patient care systems.",
         "The attackers gained access through a compromised VPN account, according to the hospital.",
         "Click here to read more stories like this one from our newsroom today."], site="BleepingComputer"),
    "https://www.theregister.com/2026/11/29/acme_hospital": page(
        "Acme Hospital hit by ransomware, systems offline", "Patients diverted after attack.",
        ["Acme Hospital is the latest healthcare victim of ransomware, with systems offline since Thursday."], site="The Register"),
    "https://blog.example.com/ransomware-guide": page("How to protect your company", "Tips", ["Back up your data regularly every day please."]),
    "https://research.example.org/foolib": page("Critical RCE vulnerability found in FooLib", "A patch is available.",
                                                ["Researchers found a remote code execution flaw in FooLib; a patch is available and there is no evidence of exploitation."]),
    "https://databreaches.net/megacorp-claim": HttpError("HTTP 403 from https://databreaches.net/megacorp-claim/", 403),
    "https://therecord.media/ivanti-zero-day-agencies": page(
        "Chinese hackers exploited Ivanti zero-day to breach government agencies",
        "A China-linked espionage group exploited an Ivanti zero-day to breach several government agencies, investigators said.",
        ["Mandiant said the group, tracked as UNC9999, exploited the flaw since early November to deploy backdoors on Ivanti Connect Secure appliances.",
         "At least four agencies were breached and data was exfiltrated, according to the investigators."], site="The Record"),
}


@pytest.fixture()
def settings(tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    s = load_settings(tmp_path)
    s.raw["summary"]["mode"] = "extractive"
    return s


def test_initial_range_run(settings):
    start = parse_local("2026-11-29 08:00", "Asia/Amman")
    end = parse_local("2026-11-30 14:00", "Asia/Amman")
    summ = run(settings, start, end, date(2026, 11, 30), http=FakeHttp(HITS, PAGES))
    titles = [i["title"] for i in summ["incidents"]]
    assert summ["total"] == 3, titles
    assert not any("How to" in t or "FooLib" in t or "Show HN" in t for t in titles)
    md = (settings.root / summ["md"]).read_text()
    assert summ["md"].endswith("reports/2026/11-November/2026-11-30.md")
    assert "Total unique attacks identified:** 3" in md
    assert "2026-11-29 08:00 Asia/Amman (2026-11-29 05:00 UTC)" in md
    # Acme: 3 stories (two outlets + mirror URL) -> ONE incident, BleepingComputer primary, mirror not listed twice
    acme = next(i for i in summ["incidents"] if "Acme" in i["title"])
    rows = {r["Incident ID"]: r for r in csv.DictReader((settings.root / summ["csv"]).open())}
    r = rows[acme["id"]]
    assert "bleepingcomputer.com" in r["Primary Source"] and "utm_source" not in r["Primary Source"]
    assert r["Other Sources"].count("theregister.com") == 1 and "bleepingcomputer" not in r["Other Sources"]
    assert r["Status"] == "Confirmed"
    assert r["Incident Date (as stated)"] == "on Thursday" and r["Article Published"] == "2026-11-29"
    assert "Subscribe" not in r["Summary"] and "Click here" not in r["Summary"]
    mega = next(i for i in summ["incidents"] if "MegaCorp" in i["title"])
    assert mega["status"] == "Claimed / unverified"
    assert "could not be retrieved" in mega["summary"]          # nothing invented when the page is unavailable
    assert rows[mega["id"]]["Article Published"].startswith("not stated (posted to Hacker News")


def test_next_day_skips_repeats_and_keeps_developments(settings):
    http = FakeHttp(HITS, PAGES)
    run(settings, parse_local("2026-11-29 08:00", "Asia/Amman"), parse_local("2026-11-30 14:00", "Asia/Amman"), date(2026, 11, 30), http=http)
    t1 = int(datetime(2026, 11, 30, 20, 0, tzinfo=timezone.utc).timestamp())
    day2 = HITS + [
        hit(20, "MegaCorp confirms breach after hackers leaked customer data", "https://techcrunch.com/2026/11/30/megacorp-confirms/", t1),
        hit(21, "Acme Hospital ransomware attack: systems still offline", "https://www.securityweek.com/acme-hospital-still-offline/", t1 + 60),
        hit(22, "DDoS attack knocks Example Bank website offline", "https://therecord.media/example-bank-ddos", t1 + 120),
    ]
    pages = dict(PAGES, **{
        "https://techcrunch.com/2026/11/30/megacorp-confirms": page("MegaCorp confirms breach after hackers leaked customer data",
            "MegaCorp confirmed that hackers stole customer data.", ["MegaCorp confirmed the breach in a statement on Sunday."], site="TechCrunch"),
        "https://www.securityweek.com/acme-hospital-still-offline": page("Acme Hospital ransomware attack: systems still offline", "Still offline.",
            ["Acme Hospital systems remain offline after the ransomware attack."], site="SecurityWeek"),
        "https://therecord.media/example-bank-ddos": page("DDoS attack knocks Example Bank website offline",
            "A DDoS attack knocked Example Bank's website offline for six hours.", ["Example Bank said the DDoS attack disrupted online banking on Sunday."], site="The Record"),
    })
    start, end = daily_window(settings, date(2026, 12, 1))
    summ = run(settings, start, end, date(2026, 12, 1), http=FakeHttp(day2, pages))
    titles = [i["title"] for i in summ["incidents"]]
    assert any(t.startswith("Update: ") and "MegaCorp" in t for t in titles)          # significant development
    assert not any("Acme" in t for t in titles)                                         # repeat without development: skipped
    assert any("Example Bank" in t for t in titles)
    assert summ["stats"]["repeats_skipped"] >= 1
    mega_prev = json.loads((settings.data_dir / "incidents.json").read_text())["incidents"]
    upd = next(i for i in summ["incidents"] if "MegaCorp" in i["title"])
    assert upd["id"] in mega_prev and len(mega_prev[upd["id"]]["report_dates"]) == 2   # same incident id across days
    assert summ["md"].endswith("reports/2026/12-December/2026-12-01.md")


def test_reports_never_overwritten(settings):
    args = (parse_local("2026-11-29 08:00", "Asia/Amman"), parse_local("2026-11-30 14:00", "Asia/Amman"), date(2026, 11, 30))
    first = run(settings, *args, http=FakeHttp(HITS, PAGES))
    before = (settings.root / first["md"]).read_text()
    with pytest.raises(ReportExistsError):
        run(settings, *args, http=FakeHttp(HITS, PAGES))
    rev = run(settings, *args, force=True, http=FakeHttp(HITS, PAGES))
    assert rev["md"].endswith("2026-11-30-rev2.md")
    assert (settings.root / first["md"]).read_text() == before


def test_window_and_timezone(settings):
    s, e = daily_window(settings, date(2026, 12, 1))
    assert s.isoformat() == "2026-11-30T05:00:00+00:00" and e.isoformat() == "2026-12-01T05:00:00+00:00"


def test_source_failure_is_graceful(settings):
    class Down(FakeHttp):
        def get(self, url, params=None, **kw):
            if url.startswith(API):
                raise HttpError("HTTP 503 from hn", 503)
            return super().get(url, params, **kw)
    summ = run(settings, parse_local("2026-11-29 08:00", "Asia/Amman"), parse_local("2026-11-30 14:00", "Asia/Amman"),
               date(2026, 11, 30), http=Down(HITS, PAGES))
    assert summ["total"] == 0 and summ["stats"]["errors"]
    assert "Data source issues" in (settings.root / summ["md"]).read_text()


@pytest.mark.parametrize("title,ok", [
    ("Jaguar Land Rover production halted after cyberattack", True),
    ("Malicious npm packages steal developer credentials", True),
    ("Microsoft patches 60 vulnerabilities in November update", False),
    ("Introducing our new zero-trust firewall", False),
    ("Researchers find new zero-day technique in sandbox", False),
    ("Botnet of 300,000 routers used in record DDoS attack", True),
    ("Why passwords are still a problem", False),
])
def test_classifier(title, ok):
    conf = load_settings(ROOT).get("classification")
    assert classify(title, "", conf).relevant is ok


def test_status_labels():
    assert status_of("X confirms breach", "") == "Confirmed"
    assert status_of("Hackers claim attack on Y", "Y has not confirmed the incident.") == "Claimed / unverified"
    assert status_of("Attack hits Z", "Z did not confirm the attack.") == "Claimed / unverified"
    assert status_of("Attack hits Z", "Z systems are offline.") == "Reported"


def test_same_incident_via_acronym_in_url_slug(settings):
    t = int(datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc).timestamp())
    hits = [hit(31, "DWP deploys 600 extra staff with services still offline after cyber attack", "https://www.bbc.co.uk/news/articles/abc123", t),
            hit(32, "Senior UK minister warns of risk of more cyber-attacks amid welfare hack fallout",
                "https://www.theguardian.com/technology/2026/nov/29/uk-cyber-attack-risk-other-departments-dwp-hack", t + 60),
            hit(33, "Hackers hit Acme Corp payroll systems in cyber attack", "https://example.com/acme-payroll-hack", t + 120)]
    summ = run(settings, parse_local("2026-11-29 08:00", "Asia/Amman"), parse_local("2026-11-30 08:00", "Asia/Amman"),
               date(2026, 11, 30), http=FakeHttp(hits, {}))
    assert summ["total"] == 2
    # forced revision of the same date re-evaluates (does not treat that date's incidents as old) and keeps the original
    rev = run(settings, parse_local("2026-11-29 08:00", "Asia/Amman"), parse_local("2026-11-30 08:00", "Asia/Amman"),
              date(2026, 11, 30), force=True, http=FakeHttp(hits, {}))
    assert rev["total"] == 2 and rev["md"].endswith("-rev2.md")


def test_hedged_and_account_access():
    conf = load_settings(ROOT).get("classification")
    assert classify("College Board says hackers likely used AI to access student accounts", "", conf).relevant
    assert status_of("DeepSeek Harness uploads raise concerns over $1M crypto theft",
                     "A suspected key leak was linked to losses. The founder disclosed that ...") == "Reported"


def test_full_scan_gets_every_story_even_when_slices_are_busy():
    from src import hn

    class Capped(FakeHttp):            # Algolia returns at most 3 hits per request in this fake
        def get(self, url, params=None, **kw):
            r = super().get(url, params, **kw)
            body = r.json()
            return Resp({"hits": body["hits"][:3], "nbHits": body["nbHits"], "nbPages": 1}, "application/json")

    t = int(datetime(2026, 11, 29, 6, 0, tzinfo=timezone.utc).timestamp())
    hits = [hit(100 + i, f"Unrelated story number {i}", f"https://example.com/{i}", t + i * 900) for i in range(10)]
    stories, errors = hn.collect(Capped(hits, {}), {"full_scan": True, "slice_hours": 3, "queries": []},
                                 datetime(2026, 11, 29, 5, 0, tzinfo=timezone.utc), datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc))
    assert len(stories) == 10 and not errors


def test_headline_without_attack_words_from_security_outlet(settings):
    t = int(datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc).timestamp())
    hits = [hit(41, "Jaguar Land Rover halts production at UK plants", "https://therecord.media/jlr-production-halt", t)]
    pages = {"https://therecord.media/jlr-production-halt": page(
        "Jaguar Land Rover halts production at UK plants", "JLR shut down its systems after a cyberattack.",
        ["Jaguar Land Rover said a cyberattack forced it to shut down IT systems, and hackers claimed they stole data."], site="The Record")}
    summ = run(settings, parse_local("2026-11-29 08:00", "Asia/Amman"), parse_local("2026-11-30 08:00", "Asia/Amman"),
               date(2026, 11, 30), http=FakeHttp(hits, pages))
    assert summ["total"] == 1
    idx = (settings.reports_dir / "README.md").read_text()
    month = (settings.reports_dir / "2026" / "11-November" / "README.md").read_text()
    day = (settings.root / summ["md"]).read_text()
    assert "<details open>\n<summary><b>November 2026</b>" in idx and "Jaguar Land Rover" in idx
    assert "(2026-11-30.md#inc-" in month
    assert '<details id="inc-' in day and "<summary><b>1. Attack:</b> Jaguar Land Rover" in day


@pytest.mark.parametrize("title,body,outlet,ok", [
    ("Attack policy selection can make monitor evaluations misleading", "We use attacks against AI monitors in evaluations.", False, False),
    ("ARTEX, go hack yourself: How we got RCE in ARTEX", "We got remote code execution.", False, False),
    ("Jaguar Land Rover halts production at UK plants", "A cyberattack forced JLR to shut down systems; hackers stole data.", True, True),
    ("Half a Minute to Payday: Inside a Machine-Speed Workday Payroll-Diversion Campaign",
     "Stolen Workday sessions were used by attackers in a campaign that hit multiple organizations.", False, True),
])
def test_classifier_with_article_body(title, body, outlet, ok):
    assert classify(title, body, load_settings(ROOT).get("classification"), outlet).relevant is ok


@pytest.mark.parametrize("title", [
    "DWP deploys 600 extra staff with services still offline after cyber attack",
    "Jailbroken Hermes Agent Using DeepSeek Model Enables Nine-Day European Data-Theft Spree",
    "Türkiye nabs 4 suspected of hijacking X accounts of US officials, Trump Cabinet members",
    "DeepSeek Harness default data uploads raise concerns over $1M crypto theft",
])
def test_missed_in_live_run_are_now_detected(title):
    assert classify(title, "", load_settings(ROOT).get("classification")).relevant, title


def test_talks_and_videos_are_not_incidents():
    conf = load_settings(ROOT).get("classification")
    assert not classify("The Death of TTPs – Autonomous Cyber Attacks in the Wild [video]", "", conf).relevant
