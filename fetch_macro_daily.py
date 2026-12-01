#!/usr/bin/env python3
"""
VN Macro Terminal — Daily 3-Layer Macro & Transmission Pipeline
Layer 1: Direct Quantitative APIs (yfinance + Vietcombank Official XML)
Layer 2: Official Vietnamese & Global RSS Feeds + Google News RSS
Layer 3: Gemini 2.5 Flash AI Agent (Google Search Grounding + RSS Synthesis)
Optional: Telegram Bot Summary Push
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import feedparser
import requests
import yfinance as yf

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

# ==============================================================================
# CONFIGURATION
# ==============================================================================
BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "data" / "macro_latest.json"
VN_TZ = timezone(timedelta(hours=7))
GEMINI_MODEL_CASCADE = [
    m.strip()
    for m in os.environ.get(
        "GEMINI_MODELS",
        "gemini-3.8-flash,gemini-3.7-flash,gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite",
    ).split(",")
    if m.strip()
]
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8"}

YFINANCE_TICKERS = [
    {
        "id": "dxy",
        "symbol": "DX-Y.NYB",
        "name": "Chỉ số DXY (USD Index)",
        "pillar": "fx",
        "unit": "điểm",
        "decimals": 2,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/DX-Y.NYB/",
        "signal_fn": lambda v, c: "red" if v >= 106 else ("yellow" if v >= 103 else "green"),
        "note_fn": lambda v, c: "Áp lực tỷ giá lớn lên VND" if v >= 106 else ("Áp lực tỷ giá trung bình" if v >= 103 else "Tỷ giá thuận lợi cho thị trường mới nổi"),
    },
    {
        "id": "us10y",
        "symbol": "^TNX",
        "name": "Lợi suất TPCP Mỹ 10Y",
        "pillar": "international",
        "unit": "%",
        "decimals": 2,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/%5ETNX/",
        "signal_fn": lambda v, c: "red" if v >= 4.5 else ("yellow" if v >= 4.0 else "green"),
        "note_fn": lambda v, c: "Chi phí vốn USD cao, áp lực khối ngoại" if v >= 4.5 else ("Mặt bằng lãi suất USD trung tính" if v >= 4.0 else "Hỗ trợ định giá tài sản rủi ro"),
    },
    {
        "id": "brent",
        "symbol": "BZ=F",
        "name": "Dầu thô Brent",
        "pillar": "commodity",
        "unit": "USD/thùng",
        "decimals": 2,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/BZ=F/",
        "signal_fn": lambda v, c: "red" if v >= 90 else ("yellow" if v >= 78 else "green"),
        "note_fn": lambda v, c: "Rủi ro lạm phát năng lượng, hỗ trợ thượng nguồn PVD/PVS" if v >= 90 else ("Vùng cân bằng cho thượng nguồn & hạ nguồn" if v >= 78 else "Hạ nhiệt chi phí vận tải, phân bón, hàng không"),
    },
    {
        "id": "gold",
        "symbol": "GC=F",
        "name": "Vàng quốc tế (COMEX)",
        "pillar": "commodity",
        "unit": "USD/oz",
        "decimals": 1,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/GC=F/",
        "signal_fn": lambda v, c: "yellow" if c >= 1.2 else "green",
        "note_fn": lambda v, c: "Nhu cầu trú ẩn gia tăng" if c >= 1.2 else "Biến động ổn định theo kỳ vọng lãi suất thực",
    },
    {
        "id": "corn",
        "symbol": "ZC=F",
        "name": "Giá Ngô (CBOT)",
        "pillar": "commodity",
        "unit": "USc/bushel",
        "decimals": 2,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/ZC=F/",
        "signal_fn": lambda v, c: "red" if v >= 520 else ("yellow" if v >= 450 else "green"),
        "note_fn": lambda v, c: "Áp lực chi phí thức ăn chăn nuôi (DBC, BAF)" if v >= 520 else "Chi phí đầu vào chăn nuôi ở vùng kiểm soát",
    },
    {
        "id": "copper",
        "symbol": "HG=F",
        "name": "Giá Đồng (COMEX)",
        "pillar": "commodity",
        "unit": "USD/lb",
        "decimals": 3,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/HG=F/",
        "signal_fn": lambda v, c: "green" if c >= 0.5 else ("yellow" if c > -1.5 else "red"),
        "note_fn": lambda v, c: "Tín hiệu tích cực cho cầu công nghiệp & năng lượng" if c >= 0.5 else "Phản ánh nhịp sản xuất công nghiệp toàn cầu",
    },
]

VCB_XML_URL = "https://portal.vietcombank.com.vn/Usercontrols/TVPortal.TyGia/pXML.aspx"

RSS_FEEDS = [
    ("VnEconomy", "https://vneconomy.vn/tai-chinh.rss"),
    ("VnEconomy", "https://vneconomy.vn/tieu-diem.rss"),
    ("CafeF", "https://cafef.vn/vi-mo-dau-tu.rss"),
    ("CafeF", "https://cafef.vn/tai-chinh-ngan-hang.rss"),
    ("Vietstock", "https://vietstock.vn/761/kinh-te/vi-mo.rss"),
    ("CNBC Economy", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
]

GOOGLE_NEWS_QUERIES = [
    ("Google News VN", "lãi suất liên ngân hàng OMO NHNN", "vi", "VN", "VN:vi"),
    ("Google News VN", "giá thép HRC quặng sắt than cốc", "vi", "VN", "VN:vi"),
    ("Google News VN", "giá phân bón ure", "vi", "VN", "VN:vi"),
    ("Google News VN", "giá cước vận tải biển Drewry WCI BDI", "vi", "VN", "VN:vi"),
    ("Google News Global", "Vietnam PMI CPI GDP SBV policy rate", "en-US", "US", "US:en"),
]

# Default fallback indicator definitions for Layer 3A
DEFAULT_L3A_INDICATORS = {
    "vn_interbank_on": {
        "name": "Lãi suất Liên ngân hàng ON",
        "pillar": "monetary",
        "unit": "%",
        "source_name": "NHNN (SBV)",
        "source_url": "https://www.sbv.gov.vn/",
    },
    "vn_interbank_1w": {
        "name": "Lãi suất Liên ngân hàng 1W",
        "pillar": "monetary",
        "unit": "%",
        "source_name": "NHNN (SBV)",
        "source_url": "https://www.sbv.gov.vn/",
    },
    "vn_omo_status": {
        "name": "OMO & Tín phiếu NHNN",
        "pillar": "monetary",
        "unit": "",
        "source_name": "NHNN / CafeF",
        "source_url": "https://www.sbv.gov.vn/",
    },
    "vn_refinancing_rate": {
        "name": "Lãi suất Tái cấp vốn NHNN",
        "pillar": "policy",
        "unit": "%",
        "source_name": "NHNN (SBV)",
        "source_url": "https://www.sbv.gov.vn/",
    },
    "vn_pmi": {
        "name": "PMI Sản xuất Việt Nam",
        "pillar": "real_macro",
        "unit": "điểm",
        "source_name": "S&P Global",
        "source_url": "https://www.pmi.spglobal.com/",
    },
    "vn_cpi": {
        "name": "CPI Việt Nam (YoY)",
        "pillar": "real_macro",
        "unit": "%",
        "source_name": "Tổng cục Thống kê (GSO)",
        "source_url": "https://www.gso.gov.vn/",
    },
    "china_hrc": {
        "name": "Thép HRC Trung Quốc",
        "pillar": "commodity",
        "unit": "USD/tấn",
        "source_name": "TradingEconomics / Mysteel",
        "source_url": "https://tradingeconomics.com/commodity/hrc-steel",
    },
    "iron_ore_62": {
        "name": "Quặng sắt 62% Fe",
        "pillar": "commodity",
        "unit": "USD/tấn",
        "source_name": "TradingEconomics",
        "source_url": "https://tradingeconomics.com/commodity/iron-ore",
    },
    "coking_coal": {
        "name": "Than cốc (Coking Coal)",
        "pillar": "commodity",
        "unit": "USD/tấn",
        "source_name": "TradingEconomics",
        "source_url": "https://tradingeconomics.com/commodity/coking-coal",
    },
    "urea_fertilizer": {
        "name": "Phân bón Ure (Trung Đông/Biển Đen)",
        "pillar": "commodity",
        "unit": "USD/tấn",
        "source_name": "TradingEconomics",
        "source_url": "https://tradingeconomics.com/commodity/urea",
    },
    "shipping_wci_bdi": {
        "name": "Cước vận tải biển (WCI / BDI)",
        "pillar": "commodity",
        "unit": "USD/FEU | điểm",
        "source_name": "Drewry / Baltic Exchange",
        "source_url": "https://www.drewry.co.uk/supply-chain-advisors/supply-chain-expertise/world-container-index-assessed-by-drewry",
    },
    "us_fed_rate": {
        "name": "Lãi suất điều hành Fed",
        "pillar": "international",
        "unit": "%",
        "source_name": "Federal Reserve",
        "source_url": "https://www.federalreserve.gov/",
    },
    "vn_public_inv": {
        "name": "Giải ngân Đầu tư công & Tài khóa",
        "pillar": "policy",
        "unit": "",
        "source_name": "Bộ Tài chính",
        "source_url": "https://mof.gov.vn/",
    },
}


# ==============================================================================
# HELPERS
# ==============================================================================
def now_vn_str() -> str:
    return datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M:%S ICT (UTC+7)")


def today_vn_str() -> str:
    return datetime.now(VN_TZ).strftime("%Y-%m-%d")


def load_previous_data() -> dict[str, Any]:
    if DATA_PATH.exists():
        try:
            with open(DATA_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as exc:
            print(f"[WARN] Không đọc được dữ liệu cũ {DATA_PATH}: {exc}")
    return {}


def index_indicators(indicators: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in indicators if isinstance(item, dict) and item.get("id")}


def extract_json_object(text: str) -> dict[str, Any]:
    if not text:
        raise ValueError("Empty response text")
    cleaned = text.strip()
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Try finding outermost JSON object
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise


def clamp_score(val: Any) -> int:
    try:
        n = int(round(float(val)))
    except Exception:
        return 0
    return max(-2, min(2, n))


def sanitize_signal(val: Any) -> str:
    s = str(val or "").strip().lower()
    if s in ("green", "yellow", "red"):
        return s
    return "yellow"


# ==============================================================================
# LAYER 1: DIRECT QUANTITATIVE APIS (YFINANCE + VIETCOMBANK XML)
# ==============================================================================
def fetch_layer1(prev_indicators: dict[str, dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], str]:
    results: dict[str, dict[str, Any]] = {}
    ok_count = 0
    total_count = len(YFINANCE_TICKERS) + 1
    today = today_vn_str()

    # 1A. yfinance tickers
    for cfg in YFINANCE_TICKERS:
        ind_id = cfg["id"]
        try:
            ticker = yf.Ticker(cfg["symbol"])
            hist = ticker.history(period="7d")
            closes = hist["Close"].dropna() if not hist.empty and "Close" in hist else []
            if len(closes) >= 1:
                latest = float(closes.iloc[-1])
                prev = float(closes.iloc[-2]) if len(closes) >= 2 else latest
                chg_pct = ((latest - prev) / prev * 100.0) if prev else 0.0
                fmt = f"{{:.{cfg['decimals']}f}}"
                val_str = fmt.format(latest)
                chg_str = f"{chg_pct:+.2f}%"
                results[ind_id] = {
                    "id": ind_id,
                    "name": cfg["name"],
                    "pillar": cfg["pillar"],
                    "value": val_str,
                    "unit": cfg["unit"],
                    "change_pct": round(chg_pct, 2),
                    "change_text": chg_str,
                    "signal": cfg["signal_fn"](latest, chg_pct),
                    "note": cfg["note_fn"](latest, chg_pct),
                    "source_name": cfg["source_name"],
                    "source_url": cfg["source_url"],
                    "updated_at": today,
                }
                ok_count += 1
                print(f"[L1] {ind_id}: {val_str} {cfg['unit']} ({chg_str})")
                continue
        except Exception as exc:
            print(f"[L1][WARN] yfinance lỗi với {cfg['symbol']}: {exc}")

        if ind_id in prev_indicators:
            results[ind_id] = prev_indicators[ind_id]
            print(f"[L1] Giữ dữ liệu dự phòng cho {ind_id}")

    # 1B. Vietcombank Official USD/VND XML
    vcb_id = "usd_vnd_vcb"
    try:
        resp = requests.get(VCB_XML_URL, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        usd_node = None
        for node in root.findall(".//Exrate"):
            if (node.attrib.get("CurrencyCode") or "").upper() == "USD":
                usd_node = node
                break
        if usd_node is not None:
            sell_raw = (usd_node.attrib.get("Sell") or "").replace(",", "").strip()
            sell_val = float(sell_raw)
            prev_sell = None
            if vcb_id in prev_indicators:
                try:
                    prev_sell = float(str(prev_indicators[vcb_id].get("value", "")).replace(",", "").strip())
                except Exception:
                    prev_sell = None
            chg_pct = ((sell_val - prev_sell) / prev_sell * 100.0) if (prev_sell and prev_sell > 0) else 0.0
            signal = "red" if sell_val >= 25600 else ("yellow" if sell_val >= 25200 else "green")
            note = (
                "Tỷ giá sát trần, rủi ro NHNN can thiệp/hút thanh khoản"
                if sell_val >= 25600
                else ("Biên độ tỷ giá cần theo dõi sát" if sell_val >= 25200 else "Tỷ giá ổn định, hỗ trợ dòng vốn")
            )
            results[vcb_id] = {
                "id": vcb_id,
                "name": "Tỷ giá bán USD/VND (VCB)",
                "pillar": "fx",
                "value": f"{sell_val:,.0f}",
                "unit": "VND",
                "change_pct": round(chg_pct, 2),
                "change_text": f"{chg_pct:+.2f}%",
                "signal": signal,
                "note": note,
                "source_name": "Vietcombank XML",
                "source_url": "https://portal.vietcombank.com.vn/Personal/TG/Pages/ty-gia.aspx",
                "updated_at": today,
            }
            ok_count += 1
            print(f"[L1] usd_vnd_vcb: {sell_val:,.0f} VND ({chg_pct:+.2f}%)")
        else:
            raise ValueError("Không tìm thấy CurrencyCode='USD' trong XML Vietcombank")
    except Exception as exc:
        print(f"[L1][WARN] Vietcombank XML lỗi: {exc}")
        if vcb_id in prev_indicators:
            results[vcb_id] = prev_indicators[vcb_id]

    status = f"ok ({ok_count}/{total_count})" if ok_count == total_count else f"partial ({ok_count}/{total_count})"
    return results, status


# ==============================================================================
# LAYER 2: OFFICIAL RSS + GOOGLE NEWS RSS
# ==============================================================================
def fetch_single_rss(source_name: str, url: str, limit: int = 12) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
        for entry in feed.entries[:limit]:
            title = (entry.get("title") or "").strip()
            link = (entry.get("link") or "").strip()
            published = (entry.get("published") or entry.get("updated") or "").strip()
            summary = re.sub(r"<[^>]+>", " ", (entry.get("summary") or "")).strip()
            summary = re.sub(r"\s+", " ", summary)[:240]
            if title and link and link.startswith(("http://", "https://")):
                items.append(
                    {
                        "title": title,
                        "source": source_name,
                        "link": link,
                        "published": published,
                        "snippet": summary,
                    }
                )
    except Exception as exc:
        print(f"[L2][WARN] RSS lỗi ({source_name} - {url}): {exc}")
    return items


def fetch_layer2() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    main_news: list[dict[str, str]] = []
    specialized_news: list[dict[str, str]] = []
    seen_links: set[str] = set()
    seen_titles: set[str] = set()

    def add_unique(target: list[dict[str, str]], batch: list[dict[str, str]]) -> None:
        for item in batch:
            norm_title = re.sub(r"\W+", "", item["title"].lower())[:60]
            if item["link"] in seen_links or norm_title in seen_titles:
                continue
            seen_links.add(item["link"])
            seen_titles.add(norm_title)
            target.append(item)

    for src, url in RSS_FEEDS:
        batch = fetch_single_rss(src, url, limit=12)
        add_unique(main_news, batch)

    for src, query, hl, gl, ceid in GOOGLE_NEWS_QUERIES:
        q = urllib.parse.quote(query)
        gurl = f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={ceid}"
        batch = fetch_single_rss(src, gurl, limit=8)
        add_unique(specialized_news, batch)

    print(f"[L2] Thu thập {len(main_news)} tin RSS chính thống + {len(specialized_news)} tin Google News chuyên biệt")
    return main_news, specialized_news


# ==============================================================================
# LAYER 3: GEMINI 2.5 FLASH AI AGENT
# ==============================================================================
def build_layer3a_prompt(specialized_news: list[dict[str, str]], prev_l3a: dict[str, dict[str, Any]]) -> str:
    news_context = "\n".join(
        f"- [{n['source']}] {n['title']} | {n['snippet']} | URL: {n['link']}"
        for n in specialized_news[:30]
    )
    prev_snapshot = {
        k: {"value": v.get("value"), "change_text": v.get("change_text"), "signal": v.get("signal")}
        for k, v in prev_l3a.items()
    }
    return f"""Bạn là chuyên gia phân tích Vĩ mô & Hàng hóa tại quỹ đầu tư tổ chức ở Việt Nam.
