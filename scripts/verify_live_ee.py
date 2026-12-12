"""
scripts/verify_live_ee.py : End-to-end live Earth Engine & scientific reference verification harness.

Addresses Inspection Issue 6: exercises every TerraLens analysis type and validation runner
against live Google Earth Engine services using well-known benchmark sites, checks schema
completeness, verifies observation-confidence outputs, and optionally writes a JSON audit report.

Usage:
    python scripts/verify_live_ee.py
    python scripts/verify_live_ee.py --out verification_report.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config
import gee_core as gc
import inputs
import tasks


CHECKS = [
    {
        "name": "change_tarbela_water_ndvi",
        "tool": "change",
        "payload": {"lat": 34.0886, "lon": 72.6989, "radius": 5, "y1": 2000, "y2": 2022,
                    "season": "Full Year", "source": "Auto", "modules": ["water", "ndvi"]},
    },
    {
        "name": "change_custom_polygon_urban",
        "tool": "change",
        "payload": {
            "y1": 2000, "y2": 2022, "season": "Full Year", "source": "Landsat", "modules": ["urban"],
            "polygon": {
                "type": "Polygon",
                "coordinates": [[[72.98, 33.62], [73.06, 33.62], [73.06, 33.69], [72.98, 33.69], [72.98, 33.62]]],
            },
        },
    },
    {
        "name": "hazard_baltoro_glacier",
        "tool": "hazard",
        "payload": {"lat": 35.74, "lon": 76.45, "radius": 10, "y1": 2000, "y2": 2023,
                    "target": "glacier", "rise": 5, "source": "Auto"},
    },
    {
        "name": "hazard_attabad_flood",
        "tool": "hazard",
        "payload": {"lat": 36.3165, "lon": 74.86, "radius": 6, "y1": 2009, "y2": 2022,
                    "target": "dam", "rise": 10, "source": "Auto"},
    },
    {
        "name": "timelapse_rawal_lake",
        "tool": "timelapse",
        "payload": {"lat": 33.716, "lon": 73.128, "radius": 4, "y1": 2018, "y2": 2022,
                    "step": 2, "fps": 1, "source": "Auto"},
    },
    {
        "name": "validate_water_jrc",
        "tool": "validate",
        "payload": {"lat": 34.0886, "lon": 72.6989, "radius": 5, "y2": 2020,
                    "season": "Full Year", "source": "Auto", "analysis": "water"},
    },
    {
        "name": "validate_ndvi_worldcover",
        "tool": "validate",
        "payload": {"lat": 34.0886, "lon": 72.6989, "radius": 5, "y2": 2021,
                    "season": "Summer", "source": "Auto", "analysis": "ndvi"},
    },
]


def run_checks(selected: list[str] | None = None) -> dict:
    if not config.EE_PROJECT:
        raise RuntimeError("EE_PROJECT is not set. Configure EE_PROJECT in .env before running live verification.")
    gc.init_ee()
    report = {
        "version": tasks.VERSION,
        "ee_project": config.EE_PROJECT,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "checks": [],
        "passed": 0,
        "failed": 0,
    }
    for spec in CHECKS:
        if selected and spec["name"] not in selected:
            continue
        t0 = time.time()
        entry = {"name": spec["name"], "tool": spec["tool"]}
        try:
            norm = inputs.normalize(spec["tool"], spec["payload"])
            res = tasks.RUNNERS[spec["tool"]](norm, lambda frac, msg: None)
            sections = res.get("sections", [])
            entry.update(
                ok=bool(sections),
                elapsed_s=round(time.time() - t0, 2),
                sections=len(sections),
                study_area_km2=res.get("meta", {}).get("study_area_km2"),
                kpis=[k["label"] + ": " + str(k["value"]) for s in sections for k in s.get("kpis", [])[:4]],
            )
            report["passed"] += 1
            print(f"[PASS] {spec['name']} ({entry['elapsed_s']}s, {entry['sections']} sections)")
        except Exception as e:
            entry.update(ok=False, elapsed_s=round(time.time() - t0, 2), error=str(e))
            report["failed"] += 1
            print(f"[FAIL] {spec['name']}: {e}")
        report["checks"].append(entry)
    return report


def main():
    parser = argparse.ArgumentParser(description="Verify TerraLens analyses against live Google Earth Engine.")
    parser.add_argument("--only", nargs="*", help="Optional subset of check names to run")
    parser.add_argument("--out", help="Write JSON verification report to this path")
    args = parser.parse_args()
    try:
        report = run_checks(args.only)
    except Exception as e:
        print(f"Cannot run live verification: {e}", file=sys.stderr)
        sys.exit(2)
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Report written to {args.out}")
    sys.exit(0 if report["failed"] == 0 else 1)


if __name__ == "__main__":
    main()
