"""
Layer 1 Quantitative Market Collectors (Fault-Isolated):
- Yahoo Finance (yfinance): DXY, US10Y, Brent, Gold, Copper, Corn
- Vietcombank Official XML: USD Buy Cash, Buy Transfer, Sell
- FRED Public CSV (no API key): DGS10, DGS2, DTWEXBGS, DCOILBRENTEU + yield_spread_10y_2y
"""

from __future__ import annotations

import csv
import io
import math
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from typing import Any

import requests
import yfinance as yf

VN_TZ = timezone(timedelta(hours=7))
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
}

VCB_XML_URL = "https://portal.vietcombank.com.vn/Usercontrols/TVPortal.TyGia/pXML.aspx"
FRED_CSV_BASE = "https://fred.stlouisfed.org/graph/fredgraph.csv?id="

YFINANCE_SPECS = [
    {
        "id": "dxy",
        "symbol": "DX-Y.NYB",
        "name": "Chỉ số DXY (USD Index)",
        "pillar": "fx",
        "frequency": "daily",
        "unit": "điểm",
        "change_unit": "%",
        "decimals": 2,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/DX-Y.NYB/",
        "sensitive_sectors": ["Ngân hàng", "Chứng khoán", "Xuất khẩu Dệt may/Thủy sản", "Hàng không", "Dầu khí"],
        "signal_fn": lambda v: "negative" if v >= 106.0 else ("neutral" if v >= 102.5 else "positive"),
    },
    {
        "id": "us10y",
        "symbol": "^TNX",
        "name": "Lợi suất TPCP Mỹ 10Y (US10Y)",
        "pillar": "global",
        "frequency": "daily",
        "unit": "%",
        "change_unit": "%",
        "decimals": 2,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/%5ETNX/",
        "sensitive_sectors": ["Chứng khoán", "CNTT", "Ngân hàng", "Bảo hiểm"],
        "signal_fn": lambda v: "negative" if v >= 4.5 else ("neutral" if v >= 4.0 else "positive"),
    },
    {
        "id": "brent",
        "symbol": "BZ=F",
        "name": "Dầu thô Brent",
        "pillar": "commodity",
        "frequency": "daily",
        "unit": "USD/thùng",
        "change_unit": "%",
        "decimals": 2,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/BZ=F/",
        "sensitive_sectors": ["Dầu khí", "Hàng không", "Phân bón/Hóa chất", "Cảng biển/Logistics", "Điện/Nước"],
        "signal_fn": lambda v: "negative" if v >= 92.0 else ("neutral" if v >= 78.0 else "positive"),
    },
    {
        "id": "gold",
        "symbol": "GC=F",
        "name": "Vàng quốc tế (COMEX)",
        "pillar": "commodity",
        "frequency": "daily",
        "unit": "USD/oz",
        "change_unit": "%",
        "decimals": 1,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/GC=F/",
        "sensitive_sectors": ["Bán lẻ", "Ngân hàng"],
        "signal_fn": lambda v: "neutral",
    },
    {
        "id": "copper",
        "symbol": "HG=F",
        "name": "Giá Đồng (COMEX)",
        "pillar": "commodity",
        "frequency": "daily",
        "unit": "USD/lb",
        "change_unit": "%",
        "decimals": 3,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/HG=F/",
        "sensitive_sectors": ["Thép", "Điện/Nước", "Xây dựng/Đầu tư công"],
        "signal_fn": lambda v: "positive" if v >= 4.2 else ("neutral" if v >= 3.6 else "negative"),
    },
    {
        "id": "corn",
        "symbol": "ZC=F",
        "name": "Giá Ngô (CBOT)",
        "pillar": "commodity",
        "frequency": "daily",
        "unit": "USc/bushel",
        "change_unit": "%",
        "decimals": 2,
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/ZC=F/",
        "sensitive_sectors": ["Bán lẻ", "Xuất khẩu Dệt may/Thủy sản"],
        "signal_fn": lambda v: "negative" if v >= 520.0 else ("neutral" if v >= 450.0 else "positive"),
    },
]

