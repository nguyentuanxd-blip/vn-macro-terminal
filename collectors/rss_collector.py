"""
RSS & Google News Collector (Fault-Isolated):
- Verified Official VN/Global RSS: VnEconomy, CafeF, Vietstock, Báo Chính phủ, CNBC Economy
- 6 Specialized Google News RSS topics (VN & EN)
- Title/URL deduplication, deterministic news_id, authentic link preserved in Python
"""

from __future__ import annotations

import re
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
    ("Báo Chính phủ", "https://baochinhphu.vn/rss/kinh-te.rss"),
    ("CNBC Economy", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
]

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


def _fetch_feed(source_name: str, url: str, limit: int = 10) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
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
    except Exception as exc:
        print(f"[RSS][WARN] Lỗi nguồn {source_name} ({url[:60]}): {exc}")
    return items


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

    for src, url in OFFICIAL_RSS_FEEDS:
        batch = _fetch_feed(src, url, limit=10)
        if batch:
            ok_sources += 1
            ingest(batch)

    for src, query, hl, gl, ceid in GOOGLE_NEWS_TOPICS:
        q = urllib.parse.quote(query)
        gurl = f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"
        batch = _fetch_feed(src, gurl, limit=6)
        if batch:
            ok_sources += 1
            ingest(batch)

    # Assign stable news_id for strict AI verification
    for idx, item in enumerate(pool, start=1):
        item["news_id"] = f"N{idx:03d}"

    print(f"[RSS] Thu thập {len(pool)} tin duy nhất từ {ok_sources}/{len(OFFICIAL_RSS_FEEDS) + len(GOOGLE_NEWS_TOPICS)} nguồn.")
    return pool, {
        "total_items": len(pool),
        "sources_ok": ok_sources,
        "sources_total": len(OFFICIAL_RSS_FEEDS) + len(GOOGLE_NEWS_TOPICS),
    }