Hôm nay là ngày {today_vn_str()}.

Hãy tìm và tổng hợp số liệu MỚI NHẤT cho 13 chỉ báo sau (dùng kết quả tìm kiếm mới nhất; nếu một chỉ báo chưa có số liệu mới hơn trong ngày thì giữ giá trị tham chiếu gần nhất một cách trung thực):
1. `vn_interbank_on`: Lãi suất liên ngân hàng Việt Nam kỳ hạn qua đêm ON (%)
2. `vn_interbank_1w`: Lãi suất liên ngân hàng Việt Nam kỳ hạn 1 tuần 1W (%)
3. `vn_omo_status`: Trạng thái bơm/hút ròng OMO & Tín phiếu NHNN gần nhất (ví dụ: "Bơm ròng ~12,500 tỷ", "Hút ròng tín phiếu", "Cân bằng")
4. `vn_refinancing_rate`: Lãi suất tái cấp vốn NHNN hiện hành (%)
5. `vn_pmi`: Chỉ số PMI sản xuất Việt Nam (S&P Global) mới nhất (điểm)
6. `vn_cpi`: Chỉ số CPI Việt Nam YoY mới nhất (%)
7. `china_hrc`: Giá thép cuộn cán nóng HRC Trung Quốc mới nhất (USD/tấn)
8. `iron_ore_62`: Giá quặng sắt 62% Fe mới nhất (USD/tấn)
9. `coking_coal`: Giá than cốc (Coking Coal) mới nhất (USD/tấn)
10. `urea_fertilizer`: Giá phân bón Ure thế giới (USD/tấn)
11. `shipping_wci_bdi`: Cước vận tải biển Drewry WCI (USD/FEU) hoặc Baltic Dry Index BDI
12. `us_fed_rate`: Lãi suất điều hành Fed Funds Rate hiện tại (%, ví dụ "4.25-4.50")
13. `vn_public_inv`: Tiến độ giải ngân Đầu tư công / chính sách tài khóa VN mới nhất (ngắn gọn, ví dụ "Đạt 60.4% KH năm")

