#!/usr/bin/env python3
"""Telegram public channel scraper (no login, no API key).

Reads the public web preview of a channel (https://t.me/s/<channel>), walks back
through older pages, and saves posts to CSV / Excel (Google-Sheets ready).

Examples:
  python tg_scraper.py LaborXWeb3Jobs --pages 3
  python tg_scraper.py LaborXWeb3Jobs --pages 10 --keywords python,bot,scraper --since 2026-11-01
  python tg_scraper.py channel1 channel2 --out data/jobs --format csv xlsx json
"""
from __future__ import annotations

import argparse
import csv
import html as htmllib
import json
import logging
import os
import random
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://t.me/s/{channel}"
USER_AGENT = "Mozilla/5.0 (compatible; tg-public-scraper/1.0; +https://github.com/)"
log = logging.getLogger("tg_scraper")

MONEY_RE = re.compile(r"(?:[$€£]\s?\d[\d,]*(?:\.\d+)?(?:\s?[kK])?)|(?:\d[\d,]*(?:\.\d+)?\s?(?:USDT|USDC|USD|EUR|BTC|ETH)\b)")


@dataclass
class Post:
    channel: str
    post_id: int
    url: str
    date_utc: str
    text: str
    views: int | None
    links: list[str] = field(default_factory=list)
    amounts: list[str] = field(default_factory=list)
    has_media: bool = False
    matched_keywords: list[str] = field(default_factory=list)

    def row(self) -> dict:
        d = asdict(self)
        d["links"] = " | ".join(self.links)
        d["amounts"] = " | ".join(self.amounts)
        d["matched_keywords"] = ", ".join(self.matched_keywords)
        return d


COLUMNS = ["channel", "post_id", "url", "date_utc", "views", "amounts", "matched_keywords",
           "has_media", "text", "links"]


# ------------------------------------------------------------------ parsing
def parse_views(s: str | None) -> int | None:
    """'105' -> 105, '1.2K' -> 1200, '3.4M' -> 3400000."""
    if not s:
        return None
    s = s.strip().upper().replace(",", "")
    mult = 1
    if s.endswith("K"):
        mult, s = 1_000, s[:-1]
    elif s.endswith("M"):
        mult, s = 1_000_000, s[:-1]
    try:
        return int(round(float(s) * mult))
    except ValueError:
        return None


def parse_page(html: str) -> tuple[list[Post], int | None]:
    """Return posts on one preview page (oldest first) and the 'before' id for the next older page."""
    soup = BeautifulSoup(html, "html.parser")
    posts: list[Post] = []
    for msg in soup.select("div.tgme_widget_message[data-post]"):
        ref = msg["data-post"]                          # "Channel/12345"
        channel, _, pid = ref.partition("/")
        if not pid.isdigit():
            continue
        text_el = msg.select_one(".tgme_widget_message_text")
        if text_el:
            for br in text_el.find_all("br"):
                br.replace_with("\n")
            for emo in text_el.select("i.emoji"):      # keep the emoji char, drop the image wrapper
                emo.replace_with(emo.get_text())
            text = htmllib.unescape(text_el.get_text()).strip()   # channel previews are sometimes double-escaped
            links = [a["href"] for a in text_el.find_all("a", href=True)
                     if a["href"].startswith("http")]
        else:
            text, links = "", []
        t = msg.select_one("time[datetime]")
        date = ""
        if t:
            date = datetime.fromisoformat(t["datetime"]).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")
        views = parse_views((msg.select_one(".tgme_widget_message_views") or {}).get_text()
                            if msg.select_one(".tgme_widget_message_views") else None)
        has_media = bool(msg.select_one(".tgme_widget_message_photo_wrap, .tgme_widget_message_video_player,"
                                        " .tgme_widget_message_document"))
        posts.append(Post(channel=channel, post_id=int(pid), url=f"https://t.me/{channel}/{pid}",
                          date_utc=date, text=text, views=views, links=list(dict.fromkeys(links)),
                          amounts=list(dict.fromkeys(m.group(0).strip() for m in MONEY_RE.finditer(text))),
                          has_media=has_media))
    more = soup.select_one("a.tme_messages_more[data-before]")
    before = int(more["data-before"]) if more and more["data-before"].isdigit() else None
    return posts, before


def keyword_filter(posts: list[Post], include: list[str], exclude: list[str]) -> list[Post]:
    inc = [k.lower() for k in include if k.strip()]
    exc = [k.lower() for k in exclude if k.strip()]
    out = []
    for p in posts:
        low = p.text.lower()
        if any(k in low for k in exc):
            continue
        hits = [k for k in inc if k in low]
        if inc and not hits:
            continue
        p.matched_keywords = hits
        out.append(p)
    return out


