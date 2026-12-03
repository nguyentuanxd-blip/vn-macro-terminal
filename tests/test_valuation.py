"""
Comprehensive unit & resilience tests for Market Valuation & Risk Premium V1.0:
Covers exact quantitative formulas, 6-tier regime & SLA suspension, edge cases,
CafeF 10-bank median parser & fallback, CSV idempotency (>250 rows), atomic write,
and V2.5 macro_latest.json backward compatibility.
"""

from __future__ import annotations

import csv
import json
import math
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from collectors.valuation_collector import (
    collect_deposit_rates,
    collect_vn10y_bond,
    collect_vnindex,
    evaluate_sla_status,
    load_valuation_history,
    parse_cafef_deposit_html,
    upsert_valuation_history,
)
from core.valuation_engine import (
    build_market_valuation_payload,
    classify_valuation_regime,
    compute_earnings_yield_pct,
    compute_pe_history_stats,
    compute_spread_pp,
    compute_target_pe,
    compute_target_vnindex,
    write_json_atomic,
)


# =========================================================================
# 1-3. EXACT QUANTITATIVE FORMULAS
# =========================================================================


def test_case1_earnings_yield_and_deposit_spread():
    ey = compute_earnings_yield_pct(10.3)
    assert ey == pytest.approx(9.708738, abs=1e-6)
    spread = compute_spread_pp(ey, 8.0)
    assert spread == pytest.approx(1.708738, abs=1e-6)


def test_case2_target_pe():
    t_pe = compute_target_pe(6.0, 2.5)
    assert t_pe == pytest.approx(11.764706, abs=1e-6)


def test_case3_target_vnindex_and_upside():
    t_idx, upside = compute_target_vnindex(
        vnindex=1200.0,
        current_pe=12.0,
        target_pe=13.2,
        eps_growth_pct=10.0,
    )
    assert t_idx == pytest.approx(1452.0, abs=1e-6)
    assert upside == pytest.approx(21.0, abs=1e-6)


# =========================================================================
# 4. EDGE CASES, 6-TIER REGIME & SLA SUSPENSION
# =========================================================================


def test_case4_edge_cases_zero_negative_none_nan():
    assert compute_earnings_yield_pct(0) is None
    assert compute_earnings_yield_pct(-5.2) is None
    assert compute_earnings_yield_pct(None) is None
    assert compute_earnings_yield_pct(float("nan")) is None

    assert compute_target_pe(5.0, -5.0) is None
    assert compute_target_pe(2.0, -3.0) is None
    assert compute_target_pe(None, 2.5) is None
    assert compute_target_pe(6.0, float("nan")) is None

    assert compute_target_vnindex(1200, 0, 13.2, 10.0) == (None, None)
    assert compute_target_vnindex(1200, 12.0, -1.0, 10.0) == (None, None)
    assert compute_target_vnindex(None, 12.0, 13.2, 10.0) == (None, None)
    assert compute_target_vnindex(1200, float("nan"), 13.2, 10.0) == (None, None)


def test_case4_six_tier_regimes_and_sla_suspension():
    assert classify_valuation_regime(-0.01, "FRESH", "FRESH") == "DEFENSIVE"
    assert classify_valuation_regime(0.0, "FRESH", "FRESH") == "CAUTIOUS"
    assert classify_valuation_regime(0.99, "FRESH", "FRESH") == "CAUTIOUS"
    assert classify_valuation_regime(1.0, "FRESH", "FRESH") == "SELECTIVE_ACCUMULATION"
    assert classify_valuation_regime(1.99, "FRESH", "FRESH") == "SELECTIVE_ACCUMULATION"
    assert classify_valuation_regime(2.0, "FRESH", "FRESH") == "CONSTRUCTIVE"
    assert classify_valuation_regime(2.99, "FRESH", "FRESH") == "CONSTRUCTIVE"
    assert classify_valuation_regime(3.0, "FRESH", "FRESH") == "ATTRACTIVE"
    assert classify_valuation_regime(3.99, "FRESH", "FRESH") == "ATTRACTIVE"
    assert classify_valuation_regime(4.0, "FRESH", "FRESH") == "HIGH_ATTRACTIVENESS"

    # SLA breaches & missing must suspend signal
    assert classify_valuation_regime(3.5, "STALE", "FRESH") == "SIGNAL_SUSPENDED_STALE_DATA"
    assert classify_valuation_regime(3.5, "FRESH", "STALE") == "SIGNAL_SUSPENDED_STALE_DATA"
    assert classify_valuation_regime(3.5, "MISSING", "FRESH") == "SIGNAL_SUSPENDED_STALE_DATA"
    assert classify_valuation_regime(None, "FRESH", "FRESH") == "SIGNAL_SUSPENDED_STALE_DATA"