FRED_SPECS = [
    {
        "id": "fred_dgs10",
        "series": "DGS10",
        "name": "FRED US Treasury 10Y (DGS10)",
        "pillar": "global",
        "frequency": "daily",
        "unit": "%",
        "change_unit": "đpt",
        "decimals": 2,
        "source_name": "FRED (St. Louis Fed)",
        "source_url": "https://fred.stlouisfed.org/series/DGS10",
        "sensitive_sectors": ["Chứng khoán", "CNTT", "Bảo hiểm"],
        "signal_fn": lambda v: "negative" if v >= 4.5 else ("neutral" if v >= 4.0 else "positive"),
    },
    {
        "id": "fred_dgs2",
        "series": "DGS2",
        "name": "FRED US Treasury 2Y (DGS2)",
        "pillar": "global",
        "frequency": "daily",
        "unit": "%",
        "change_unit": "đpt",
        "decimals": 2,
        "source_name": "FRED (St. Louis Fed)",
        "source_url": "https://fred.stlouisfed.org/series/DGS2",
        "sensitive_sectors": ["Ngân hàng", "Chứng khoán"],
        "signal_fn": lambda v: "negative" if v >= 4.5 else ("neutral" if v >= 3.8 else "positive"),
    },
    {
        "id": "fred_dtwexbgs",
        "series": "DTWEXBGS",
        "name": "FRED Broad USD Index (DTWEXBGS)",
        "pillar": "fx",
        "frequency": "daily",
        "unit": "điểm",
        "change_unit": "%",
        "decimals": 2,
        "source_name": "FRED (St. Louis Fed)",
        "source_url": "https://fred.stlouisfed.org/series/DTWEXBGS",
        "sensitive_sectors": ["Ngân hàng", "Xuất khẩu Dệt may/Thủy sản", "Hàng không"],
        "signal_fn": lambda v: "negative" if v >= 126.0 else ("neutral" if v >= 120.0 else "positive"),
    },
    {
        "id": "fred_brent",
        "series": "DCOILBRENTEU",
        "name": "FRED Brent Crude Spot (Europe)",
        "pillar": "commodity",
        "frequency": "daily",
        "unit": "USD/thùng",
        "change_unit": "%",
        "decimals": 2,
        "source_name": "FRED (St. Louis Fed)",
        "source_url": "https://fred.stlouisfed.org/series/DCOILBRENTEU",
        "sensitive_sectors": ["Dầu khí", "Hàng không", "Phân bón/Hóa chất"],
        "signal_fn": lambda v: "negative" if v >= 92.0 else ("neutral" if v >= 78.0 else "positive"),
    },
]


def now_iso_vn() -> str:
    return datetime.now(VN_TZ).strftime("%Y-%m-%dT%H:%M:%S+07:00")


def compute_freshness(observation_date: str | None, frequency: str, is_manual: bool = False, reference_date: date | None = None) -> str:
    if is_manual:
        return "MANUAL"
    if not observation_date:
        return "UNAVAILABLE"
    try:
        observed = date.fromisoformat(observation_date)
        age_days = ((reference_date or datetime.now(VN_TZ).date()) - observed).days
    except Exception:
        return "STALE"

    max_age = {
        "daily": 5,       # covers weekends + holidays
        "weekly": 14,
        "monthly": 45,
        "quarterly": 120,
    }.get(frequency, 7)
    return "FRESH" if 0 <= age_days <= max_age else "STALE"


