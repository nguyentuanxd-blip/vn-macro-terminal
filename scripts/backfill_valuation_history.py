#!/usr/bin/env python3
"""
Standalone Historical Backfill & External CSV Import Tool (V1.2 — DATA-FIRST, 0 NEW DEPS):
1. Default mode: Backfills real verified history (from 2018-01-01 to present) into
   data/history/valuation_history.csv (and standardized 7-column daily export
   data/history/valuation_standardized_daily.csv):
   - vnindex: DNSE Entrade API (fallback: VCI Chart API) -> 2018-01-02 .. present
   - government_bond_10y_pct: WorldGovernmentBonds wp-json API -> 2018-01-01 .. present
     (homogeneous daily series; NEVER mixed with HNX/VBMA)
   - pe_ttm & pb: AriStock public daily chart + 15-row table (vn-index-pe, vn-index-pb,
     3Y daily 2023-12..present) merged with 24HMoney (2023-03..present), non-null upsert
   - big4_deposit_rate_12m_pct: AriStock public daily/weekly (vn-dep12-big4, 2023-12..present)
   - deposit_rate_12m_pct: CafeF 10-bank median (current day + accumulated daily)
   - gov_bond_10y_hnx (AriStock vn-gb-10y): saved strictly SEPARATELY in
     data/history/reference/gov_bond_10y_hnx_aristock_daily.csv (never mixed into WGB!)
2. --import-csv <path>: Merges user-exported CSV (AmiBroker / DataPro / Vietstock / WiChart),
   normalizing DD/MM/YYYY or YYYY-MM-DD dates and overwriting ONLY non-null columns.
   Supports both `government_bond_10y_pct` and `gov_bond_10y_pct` headers.
3. Strict NO-INTERPOLATION guarantee: missing historical dates stay empty (null).
"""

from __future__ import annotations

import argparse
import csv
import html as html_lib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from collectors.valuation_collector import (
    CAFEF_DEPOSIT_URL,
    DNSE_VNINDEX_URL,
    HEADERS,
    MONEY24H_KEY_STAT_HIST_URL,
    VCI_VNINDEX_URL,
    VN_TZ,
    WGB_VN10Y_GLOBALVAR,
    WGB_VN10Y_REFERER,
    WGB_VN10Y_URL,
    _clean_float,
    fetch_pe_pb_24hmoney,
    load_valuation_history,
    parse_cafef_deposit_html,
    upsert_valuation_history,
)

DEFAULT_CSV_PATH = BASE_DIR / "data" / "history" / "valuation_history.csv"
STANDARDIZED_DAILY_CSV = BASE_DIR / "data" / "history" / "valuation_standardized_daily.csv"
REFERENCE_DIR = BASE_DIR / "data" / "history" / "reference"
DEFAULT_START_DATE = "2018-01-01"
ARISTOCK_BASE_URL = "https://aristock.vn/vi-mo/"

STANDARDIZED_FIELDNAMES = [
    "date",
    "pe_ttm",
    "pb",
    "deposit_rate_12m_pct",
    "big4_deposit_rate_12m_pct",
    "pe_source",
    "gov_bond_10y_pct",
]


def normalize_date_flexible(raw: str | None) -> str | None:
    """Normalize YYYY-MM-DD, DD/MM/YYYY, YYYY/MM/DD, DD-MM-YYYY -> YYYY-MM-DD."""
    s = (raw or "").strip()
    if not s:
        return None
    s_part = s.split()[0]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s_part, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def parse_aristock_html_series(html_text: str) -> dict[str, float]:
    """
    Extract dated observations from AriStock's public page:
    1. Embedded chart JSON: "x":["DD/MM/YYYY",...],"s":[{"n":...,"c":0,"y":[...]}]
    2. Public 15-row latest HTML table (DD/MM/YYYY | value with comma decimal)
    Returns {YYYY-MM-DD: float_value} without any interpolation.
    """
    points: dict[str, float] = {}
    unesc = html_lib.unescape(html_text or "")

    m = re.search(r'"x":(\[[^\]]+\]),"s":\[\{"n":"[^"]+","c":\d+,"y":(\[[^\]]+\])', unesc)
    if m:
        try:
            xs = json.loads(m.group(1))
            ys = json.loads(m.group(2))
            for d_raw, v_raw in zip(xs, ys):
                d_iso = normalize_date_flexible(str(d_raw))
                v_num = _clean_float(v_raw)
                if d_iso and v_num is not None:
                    points[d_iso] = round(v_num, 4)
        except Exception:
            pass

    # Overlay latest 15-row HTML table (higher display precision / most recent day)
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html_text or "", re.S | re.I)[1:]:
        tds = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x)).strip()
            for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)
        ]
        if len(tds) >= 2 and re.match(r"^\d{2}/\d{2}/20\d{2}$", tds[0]):
            d_iso = normalize_date_flexible(tds[0])
            v_num = _clean_float(tds[1].replace(",", "."))
            if d_iso and v_num is not None:
                points[d_iso] = round(v_num, 4)

    return points