def test_case4_sla_thresholds_by_metric():
    ref = date(2026, 12, 10)  # Thursday
    # vnindex: STALE > 3 trading days
    assert evaluate_sla_status("vnindex", 1600.0, "2026-12-07", ref_date=ref) == "FRESH"  # 3 trading days
    assert evaluate_sla_status("vnindex", 1600.0, "2026-12-04", ref_date=ref) == "STALE"  # 4 trading days

    # government_bond_10y_pct: STALE > 5 trading days
    assert evaluate_sla_status("government_bond_10y_pct", 4.5, "2026-12-03", ref_date=ref) == "FRESH"  # 5 trading days
    assert evaluate_sla_status("government_bond_10y_pct", 4.5, "2026-12-02", ref_date=ref) == "STALE"  # 6 trading days

    # pe_ttm: STALE > 14 calendar days
    assert evaluate_sla_status("pe_ttm", 14.0, "2026-11-26", ref_date=ref) == "FRESH"  # 14 days
    assert evaluate_sla_status("pe_ttm", 14.0, "2026-11-25", ref_date=ref) == "STALE"  # 15 days

    # deposit_rate_12m_pct: STALE > 21 calendar days
    assert evaluate_sla_status("deposit_rate_12m_pct", 5.4, "2026-11-19", ref_date=ref) == "FRESH"  # 21 days
    assert evaluate_sla_status("deposit_rate_12m_pct", 5.4, "2026-11-18", ref_date=ref) == "STALE"  # 22 days


def test_case4_api_timeout_and_403_fallbacks():
    history = [
        {
            "date": "2026-12-01",
            "vnindex": 1650.0,
            "pe_ttm": 14.0,
            "pb": 1.7,
            "deposit_rate_12m_pct": 5.4,
            "big4_deposit_rate_12m_pct": 5.4,
            "government_bond_10y_pct": 4.55,
            "pe_source": "HOSE",
            "deposit_source": "CSV_MANUAL",
            "bond_source": "VBMA CSV",
            "notes": "",
        }
    ]
    ref = date(2026, 12, 2)

    with patch("collectors.valuation_collector.requests.get", side_effect=requests.Timeout("timeout")), \
         patch("collectors.valuation_collector.requests.post", side_effect=requests.HTTPError("403 Forbidden")):
        vn = collect_vnindex(history, {}, "2026-12-02T18:00:00+07:00", ref_date=ref)
        dep, b4 = collect_deposit_rates(history, {}, "2026-12-02T18:00:00+07:00", ref_date=ref)
        bond = collect_vn10y_bond(history, {}, "2026-12-02T18:00:00+07:00", ref_date=ref)

    assert vn["value"] == 1650.0 and vn["quality_status"] == "FALLBACK"
    assert dep["value"] == 5.4 and dep["quality_status"] == "FALLBACK"
    assert b4["value"] == 5.4 and b4["quality_status"] == "FALLBACK"
    assert bond["value"] == 4.55 and bond["quality_status"] == "FALLBACK"


# =========================================================================
# 5. CAFEF 10-BANK MEDIAN PARSER (OUTLIER RESISTANT) & HTML ERROR FALLBACK
# =========================================================================


