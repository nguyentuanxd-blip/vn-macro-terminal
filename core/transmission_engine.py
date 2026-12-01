"""
18-Factor x 4-Channel Transmission Engine (DATA-FIRST, Pure Python Rule Engine):
- Maps observed indicators -> 18 factor observed_scores in [-2, +2] (or None if missing; never coerces None to 0)
- Computes normalized macro_score in [-5, +5] for 14 VN sectors:
    2.5 * sum(weight * direction * factor_score) / sum(abs(weight_valid))
- Computes weighted_coverage = sum(abs(weight_valid)) / sum(abs(weight_all))
    Flags LOW_COVERAGE when weighted_coverage < 0.35
- Outputs 4-channel attribution (revenue_demand, margin_spread, wacc_fx, valuation_flow) & top_drivers
- Computes 5 asset channels (including Deposit / Gov Bond / Corp Bond breakdown)
- Supports parallel observed vs scenario evaluation without ever mutating observed state
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

LOW_COVERAGE_THRESHOLD = 0.35
CHANNELS = ("revenue_demand", "margin_spread", "wacc_fx", "valuation_flow")


def load_json_config(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _score_by_breakpoints(val: float, breakpoints: list[dict[str, float]]) -> float:
    for bp in breakpoints:
        if val <= bp["max"]:
            return float(bp["score"])
    return float(breakpoints[-1]["score"])


def _clamp_factor(val: float) -> float:
    return round(max(-2.0, min(2.0, float(val))), 2)


def compute_observed_factors(
    indicators_map: dict[str, dict[str, Any]],
    factors_cfg: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Map raw indicator values to 18 independent factors with observed_score in [-2, +2] or None."""
    result: dict[str, dict[str, Any]] = {}

    for fdef in factors_cfg.get("factors", []):
        fid = fdef["id"]
        mapping = fdef.get("mapping", {})
        mtype = mapping.get("type", "thresholds")
        primary_id = mapping.get("primary")
        fallback_id = mapping.get("fallback")

        rec = indicators_map.get(primary_id) if primary_id else None
        if (not rec or rec.get("value") is None) and fallback_id:
            rec = indicators_map.get(fallback_id)

        val = rec.get("value") if isinstance(rec, dict) else None
        obs_score: float | None = None
        used_indicator = rec.get("id") if isinstance(rec, dict) and val is not None else None
        obs_date = rec.get("observation_date") if isinstance(rec, dict) and val is not None else None
        freshness = rec.get("freshness_status", "UNAVAILABLE") if isinstance(rec, dict) else "UNAVAILABLE"

        if val is not None:
            fval = float(val)
            if mtype == "direct_clamped":
                obs_score = _clamp_factor(fval)
            elif mtype in ("thresholds", "composite_thresholds"):
                obs_score = _clamp_factor(_score_by_breakpoints(fval, mapping.get("breakpoints", [])))

        result[fid] = {
            "id": fid,
            "name": fdef["name"],
            "group": fdef.get("group", ""),
            "polarity_note": fdef.get("polarity_note", ""),
            "observed_score": obs_score,
            "source_indicator_id": used_indicator,
            "source_value": val,
            "source_unit": rec.get("unit", "") if isinstance(rec, dict) else "",
            "observation_date": obs_date,
            "freshness_status": freshness if obs_score is not None else "UNAVAILABLE",
        }

    return result


def derive_quick_slider_defaults(
    observed_factors: dict[str, dict[str, Any]],
    factors_cfg: dict[str, Any],
) -> dict[str, float]:
    """Compute initial positions of the 6 quick sliders from observed 18-factor scores."""
    sliders: dict[str, float] = {}
    for sdef in factors_cfg.get("quick_sliders", []):
        weighted_sum = 0.0
        weight_abs = 0.0
        for m in sdef.get("maps_to", []):
            fid = m["factor_id"]
            scale = float(m.get("scale", 1.0))
            fscore = observed_factors.get(fid, {}).get("observed_score")
            if fscore is not None and scale != 0:
                weighted_sum += (fscore / scale) * abs(scale)
                weight_abs += abs(scale)
        sliders[sdef["id"]] = round(max(-2.0, min(2.0, weighted_sum / weight_abs)), 1) if weight_abs > 0 else 0.0
    return sliders