def backfill_aristock_series(slug: str, start_date: str = DEFAULT_START_DATE) -> dict[str, float]:
    """Fetch public AriStock dated history for a given macro/valuation slug."""
    url = f"{ARISTOCK_BASE_URL}{slug}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        pts = parse_aristock_html_series(resp.text)
        filtered = {d: v for d, v in pts.items() if d >= start_date}
        print(
            f"[BACKFILL][ARISTOCK] {slug}: {len(filtered)} phiên "
            f"({min(filtered) if filtered else '-'} .. {max(filtered) if filtered else '-'})"
        )
        return filtered
    except Exception as exc:
        print(f"[BACKFILL][ARISTOCK][WARN] {slug} lỗi: {exc}")
        return {}


def backfill_vnindex(start_date: str = DEFAULT_START_DATE) -> dict[str, dict[str, Any]]:
    """Fetch real daily VN-Index closing prices since start_date (DNSE -> VCI fallback)."""
    start_ts = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    now_ts = int(datetime.now(timezone.utc).timestamp())
    out: dict[str, dict[str, Any]] = {}

    try:
        resp = requests.get(
            DNSE_VNINDEX_URL,
            params={"from": start_ts, "to": now_ts, "symbol": "VNINDEX", "resolution": "1D"},
            headers=HEADERS,
            timeout=20,
        )
        resp.raise_for_status()
        j = resp.json()
        for ts, cl in zip(j.get("t") or [], j.get("c") or []):
            val = _clean_float(cl)
            if val is not None and val > 0:
                d = datetime.fromtimestamp(int(ts), tz=VN_TZ).strftime("%Y-%m-%d")
                if d >= start_date:
                    out[d] = {"vnindex": round(val, 2)}
        if out:
            print(f"[BACKFILL][VNINDEX] DNSE: {len(out)} phiên ({min(out)} .. {max(out)})")
            return out
    except Exception as exc:
        print(f"[BACKFILL][VNINDEX][WARN] DNSE lỗi ({exc}) -> chuyển VCI.")

    try:
        resp = requests.post(
            VCI_VNINDEX_URL,
            json={"timeFrame": "ONE_DAY", "symbols": ["VNINDEX"], "to": now_ts, "countBack": 3000},
            headers={**HEADERS, "Origin": "https://trading.vietcap.com.vn", "Referer": "https://trading.vietcap.com.vn/"},
            timeout=20,
        )
        resp.raise_for_status()
        arr = resp.json()
        if isinstance(arr, list) and arr:
            for ts, cl in zip(arr[0].get("t") or [], arr[0].get("c") or []):
                val = _clean_float(cl)
                if val is not None and val > 0:
                    d = datetime.fromtimestamp(int(ts), tz=VN_TZ).strftime("%Y-%m-%d")
                    if d >= start_date:
                        out[d] = {"vnindex": round(val, 2)}
        print(f"[BACKFILL][VNINDEX] VCI: {len(out)} phiên ({min(out) if out else '-'} .. {max(out) if out else '-'})")
    except Exception as exc:
        print(f"[BACKFILL][VNINDEX][WARN] VCI lỗi: {exc}")

    return out


def backfill_vn10y_wgb(start_date: str = DEFAULT_START_DATE) -> dict[str, dict[str, Any]]:
    """Fetch real daily Vietnam 10Y G-Bond yields from WorldGovernmentBonds (homogeneous series)."""
    out: dict[str, dict[str, Any]] = {}
    try:
        resp = requests.post(
            WGB_VN10Y_URL,
            json={"GLOBALVAR": WGB_VN10Y_GLOBALVAR},
            headers={**HEADERS, "Origin": "https://www.worldgovernmentbonds.com", "Referer": WGB_VN10Y_REFERER},
            timeout=20,
        )
        resp.raise_for_status()
        quote = (resp.json().get("result") or {}).get("quote") or {}
        if isinstance(quote, dict):
            for rec in quote.values():
                d = str(rec.get("DATA_VAL") or "")[:10]
                val = _clean_float(rec.get("CLOSE_VAL"))
                if d >= start_date and val is not None and 0.1 <= val <= 25.0:
                    out[d] = {
                        "government_bond_10y_pct": round(val, 3),
                        "bond_source": "WorldGovernmentBonds (VN 10Y G-Bond)",
                    }
        print(f"[BACKFILL][VN10Y] WorldGovernmentBonds: {len(out)} phiên ({min(out) if out else '-'} .. {max(out) if out else '-'})")
    except Exception as exc:
        print(f"[BACKFILL][VN10Y][WARN] WGB lỗi: {exc}")
    return out