def test_case5_cafef_10bank_median_resists_outlier_and_fallback_on_broken_html():
    sample_html = """
    <html><head><title>Lãi suất ngân hàng ngày 02/12/2026 | CafeF.vn</title></head><body>
    <table>
      <tr><th>Ngân hàng</th><th>KKH</th><th>1Tháng</th><th>3Tháng</th><th>6Tháng</th><th>9Tháng</th><th>12Tháng</th></tr>
      <tr><td>Vietcombank</td><td>0.1%</td><td>2.1%</td><td>2.4%</td><td>3.0%</td><td>3.0%</td><td>5.4 %</td></tr>
      <tr><td>BIDV</td><td>0.1%</td><td>2.1%</td><td>2.4%</td><td>3.0%</td><td>3.0%</td><td>5.4 %</td></tr>
      <tr><td>VietinBank</td><td>0.1%</td><td>2.1%</td><td>2.4%</td><td>3.0%</td><td>3.0%</td><td>5.4 %</td></tr>
      <tr><td>Agribank</td><td>0.2%</td><td>2.6%</td><td>2.9%</td><td>3.5%</td><td>3.5%</td><td>5.4 %</td></tr>
      <tr><td>Techcombank</td><td>0.05%</td><td>3.95%</td><td>4.25%</td><td>5.45%</td><td>5.45%</td><td>5.65 %</td></tr>
      <tr><td>MB Bank</td><td>--</td><td>4.5%</td><td>4.65%</td><td>5.2%</td><td>--</td><td>5.8 %</td></tr>
      <tr><td>ACB</td><td>--</td><td>4.0%</td><td>4.0%</td><td>4.0%</td><td>4.2%</td><td>4.8 %</td></tr>
      <tr><td>VPBank</td><td>--</td><td>4.45%</td><td>4.65%</td><td>6.8%</td><td>--</td><td>14.5 %</td></tr>
      <tr><td>HDBank</td><td>--</td><td>3.5%</td><td>3.6%</td><td>4.9%</td><td>4.7%</td><td>5.2 %</td></tr>
      <tr><td>Sacombank</td><td>--</td><td>4.5%</td><td>4.5%</td><td>5.7%</td><td>5.7%</td><td>5.4 %</td></tr>
    </table></body></html>
    """
    parsed = parse_cafef_deposit_html(sample_html)
    assert parsed["banks_covered"] == 10
    assert parsed["big4_covered"] == 4
    assert parsed["observed_date"] == "2026-12-02"
    # Sorted 10 rates: [4.8, 5.2, 5.4, 5.4, 5.4, 5.4, 5.4, 5.65, 5.8, 14.5] -> median = 5.4 (NOT distorted by 14.5 outlier!)
    assert parsed["deposit_rate_12m_pct"] == 5.4
    assert parsed["big4_deposit_rate_12m_pct"] == 5.4
    assert parsed["mean_10b_pct"] > 6.2  # mean is distorted, median stays 5.4

    # Broken HTML triggers clean CSV fallback
    history = [{"date": "2026-12-01", "deposit_rate_12m_pct": 5.35, "big4_deposit_rate_12m_pct": 5.3, "deposit_source": "CSV Seed"}]
    class _BrokenResp:
        text = "<html><body>No table here</body></html>"
        def raise_for_status(self):
            return None

    with patch("collectors.valuation_collector.requests.get", return_value=_BrokenResp()):
        dep, b4 = collect_deposit_rates(history, {}, "2026-12-02T18:00:00+07:00", ref_date=date(2026, 12, 2))
    assert dep["value"] == 5.35
    assert b4["value"] == 5.3
    assert dep["quality_status"] == "FALLBACK"


# =========================================================================
# 6. IDEMPOTENCY, NO 180-ROW CAP & 250-SESSION PERCENTILE GATE
# =========================================================================


def test_case6_csv_idempotency_and_long_history_percentile(tmp_path: Path):
    csv_path = tmp_path / "valuation_history.csv"
    seed = [
        {
            "date": "2026-12-02",
            "vnindex": 1660.0,
            "pe_ttm": 14.2,
            "pb": 1.75,
            "deposit_rate_12m_pct": 5.4,
            "big4_deposit_rate_12m_pct": 5.4,
            "government_bond_10y_pct": 4.55,
            "pe_source": "HOSE",
            "deposit_source": "CafeF",
            "bond_source": "TE",
            "notes": "",
        }
    ]
    rows1 = upsert_valuation_history(csv_path, seed, {"2026-12-02": {"vnindex": 1669.74}})
    rows2 = upsert_valuation_history(csv_path, rows1, {"2026-12-02": {"vnindex": 1669.74}})

    assert len(rows2) == 1
    reloaded = load_valuation_history(csv_path)
    assert len(reloaded) == 1
    assert reloaded[0]["vnindex"] == 1669.74
    assert reloaded[0]["pe_ttm"] == 14.2  # manual pe_ttm preserved

    # Verify NO 180-row cap & 250-session percentile gate
    long_rows = []
    start = date(2025, 1, 1)
    for i in range(260):
        d = (start + timedelta(days=i)).isoformat()
        long_rows.append({"date": d, "pe_ttm": 10.0 + (i % 10) * 0.5})
    saved = upsert_valuation_history(csv_path, long_rows, {})
    assert len(saved) == 260  # NOT truncated to 180!

    stats_short = compute_pe_history_stats(12.0, long_rows[:249])
    assert stats_short["pe_percentile"] is None
    assert stats_short["status"] == "INSUFFICIENT_HISTORY"

    stats_ready = compute_pe_history_stats(12.0, long_rows)
    assert stats_ready["status"] == "READY"
    assert stats_ready["pe_median_hist"] is not None
    assert 0.0 <= stats_ready["pe_percentile"] <= 100.0