def build_scenario_factors(
    observed_factors: dict[str, dict[str, Any]],
    factors_cfg: dict[str, Any],
    quick_slider_overrides: dict[str, float] | None = None,
    direct_factor_overrides: dict[str, float | None] | None = None,
) -> dict[str, float | None]:
    """
    Create a scenario score dict without mutating observed_factors.
    Quick sliders map onto their child factors; direct_factor_overrides take final precedence.
    """
    scenario: dict[str, float | None] = {
        fid: fdata.get("observed_score") for fid, fdata in observed_factors.items()
    }

    if quick_slider_overrides:
        slider_defs = {s["id"]: s for s in factors_cfg.get("quick_sliders", [])}
        for sid, sval in quick_slider_overrides.items():
            if sid not in slider_defs or sval is None:
                continue
            for m in slider_defs[sid].get("maps_to", []):
                fid = m["factor_id"]
                scale = float(m.get("scale", 1.0))
                scenario[fid] = _clamp_factor(float(sval) * scale)

    if direct_factor_overrides:
        for fid, fval in direct_factor_overrides.items():
            if fid in scenario:
                scenario[fid] = _clamp_factor(fval) if fval is not None else None

    return scenario


def evaluate_sectors(
    factor_scores: dict[str, float | None],
    factors_meta: dict[str, dict[str, Any]],
    matrix_cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """
    Score all 14 VN sectors using the strict V2.5 formula:
      macro_score = 2.5 * sum(weight * direction * factor_score) / sum(abs(weight_valid))
      weighted_coverage = sum(abs(weight_valid)) / sum(abs(weight_all))
    Null factors are skipped (never treated as 0).
    """
    sector_results: list[dict[str, Any]] = []

    for sector in matrix_cfg.get("sectors", []):
        relations = sector.get("relations", [])
        total_weight_all = sum(abs(float(r["weight"])) for r in relations)
        total_weight_valid = 0.0
        weighted_impact_sum = 0.0

        channel_raw = {ch: 0.0 for ch in CHANNELS}
        drivers: list[dict[str, Any]] = []

        for rel in relations:
            fid = rel["factor_id"]
            w = float(rel["weight"])
            direction = int(rel["direction"])
            ch = rel["channel"]
            fscore = factor_scores.get(fid)
            fmeta = factors_meta.get(fid, {})

            if fscore is None:
                drivers.append(
                    {
                        "factor_id": fid,
                        "factor_name": fmeta.get("name", fid),
                        "factor_score": None,
                        "source_value": fmeta.get("source_value"),
                        "source_unit": fmeta.get("source_unit", ""),
                        "freshness_status": fmeta.get("freshness_status", "UNAVAILABLE"),
                        "weight": w,
                        "direction": direction,
                        "channel": ch,
                        "contribution": None,
                        "mechanism": rel.get("mechanism", ""),
                        "lag_market": rel.get("lag_market", ""),
                        "lag_earnings": rel.get("lag_earnings", ""),
                        "counter_effect": rel.get("counter_effect", ""),
                        "invalidation": rel.get("invalidation", ""),
                    }
                )
                continue

            raw_contrib = w * direction * float(fscore)
            total_weight_valid += abs(w)
            weighted_impact_sum += raw_contrib
            if ch in channel_raw:
                channel_raw[ch] += raw_contrib

            drivers.append(
                {
                    "factor_id": fid,
                    "factor_name": fmeta.get("name", fid),
                    "factor_score": round(float(fscore), 2),
                    "source_value": fmeta.get("source_value"),
                    "source_unit": fmeta.get("source_unit", ""),
                    "freshness_status": fmeta.get("freshness_status", "FRESH"),
                    "weight": w,
                    "direction": direction,
                    "channel": ch,
                    "raw_contrib": raw_contrib,
                    "mechanism": rel.get("mechanism", ""),
                    "lag_market": rel.get("lag_market", ""),
                    "lag_earnings": rel.get("lag_earnings", ""),
                    "counter_effect": rel.get("counter_effect", ""),
                    "invalidation": rel.get("invalidation", ""),
                }
            )

        weighted_coverage = round(total_weight_valid / total_weight_all, 4) if total_weight_all > 0 else 0.0
        low_coverage = weighted_coverage < LOW_COVERAGE_THRESHOLD

        if total_weight_valid > 0:
            macro_score = round(2.5 * weighted_impact_sum / total_weight_valid, 2)
            macro_score = max(-5.0, min(5.0, macro_score))
            channel_scores = {
                ch: round(2.5 * channel_raw[ch] / total_weight_valid, 2) for ch in CHANNELS
            }
            for d in drivers:
                if "raw_contrib" in d:
                    d["contribution"] = round(2.5 * d.pop("raw_contrib") / total_weight_valid, 2)
        else:
            macro_score = None
            channel_scores = {ch: 0.0 for ch in CHANNELS}

        # Sort drivers by absolute contribution descending (nulls at the end)
        drivers.sort(key=lambda d: abs(d["contribution"]) if d["contribution"] is not None else -1.0, reverse=True)

        sector_results.append(
            {
                "id": sector["id"],
                "name": sector["name"],
                "tickers": sector.get("tickers", []),
                "macro_score": macro_score,
                "weighted_coverage": weighted_coverage,
                "coverage_pct": round(weighted_coverage * 100, 1),
                "low_coverage": low_coverage,
                "flags": ["LOW_COVERAGE"] if low_coverage else [],
                "channel_scores": channel_scores,
                "top_drivers": drivers,
            }
        )

    sector_results.sort(key=lambda s: s["macro_score"] if s["macro_score"] is not None else -999.0, reverse=True)
    return sector_results


def evaluate_asset_channels(
    factor_scores: dict[str, float | None],
    matrix_cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Evaluate the 5 asset channels (VN Equities, Gold, USD, Real Estate, Fixed Income)."""
    results: list[dict[str, Any]] = []
    for asset in matrix_cfg.get("asset_channels", []):
        weights = asset.get("weights", {})
        total_w_all = sum(abs(float(w)) for w in weights.values())
        total_w_valid = 0.0
        weighted_sum = 0.0

        for fid, w in weights.items():
            fscore = factor_scores.get(fid)
            if fscore is None:
                continue
            total_w_valid += abs(float(w))
            weighted_sum += float(w) * float(fscore)

        coverage = round(total_w_valid / total_w_all, 4) if total_w_all > 0 else 0.0
        score = round(max(-5.0, min(5.0, 2.5 * weighted_sum / total_w_valid)), 2) if total_w_valid > 0 else None

        if score is None:
            stance = "Thiếu dữ liệu"
            signal = "unknown"
        elif score >= 1.2:
            stance = "Tích cực / Tăng tỷ trọng"
            signal = "positive"
        elif score <= -1.2:
            stance = "Thận trọng / Giảm tỷ trọng"
            signal = "negative"
        else:
            stance = "Trung tính / Chọn lọc"
            signal = "neutral"

        results.append(
            {
                "id": asset["id"],
                "name": asset["name"],
                "score": score,
                "coverage_pct": round(coverage * 100, 1),
                "stance": stance,
                "signal": signal,
                "dimensions": asset.get("dimensions", {}),
                "sub_notes": asset.get("sub_notes"),
            }
        )

    return results


def run_transmission_engine(
    indicators_map: dict[str, dict[str, Any]],
    factors_cfg: dict[str, Any],
    matrix_cfg: dict[str, Any],
    quick_slider_overrides: dict[str, float] | None = None,
    direct_factor_overrides: dict[str, float | None] | None = None,
) -> dict[str, Any]:
    """
    Full transmission calculation returning both observed (immutable) and scenario results.
    """
    observed_factors = compute_observed_factors(indicators_map, factors_cfg)
    observed_scores = {fid: f["observed_score"] for fid, f in observed_factors.items()}
    observed_sectors = evaluate_sectors(observed_scores, observed_factors, matrix_cfg)
    observed_assets = evaluate_asset_channels(observed_scores, matrix_cfg)

    quick_defaults = derive_quick_slider_defaults(observed_factors, factors_cfg)

    has_scenario = bool(quick_slider_overrides or direct_factor_overrides)
    if has_scenario:
        scenario_scores = build_scenario_factors(
            copy.deepcopy(observed_factors),
            factors_cfg,
            quick_slider_overrides=quick_slider_overrides,
            direct_factor_overrides=direct_factor_overrides,
        )
        scenario_sectors = evaluate_sectors(scenario_scores, observed_factors, matrix_cfg)
        scenario_assets = evaluate_asset_channels(scenario_scores, matrix_cfg)
    else:
        scenario_scores = dict(observed_scores)
        scenario_sectors = copy.deepcopy(observed_sectors)
        scenario_assets = copy.deepcopy(observed_assets)

    valid_factor_count = sum(1 for v in observed_scores.values() if v is not None)
    total_factor_count = len(observed_scores)

    return {
        "factor_coverage": {
            "valid": valid_factor_count,
            "total": total_factor_count,
            "pct": round(valid_factor_count / total_factor_count * 100, 1) if total_factor_count else 0.0,
        },
        "quick_slider_defaults": quick_defaults,
        "factors": observed_factors,
        "observed": {
            "sectors": observed_sectors,
            "assets": observed_assets,
        },
        "scenario": {
            "factor_scores": scenario_scores,
            "sectors": scenario_sectors,
            "assets": scenario_assets,
        },
    }
