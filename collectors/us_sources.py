"""Public US market data with provider-specific series IDs."""
from __future__ import annotations

import csv
import io
import math
import time
import xml.etree.ElementTree as ET
from datetime import date
from urllib.parse import urlencode

import requests
import xlrd

from collectors.market_api import HEADERS, preserve_or_unavailable, compute_freshness

TREASURY = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
EIA = "https://www.eia.gov/dnav/pet/hist_xls/RBRTEd.xls"
H10 = "https://www.federalreserve.gov/datadownload/Output.aspx"
H10_CODE = "JRXWTFB_N.B"

SPECS = {
    "treasury_2y": ("U.S. Treasury 2Y par yield", "global", "%", "đpt"),
    "treasury_10y": ("U.S. Treasury 10Y par yield", "global", "%", "đpt"),
    "treasury_spread_10y_2y": ("U.S. Treasury 10Y–2Y par yield spread", "global", "%", "đpt"),
    "eia_brent_spot": ("Brent spot FOB châu Âu (EIA)", "commodity", "USD/thùng", "%"),
    "fed_h10_broad_usd": ("Fed H.10 Nominal Broad Dollar Index", "fx", "điểm", "%"),
}


def number(value):
    try:
        result = float(value)
    except (ValueError, TypeError):
        return None
    return result if math.isfinite(result) else None


def parse_treasury(content: bytes, as_of: date) -> dict:
    yields = {"treasury_2y": {}, "treasury_10y": {}, "treasury_spread_10y_2y": {}}
    atom = "{http://www.w3.org/2005/Atom}"
    fields = "{http://schemas.microsoft.com/ado/2007/08/dataservices}"
    metadata = "{http://schemas.microsoft.com/ado/2007/08/dataservices/metadata}"
    root = ET.fromstring(content)
    if root.tag != atom + "feed":
        raise ValueError("Expected Treasury Atom feed")
    for properties in root.findall(f".//{metadata}properties"):
        obs = date.fromisoformat(properties.findtext(fields + "NEW_DATE", "")[:10])
        if obs > as_of:
            continue
        two = number(properties.findtext(fields + "BC_2YEAR"))
        ten = number(properties.findtext(fields + "BC_10YEAR"))
        if two is not None:
            yields["treasury_2y"][obs] = two
        if ten is not None:
            yields["treasury_10y"][obs] = ten
        if two is not None and ten is not None:
            yields["treasury_spread_10y_2y"][obs] = round(ten - two, 4)
    return yields


def parse_eia(content: bytes, as_of: date) -> dict:
    book = xlrd.open_workbook(file_contents=content, on_demand=True)
    try:
        sheet = book.sheet_by_name("Data 1")
        for col in range(1, sheet.ncols):
            if sheet.cell_value(1, col) != "RBRTE":
                continue
            rows = {}
            for row in range(3, sheet.nrows):
                if sheet.cell_type(row, 0) != xlrd.XL_CELL_DATE:
                    continue
                obs = xlrd.xldate_as_datetime(sheet.cell_value(row, 0), book.datemode).date()
                value = number(sheet.cell_value(row, col))
                if obs <= as_of and value is not None:
                    rows[obs] = value
            return {"eia_brent_spot": rows}
        raise ValueError("Missing EIA RBRTE column")
    finally:
        book.release_resources()


def parse_h10(content: bytes, as_of: date) -> dict:
    rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    header = next((i for i, row in enumerate(rows) if row and row[0] == "Time Period"), None)
    if header is None:
        raise ValueError("Missing H.10 time header")
    cols = [i for i, key in enumerate(rows[header]) if key.strip() in {H10_CODE, f"H10/H10/{H10_CODE}"}]
    if len(cols) != 1:
        raise ValueError("Missing or ambiguous H.10 Nominal Broad Dollar Index")
    col = cols[0]
    obs_values = {}
    for row in rows[header + 1:]:
        if len(row) <= col:
            continue
        obs = date.fromisoformat(row[0])
        value = number(row[col])
        if obs <= as_of and value is not None:
            obs_values[obs] = value
    return {"fed_h10_broad_usd": obs_values}


def collect_us_source(provider, ids, url, params, parser, previous, fetched_at):
    as_of = date.fromisoformat(fetched_at[:10])
    status = None
    series = {}
    started = time.monotonic()
    error = None
    requests_params = [params]
    if url == TREASURY and as_of.month == 1 and as_of.day <= 7:
        requests_params.append({**params, "field_tdr_date_value": as_of.year - 1})
    for query in requests_params:
        try:
            response = requests.get(url, params=query, headers=HEADERS, timeout=(3, 7))
            status = response.status_code
            response.raise_for_status()
            for key, points in parser(response.content, as_of).items():
                series.setdefault(key, {}).update(points)
        except (requests.RequestException, ValueError, ET.ParseError, xlrd.XLRDError) as exc:
            error = f"HTTP {status}" if isinstance(exc, requests.HTTPError) else type(exc).__name__

    results = {}
    for ind_id in ids:
        name, pillar, unit, change_unit = SPECS[ind_id]
        spec = {
            "id": ind_id, "name": name, "pillar": pillar, "frequency": "daily",
            "unit": unit, "change_unit": change_unit, "source_name": provider,
            "source_url": f"{url}?{urlencode(params)}" if params else url,
            "methodology_version": f"{ind_id}:1",
        }
        points = sorted(series.get(ind_id, {}).items())
        kept = preserve_or_unavailable(spec, previous, fetched_at)
        # A cached response or an incomplete release cannot replace a newer observation.
        if not points or points[-1][0].isoformat() < (kept.get("observation_date") or ""):
            results[ind_id] = kept
            continue
        obs, val = points[-1]
        prior = points[-2][1] if len(points) > 1 else None
        change = None
        if prior is not None:
            if change_unit == "%":
                change = round((val / prior - 1) * 100, 4) if prior != 0 else None
            else:
                change = round(val - prior, 4)
        results[ind_id] = {
            **spec, "value": val, "previous_value": prior, "change": change,
            "observation_date": obs.isoformat(), "fetched_at": fetched_at,
            "freshness_status": compute_freshness(obs.isoformat(), "daily", reference_date=as_of),
            "fetch_status": "LIVE", "signal": "neutral", "sensitive_sectors": [],
        }
    missing = [key for key, rec in results.items() if rec.get("fetch_status") != "LIVE"]
    return results, {
        "url": url, "http_status": status, "ok": len(ids) - len(missing), "total": len(ids),
        "failed_series": missing, "error": error or ("EMPTY_OR_OLDER_SERIES" if missing else None),
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }
