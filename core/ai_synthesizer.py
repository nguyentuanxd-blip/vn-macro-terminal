"""
AI Synthesizer (Strict Data-First, Free Tier Safe):
- 5-Tier Gemini Cascade:
    gemini-3.8-flash -> gemini-3.7-flash -> gemini-3.5-flash -> gemini-3.5-flash-lite -> gemini-3.1-flash-lite
  + RULE_BASED_FALLBACK (works 100% cleanly even with NO_AI / no API key)
- GEMINI_ENABLE_GROUNDING defaults to 'false' (Free Tier safe)
- Input Hash Cache (data/ai_cache.json) -> returns status='CACHED' when observed inputs & RSS titles unchanged
- Strict news_id verification: AI NEVER receives or generates URLs; Python re-attaches authentic RSS links
  and rejects any hallucinated/invalid news_id.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

DEFAULT_MODEL_CASCADE = [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

VALID_CATEGORIES = ("monetary", "fx", "policy", "commodity", "geopolitics")
VALID_IMPACTS = ("high", "medium")


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        s, e = cleaned.find("{"), cleaned.rfind("}")
        if s != -1 and e != -1 and e > s:
            return json.loads(cleaned[s : e + 1])
        raise


def compute_input_hash(
    indicators: list[dict[str, Any]],
    rss_pool: list[dict[str, Any]],
    cycle_phase: str,
    market_valuation: dict[str, Any] | None = None,
) -> str:
    ind_sig = [
        (i.get("id"), i.get("value"), i.get("observation_date"))
        for i in sorted(indicators, key=lambda x: x.get("id", ""))
    ]
    news_sig = [(n.get("news_id"), n.get("title")) for n in rss_pool[:50]]
    val_sig = None
    if isinstance(market_valuation, dict):
        val_sig = (
            market_valuation.get("vnindex"),
            market_valuation.get("pe_ttm"),
            market_valuation.get("deposit_rate_12m_pct"),
            market_valuation.get("government_bond_10y_pct"),
            market_valuation.get("deposit_spread_pp"),
            market_valuation.get("bond_spread_pp"),
            market_valuation.get("valuation_regime"),
        )
    raw = json.dumps(
        {"ind": ind_sig, "news": news_sig, "phase": cycle_phase, "val": val_sig},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def verify_and_attach_news_links(
    ai_news_items: list[dict[str, Any]],
    rss_pool: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Strictly match AI output by news_id against the real RSS pool.
    Rejects any item with missing, duplicate, or fake news_id.
    Always attaches the authentic link from Python rss_pool.
    """
    by_id = {item["news_id"]: item for item in rss_pool if item.get("news_id")}
    verified: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for raw in ai_news_items:
        if not isinstance(raw, dict):
            continue
        nid = str(raw.get("news_id") or "").strip()
        if not nid or nid not in by_id or nid in seen_ids:
            continue
        seen_ids.add(nid)
        orig = by_id[nid]

        cat = str(raw.get("category") or "policy").strip().lower()
        if cat not in VALID_CATEGORIES:
            cat = "policy"
        imp = str(raw.get("impact") or "medium").strip().lower()
        if imp not in VALID_IMPACTS:
            imp = "medium"

        beneficiaries = raw.get("beneficiaries") if isinstance(raw.get("beneficiaries"), list) else []
        pressured = raw.get("pressured_sectors") if isinstance(raw.get("pressured_sectors"), list) else []

        verified.append(
            {
                "news_id": nid,
                "title": str(raw.get("title") or orig["title"]).strip(),
                "source": orig["source"],
                "link": orig["link"],
                "published_at": orig.get("published_at", ""),
                "category": cat,
                "impact": imp,
                "event_summary": str(raw.get("event_summary") or orig.get("excerpt", "")).strip(),
                "transmission_mechanism": str(raw.get("transmission_mechanism") or "").strip(),
                "beneficiaries": [str(s).strip() for s in beneficiaries[:4] if str(s).strip()],
                "pressured_sectors": [str(s).strip() for s in pressured[:4] if str(s).strip()],
                "expected_lag": str(raw.get("expected_lag") or "1–2 quý").strip(),
                "watch_confirmation": str(raw.get("watch_confirmation") or "Theo dõi số liệu kỳ kế tiếp.").strip(),
            }
        )

    return verified


