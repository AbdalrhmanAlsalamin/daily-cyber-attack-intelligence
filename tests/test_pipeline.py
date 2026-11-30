"""Offline end-to-end tests with a fake The Hacker News feed."""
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
BLOGGER = "https://thehackernews.com/feeds/posts/default"
RSS = "https://feeds.feedburner.com/TheHackersNews"


class Resp:
    def __init__(self, body, ctype="application/atom+xml"):
        self.text = body
        self.headers = {"Content-Type": ctype}


def entry(title, slug, published, paras, labels=("Cyber Attack",)):
    body = "".join(f"<p>{p}</p>" for p in paras).replace("<", "&lt;").replace(">", "&gt;")
    cats = "".join(f'<category scheme="http://www.blogger.com/atom/ns#" term="{l}"/>' for l in labels)
    return (f"<entry><published>{published}</published><title type='text'>{title}</title>{cats}"
            f"<content type='html'>{body}</content>"
            f"<link rel='alternate' type='text/html' href='https://thehackernews.com/2026/11/{slug}.html'/></entry>")


def feed(entries):
    return "<?xml version='1.0' encoding='UTF-8'?><feed xmlns='http://www.w3.org/2005/Atom'>" + "".join(entries) + "</feed>"


class FakeHttp:
    def __init__(self, entries, rss="<rss><channel></channel></rss>", blogger_down=False):
        self.entries, self.rss, self.blogger_down, self.calls = entries, rss, blogger_down, []

    def get(self, url, params=None, **kw):
        self.calls.append((url, params))
        if url.startswith(BLOGGER):
            if self.blogger_down:
                raise HttpError("HTTP 503 from blogger", 503)
            return Resp(feed(self.entries))
        if url.startswith(RSS):
            return Resp(self.rss, "application/rss+xml")
        raise HttpError(f"HTTP 404 from {url}", 404)


LONG = " The company said the investigation is ongoing and it has notified the affected customers and regulators about the incident."

ENTRIES = [
    entry("Ransomware Attack Disrupts Acme Hospital Network", "acme-hospital-ransomware", "2026-11-29T09:00:00+00:00",
          ["Acme Hospital confirmed in a statement that a ransomware attack on Thursday encrypted servers and disrupted patient care systems." + LONG,
           "The attackers gained access through a compromised VPN account, according to the hospital."]),
    entry("Acme Hospital Ransomware Attack Forces Ambulance Diversions", "acme-ambulance", "2026-11-29T15:00:00+00:00",
          ["Acme Hospital is diverting ambulances after the ransomware attack took systems offline since Thursday." + LONG]),
    entry("Critical Flaw in FooLib Enables Remote Code Execution", "foolib-flaw", "2026-11-29T10:00:00+00:00",
          ["Researchers found a remote code execution flaw in FooLib; a patch is available and there is no evidence of exploitation." + LONG],
          labels=("Vulnerability",)),
    entry("[Webinar] Stop Ransomware Before It Starts", "webinar", "2026-11-29T11:00:00+00:00",
          ["Join our webinar about ransomware defense." + LONG], labels=("Webinar",)),
    entry("Hackers Claim Breach of MegaCorp, Leak 10M Records", "megacorp-claim", "2026-11-29T16:00:00+00:00",
          ["A threat actor claims to have breached MegaCorp and leaked 10 million customer records on a leak site; MegaCorp has not confirmed the incident." + LONG]),
    entry("Chinese Hackers Exploit Ivanti Zero-Day to Breach Government Agencies", "ivanti-zero-day", "2026-11-30T04:00:00+00:00",
          ["A China-linked espionage group exploited an Ivanti zero-day to breach several government agencies since early November, investigators said." + LONG]),
    entry("Old story outside the period: ransomware hits Example Co", "old-story", "2026-11-27T04:00:00+00:00",
          ["Example Co was hit by ransomware last week and systems were encrypted." + LONG]),
]