def backfill_pe_pb_24hmoney(start_date: str = DEFAULT_START_DATE) -> dict[str, dict[str, Any]]:
    """Fetch real historical VN-Index P/E TTM & P/B from 24HMoney public JSON + live SSR."""
    out: dict[str, dict[str, Any]] = {}
    h = {**HEADERS, "Origin": "https://24hmoney.vn", "Referer": "https://24hmoney.vn/"}

    for t_code in ("6", "5", "4", "3", "2"):
        try:
            resp = requests.get(
                MONEY24H_KEY_STAT_HIST_URL,
                params={"floor_code": "10", "type": t_code},
                headers=h,
                timeout=12,
            )
            resp.raise_for_status()
            for item in resp.json().get("data") or []:
                ts = item.get("trading_date")
                pe = _clean_float(item.get("pe"))
                pb = _clean_float(item.get("pb"))
                if ts is None or pe is None or pe <= 0:
                    continue
                d = datetime.fromtimestamp(int(ts), tz=VN_TZ).strftime("%Y-%m-%d")
                if d >= start_date:
                    rec: dict[str, Any] = {
                        "pe_ttm": round(pe, 2),
                        "pe_source": "24HMoney (VN-Index P/E & P/B)",
                    }
                    if pb is not None and pb > 0:
                        rec["pb"] = round(pb, 2)
                    out[d] = rec
        except Exception as exc:
            print(f"[BACKFILL][PE/PB][WARN] 24HMoney type={t_code} lỗi: {exc}")

    try:
        pe_live, pb_live, obs_date, _ = fetch_pe_pb_24hmoney()
        if obs_date >= start_date:
            rec = {"pe_ttm": pe_live, "pe_source": "24HMoney (VN-Index P/E TTM)"}
            if pb_live is not None:
                rec["pb"] = pb_live
            out[obs_date] = rec
    except Exception as exc:
        print(f"[BACKFILL][PE/PB][WARN] 24HMoney live SSR lỗi: {exc}")

    print(f"[BACKFILL][PE/PB] 24HMoney: {len(out)} phiên ({min(out) if out else '-'} .. {max(out) if out else '-'})")
    return out


def backfill_deposit_current_only() -> dict[str, dict[str, Any]]:
    """Fetch current-day 10-bank median + Big4 12M deposit rate from CafeF."""
    out: dict[str, dict[str, Any]] = {}
    try:
        resp = requests.get(CAFEF_DEPOSIT_URL, headers=HEADERS, timeout=12)
        resp.raise_for_status()
        parsed = parse_cafef_deposit_html(resp.text)
        d = parsed["observed_date"]
        out[d] = {
            "deposit_rate_12m_pct": parsed["deposit_rate_12m_pct"],
            "big4_deposit_rate_12m_pct": parsed["big4_deposit_rate_12m_pct"],
            "deposit_source": "CafeF HTML Table (10 NH, tại quầy, cuối kỳ — Median)",
        }
        print(
            f"[BACKFILL][DEPOSIT] CafeF hiện tại ({d}): 10NH={parsed['deposit_rate_12m_pct']}%, "
            f"Big4={parsed['big4_deposit_rate_12m_pct']}%"
        )
    except Exception as exc:
        print(f"[BACKFILL][DEPOSIT][WARN] CafeF lỗi: {exc}")
    return out


def export_hnx_bond_reference(hnx_points: dict[str, float], out_path: Path) -> None:
    """Save AriStock HNX 10Y par yield to a separate reference CSV (never mixed into WGB)."""
    if not hnx_points:
        return
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["date", "gov_bond_10y_pct", "source", "frequency", "source_url"])
        writer.writeheader()
        for d in sorted(hnx_points.keys()):
            writer.writerow(
                {
                    "date": d,
                    "gov_bond_10y_pct": round(hnx_points[d], 3),
                    "source": "HNX par yield via AriStock",
                    "frequency": "daily",
                    "source_url": f"{ARISTOCK_BASE_URL}vn-gb-10y",
                }
            )


