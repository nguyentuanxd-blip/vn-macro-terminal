"""Unit tests for the 18-Factor x 4-Channel Transmission Engine & 6-Axis Cycle Engine."""

from pathlib import Path

from core.cycle_engine import evaluate_macro_cycle
from core.transmission_engine import (
    evaluate_sectors,
    load_json_config,
    run_transmission_engine,
)

BASE_DIR = Path(__file__).resolve().parent.parent
FACTORS_CFG = load_json_config(BASE_DIR / "config" / "factors.json")
MATRIX_CFG = load_json_config(BASE_DIR / "config" / "transmission_matrix.json")


def test_macro_score_formula_and_null_not_zero():
    """Null factors must be excluded from denominator, never treated as 0."""
    # Banking has 6 relations; provide ONLY vn_credit_growth (+2.0, w=2.8, dir=+1)
    # Expected macro_score = 2.5 * (2.8 * 1 * 2.0) / 2.8 = +5.0
    # If null were coerced to 0, macro_score would be much smaller!
    scores = {f["id"]: None for f in FACTORS_CFG["factors"]}
    scores["vn_credit_growth"] = 2.0
    meta = {f["id"]: {"name": f["name"], "freshness_status": "FRESH"} for f in FACTORS_CFG["factors"]}

    sectors = evaluate_sectors(scores, meta, MATRIX_CFG)
    banking = next(s for s in sectors if s["id"] == "banking")

    assert banking["macro_score"] == 5.0
    assert banking["weighted_coverage"] < 0.35
    assert banking["low_coverage"] is True
    assert "LOW_COVERAGE" in banking["flags"]
    # 4-channel attribution sums to macro_score
    assert round(sum(banking["channel_scores"].values()), 2) == banking["macro_score"]


def test_all_null_factors_gives_none_score():
    scores = {f["id"]: None for f in FACTORS_CFG["factors"]}
    meta = {f["id"]: {"name": f["name"], "freshness_status": "UNAVAILABLE"} for f in FACTORS_CFG["factors"]}
    sectors = evaluate_sectors(scores, meta, MATRIX_CFG)
    for sec in sectors:
        assert sec["macro_score"] is None
        assert sec["weighted_coverage"] == 0.0
        assert sec["low_coverage"] is True


def test_scenario_never_mutates_observed():
    indicators_map = {
        "vn_interbank_on": {"id": "vn_interbank_on", "value": 3.8, "unit": "%", "observation_date": "2026-12-01", "freshness_status": "MANUAL"},
        "vn_credit_growth_ytd": {"id": "vn_credit_growth_ytd", "value": 12.5, "unit": "%", "observation_date": "2026-11-30", "freshness_status": "MANUAL"},
        "brent": {"id": "brent", "value": 85.0, "unit": "USD/thùng", "observation_date": "2026-12-01", "freshness_status": "FRESH"},
        "china_hrc": {"id": "china_hrc", "value": 520.0, "unit": "USD/tấn", "observation_date": "2026-11-29", "freshness_status": "MANUAL"},
    }
    base_res = run_transmission_engine(indicators_map, FACTORS_CFG, MATRIX_CFG)
    shock_res = run_transmission_engine(
        indicators_map,
        FACTORS_CFG,
        MATRIX_CFG,
        quick_slider_overrides={"slider_oil_brent": 2.0, "slider_vn_monetary": 2.0},
    )

    # Observed sectors must be 100% identical regardless of scenario shocks
    assert base_res["observed"]["sectors"] == shock_res["observed"]["sectors"]
    assert base_res["factors"] == shock_res["factors"]

    # Scenario oil_gas score should change under oil shock
    obs_oil = next(s for s in shock_res["observed"]["sectors"] if s["id"] == "oil_gas")["macro_score"]
    sc_oil = next(s for s in shock_res["scenario"]["sectors"] if s["id"] == "oil_gas")["macro_score"]
    assert sc_oil > obs_oil


def test_cycle_engine_unknown_when_under_3_axes():
    # Only 2 indicators on 2 axes -> must return unknown
    sparse = {
        "vn_pmi": {"id": "vn_pmi", "value": 52.0, "unit": "điểm"},
        "brent": {"id": "brent", "value": 80.0, "unit": "USD/thùng"},
    }
    cyc = evaluate_macro_cycle(sparse)
    assert cyc["valid_axes_count"] == 2
    assert cyc["cycle_phase"] == "unknown"