# ------------------------------------------------------------------ fetching
class Fetcher:
    """Polite HTTP client: fixed delay + jitter between requests, retries with backoff, honours Retry-After."""

    def __init__(self, delay: float = 2.0, retries: int = 3, timeout: int = 20, session=None):
        self.delay, self.retries, self.timeout = delay, retries, timeout
        self.s = session or requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        self._last = 0.0

    def get(self, url: str, params=None) -> str:
        for attempt in range(1, self.retries + 1):
            wait = self.delay + random.uniform(0, self.delay / 2) - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            try:
                r = self.s.get(url, params=params, timeout=self.timeout)
                if r.status_code == 429:
                    ra = int(r.headers.get("Retry-After", "30"))
                    log.warning("429 rate limited - waiting %ss", ra)
                    time.sleep(min(ra, 300))
                    continue
                r.raise_for_status()
                return r.text
            except requests.RequestException as e:
                log.warning("request failed (%s) attempt %d/%d", e, attempt, self.retries)
                time.sleep(2 ** attempt)
        raise RuntimeError(f"giving up on {url}")


def scrape_channel(channel: str, pages: int = 1, since: str | None = None, fetcher: Fetcher | None = None) -> list[Post]:
    fetcher = fetcher or Fetcher()
    channel = channel.lstrip("@").strip("/").split("/")[-1]
    url = BASE_URL.format(channel=channel)
    seen: dict[int, Post] = {}
    before = None
    for page in range(1, pages + 1):
        html = fetcher.get(url, params={"before": before} if before else None)
        posts, nxt = parse_page(html)
        if not posts:
            if page == 1:
                log.warning("@%s: no public posts found (private channel or preview disabled?)", channel)
            break
        for p in posts:
            seen[p.post_id] = p
        log.info("@%s page %d: %d posts (ids %d-%d)", channel, page, len(posts), posts[0].post_id, posts[-1].post_id)
        if since and posts[0].date_utc and posts[0].date_utc[:10] < since:
            break
        if not nxt or nxt == before:
            break
        before = nxt
    out = sorted(seen.values(), key=lambda p: p.post_id, reverse=True)
    if since:
        out = [p for p in out if p.date_utc[:10] >= since]
    return out


# ------------------------------------------------------------------ output
def save_csv(posts: list[Post], path: Path):
    with path.open("w", newline="", encoding="utf-8-sig") as f:   # BOM -> opens cleanly in Excel / Sheets
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        for p in posts:
            w.writerow(p.row())


def save_json(posts: list[Post], path: Path):
    path.write_text(json.dumps([asdict(p) for p in posts], ensure_ascii=False, indent=2), encoding="utf-8")


def save_xlsx(posts: list[Post], path: Path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "posts"
    ws.append(COLUMNS)
    for p in posts:
        r = p.row()
        ws.append([r[c] for c in COLUMNS])
    widths = {"channel": 16, "post_id": 9, "url": 34, "date_utc": 17, "views": 8, "amounts": 14,
              "matched_keywords": 18, "has_media": 10, "text": 70, "links": 45}
    for i, c in enumerate(COLUMNS, 1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2B5797")
        ws.column_dimensions[get_column_letter(i)].width = widths.get(c, 14)
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=COLUMNS[cell.column - 1] in ("text", "links"))
        url_cell = row[COLUMNS.index("url")]
        url_cell.hyperlink = url_cell.value
        url_cell.font = Font(color="0563C1", underline="single")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.page_setup.orientation = "landscape"          # prints / exports to PDF on one page width
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.gridLines = True
    wb.save(path)


# ------------------------------------------------------------------ CLI
def main(argv=None):
    ap = argparse.ArgumentParser(description="Scrape public Telegram channel previews (t.me/s/<channel>) to CSV/Excel.")
    ap.add_argument("channels", nargs="+", help="channel usernames, e.g. LaborXWeb3Jobs or @LaborXWeb3Jobs")
    ap.add_argument("--pages", type=int, default=1, help="pages per channel (~20 posts each), default 1")
    ap.add_argument("--since", help="only posts on/after this date (YYYY-MM-DD, UTC)")
    ap.add_argument("--keywords", default="", help="comma-separated; keep posts containing ANY of them")
    ap.add_argument("--exclude", default="", help="comma-separated; drop posts containing any of them")
    ap.add_argument("--delay", type=float, default=float(os.environ.get("TG_SCRAPER_DELAY", "2.0")),
                    help="seconds between requests (default 2.0, or TG_SCRAPER_DELAY env)")
    ap.add_argument("--out", default="output/posts", help="output path without extension")
    ap.add_argument("--format", nargs="+", default=["csv", "xlsx"], choices=["csv", "xlsx", "json"])
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    fetcher = Fetcher(delay=a.delay)
    allposts: list[Post] = []
    for ch in a.channels:
        try:
            allposts += scrape_channel(ch, a.pages, a.since, fetcher)
        except Exception as e:
            log.error("@%s failed: %s", ch, e)
    total = len(allposts)
    allposts = keyword_filter(allposts, a.keywords.split(","), a.exclude.split(","))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    for fmt in a.format:
        path = out.with_suffix("." + fmt)
        {"csv": save_csv, "xlsx": save_xlsx, "json": save_json}[fmt](allposts, path)
        log.info("saved %s", path)
    print(f"done: {total} posts scraped, {len(allposts)} kept after filters")
    return 0 if total else 1


if __name__ == "__main__":
    sys.exit(main())
