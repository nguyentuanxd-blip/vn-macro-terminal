"""
Layer 1 Quantitative Market Collectors (Fault-Isolated):
- Yahoo Finance (yfinance): DXY, US10Y, Brent, Gold, Copper, Corn
- Vietcombank Official XML: USD Buy Cash, Buy Transfer, Sell
- FRED Public CSV (no API key): DGS10, DGS2, DTWEXBGS, DCOILBRENTEU + yield_spread_10y_2y
"""

from __future__ import annotations

import csv
import io
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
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


def compute_freshness(observation_date: str | None, frequency: str, is_manual: bool = False) -> str:
    if is_manual:
        return "MANUAL"
    if not observation_date:
        return "UNAVAILABLE"
    try:
        obs_dt = datetime.strptime(observation_date[:10], "%Y-%m-%d").replace(tzinfo=VN_TZ)
        age_days = (datetime.now(VN_TZ) - obs_dt).days
    except Exception:
        return "STALE"

    max_age = {
        "daily": 5,       # covers weekends + holidays
        "weekly": 14,
        "monthly": 45,
        "quarterly": 120,
    }.get(frequency, 7)
    return "FRESH" if age_days <= max_age else "STALE"


def preserve_or_unavailable(
    spec: dict[str, Any],
    prev_indicators: dict[str, dict[str, Any]],
    fetched_at: str,
) -> dict[str, Any]:
    ind_id = spec["id"]
    prev = prev_indicators.get(ind_id)
    if isinstance(prev, dict) and prev.get("value") is not None:
        kept = dict(prev)
        kept["freshness_status"] = compute_freshness(
            kept.get("observation_date"),
            kept.get("frequency", spec.get("frequency", "daily")),
            is_manual=(kept.get("freshness_status") == "MANUAL"),
        )
        # Preserve original observation_date! Never overwrite with today.
        kept["fetched_at"] = fetched_at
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
        "fetched_at": fetched_at,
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
            hist = yf.Ticker(spec["symbol"]).history(period="10d")
            if hist.empty or "Close" not in hist:
                raise ValueError("Empty history")
            closes = hist["Close"].dropna()
            if len(closes) == 0:
                raise ValueError("No non-null Close values")

            latest_val = round(float(closes.iloc[-1]), spec["decimals"])
            prev_val = round(float(closes.iloc[-2]), spec["decimals"]) if len(closes) >= 2 else None
            obs_date = closes.index[-1].strftime("%Y-%m-%d")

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
        resp = requests.get(VCB_XML_URL, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)

        # Parse DateTime from XML if present, fallback to today VN
        dt_node = root.find("DateTime")
        obs_date = datetime.now(VN_TZ).strftime("%Y-%m-%d")
        if dt_node is not None and dt_node.text:
            for fmt in ("%m/%d/%Y %I:%M:%S %p", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d"):
                try:
                    obs_date = datetime.strptime(dt_node.text.strip(), fmt).strftime("%Y-%m-%d")
                    break
                except ValueError:
                    continue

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
        errors.append(str(exc))
        print(f"[API][VCB][WARN] Vietcombank XML lỗi: {exc}")
        for spec in vcb_specs:
            results[spec["id"]] = preserve_or_unavailable(spec, prev_indicators, fetched_at)

    return results, {"ok": ok_count, "total": len(vcb_specs), "errors": errors}


def _fetch_fred_series(series_id: str) -> list[tuple[str, float]]:
    cosd = (datetime.now(VN_TZ) - timedelta(days=90)).strftime("%Y-%m-%d")
    url = f"{FRED_CSV_BASE}{series_id}&cosd={cosd}"
    resp = requests.get(url, headers=HEADERS, timeout=12)
    resp.raise_for_status()
    rows: list[tuple[str, float]] = []
    reader = csv.reader(io.StringIO(resp.text))
    next(reader, None)  # skip header
    for row in reader:
        if len(row) >= 2 and row[1] not in ("", "."):
            try:
                rows.append((row[0].strip(), float(row[1].strip())))
            except ValueError:
                continue
    return rows


def collect_fred(prev_indicators: dict[str, dict[str, Any]], fetched_at: str) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    series_cache: dict[str, list[tuple[str, float]]] = {}
    ok_count = 0
    errors: list[str] = []

    for spec in FRED_SPECS:
        ind_id = spec["id"]
        try:
            rows = _fetch_fred_series(spec["series"])
            if not rows:
                raise ValueError("No valid observations in FRED CSV")
            series_cache[spec["series"]] = rows
            obs_date, latest_val = rows[-1]
            latest_val = round(latest_val, spec["decimals"])
            prev_val = round(rows[-2][1], spec["decimals"]) if len(rows) >= 2 else None

            change_val = None
            if prev_val is not None:
                if spec["change_unit"] == "%":
                    change_val = round((latest_val - prev_val) / prev_val * 100.0, 2) if prev_val != 0 else None
                else:
                    change_val = round(latest_val - prev_val, spec["decimals"])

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
            print(f"[API][FRED] {spec['series']}: {latest_val} {spec['unit']} ({obs_date})")
        except Exception as exc:
            errors.append(f"{spec['series']}: {exc}")
            print(f"[API][FRED][WARN] {spec['series']} lỗi: {exc}")
            results[ind_id] = preserve_or_unavailable(spec, prev_indicators, fetched_at)

    # Derived indicator: yield_spread_10y_2y = DGS10 - DGS2
    spread_spec = {
        "id": "yield_spread_10y_2y",
        "name": "Chênh lệch Lợi suất Mỹ 10Y–2Y (Spread)",
        "pillar": "global",
        "frequency": "daily",
        "unit": "%",
        "change_unit": "đpt",
        "source_name": "FRED Derived (DGS10 - DGS2)",
        "source_url": "https://fred.stlouisfed.org/series/T10Y2Y",
        "sensitive_sectors": ["Xuất khẩu Dệt may/Thủy sản", "Cảng biển/Logistics", "CNTT", "Chứng khoán"],
    }
    d10 = results.get("fred_dgs10", {})
    d2 = results.get("fred_dgs2", {})
    if d10.get("value") is not None and d2.get("value") is not None:
        spread_val = round(float(d10["value"]) - float(d2["value"]), 2)
        prev_spread = None
        if d10.get("previous_value") is not None and d2.get("previous_value") is not None:
            prev_spread = round(float(d10["previous_value"]) - float(d2["previous_value"]), 2)
        chg_spread = round(spread_val - prev_spread, 2) if prev_spread is not None else None
        obs_date = d10.get("observation_date") or d2.get("observation_date")
        signal = "positive" if spread_val >= 0.25 else ("neutral" if spread_val >= 0.0 else "negative")
        results["yield_spread_10y_2y"] = {
            **spread_spec,
            "value": spread_val,
            "previous_value": prev_spread,
            "change": chg_spread,
            "observation_date": obs_date,
            "fetched_at": fetched_at,
            "freshness_status": compute_freshness(obs_date, "daily"),
            "signal": signal,
        }
        ok_count += 1
        print(f"[API][FRED] yield_spread_10y_2y: {spread_val:+.2f}% ({obs_date})")
    else:
        results["yield_spread_10y_2y"] = preserve_or_unavailable(spread_spec, prev_indicators, fetched_at)

    return results, {"ok": ok_count, "total": len(FRED_SPECS) + 1, "errors": errors}
