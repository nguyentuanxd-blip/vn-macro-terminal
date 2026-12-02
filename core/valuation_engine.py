"""
Market Valuation & Risk Premium Quantitative Engine (V1.0 — Pure Python, DATA-FIRST):
- Strict terminology: uses `deposit_spread_pp` and `bond_spread_pp` (NEVER `erp`).
- 6-tier `valuation_regime` configured separately on `deposit_spread_pp` (explicitly unbacktested):
    < 0.0        -> DEFENSIVE
    [0.0, 1.0)   -> CAUTIOUS
    [1.0, 2.0)   -> SELECTIVE_ACCUMULATION
    [2.0, 3.0)   -> CONSTRUCTIVE
    [3.0, 4.0)   -> ATTRACTIVE
    >= 4.0       -> HIGH_ATTRACTIVENESS
  Suspended to `SIGNAL_SUSPENDED_STALE_DATA` whenever `pe_ttm` or `deposit_rate_12m_pct`
  is MISSING or STALE.
- Historical P/E median & percentile computed ONLY with >= 250 valid sessions; otherwise null + INSUFFICIENT_HISTORY.
- Atomic JSON writer (tmp -> validate -> backup -> os.replace).
"""

from __future__ import annotations

import json
import math
import os
import shutil
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

VN_TZ = timezone(timedelta(hours=7))

SCHEMA_VERSION = "market_valuation_v1.0"
MIN_HISTORY_FOR_PERCENTILE = 250
MIN_HISTORY_FOR_RATE_TREND = 21

# Explicitly separated 6-tier regime configuration (NOT yet backtested)
VALUATION_REGIME_CONFIG: dict[str, Any] = {
    "metric": "deposit_spread_pp",
    "backtested": False,
    "calibration_note": "Ngưỡng quy ước khởi tạo V1.0 — chưa backtest định lượng trên dữ liệu lịch sử VN-Index.",
    "tiers": [
        {"regime": "DEFENSIVE", "min_inclusive": None, "max_exclusive": 0.0},
        {"regime": "CAUTIOUS", "min_inclusive": 0.0, "max_exclusive": 1.0},
        {"regime": "SELECTIVE_ACCUMULATION", "min_inclusive": 1.0, "max_exclusive": 2.0},
        {"regime": "CONSTRUCTIVE", "min_inclusive": 2.0, "max_exclusive": 3.0},
        {"regime": "ATTRACTIVE", "min_inclusive": 3.0, "max_exclusive": 4.0},
        {"regime": "HIGH_ATTRACTIVENESS", "min_inclusive": 4.0, "max_exclusive": None},
    ],
}

REQUIRED_PAYLOAD_KEYS = (
    "schema_version",
    "as_of",
    "vnindex",
    "pe_ttm",
    "pb",
    "pe_forward",
    "earnings_yield_pct",
    "deposit_rate_12m_pct",
    "big4_deposit_rate_12m_pct",
    "government_bond_10y_pct",
    "deposit_spread_pp",
    "bond_spread_pp",
    "pe_percentile",
    "eps_growth_pct",
    "valuation_regime",
    "spread_trend",
    "scenarios",
    "data_quality",
    "sources",
    "limitations",
)