def build_rule_based_fallback(
    indicators: list[dict[str, Any]],
    transmission: dict[str, Any],
    cycle_info: dict[str, Any],
    rss_pool: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministic fallback when AI is disabled (NO_AI) or all 5 models fail."""
    ind_map = {i["id"]: i for i in indicators}
    brief: list[str] = []

    usdvnd = ind_map.get("usd_vnd_sell", {})
    dxy = ind_map.get("dxy", {})
    brent = ind_map.get("brent", {})
    if usdvnd.get("value") is not None or dxy.get("value") is not None:
        brief.append(
            f"Tỷ giá & Ngoại hối: USD/VND bán ra VCB ở mức {usdvnd.get('value', 'N/A')} VND; "
            f"DXY tại {dxy.get('value', 'N/A')} điểm."
        )
    if brent.get("value") is not None:
        brief.append(
            f"Hàng hóa năng lượng: Dầu Brent giao dịch quanh {brent.get('value')} USD/thùng "
            f"({brent.get('change', 0):+.2f}% so với phiên trước)."
        )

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
                "expected_lag": "1–2 quý",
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
    """
    Run AI synthesis with input-hash caching and 5-tier model cascade.
    AI NEVER modifies numbers or invents URLs.
    """
    input_hash = compute_input_hash(
        indicators,
        rss_pool,
        cycle_info.get("cycle_phase", "unknown"),
        market_valuation=market_valuation,
    )

    # 1. Check Input Hash Cache
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("input_hash") == input_hash and cached.get("result"):
                print("[AI] Input Hash không đổi -> dùng lại kết quả CACHED (tiết kiệm quota Free Tier).")
                return {
                    **cached["result"],
                    "ai_status": "CACHED",
                    "ai_model": cached.get("ai_model", "cached"),
                    "input_hash": input_hash,
                }
        except Exception as exc:
            print(f"[AI][WARN] Không đọc được ai_cache.json: {exc}")

    # 2. Check NO_AI / missing API key
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    no_ai_flag = os.environ.get("NO_AI", "false").strip().lower() in ("1", "true", "yes")
    enable_grounding = os.environ.get("GEMINI_ENABLE_GROUNDING", "false").strip().lower() in ("1", "true", "yes")

    if no_ai_flag or not api_key or genai is None or not rss_pool:
        print("[AI] Chế độ RULE_BASED_FALLBACK (NO_AI hoặc thiếu GEMINI_API_KEY/RSS).")
        fb = build_rule_based_fallback(indicators, transmission, cycle_info, rss_pool)
        return {
            **fb,
            "ai_status": "RULE_BASED_FALLBACK",
            "ai_model": "rule_engine",
            "input_hash": input_hash,
        }

    # 3. Prepare strict Data-First prompt (NO links sent to AI!)
    compact_ind = [
        {
            "id": i["id"],
            "name": i["name"],
            "value": i["value"],
            "unit": i["unit"],
            "change": i["change"],
            "date": i["observation_date"],
            "status": i["freshness_status"],
        }
        for i in indicators
        if i.get("value") is not None
    ]
    top_sectors = [
        {"name": s["name"], "score": s["macro_score"], "coverage_pct": s["coverage_pct"]}
        for s in transmission.get("observed", {}).get("sectors", [])
    ]
    rss_for_ai = [
        {
            "news_id": n["news_id"],
            "title": n["title"],
            "source": n["source"],
            "published_at": n.get("published_at", ""),
            "excerpt": n.get("excerpt", "")[:150],
        }
        for n in rss_pool[:35]
    ]

    val_block = ""
    if isinstance(market_valuation, dict):
        compact_val = {
            "vnindex": market_valuation.get("vnindex"),
            "pe_ttm": market_valuation.get("pe_ttm"),
            "earnings_yield_pct": market_valuation.get("earnings_yield_pct"),
            "deposit_rate_12m_pct": market_valuation.get("deposit_rate_12m_pct"),
            "government_bond_10y_pct": market_valuation.get("government_bond_10y_pct"),
            "deposit_spread_pp": market_valuation.get("deposit_spread_pp"),
            "bond_spread_pp": market_valuation.get("bond_spread_pp"),
            "valuation_regime": market_valuation.get("valuation_regime"),
        }
        val_block = (
            "\nĐỊNH GIÁ THỊ TRƯỜNG & CHÊNH LỆCH LỢI SUẤT (PYTHON ENGINE — dùng đúng thuật ngữ deposit_spread_pp / bond_spread_pp, KHÔNG gọi là ERP):\n"
            f"{json.dumps(compact_val, ensure_ascii=False)}\n"
        )

    prompt = f"""Bạn là Chuyên gia Chiến lược Vĩ mô Việt Nam tại quỹ đầu tư tổ chức.
QUY TẮC TUYỆT ĐỐI:
- KHÔNG tự sửa hoặc bịa số liệu. Chỉ diễn giải từ dữ liệu Python đã tính sẵn bên dưới.
- KHÔNG tạo hay bịa URL. Chỉ tham chiếu đúng `news_id` từ danh sách RSS.

CHỈ BÁO THỰC TẾ:
{json.dumps(compact_ind, ensure_ascii=False)}
{val_block}
CHU KỲ KINH TẾ (RULE ENGINE):
Pha: {cycle_info.get('cycle_phase')} | Lý do: {cycle_info.get('cycle_reason')}

XẾP HẠNG MACRO SCORE 14 NGÀNH (RULE ENGINE, thang -5 đến +5):
{json.dumps(top_sectors, ensure_ascii=False)}

DANH SÁCH TIN RSS (chỉ có news_id, không có link):
{json.dumps(rss_for_ai, ensure_ascii=False)}

XUẤT DUY NHẤT JSON HỢP LỆ THEO SCHEMA:
{{
  "daily_brief": [
    "3 đến 4 gạch đầu dòng súc tích tóm tắt bức tranh vĩ mô & truyền dẫn hôm nay kèm số liệu đúng như trên"
  ],
  "ai_commentary": "1–2 câu nhận định bổ trợ ngắn gọn về rủi ro chính hoặc điểm đảo chiều cần chú ý.",
  "news": [
    {{
      "news_id": "N001",
      "title": "Tiêu đề tiếng Việt gọn rõ (dịch nếu tin gốc tiếng Anh)",
      "category": "monetary" | "fx" | "policy" | "commodity" | "geopolitics",
      "impact": "high" | "medium",
      "event_summary": "1 câu tóm tắt sự kiện chính.",
      "transmission_mechanism": "1 câu giải thích cơ chế truyền dẫn sang thị trường/ngành VN.",
      "beneficiaries": ["Ngành hưởng lợi 1"],
      "pressured_sectors": ["Ngành chịu áp lực 1"],
      "expected_lag": "VD: Ngay lập tức / 1–2 quý",
      "watch_confirmation": "Điều kiện cụ thể cần theo dõi tiếp theo."
    }}
  ]
}}
Chọn 8–10 tin vĩ mô, chính sách, hàng hóa, tỷ giá, địa chính trị quan trọng nhất. `news_id` PHẢI tồn tại trong danh sách và không trùng lặp.
Chỉ dùng tên ngành chuẩn: Ngân hàng, Chứng khoán, Bất động sản, Thép, Dầu khí, Phân bón/Hóa chất, Cảng biển/Logistics, Xuất khẩu Dệt may/Thủy sản, CNTT, Xây dựng/Đầu tư công, Bán lẻ, Điện/Nước, Hàng không, Bảo hiểm.
"""

    models_env = os.environ.get("GEMINI_MODELS", "").strip()
    cascade = [m.strip() for m in models_env.split(",") if m.strip()] if models_env else DEFAULT_MODEL_CASCADE
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=40000))

    for idx, model_name in enumerate(cascade):
        try:
            cfg_kwargs: dict[str, Any] = {"temperature": 0.2}
            if enable_grounding:
                cfg_kwargs["tools"] = [types.Tool(google_search=types.GoogleSearch())]
            else:
                cfg_kwargs["response_mime_type"] = "application/json"

            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
            parsed = _extract_json(resp.text or "")
            verified_news = verify_and_attach_news_links(parsed.get("news", []), rss_pool)
            if not verified_news:
                raise ValueError("Không có tin nào khớp news_id hợp lệ.")

            daily_brief = parsed.get("daily_brief")
            if not isinstance(daily_brief, list) or not daily_brief:
                raise ValueError("Thiếu daily_brief.")

            result_obj = {
                "daily_brief": [str(b).strip() for b in daily_brief[:5] if str(b).strip()],
                "ai_commentary": str(parsed.get("ai_commentary") or "").strip(),
                "news": verified_news,
            }
            status_label = "PRIMARY" if idx == 0 else "FALLBACK"
            print(f"[AI] Thành công với {model_name} ({status_label}) — {len(verified_news)} tin chuẩn news_id.")

            # Save Input Hash Cache
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(
                    json.dumps(
                        {"input_hash": input_hash, "ai_model": model_name, "result": result_obj},
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            except Exception as cexc:
                print(f"[AI][WARN] Không ghi được cache: {cexc}")

            return {
                **result_obj,
                "ai_status": status_label,
                "ai_model": model_name,
                "input_hash": input_hash,
            }
        except Exception as exc:
            short_err = str(exc).splitlines()[0][:140]
            print(f"[AI][WARN] {model_name} lỗi: {short_err}")
            if idx < len(cascade) - 1:
                time.sleep(1.5)

    # All 5 models failed -> graceful RULE_BASED_FALLBACK
    print("[AI][WARN] Cả 5 tầng model đều lỗi -> chuyển sang RULE_BASED_FALLBACK.")
    fb = build_rule_based_fallback(indicators, transmission, cycle_info, rss_pool)
    return {
        **fb,
        "ai_status": "RULE_BASED_FALLBACK",
        "ai_model": "rule_engine",
        "input_hash": input_hash,
    }