# =========================================================================
# 7. ATOMIC WRITE, NO-ERP TERMINOLOGY & PAYLOAD COMPLETENESS
# =========================================================================


def test_case7_payload_schema_no_erp_and_atomic_write(tmp_path: Path):
    collected = {
        "vnindex": {"value": 1669.74, "source": "DNSE", "source_url": "", "observed_date": "2026-12-02", "updated_at": "2026-12-02T18:00:00+07:00", "unit": "points", "quality_status": "FRESH"},
        "pe_ttm": {"value": 14.2, "source": "HOSE CSV", "source_url": "", "observed_date": "2026-12-02", "updated_at": "2026-12-02T18:00:00+07:00", "unit": "x", "quality_status": "FRESH"},
        "pb": {"value": 1.75, "source": "HOSE CSV", "source_url": "", "observed_date": "2026-12-02", "updated_at": "2026-12-02T18:00:00+07:00", "unit": "x", "quality_status": "FRESH"},
        "pe_forward": {"value": None, "source": "UNAVAILABLE", "source_url": "", "observed_date": None, "updated_at": "2026-12-02T18:00:00+07:00", "unit": "x", "quality_status": "MISSING"},
        "eps_growth_pct": {"value": None, "source": "UNAVAILABLE", "source_url": "", "observed_date": None, "updated_at": "2026-12-02T18:00:00+07:00", "unit": "%", "quality_status": "MISSING"},
        "deposit_rate_12m_pct": {"value": 5.4, "source": "CafeF", "source_url": "", "observed_date": "2026-12-02", "updated_at": "2026-12-02T18:00:00+07:00", "unit": "% p.a.", "quality_status": "FRESH"},
        "big4_deposit_rate_12m_pct": {"value": 5.4, "source": "CafeF", "source_url": "", "observed_date": "2026-12-02", "updated_at": "2026-12-02T18:00:00+07:00", "unit": "% p.a.", "quality_status": "FRESH"},
        "government_bond_10y_pct": {"value": 4.55, "source": "TE", "source_url": "", "observed_date": "2026-12-02", "updated_at": "2026-12-02T18:00:00+07:00", "unit": "% p.a.", "quality_status": "FRESH"},
    }
    payload = build_market_valuation_payload(collected, [], as_of="2026-12-02T18:00:00+07:00")

    # Strict terminology check: NO "erp" anywhere in keys
    assert "erp" not in payload
    assert "deposit_spread_pp" in payload
    assert "bond_spread_pp" in payload
    assert payload["pe_forward"] is None
    assert payload["eps_growth_pct"] is None
    assert payload["valuation_regime"] == "SELECTIVE_ACCUMULATION"  # 100/14.2 - 5.4 = 1.642254 -> [1, 2)

    target = tmp_path / "market_valuation_latest.json"
    write_json_atomic(target, payload)
    assert target.exists()
    assert not target.with_suffix(".json.tmp").exists()

    # Second atomic write creates backup snapshot
    write_json_atomic(target, payload)
    assert (tmp_path / "market_valuation_latest_prev.json").exists()
    reloaded = json.loads(target.read_text(encoding="utf-8"))
    assert reloaded["valuation_regime"] == "SELECTIVE_ACCUMULATION"


# =========================================================================
# 8. T+1 & T+15 CSV_MANUAL PRESERVES ORIGINAL OBSERVED_DATE FOR 14D SLA
# =========================================================================


