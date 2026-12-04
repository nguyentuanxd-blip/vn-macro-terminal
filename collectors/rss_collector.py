"""
RSS & Google News Collector (Fault-Isolated):
- Official VN/Global RSS: VnEconomy, CafeF, Vietstock, CNBC Economy
- 6 Specialized Google News RSS topics (VN & EN)
- Title/URL deduplication, deterministic news_id, authentic link preserved in Python
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
import urllib.parse
from typing import Any

import feedparser
import requests

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
}

OFFICIAL_RSS_FEEDS = [
    ("VnEconomy", "https://vneconomy.vn/tai-chinh.rss"),
    ("VnEconomy", "https://vneconomy.vn/tieu-diem.rss"),
    ("CafeF", "https://cafef.vn/vi-mo-dau-tu.rss"),
    ("CafeF", "https://cafef.vn/tai-chinh-ngan-hang.rss"),
    ("Vietstock", "https://vietstock.vn/761/kinh-te/vi-mo.rss"),
    ("CNBC Economy", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
]

DISABLED_FEEDS = [("Báo Chính phủ", "https://baochinhphu.vn/rss/kinh-te.rss", "HTTP_404")]

GOOGLE_NEWS_TOPICS = [
    ("Google News VN", "lãi suất liên ngân hàng OMO tín phiếu NHNN", "vi", "VN", "VN:vi"),
    ("Google News VN", "tỷ giá USD VND Fed lãi suất Mỹ", "vi", "VN", "VN:vi"),
    ("Google News VN", "đầu tư công chính sách bất động sản tín dụng", "vi", "VN", "VN:vi"),
    ("Google News VN", "giá thép HRC quặng sắt than cốc", "vi", "VN", "VN:vi"),
    ("Google News VN", "giá phân bón ure dầu Brent cước vận tải biển Drewry", "vi", "VN", "VN:vi"),
    ("Google News Global", "US tariffs Vietnam China trade policy economy", "en-US", "US", "US:en"),
]


def _clean_html(text: str) -> str:
    clean = re.sub(r"<[^>]+>", " ", text or "")
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean


def _fetch_feed(source_name: str, url: str, limit: int = 10) -> tuple[list[dict[str, str]], dict]:
    started = time.monotonic()
    status = None
    error = None
    items: list[dict[str, str]] = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=(3, 6))
        status = resp.status_code
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        for entry in parsed.entries[:limit]:
            title = _clean_html(entry.get("title") or "")
            link = (entry.get("link") or "").strip()
            published = (entry.get("published") or entry.get("updated") or "").strip()
            excerpt = _clean_html(entry.get("summary") or entry.get("description") or "")[:240]
            if title and link.startswith(("http://", "https://")):
                items.append(
                    {
                        "title": title,
                        "source": source_name,
                        "link": link,
                        "published_at": published,
                        "excerpt": excerpt,
                    }
                )
    except (requests.RequestException, ValueError) as exc:
        error = f"HTTP_{status}" if status and status >= 400 else type(exc).__name__
    return items, {
        "source": source_name, "url": url, "http_status": status, "items": len(items),
        "status": "OK" if items else "ERROR" if error else "EMPTY",
        "error": error or ("NO_VALID_ITEMS" if not items else None),
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }


def collect_rss_news() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    pool: list[dict[str, Any]] = []
    seen_links: set[str] = set()
    seen_titles: set[str] = set()
    ok_sources = 0

    def ingest(batch: list[dict[str, str]]) -> None:
        for item in batch:
            norm_link = item["link"].split("?")[0].rstrip("/").lower()
            norm_title = re.sub(r"\W+", "", item["title"].lower())[:64]
            if norm_link in seen_links or norm_title in seen_titles:
                continue
            seen_links.add(norm_link)
            seen_titles.add(norm_title)
            pool.append(item)

    feeds = [(src, url, 10) for src, url in OFFICIAL_RSS_FEEDS]
    for src, query, hl, gl, ceid in GOOGLE_NEWS_TOPICS:
        q = urllib.parse.quote(query)
        feeds.append((src, f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}", 6))

    health = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        for batch, status in executor.map(lambda feed: _fetch_feed(*feed), feeds):
            health.append(status)
            if batch:
                ok_sources += 1
                ingest(batch)
    health.extend(
        {"source": src, "url": url, "status": "DISABLED", "error": reason, "items": 0}
        for src, url, reason in DISABLED_FEEDS
    )

    # Assign stable news_id for strict AI verification
    for idx, item in enumerate(pool, start=1):
        item["news_id"] = f"N{idx:03d}"

    print(f"[RSS] Thu thập {len(pool)} tin duy nhất từ {ok_sources}/{len(feeds)} nguồn.")
    return pool, {
        "total_items": len(pool),
        "sources_ok": ok_sources,
        "sources_total": len(feeds),
        "feeds": health,
    }
