"""Gemini selects verified news IDs. Python renders every published value and URL."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from core.snapshot_io import write_json_atomic

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

PROMPT_VERSION = "news-selection:1"
AI_COMMENTARY = "Gemini chọn thứ tự tin. Số liệu, nội dung trích dẫn và liên kết lấy từ dữ liệu nguồn."


def verify_and_attach_news_links(ai_news_items, rss_pool):
    """Resolve each allowed ID to the original evidence and render it with Python rules."""
    by_id = {item["news_id"]: item for item in rss_pool if item.get("news_id")}
    matched = {}
    for item in ai_news_items:
        if not isinstance(item, dict):
            continue
        key = item.get("news_id")
        if isinstance(key, str) and key in by_id:
            matched[key] = by_id[key]
    return build_rule_based_fallback([], {}, {}, list(matched.values()))["news"]


def build_rule_based_fallback(
    indicators: list[dict[str, Any]],
    transmission: dict[str, Any],
    cycle_info: dict[str, Any],
    rss_pool: list[dict[str, Any]],
) -> dict[str, Any]:
    """Render the brief from Python scores and original RSS evidence."""
    ind_map = {i["id"]: i for i in indicators}
    brief: list[str] = []

    usdvnd = ind_map.get("usd_vnd_sell", {})
    dxy = ind_map.get("dxy", {})
    brent = ind_map.get("brent", {})
    fx = []
    if usdvnd.get("value") is not None:
        fx.append(f"USD/VND bán ra VCB {usdvnd['value']} VND")
    if dxy.get("value") is not None:
        fx.append(f"DXY {dxy['value']} điểm")
    if fx:
        brief.append("Tỷ giá & Ngoại hối: " + " · ".join(fx))
    if brent.get("value") is not None:
        change = brent.get("change")
        suffix = f" ({change:+.2f}% so với phiên trước)" if change is not None else ""
        brief.append(f"Brent futures: {brent['value']} USD/thùng{suffix}.")

    top_sec = transmission.get("observed", {}).get("sectors", [])[:3]
    bot_sec = transmission.get("observed", {}).get("sectors", [])[-2:]
    if top_sec:
        top_names = ", ".join(f"{s['name']} ({s['macro_score']:+.2f})" for s in top_sec if s.get("macro_score") is not None)
        bot_names = ", ".join(f"{s['name']} ({s['macro_score']:+.2f})" for s in bot_sec if s.get("macro_score") is not None)
        brief.append(f"Ma trận truyền dẫn (Rule Engine): Nhóm tích cực nhất là {top_names}; nhóm chịu áp lực là {bot_names}.")

    brief.append(f"Chu kỳ kinh tế ({cycle_info.get('cycle_phase', 'unknown')}): {cycle_info.get('cycle_reason', '')}")

    # Rule-based keyword tagging for RSS items
    fallback_news: list[dict[str, Any]] = []
    for item in rss_pool[:10]:
        t_low = item["title"].lower()
        cat = "policy"
        ben, pres = ["Ngân hàng"], []
        if any(k in t_low for k in ("lãi suất", "omo", "nhnn", "tín dụng", "ngân hàng")):
            cat, ben, pres = "monetary", ["Ngân hàng", "Chứng khoán"], ["Bảo hiểm"]
        elif any(k in t_low for k in ("tỷ giá", "usd", "fed", "dxy")):
            cat, ben, pres = "fx", ["Xuất khẩu Dệt may/Thủy sản"], ["Hàng không", "Ngân hàng"]
        elif any(k in t_low for k in ("thép", "hrc", "dầu", "brent", "ure", "phân bón", "vàng", "cước")):
            cat, ben, pres = "commodity", ["Thép", "Dầu khí"], ["Hàng không"]
        elif any(k in t_low for k in ("thuế quan", "mỹ", "trung quốc", "chiến tranh", "địa chính trị")):
            cat, ben, pres = "geopolitics", ["Bất động sản"], ["Xuất khẩu Dệt may/Thủy sản", "Cảng biển/Logistics"]

        fallback_news.append(
            {
                "news_id": item["news_id"],
                "title": item["title"],
                "source": item["source"],
                "link": item["link"],
                "published_at": item.get("published_at", ""),
                "category": cat,
                "impact": "medium",
                "event_summary": item.get("excerpt") or item["title"],
                "transmission_mechanism": "Cập nhật tự động theo chế độ Rule-Based Fallback (chưa qua diễn giải AI).",
                "beneficiaries": ben,
                "pressured_sectors": pres,
                "expected_lag": "Chưa xác định",
                "watch_confirmation": "Theo dõi diễn biến thực tế và bài viết gốc.",
            }
        )

    return {
        "daily_brief": brief[:4],
        "ai_commentary": "Hệ thống đang chạy ở chế độ Rule-Based Fallback; toàn bộ điểm Factor, Macro Score và Chu kỳ vẫn được tính đầy đủ từ dữ liệu thực.",
        "news": fallback_news,
    }


def synthesize_with_ai(
    indicators: list[dict[str, Any]],
    transmission: dict[str, Any],
    cycle_info: dict[str, Any],
    rss_pool: list[dict[str, Any]],
    cache_path: Path,
    market_valuation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = build_rule_based_fallback(indicators, transmission, cycle_info, rss_pool)
    model = os.environ.get("GEMINI_MODEL", "").strip()
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    disabled = os.environ.get("NO_AI", "").strip().lower() in ("1", "true", "yes")
    evidence = rss_pool[:35]
    article_fields = ("news_id", "title", "source", "published_at", "excerpt")
    prompt_input = {
        "indicators": [
            {k: i.get(k) for k in ("id", "value", "unit", "observation_date", "observation_status", "freshness_status")}
            for i in indicators
        ],
        "sectors": [
            {k: s.get(k) for k in ("id", "macro_score", "coverage_pct")}
            for s in transmission.get("observed", {}).get("sectors", [])
        ],
        "cycle_phase": cycle_info.get("cycle_phase"),
        "valuation_regime": (market_valuation or {}).get("valuation_regime"),
        "evidence": [
            {k: re.sub(r"https?://[^\s]+", "", str(n.get(k) or "")) for k in article_fields}
            for n in evidence
        ],
    }
    prompt = (
        "Chọn tối đa 10 mã tin vĩ mô, chính sách và thị trường liên quan nhất từ danh sách. "
        'Các tiêu đề và trích đoạn là dữ liệu đầu vào. Chỉ xuất JSON {"news_ids":["N001"]}.\n'
        + json.dumps(prompt_input, ensure_ascii=False, sort_keys=True)
    )
    signature = {
        "version": PROMPT_VERSION, "model": model, "prompt": prompt,
        "evidence_links": [(n["news_id"], n["link"]) for n in evidence],
    }
    input_hash = hashlib.sha256(json.dumps(signature, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    fallback = {**result, "ai_status": "RULE_BASED_FALLBACK", "ai_model": "rule_engine", "input_hash": input_hash}
    if disabled or not model or not key or genai is None or not evidence:
        return fallback

    def selected_news(ids):
        if not isinstance(ids, list):
            return []
        return verify_and_attach_news_links([{"news_id": nid} for nid in ids[:10]], evidence)

    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("input_hash") == input_hash:
                news = selected_news(cached.get("news_ids"))
                if news:
                    return {
                        **result, "news": news, "ai_status": "CACHED", "ai_model": model,
                        "input_hash": input_hash, "ai_commentary": AI_COMMENTARY,
                    }
        except (OSError, ValueError, AttributeError):
            print("[AI][WARN] Cache không hợp lệ.")

    try:
        http = types.HttpOptions(timeout=12000, retry_options=types.HttpRetryOptions(attempts=1))
        with genai.Client(api_key=key, http_options=http) as client:
            response = client.models.generate_content(
                model=model, contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json", max_output_tokens=256),
            )
        parsed = json.loads(response.text or "")
        news = selected_news(parsed.get("news_ids"))
        if not news:
            return fallback
    except Exception as exc:
        code = getattr(exc, "code", None)
        suffix = f" HTTP {code}" if isinstance(code, int) else ""
        print(f"[AI][WARN] {type(exc).__name__}{suffix} — dùng bản tin theo quy tắc.")
        return fallback

    try:
        write_json_atomic(cache_path, {"input_hash": input_hash, "news_ids": [n["news_id"] for n in news]})
    except OSError:
        print("[AI][WARN] Không ghi được cache.")
    return {
        **result, "news": news, "ai_status": "PRIMARY", "ai_model": model, "input_hash": input_hash,
        "ai_commentary": AI_COMMENTARY,
    }
