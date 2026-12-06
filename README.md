# Telegram Channel Scraper (public previews, no login)

Turn any **public Telegram channel** into a clean **CSV / Excel / Google-Sheets-ready** table: date, text, views, links, money amounts, with keyword filters. No Telegram account, no API key, no phone number.

![Excel output](docs/excel-output.png)

## Problem it solves
Job boards, deal channels, news and signal channels post hundreds of messages a week. Reading them by hand is slow, and Telegram has no export button for channels you don't own. This tool collects the posts into a spreadsheet you can sort, filter, share or feed into another script.

## Features
- Reads the official public web preview `https://t.me/s/<channel>`, so **no login and no account risk**
- Walks back through older posts page by page (`--pages`, ~20 posts per page) and stops on its own at the end
- Fields: `channel, post_id, url, date_utc, views, amounts, matched_keywords, has_media, text, links`
- **Keyword include / exclude filters** (`--keywords python,bot --exclude unpaid`)
- `--since YYYY-MM-DD` to keep only recent posts
- Detects money amounts in text (`$100`, `€3k`, `500 USDT`) into their own column
- Views like `1.2K` turned into real numbers (1200)
- Outputs: **CSV** (UTF-8 with BOM, opens cleanly in Excel and Google Sheets), **Excel** (bold header, frozen first row, autofilter, clickable links, print-ready) and **JSON**
- Several channels in one run
- **Polite by default:** 2 s delay + random jitter between requests, retries with backoff, honours `429 Retry-After`

## How to run
Requirements: Python 3.10+.
```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python tg_scraper.py LaborXWeb3Jobs --pages 3
python tg_scraper.py LaborXWeb3Jobs --pages 3 --keywords python,bot,scrap,telegram,automation,excel \
       --out output/python_jobs
python tg_scraper.py channel_one channel_two --since 2026-11-01 --format csv xlsx json
```
Google Sheets: *File → Import → Upload* the CSV (or open the .xlsx directly).

| Option | Meaning |
|---|---|
| `--pages N` | pages per channel (~20 posts each), default 1 |
| `--since DATE` | only posts on/after DATE (UTC) |
| `--keywords a,b` | keep posts containing any keyword (case-insensitive) |
| `--exclude a,b` | drop posts containing any of these |
| `--delay S` | seconds between requests (default 2.0) |
| `--out PATH` | output path without extension (default `output/posts`) |
| `--format ...` | any of `csv xlsx json` (default `csv xlsx`) |

## Sample output
Real run on the public channel **@LaborXWeb3Jobs** (60 posts, then filtered to 6 Python/Telegram-related job posts):

![Terminal run](docs/terminal-run.png)

Files in [`sample_output/`](sample_output/): `laborx_all.csv/.xlsx` (60 posts) and `laborx_python_jobs.csv/.xlsx` (6 posts). Note the run shows one automatic retry after a dropped connection.

```csv
channel,post_id,url,date_utc,views,amounts,matched_keywords,has_media,text,links
LaborXWeb3Jobs,17259,https://t.me/LaborXWeb3Jobs/17259,2026-12-02 16:03,77,$100,"python, automation, excel",False,"🌟 Freelance Opportunity: Python Developer for Excel Data Automation ...",https://laborx.com/jobs/python-developer-for-excel-data-automation-105772
```

## Tests
```bash
python -m pytest -q      # 10 offline tests, uses a saved public page in tests/fixtures (no network)
```
Covers: HTML parsing of all fields, line breaks and HTML entities, views parsing, money regex, keyword include/exclude, `--since`, pagination and stop condition, retry on HTTP 429, CSV/XLSX/JSON output, CLI end-to-end.

## Limits (honest)
- Works only for **public** channels that have the web preview enabled; private groups/channels are not accessible (by design).
- Telegram may change the preview HTML; the parser is isolated in `parse_page()` so it is a one-function fix.
- Please keep the delay and scrape responsibly; respect Telegram's terms and the channel owner's content.

## Tech stack
Python 3, requests, BeautifulSoup4, openpyxl, pytest.

## License
MIT © 2026 Mikel
