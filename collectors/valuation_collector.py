"""
Market Valuation & Risk Premium Data Collectors (V1.1 — Automated Daily + Strict Fallback Chain):
Fallback Chain for every metric: Primary Live -> Secondary Live -> CSV_MANUAL -> Last-Known-Good.
- vnindex: DNSE Entrade API (primary) -> Vietcap/VCI API (backup) -> CSV_MANUAL -> LKG
- pe_ttm & pb: 24HMoney SSR + API (primary, SLA 3 trading days) -> CSV_MANUAL (fallback, SLA 14 calendar days) -> LKG
  * WorldPERatio kept strictly in independent `pe_reference_worldperatio` metadata (NEVER mixed into pe_ttm/spreads)
- pe_forward & eps_growth_pct: Unavailable (always None)
- deposit_rate_12m_pct & big4_deposit_rate_12m_pct:
  * CafeF single-table HTML parser (10-bank basket + Big4, counter 12M end-of-term personal, MEDIAN only) -> CSV_MANUAL -> LKG
- government_bond_10y_pct:
  * WorldGovernmentBonds JSON API (primary) -> TradingEconomics HTML (backup) -> CSV_MANUAL -> LKG
- History Store: data/history/valuation_history.csv (NO 180-row cap; idempotent upsert by date)
"""

from __future__ import annotations

import csv
import math
import re
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