def _valid_num(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


# =========================================================================
# CORE QUANTITATIVE FORMULAS
# =========================================================================


def compute_earnings_yield_pct(pe_ttm: float | None) -> float | None:
    """earnings_yield_pct = 100 / pe_ttm; returns None if pe_ttm is None/NaN/<= 0."""
    pe = _valid_num(pe_ttm)
    if pe is None or pe <= 0.0:
        return None
    return round(100.0 / pe, 6)


def compute_spread_pp(earnings_yield_pct: float | None, benchmark_rate_pct: float | None) -> float | None:
    """Spread in percentage points: earnings_yield_pct - benchmark_rate_pct."""
    ey = _valid_num(earnings_yield_pct)
    rate = _valid_num(benchmark_rate_pct)
    if ey is None or rate is None:
        return None
    return round(ey - rate, 6)


def compute_target_pe(deposit_rate_pct: float | None, required_spread_pp: float | None) -> float | None:
    """target_pe = 100 / (deposit_rate_pct + required_spread_pp); None if denominator <= 0."""
    dep = _valid_num(deposit_rate_pct)
    req = _valid_num(required_spread_pp)
    if dep is None or req is None:
        return None
    denom = dep + req
    if denom <= 0.0:
        return None
    return round(100.0 / denom, 6)


def compute_target_vnindex(
    vnindex: float | None,
    current_pe: float | None,
    target_pe: float | None,
    eps_growth_pct: float | None = 0.0,
) -> tuple[float | None, float | None]:
    """
    target_vnindex = vnindex * (target_pe / current_pe) * (1 + eps_growth_pct / 100)
    upside_pct = (target_vnindex / vnindex - 1) * 100
    Returns (target_vnindex, upside_pct) or (None, None) on invalid inputs.
    """
    idx = _valid_num(vnindex)
    cur_pe = _valid_num(current_pe)
    tgt_pe = _valid_num(target_pe)
    eps_g = _valid_num(eps_growth_pct)
    if idx is None or cur_pe is None or tgt_pe is None or eps_g is None:
        return None, None
    if idx <= 0.0 or cur_pe <= 0.0 or tgt_pe <= 0.0:
        return None, None
    target_idx = idx * (tgt_pe / cur_pe) * (1.0 + eps_g / 100.0)
    upside = (target_idx / idx - 1.0) * 100.0
    return round(target_idx, 2), round(upside, 2)


def classify_valuation_regime(
    deposit_spread_pp: float | None,
    pe_quality_status: str,
    deposit_quality_status: str,
) -> str:
    """
    Classify 6-tier valuation regime strictly from `deposit_spread_pp`.
    Suspends signal to `SIGNAL_SUSPENDED_STALE_DATA` if `pe_ttm` or `deposit_rate_12m_pct`
    is MISSING or STALE.
    """
    if pe_quality_status in ("MISSING", "STALE") or deposit_quality_status in ("MISSING", "STALE"):
        return "SIGNAL_SUSPENDED_STALE_DATA"

    sp = _valid_num(deposit_spread_pp)
    if sp is None:
        return "SIGNAL_SUSPENDED_STALE_DATA"

    for tier in VALUATION_REGIME_CONFIG["tiers"]:
        lo = tier["min_inclusive"]
        hi = tier["max_exclusive"]
        if (lo is None or sp >= lo) and (hi is None or sp < hi):
            return tier["regime"]
    return "HIGH_ATTRACTIVENESS"


# =========================================================================
# HISTORICAL STATISTICS & TREND ANALYSIS
# =========================================================================


def compute_pe_history_stats(
    current_pe: float | None,
    history_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Compute pe_median_hist and pe_percentile ONLY when >= 250 valid P/E sessions exist.
    Otherwise return None + status='INSUFFICIENT_HISTORY'.
    """
    pe_series = [
        _valid_num(r.get("pe_ttm"))
        for r in history_rows
        if _valid_num(r.get("pe_ttm")) is not None and float(r["pe_ttm"]) > 0
    ]
    n = len(pe_series)
    cur = _valid_num(current_pe)

    if n < MIN_HISTORY_FOR_PERCENTILE or cur is None or cur <= 0:
        return {
            "pe_median_hist": None,
            "pe_percentile": None,
            "status": "INSUFFICIENT_HISTORY",
            "valid_sessions": n,
            "required_sessions": MIN_HISTORY_FOR_PERCENTILE,
        }

    med = round(float(statistics.median(pe_series)), 4)
    # Empirical percentile rank (proportion <= current_pe) in [0, 100]
    le_count = sum(1 for x in pe_series if x <= cur)
    pct = round(le_count / n * 100.0, 2)
    return {
        "pe_median_hist": med,
        "pe_percentile": pct,
        "status": "READY",
        "valid_sessions": n,
        "required_sessions": MIN_HISTORY_FOR_PERCENTILE,
    }


def compute_spread_and_rate_trends(
    history_rows: list[dict[str, Any]],
    current_deposit_spread: float | None,
    current_bond_spread: float | None,
) -> dict[str, Any]:
    """
    Compute 20-session and 60-session spread changes (in pp) and `interest_rate_trend`.
    Returns None / INSUFFICIENT_HISTORY whenever history lacks required sessions.
    """
    dep_spreads: list[float] = []
    bond_spreads: list[float] = []
    dep_rates: list[float] = []
    bond_rates: list[float] = []

    for r in history_rows:
        ey = compute_earnings_yield_pct(r.get("pe_ttm"))
        dr = _valid_num(r.get("deposit_rate_12m_pct"))
        br = _valid_num(r.get("government_bond_10y_pct"))
        if dr is not None:
            dep_rates.append(dr)
        if br is not None:
            bond_rates.append(br)
        if ey is not None and dr is not None:
            dep_spreads.append(round(ey - dr, 6))
        if ey is not None and br is not None:
            bond_spreads.append(round(ey - br, 6))

    def _delta(series: list[float], cur: float | None, lag: int) -> float | None:
        if cur is None or len(series) <= lag:
            return None
        return round(cur - series[-1 - lag], 4)

    dep_chg_20 = _delta(dep_spreads, current_deposit_spread, 20)
    dep_chg_60 = _delta(dep_spreads, current_deposit_spread, 60)
    bond_chg_20 = _delta(bond_spreads, current_bond_spread, 20)
    bond_chg_60 = _delta(bond_spreads, current_bond_spread, 60)

    # Interest rate trend: based on 20-session change in deposit rate (primary) or VN10Y (secondary)
    rate_trend = "INSUFFICIENT_HISTORY"
    rate_delta_20: float | None = None
    if len(dep_rates) >= MIN_HISTORY_FOR_RATE_TREND:
        rate_delta_20 = round(dep_rates[-1] - dep_rates[-MIN_HISTORY_FOR_RATE_TREND], 4)
    elif len(bond_rates) >= MIN_HISTORY_FOR_RATE_TREND:
        rate_delta_20 = round(bond_rates[-1] - bond_rates[-MIN_HISTORY_FOR_RATE_TREND], 4)

    if rate_delta_20 is not None:
        if rate_delta_20 >= 0.25:
            rate_trend = "RISING"
        elif rate_delta_20 <= -0.25:
            rate_trend = "FALLING"
        else:
            rate_trend = "STABLE"

    return {
        "deposit_spread_chg_20d_pp": dep_chg_20,
        "deposit_spread_chg_60d_pp": dep_chg_60,
        "bond_spread_chg_20d_pp": bond_chg_20,
        "bond_spread_chg_60d_pp": bond_chg_60,
        "interest_rate_trend": rate_trend,
        "rate_delta_20d_pp": rate_delta_20,
    }


def build_valuation_scenarios(
    vnindex: float | None,
    current_pe: float | None,
    deposit_rate_12m_pct: float | None,
) -> list[dict[str, Any]]:
    """
    Deterministic illustrative scenario matrix (NOT a consensus forecast).
    Uses target_pe = 100 / (deposit_rate_12m_pct + required_spread_pp) and
    target_vnindex = vnindex * (target_pe / current_pe) * (1 + eps_growth_pct / 100).
    """
    templates = [
        {"name": "Conservative (Spread 3.5pp, EPS +5%)", "required_spread_pp": 3.5, "eps_growth_assumption_pct": 5.0},
        {"name": "Base (Spread 2.5pp, EPS +10%)", "required_spread_pp": 2.5, "eps_growth_assumption_pct": 10.0},
        {"name": "Constructive (Spread 1.5pp, EPS +15%)", "required_spread_pp": 1.5, "eps_growth_assumption_pct": 15.0},
    ]
    out: list[dict[str, Any]] = []
    for tpl in templates:
        t_pe = compute_target_pe(deposit_rate_12m_pct, tpl["required_spread_pp"])
        t_idx, upside = compute_target_vnindex(vnindex, current_pe, t_pe, tpl["eps_growth_assumption_pct"])
        out.append(
            {
                "name": tpl["name"],
                "deposit_rate_12m_pct": deposit_rate_12m_pct,
                "required_spread_pp": tpl["required_spread_pp"],
                "eps_growth_assumption_pct": tpl["eps_growth_assumption_pct"],
                "target_pe": t_pe,
                "target_vnindex": t_idx,
                "upside_pct": upside,
            }
        )
    return out


# =========================================================================
# PAYLOAD BUILDER & ATOMIC JSON WRITER
# =========================================================================


def build_market_valuation_payload(
    collected: dict[str, dict[str, Any]],
    history_rows: list[dict[str, Any]],
    as_of: str | None = None,
) -> dict[str, Any]:
    """Assemble the complete `market_valuation` JSON payload strictly from Python calculations."""
    as_of_ts = as_of or datetime.now(VN_TZ).strftime("%Y-%m-%dT%H:%M:%S+07:00")

    vnindex_m = collected["vnindex"]
    pe_m = collected["pe_ttm"]
    pb_m = collected["pb"]
    pe_fwd_m = collected["pe_forward"]
    eps_g_m = collected["eps_growth_pct"]
    dep_m = collected["deposit_rate_12m_pct"]
    b4_m = collected["big4_deposit_rate_12m_pct"]
    bond_m = collected["government_bond_10y_pct"]

    vnindex_val = _valid_num(vnindex_m.get("value"))
    pe_val = _valid_num(pe_m.get("value"))
    pb_val = _valid_num(pb_m.get("value"))
    dep_val = _valid_num(dep_m.get("value"))
    b4_val = _valid_num(b4_m.get("value"))
    bond_val = _valid_num(bond_m.get("value"))

    ey_pct = compute_earnings_yield_pct(pe_val)
    dep_spread = compute_spread_pp(ey_pct, dep_val)
    bond_spread = compute_spread_pp(ey_pct, bond_val)

    pe_hist = compute_pe_history_stats(pe_val, history_rows)
    spread_trend = compute_spread_and_rate_trends(history_rows, dep_spread, bond_spread)
    regime = classify_valuation_regime(
        dep_spread,
        pe_quality_status=pe_m.get("quality_status", "MISSING"),
        deposit_quality_status=dep_m.get("quality_status", "MISSING"),
    )
    scenarios = build_valuation_scenarios(vnindex_val, pe_val, dep_val)

    # Build normalized sources metadata (each metric has source, observed_date, updated_at, unit, quality_status)
    sources: dict[str, dict[str, Any]] = {}
    for key in (
        "vnindex",
        "pe_ttm",
        "pb",
        "pe_forward",
        "eps_growth_pct",
        "deposit_rate_12m_pct",
        "big4_deposit_rate_12m_pct",
        "government_bond_10y_pct",
    ):
        meta = collected[key]
        entry = {
            "source": meta.get("source", ""),
            "source_url": meta.get("source_url", ""),
            "observed_date": meta.get("observed_date"),
            "updated_at": meta.get("updated_at", as_of_ts),
            "unit": meta.get("unit", ""),
            "quality_status": meta.get("quality_status", "MISSING"),
        }
        # Preserve non-formula secondary metadata for deposit rates (mean, bank_rates, channel)
        for extra in ("aggregation", "channel", "banks_covered", "mean_10b_pct_reference", "mean_big4_pct_reference", "bank_rates"):
            if extra in meta:
                entry[extra] = meta[extra]
        sources[key] = entry

    # Strictly independent WorldPERatio reference metadata (never mixed into pe_ttm)
    if "pe_reference_worldperatio" in collected and collected["pe_reference_worldperatio"] is not None:
        sources["pe_reference_worldperatio"] = collected["pe_reference_worldperatio"]

    status_map = {k: v["quality_status"] for k, v in sources.items() if k != "pe_reference_worldperatio"}
    stale_metrics = [k for k, st in status_map.items() if st == "STALE"]
    missing_metrics = [k for k, st in status_map.items() if st == "MISSING"]
    fallback_metrics = [k for k, st in status_map.items() if st == "FALLBACK"]

    limitations = [
        "pe_forward và eps_growth_pct trả null do chưa có nguồn consensus miễn phí đáng tin cậy cho VN-Index.",
        "pe_ttm và pb lấy tự động từ 24HMoney (fallback CSV_MANUAL theo chuẩn HOSE/FiinPro/Vietstock), tuyệt đối không trộn WorldPERatio.",
        "Khung 6 ngưỡng valuation_regime dựa trên deposit_spread_pp chưa được backtest định lượng.",
        "deposit_rate_12m_pct và big4_deposit_rate_12m_pct dùng trung vị (median) kênh tại quầy, trả lãi cuối kỳ để chống outlier.",
    ]
    if pe_hist["status"] == "INSUFFICIENT_HISTORY":
        limitations.append(
            f"pe_median_hist và pe_percentile trả null (INSUFFICIENT_HISTORY: {pe_hist['valid_sessions']}/{MIN_HISTORY_FOR_PERCENTILE} phiên)."
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "as_of": as_of_ts,
        "vnindex": vnindex_val,
        "pe_ttm": pe_val,
        "pb": pb_val,
        "pe_forward": None,
        "earnings_yield_pct": ey_pct,
        "deposit_rate_12m_pct": dep_val,
        "big4_deposit_rate_12m_pct": b4_val,
        "government_bond_10y_pct": bond_val,
        "deposit_spread_pp": dep_spread,
        "bond_spread_pp": bond_spread,
        "pe_median_hist": pe_hist["pe_median_hist"],
        "pe_percentile": pe_hist["pe_percentile"],
        "pe_history_status": pe_hist["status"],
        "eps_growth_pct": None,
        "valuation_regime": regime,
        "regime_config_meta": {
            "metric": VALUATION_REGIME_CONFIG["metric"],
            "backtested": VALUATION_REGIME_CONFIG["backtested"],
            "calibration_note": VALUATION_REGIME_CONFIG["calibration_note"],
        },
        "spread_trend": spread_trend,
        "scenarios": scenarios,
        "data_quality": {
            "signal_suspended": regime == "SIGNAL_SUSPENDED_STALE_DATA",
            "sla_rules": {
                "vnindex": "STALE > 3 trading days",
                "government_bond_10y_pct": "STALE > 5 trading days",
                "pe_ttm": "STALE > 3 trading days (live 24HMoney) / > 14 calendar days (CSV_MANUAL fallback)",
                "deposit_rate_12m_pct": "STALE > 21 calendar days",
            },
            "status_by_metric": status_map,
            "stale_metrics": stale_metrics,
            "fallback_metrics": fallback_metrics,
            "missing_metrics": missing_metrics,
            "history_rows_count": len(history_rows),
            "valid_pe_sessions": pe_hist["valid_sessions"],
        },
        "sources": sources,
        "limitations": limitations,
    }


def write_json_atomic(
    target_path: Path,
    payload: dict[str, Any],
    backup_path: Path | None = None,
) -> None:
    """
    Atomic JSON writer:
    1. Serialize and write to temp file.
    2. Re-read and validate JSON + required market_valuation keys.
    3. Backup existing target snapshot (if present) before replacement.
    4. Atomically replace target via os.replace.
    """
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")

    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    tmp_path.write_text(serialized, encoding="utf-8")

    # Validate written temp file
    parsed = json.loads(tmp_path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        tmp_path.unlink(missing_ok=True)
        raise ValueError("Atomic JSON validation failed: root is not an object")
    missing_keys = [k for k in REQUIRED_PAYLOAD_KEYS if k not in parsed]
    if missing_keys:
        tmp_path.unlink(missing_ok=True)
        raise ValueError(f"Atomic JSON validation failed: missing keys {missing_keys}")

    # Backup previous snapshot if present
    if target_path.exists():
        bak = backup_path or target_path.with_name(f"{target_path.stem}_prev{target_path.suffix}")
        shutil.copy2(target_path, bak)

    os.replace(tmp_path, target_path)