Dữ liệu tham chiếu kỳ trước (nếu không tìm thấy số mới hơn thì kế thừa):
{json.dumps(prev_snapshot, ensure_ascii=False)}

Các tin tức chuyên biệt vừa quét được:
{news_context}

TRẢ VỀ DUY NHẤT MỘT JSON OBJECT hợp lệ (không thêm giải thích ngoài JSON) theo đúng cấu trúc:
{{
  "indicators": {{
    "<id>": {{
      "value": "<giá trị ngắn gọn, chỉ số hoặc trạng thái>",
      "change_text": "<thay đổi ngắn gọn, vd +0.15% hoặc Ổn định>",
      "signal": "green" | "yellow" | "red",
      "note": "<nhận định tác động ngắn gọn 1 câu tiếng Việt>",
      "source_name": "<tên nguồn thực tế>",
      "source_url": "<URL nguồn thực tế https://...>"
    }}
  }}
}}
Quy tắc gắn signal:
- "green": tích cực / hỗ trợ thị trường chứng khoán & tăng trưởng VN
- "yellow": trung tính / cần theo dõi
- "red": áp lực cao / tiêu cực cho thanh khoản, lạm phát hoặc biên lợi nhuận.
"""


def call_gemini_json(
    client: Any,
    prompt: str,
    use_search: bool = False,
    models: list[str] | None = None,
) -> tuple[dict[str, Any], str]:
    last_err: Exception | None = None
    candidates = models or GEMINI_MODEL_CASCADE
    for idx, model_name in enumerate(candidates):
        try:
            if use_search:
                cfg = types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())],
                    temperature=0.2,
                )
            else:
                cfg = types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                )
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=cfg,
            )
            parsed = extract_json_object(resp.text or "")
            return parsed, model_name
        except Exception as exc:
            last_err = exc
            short_err = str(exc).splitlines()[0][:140]
            print(f"[AI][WARN] {model_name} (search={use_search}) lỗi: {short_err}")
            if idx < len(candidates) - 1:
                time.sleep(1.5)
    raise RuntimeError(f"Tất cả model đều thất bại: {last_err}")


def run_layer3a(
    client: Any,
    specialized_news: list[dict[str, str]],
    prev_indicators: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], str]:
    prev_l3a = {k: prev_indicators[k] for k in DEFAULT_L3A_INDICATORS if k in prev_indicators}
    prompt = build_layer3a_prompt(specialized_news, prev_l3a)
    parsed: dict[str, Any] = {}
    mode = "fallback_previous"

    if client is not None:
        # Attempt 1: Gemini Flash with Google Search Grounding (top 2 models)
        try:
            parsed, used_model = call_gemini_json(
                client, prompt, use_search=True, models=GEMINI_MODEL_CASCADE[:2]
            )
            mode = f"{used_model}_search_grounding"
            print(f"[L3A] Thành công với {used_model} + Google Search Grounding")
        except Exception:
            print("[L3A][WARN] Chuyển sang fallback trích xuất JSON từ RSS chuyên biệt...")
            # Attempt 2: Fallback without grounding across full cascade
            try:
                parsed, used_model = call_gemini_json(
                    client, prompt, use_search=False, models=GEMINI_MODEL_CASCADE
                )
                mode = f"{used_model}_rss_fallback"
                print(f"[L3A] Thành công với {used_model} chế độ fallback RSS")
            except Exception as exc2:
                print(f"[L3A][ERROR] Fallback cũng lỗi ({exc2}), giữ dữ liệu kỳ trước")

    raw_map = parsed.get("indicators", {}) if isinstance(parsed, dict) else {}
    today = today_vn_str()
    merged: dict[str, dict[str, Any]] = {}

    for ind_id, defaults in DEFAULT_L3A_INDICATORS.items():
        ai_item = raw_map.get(ind_id) if isinstance(raw_map, dict) else None
        prev_item = prev_indicators.get(ind_id, {})
        if isinstance(ai_item, dict) and str(ai_item.get("value", "")).strip():
            src_url = str(ai_item.get("source_url") or "").strip()
            if not src_url.startswith(("http://", "https://")):
                src_url = prev_item.get("source_url") or defaults["source_url"]
            merged[ind_id] = {
                "id": ind_id,
                "name": defaults["name"],
                "pillar": defaults["pillar"],
                "value": str(ai_item.get("value")).strip(),
                "unit": defaults["unit"],
                "change_pct": 0.0,
                "change_text": str(ai_item.get("change_text") or "Cập nhật").strip(),
                "signal": sanitize_signal(ai_item.get("signal")),
                "note": str(ai_item.get("note") or prev_item.get("note") or "").strip(),
                "source_name": str(ai_item.get("source_name") or defaults["source_name"]).strip(),
                "source_url": src_url,
                "updated_at": today,
            }
        elif prev_item:
            merged[ind_id] = prev_item
        else:
            merged[ind_id] = {
                "id": ind_id,
                "name": defaults["name"],
                "pillar": defaults["pillar"],
                "value": "Đang cập nhật",
                "unit": defaults["unit"],
                "change_pct": 0.0,
                "change_text": "N/A",
                "signal": "yellow",
                "note": "Chưa có dữ liệu mới",
                "source_name": defaults["source_name"],
                "source_url": defaults["source_url"],
                "updated_at": today,
            }

    return merged, mode


def run_layer3b(
    client: Any,
    all_indicators: list[dict[str, Any]],
    rss_pool: list[dict[str, str]],
    prev_data: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    if client is None or not rss_pool:
        return {}, "skipped"

    compact_indicators = [
        {
            "id": x["id"],
            "name": x["name"],
            "value": f"{x['value']} {x.get('unit', '')}".strip(),
            "change": x.get("change_text", ""),
            "signal": x.get("signal", "yellow"),
        }
        for x in all_indicators
    ]

    # Limit pool to 55 most recent diverse items to keep prompt focused and fast
    indexed_rss = []
    for idx, item in enumerate(rss_pool[:55]):
        indexed_rss.append(
            {
                "rss_index": idx,
                "source": item["source"],
                "title": item["title"],
                "published": item["published"],
                "snippet": item["snippet"][:160],
            }
        )

    prompt = f"""Bạn là Giám đốc Chiến lược Vĩ mô & Phân bổ Tài sản cho thị trường chứng khoán Việt Nam.