VN_TZ = timezone(timedelta(hours=7))

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/html, */*",
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
}

DNSE_VNINDEX_URL = "https://services.entrade.com.vn/chart-api/v2/ohlcs/index"
VCI_VNINDEX_URL = "https://trading.vietcap.com.vn/api/chart/OHLCChart/gap-chart"
MONEY24H_VNINDEX_PAGE = "https://24hmoney.vn/indices/vn-index"
MONEY24H_KEY_STAT_HIST_URL = "https://api-finance-t19.24hmoney.vn/v1/ios/indices/key-statistic-history"
CAFEF_DEPOSIT_URL = "https://cafef.vn/du-lieu/lai-suat-ngan-hang.chn"
WGB_VN10Y_URL = "https://www.worldgovernmentbonds.com/wp-json/common/v1/historical"
WGB_VN10Y_REFERER = "https://www.worldgovernmentbonds.com/bond-historical-data/vietnam/10-years/"
TE_VN10Y_URL = "https://tradingeconomics.com/vietnam/government-bond-yield"
WORLDPERATIO_VN_URL = "https://worldperatio.com/area/vietnam/"

WGB_VN10Y_GLOBALVAR: dict[str, Any] = {
    "JS_VARIABLE": "jsGlobalVars",
    "FUNCTION": "Bond",
    "DOMESTIC": True,
    "ENDPOINT": WGB_VN10Y_URL,
    "DATE_RIF": "2099-12-31",
    "OBJ": {"UNIT": "%", "DECIMAL": 3, "UNIT_DELTA": "bp", "DECIMAL_DELTA": 1},
    "COUNTRY1": {
        "SYMBOL": "58",
        "PAESE": "Vietnam",
        "PAESE_UPPERCASE": "VIETNAM",
        "BANDIERA": "vn",
        "URL_PAGE": "vietnam",
    },
    "COUNTRY2": None,
    "OBJ1": {"DURATA_STRING": "10 Years", "DURATA": 120},
    "OBJ2": None,
}

VALUATION_CSV_FIELDNAMES = [
    "date",
    "vnindex",
    "pe_ttm",
    "pb",
    "deposit_rate_12m_pct",
    "big4_deposit_rate_12m_pct",
    "government_bond_10y_pct",
    "pe_source",
    "deposit_source",
    "bond_source",
    "notes",
]

# Standardized 10-bank basket + Big 4 subset
TARGET_BANKS_10: dict[str, tuple[str, ...]] = {
    "VCB": ("vietcombank", "vcb"),
    "BID": ("bidv",),
    "CTG": ("vietinbank", "ctg"),
    "Agribank": ("agribank",),
    "TCB": ("techcombank", "tcb"),
    "MBB": ("mb bank", "mbbank", "mb"),
    "ACB": ("acb",),
    "VPB": ("vpbank", "vpb"),
    "HDB": ("hdbank", "hdb"),
    "STB": ("sacombank", "stb"),
}
BIG4_BANKS = ("VCB", "BID", "CTG", "Agribank")

MONTH_MAP = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}


def now_iso_vn() -> str:
    return datetime.now(VN_TZ).strftime("%Y-%m-%dT%H:%M:%S+07:00")


def _clean_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        s = str(val).strip().replace(",", "").replace("%", "")
        if not s or s in ("--", "-", "N/A", "null", "None"):
            return None
        f = float(s)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _parse_date_str(d_str: str | None) -> date | None:
    if not d_str:
        return None
    try:
        return date.fromisoformat(str(d_str).strip()[:10])
    except ValueError:
        return None


def count_trading_days_between(observed_date: str | None, ref_date: date | None = None) -> int | None:
    """Count weekday (Mon-Fri) trading sessions elapsed from observed_date to ref_date."""
    obs = _parse_date_str(observed_date)
    if obs is None:
        return None
    ref = ref_date or datetime.now(VN_TZ).date()
    if ref <= obs:
        return 0
    days = 0
    cur = obs + timedelta(days=1)
    while cur <= ref:
        if cur.weekday() < 5:
            days += 1
        cur += timedelta(days=1)
    return days


def count_calendar_days_between(observed_date: str | None, ref_date: date | None = None) -> int | None:
    obs = _parse_date_str(observed_date)
    if obs is None:
        return None
    ref = ref_date or datetime.now(VN_TZ).date()
    return max(0, (ref - obs).days)


def evaluate_sla_status(
    metric: str,
    value: float | None,
    observed_date: str | None,
    is_fallback: bool = False,
    ref_date: date | None = None,
    use_daily_pe_sla: bool = False,
) -> str:
    """
    Apply strict per-metric SLA:
    - vnindex: STALE if > 3 trading days
    - government_bond_10y_pct: STALE if > 5 trading days
    - pe_ttm / pb:
        * Automated daily source (24HMoney, use_daily_pe_sla=True): STALE if > 3 trading days
        * CSV_MANUAL fallback (use_daily_pe_sla=False): STALE if > 14 calendar days
    - deposit_rate_12m_pct / big4_deposit_rate_12m_pct: STALE if > 21 calendar days
    Returns: FRESH | STALE | FALLBACK | MISSING
    """
    if _clean_float(value) is None or _parse_date_str(observed_date) is None:
        return "MISSING"

    if metric == "vnindex":
        age = count_trading_days_between(observed_date, ref_date)
        if age is None or age > 3:
            return "STALE"
    elif metric == "government_bond_10y_pct":
        age = count_trading_days_between(observed_date, ref_date)
        if age is None or age > 5:
            return "STALE"
    elif metric in ("pe_ttm", "pb"):
        if use_daily_pe_sla:
            age = count_trading_days_between(observed_date, ref_date)
            if age is None or age > 3:
                return "STALE"
        else:
            age = count_calendar_days_between(observed_date, ref_date)
            if age is None or age > 14:
                return "STALE"
    elif metric in ("deposit_rate_12m_pct", "big4_deposit_rate_12m_pct"):
        age = count_calendar_days_between(observed_date, ref_date)
        if age is None or age > 21:
            return "STALE"

    return "FALLBACK" if is_fallback else "FRESH"


# =========================================================================
# HISTORY CSV STORE (NO 180-ROW CAP; IDEMPOTENT UPSERT BY DATE)
# =========================================================================


def load_valuation_history(csv_path: Path) -> list[dict[str, Any]]:
    """Load all rows from data/history/valuation_history.csv sorted ascending by date."""
    if not csv_path.exists():
        return []
    rows_by_date: dict[str, dict[str, Any]] = {}
    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            d = (row.get("date") or "").strip()[:10]
            if not _parse_date_str(d):
                continue
            rows_by_date[d] = {
                "date": d,
                "vnindex": _clean_float(row.get("vnindex")),
                "pe_ttm": _clean_float(row.get("pe_ttm")),
                "pb": _clean_float(row.get("pb")),
                "deposit_rate_12m_pct": _clean_float(row.get("deposit_rate_12m_pct")),
                "big4_deposit_rate_12m_pct": _clean_float(row.get("big4_deposit_rate_12m_pct")),
                "government_bond_10y_pct": _clean_float(row.get("government_bond_10y_pct")),
                "pe_source": (row.get("pe_source") or "").strip(),
                "deposit_source": (row.get("deposit_source") or "").strip(),
                "bond_source": (row.get("bond_source") or "").strip(),
                "notes": (row.get("notes") or "").strip(),
            }
    return [rows_by_date[d] for d in sorted(rows_by_date.keys())]


def _latest_non_null_from_history(
    history_rows: list[dict[str, Any]],
    field: str,
    source_field: str | None = None,
) -> tuple[float | None, str | None, str]:
    for row in reversed(history_rows):
        val = _clean_float(row.get(field))
        if val is not None:
            src = row.get(source_field, "") if source_field else ""
            return val, row["date"], src
    return None, None, ""


def upsert_valuation_history(
    csv_path: Path,
    existing_rows: list[dict[str, Any]],
    updates_by_date: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Idempotently upsert observations keyed by date into valuation_history.csv.
    - NEVER caps at 180 rows (preserves full multi-year history for 250+ session percentiles).
    - Only overwrites columns that have a non-null value in the patch; never clobbers existing data with None.
    """
    by_date: dict[str, dict[str, Any]] = {r["date"]: dict(r) for r in existing_rows}

    for d_key, patch in updates_by_date.items():
        if not _parse_date_str(d_key):
            continue
        rec = by_date.get(
            d_key,
            {
                "date": d_key,
                "vnindex": None,
                "pe_ttm": None,
                "pb": None,
                "deposit_rate_12m_pct": None,
                "big4_deposit_rate_12m_pct": None,
                "government_bond_10y_pct": None,
                "pe_source": "",
                "deposit_source": "",
                "bond_source": "",
                "notes": "",
            },
        )
        for col in (
            "vnindex",
            "pe_ttm",
            "pb",
            "deposit_rate_12m_pct",
            "big4_deposit_rate_12m_pct",
            "government_bond_10y_pct",
        ):
            if patch.get(col) is not None:
                rec[col] = patch[col]
        for scol in ("pe_source", "deposit_source", "bond_source", "notes"):
            if patch.get(scol):
                rec[scol] = patch[scol]
        by_date[d_key] = rec

    sorted_rows = [by_date[d] for d in sorted(by_date.keys())]
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = csv_path.with_suffix(".csv.tmp")
    with open(tmp_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=VALUATION_CSV_FIELDNAMES)
        writer.writeheader()
        for r in sorted_rows:
            out_row = {}
            for fn in VALUATION_CSV_FIELDNAMES:
                v = r.get(fn)
                out_row[fn] = "" if v is None else v
            writer.writerow(out_row)
    tmp_path.replace(csv_path)
    return sorted_rows


# =========================================================================
# 1. VN-INDEX COLLECTOR (DNSE PRIMARY -> VCI FALLBACK -> CSV/LKG)
# =========================================================================


def fetch_vnindex_dnse(timeout: int = 12) -> tuple[float, str]:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    from_ts = now_ts - 30 * 86400
    params = {"from": from_ts, "to": now_ts, "symbol": "VNINDEX", "resolution": "1D"}
    resp = requests.get(DNSE_VNINDEX_URL, params=params, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    ts_list = data.get("t") or []
    close_list = data.get("c") or []
    if not ts_list or not close_list or len(ts_list) != len(close_list):
        raise ValueError("DNSE returned empty or malformed OHLC arrays")
    latest_close = _clean_float(close_list[-1])
    if latest_close is None or latest_close <= 0:
        raise ValueError("DNSE latest VNINDEX close is invalid")
    obs_date = datetime.fromtimestamp(int(ts_list[-1]), tz=VN_TZ).strftime("%Y-%m-%d")
    return round(latest_close, 2), obs_date


def fetch_vnindex_vci(timeout: int = 12) -> tuple[float, str]:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    payload = {
        "timeFrame": "ONE_DAY",
        "symbols": ["VNINDEX"],
        "to": now_ts,
        "countBack": 15,
    }
    h = {
        **HEADERS,
        "Origin": "https://trading.vietcap.com.vn",
        "Referer": "https://trading.vietcap.com.vn/",
    }
    resp = requests.post(VCI_VNINDEX_URL, json=payload, headers=h, timeout=timeout)
    resp.raise_for_status()
    arr = resp.json()
    if not isinstance(arr, list) or not arr:
        raise ValueError("VCI returned empty array")
    item = arr[0]
    ts_list = item.get("t") or []
    close_list = item.get("c") or []
    if not ts_list or not close_list:
        raise ValueError("VCI returned empty t/c arrays")
    latest_close = _clean_float(close_list[-1])
    if latest_close is None or latest_close <= 0:
        raise ValueError("VCI latest VNINDEX close is invalid")
    obs_date = datetime.fromtimestamp(int(ts_list[-1]), tz=VN_TZ).strftime("%Y-%m-%d")
    return round(latest_close, 2), obs_date


def collect_vnindex(
    history_rows: list[dict[str, Any]],
    prev_snapshot: dict[str, Any],
    updated_at: str,
    ref_date: date | None = None,
) -> dict[str, Any]:
    try:
        val, obs_date = fetch_vnindex_dnse()
        return {
            "value": val,
            "source": "DNSE Entrade Chart API",
            "source_url": DNSE_VNINDEX_URL,
            "observed_date": obs_date,
            "updated_at": updated_at,
            "unit": "points",
            "quality_status": evaluate_sla_status("vnindex", val, obs_date, is_fallback=False, ref_date=ref_date),
        }
    except Exception as exc_dnse:
        print(f"[VAL][VNINDEX][WARN] DNSE lỗi ({exc_dnse}) -> chuyển VCI fallback.")

    try:
        val, obs_date = fetch_vnindex_vci()
        return {
            "value": val,
            "source": "Vietcap (VCI) Chart API (Fallback)",
            "source_url": VCI_VNINDEX_URL,
            "observed_date": obs_date,
            "updated_at": updated_at,
            "unit": "points",
            "quality_status": evaluate_sla_status("vnindex", val, obs_date, is_fallback=True, ref_date=ref_date),
        }
    except Exception as exc_vci:
        print(f"[VAL][VNINDEX][WARN] VCI lỗi ({exc_vci}) -> chuyển CSV/last-known-good.")

    csv_val, csv_date, _ = _latest_non_null_from_history(history_rows, "vnindex")
    prev_val = _clean_float(prev_snapshot.get("vnindex"))
    prev_date = (prev_snapshot.get("sources") or {}).get("vnindex", {}).get("observed_date")
    val, obs_date, src = (csv_val, csv_date, "CSV_MANUAL (valuation_history.csv)") if csv_val is not None else (prev_val, prev_date, "Last-Known-Good")
    return {
        "value": val,
        "source": src,
        "source_url": "",
        "observed_date": obs_date,
        "updated_at": updated_at,
        "unit": "points",
        "quality_status": evaluate_sla_status("vnindex", val, obs_date, is_fallback=True, ref_date=ref_date),
    }


# =========================================================================
# 2. P/E TTM & P/B COLLECTOR (24HMONEY PRIMARY -> CSV_MANUAL FALLBACK -> LKG)
# =========================================================================


def parse_24hmoney_vnindex_html(html: str) -> tuple[float, float | None, str]:
    """
    Parse VN-Index P/E TTM, P/B and observed_date from 24HMoney SSR HTML (`keyStatistic:{pb:...,pe:...}`).
    """
    if not html:
        raise ValueError("Empty 24HMoney HTML")
    m_ks = re.search(r"keyStatistic\s*:\s*\{([^}]+)\}", html)
    if not m_ks:
        raise ValueError("keyStatistic block not found in 24HMoney HTML")
    block = m_ks.group(1)
    m_pe = re.search(r"\bpe\s*:\s*(\d+(?:\.\d+)?)", block)
    m_pb = re.search(r"\bpb\s*:\s*(\d+(?:\.\d+)?)", block)
    if not m_pe:
        raise ValueError("P/E value not found in 24HMoney keyStatistic")

    pe_val = round(float(m_pe.group(1)), 2)
    pb_val = round(float(m_pb.group(1)), 2) if m_pb else None
    if pe_val <= 0 or pe_val > 200:
        raise ValueError(f"Unrealistic P/E from 24HMoney: {pe_val}")

    obs_date: str | None = None
    m_ts = re.search(r"update_timestamp\s*:\s*(\d{9,11})", html)
    if m_ts:
        obs_date = datetime.fromtimestamp(int(m_ts.group(1)), tz=VN_TZ).strftime("%Y-%m-%d")
    if not obs_date:
        m_d = re.search(r"(\d{2})\\u002F(\d{2})\\u002F(\d{4})", html)
        if m_d:
            obs_date = f"{m_d.group(3)}-{m_d.group(2)}-{m_d.group(1)}"
    if not _parse_date_str(obs_date):
        raise ValueError("24HMoney did not supply a valid observation date")

    return pe_val, pb_val, obs_date


def fetch_pe_pb_24hmoney(timeout: int = 12) -> tuple[float, float | None, str, str]:
    """
    Primary: 24HMoney SSR page (https://24hmoney.vn/indices/vn-index).
    Backup: 24HMoney JSON API (key-statistic-history?floor_code=10&type=2).
    Returns (pe_ttm, pb, observed_date, source_url).
    """
    try:
        resp = requests.get(MONEY24H_VNINDEX_PAGE, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        pe_val, pb_val, obs_date = parse_24hmoney_vnindex_html(resp.text)
        return pe_val, pb_val, obs_date, MONEY24H_VNINDEX_PAGE
    except Exception as exc_ssr:
        print(f"[VAL][PE][WARN] 24HMoney SSR lỗi ({exc_ssr}) -> thử 24HMoney JSON API.")

    resp = requests.get(
        MONEY24H_KEY_STAT_HIST_URL,
        params={"floor_code": "10", "type": "2"},
        headers={**HEADERS, "Origin": "https://24hmoney.vn", "Referer": "https://24hmoney.vn/"},
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json().get("data") or []
    if not data:
        raise ValueError("24HMoney JSON key-statistic-history returned empty data")
    latest = max(data, key=lambda x: int(x.get("trading_date", 0)))
    pe_val = _clean_float(latest.get("pe"))
    pb_val = _clean_float(latest.get("pb"))
    if pe_val is None or pe_val <= 0:
        raise ValueError("24HMoney JSON latest pe is invalid")
    obs_date = datetime.fromtimestamp(int(latest["trading_date"]), tz=VN_TZ).strftime("%Y-%m-%d")
    return round(pe_val, 2), (round(pb_val, 2) if pb_val is not None else None), obs_date, MONEY24H_KEY_STAT_HIST_URL


def collect_pe_pb_csv_only(
    history_rows: list[dict[str, Any]],
    updated_at: str,
    ref_date: date | None = None,
    is_fallback: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Fallback CSV_MANUAL loader for pe_ttm and pb (preserves exact original observed_date for 14-day SLA).
    """
    pe_val, pe_date, pe_src = _latest_non_null_from_history(history_rows, "pe_ttm", "pe_source")
    pb_val, pb_date, pb_src = _latest_non_null_from_history(history_rows, "pb", "pe_source")

    pe_meta = {
        "value": pe_val,
        "source": pe_src or "CSV_MANUAL (data/history/valuation_history.csv)",
        "source_url": "",
        "observed_date": pe_date,
        "updated_at": updated_at,
        "unit": "x",
        "quality_status": evaluate_sla_status("pe_ttm", pe_val, pe_date, is_fallback=is_fallback, ref_date=ref_date, use_daily_pe_sla=False),
    }
    pb_meta = {
        "value": pb_val,
        "source": pb_src or "CSV_MANUAL (data/history/valuation_history.csv)",
        "source_url": "",
        "observed_date": pb_date,
        "updated_at": updated_at,
        "unit": "x",
        "quality_status": evaluate_sla_status("pb", pb_val, pb_date, is_fallback=is_fallback, ref_date=ref_date, use_daily_pe_sla=False),
    }
    return pe_meta, pb_meta


def collect_pe_pb(
    history_rows: list[dict[str, Any]],
    prev_snapshot: dict[str, Any],
    updated_at: str,
    ref_date: date | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Primary: 24HMoney (daily automated, SLA 3 trading days).
    Fallback: CSV_MANUAL (SLA 14 calendar days, preserving original observed_date) -> Last-Known-Good.
    """
    try:
        pe_val, pb_val, obs_date, src_url = fetch_pe_pb_24hmoney()
        pe_meta = {
            "value": pe_val,
            "source": "24HMoney (VN-Index P/E TTM)",
            "source_url": src_url,
            "observed_date": obs_date,
            "updated_at": updated_at,
            "unit": "x",
            "quality_status": evaluate_sla_status("pe_ttm", pe_val, obs_date, is_fallback=False, ref_date=ref_date, use_daily_pe_sla=True),
        }
        pb_meta = {
            "value": pb_val,
            "source": "24HMoney (VN-Index P/B)",
            "source_url": src_url,
            "observed_date": obs_date if pb_val is not None else None,
            "updated_at": updated_at,
            "unit": "x",
            "quality_status": evaluate_sla_status("pb", pb_val, obs_date, is_fallback=False, ref_date=ref_date, use_daily_pe_sla=True),
        }
        return pe_meta, pb_meta
    except Exception as exc:
        print(f"[VAL][PE][WARN] 24HMoney lỗi ({exc}) -> chuyển CSV_MANUAL / last-known-good.")

    pe_meta, pb_meta = collect_pe_pb_csv_only(history_rows, updated_at, ref_date=ref_date, is_fallback=True)
    if pe_meta["value"] is None:
        prev_pe = _clean_float(prev_snapshot.get("pe_ttm"))
        prev_pe_dt = (prev_snapshot.get("sources") or {}).get("pe_ttm", {}).get("observed_date")
        if prev_pe is not None:
            pe_meta["value"] = prev_pe
            pe_meta["observed_date"] = prev_pe_dt
            pe_meta["source"] = "Last-Known-Good"
            pe_meta["quality_status"] = evaluate_sla_status("pe_ttm", prev_pe, prev_pe_dt, is_fallback=True, ref_date=ref_date, use_daily_pe_sla=False)
    if pb_meta["value"] is None:
        prev_pb = _clean_float(prev_snapshot.get("pb"))
        prev_pb_dt = (prev_snapshot.get("sources") or {}).get("pb", {}).get("observed_date")
        if prev_pb is not None:
            pb_meta["value"] = prev_pb
            pb_meta["observed_date"] = prev_pb_dt
            pb_meta["source"] = "Last-Known-Good"
            pb_meta["quality_status"] = evaluate_sla_status("pb", prev_pb, prev_pb_dt, is_fallback=True, ref_date=ref_date, use_daily_pe_sla=False)
    return pe_meta, pb_meta


# =========================================================================
# 3. DEPOSIT RATE 12M PARSER (CAFEF 10-BANK BASKET + BIG4, MEDIAN ONLY)
# =========================================================================


def _match_bank_code(raw_name: str) -> str | None:
    low = re.sub(r"\s+", " ", raw_name or "").strip().lower()
    for code, aliases in TARGET_BANKS_10.items():
        for alias in aliases:
            if low == alias or (len(alias) >= 4 and alias in low):
                return code
    return None


def parse_cafef_deposit_html(html: str) -> dict[str, Any]:
    """
    Parse CafeF's single server-rendered deposit rate HTML table (kênh tại quầy, trả lãi cuối kỳ).
    Extracts 12M rate for the 10-bank basket & Big 4 subset.
    Uses MEDIAN as the official metric to resist outliers; mean is secondary metadata only.
    """
    if not html or "<table" not in html.lower():
        raise ValueError("CafeF HTML contains no table")

    obs_date: str | None = None
    m_dt = re.search(r"ngày\s+(\d{2})/(\d{2})/(\d{4})", html, re.I)
    if m_dt:
        obs_date = f"{m_dt.group(3)}-{m_dt.group(2)}-{m_dt.group(1)}"

    if not _parse_date_str(obs_date):
        raise ValueError("CafeF did not supply a valid observation date")

    tables = re.findall(r"<table[^>]*>.*?</table>", html, re.S | re.I)
    bank_rates: dict[str, float] = {}

    for tbl in tables:
        trs = re.findall(r"<tr[^>]*>(.*?)</tr>", tbl, re.S | re.I)
        if len(trs) < 5:
            continue
        header_cells = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip().lower()
            for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", trs[0], re.S | re.I)
        ]
        idx_12m: int | None = None
        for idx, htxt in enumerate(header_cells):
            if re.search(r"\b12\s*(?:tháng|thang|t|m)\b|^12tháng$", htxt.replace(" ", "")):
                idx_12m = idx
                break
            if "12" in htxt and ("tháng" in htxt or "thang" in htxt):
                idx_12m = idx
                break
        if idx_12m is None:
            continue

        for tr in trs[1:]:
            tds = [
                re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip()
                for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)
            ]
            if len(tds) <= idx_12m:
                continue
            code = _match_bank_code(tds[0])
            if not code or code in bank_rates:
                continue
            rate = _clean_float(tds[idx_12m])
            if rate is not None and 0.5 <= rate <= 20.0:
                bank_rates[code] = round(rate, 4)

        if len(bank_rates) >= 4:
            break

    if len(bank_rates) < 4:
        raise ValueError(f"CafeF table yielded insufficient target banks ({len(bank_rates)}/10)")

    vals_10 = [bank_rates[k] for k in TARGET_BANKS_10 if k in bank_rates]
    vals_big4 = [bank_rates[k] for k in BIG4_BANKS if k in bank_rates]

    median_10 = round(float(statistics.median(vals_10)), 4)
    mean_10 = round(float(statistics.mean(vals_10)), 4)
    median_big4 = round(float(statistics.median(vals_big4)), 4) if vals_big4 else None
    mean_big4 = round(float(statistics.mean(vals_big4)), 4) if vals_big4 else None

    return {
        "deposit_rate_12m_pct": median_10,
        "big4_deposit_rate_12m_pct": median_big4,
        "observed_date": obs_date,
        "bank_rates": bank_rates,
        "banks_covered": len(vals_10),
        "big4_covered": len(vals_big4),
        "mean_10b_pct": mean_10,
        "mean_big4_pct": mean_big4,
    }


def collect_deposit_rates(
    history_rows: list[dict[str, Any]],
    prev_snapshot: dict[str, Any],
    updated_at: str,
    ref_date: date | None = None,
    timeout: int = 12,
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        resp = requests.get(CAFEF_DEPOSIT_URL, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        parsed = parse_cafef_deposit_html(resp.text)
        obs_date = parsed["observed_date"]
        med_10 = parsed["deposit_rate_12m_pct"]
        med_b4 = parsed["big4_deposit_rate_12m_pct"]
        dep_meta = {
            "value": med_10,
            "source": "CafeF HTML Table (10 NH, tại quầy, cuối kỳ — Median)",
            "source_url": CAFEF_DEPOSIT_URL,
            "observed_date": obs_date,
            "updated_at": updated_at,
            "unit": "% p.a.",
            "quality_status": evaluate_sla_status("deposit_rate_12m_pct", med_10, obs_date, is_fallback=False, ref_date=ref_date),
            "aggregation": "median",
            "channel": "counter_end_of_term_personal",
            "banks_covered": parsed["banks_covered"],
            "mean_10b_pct_reference": parsed["mean_10b_pct"],
            "bank_rates": parsed["bank_rates"],
        }
        b4_meta = {
            "value": med_b4,
            "source": "CafeF HTML Table (Big4: VCB/BID/CTG/Agribank — Median)",
            "source_url": CAFEF_DEPOSIT_URL,
            "observed_date": obs_date,
            "updated_at": updated_at,
            "unit": "% p.a.",
            "quality_status": evaluate_sla_status("big4_deposit_rate_12m_pct", med_b4, obs_date, is_fallback=False, ref_date=ref_date),
            "aggregation": "median",
            "banks_covered": parsed["big4_covered"],
            "mean_big4_pct_reference": parsed["mean_big4_pct"],
        }
        return dep_meta, b4_meta
    except Exception as exc:
        print(f"[VAL][DEPOSIT][WARN] CafeF lỗi ({exc}) -> chuyển CSV_MANUAL / last-known-good.")

    csv_10, csv_10_date, csv_10_src = _latest_non_null_from_history(history_rows, "deposit_rate_12m_pct", "deposit_source")
    csv_b4, csv_b4_date, _ = _latest_non_null_from_history(history_rows, "big4_deposit_rate_12m_pct", "deposit_source")

    if csv_10 is None:
        csv_10 = _clean_float(prev_snapshot.get("deposit_rate_12m_pct"))
        csv_10_date = (prev_snapshot.get("sources") or {}).get("deposit_rate_12m_pct", {}).get("observed_date")
        csv_10_src = "Last-Known-Good"
    else:
        csv_10_src = csv_10_src or "CSV_MANUAL (valuation_history.csv)"

    if csv_b4 is None:
        csv_b4 = _clean_float(prev_snapshot.get("big4_deposit_rate_12m_pct"))
        csv_b4_date = (prev_snapshot.get("sources") or {}).get("big4_deposit_rate_12m_pct", {}).get("observed_date")

    dep_meta = {
        "value": csv_10,
        "source": csv_10_src,
        "source_url": "",
        "observed_date": csv_10_date,
        "updated_at": updated_at,
        "unit": "% p.a.",
        "quality_status": evaluate_sla_status("deposit_rate_12m_pct", csv_10, csv_10_date, is_fallback=True, ref_date=ref_date),
        "aggregation": "median",
        "channel": "counter_end_of_term_personal",
    }
    b4_meta = {
        "value": csv_b4,
        "source": csv_10_src if csv_b4 is not None else "CSV_MANUAL (valuation_history.csv)",
        "source_url": "",
        "observed_date": csv_b4_date,
        "updated_at": updated_at,
        "unit": "% p.a.",
        "quality_status": evaluate_sla_status("big4_deposit_rate_12m_pct", csv_b4, csv_b4_date, is_fallback=True, ref_date=ref_date),
        "aggregation": "median",
    }
    return dep_meta, b4_meta


# =========================================================================
# 4. VN 10Y G-BOND COLLECTOR (WGB PRIMARY -> TRADINGECONOMICS -> CSV / LKG)
# =========================================================================


def fetch_vn10y_wgb(timeout: int = 15) -> tuple[float, str]:
    """Primary: WorldGovernmentBonds wp-json historical API (zero Cloudflare, 3 decimals)."""
    h = {
        **HEADERS,
        "Origin": "https://www.worldgovernmentbonds.com",
        "Referer": WGB_VN10Y_REFERER,
    }
    resp = requests.post(WGB_VN10Y_URL, json={"GLOBALVAR": WGB_VN10Y_GLOBALVAR}, headers=h, timeout=timeout)
    resp.raise_for_status()
    j = resp.json()
    res = j.get("result") or {}
    val = _clean_float(res.get("ultimoValore"))
    ts = str(res.get("ultimoTimestamp") or "").strip()
    obs_date = ts[:10] if _parse_date_str(ts[:10]) else None

    if val is None or obs_date is None:
        quote = res.get("quote") or {}
        if isinstance(quote, dict) and quote:
            latest = max(quote.values(), key=lambda x: str(x.get("DATA_VAL", "")))
            val = _clean_float(latest.get("CLOSE_VAL"))
            obs_date = str(latest.get("DATA_VAL", ""))[:10]

    if val is None or not obs_date:
        raise ValueError("WGB returned no valid VN 10Y yield/date")
    return round(val, 3), obs_date


def parse_te_vn10y_html(html: str) -> tuple[float, str]:
    m_desc = re.search(r'id="metaDesc"[^>]*content="(.*?)"', html, re.I | re.S)
    desc = m_desc.group(1) if m_desc else html[:4000]
    m_val = re.search(r"(?:to|at)\s+(\d+\.\d{1,3})\s*%\s+on\s+([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4})", desc, re.I)
    if not m_val:
        raise ValueError("Could not parse VN 10Y yield & date from TradingEconomics HTML")
    val = round(float(m_val.group(1)), 4)
    month_num = MONTH_MAP.get(m_val.group(2).lower())
    if not month_num:
        raise ValueError(f"Unknown month name: {m_val.group(2)}")
    obs_date = f"{int(m_val.group(4)):04d}-{month_num:02d}-{int(m_val.group(3)):02d}"
    return val, obs_date


def collect_vn10y_bond(
    history_rows: list[dict[str, Any]],
    prev_snapshot: dict[str, Any],
    updated_at: str,
    ref_date: date | None = None,
    timeout: int = 12,
) -> dict[str, Any]:
    try:
        val, obs_date = fetch_vn10y_wgb(timeout=timeout)
        return {
            "value": val,
            "source": "WorldGovernmentBonds (Vietnam 10Y G-Bond)",
            "source_url": WGB_VN10Y_REFERER,
            "observed_date": obs_date,
            "updated_at": updated_at,
            "unit": "% p.a.",
            "quality_status": evaluate_sla_status("government_bond_10y_pct", val, obs_date, is_fallback=False, ref_date=ref_date),
        }
    except Exception as exc_wgb:
        print(f"[VAL][VN10Y][WARN] WorldGovernmentBonds lỗi ({exc_wgb}) -> thử TradingEconomics.")

    try:
        resp = requests.get(TE_VN10Y_URL, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        val, obs_date = parse_te_vn10y_html(resp.text)
        return {
            "value": val,
            "source": "TradingEconomics (Vietnam 10Y G-Bond — Fallback)",
            "source_url": TE_VN10Y_URL,
            "observed_date": obs_date,
            "updated_at": updated_at,
            "unit": "% p.a.",
            "quality_status": evaluate_sla_status("government_bond_10y_pct", val, obs_date, is_fallback=True, ref_date=ref_date),
        }
    except Exception as exc_te:
        print(f"[VAL][VN10Y][WARN] TradingEconomics lỗi ({exc_te}) -> chuyển CSV_MANUAL / last-known-good.")

    csv_val, csv_date, csv_src = _latest_non_null_from_history(history_rows, "government_bond_10y_pct", "bond_source")
    if csv_val is None:
        csv_val = _clean_float(prev_snapshot.get("government_bond_10y_pct"))
        csv_date = (prev_snapshot.get("sources") or {}).get("government_bond_10y_pct", {}).get("observed_date")
        csv_src = "Last-Known-Good"
    else:
        csv_src = csv_src or "CSV_MANUAL (valuation_history.csv)"

    return {
        "value": csv_val,
        "source": csv_src,
        "source_url": "",
        "observed_date": csv_date,
        "updated_at": updated_at,
        "unit": "% p.a.",
        "quality_status": evaluate_sla_status("government_bond_10y_pct", csv_val, csv_date, is_fallback=True, ref_date=ref_date),
    }


# =========================================================================
# 5. OPTIONAL WORLDPERATIO REFERENCE ONLY (NEVER MIXED INTO PE_TTM)
# =========================================================================


def fetch_worldperatio_reference(updated_at: str, timeout: int = 10) -> dict[str, Any] | None:
    """
    Strictly independent reference metadata ONLY. NEVER used in pe_ttm or spread formulas.
    """
    try:
        resp = requests.get(WORLDPERATIO_VN_URL, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        txt = re.sub(r"<script[^>]*>.*?</script>", " ", resp.text, flags=re.S | re.I)
        txt = re.sub(r"<style[^>]*>.*?</style>", " ", txt, flags=re.S | re.I)
        txt = re.sub(r"<[^>]+>", " ", txt)
        txt = re.sub(r"\s+", " ", txt)
        m = re.search(r"Vietnam Stock Market is\s+(\d+\.\d{1,3})\s*,\s*calculated on\s+(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", txt, re.I)
        if not m:
            return None
        val = round(float(m.group(1)), 2)
        m_num = MONTH_MAP.get(m.group(3).lower())
        obs_date = f"{int(m.group(4)):04d}-{m_num:02d}-{int(m.group(2)):02d}" if m_num else None
        return {
            "value": val,
            "source": "WorldPERatio (Reference Only — NOT used in pe_ttm/spreads)",
            "source_url": WORLDPERATIO_VN_URL,
            "observed_date": obs_date,
            "updated_at": updated_at,
            "unit": "x",
            "quality_status": "FRESH" if obs_date else "FALLBACK",
        }
    except Exception:
        return None


def collect_all_valuation_inputs(
    csv_path: Path,
    prev_snapshot: dict[str, Any] | None = None,
    ref_date: date | None = None,
    fetch_reference_worldpe: bool = True,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """
    Orchestrates fault-isolated collection and idempotent history upsert.
    Returns (collected_meta_by_metric, updated_history_rows).
    """
    prev_snapshot = prev_snapshot or {}
    updated_at = now_iso_vn()
    history_rows = load_valuation_history(csv_path)

    vnindex_meta = collect_vnindex(history_rows, prev_snapshot, updated_at, ref_date=ref_date)
    pe_meta, pb_meta = collect_pe_pb(history_rows, prev_snapshot, updated_at, ref_date=ref_date)
    dep_meta, b4_meta = collect_deposit_rates(history_rows, prev_snapshot, updated_at, ref_date=ref_date)
    bond_meta = collect_vn10y_bond(history_rows, prev_snapshot, updated_at, ref_date=ref_date)

    # Idempotently upsert live FRESH observations into valuation_history.csv keyed by their own observed_date
    updates_by_date: dict[str, dict[str, Any]] = {}
    if vnindex_meta["value"] is not None and vnindex_meta["observed_date"] and vnindex_meta["quality_status"] in ("FRESH", "FALLBACK"):
        if "CSV_MANUAL" not in vnindex_meta["source"] and "Last-Known-Good" not in vnindex_meta["source"]:
            updates_by_date.setdefault(vnindex_meta["observed_date"], {})["vnindex"] = vnindex_meta["value"]
    if pe_meta["value"] is not None and pe_meta["observed_date"] and pe_meta["quality_status"] == "FRESH":
        p_rec = updates_by_date.setdefault(pe_meta["observed_date"], {})
        p_rec["pe_ttm"] = pe_meta["value"]
        if pb_meta["value"] is not None:
            p_rec["pb"] = pb_meta["value"]
        p_rec["pe_source"] = pe_meta["source"]
    if dep_meta["value"] is not None and dep_meta["observed_date"] and dep_meta["quality_status"] == "FRESH":
        d_rec = updates_by_date.setdefault(dep_meta["observed_date"], {})
        d_rec["deposit_rate_12m_pct"] = dep_meta["value"]
        if b4_meta["value"] is not None:
            d_rec["big4_deposit_rate_12m_pct"] = b4_meta["value"]
        d_rec["deposit_source"] = dep_meta["source"]
    if bond_meta["value"] is not None and bond_meta["observed_date"] and bond_meta["quality_status"] in ("FRESH", "FALLBACK"):
        if "CSV_MANUAL" not in bond_meta["source"] and "Last-Known-Good" not in bond_meta["source"]:
            b_rec = updates_by_date.setdefault(bond_meta["observed_date"], {})
            b_rec["government_bond_10y_pct"] = bond_meta["value"]
            b_rec["bond_source"] = bond_meta["source"]

    if updates_by_date:
        history_rows = upsert_valuation_history(csv_path, history_rows, updates_by_date)

    collected: dict[str, dict[str, Any]] = {
        "vnindex": vnindex_meta,
        "pe_ttm": pe_meta,
        "pb": pb_meta,
        "pe_forward": {
            "value": None,
            "source": "UNAVAILABLE (No free reliable consensus source)",
            "source_url": "",
            "observed_date": None,
            "updated_at": updated_at,
            "unit": "x",
            "quality_status": "MISSING",
        },
        "eps_growth_pct": {
            "value": None,
            "source": "UNAVAILABLE (No free reliable consensus source)",
            "source_url": "",
            "observed_date": None,
            "updated_at": updated_at,
            "unit": "%",
            "quality_status": "MISSING",
        },
        "deposit_rate_12m_pct": dep_meta,
        "big4_deposit_rate_12m_pct": b4_meta,
        "government_bond_10y_pct": bond_meta,
    }

    if fetch_reference_worldpe:
        ref_wpe = fetch_worldperatio_reference(updated_at)
        if ref_wpe is not None:
            collected["pe_reference_worldperatio"] = ref_wpe

    return collected, history_rows