def preserve_or_unavailable(
    spec: dict[str, Any],
    prev_indicators: dict[str, dict[str, Any]],
    fetched_at: str,
) -> dict[str, Any]:
    ind_id = spec["id"]
    prev = prev_indicators.get(ind_id)
    if (isinstance(prev, dict) and isinstance(prev.get("value"), (int, float))
            and math.isfinite(prev["value"]) and prev.get("observation_date")
            and prev.get("fetch_status") != "MANUAL" and prev.get("freshness_status") != "MANUAL"):
        kept = dict(prev)
        kept["freshness_status"] = compute_freshness(
            kept.get("observation_date"),
            kept.get("frequency", spec.get("frequency", "daily")),
            reference_date=date.fromisoformat(fetched_at[:10]),
        )
        # Preserve original observation_date! Never overwrite with today.
        kept["fetch_status"] = "LAST_KNOWN_GOOD"
        kept["last_attempt_at"] = fetched_at
        return kept

    return {
        "id": ind_id,
        "name": spec["name"],
        "pillar": spec["pillar"],
        "frequency": spec.get("frequency", "daily"),
        "value": None,
        "previous_value": None,
        "change": None,
        "change_unit": spec.get("change_unit", "%"),
        "unit": spec.get("unit", ""),
        "observation_date": None,
        "fetched_at": None,
        "last_attempt_at": fetched_at,
        "fetch_status": "UNAVAILABLE",
        "source_name": spec.get("source_name", ""),
        "source_url": spec.get("source_url", ""),
        "freshness_status": "UNAVAILABLE",
        "signal": "unknown",
        "sensitive_sectors": spec.get("sensitive_sectors", []),
    }


def collect_yfinance(prev_indicators: dict[str, dict[str, Any]], fetched_at: str) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    ok_count = 0
    errors: list[str] = []

    for spec in YFINANCE_SPECS:
        ind_id = spec["id"]
        try:
            hist = yf.Ticker(spec["symbol"]).history(period="10d", timeout=6)
            if hist.empty or "Close" not in hist:
                raise ValueError("Empty history")
            closes = hist["Close"].dropna()
            closes = closes[closes.map(math.isfinite)]
            if len(closes) == 0:
                raise ValueError("No non-null Close values")

            latest_val = round(float(closes.iloc[-1]), spec["decimals"])
            prev_val = round(float(closes.iloc[-2]), spec["decimals"]) if len(closes) >= 2 else None
            obs_date = closes.index[-1].strftime("%Y-%m-%d")

            kept = preserve_or_unavailable(spec, prev_indicators, fetched_at)
            if not (kept.get("observation_date") or "") <= obs_date <= fetched_at[:10]:
                raise ValueError("Older or future observation")
            change_val = None
            if prev_val is not None and prev_val != 0:
                change_val = round((latest_val - prev_val) / prev_val * 100.0, 2)

            results[ind_id] = {
                "id": ind_id,
                "name": spec["name"],
                "pillar": spec["pillar"],
                "frequency": spec["frequency"],
                "value": latest_val,
                "previous_value": prev_val,
                "change": change_val,
                "change_unit": spec["change_unit"],
                "unit": spec["unit"],
                "observation_date": obs_date,
                "fetched_at": fetched_at,
                "source_name": spec["source_name"],
                "source_url": spec["source_url"],
                "freshness_status": compute_freshness(obs_date, spec["frequency"]),
                "signal": spec["signal_fn"](latest_val),
                "sensitive_sectors": spec["sensitive_sectors"],
            }
            ok_count += 1
            print(f"[API][yfinance] {ind_id}: {latest_val} {spec['unit']} ({obs_date})")
        except Exception as exc:
            errors.append(f"{ind_id}: {exc}")
            print(f"[API][yfinance][WARN] {spec['symbol']} lỗi: {exc}")
            results[ind_id] = preserve_or_unavailable(spec, prev_indicators, fetched_at)

    return results, {"ok": ok_count, "total": len(YFINANCE_SPECS), "errors": errors}