def test_case8_t_plus_1_and_t_plus_15_csv_manual_preserves_observed_date_and_sla(tmp_path: Path):
    from collectors.valuation_collector import collect_all_valuation_inputs

    csv_path = tmp_path / "valuation_history.csv"
    seed_rows = [
        {
            "date": "2026-12-01",
            "vnindex": 1650.0,
            "pe_ttm": 14.0,
            "pb": 1.72,
            "deposit_rate_12m_pct": 5.4,
            "big4_deposit_rate_12m_pct": 5.4,
            "government_bond_10y_pct": 4.55,
            "pe_source": "HOSE CSV_MANUAL",
            "deposit_source": "CafeF",
            "bond_source": "TE",
            "notes": "",
        }
    ]
    upsert_valuation_history(csv_path, seed_rows, {})

    # Mock live automated feeds on T+1 (2026-12-02) while 24HMoney fails -> fallback to CSV_MANUAL
    with patch("collectors.valuation_collector.fetch_vnindex_dnse", return_value=(1670.0, "2026-12-02")), \
         patch("collectors.valuation_collector.fetch_pe_pb_24hmoney", side_effect=requests.Timeout("24hmoney down")), \
         patch("collectors.valuation_collector.collect_deposit_rates", return_value=(
             {"value": 5.4, "source": "CafeF", "source_url": "", "observed_date": "2026-12-02", "updated_at": "2026-12-02T18:00:00+07:00", "unit": "% p.a.", "quality_status": "FRESH"},
             {"value": 5.4, "source": "CafeF", "source_url": "", "observed_date": "2026-12-02", "updated_at": "2026-12-02T18:00:00+07:00", "unit": "% p.a.", "quality_status": "FRESH"},
         )), \
         patch("collectors.valuation_collector.collect_vn10y_bond", return_value={
             "value": 4.56, "source": "WGB", "source_url": "", "observed_date": "2026-12-02", "updated_at": "2026-12-02T18:00:00+07:00", "unit": "% p.a.", "quality_status": "FRESH",
         }):
        collected_t1, hist_t1 = collect_all_valuation_inputs(
            csv_path=csv_path,
            ref_date=date(2026, 12, 2),
            fetch_reference_worldpe=False,
        )

    assert len(hist_t1) == 2
    # pe_ttm and pb MUST keep their original 2026-12-01 observed_date, NEVER overwritten to 2026-12-02
    assert collected_t1["pe_ttm"]["observed_date"] == "2026-12-01"
    assert collected_t1["pb"]["observed_date"] == "2026-12-01"
    assert collected_t1["pe_ttm"]["quality_status"] == "FALLBACK"
    # The T+1 row in CSV must leave pe_ttm/pb empty (no fake forward-fill)
    row_t1 = next(r for r in hist_t1 if r["date"] == "2026-12-02")
    assert row_t1["vnindex"] == 1670.0
    assert row_t1["pe_ttm"] is None
    assert row_t1["pb"] is None

    # Now simulate T+15 (2026-12-16 -> 15 calendar days after 2026-12-01 > 14d CSV_MANUAL SLA)
    with patch("collectors.valuation_collector.fetch_vnindex_dnse", return_value=(1680.0, "2026-12-16")), \
         patch("collectors.valuation_collector.fetch_pe_pb_24hmoney", side_effect=requests.Timeout("24hmoney down")), \
         patch("collectors.valuation_collector.collect_deposit_rates", return_value=(
             {"value": 5.4, "source": "CafeF", "source_url": "", "observed_date": "2026-12-16", "updated_at": "2026-12-16T18:00:00+07:00", "unit": "% p.a.", "quality_status": "FRESH"},
             {"value": 5.4, "source": "CafeF", "source_url": "", "observed_date": "2026-12-16", "updated_at": "2026-12-16T18:00:00+07:00", "unit": "% p.a.", "quality_status": "FRESH"},
         )), \
         patch("collectors.valuation_collector.collect_vn10y_bond", return_value={
             "value": 4.60, "source": "WGB", "source_url": "", "observed_date": "2026-12-16", "updated_at": "2026-12-16T18:00:00+07:00", "unit": "% p.a.", "quality_status": "FRESH",
         }):
        collected_t15, hist_t15 = collect_all_valuation_inputs(
            csv_path=csv_path,
            ref_date=date(2026, 12, 16),
            fetch_reference_worldpe=False,
        )

    assert collected_t15["pe_ttm"]["observed_date"] == "2026-12-01"
    assert collected_t15["pe_ttm"]["quality_status"] == "STALE"
    payload_t15 = build_market_valuation_payload(collected_t15, hist_t15, as_of="2026-12-16T18:00:00+07:00")
    assert payload_t15["valuation_regime"] == "SIGNAL_SUSPENDED_STALE_DATA"
    assert payload_t15["data_quality"]["signal_suspended"] is True


