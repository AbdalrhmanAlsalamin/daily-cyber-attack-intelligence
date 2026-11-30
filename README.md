# Daily Cyber Attack Intelligence

Every day at **08:00 Asia/Amman**, this repository checks Hacker News for reports of real cyberattacks published over the previous 24 hours. It merges duplicate coverage into unique incidents and writes a dated report. Each incident gets only an **Attack** title, a **Summary** and its **source links**. The workflow commits the report and emails it to you once the commit is pushed.

## 👉 [Browse the reports](reports/README.md)

Open [`reports/README.md`](reports/README.md) and use the drop-downs: click a month to see its days, then a day to list its attacks. Each attack title links to its entry in the daily report, where the attack itself is a drop-down that expands to its summary and sources. Each month folder also has an overview page built from its daily reports.

## How it works

1. **Collect (complete scan):** **every** story posted to Hacker News in the collection period is downloaded from the [Algolia HN API](https://hn.algolia.com/api), usually 1,500–2,500 a day. The period is fetched in 3-hour slices; a slice with more stories than the API returns in one request (1,000) is split automatically, so nothing is cut off. About 30 keyword searches (ransomware, data breach, APT, phishing, DDoS, supply chain attack, zero-day, malware, account takeover and more) run as an extra safety net. Every story is then classified locally, so coverage does not depend on keyword matching.
2. **Classify:** a story is kept only if it names an attack category **and** contains evidence that an attack actually happened (hacked, breached, stolen, exploited, encrypted, disrupted…). The following are dropped:
   - tutorials, announcements, adverts and Show/Ask HN posts
   - vulnerability disclosures or patches **without** evidence of exploitation or an attack
3. **Read the source:** the linked article is fetched to confirm the classification and extract the facts. This includes the publisher's own publication date, which is kept separate from the incident date. Stories from security news outlets (`article.always_read_domains`) are always read in full. That way, headlines without attack words, such as "Jaguar Land Rover halts production", are still caught when the article reports a cyberattack.
4. **Deduplicate:**
   - **Within a day:** stories are merged into one incident when they share the same link (after removing tracking parameters, `www` and AMP pages), have near-identical titles, or share distinctive names (victim, product, threat group) together with title overlap. Generic words such as "hospital", "ransomware" or country names don't count as distinctive names, so two separate attacks are never merged just because both are "ransomware on a hospital".
   - **Across days:** every reported incident gets a stable identifier (`INC-<fingerprint>`) stored in `data/incidents.json`. An incident that was already reported is left out of later reports, unless new coverage shows a significant development: confirmation, arrests or charges, lawsuits or fines, data published, impact revised, recovery. In that case it appears as **"Update: …"** with the same incident ID.
   - **Primary source:** an original, credible outlet (list in `config/settings.yaml`) is preferred. The other outlets' links are kept.
5. **Summarise:** the summary is built **only from the source**:
   - **Default (no API key):** the publisher's own description plus the most informative sentence(s) about what happened, how, and the impact. If an article can't be retrieved, the entry says only the headline is available. Nothing is guessed.
   - **Optional:** with the `ANTHROPIC_API_KEY` secret, Claude writes a paraphrased summary from the article text only, and double-checks that the story is an actual attack. Any API problem falls back to the default.
   - Each summary starts with a **status**: **Confirmed** (by the victim, authorities or investigators), **Claimed / unverified**, or **Reported**. It ends with the **article publication date** and the **incident date as stated in the source** (or "not stated").
6. **Report, commit, email:** the run writes the Markdown and CSV reports, validates them (no duplicate incidents or links), commits and pushes. The email is sent only after the push succeeds. If a run fails, a failure email names the failed stage.

## Repository layout

```
README.md
config/settings.yaml          search keywords, filters, credible outlets, summary mode, cutoff time
reports/README.md             start page: drop-down per month → per day → attacks
reports/YYYY/MM-Month/README.md   month overview, built from that month's daily reports
reports/YYYY/MM-Month/YYYY-MM-DD.md / .csv   one report per day (never overwritten; a corrected run adds -rev2)
data/incidents.json           incident identifiers/fingerprints for cross-day deduplication
data/state.json               last report date / period
src/                          hn.py · classify.py · article.py · dedup.py · summarize.py · report.py · pipeline.py · main.py
tests/                        offline end-to-end tests (run before every report)
requirements.txt  .env.example
.github/workflows/daily-attacks.yml
```

## Setup

1. **Permissions:** the workflow requests only `contents: write`. If pushes are refused, open **Settings → Actions → General → Workflow permissions** and choose *Read and write permissions*.
2. **Secrets:** add these under **Settings → Secrets and variables → Actions → *Repository secrets*** (not *Variables*, not an *Environment*):

   | Secret | Required | Example |
   |---|---|---|
   | `SMTP_HOST` | for email | `smtp.gmail.com` |
   | `SMTP_PORT` | for email | `587` (STARTTLS) or `465` (SSL) |
   | `SMTP_USERNAME` | for email | your SMTP login |
   | `SMTP_PASSWORD` | for email | **Gmail:** an [App Password](https://myaccount.google.com/apppasswords), not your account password |
   | `EMAIL_FROM` | optional | defaults to `SMTP_USERNAME` |
   | `EMAIL_TO` | for email | one or more addresses, comma-separated |
   | `SMTP_SECURITY` | optional | `starttls` / `ssl` / `none` |
   | `ANTHROPIC_API_KEY` | optional | better summaries (paid API usage) |

   The Hacker News API needs no key.
3. **Test email:** go to **Actions → Daily Cyber Attack Intelligence → Run workflow → mode `test-email`**.

## Running

- **Automatic:** daily at 08:00 Asia/Amman. The cron is `0 5 * * *` UTC, because Jordan uses UTC+3 all year. Each run covers **[yesterday 08:00, today 08:00) Asia/Amman** and writes `reports/YYYY/MM-Month/YYYY-MM-DD.md` and `.csv`.
- **Manual (Actions → Run workflow):**
  - `daily`: optionally with `report_date`.
  - `range`: `start` / `end` as `YYYY-MM-DD HH:MM` in Amman time, or `now`. The initial report was produced this way, with `start = 2026-11-29 08:00` and `end = now`.
  - `test-email`
- **Locally:**
  ```bash
  pip install -r requirements.txt && cp .env.example .env
  python -m pytest -q
  python -m src.main run --mode daily
  python -m src.main run --mode range --start "2026-11-29 08:00" --end now
  python -m src.main notify --kind test
  ```

Historical reports are **never overwritten**. Running a date again is refused. With `force`, an additional `YYYY-MM-DD-rev2.md` is written instead, and the original stays untouched.

## Troubleshooting

| Problem | Fix |
|---|---|
| Guard step says `should_run=false` | Expected for the 04:00 UTC trigger (a safety net in case Jordan reintroduces UTC+4), and when today's report already exists. |
| No email; log says "Email is not configured" | The secrets aren't reaching the workflow. Check they're **Repository secrets** with the exact names above, then run `test-email`. |
| Gmail `535 Authentication failed` | Use an App Password (2-Step Verification must be on). |
| `A report for … already exists` | Reports are never overwritten. Use `force` for an extra revision file. |
| An article shows "Only the headline is available" | The site blocked or failed the request (paywall, bot protection). The incident stays, without guessed details. |
| Push rejected | The workflow rebases and retries 3 times, and runs never overlap. For permission errors, see Setup step 1. |
| An attack was missed or a non-attack was included | Adjust `hacker_news.queries` and `classification` in `config/settings.yaml`. Coverage is limited to what is posted on Hacker News. |

## Limitations

- **Coverage:** only what appears on Hacker News is covered. Most major incidents are posted there, but not all of them.
- **Default summaries:** without the API key, summaries are extracts from the article, so wording comes from the publisher. Set `ANTHROPIC_API_KEY` for paraphrased summaries.
- **Accuracy:** classification and deduplication are rule-based. They are tuned to avoid false merges, so occasionally two reports of one incident may appear separately.
