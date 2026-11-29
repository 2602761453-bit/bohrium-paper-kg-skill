#!/usr/bin/env python3
"""End-to-end tamper test for evidence re-read validation.

Picks one curated edge (default R0002: DenseNet compares_with ResNet), then
mutates only the candidate JSON (never the source PDF) in four ways:

  1. quote word change          -> quote_not_found, edge dropped
  2. bbox shifted +5 pt         -> IoU in downgrade band, edge dropped
  3. bbox shifted +50 pt        -> bbox_mismatch, edge dropped
  4. page changed to 999        -> page_out_of_range, edge dropped

The validator is invoked as a subprocess so this exercises the real CLI path.
Exit code is non-zero if any expected rejection fails.
"""
from __future__ import annotations

import argparse
import copy
import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent


def find_edge(data: dict, edge_id: str) -> dict:
    for e in data.get("edges", []):
        if e.get("id") == edge_id:
            return e
    raise SystemExit(f"edge {edge_id} not found in candidates")


def run_validator(candidates_path: pathlib.Path, index_path: pathlib.Path, work_dir: pathlib.Path, tag: str):
    out = work_dir / f"tamper_{tag}_validated.json"
    report = work_dir / f"tamper_{tag}_report.json"
    cmd = [
        sys.executable,
        str(SCRIPT_DIR / "validate_evidence.py"),
        "--candidates",
        str(candidates_path),
        "--index",
        str(index_path),
        "--out",
        str(out),
        "--report",
        str(report),
        "--work-dir",
        str(work_dir),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(SCRIPT_DIR))
    if proc.returncode != 0:
        raise RuntimeError(f"validator failed for {tag}: {proc.stderr}")
    return common.load_json(out), common.load_json(report)


def shift_bbox(edge: dict, dx: float, dy: float) -> None:
    for ev in edge["evidence"]:
        loc = ev.get("location") or {}
        bbox = loc.get("bbox")
        if bbox:
            loc["bbox"] = [round(v + (dx if i % 2 == 0 else dy), 3) for i, v in enumerate(bbox)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--edge-id", default="R0002")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    base = common.load_json(args.candidates)
    index_path = pathlib.Path(args.index)
    work_dir = pathlib.Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    target = find_edge(base, args.edge_id)
    ev = target["evidence"][0]

    cases = [
        {
            "name": "quote_word_change",
            "expect_status": "rejected",
            "expect_reason": "quote_not_found",
            "mutate": lambda edge: edge["evidence"][0].update(
                {"quote": edge["evidence"][0]["quote"].replace("major difference", "minor similarity")}
            ),
        },
        {
            "name": "bbox_shift_5pt_downgrade",
            "expect_status": "downgraded",
            "expect_reason": "bbox_mismatch",
            "mutate": lambda edge: shift_bbox(edge, 5, 5),
        },
        {
            "name": "bbox_shift_50pt_reject",
            "expect_status": "rejected",
            "expect_reason": "bbox_mismatch",
            "mutate": lambda edge: shift_bbox(edge, 50, 50),
        },
        {
            "name": "page_999",
            "expect_status": "rejected",
            "expect_reason": "page_out_of_range",
            "mutate": lambda edge: edge["evidence"][0]["location"].update({"page": 999}),
        },
    ]

    results = []
    all_passed = True
    for case in cases:
        data = copy.deepcopy(base)
        edge = find_edge(data, args.edge_id)
        case["mutate"](edge)
        cand_path = work_dir / f"tamper_{case['name']}_candidates.json"
        common.save_json(cand_path, data)
        validated, report = run_validator(cand_path, index_path, work_dir, case["name"])

        kept = any(e["id"] == args.edge_id for e in validated.get("edges", []))
        edge_items = [
            it
            for it in report.get("items", [])
            if it.get("item_id") == args.edge_id and it.get("status") != "verified"
        ]
        status_ok = any(it.get("status") == case["expect_status"] for it in edge_items)
        reason_ok = any(it.get("reason_code") == case["expect_reason"] for it in edge_items)
        # The evidence ID is preserved in the report.
        ev_ids = [it.get("evidence_id") for it in edge_items]
        passed = (not kept) and status_ok and reason_ok and ev.get("evidence_id") in ev_ids
        all_passed = all_passed and passed
        results.append(
            {
                "case": case["name"],
                "expected_status": case["expect_status"],
                "expected_reason": case["expect_reason"],
                "edge_kept": kept,
                "observed": edge_items,
                "passed": passed,
            }
        )
        print(
            f"{'PASS' if passed else 'FAIL'} {case['name']}: kept={kept} "
            f"observed={[(it.get('status'), it.get('reason_code'), it.get('bbox_iou')) for it in edge_items]}"
        )

    # Sanity: an untampered edge must still survive.
    keep_id = "R0001"
    validated, _ = run_validator(pathlib.Path(args.candidates), index_path, work_dir, "control")
    control_kept = any(e["id"] == keep_id for e in validated.get("edges", []))
    results.append(
        {
            "case": "control_untampered",
            "expected_status": "verified",
            "expected_reason": None,
            "edge_kept": control_kept,
            "observed": [{"edge_id": keep_id, "kept": control_kept}],
            "passed": control_kept,
        }
    )
    all_passed = all_passed and control_kept
    print(f"{'PASS' if control_kept else 'FAIL'} control_untampered: {keep_id} kept={control_kept}")

    out = {
        "generated_at": common.now_iso(),
        "candidates": str(pathlib.Path(args.candidates).resolve()),
        "index": str(index_path.resolve()),
        "edge_id": args.edge_id,
        "edge_signature": {
            "source": target.get("source"),
            "relation": target.get("relation"),
            "target": target.get("target"),
            "evidence_id": ev.get("evidence_id"),
            "quote": ev.get("quote"),
        },
        "cases": results,
        "all_passed": all_passed,
    }
    common.save_json(args.out, out)
    print(f"wrote {args.out} all_passed={all_passed}")
    raise SystemExit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