Ngày hiện tại: {today_vn_str()}.

DỮ LIỆU CHỈ BÁO HÔM NAY:
{json.dumps(compact_indicators, ensure_ascii=False)}

DANH SÁCH TIN TỨC RSS THỰC TẾ (mỗi tin có rss_index duy nhất):
{json.dumps(indexed_rss, ensure_ascii=False)}

YÊU CẦU XUẤT JSON DUY NHẤT theo đúng schema sau:
{{
  "daily_brief": [
    "Gạch đầu dòng 1: nhận định ngắn gọn, sắc bén kèm con số thực tế",
    "Gạch đầu dòng 2: ...",
    "Gạch đầu dòng 3: ...",
    "Gạch đầu dòng 4: ..."
  ],
  "cycle_phase": "recovery" | "expansion" | "slowdown" | "contraction",
  "cycle_reason": "1-2 câu giải thích vì sao kinh tế VN đang ở pha này dựa trên PMI, CPI, lãi suất, tỷ giá hiện tại.",
  "matrix_inputs": {{
    "vn_rate": <-2 đến +2, số nguyên: +2 là lãi suất tăng mạnh/thắt chặt, -2 là giảm mạnh/nới lỏng>,
    "dxy_fx": <-2 đến +2, số nguyên: +2 là DXY & USD/VND tăng mạnh gây áp lực, -2 là USD suy yếu/VND mạnh>,
    "oil_brent": <-2 đến +2, số nguyên: +2 là dầu Brent tăng mạnh, -2 là dầu giảm sâu>,
    "china_hrc": <-2 đến +2, số nguyên: +2 là giá thép/hàng hóa TQ phục hồi mạnh, -2 là giảm sâu>,
    "public_inv": <-2 đến +2, số nguyên: +2 là đẩy mạnh giải ngân đầu tư công, -2 là chậm giải ngân>,
    "us_tariff": <-2 đến +2, số nguyên: +2 là rủi ro thuế quan Mỹ tăng mạnh/căng thẳng thương mại, -2 là hạ nhiệt thuế quan>
  }},
  "commodities_cycle": [
    {{
      "group": "Thép / Quặng / Than cốc",
      "phase": "<Pha chu kỳ ngắn gọn>",
      "trend": "up" | "sideways" | "down",
      "key_metrics": "<tóm tắt giá hiện tại từ số liệu trên>",
      "vn_impact": "<tác động cụ thể lên doanh nghiệp/ngành VN>"
    }},
    {{
      "group": "Dầu khí",
      "phase": "...",
      "trend": "up" | "sideways" | "down",
      "key_metrics": "...",
      "vn_impact": "..."
    }},
    {{
      "group": "Phân bón",
      "phase": "...",
      "trend": "up" | "sideways" | "down",
      "key_metrics": "...",
      "vn_impact": "..."
    }},
    {{
      "group": "Vận tải biển",
      "phase": "...",
      "trend": "up" | "sideways" | "down",
      "key_metrics": "...",
      "vn_impact": "..."
    }},
    {{
      "group": "Nông sản / Ngô",
      "phase": "...",
      "trend": "up" | "sideways" | "down",
      "key_metrics": "...",
      "vn_impact": "..."
    }}
  ],
  "news": [
    {{
      "rss_index": <số nguyên khớp chính xác rss_index trong danh sách đầu vào>,
      "title": "<tiêu đề tiếng Việt gọn rõ, nếu tin tiếng Anh thì dịch sang tiếng Việt>",
      "category": "monetary" | "fx" | "policy" | "commodity" | "geopolitics",
      "impact": "high" | "medium",
      "summary": "<Đúng 2 câu ngắn theo khung: Sự kiện -> Cơ chế truyền dẫn -> Tác động ngành>",
      "sectors": ["<Nhóm ngành 1>", "<Nhóm ngành 2>"]
    }}
  ]
}}

