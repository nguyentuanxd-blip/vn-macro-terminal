"""Resilience tests: last-known-good, CSV deduplication, strict news_id, NO_AI fallback."""

import csv
from pathlib import Path

from collectors.history_store import update_history_csv
from collectors.market_api import preserve_or_unavailable
from core.ai_synthesizer import synthesize_with_ai, verify_and_attach_news_links
from core.cycle_engine import evaluate_macro_cycle
from core.transmission_engine import load_json_config, run_transmission_engine

BASE_DIR = Path(__file__).resolve().parent.parent


def test_last_known_good_preserves_old_observation_date():
    spec = {
        "id": "dxy",
        "name": "DXY",
        "pillar": "fx",
        "frequency": "daily",
        "unit": "điểm",
        "change_unit": "%",
        "source_name": "Yahoo Finance",
        "source_url": "https://finance.yahoo.com/quote/DX-Y.NYB/",
    }
    prev = {
        "dxy": {
            "id": "dxy",
            "name": "DXY",
            "pillar": "fx",
            "frequency": "daily",
            "value": 104.25,
            "previous_value": 104.10,
            "change": 0.14,
            "change_unit": "%",
            "unit": "điểm",
            "observation_date": "2026-11-10",
            "fetched_at": "2026-11-10T08:00:00+07:00",
            "source_name": "Yahoo Finance",
            "source_url": "https://finance.yahoo.com/quote/DX-Y.NYB/",
            "freshness_status": "FRESH",
            "signal": "neutral",
        }
    }
    kept = preserve_or_unavailable(spec, prev, fetched_at="2026-12-01T17:00:00+07:00")
    assert kept["value"] == 104.25
    assert kept["observation_date"] == "2026-11-10"  # MUST NOT overwrite old observation_date
    assert kept["freshness_status"] == "STALE"

    # Missing previous -> value MUST remain None (never 0)
    missing = preserve_or_unavailable(spec, {}, fetched_at="2026-12-01T17:00:00+07:00")
    assert missing["value"] is None
    assert missing["freshness_status"] == "UNAVAILABLE"


def test_history_csv_deduplicates_same_date(tmp_path: Path):
    csv_path = tmp_path / "indicators_history.csv"
    batch1 = [{"id": "dxy", "observation_date": "2026-12-01", "value": 104.1, "unit": "điểm", "source_name": "YF", "freshness_status": "FRESH"}]
    batch2 = [{"id": "dxy", "observation_date": "2026-12-01", "value": 104.5, "unit": "điểm", "source_name": "YF", "freshness_status": "FRESH"}]
    batch3 = [{"id": "dxy", "observation_date": "2026-12-02", "value": 103.9, "unit": "điểm", "source_name": "YF", "freshness_status": "FRESH"}]

    update_history_csv(csv_path, batch1)
    update_history_csv(csv_path, batch2)
    update_history_csv(csv_path, batch3)

    with open(csv_path, "r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    assert len(rows) == 2
    assert rows[0]["observation_date"] == "2026-12-01"
    assert float(rows[0]["value"]) == 104.5  # updated in-place, not duplicated
    assert rows[1]["observation_date"] == "2026-12-02"


def test_fake_news_id_is_rejected_and_authentic_link_preserved():
    rss_pool = [
        {"news_id": "N001", "title": "Tin thật 1", "source": "VnEconomy", "link": "https://vneconomy.vn/real-1.htm", "published_at": "2026-12-01", "excerpt": "..."},
        {"news_id": "N002", "title": "Tin thật 2", "source": "CafeF", "link": "https://cafef.vn/real-2.chn", "published_at": "2026-12-01", "excerpt": "..."},
    ]
    ai_items = [
        {"news_id": "N001", "title": "Tin 1", "link": "https://evil-fake.com/phish", "category": "monetary", "impact": "high", "event_summary": "A", "transmission_mechanism": "B"},
        {"news_id": "N999", "title": "Tin bịa", "category": "fx", "impact": "high", "event_summary": "Fake", "transmission_mechanism": "Fake"},
        {"news_id": "N001", "title": "Tin 1 trùng", "category": "fx", "impact": "medium"},
    ]
    verified = verify_and_attach_news_links(ai_items, rss_pool)
    assert len(verified) == 1
    assert verified[0]["news_id"] == "N001"
    assert verified[0]["link"] == "https://vneconomy.vn/real-1.htm"  # Python link strictly enforced


def test_no_ai_mode_returns_valid_snapshot(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("NO_AI", "true")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    factors_cfg = load_json_config(BASE_DIR / "config" / "factors.json")
    matrix_cfg = load_json_config(BASE_DIR / "config" / "transmission_matrix.json")
    indicators = [
        {"id": "dxy", "name": "DXY", "value": 104.2, "unit": "điểm", "change": -0.2, "observation_date": "2026-12-01", "freshness_status": "FRESH"},
        {"id": "usd_vnd_sell", "name": "USD/VND", "value": 26100, "unit": "VND", "change": 0, "observation_date": "2026-12-01", "freshness_status": "FRESH"},
        {"id": "brent", "name": "Brent", "value": 85.0, "unit": "USD/thùng", "change": 1.1, "observation_date": "2026-12-01", "freshness_status": "FRESH"},
    ]
    ind_map = {i["id"]: i for i in indicators}
    trans = run_transmission_engine(ind_map, factors_cfg, matrix_cfg)
    cyc = evaluate_macro_cycle(ind_map)
    rss = [{"news_id": "N001", "title": "NHNN bơm ròng OMO", "source": "CafeF", "link": "https://cafef.vn/omo.chn", "published_at": "2026-12-01", "excerpt": "Chi tiết OMO"}]

    out = synthesize_with_ai(indicators, trans, cyc, rss, cache_path=tmp_path / "ai_cache.json")
    assert out["ai_status"] == "RULE_BASED_FALLBACK"
    assert len(out["daily_brief"]) >= 2
    assert len(out["news"]) == 1
    assert out["news"][0]["link"] == "https://cafef.vn/omo.chn"
