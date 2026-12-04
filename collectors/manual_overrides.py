"""
Manual Overrides Loader:
Loads monthly/specialized Vietnam & industrial commodity indicators from
data/manual_overrides.json with freshness_status='MANUAL', preserving exact
observation_date and source_url without ever coercing null to 0.
"""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path
from typing import Any


def _evaluate_manual_signal(ind_id: str, value: float | None) -> str:
    if value is None:
        return "unknown"
    if ind_id == "vn_gdp_yoy":
        return "positive" if value >= 6.5 else ("neutral" if value >= 5.0 else "negative")
    if ind_id == "vn_cpi_yoy":
        return "negative" if value >= 4.5 else ("neutral" if value >= 3.6 else "positive")
    if ind_id == "vn_pmi":
        return "positive" if value >= 50.5 else ("neutral" if value >= 49.5 else "negative")
    if ind_id == "vn_credit_growth_ytd":
        return "positive" if value >= 9.0 else ("neutral" if value >= 5.0 else "negative")
    if ind_id == "vn_public_inv_pct":
        return "positive" if value >= 60.0 else ("neutral" if value >= 45.0 else "negative")
    if ind_id in ("vn_interbank_on", "vn_interbank_1w"):
        return "negative" if value >= 5.0 else ("neutral" if value >= 3.5 else "positive")
    if ind_id == "vn_omo_net":
        return "positive" if value > 5000 else ("negative" if value < -5000 else "neutral")
    if ind_id == "vn_policy_refinancing":
        return "positive" if value <= 4.5 else ("neutral" if value <= 5.5 else "negative")
    if ind_id in ("vn_property_policy_index", "china_stimulus_index"):
        return "positive" if value > 0.2 else ("negative" if value < -0.2 else "neutral")
    if ind_id == "us_tariff_risk_index":
        return "negative" if value > 0.2 else ("positive" if value < -0.2 else "neutral")
    if ind_id == "china_hrc":
        return "positive" if value >= 530 else ("neutral" if value >= 480 else "negative")
    if ind_id == "iron_ore_62":
        return "negative" if value >= 120 else ("neutral" if value >= 95 else "positive")
    if ind_id == "coking_coal":
        return "negative" if value >= 240 else ("neutral" if value >= 180 else "positive")
    if ind_id == "urea_fertilizer":
        return "positive" if value >= 370 else ("neutral" if value >= 310 else "negative")
    if ind_id == "shipping_wci":
        return "positive" if value >= 3000 else ("neutral" if value >= 2000 else "negative")
    return "neutral"


def load_manual_overrides(
    overrides_path: Path,
    fetched_at: str,
    existing_auto: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    existing_auto = existing_auto or {}
    if not overrides_path.exists():
        return {}

    try:
        raw = json.loads(overrides_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[MANUAL][WARN] Không đọc được {overrides_path}: {exc}")
        return {}

    entries = raw.get("indicators", {}) if isinstance(raw, dict) else {}
    results: dict[str, dict[str, Any]] = {}
    if not isinstance(entries, dict):
        return results
    as_of = date.fromisoformat(fetched_at[:10])

    for ind_id, item in entries.items():
        if not isinstance(item, dict):
            continue
        # A live automatic observation takes precedence. A failed refresh may use a reviewed override.
        auto_rec = existing_auto.get(ind_id)
        if (auto_rec and auto_rec.get("value") is not None and auto_rec.get("fetch_status", "LIVE") == "LIVE"
                and auto_rec.get("freshness_status") == "FRESH"):
            continue

        val = item.get("value")
        prev_val = item.get("previous_value")
        try:
            val_num = float(val) if val is not None and not isinstance(val, bool) else None
            prev_num = float(prev_val) if prev_val is not None and not isinstance(prev_val, bool) else None
        except (ValueError, TypeError):
            print(f"[MANUAL][WARN] Giá trị không hợp lệ: {ind_id}")
            continue
        val_num = val_num if val_num is not None and math.isfinite(val_num) else None
        prev_num = prev_num if prev_num is not None and math.isfinite(prev_num) else None
        if val_num is not None:
            try:
                observation = date.fromisoformat(item.get("observation_date") or "")
                if observation > as_of:
                    raise ValueError("future observation")
            except (ValueError, TypeError):
                print(f"[MANUAL][WARN] Ngày quan sát không hợp lệ: {ind_id}")
                continue

        change_unit = item.get("change_unit", "%")
        change_val = None
        if val_num is not None and prev_num is not None:
            if change_unit == "%":
                change_val = round((val_num - prev_num) / prev_num * 100.0, 2) if prev_num != 0 else None
            else:
                change_val = round(val_num - prev_num, 2)

        results[ind_id] = {
            "id": ind_id,
            "name": item.get("name", ind_id),
            "pillar": item.get("pillar", "real_macro"),
            "frequency": item.get("frequency", "monthly"),
            "value": val_num,
            "previous_value": prev_num,
            "change": change_val,
            "change_unit": change_unit,
            "unit": item.get("unit", ""),
            "observation_date": item.get("observation_date"),
            "fetched_at": fetched_at,
            "published_at": item.get("published_at"),
            "fetch_status": "MANUAL",
            "methodology_version": item.get("methodology_version", "legacy:1"),
            "source_name": item.get("source_name", "Manual Override"),
            "source_url": item.get("source_url", ""),
            "freshness_status": "MANUAL" if val_num is not None else "UNAVAILABLE",
            "signal": _evaluate_manual_signal(ind_id, val_num),
            "sensitive_sectors": item.get("sensitive_sectors", []),
        }

    print(f"[MANUAL] Nạp {len(results)} chỉ báo từ {overrides_path.name}")
    return results
