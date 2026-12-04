"""Assemble and verify one self-consistent public Pages artifact."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from datetime import date
from pathlib import Path
from shutil import copy2
from urllib.parse import quote
from urllib.request import urlopen

REQUIRED = (
    "index.html", "assets/app.js", "assets/styles.css", "config/factors.json",
    "config/transmission_matrix.json", "data/macro_latest.json", "data/history/indicators_history.csv",
)
OPTIONAL = (
    "data/market_valuation_latest.json", "data/history/valuation_history.csv",
    "data/history/valuation_standardized_daily.csv",
)


def strict_json(data: bytes):
    def reject(token):
        raise ValueError(f"Invalid JSON numeric constant: {token}")
    return json.loads(data, parse_constant=reject)


def validate_snapshot(snapshot: dict) -> None:
    if snapshot["schema_version"] != "2.5" or not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{6}", snapshot["snapshot_id"]):
        raise ValueError("Invalid snapshot version or ID")
    records = snapshot["indicators"]
    if not isinstance(records, list) or len({rec["id"] for rec in records}) != len(records):
        raise ValueError("Invalid or duplicate indicator IDs")
    valid_count = 0
    for rec in records:
        if rec["value"] is not None:
            if type(rec["value"]) not in (int, float) or not math.isfinite(rec["value"]):
                raise ValueError(f"Invalid indicator value: {rec['id']}")
            try:
                date.fromisoformat(rec["observation_date"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Missing or invalid observation date: {rec['id']}") from exc
            valid_count += 1
    if not valid_count:
        raise ValueError("Snapshot has no usable observations")
    meta = snapshot["meta"]
    if meta["data_status"] not in {"OK", "DEGRADED"} or bool(meta["degraded_reasons"]) != (meta["data_status"] == "DEGRADED"):
        raise ValueError("Inconsistent data health")
    if not isinstance(snapshot["transmission"]["observed"]["sectors"], list) or not snapshot["transmission"]["observed"]["sectors"]:
        raise ValueError("Missing sector results")
    if not isinstance(snapshot["news"], list) or not isinstance(snapshot["daily_brief"], list):
        raise ValueError("Invalid news or brief")


def build(root: Path, site: Path) -> dict:
    if site.exists() and any(site.iterdir()):
        raise ValueError("Use an empty Pages staging directory")
    references = root / "data/history/reference"
    paths = list(REQUIRED)
    paths.extend(p for p in OPTIONAL if (root / p).is_file())
    paths.extend(p.relative_to(root).as_posix() for p in sorted(references.glob("*.csv")))
    contents = {name: (root / name).read_bytes() for name in paths}
    snapshot = strict_json(contents["data/macro_latest.json"])
    validate_snapshot(snapshot)
    if "data/market_valuation_latest.json" in contents:
        valuation = strict_json(contents["data/market_valuation_latest.json"])
        if snapshot["market_valuation"] != valuation:
            raise ValueError("Valuation payload differs from the snapshot")
    for key, collection in (("factors", "factors"), ("transmission_matrix", "sectors")):
        config = strict_json(contents[f"config/{key}.json"])
        if not isinstance(config[collection], list) or not config[collection]:
            raise ValueError(f"Invalid {key} config")
    manifest = {
        "snapshot_id": snapshot["snapshot_id"], "schema_version": snapshot["schema_version"],
        "data_status": snapshot["meta"]["data_status"],
        "files": {name: hashlib.sha256(blob).hexdigest() for name, blob in contents.items()},
    }
    for name in paths:
        target = site / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copy2(root / name, target)
    (site / ".nojekyll").touch()
    (site / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    verify(lambda name: (site / name).read_bytes(), manifest["snapshot_id"])
    return manifest


def verify(read, expected_id: str, expected_manifest_hash: str | None = None) -> dict:
    raw_manifest = read("manifest.json")
    if expected_manifest_hash and hashlib.sha256(raw_manifest).hexdigest() != expected_manifest_hash:
        raise ValueError("Unexpected manifest checksum")
    manifest = strict_json(raw_manifest)
    if manifest["snapshot_id"] != expected_id or not set(REQUIRED).issubset(manifest["files"]):
        raise ValueError("Unexpected manifest snapshot ID or missing required files")
    for name, checksum in manifest["files"].items():
        if name not in (*REQUIRED, *OPTIONAL) and not re.fullmatch(r"data/history/reference/[\w.-]+\.csv", name):
            raise ValueError("Unexpected manifest path")
        data = read(name)
        if hashlib.sha256(data).hexdigest() != checksum:
            raise ValueError(f"Unexpected checksum: {name}")
        if name == "data/macro_latest.json":
            snapshot = strict_json(data)
            validate_snapshot(snapshot)
            if (snapshot["snapshot_id"], snapshot["schema_version"], snapshot["meta"]["data_status"]) != (
                expected_id, manifest["schema_version"], manifest["data_status"]
            ):
                raise ValueError("Snapshot and manifest metadata differ")
    return manifest


def main():
    args = argparse.ArgumentParser()
    sub = args.add_subparsers(dest="command", required=True)
    stage = sub.add_parser("build")
    stage.add_argument("site", type=Path)
    remote = sub.add_parser("verify")
    remote.add_argument("url")
    remote.add_argument("snapshot_id")
    remote.add_argument("manifest_sha256")
    options = args.parse_args()
    if options.command == "build":
        manifest = build(Path.cwd(), options.site)
    else:
        def read_remote(name):
            url = f"{options.url.rstrip('/')}/{quote(name)}?snapshot={options.snapshot_id}"
            with urlopen(url, timeout=8) as response:
                return response.read()
        manifest = verify(read_remote, options.snapshot_id, options.manifest_sha256)
    print(f'{manifest["snapshot_id"]} {manifest["data_status"]} · {len(manifest["files"])} files')


if __name__ == "__main__":
    main()
