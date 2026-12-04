"""
Lightweight Time-Series History Store:
Upserts data/history/indicators_history.csv keyed by (indicator_id, observation_date)
to prevent 3x/day duplication and keep Git history compact.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from core.snapshot_io import write_text_atomic
from typing import Any

FIELDNAMES = ["indicator_id", "observation_date", "value", "unit", "source_name", "freshness_status"]
MAX_POINTS_PER_INDICATOR = 180


def update_history_csv(history_path: Path, indicators: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    history_path.parent.mkdir(parents=True, exist_ok=True)
    records: dict[tuple[str, str], dict[str, Any]] = {}

    if history_path.exists():
        try:
            with open(history_path, "r", encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    iid = (row.get("indicator_id") or "").strip()
                    odate = (row.get("observation_date") or "").strip()
                    val_str = (row.get("value") or "").strip()
                    if iid and odate and val_str != "":
                        try:
                            val = float(val_str)
                        except ValueError:
                            continue
                        records[(iid, odate)] = {
                            "indicator_id": iid,
                            "observation_date": odate,
                            "value": val,
                            "unit": row.get("unit", ""),
                            "source_name": row.get("source_name", ""),
                            "freshness_status": row.get("freshness_status", ""),
                        }
        except Exception as exc:
            print(f"[HISTORY][WARN] Không đọc được {history_path}: {exc}")

    # Upsert valid non-null observations keyed by (indicator_id, observation_date)
    for ind in indicators:
        iid = ind.get("id")
        odate = ind.get("observation_date")
        val = ind.get("value")
        if iid and odate and val is not None:
            try:
                fval = float(val)
            except (TypeError, ValueError):
                continue
            records[(iid, str(odate)[:10])] = {
                "indicator_id": iid,
                "observation_date": str(odate)[:10],
                "value": fval,
                "unit": ind.get("unit", ""),
                "source_name": ind.get("source_name", ""),
                "freshness_status": ind.get("freshness_status", ""),
            }

    # Group by indicator_id, sort by date, cap length to prevent repo bloat
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in records.values():
        grouped.setdefault(row["indicator_id"], []).append(row)

    flat_rows: list[dict[str, Any]] = []
    compact_series: dict[str, list[dict[str, Any]]] = {}
    for iid in sorted(grouped.keys()):
        pts = sorted(grouped[iid], key=lambda x: x["observation_date"])[-MAX_POINTS_PER_INDICATOR:]
        flat_rows.extend(pts)
        compact_series[iid] = [{"date": p["observation_date"], "value": p["value"]} for p in pts[-60:]]

    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=FIELDNAMES)
    writer.writeheader()
    writer.writerows(flat_rows)
    write_text_atomic(history_path, buffer.getvalue())

    print(f"[HISTORY] Đã cập nhật {history_path.name} ({len(flat_rows)} bản ghi, {len(grouped)} chỉ báo).")
    return compact_series
