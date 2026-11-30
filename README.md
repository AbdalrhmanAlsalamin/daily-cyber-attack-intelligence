# Daily Cyber Attack Intelligence

Every day at **08:00 Asia/Amman**, this repository reads the articles published on **[The Hacker News](https://thehackernews.com/)** in the previous 24 hours. It keeps the ones that report real cyberattacks or security incidents and merges articles about the same incident. The result is a dated report listing each attack as a **title** that expands to its **summary**. The report is committed here and emailed to you once the commit is pushed.

## 👉 [Browse the reports](reports/README.md)

Open [`reports/README.md`](reports/README.md) and use the drop-downs:

- Click a **month** to see its days.
- Click a **day** to list its attacks.
- Click an **attack** to open its summary and the link to the article.

## How it works

1. **Collect:** every article published on The Hacker News in the period. The site's Blogger feed is queried by publication date and returns the full articles and their labels; its RSS feed is merged in as a fallback. If an entry contains only a teaser, the article page is read.
2. **Classify:** an article is kept only if it reports an actual attack or incident:
   - ransomware
   - breaches and leaks
   - espionage / APT
   - phishing
   - DDoS
   - supply-chain compromise
   - exploited zero-days and RCE
   - malware and botnet campaigns
   - credential and account theft
   - crypto theft
   - attacks on companies, governments and critical infrastructure

   Webinars, sponsored "Expert Insights" posts, weekly recaps, research write-ups and vulnerability or patch news **without** evidence of exploitation are dropped.
3. **Deduplicate:**
   - Articles about the same incident are merged into one entry. The earliest article is used as the source; follow-ups are kept as related links.
   - Each incident gets a stable ID (`INC-<fingerprint>`, stored in `data/incidents.json`).
   - An incident that was already reported is **not repeated** on later days, unless an article reports a significant development: confirmation, arrests or charges, lawsuits or fines, leaked data published, impact revised, or recovery. It then appears as **"Update: …"**.
4. **Summarise:** the summary is built **only from the article**: the article's opening paragraph plus its most informative sentence about how the attack happened or its impact. Nothing is guessed.
   - Every summary starts with **[Confirmed]** (by the victim, authorities or investigators), **[Claimed / unverified]**, or **[Reported]**.
   - Under the summary are the article's publication date and the incident date *as stated in the article* (or "not stated").
   - Optional: with an `ANTHROPIC_API_KEY` secret, summaries are paraphrased by Claude from the article text only.
5. **Report, commit, email:**
   - The run writes the Markdown and CSV reports, rebuilds the drop-down pages, checks for duplicates, then commits and pushes.
   - The email is sent **only after the push succeeds**.
   - If a run fails, a failure email names the stage that failed.

## Layout

```
reports/README.md                          start page: month → day → attack drop-downs
reports/YYYY/MM-Month/README.md            month overview, collected from that month's daily reports
reports/YYYY/MM-Month/YYYY-MM-DD.md, .csv  one report per day (never overwritten)
data/incidents.json                        incident IDs, used to avoid repeating incidents
data/state.json                            last report date
config/settings.yaml                       source, filters, summary mode, daily cut-off time
src/  tests/  .github/workflows/daily-attacks.yml  requirements.txt  .env.example
```

## Setup

1. **Permissions:** the workflow only needs `contents: write`. If pushes are refused, go to **Settings → Actions → General → Workflow permissions** and select **Read and write**.
2. **Secrets** (**Settings → Secrets and variables → Actions → Repository secrets**):

   | Secret | Required | Example |
   |---|---|---|
   | `SMTP_HOST` | for email | `smtp.gmail.com` |
   | `SMTP_PORT` | for email | `587` (STARTTLS) or `465` (SSL) |
   | `SMTP_USERNAME` | for email | SMTP login |
   | `SMTP_PASSWORD` | for email | **Gmail:** an [App Password](https://myaccount.google.com/apppasswords) |
   | `EMAIL_FROM` | optional | defaults to `SMTP_USERNAME` |
   | `EMAIL_TO` | for email | comma-separated recipients |
   | `SMTP_SECURITY` | optional | `starttls` / `ssl` / `none` |
   | `ANTHROPIC_API_KEY` | optional | paraphrased summaries |

3. **Test email:** **Actions → Daily Cyber Attack Intelligence → Run workflow → mode `test-email`**.

## Running

- **Automatic:** every day at 08:00 Asia/Amman. The cron is `0 5 * * *` UTC, because Jordan uses UTC+3 all year. Each run covers **[yesterday 08:00, today 08:00)** Amman time.
- **Manual (Actions → Run workflow):**
  - `daily`: optionally with a `report_date`.
  - `range`: `start`/`end` as `YYYY-MM-DD HH:MM` (Amman time) or `now`. The first report used this, from `2026-11-29 00:00` to `now`.
  - `test-email`
- **Locally:**
  ```bash
  pip install -r requirements.txt && cp .env.example .env
  python -m pytest -q
  python -m src.main run --mode range --start "2026-11-29 00:00" --end now
  python -m src.main run --mode daily
  ```

Reports are never overwritten. Running a date again is refused. With `force`, an extra `YYYY-MM-DD-rev2` file is written and the start page shows the latest revision.

## Troubleshooting

| Problem | Fix |
|---|---|
| `535 Authentication unsuccessful` (Outlook / Microsoft 365) | Microsoft blocks password logins for SMTP on most accounts. Use Gmail with an App Password, or ask your admin to enable *Authenticated SMTP* for the mailbox. |
| "Email is not configured" | The secrets aren't reaching the workflow. Check they're **Repository secrets** with the exact names above. |
| A report shows "Source issues" | One of the feeds failed. The other feed is still used, and the run continues. |
| Guard step says `should_run=false` | Expected for the backup 04:00 UTC trigger, and when today's report already exists. |
| An attack was missed or a non-attack was included | Tune `classification` in `config/settings.yaml`. |