def export_standardized_daily_csv(rows: list[dict[str, Any]], out_path: Path = STANDARDIZED_DAILY_CSV) -> None:
    """Export standardized 7-column daily schema: date,pe_ttm,pb,deposit_rate_12m_pct,big4_deposit_rate_12m_pct,pe_source,gov_bond_10y_pct."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".csv.tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=STANDARDIZED_FIELDNAMES)
        writer.writeheader()
        for r in rows:
            # Include row if any of the 6 value fields is present
            if all(r.get(k) is None for k in ("pe_ttm", "pb", "deposit_rate_12m_pct", "big4_deposit_rate_12m_pct", "government_bond_10y_pct")):
                continue
            writer.writerow(
                {
                    "date": r["date"],
                    "pe_ttm": "" if r.get("pe_ttm") is None else r["pe_ttm"],
                    "pb": "" if r.get("pb") is None else r["pb"],
                    "deposit_rate_12m_pct": "" if r.get("deposit_rate_12m_pct") is None else r["deposit_rate_12m_pct"],
                    "big4_deposit_rate_12m_pct": "" if r.get("big4_deposit_rate_12m_pct") is None else r["big4_deposit_rate_12m_pct"],
                    "pe_source": r.get("pe_source", "") if r.get("pe_ttm") is not None else "",
                    "gov_bond_10y_pct": "" if r.get("government_bond_10y_pct") is None else r["government_bond_10y_pct"],
                }
            )
    tmp.replace(out_path)


def import_external_csv(import_path: Path, target_csv: Path = DEFAULT_CSV_PATH) -> int:
    """
    Import & merge external CSV (AmiBroker / DataPro / Vietstock / WiChart / AriStock).
    Supports DD/MM/YYYY or YYYY-MM-DD dates; overwrites ONLY non-null columns.
    """
    if not import_path.exists():
        raise FileNotFoundError(f"Không tìm thấy file import: {import_path}")

    existing = load_valuation_history(target_csv)
    updates: dict[str, dict[str, Any]] = {}

    col_aliases = {
        "date": ("date", "ngay", "ngày", "trading_date", "time", "datetime"),
        "vnindex": ("vnindex", "vn-index", "close", "index", "price"),
        "pe_ttm": ("pe_ttm", "pe", "p/e", "p/e ttm", "vnindex_pe"),
        "pb": ("pb", "p/b", "vnindex_pb"),
        "deposit_rate_12m_pct": ("deposit_rate_12m_pct", "deposit_rate", "deposit_12m", "ls_12m", "ls12m", "lai_suat_12m"),
        "big4_deposit_rate_12m_pct": ("big4_deposit_rate_12m_pct", "big4_deposit_12m", "big4_ls12m", "big4"),
        "government_bond_10y_pct": ("government_bond_10y_pct", "gov_bond_10y_pct", "vn10y", "bond_10y", "tpcp_10y", "g_bond_10y"),
        "pe_source": ("pe_source", "source_pe"),
        "deposit_source": ("deposit_source", "source_deposit"),
        "bond_source": ("bond_source", "source_bond"),
        "notes": ("notes", "note", "ghi_chu"),
    }

    with open(import_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            return 0
        norm_headers = {h.strip().lower(): h for h in reader.fieldnames if h}

        def _pick(row: dict[str, str], canonical: str) -> str | None:
            for alias in col_aliases[canonical]:
                orig_col = norm_headers.get(alias)
                if orig_col and row.get(orig_col) not in (None, ""):
                    return row[orig_col]
            return None

        for row in reader:
            d = normalize_date_flexible(_pick(row, "date"))
            if not d:
                continue
            patch = updates.setdefault(d, {})
            for num_col in (
                "vnindex",
                "pe_ttm",
                "pb",
                "deposit_rate_12m_pct",
                "big4_deposit_rate_12m_pct",
                "government_bond_10y_pct",
            ):
                v = _clean_float(_pick(row, num_col))
                if v is not None:
                    patch[num_col] = v
            for str_col in ("pe_source", "deposit_source", "bond_source", "notes"):
                sv = (_pick(row, str_col) or "").strip()
                if sv:
                    patch[str_col] = sv
            if patch.get("pe_ttm") is not None and not patch.get("pe_source"):
                patch["pe_source"] = f"Imported CSV ({import_path.name})"
            if patch.get("deposit_rate_12m_pct") is not None and not patch.get("deposit_source"):
                patch["deposit_source"] = f"Imported CSV ({import_path.name})"
            if patch.get("government_bond_10y_pct") is not None and not patch.get("bond_source"):
                patch["bond_source"] = f"Imported CSV ({import_path.name})"

    if updates:
        merged = upsert_valuation_history(target_csv, existing, updates)
        export_standardized_daily_csv(merged)
        print(f"[IMPORT] Đã gộp {len(updates)} ngày từ {import_path.name} -> tổng {len(merged)} dòng trong {target_csv.name}.")
    else:
        print(f"[IMPORT][WARN] Không có dòng hợp lệ nào trong {import_path.name}.")
    return len(updates)


def run_backfill(
    target_csv: Path = DEFAULT_CSV_PATH,
    start_date: str = DEFAULT_START_DATE,
    reset_mock_seed: bool = False,
) -> list[dict[str, Any]]:
    existing = [] if reset_mock_seed else load_valuation_history(target_csv)
    if not reset_mock_seed:
        existing = [r for r in existing if "Phase 2 initial seed row" not in (r.get("notes") or "")]

    vn_map = backfill_vnindex(start_date)
    bond_map = backfill_vn10y_wgb(start_date)
    pe_24h_map = backfill_pe_pb_24hmoney(start_date)

    # AriStock public daily history (priority over 24HMoney on overlap dates, zero interpolation)
    ari_pe = backfill_aristock_series("vn-index-pe", start_date)
    ari_pb = backfill_aristock_series("vn-index-pb", start_date)
    ari_big4 = backfill_aristock_series("vn-dep12-big4", start_date)
    ari_hnx_10y = backfill_aristock_series("vn-gb-10y", start_date)
    export_hnx_bond_reference(ari_hnx_10y, REFERENCE_DIR / "gov_bond_10y_hnx_aristock_daily.csv")

    dep_map = backfill_deposit_current_only()

    merged_updates: dict[str, dict[str, Any]] = {}
    for src_map in (vn_map, bond_map, pe_24h_map):
        for d, patch in src_map.items():
            merged_updates.setdefault(d, {}).update(patch)

    # Overlay AriStock P/E, P/B, Big4 12M deposit (non-null only)
    for d, v in ari_pe.items():
        merged_updates.setdefault(d, {}).update({"pe_ttm": round(v, 2), "pe_source": "AriStock (vn-index-pe)"})
    for d, v in ari_pb.items():
        merged_updates.setdefault(d, {})["pb"] = round(v, 2)
    for d, v in ari_big4.items():
        rec = merged_updates.setdefault(d, {})
        rec["big4_deposit_rate_12m_pct"] = round(v, 3)
        if not rec.get("deposit_source"):
            rec["deposit_source"] = "AriStock (vn-dep12-big4)"

    # Overlay current-day CafeF 10-bank median
    for d, patch in dep_map.items():
        merged_updates.setdefault(d, {}).update(patch)

    rows = upsert_valuation_history(target_csv, existing, merged_updates)
    export_standardized_daily_csv(rows)

    n_vn = sum(1 for r in rows if r.get("vnindex") is not None)
    n_pe = sum(1 for r in rows if r.get("pe_ttm") is not None)
    n_pb = sum(1 for r in rows if r.get("pb") is not None)
    n_bond = sum(1 for r in rows if r.get("government_bond_10y_pct") is not None)
    n_dep = sum(1 for r in rows if r.get("deposit_rate_12m_pct") is not None)
    n_b4 = sum(1 for r in rows if r.get("big4_deposit_rate_12m_pct") is not None)
    print(
        f"[BACKFILL][DONE] {target_csv.name}: tổng={len(rows)} ngày | "
        f"vnindex={n_vn}, pe_ttm={n_pe}, pb={n_pb}, vn10y_wgb={n_bond}, "
        f"deposit_10b={n_dep}, big4_dep={n_b4}, hnx_10y_ref={len(ari_hnx_10y)}"
    )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill real historical valuation data or import external CSV.")
    parser.add_argument("--start-date", default=DEFAULT_START_DATE, help="Start date YYYY-MM-DD (default: 2018-01-01)")
    parser.add_argument("--csv-path", default=str(DEFAULT_CSV_PATH), help="Target valuation_history.csv path")
    parser.add_argument("--import-csv", default="", help="Path to external CSV to merge into valuation_history.csv")
    parser.add_argument("--reset", action="store_true", help="Rebuild CSV from scratch (drops prior rows)")
    args = parser.parse_args()

    target = Path(args.csv_path)
    if args.import_csv:
        import_external_csv(Path(args.import_csv), target)
    else:
        run_backfill(target_csv=target, start_date=args.start_date, reset_mock_seed=args.reset)
    return 0


if __name__ == "__main__":
    sys.exit(main())