QUY TẮC BẮT BUỘC:
- Chọn từ 8 đến 10 tin quan trọng nhất về Vĩ mô, Chính sách, Hàng hóa, Lãi suất, Tỷ giá, Địa chính trị; bỏ qua tin rác, tin doanh nghiệp nhỏ lẻ không có ý nghĩa vĩ mô.
- `rss_index` PHẢI tồn tại trong danh sách đầu vào và KHÔNG trùng lặp.
- `sectors` chỉ dùng các tên ngành chuẩn VN (Ngân hàng, Chứng khoán, BĐS, Thép, Dầu khí, Phân bón/Hóa chất, Cảng biển/Logistics, Xuất khẩu Dệt may/Thủy sản, CNTT, Xây dựng/Đầu tư công, Bán lẻ, Điện/Nước, Hàng không, Bảo hiểm).
"""

    try:
        data, used_model = call_gemini_json(
            client, prompt, use_search=False, models=GEMINI_MODEL_CASCADE
        )

        # Enforce 100% authentic RSS links by mapping rss_index back to rss_pool
        verified_news: list[dict[str, Any]] = []
        used_idx: set[int] = set()
        for item in data.get("news", []):
            if not isinstance(item, dict):
                continue
            try:
                ridx = int(item.get("rss_index"))
            except Exception:
                continue
            if ridx < 0 or ridx >= len(rss_pool) or ridx in used_idx:
                continue
            used_idx.add(ridx)
            orig = rss_pool[ridx]
            cat = str(item.get("category") or "policy").lower()
            if cat not in ("monetary", "fx", "policy", "commodity", "geopolitics"):
                cat = "policy"
            imp = str(item.get("impact") or "medium").lower()
            if imp not in ("high", "medium"):
                imp = "medium"
            sectors = item.get("sectors")
            if not isinstance(sectors, list):
                sectors = []
            verified_news.append(
                {
                    "title": str(item.get("title") or orig["title"]).strip(),
                    "source": orig["source"],
                    "link": orig["link"],
                    "published": orig["published"] or today_vn_str(),
                    "category": cat,
                    "impact": imp,
                    "summary": str(item.get("summary") or orig["snippet"]).strip(),
                    "sectors": [str(s).strip() for s in sectors[:4] if str(s).strip()],
                }
            )

        if not verified_news:
            raise ValueError("Gemini không trả về tin hợp lệ nào khớp rss_index")

        cycle_phase = str(data.get("cycle_phase") or "expansion").lower()
        if cycle_phase not in ("recovery", "expansion", "slowdown", "contraction"):
            cycle_phase = prev_data.get("cycle_phase", "expansion")

        raw_matrix = data.get("matrix_inputs") or {}
        matrix_inputs = {
            k: clamp_score(raw_matrix.get(k, 0))
            for k in ("vn_rate", "dxy_fx", "oil_brent", "china_hrc", "public_inv", "us_tariff")
        }

        daily_brief = data.get("daily_brief")
        if not isinstance(daily_brief, list) or not daily_brief:
            daily_brief = prev_data.get("daily_brief", [])

        commodities_cycle = data.get("commodities_cycle")
        if not isinstance(commodities_cycle, list) or not commodities_cycle:
            commodities_cycle = prev_data.get("commodities_cycle", [])

        print(f"[L3B] Lọc thành công {len(verified_news)} tin vĩ mô chuẩn URL gốc | Pha: {cycle_phase}")
        return (
            {
                "daily_brief": [str(b).strip() for b in daily_brief[:5] if str(b).strip()],
                "cycle_phase": cycle_phase,
                "cycle_reason": str(data.get("cycle_reason") or prev_data.get("cycle_reason") or "").strip(),
                "matrix_inputs": matrix_inputs,
                "commodities_cycle": commodities_cycle,
                "news": verified_news,
            },
            "ok",
        )
    except Exception as exc:
        print(f"[L3B][ERROR] Lỗi tổng hợp AI Layer 3B: {exc}")
        return {}, f"error: {exc}"


# ==============================================================================
# OPTIONAL TELEGRAM NOTIFICATION
# ==============================================================================
def send_telegram_summary(payload: dict[str, Any]) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[TG] Không cấu hình TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID -> bỏ qua.")
        return

    brief_lines = "\n".join(f"• {b}" for b in payload.get("daily_brief", [])[:4])
    high_news = [n for n in payload.get("news", []) if n.get("impact") == "high"][:3]
    if not high_news:
        high_news = payload.get("news", [])[:3]

    news_lines = "\n".join(
        f"🔸 <a href=\"{n['link']}\">{n['title']}</a> ({n['source']})"
        for n in high_news
    )
    dashboard_url = os.environ.get("DASHBOARD_URL", "").strip()
    footer = f"\n\n📊 <a href=\"{dashboard_url}\">Mở VN Macro Terminal</a>" if dashboard_url else ""

    text = (
        f"<b>🇻🇳 VN MACRO TERMINAL — {payload.get('updated_at', '')}</b>\n\n"
        f"<b>Tóm tắt điều hành:</b>\n{brief_lines}\n\n"
        f"<b>Tiêu điểm tác động cao:</b>\n{news_lines}"
        f"{footer}"
    )

    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        resp.raise_for_status()
        print("[TG] Đã gửi tóm tắt Telegram thành công.")
    except Exception as exc:
        print(f"[TG][WARN] Gửi Telegram thất bại (không ảnh hưởng pipeline): {exc}")


# ==============================================================================
# MAIN ORCHESTRATOR
# ==============================================================================
def main() -> int:
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    print(f"=== VN Macro Terminal Pipeline khởi chạy lúc {now_vn_str()} ===")
    prev_data = load_previous_data()
    prev_indicators = index_indicators(prev_data.get("indicators", []))

    # Layer 1
    l1_map, l1_status = fetch_layer1(prev_indicators)

    # Layer 2
    main_news, spec_news = fetch_layer2()
    rss_pool = main_news + spec_news

    # Layer 3 Client
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    client = None
    if not api_key:
        print("[WARN] Thiếu GEMINI_API_KEY -> bỏ qua Lớp 3 AI, giữ dữ liệu dự phòng.")
    elif genai is None:
        print("[WARN] Chưa cài google-genai -> bỏ qua Lớp 3 AI.")
    else:
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=65000))

    # Layer 3A
    l3a_map, l3a_mode = run_layer3a(client, spec_news, prev_indicators)

    # Merge indicators in deterministic order
    ordered_ids = [
        "vn_interbank_on",
        "vn_interbank_1w",
        "vn_omo_status",
        "usd_vnd_vcb",
        "dxy",
        "vn_pmi",
        "vn_cpi",
        "vn_refinancing_rate",
        "vn_public_inv",
        "brent",
        "gold",
        "china_hrc",
        "iron_ore_62",
        "coking_coal",
        "urea_fertilizer",
        "shipping_wci_bdi",
        "copper",
        "corn",
        "us10y",
        "us_fed_rate",
    ]
    combined_map = {**prev_indicators, **l3a_map, **l1_map}
    indicators_list = [combined_map[i] for i in ordered_ids if i in combined_map]

    # Layer 3B
    l3b_result, l3b_status = run_layer3b(client, indicators_list, rss_pool, prev_data)

    # Fallback news from raw RSS if L3B failed and no previous news exist
    fallback_news = prev_data.get("news", [])
    if not fallback_news and rss_pool:
        fallback_news = [
            {
                "title": n["title"],
                "source": n["source"],
                "link": n["link"],
                "published": n["published"] or today_vn_str(),
                "category": "policy",
                "impact": "medium",
                "summary": n["snippet"] or "Tin vĩ mô cập nhật từ nguồn RSS chính thống.",
                "sectors": ["Ngân hàng", "Chứng khoán"],
            }
            for n in rss_pool[:8]
        ]

    final_payload = {
        "updated_at": now_vn_str(),
        "daily_brief": l3b_result.get("daily_brief") or prev_data.get("daily_brief") or [
            "Dữ liệu định lượng Lớp 1 đã được cập nhật từ Yahoo Finance và Vietcombank.",
            "Hệ thống sẵn sàng tổng hợp vĩ mô chuyên sâu khi có GEMINI_API_KEY.",
        ],
        "cycle_phase": l3b_result.get("cycle_phase") or prev_data.get("cycle_phase") or "expansion",
        "cycle_reason": l3b_result.get("cycle_reason") or prev_data.get("cycle_reason") or (
            "Kinh tế Việt Nam duy trì nhịp tăng trưởng sản xuất và tín dụng ổn định trong khi lạm phát trong tầm kiểm soát."
        ),
        "matrix_inputs": l3b_result.get("matrix_inputs") or prev_data.get("matrix_inputs") or {
            "vn_rate": 0,
            "dxy_fx": 0,
            "oil_brent": 0,
            "china_hrc": 0,
            "public_inv": 1,
            "us_tariff": 0,
        },
        "indicators": indicators_list,
        "commodities_cycle": l3b_result.get("commodities_cycle") or prev_data.get("commodities_cycle") or [],
        "news": l3b_result.get("news") or fallback_news,
        "meta": {
            "layer1_status": l1_status,
            "layer2_count": len(rss_pool),
            "layer3a_mode": l3a_mode,
            "layer3b_status": l3b_status,
        },
    }

    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(final_payload, f, ensure_ascii=False, indent=2)

    print(f"[DONE] Đã lưu {DATA_PATH} ({len(indicators_list)} chỉ báo, {len(final_payload['news'])} tin tức).")
    send_telegram_summary(final_payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
