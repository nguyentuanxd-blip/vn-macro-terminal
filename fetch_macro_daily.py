#!/usr/bin/env python3
"""
VN Macro Terminal V2.5 — Information & Deep Transmission Pipeline (DATA-FIRST)
1. Fault-isolated Market APIs (yfinance, Vietcombank XML, FRED public CSV)
2. Manual Overrides (data/manual_overrides.json) with MANUAL freshness
3. Deduplicated Time-Series CSV (data/history/indicators_history.csv)
4. Pure-Python 18-Factor x 4-Channel Transmission Engine & 6-Axis Cycle Engine
5. Free-Tier Safe 5-Tier Gemini Synthesizer + Input Hash Cache + Strict news_id
6. Optional Telegram Summary Push
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from collectors.history_store import update_history_csv
from collectors.manual_overrides import load_manual_overrides
from collectors.market_api import (
    collect_fred,
    collect_vietcombank,
    collect_yfinance,
    now_iso_vn,
)
from collectors.rss_collector import collect_rss_news
from collectors.valuation_collector import collect_all_valuation_inputs
from core.ai_synthesizer import synthesize_with_ai
from core.cycle_engine import evaluate_commodities_cycle, evaluate_macro_cycle
from core.transmission_engine import load_json_config, run_transmission_engine
from core.valuation_engine import build_market_valuation_payload, write_json_atomic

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
        print(f"[TG][WARN] Gửi Telegram thất bại (không ảnh hưởng pipeline): {exc}")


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

    # 1. Fault-isolated automated collectors
    yf_data, yf_meta = collect_yfinance(prev_indicators, fetched_at)
    vcb_data, vcb_meta = collect_vietcombank(prev_indicators, fetched_at)
    fred_data, fred_meta = collect_fred(prev_indicators, fetched_at)

    auto_map = {**yf_data, **vcb_data, **fred_data}

    # 2. Manual overrides (only fills indicators not freshly supplied by auto APIs)
    manual_map = load_manual_overrides(OVERRIDES_PATH, fetched_at, existing_auto=auto_map)

    combined_map = {**manual_map, **auto_map}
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

    transmission = run_transmission_engine(combined_map, factors_cfg, matrix_cfg)
    cycle_info = evaluate_macro_cycle(combined_map)
    commodities_cycle = evaluate_commodities_cycle(combined_map)

    # 4b. Market Valuation & Risk Premium Engine (V1.0 — Fault-Isolated, Pure Python, Atomic Output)
    prev_valuation = load_previous_snapshot(VALUATION_SNAPSHOT_PATH)
    market_valuation: dict[str, Any] | None = prev_valuation if prev_valuation else None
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
        print(f"[VAL][WARN] Lỗi module Market Valuation (cô lập lỗi, giữ snapshot cũ): {val_exc}")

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

    auto_ok = sum(1 for v in auto_map.values() if v.get("freshness_status") == "FRESH")
    manual_ok = sum(1 for v in manual_map.values() if v.get("freshness_status") == "MANUAL")
    stale_cnt = sum(1 for v in indicators_list if v.get("freshness_status") == "STALE")
    unavail_cnt = sum(1 for v in indicators_list if v.get("freshness_status") == "UNAVAILABLE")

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
            "yfinance": yf_meta,
            "vietcombank": vcb_meta,
            "fred": fred_meta,
            "rss": rss_meta,
            "ai_status": ai_out["ai_status"],
            "ai_model": ai_out["ai_model"],
            "ai_input_hash": ai_out["input_hash"],
            "factor_coverage": transmission["factor_coverage"],
        },
    }

    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[DONE] Lưu {SNAPSHOT_PATH.name} | ID={snapshot_id} | Auto={auto_ok}, Manual={manual_ok}, "
        f"Factors={transmission['factor_coverage']['valid']}/{transmission['factor_coverage']['total']}, "
        f"Cycle={cycle_info['cycle_phase']}, AI={ai_out['ai_status']} ({ai_out['ai_model']})"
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
