"""Offline tests: run with `python -m pytest -q` (uses a saved public page, no network)."""
import csv
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tg_scraper as ts  # noqa: E402

FIXTURE = (Path(__file__).parent / "fixtures" / "channel_page.html").read_text(encoding="utf-8")


def test_parse_views():
    assert ts.parse_views("105") == 105
    assert ts.parse_views("1.2K") == 1200
    assert ts.parse_views("3.4M") == 3_400_000
    assert ts.parse_views("") is None
    assert ts.parse_views("abc") is None


def test_parse_page_fields():
    posts, before = ts.parse_page(FIXTURE)
    assert len(posts) == 20
    assert before == posts[0].post_id                     # "load more" points at the oldest post on the page
    ids = [p.post_id for p in posts]
    assert ids == sorted(ids)
    for p in posts:
        assert p.channel == "LaborXWeb3Jobs"
        assert p.url == f"https://t.me/LaborXWeb3Jobs/{p.post_id}"
        assert len(p.date_utc) == 16 and p.date_utc[4] == "-"
        assert p.views is None or p.views >= 0
    first = posts[0]
    assert "Market research assistant" in first.text
    assert "https://laborx.com/jobs/market-research-assistant-105466" in first.links
    assert "$45" in first.amounts
    assert "\n" in first.text                              # <br> kept as line breaks


def test_no_html_entities_left():
    posts, _ = ts.parse_page(FIXTURE)
    assert not any("&amp;" in p.text or "&#036;" in p.text for p in posts)


def test_money_regex():
    found = [m.group(0) for m in ts.MONEY_RE.finditer("Budget: $1,200 or 500 USDT, maybe €3k")]
    assert found == ["$1,200", "500 USDT", "€3k"]


def test_keyword_filter():
    posts, _ = ts.parse_page(FIXTURE)
    kept = ts.keyword_filter(posts, ["research"], [])
    assert kept and all("research" in p.text.lower() for p in kept)
    assert all(p.matched_keywords == ["research"] for p in kept)
    none_left = ts.keyword_filter(posts, [], ["laborx"])     # every post links to laborx
    assert none_left == [] or all("laborx" not in p.text.lower() for p in none_left)
    assert len(ts.keyword_filter(posts, [""], [""])) == len(posts)   # empty filters keep everything


class FakeResp:
    def __init__(self, text, status=200):
        self.text, self.status_code, self.headers = text, status, {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise ts.requests.HTTPError(str(self.status_code))


class FakeSession:
    """Page 1 = fixture, page 2 = empty -> scraper must stop after 2 requests."""

    def __init__(self):
        self.headers, self.calls = {}, []

    def get(self, url, params=None, timeout=None):
        self.calls.append(params)
        return FakeResp(FIXTURE if not params else "<html></html>")


def test_pagination_and_stop():
    s = FakeSession()
    f = ts.Fetcher(delay=0, session=s)
    posts = ts.scrape_channel("@LaborXWeb3Jobs", pages=5, fetcher=f)
    assert len(posts) == 20
    assert s.calls[0] is None and s.calls[1] == {"before": posts[-1].post_id}
    assert len(s.calls) == 2
    assert posts[0].post_id > posts[-1].post_id            # newest first in output


def test_since_filter():
    f = ts.Fetcher(delay=0, session=FakeSession())
    posts, _ = ts.parse_page(FIXTURE)
    cutoff = sorted(p.date_utc for p in posts)[10][:10]
    kept = ts.scrape_channel("LaborXWeb3Jobs", pages=1, since=cutoff, fetcher=f)
    assert kept and all(p.date_utc[:10] >= cutoff for p in kept)


def test_retry_on_429(monkeypatch):
    monkeypatch.setattr(ts.time, "sleep", lambda s: None)

    class S(FakeSession):
        def get(self, url, params=None, timeout=None):
            self.calls.append(1)
            return FakeResp("", 429) if len(self.calls) == 1 else FakeResp(FIXTURE)

    f = ts.Fetcher(delay=0, session=S())
    assert "tgme_widget_message" in f.get("https://t.me/s/x")


def test_outputs(tmp_path):
    posts, _ = ts.parse_page(FIXTURE)
    ts.save_csv(posts, tmp_path / "p.csv")
    ts.save_xlsx(posts, tmp_path / "p.xlsx")
    ts.save_json(posts, tmp_path / "p.json")
    rows = list(csv.DictReader((tmp_path / "p.csv").open(encoding="utf-8-sig")))
    assert len(rows) == 20 and list(rows[0].keys()) == ts.COLUMNS
    from openpyxl import load_workbook
    ws = load_workbook(tmp_path / "p.xlsx")["posts"]
    assert ws.max_row == 21 and ws["A1"].value == "channel" and ws.freeze_panes == "A2"
    assert ws.cell(row=2, column=3).hyperlink is not None


def test_cli_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(ts.requests, "Session", FakeSession)
    rc = ts.main(["LaborXWeb3Jobs", "--pages", "2", "--delay", "0", "--keywords", "research",
                  "--out", str(tmp_path / "out"), "--format", "csv", "xlsx"])
    assert rc == 0
    assert (tmp_path / "out.csv").exists() and (tmp_path / "out.xlsx").exists()