def collect_vietcombank(prev_indicators: dict[str, dict[str, Any]], fetched_at: str) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    vcb_specs = [
        {
            "id": "usd_vnd_buy_cash",
            "attr": "Buy",
            "name": "USD/VND Mua tiền mặt (VCB)",
            "pillar": "fx",
            "frequency": "daily",
            "unit": "VND",
            "change_unit": "VND",
            "source_name": "Vietcombank XML",
            "source_url": "https://portal.vietcombank.com.vn/Personal/TG/Pages/ty-gia.aspx",
            "sensitive_sectors": ["Ngân hàng", "Xuất khẩu Dệt may/Thủy sản", "Hàng không"],
        },
        {
            "id": "usd_vnd_buy_transfer",
            "attr": "Transfer",
            "name": "USD/VND Mua chuyển khoản (VCB)",
            "pillar": "fx",
            "frequency": "daily",
            "unit": "VND",
            "change_unit": "VND",
            "source_name": "Vietcombank XML",
            "source_url": "https://portal.vietcombank.com.vn/Personal/TG/Pages/ty-gia.aspx",
            "sensitive_sectors": ["Ngân hàng", "Xuất khẩu Dệt may/Thủy sản", "CNTT"],
        },
        {
            "id": "usd_vnd_sell",
            "attr": "Sell",
            "name": "USD/VND Bán ra (VCB)",
            "pillar": "fx",
            "frequency": "daily",
            "unit": "VND",
            "change_unit": "VND",
            "source_name": "Vietcombank XML",
            "source_url": "https://portal.vietcombank.com.vn/Personal/TG/Pages/ty-gia.aspx",
            "sensitive_sectors": ["Ngân hàng", "Chứng khoán", "Hàng không", "Điện/Nước", "Bán lẻ"],
        },
    ]

    results: dict[str, dict[str, Any]] = {}
    ok_count = 0
    errors: list[str] = []

    try:
        resp = requests.get(VCB_XML_URL, headers=HEADERS, timeout=(3, 7))
        resp.raise_for_status()
        root = ET.fromstring(resp.content)

        # Parse DateTime from XML if present, fallback to today VN
        dt_node = root.find("DateTime")
        obs_date = None
        if dt_node is not None and dt_node.text:
            for fmt in ("%m/%d/%Y %I:%M:%S %p", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d"):
                try:
                    obs_date = datetime.strptime(dt_node.text.strip(), fmt).strftime("%Y-%m-%d")
                    break
                except ValueError:
                    continue

        if not obs_date or obs_date > fetched_at[:10]:
            raise ValueError("VCB observation date missing or invalid")

        usd_node = None
        for node in root.findall(".//Exrate"):
            if (node.attrib.get("CurrencyCode") or "").upper() == "USD":
                usd_node = node
                break
        if usd_node is None:
            raise ValueError("USD Exrate node not found")

        for spec in vcb_specs:
            ind_id = spec["id"]
            raw = (usd_node.attrib.get(spec["attr"]) or "").replace(",", "").strip()
            if not raw or raw == "-":
                results[ind_id] = preserve_or_unavailable(spec, prev_indicators, fetched_at)
                continue
            val = round(float(raw), 0)
            kept = preserve_or_unavailable(spec, prev_indicators, fetched_at)
            if not math.isfinite(val) or val <= 0 or obs_date < (kept.get("observation_date") or ""):
                results[ind_id] = kept
                continue
            prev_rec = prev_indicators.get(ind_id, {})
            prev_val = prev_rec.get("value") if isinstance(prev_rec, dict) else None
            if prev_rec.get("observation_date") == obs_date:
                prev_val = prev_rec.get("previous_value")

            change_val = round(val - float(prev_val), 0) if prev_val is not None else None
            signal = "negative" if val >= 25600 else ("neutral" if val >= 25150 else "positive")

            results[ind_id] = {
                "id": ind_id,
                "name": spec["name"],
                "pillar": spec["pillar"],
                "frequency": spec["frequency"],
                "value": val,
                "previous_value": float(prev_val) if prev_val is not None else None,
                "change": change_val,
                "change_unit": spec["change_unit"],
                "unit": spec["unit"],
                "observation_date": obs_date,
                "fetched_at": fetched_at,
                "source_name": spec["source_name"],
                "source_url": spec["source_url"],
                "freshness_status": compute_freshness(obs_date, spec["frequency"]),
                "signal": signal,
                "sensitive_sectors": spec["sensitive_sectors"],
            }
            ok_count += 1
        print(f"[API][VCB] USD/VND Buy={results['usd_vnd_buy_cash']['value']} Transfer={results['usd_vnd_buy_transfer']['value']} Sell={results['usd_vnd_sell']['value']} ({obs_date})")
    except Exception as exc:
        ok_count = 0
        errors.append(str(exc))
        print(f"[API][VCB][WARN] Vietcombank XML lỗi: {exc}")
        for spec in vcb_specs:
            results[spec["id"]] = preserve_or_unavailable(spec, prev_indicators, fetched_at)

    return results, {"ok": ok_count, "total": len(vcb_specs), "errors": errors}



FRED_SPREAD_SPEC = {
    "id": "yield_spread_10y_2y",
    "name": "Chênh lệch Lợi suất Mỹ 10Y–2Y (FRED)",
    "pillar": "global",
    "frequency": "daily",
    "unit": "%",
    "change_unit": "đpt",
    "source_name": "FRED Derived (DGS10 - DGS2)",
    "source_url": "https://fred.stlouisfed.org/series/T10Y2Y",
    "signal_fn": lambda v: "positive" if v >= 0.25 else ("neutral" if v >= 0 else "negative"),
}


def parse_fred_csv(content: str, cutoff: date) -> dict:
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    ids = [spec["series"] for spec in FRED_SPECS]
    if not reader.fieldnames or not set(ids).issubset(reader.fieldnames):
        raise ValueError("Missing FRED series columns")
    date_key = reader.fieldnames[0]
    if date_key.lower() not in {"date", "observation_date"}:
        raise ValueError("Missing FRED date column")
    series = {key: {} for key in ids}
    for row in reader:
        observed = date.fromisoformat(row[date_key])
        if observed > cutoff:
            continue
        for key in ids:
            try:
                value = float(row[key])
            except (ValueError, TypeError):
                continue
            if math.isfinite(value):
                series[key][observed] = value
    return series


def collect_fred(prev_indicators, fetched_at):
    as_of = date.fromisoformat(fetched_at[:10])
    url = FRED_CSV_BASE + ",".join(spec["series"] for spec in FRED_SPECS)
    status = None
    error = None
    started = time.monotonic()
    try:
        response = requests.get(url, headers=HEADERS, timeout=(5, 15))
        status = response.status_code
        response.raise_for_status()
        series = parse_fred_csv(response.text, as_of)
    except (requests.RequestException, ValueError) as exc:
        series = {}
        error = f"HTTP {status}" if status and status >= 400 else type(exc).__name__
    ten, two = series.get("DGS10", {}), series.get("DGS2", {})
    series["spread"] = {day: ten[day] - two[day] for day in ten.keys() & two.keys()}
    results = {}
    for spec in [*FRED_SPECS, FRED_SPREAD_SPEC]:
        points = sorted(series.get(spec.get("series", "spread"), {}).items())
        ind_id = spec["id"]
        kept = preserve_or_unavailable(spec, prev_indicators, fetched_at)
        if not points or points[-1][0].isoformat() < (kept.get("observation_date") or ""):
            results[ind_id] = kept
            continue
        observed, val = points[-1]
        val = round(val, 2)
        prev = round(points[-2][1], 2) if len(points) > 1 else None
        change = None
        if prev is not None:
            if spec["change_unit"] != "%":
                change = round(val - prev, 2)
            elif prev != 0:
                change = round((val / prev - 1) * 100, 2)
        results[ind_id] = {
            **{k: v for k, v in spec.items() if k != "signal_fn"},
            "value": val, "previous_value": prev, "change": change,
            "observation_date": observed.isoformat(), "fetched_at": fetched_at,
            "fetch_status": "LIVE",
            "freshness_status": compute_freshness(observed.isoformat(), "daily", reference_date=as_of),
            "signal": spec["signal_fn"](val),
        }

    missing = [key for key, rec in results.items() if rec.get("fetch_status") != "LIVE"]
    return results, {
        "url": url, "http_status": status, "ok": len(results) - len(missing), "total": len(results),
        "failed_series": missing, "error": error or ("EMPTY_OR_OLDER_SERIES" if missing else None),
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }
