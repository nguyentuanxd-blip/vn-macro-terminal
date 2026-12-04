"""Stage 1 acceptance tests for source failure, provenance and Pages publication."""
import hashlib
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

import fetch_macro_daily as pipeline
from collectors import market_api, rss_collector, us_sources
from core import ai_synthesizer
from scripts.pages_artifact import build, verify

STAMP = "2026-12-04T07:37:00+07:00"


def response(content, status=200):
    result = requests.Response()
    result.status_code = status
    result.url = "https://fixture.example/data"
    result.encoding = "utf-8"
    result._content = content.encode()
    return result


def treasury_xml():
    return """<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"
      xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">
      <entry><m:properties><d:NEW_DATE>2026-12-02T00:00:00</d:NEW_DATE>
         <d:BC_2YEAR>4.0</d:BC_2YEAR><d:BC_10YEAR>4.0</d:BC_10YEAR></m:properties></entry>
      <entry><m:properties><d:NEW_DATE>2026-12-03T00:00:00</d:NEW_DATE>
         <d:BC_2YEAR m:null="true"/><d:BC_10YEAR>5.00</d:BC_10YEAR></m:properties></entry>
      </feed>"""


def test_treasury_only_pairs_matching_observations_and_preserves_real_zero(monkeypatch):
    monkeypatch.setattr(requests, "get", lambda *_a, **_kw: response(treasury_xml()))
    records, health = us_sources.collect_us_source(
        "U.S. Treasury", ("treasury_2y", "treasury_10y", "treasury_spread_10y_2y"),
        us_sources.TREASURY, {}, us_sources.parse_treasury, {}, STAMP,
    )
    assert health["ok"] == 3
    assert records["treasury_10y"]["observation_date"] == "2026-12-03"
    assert records["treasury_spread_10y_2y"]["observation_date"] == "2026-12-02"
    assert records["treasury_spread_10y_2y"]["value"] == 0.0
    assert records["treasury_spread_10y_2y"]["change"] is None


@pytest.mark.parametrize("content", ["<html>Temporary error</html>", "date,incorrect\n2026-12-03,5.0"])
def test_fred_rejects_malformed_200_without_losing_lkg(monkeypatch, content):
    calls = []
    def fetch(*args, **kwargs):
        calls.append((args, kwargs))
        return response(content)
    monkeypatch.setattr(requests, "get", fetch)
    old = {
        "id": "fred_dgs10", "value": 5.0, "source_name": "FRED", "frequency": "daily",
        "observation_date": "2026-12-01", "fetched_at": "2026-12-02T07:30:00+07:00",
    }
    result, health = market_api.collect_fred({"fred_dgs10": old}, STAMP)
    assert len(calls) == 1
    assert health["http_status"] == 200 and health["ok"] == 0
    assert result["fred_dgs10"] == {**old, "fetch_status": "LAST_KNOWN_GOOD", "freshness_status": "FRESH", "last_attempt_at": STAMP}
    assert result["yield_spread_10y_2y"]["value"] is None


def test_fred_pairs_current_ingest_dates_only(monkeypatch):
    content = """observation_date,DGS10,DGS2,DTWEXBGS,DCOILBRENTEU
2026-12-01,4.2,4.1,120,98
2026-12-02,,4.2,121,99
2026-12-03,5.1,,,100
"""
    monkeypatch.setattr(requests, "get", lambda *_a, **_kw: response(content))
    result, health = market_api.collect_fred({}, STAMP)
    assert health["ok"] == 5
    spread = result["yield_spread_10y_2y"]
    assert spread["value"] == 0.1 and spread["observation_date"] == "2026-12-01"
    assert spread["previous_value"] is None


def test_h10_column_identity_and_future_dates():
    data = b"""Series Description,Nominal Broad Dollar Index,Other
Time Period,H10/H10/JRXWTFB_N.B,WRONG
2026-12-01,123.9,50
2026-12-05,124.0,51
"""
    assert us_sources.parse_h10(data, date(2026, 12, 4)) == {
        "fed_h10_broad_usd": {date(2026, 12, 1): 123.9}
    }
    with pytest.raises(ValueError):
        us_sources.parse_h10(data.replace(b"JRXWTFB_N.B", b"JRXWTFN_N.B"), date(2026, 12, 4))
    with pytest.raises(us_sources.xlrd.XLRDError):
        us_sources.parse_eia(b"<html>API error</html>", date(2026, 12, 4))


def test_eia_checks_series_and_observation_date(monkeypatch):
    class Sheet:
        nrows = 6
        ncols = 2

        def cell_value(self, row, col):
            if row == 1:
                return "RBRTE" if col == 1 else ""
            return {3: (46356, 98.28), 4: (46357, ""), 5: (46358, 99.5)}[row][col]

        def cell_type(self, _row, _col):
            return us_sources.xlrd.XL_CELL_DATE

    book = SimpleNamespace(
        datemode=0, sheet_by_name=lambda name: Sheet() if name == "Data 1" else None,
        release_resources=lambda: None,
    )
    monkeypatch.setattr(us_sources.xlrd, "open_workbook", lambda **_kwargs: book)
    origin = date(1899, 12, 30)
    cutoff = origin + timedelta(days=46357)
    assert us_sources.parse_eia(b"fixture", cutoff) == {
        "eia_brent_spot": {cutoff - timedelta(days=1): 98.28},
    }


def test_rss_reports_empty_and_404_separately(monkeypatch):
    def fetch(url, **kwargs):
        return response("<html/>", 404 if "gone" in url else 200)
    monkeypatch.setattr(requests, "get", fetch)
    for url, expected, code in (("https://example.com/gone", "ERROR", 404), ("https://example.com/empty", "EMPTY", 200)):
        news, health = rss_collector._fetch_feed("Example", url)
        assert news == [] and health["status"] == expected and health["http_status"] == code


def test_manual_only_replaces_unavailable_or_older_automatic_record():
    stale_auto = {"id": "x", "value": 1, "observation_date": "2026-11-01", "fetched_at": "2026-11-02T00:00:00+07:00"}
    manual = {"id": "x", "value": 0, "observation_date": "2026-12-02", "source_url": "https://example.org/release", "fetch_status": "MANUAL"}
    assert pipeline.merge_indicators({"x": stale_auto}, {"x": manual}, STAMP)["x"]["value"] == 0
    assert pipeline.merge_indicators({"x": stale_auto}, {"x": {**manual, "observation_date": None}}, STAMP)["x"]["value"] == 1
    assert pipeline.merge_indicators({"x": {**stale_auto, "observation_date": "2026-12-02"}}, {"x": manual}, STAMP)["x"]["value"] == 1


NEWS = {
    "news_id": "N001", "title": "NHNN công bố dữ liệu", "source": "NHNN",
    "link": "https://example.org/sbv", "published_at": "2026-12-04", "excerpt": "Công bố chính thức",
}


def mock_gemini(monkeypatch, answer):
    calls = []
    class Client:
        def __init__(self, **kwargs):
            assert kwargs["http_options"]["retry_options"]["attempts"] == 1
            self.models = SimpleNamespace(generate_content=self.call)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def call(self, **kwargs):
            calls.append(kwargs)
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(text=json.dumps(answer))

    monkeypatch.setenv("GEMINI_MODEL", "fixture-free-tier")
    monkeypatch.setenv("GEMINI_API_KEY", "fixture")
    monkeypatch.delenv("NO_AI", raising=False)
    monkeypatch.setattr(ai_synthesizer, "genai", SimpleNamespace(Client=Client))
    monkeypatch.setattr(ai_synthesizer, "types", SimpleNamespace(
        HttpOptions=dict, HttpRetryOptions=dict, GenerateContentConfig=dict,
    ))
    return calls


def test_gemini_cache_checks_evidence_url_and_discards_invented_numbers(tmp_path, monkeypatch):
    calls = mock_gemini(monkeypatch, {"news_ids": ["N999", "N001", "N001"], "daily_brief": ["GDP 99%"]})
    path = tmp_path / "ai.json"
    def run(news):
        return ai_synthesizer.synthesize_with_ai([], {}, {}, [news], path)
    primary = run(NEWS)
    assert primary["ai_status"] == "PRIMARY" and len(primary["news"]) == 1
    assert primary["news"][0]["link"] == NEWS["link"]
    assert "99%" not in json.dumps(primary)
    assert run(NEWS)["ai_status"] == "CACHED" and len(calls) == 1
    assert run({**NEWS, "link": NEWS["link"] + "-new"})["ai_status"] == "PRIMARY" and len(calls) == 2
    assert NEWS["link"] not in calls[0]["contents"]


def test_fred_timeout_ai_503_rss_404_publish_degraded_snapshot(tmp_path, monkeypatch):
    class Unavailable(Exception):
        code = 503

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(STAMP).astimezone(tz)

    calls = mock_gemini(monkeypatch, Unavailable())
    monkeypatch.setenv("MACRO_SCHEDULE", "37 0 * * *")
    monkeypatch.setattr(pipeline, "datetime", FixedDateTime)
    monkeypatch.setattr(pipeline, "now_iso_vn", lambda: STAMP)
    for name, path in {
        "SNAPSHOT_PATH": "data/macro_latest.json",
        "VALUATION_SNAPSHOT_PATH": "data/market_valuation_latest.json",
        "OVERRIDES_PATH": "data/manual_overrides.json",
        "HISTORY_CSV_PATH": "data/history/indicators_history.csv",
        "VALUATION_HISTORY_CSV_PATH": "data/history/valuation_history.csv",
        "AI_CACHE_PATH": "data/ai_cache.json",
    }.items():
        monkeypatch.setattr(pipeline, name, tmp_path / path)
    auto_health = {"ok": 1, "total": 1}
    stub_yahoo = {"id": "dxy", "value": 101.2, "frequency": "daily", "observation_date": "2026-12-03", "fetched_at": STAMP}
    monkeypatch.setattr(pipeline, "collect_yfinance", lambda *_a: ({"dxy": stub_yahoo}, auto_health))
    monkeypatch.setattr(pipeline, "collect_vietcombank", lambda *_a: ({}, auto_health))
    def valuation_error(**_kwargs):
        raise ValueError("No valuation input")
    monkeypatch.setattr(pipeline, "collect_all_valuation_inputs", valuation_error)
    monkeypatch.setattr(rss_collector, "GOOGLE_NEWS_TOPICS", [])
    monkeypatch.setattr(rss_collector, "OFFICIAL_RSS_FEEDS", [("gone", "https://example.org/404"), ("NHNN", NEWS["link"])])
    rss_xml = f'<rss version="2.0"><channel><title>NHNN</title><item><title>{NEWS["title"]}</title><link>{NEWS["link"]}</link></item></channel></rss>'
    def get(url, **_kwargs):
        if "fred.stlouisfed.org" in url:
            raise requests.ReadTimeout()
        if url == us_sources.TREASURY:
            return response(treasury_xml())
        if url == NEWS["link"]:
            return response(rss_xml)
        return response("", 404)
    monkeypatch.setattr(requests, "get", get)

    old = {"id": "fred_dgs10", "value": 4.7, "frequency": "daily", "observation_date": "2026-12-01", "fetched_at": "2026-12-01T22:00:00+07:00"}
    pipeline.SNAPSHOT_PATH.parent.mkdir()
    pipeline.SNAPSHOT_PATH.write_text(json.dumps({"indicators": [old]}), encoding="utf-8")
    snapshot = pipeline.run_pipeline()
    saved = {item["id"]: item for item in snapshot["indicators"]}
    assert saved["fred_dgs10"]["value"] == old["value"]
    assert saved["fred_dgs10"]["observation_date"] == old["observation_date"]
    assert saved["fred_dgs10"]["retrieved_at"] == old["fetched_at"]
    assert saved["fred_dgs10"]["fetch_status"] == "LAST_KNOWN_GOOD"
    assert saved["fred_dgs2"]["value"] is None
    assert snapshot["meta"]["run_slot"] == "07:37 ICT"
    assert snapshot["meta"]["data_status"] == "DEGRADED"
    assert {"fred", "rss"}.issubset(snapshot["meta"]["degraded_reasons"])
    assert snapshot["meta"]["ai_status"] == "RULE_BASED_FALLBACK" and len(calls) == 1
    assert snapshot["news"][0]["link"] == NEWS["link"]

    repo = Path(__file__).resolve().parents[1]
    for name in ("index.html", "assets/app.js", "assets/styles.css", "config/factors.json", "config/transmission_matrix.json"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((repo / name).read_bytes())
    site = tmp_path / "site"
    manifest = build(tmp_path, site)
    checksum = hashlib.sha256((site / "manifest.json").read_bytes()).hexdigest()
    assert manifest["data_status"] == "DEGRADED"
    reader = lambda name: (site / name).read_bytes()
    assert verify(reader, snapshot["snapshot_id"], checksum) == manifest
    (site / "assets/app.js").write_text("corrupt file", encoding="utf-8")
    with pytest.raises(ValueError, match="Unexpected checksum"):
        verify(reader, snapshot["snapshot_id"], checksum)
