"""
6-Axis Independent Macro Cycle Engine & 7-Group Commodity Cycle Engine (Pure Python):
- 6 Independent Axes: vn_growth, global_growth, inflation, vnd_liquidity, fx_external, credit_health
- Infers cycle_phase: recovery | expansion | slowdown | contraction | unknown (<3 valid axes)
- Outputs confirming_evidence, conflicting_evidence, next_watch
- Evaluates 7 Commodity Groups with PRICE_TREND_ONLY / FULL confidence label
"""

from __future__ import annotations

from typing import Any


def _get_val(indicators_map: dict[str, dict[str, Any]], iid: str) -> float | None:
    rec = indicators_map.get(iid)
    if isinstance(rec, dict) and rec.get("value") is not None:
        return float(rec["value"])
    return None


def _get_chg(indicators_map: dict[str, dict[str, Any]], iid: str) -> float | None:
    rec = indicators_map.get(iid)
    if isinstance(rec, dict) and rec.get("change") is not None:
        return float(rec["change"])
    return None


def _fmt_ev(indicators_map: dict[str, dict[str, Any]], iid: str, label: str) -> str | None:
    rec = indicators_map.get(iid)
    if isinstance(rec, dict) and rec.get("value") is not None:
        unit = rec.get("unit", "")
        return f"{label}: {rec['value']} {unit}".strip()
    return None


