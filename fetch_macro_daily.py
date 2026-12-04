#!/usr/bin/env python3
"""
VN Macro Terminal V2.5 — Information & Deep Transmission Pipeline (DATA-FIRST)
1. Fault-isolated Market APIs (Yahoo, VCB, FRED, U.S. Treasury, Fed H.10, EIA)
2. Manual Overrides (data/manual_overrides.json) with MANUAL freshness
3. Deduplicated Time-Series CSV (data/history/indicators_history.csv)
4. Pure-Python 18-Factor x 4-Channel Transmission Engine & 6-Axis Cycle Engine
5. Optional single Gemini Free Tier call for selection of verified news IDs
6. Optional Telegram Summary Push
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from collectors.history_store import update_history_csv
from collectors.manual_overrides import load_manual_overrides
from collectors.market_api import (
    collect_fred,
    compute_freshness,
    collect_vietcombank,
    collect_yfinance,
    now_iso_vn,
)
from collectors.rss_collector import collect_rss_news
from collectors.us_sources import (
    EIA, H10, TREASURY, collect_us_source, parse_eia, parse_h10, parse_treasury,
)
from collectors.valuation_collector import collect_all_valuation_inputs
from core.ai_synthesizer import synthesize_with_ai
from core.cycle_engine import evaluate_commodities_cycle, evaluate_macro_cycle
from core.transmission_engine import load_json_config, run_transmission_engine
from core.valuation_engine import build_market_valuation_payload
from core.snapshot_io import write_json_atomic

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CONFIG_DIR = BASE_DIR / "config"

SNAPSHOT_PATH = DATA_DIR / "macro_latest.json"
VALUATION_SNAPSHOT_PATH = DATA_DIR / "market_valuation_latest.json"
OVERRIDES_PATH = DATA_DIR / "manual_overrides.json"
HISTORY_CSV_PATH = DATA_DIR / "history" / "indicators_history.csv"
VALUATION_HISTORY_CSV_PATH = DATA_DIR / "history" / "valuation_history.csv"
AI_CACHE_PATH = DATA_DIR / "ai_cache.json"
FACTORS_CFG_PATH = CONFIG_DIR / "factors.json"
MATRIX_CFG_PATH = CONFIG_DIR / "transmission_matrix.json"

VN_TZ = timezone(timedelta(hours=7))

ORDERED_INDICATOR_IDS = [
    # Monetary
    "vn_interbank_on",
    "vn_interbank_1w",
    "vn_omo_net",
    "vn_credit_growth_ytd",
    # FX
    "usd_vnd_sell",
    "usd_vnd_buy_transfer",
    "usd_vnd_buy_cash",
    "dxy",
    "fred_dtwexbgs",
    "fed_h10_broad_usd",
    # Real Macro
    "vn_pmi",
    "vn_gdp_yoy",
    "vn_cpi_yoy",
    # Policy
    "vn_policy_refinancing",
    "vn_public_inv_pct",
    "vn_property_policy_index",
    # Commodity
    "brent",
    "fred_brent",
    "eia_brent_spot",
    "gold",
    "copper",
    "corn",
    "china_hrc",
    "iron_ore_62",
    "coking_coal",
    "urea_fertilizer",
    "shipping_wci",
    # Global
    "us10y",
    "fred_dgs10",
    "fred_dgs2",
    "treasury_10y",
    "treasury_2y",
    "treasury_spread_10y_2y",
    "yield_spread_10y_2y",
    "china_stimulus_index",
    "us_tariff_risk_index",
]


def load_previous_snapshot(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        print(f"[WARN] Không đọc được snapshot cũ: {exc}")
        return {}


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
    cycle_phase = payload.get("cycle", {}).get("cycle_phase", "unknown").upper()
    top_secs = payload.get("transmission", {}).get("observed", {}).get("sectors", [])[:3]
    top_sec_txt = ", ".join(
        f"{s['name']} ({s['macro_score']:+.1f})" for s in top_secs if s.get("macro_score") is not None
    )

    dashboard_url = os.environ.get("DASHBOARD_URL", "").strip()
    footer = f"\n\n📊 <a href=\"{dashboard_url}\">Mở VN Macro Terminal V2.5</a>" if dashboard_url else ""

    text = (
        f"<b>🇻🇳 VN MACRO TERMINAL V2.5 — {payload.get('updated_at', '')}</b>\n"
        f"🧭 Chu kỳ: <b>{cycle_phase}</b> | Top ngành: <b>{top_sec_txt}</b>\n\n"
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
        print(f"[TG][WARN] Gửi Telegram thất bại: {type(exc).__name__}")


def annotate_observation(record, fetched_at):
    # H.10 publishes daily observations on a weekly schedule. EIA spot has a publication lag.
    frequency = record.get("frequency", "daily")
    if record["id"] in {"fed_h10_broad_usd", "fred_dtwexbgs", "eia_brent_spot", "fred_brent"}:
        frequency = "weekly"
    observation = record.get("observation_date")
    status = "UNAVAILABLE"
    if record.get("value") is not None and observation:
        status = compute_freshness(observation, frequency, reference_date=date.fromisoformat(fetched_at[:10]))
    fetch_status = record.get("fetch_status") or ("UNAVAILABLE" if record.get("value") is None else "LIVE")
    return {
        **record,
        "series_id": record["id"],
        "observation_period": observation,
        "published_at": record.get("published_at"),
        "retrieved_at": (record.get("retrieved_at") or record.get("fetched_at")) if fetch_status != "MANUAL" else None,
        "last_attempt_at": fetched_at,
        "methodology_version": record.get("methodology_version", "legacy:1"),
        "observation_status": status,
        "fetch_status": fetch_status,
        "freshness_status": "MANUAL" if fetch_status == "MANUAL" and status != "UNAVAILABLE" else status,
    }


def merge_indicators(auto, manual, fetched_at):
    combined = {key: annotate_observation(rec, fetched_at) for key, rec in auto.items()}
    for key, rec in manual.items():
        candidate = annotate_observation(rec, fetched_at)
        current = combined.get(key)
        if current is None:
            combined[key] = candidate
        elif (candidate["observation_status"] == "FRESH" and candidate.get("source_url", "").startswith(("https://", "http://"))
              and (current["observation_status"] != "FRESH"
                   or (current["fetch_status"] != "LIVE" and candidate["observation_date"] >= current["observation_date"]))):
            combined[key] = candidate
    return combined


def run_pipeline() -> dict[str, Any]:
    now_dt = datetime.now(VN_TZ)
    fetched_at = now_iso_vn()
    updated_at_human = now_dt.strftime("%Y-%m-%d %H:%M:%S ICT (UTC+7)")
    snapshot_id = f"{now_dt.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"

    print(f"=== VN Macro Terminal V2.5 Pipeline khởi chạy lúc {updated_at_human} | ID: {snapshot_id} ===")

    prev_snapshot = load_previous_snapshot(SNAPSHOT_PATH)
    prev_indicators = {
        item["id"]: item
        for item in prev_snapshot.get("indicators", [])
        if isinstance(item, dict) and item.get("id")
    }

    # Independent hosts may fail independently. FRED itself uses a single batch.
    treasury_params = {"data": "daily_treasury_yield_curve", "field_tdr_date_value": now_dt.year}
    h10_params = {
        "rel": "H10", "series": "122e3bcb627e8e53f1bf72a1a09cfb81", "lastobs": 10,
        "from": "", "to": "", "filetype": "csv", "label": "include", "layout": "seriescolumn", "type": "package",
    }
    with ThreadPoolExecutor(max_workers=4) as executor:
        sources = {
            name: executor.submit(collector, prev_indicators, fetched_at)
            for name, collector in (("yfinance", collect_yfinance), ("vietcombank", collect_vietcombank), ("fred", collect_fred))
        }
        for key, provider, ids, url, params, parser in (
            ("treasury", "U.S. Treasury", ("treasury_2y", "treasury_10y", "treasury_spread_10y_2y"), TREASURY, treasury_params, parse_treasury),
            ("eia", "U.S. EIA", ("eia_brent_spot",), EIA, {}, parse_eia),
            ("fed_h10", "Federal Reserve Board H.10", ("fed_h10_broad_usd",), H10, h10_params, parse_h10),
        ):
            sources[key] = executor.submit(collect_us_source, provider, ids, url, params, parser, prev_indicators, fetched_at)
        auto_map = {}
        source_health = {}
        for key, future in sources.items():
            records, metadata = future.result()
            auto_map.update(records)
            source_health[key] = metadata

    manual_map = load_manual_overrides(OVERRIDES_PATH, fetched_at, existing_auto=auto_map)
    combined_map = merge_indicators(auto_map, manual_map, fetched_at)
    indicators_list = [combined_map[iid] for iid in ORDERED_INDICATOR_IDS if iid in combined_map]
    # Append any extra indicator IDs if added to manual_overrides.json later
    known_set = set(ORDERED_INDICATOR_IDS)
    for iid, rec in combined_map.items():
        if iid not in known_set:
            indicators_list.append(rec)

    # 3. Lightweight deduplicated CSV history
    history_series = update_history_csv(HISTORY_CSV_PATH, indicators_list)

    # 4. Pure-Python Rule Engines (DATA-FIRST)
    factors_cfg = load_json_config(FACTORS_CFG_PATH)
    matrix_cfg = load_json_config(MATRIX_CFG_PATH)

    scoring_map = {key: rec for key, rec in combined_map.items() if rec["observation_status"] == "FRESH"}
    transmission = run_transmission_engine(scoring_map, factors_cfg, matrix_cfg)
    cycle_info = evaluate_macro_cycle(scoring_map)
    commodities_cycle = evaluate_commodities_cycle(scoring_map)

    # 4b. Market Valuation & Risk Premium Engine (V1.0 — Fault-Isolated, Pure Python, Atomic Output)
    prev_valuation = load_previous_snapshot(VALUATION_SNAPSHOT_PATH)
    market_valuation: dict[str, Any] | None = prev_valuation if prev_valuation else None
    valuation_error = None
    try:
        val_inputs, val_history = collect_all_valuation_inputs(
            csv_path=VALUATION_HISTORY_CSV_PATH,
            prev_snapshot=prev_valuation,
        )
        market_valuation = build_market_valuation_payload(
            collected=val_inputs,
            history_rows=val_history,
            as_of=fetched_at,
        )
        write_json_atomic(VALUATION_SNAPSHOT_PATH, market_valuation)
        print(
            f"[VAL] Lưu {VALUATION_SNAPSHOT_PATH.name} | VNINDEX={market_valuation['vnindex']} | "
            f"PE={market_valuation['pe_ttm']} | Dep12M={market_valuation['deposit_rate_12m_pct']}% | "
            f"DepSpread={market_valuation['deposit_spread_pp']}pp | Regime={market_valuation['valuation_regime']}"
        )
    except Exception as val_exc:
        valuation_error = type(val_exc).__name__
        market_valuation = prev_valuation or None
        print(f"[VAL][WARN] Giữ snapshot định giá cũ: {valuation_error}")

    # 5. RSS Collector + Free-Tier Safe AI Synthesizer (5-tier cascade + Input Hash Cache)
    rss_pool, rss_meta = collect_rss_news()
    ai_out = synthesize_with_ai(
        indicators=indicators_list,
        transmission=transmission,
        cycle_info=cycle_info,
        rss_pool=rss_pool,
        cache_path=AI_CACHE_PATH,
        market_valuation=market_valuation,
    )

    auto_ok = sum(rec["observation_status"] == "FRESH" and rec["fetch_status"] == "LIVE" for rec in indicators_list)
    manual_ok = sum(rec["fetch_status"] == "MANUAL" and rec["value"] is not None for rec in indicators_list)
    stale_cnt = sum(rec["observation_status"] == "STALE" for rec in indicators_list)
    unavail_cnt = sum(rec["observation_status"] == "UNAVAILABLE" for rec in indicators_list)
    reasons = [
        key for key, health in source_health.items() if health["ok"] < health["total"] or health.get("error")
    ]
    for key in ("usd_vnd_sell", "treasury_spread_10y_2y", "eia_brent_spot"):
        if key not in scoring_map:
            reasons.append(f"indicator:{key}")
    if rss_meta["sources_ok"] < rss_meta["sources_total"]:
        reasons.append("rss")
    valuation_sources = (market_valuation or {}).get("sources", {})
    if valuation_error or any(
        valuation_sources.get(metric, {}).get("quality_status") in (None, "STALE", "MISSING")
        for metric in ("vnindex", "pe_ttm", "deposit_rate_12m_pct", "government_bond_10y_pct")
    ):
        reasons.append("valuation")
    schedule_slots = {"37 0 * * *": "07:37 ICT", "17 5 * * *": "12:17 ICT", "17 13 * * *": "20:17 ICT"}
    slot = schedule_slots.get(os.environ.get("MACRO_SCHEDULE"), "manual")

    payload: dict[str, Any] = {
        "schema_version": "2.5",
        "snapshot_id": snapshot_id,
        "updated_at": updated_at_human,
        "generated_at_iso": fetched_at,
        "daily_brief": ai_out["daily_brief"],
        "ai_commentary": ai_out.get("ai_commentary", ""),
        "indicators": indicators_list,
        "history_series": history_series,
        "transmission": transmission,
        "cycle": cycle_info,
        "commodities_cycle": commodities_cycle,
        "market_valuation": market_valuation,
        "news": ai_out["news"],
        "meta": {
            "auto_fresh_count": auto_ok,
            "manual_count": manual_ok,
            "stale_count": stale_cnt,
            "unavailable_count": unavail_cnt,
            "total_indicators": len(indicators_list),
            **source_health,
            "data_status": "DEGRADED" if reasons else "OK",
            "degraded_reasons": reasons,
            "run_slot": slot,
            "valuation_error": valuation_error,
            "rss": rss_meta,
            "ai_status": ai_out["ai_status"],
            "ai_model": ai_out["ai_model"],
            "ai_input_hash": ai_out["input_hash"],
            "factor_coverage": transmission["factor_coverage"],
        },
    }

    write_json_atomic(SNAPSHOT_PATH, payload)
    print(
        f"[DONE] Lưu {SNAPSHOT_PATH.name} | ID={snapshot_id} | Auto={auto_ok}, Manual={manual_ok}, "
        f"Factors={transmission['factor_coverage']['valid']}/{transmission['factor_coverage']['total']}, "
        f"Cycle={cycle_info['cycle_phase']}, AI={ai_out['ai_status']} ({ai_out['ai_model']}) | "
        f"Data={payload['meta']['data_status']} ({reasons})"
    )
    return payload


def main() -> int:
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    payload = run_pipeline()
    send_telegram_summary(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