@pytest.fixture()
def settings(tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    s = load_settings(tmp_path)
    s.raw["summary"]["mode"] = "extractive"
    return s


def window():
    return parse_local("2026-11-29 00:00", "Asia/Amman"), parse_local("2026-11-30 15:00", "Asia/Amman")


def test_thn_initial_run(settings):
    summ = run(settings, *window(), date(2026, 11, 30), http=FakeHttp(ENTRIES))
    titles = [i["title"] for i in summ["incidents"]]
    assert summ["total"] == 3, titles                      # Acme (2 articles merged), MegaCorp, Ivanti
    assert not any("FooLib" in t or "Webinar" in t or "Old story" in t for t in titles)
    rows = list(csv.DictReader((settings.root / summ["csv"]).open()))
    acme = next(r for r in rows if "Acme" in r["Attack"])
    assert acme["Status"] == "Confirmed" and acme["Incident Date (as stated)"] == "on Thursday"
    assert acme["Primary Source"].endswith("acme-hospital-ransomware.html") and "acme-ambulance" in acme["Other Sources"]
    mega = next(r for r in rows if "MegaCorp" in r["Attack"])
    assert mega["Status"] == "Claimed / unverified"
    md = (settings.root / summ["md"]).read_text()
    assert summ["md"].endswith("reports/2026/11-November/2026-11-30.md")
    assert "<summary><b>1. Attack:</b>" in md and "**Summary:** [" in md and "Read the article" in md
    assert "Incident ID" not in md                          # only title + summary (+ source) are displayed
    idx = (settings.reports_dir / "README.md").read_text()
    assert "The Hacker News" in idx and "<details open>" in idx


def test_rss_fallback_when_blogger_feed_fails(settings):
    rss = ("<rss><channel><item><title>Hackers Breach Example Bank in Cyber Attack</title>"
           "<link>https://thehackernews.com/2026/11/example-bank.html</link><pubDate>Sun, 29 Nov 2026 12:00:00 GMT</pubDate>"
           "<description>Example Bank confirmed hackers breached its network and stole customer data." + LONG + "</description></item></channel></rss>")
    summ = run(settings, *window(), date(2026, 11, 30), http=FakeHttp([], rss=rss, blogger_down=True))
    assert summ["total"] == 1 and summ["stats"]["errors"]


def test_next_day_skips_repeats(settings):
    run(settings, *window(), date(2026, 11, 30), http=FakeHttp(ENTRIES))
    day2 = ENTRIES + [
        entry("MegaCorp Confirms Breach After Hackers Leaked Customer Data", "megacorp-confirms", "2026-11-30T10:00:00+00:00",
              ["MegaCorp confirmed that hackers stole customer data in a breach disclosed on Sunday." + LONG]),
        entry("Acme Hospital Ransomware Attack: Systems Still Offline", "acme-still-offline", "2026-11-30T11:00:00+00:00",
              ["Acme Hospital systems remain offline after the ransomware attack." + LONG]),
    ]
    start, end = daily_window(settings, date(2026, 12, 1))
    summ = run(settings, start, end, date(2026, 12, 1), http=FakeHttp(day2))
    titles = [i["title"] for i in summ["incidents"]]
    assert any(t.startswith("Update: ") and "MegaCorp" in t for t in titles)
    assert not any("Acme" in t for t in titles)
    assert summ["md"].endswith("reports/2026/12-December/2026-12-01.md")


def test_reports_never_overwritten(settings):
    first = run(settings, *window(), date(2026, 11, 30), http=FakeHttp(ENTRIES))
    before = (settings.root / first["md"]).read_text()
    with pytest.raises(ReportExistsError):
        run(settings, *window(), date(2026, 11, 30), http=FakeHttp(ENTRIES))
    assert (settings.root / first["md"]).read_text() == before


def test_window_and_timezone(settings):
    s, e = daily_window(settings, date(2026, 12, 1))
    assert s.isoformat() == "2026-11-30T05:00:00+00:00" and e.isoformat() == "2026-12-01T05:00:00+00:00"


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


def test_hedged_and_account_access():
    conf = load_settings(ROOT).get("classification")
    assert classify("College Board says hackers likely used AI to access student accounts", "", conf).relevant
    assert status_of("DeepSeek Harness uploads raise concerns over $1M crypto theft",
                     "A suspected key leak was linked to losses. The founder disclosed that ...") == "Reported"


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


def test_summary_does_not_repeat_the_lede(settings):
    summ = run(settings, *window(), date(2026, 11, 30), http=FakeHttp(ENTRIES))
    for inc in summ["incidents"]:
        first = inc["summary"].split(". ")[0]
        assert inc["summary"].count(first) == 1, inc["summary"]


@pytest.mark.parametrize("title,body,ok", [
    ("Critical Erlang/OTP TLS Flaw Could Let Attackers Impersonate Servers and Intercept Encrypted Traffic",
     "A critical security flaw has been disclosed in the Erlang/OTP TLS client implementation that an attacker could exploit.", False),
    ("Critical RubyGems Flaw Could Have Let Any Gem Publisher Run Code on the Registry", "The flaw was fixed.", False),
    ("ThreatBook Kills Open-Source Version of CyberStrikeAI After Hackers Use It to Automate Attacks",
     "Threat actors abused the tool to automate attacks against organizations.", True),
    ("Android Malware Targets 182 Banks and Uses AI to Find Victims With the Most Money",
     "The banking malware impersonates 182 banks to steal credentials from victims.", True),
    ("Hackers Exploit Critical Fortinet Flaw to Breach Firewalls", "The flaw has been exploited in the wild.", True),
])
def test_thn_live_headlines(title, body, ok):
    assert classify(title, body, load_settings(ROOT).get("classification"), True).relevant is ok


def test_flaw_disclosure_is_not_confirmed_attack():
    assert status_of("Critical Erlang/OTP TLS Flaw", "A critical security flaw has been disclosed in the Erlang TLS client.") == "Reported"


def test_summary_uses_whole_sentences():
    from src.summarize import extractive
    out = extractive("Acme breach", "Acme was breached by hackers. Data of 1M users was stolen.",
                     'Attackers used phishing to steal Acme credentials and then exfiltrated data. "An Acme client configured with full', 300)
    assert out.endswith(".") and '"An Acme' not in out


def test_lede_without_paragraph_markup_keeps_whole_sentences():
    from src.thn import _lede
    html = ("Researchers disclosed a banking malware that impersonates 182 banks across 56 countries. "
            "The findings detail a commercial malware offering for remote access and fraud.<br><br>More text follows here. " * 3)
    lede = _lede(html)
    assert lede.endswith("fraud.") or lede.endswith("countries.") or lede.endswith("here.")
    assert "for remote." not in lede


def test_teaser_fragment_is_dropped():
    from src.thn import _whole_sentences
    t = ("ThreatBook said it's discontinuing the tool following its abuse by threat actors. "
         "\"The platform has been removed from GitHub,\" ThreatBook said in a")
    assert _whole_sentences(t, 3) == "ThreatBook said it's discontinuing the tool following its abuse by threat actors."


def test_article_body_from_container_without_paragraphs():
    from src.article import _body_text
    body = "Hackers breached Example Corp and stole data from 2 million customers. " * 10
    html = f"<html><body><div class='articlebody clear cf' id='articlebody'>{body}<br><br>More facts.</div><div class='sidebar'>Subscribe now</div></body></html>"
    text = _body_text(html)
    assert "stole data" in text and "Subscribe" not in text


def test_negated_exploitation_is_not_an_attack():
    conf = load_settings(ROOT).get("classification")
    body = "A critical flaw could let attackers intercept traffic. There is no evidence that the flaw has been exploited in the wild."
    assert not classify("Critical Erlang/OTP TLS Flaw Could Let Attackers Impersonate Servers", body, conf, True).relevant


def test_byline_header_is_removed():
    from src.thn import _strip_header
    art = "Ravie Lakshmanan  Nov 30, 2026 Network Security / Vulnerability A critical security flaw has been disclosed in Erlang."
    assert _strip_header(art, "A critical security flaw has been disclosed").startswith("A critical")
    assert _strip_header(art, "", ["Network Security", "Vulnerability"]).startswith("A critical")


def test_exploitation_of_an_older_cve_does_not_count():
    conf = load_settings(ROOT).get("classification")
    body = ("A critical flaw tracked as CVE-2026-124286 could let attackers intercept traffic. "
            "Following the public disclosure of CVE-2025-32433, the vulnerability came under active exploitation.")
    assert not classify("Critical Erlang/OTP TLS Flaw Could Let Attackers Impersonate Servers", body, conf, True).relevant
    assert classify("Critical Erlang/OTP TLS Flaw Under Attack", "CVE-2026-124286 has been exploited in the wild.", conf, True).relevant