def evaluate_macro_cycle(indicators_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    axes: list[dict[str, Any]] = []

    # 1. vn_growth (PMI + GDP)
    pmi = _get_val(indicators_map, "vn_pmi")
    gdp = _get_val(indicators_map, "vn_gdp_yoy")
    ev1 = [x for x in (_fmt_ev(indicators_map, "vn_pmi", "PMI"), _fmt_ev(indicators_map, "vn_gdp_yoy", "GDP YoY")) if x]
    score1 = None
    if pmi is not None or gdp is not None:
        parts = []
        if pmi is not None:
            parts.append(1.5 if pmi >= 51.5 else (0.6 if pmi >= 50.0 else (-0.8 if pmi >= 48.5 else -1.8)))
        if gdp is not None:
            parts.append(1.5 if gdp >= 6.8 else (0.6 if gdp >= 5.5 else (-0.8 if gdp >= 4.0 else -1.6)))
        score1 = round(sum(parts) / len(parts), 2)
    axes.append({
        "id": "vn_growth",
        "name": "Tăng trưởng Việt Nam",
        "score": score1,
        "coverage": round(len(ev1) / 2, 2),
        "status": "Mở rộng" if (score1 is not None and score1 >= 0.5) else ("Thu hẹp" if (score1 is not None and score1 <= -0.5) else ("Ổn định" if score1 is not None else "Thiếu dữ liệu")),
        "evidence": ev1,
    })

    # 2. global_growth (Yield Spread 10Y-2Y + Copper)
    spread_id = "treasury_spread_10y_2y"
    if _get_val(indicators_map, spread_id) is None:
        spread_id = "yield_spread_10y_2y"
    spread = _get_val(indicators_map, spread_id)
    copper = _get_val(indicators_map, "copper")
    ev2 = [x for x in (_fmt_ev(indicators_map, spread_id, "Spread 10Y-2Y"), _fmt_ev(indicators_map, "copper", "Đồng")) if x]
    score2 = None
    if spread is not None or copper is not None:
        parts = []
        if spread is not None:
            parts.append(1.2 if spread >= 0.25 else (0.2 if spread >= 0.0 else -1.4))
        if copper is not None:
            parts.append(1.2 if copper >= 4.5 else (0.3 if copper >= 3.8 else -1.0))
        score2 = round(sum(parts) / len(parts), 2)
    axes.append({
        "id": "global_growth",
        "name": "Tăng trưởng Toàn cầu",
        "score": score2,
        "coverage": round(len(ev2) / 2, 2),
        "status": "Tích cực" if (score2 is not None and score2 >= 0.5) else ("Suy yếu" if (score2 is not None and score2 <= -0.5) else ("Trung tính" if score2 is not None else "Thiếu dữ liệu")),
        "evidence": ev2,
    })

    # 3. inflation (CPI + Brent) -> higher score means higher inflation pressure
    cpi = _get_val(indicators_map, "vn_cpi_yoy")
    brent = _get_val(indicators_map, "brent")
    ev3 = [x for x in (_fmt_ev(indicators_map, "vn_cpi_yoy", "CPI YoY"), _fmt_ev(indicators_map, "brent", "Brent")) if x]
    score3 = None
    if cpi is not None or brent is not None:
        parts = []
        if cpi is not None:
            parts.append(1.8 if cpi >= 4.5 else (0.5 if cpi >= 3.6 else -1.0))
        if brent is not None:
            parts.append(1.5 if brent >= 90 else (0.3 if brent >= 78 else -0.8))
        score3 = round(sum(parts) / len(parts), 2)
    axes.append({
        "id": "inflation",
        "name": "Áp lực Lạm phát",
        "score": score3,
        "coverage": round(len(ev3) / 2, 2),
        "status": "Áp lực cao" if (score3 is not None and score3 >= 1.0) else ("Kiểm soát tốt" if (score3 is not None and score3 <= 0.2) else ("Theo dõi" if score3 is not None else "Thiếu dữ liệu")),
        "evidence": ev3,
    })

    # 4. vnd_liquidity (ON rate + OMO net) -> positive means loose/supportive liquidity
    on_rate = _get_val(indicators_map, "vn_interbank_on")
    omo = _get_val(indicators_map, "vn_omo_net")
    ev4 = [x for x in (_fmt_ev(indicators_map, "vn_interbank_on", "Lãi suất ON"), _fmt_ev(indicators_map, "vn_omo_net", "OMO ròng")) if x]
    score4 = None
    if on_rate is not None or omo is not None:
        parts = []
        if on_rate is not None:
            parts.append(1.5 if on_rate <= 2.5 else (0.2 if on_rate <= 4.2 else -1.5))
        if omo is not None:
            parts.append(1.5 if omo >= 20000 else (0.5 if omo > 0 else -1.2))
        score4 = round(sum(parts) / len(parts), 2)
    axes.append({
        "id": "vnd_liquidity",
        "name": "Thanh khoản VND",
        "score": score4,
        "coverage": round(len(ev4) / 2, 2),
        "status": "Dồi dào / Hỗ trợ" if (score4 is not None and score4 >= 0.5) else ("Căng thẳng" if (score4 is not None and score4 <= -0.5) else ("Cân bằng" if score4 is not None else "Thiếu dữ liệu")),
        "evidence": ev4,
    })

    # 5. fx_external (USD/VND sell + DXY + US10Y) -> positive means favorable/low pressure, negative means high FX pressure
    usdvnd = _get_val(indicators_map, "usd_vnd_sell")
    dxy = _get_val(indicators_map, "dxy")
    us10y = _get_val(indicators_map, "us10y") or _get_val(indicators_map, "fred_dgs10")
    ev5 = [x for x in (_fmt_ev(indicators_map, "usd_vnd_sell", "USD/VND"), _fmt_ev(indicators_map, "dxy", "DXY"), _fmt_ev(indicators_map, "us10y", "US10Y")) if x]
    score5 = None
    if usdvnd is not None or dxy is not None or us10y is not None:
        parts = []
        if usdvnd is not None:
            parts.append(-1.6 if usdvnd >= 25600 else (-0.4 if usdvnd >= 25150 else 1.2))
        if dxy is not None:
            parts.append(-1.4 if dxy >= 106 else (-0.2 if dxy >= 103 else 1.2))
        if us10y is not None:
            parts.append(-1.4 if us10y >= 4.5 else (-0.2 if us10y >= 4.0 else 1.2))
        score5 = round(sum(parts) / len(parts), 2)
    axes.append({
        "id": "fx_external",
        "name": "Tỷ giá & Bên ngoài",
        "score": score5,
        "coverage": round(len(ev5) / 3, 2),
        "status": "Thuận lợi" if (score5 is not None and score5 >= 0.4) else ("Áp lực cao" if (score5 is not None and score5 <= -0.6) else ("Trung tính" if score5 is not None else "Thiếu dữ liệu")),
        "evidence": ev5,
    })

    # 6. credit_health (Credit growth + Public Inv + Property Policy)
    credit = _get_val(indicators_map, "vn_credit_growth_ytd")
    pub_inv = _get_val(indicators_map, "vn_public_inv_pct")
    ev6 = [x for x in (_fmt_ev(indicators_map, "vn_credit_growth_ytd", "Tín dụng YTD"), _fmt_ev(indicators_map, "vn_public_inv_pct", "Đầu tư công")) if x]
    score6 = None
    if credit is not None or pub_inv is not None:
        parts = []
        if credit is not None:
            parts.append(1.4 if credit >= 10.0 else (0.3 if credit >= 6.0 else -1.0))
        if pub_inv is not None:
            parts.append(1.4 if pub_inv >= 60.0 else (0.3 if pub_inv >= 45.0 else -1.0))
        score6 = round(sum(parts) / len(parts), 2)
    axes.append({
        "id": "credit_health",
        "name": "Sức khỏe Tín dụng & Tài khóa",
        "score": score6,
        "coverage": round(len(ev6) / 2, 2),
        "status": "Tích cực" if (score6 is not None and score6 >= 0.6) else ("Chậm" if (score6 is not None and score6 <= -0.5) else ("Ổn định" if score6 is not None else "Thiếu dữ liệu")),
        "evidence": ev6,
    })

    valid_axes = [a for a in axes if a["score"] is not None]
    confirming: list[str] = []
    conflicting: list[str] = []
    next_watch: list[str] = []

    if len(valid_axes) < 3:
        phase = "unknown"
        reason = f"Chỉ có {len(valid_axes)}/6 trục vĩ mô có dữ liệu (cần tối thiểu 3 trục để định vị pha chu kỳ tin cậy)."
        next_watch.append("Bổ sung dữ liệu chỉ báo tháng (PMI, CPI, Tín dụng, Lãi suất ON) trong manual_overrides.json.")
    else:
        g_score = score1 if score1 is not None else (score2 or 0.0)
        inf_score = score3 if score3 is not None else 0.0
        liq_score = score4 if score4 is not None else 0.0
        fx_score = score5 if score5 is not None else 0.0
        cred_score = score6 if score6 is not None else 0.0

        if g_score >= 0.4:
            if inf_score >= 1.1 or (fx_score <= -1.2 and liq_score <= -0.5):
                phase = "slowdown"
                reason = "Tăng trưởng thực vẫn dương nhưng áp lực lạm phát/tỷ giá và điều kiện tiền tệ thắt chặt đang tạo lực cản chuyển sang pha giảm tốc."
            elif liq_score >= 0.6 and inf_score <= 0.0 and cred_score < 0.8:
                phase = "recovery"
                reason = "Tăng trưởng bắt đầu cải thiện trên nền lạm phát thấp và thanh khoản VND hỗ trợ mạnh."
            else:
                phase = "expansion"
                reason = "Tăng trưởng thực (PMI/GDP) mở rộng cùng tín dụng và đầu tư công tích cực; lạm phát vẫn trong vùng kiểm soát."
        else:
            if inf_score >= 0.8 or liq_score <= -0.6:
                phase = "contraction"
                reason = "Tăng trưởng suy yếu trong khi điều kiện tài chính/lạm phát chưa đủ thuận lợi để đảo chiều ngay."
            else:
                phase = "recovery"
                reason = "Tăng trưởng còn chậm nhưng lạm phát dịu và chính sách tiền tệ/tài khóa đang tạo đáy phục hồi."

        # Build confirming vs conflicting evidence
        for ax in axes:
            if ax["score"] is None:
                continue
            ev_txt = f"{ax['name']} ({ax['status']}: {', '.join(ax['evidence'])})"
            if phase in ("expansion", "recovery"):
                if ax["id"] == "inflation":
                    (conflicting if ax["score"] >= 0.8 else confirming).append(ev_txt)
                else:
                    (confirming if ax["score"] >= 0.2 else conflicting).append(ev_txt)
            else:
                if ax["id"] == "inflation":
                    (confirming if ax["score"] >= 0.8 else conflicting).append(ev_txt)
                else:
                    (confirming if ax["score"] <= -0.2 else conflicting).append(ev_txt)

        if fx_score <= -0.6:
            next_watch.append("Theo dõi sát tỷ giá USD/VND tại VCB và hành động phát hành tín phiếu/OMO của NHNN.")
        if inf_score >= 0.5:
            next_watch.append("Theo dõi diễn biến CPI hàng tháng và giá dầu Brent để đánh giá dư địa giữ lãi suất điều hành.")
        if not next_watch:
            next_watch.append("Theo dõi PMI sản xuất tháng tới và tiến độ giải ngân đầu tư công quý IV.")

    return {
        "cycle_phase": phase,
        "cycle_reason": reason,
        "valid_axes_count": len(valid_axes),
        "axes": axes,
        "confirming_evidence": confirming,
        "conflicting_evidence": conflicting,
        "next_watch": next_watch,
    }


def evaluate_commodities_cycle(indicators_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """7-group Commodity Cycle table with explicit PRICE_TREND_ONLY confidence labeling."""
    brent = _get_val(indicators_map, "brent")
    brent_chg = _get_chg(indicators_map, "brent")
    hrc = _get_val(indicators_map, "china_hrc")
    ore = _get_val(indicators_map, "iron_ore_62")
    coal = _get_val(indicators_map, "coking_coal")
    urea = _get_val(indicators_map, "urea_fertilizer")
    wci = _get_val(indicators_map, "shipping_wci")
    corn = _get_val(indicators_map, "corn")
    corn_chg = _get_chg(indicators_map, "corn")
    copper = _get_val(indicators_map, "copper")
    copper_chg = _get_chg(indicators_map, "copper")
    gold = _get_val(indicators_map, "gold")
    gold_chg = _get_chg(indicators_map, "gold")

    # Compute steel rough spread proxy: HRC - (1.6 * IronOre + 0.65 * CokingCoal)
    steel_spread = None
    if hrc is not None and ore is not None and coal is not None:
        steel_spread = round(hrc - (1.6 * ore + 0.65 * coal), 1)

    def _momentum(val: float | None, chg: float | None, hi: float, lo: float) -> tuple[str, str]:
        if val is None:
            return "Thiếu dữ liệu", "unknown"
        if chg is not None and chg >= 1.5:
            return f"Tăng mạnh ({chg:+.2f}%)", "up"
        if chg is not None and chg <= -1.5:
            return f"Giảm mạnh ({chg:+.2f}%)", "down"
        if val >= hi:
            return "Neo vùng cao", "up"
        if val <= lo:
            return "Vùng đáy / Thấp", "down"
        return "Đi ngang / Tích lũy", "sideways"

    m_oil, t_oil = _momentum(brent, brent_chg, 88, 70)
    m_hrc, t_hrc = _momentum(hrc, _get_chg(indicators_map, "china_hrc"), 550, 480)
    m_urea, t_urea = _momentum(urea, _get_chg(indicators_map, "urea_fertilizer"), 390, 310)
    m_wci, t_wci = _momentum(wci, _get_chg(indicators_map, "shipping_wci"), 3200, 2000)
    m_corn, t_corn = _momentum(corn, corn_chg, 500, 420)
    m_copper, t_copper = _momentum(copper, copper_chg, 4.6, 3.8)
    m_gold, t_gold = _momentum(gold, gold_chg, 2800, 2200)

    return [
        {
            "group": "Dầu khí (Brent)",
            "momentum": m_oil,
            "trend": t_oil,
            "spread_structure": f"Brent: {brent} USD/thùng" if brent is not None else "N/A",
            "confidence_label": "PRICE_TREND_ONLY",
            "sensitive_stocks": "PVD, PVS, BSR, PLX, GAS, PVT",
            "reversal_condition": "OPEC+ nới sản lượng mạnh hoặc Brent phá vỡ vùng 70 / 95 USD/thùng.",
        },
        {
            "group": "Thép & Spread Quặng/Than",
            "momentum": m_hrc,
            "trend": t_hrc,
            "spread_structure": (
                f"HRC {hrc} | Quặng {ore} | Than {coal} | Spread ước tính ~{steel_spread} USD/t"
                if steel_spread is not None
                else "Chưa đủ dữ liệu HRC/Quặng/Than"
            ),
            "confidence_label": "PRICE_TREND_ONLY",
            "sensitive_stocks": "HPG, HSG, NKG, VGS",
            "reversal_condition": "Trung Quốc cắt giảm mạnh sản lượng thép hoặc VN áp/gỡ thuế CBPG HRC.",
        },
        {
            "group": "Phân bón (Ure)",
            "momentum": m_urea,
            "trend": t_urea,
            "spread_structure": f"Ure: {urea} USD/tấn (đầu vào khí neo theo dầu)" if urea is not None else "N/A",
            "confidence_label": "PRICE_TREND_ONLY",
            "sensitive_stocks": "DPM, DCM, LAS, DGC",
            "reversal_condition": "Trung Quốc mở lại hạn ngạch xuất khẩu Ure hoặc giá khí châu Âu đảo chiều mạnh.",
        },
        {
            "group": "Vận tải biển (WCI)",
            "momentum": m_wci,
            "trend": t_wci,
            "spread_structure": f"Drewry WCI: {wci:,.0f} USD/FEU" if wci is not None else "N/A",
            "confidence_label": "PRICE_TREND_ONLY",
            "sensitive_stocks": "HAH, GMD, VOS, VSC, PVT",
            "reversal_condition": "Tuyến Biển Đỏ thông suốt hoàn toàn hoặc bàn giao tàu mới vượt cầu hàng.",
        },
        {
            "group": "Nông sản / Ngô",
            "momentum": m_corn,
            "trend": t_corn,
            "spread_structure": f"Ngô CBOT: {corn} USc/bushel" if corn is not None else "N/A",
            "confidence_label": "PRICE_TREND_ONLY",
            "sensitive_stocks": "DBC, BAF, HAG, MML",
            "reversal_condition": "Thời tiết cực đoan tại Mỹ/Brazil làm giảm dự báo sản lượng vụ mùa.",
        },
        {
            "group": "Đồng / Kim loại CN",
            "momentum": m_copper,
            "trend": t_copper,
            "spread_structure": f"Đồng COMEX: {copper} USD/lb" if copper is not None else "N/A",
            "confidence_label": "PRICE_TREND_ONLY",
            "sensitive_stocks": "PC1, MSR, KSV, TV2",
            "reversal_condition": "PMI sản xuất toàn cầu/Trung Quốc rơi dưới 49 kéo dài.",
        },
        {
            "group": "Vàng (COMEX)",
            "momentum": m_gold,
            "trend": t_gold,
            "spread_structure": f"Vàng COMEX: {gold} USD/oz" if gold is not None else "N/A",
            "confidence_label": "PRICE_TREND_ONLY",
            "sensitive_stocks": "PNJ (trang sức), Kênh phòng thủ tài sản",
            "reversal_condition": "Lợi suất thực Mỹ tăng vọt hoặc căng thẳng địa chính trị hạ nhiệt rõ rệt.",
        },
    ]