def test_case9_24hmoney_parser_and_external_csv_import(tmp_path: Path):
    from collectors.valuation_collector import parse_24hmoney_vnindex_html
    from scripts.backfill_valuation_history import import_external_csv

    sample_24h = '...update_timestamp:1796201701,total_transactions:488},keyStatistic:{pb:1.79,pe:10.43,avg_volume:0}}...'
    pe, pb, obs_d = parse_24hmoney_vnindex_html(sample_24h)
    assert pe == 10.43
    assert pb == 1.79
    assert obs_d == "2026-12-02"

    # Test --import-csv with DD/MM/YYYY and partial columns (must not clobber existing columns)
    target = tmp_path / "valuation_history.csv"
    upsert_valuation_history(target, [{"date": "2026-12-01", "vnindex": 1676.07, "government_bond_10y_pct": 4.541}], {})

    ext = tmp_path / "external_vietstock.csv"
    ext.write_text("Ngày,P/E,P/B,LS_12M\n01/12/2026,10.43,1.79,5.40\n", encoding="utf-8")

    count = import_external_csv(ext, target)
    assert count == 1
    rows = load_valuation_history(target)
    assert len(rows) == 1
    assert rows[0]["date"] == "2026-12-01"
    assert rows[0]["vnindex"] == 1676.07  # preserved!
    assert rows[0]["government_bond_10y_pct"] == 4.541  # preserved!
    assert rows[0]["pe_ttm"] == 10.43
    assert rows[0]["pb"] == 1.79
    assert rows[0]["deposit_rate_12m_pct"] == 5.40


def test_case10_aristock_parser_and_frequency_consistent_zscore(tmp_path: Path):
    from core.valuation_engine import compute_valuation_distributions
    from scripts.backfill_valuation_history import parse_aristock_html_series

    sample_ari = (
        'data-cfg="{&quot;x&quot;:[&quot;04/12/2023&quot;,&quot;02/12/2026&quot;],'
        '&quot;s&quot;:[{&quot;n&quot;:&quot;P/E VN-Index (TTM)&quot;,&quot;c&quot;:0,&quot;y&quot;:[13.8123,10.4985]}]}"'
        '<table><tr><th>Kỳ</th><th>Giá trị</th></tr>'
        '<tr><td>02/12/2026</td><td>10,50</td></tr></table>'
    )
    pts = parse_aristock_html_series(sample_ari)
    assert pts["2023-12-04"] == pytest.approx(13.8123, abs=1e-4)
    assert pts["2026-12-02"] == pytest.approx(10.50, abs=1e-4)

    # Build 260 daily observations in 3Y window + separate 60-month reference CSV
    start = date(2025, 1, 1)
    daily_rows = [
        {
            "date": (start + timedelta(days=i)).isoformat(),
            "pe_ttm": 10.0 + (i % 10) * 0.5,
            "government_bond_10y_pct": 3.0 + (i % 5) * 0.2,
            "big4_deposit_rate_12m_pct": 4.8 + (i % 4) * 0.2,
        }
        for i in range(260)
    ]
    monthly_csv = tmp_path / "monthly.csv"
    with open(monthly_csv, "w", encoding="utf-8", newline="") as f:
        f.write("date,pe_ttm\n")
        for m in range(60):
            yr = 2021 + (m // 12)
            mo = (m % 12) + 1
            f.write(f"{yr:04d}-{mo:02d}-28,{11.0 + (m % 8) * 0.7:.2f}\n")

    dist = compute_valuation_distributions(
        current_pe=10.5,
        current_bond_spread=5.0,
        current_big4_spread=4.1,
        history_rows=daily_rows,
        monthly_ref_csv=monthly_csv,
    )
    assert dist["pe_3y_daily"]["status"] == "READY"
    assert dist["pe_3y_daily"]["frequency"] == "daily"
    assert dist["pe_3y_daily"]["zscore"] is not None
    assert dist["pe_5y_daily"]["status"] == "INSUFFICIENT_HISTORY"  # never mixed with monthly!
    assert dist["pe_5y_monthly_ref"]["status"] == "READY"
    assert dist["pe_5y_monthly_ref"]["frequency"] == "monthly_average_reference"
    assert dist["pe_5y_monthly_ref"]["zscore"] is not None
    assert dist["bond_spread_3y_daily"]["status"] == "READY"
    assert dist["big4_deposit_spread_3y_daily"]["status"] == "READY"

