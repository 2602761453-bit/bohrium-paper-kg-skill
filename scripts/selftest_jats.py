#!/usr/bin/env python3
"""Self-test for the JATS/paragraph evidence mode.

Builds the synthetic mini corpus end-to-end, asserts that every evidence
location is paragraph-based (page/bbox must be null), then tampers a page+bbox
claim and a quote to prove both are rejected.
"""
from __future__ import annotations

import argparse
import copy
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent


def run(args: list[str]) -> None:
    proc = subprocess.run([sys.executable] + args, capture_output=True, text=True, cwd=str(SCRIPT_DIR))
    if proc.returncode != 0:
        raise RuntimeError(f"command failed: {args}\nstdout={proc.stdout}\nstderr={proc.stderr}")


def run_validator(candidates: pathlib.Path, index: pathlib.Path, work: pathlib.Path, tag: str):
    out = work / f"jats_{tag}_validated.json"
    report = work / f"jats_{tag}_report.json"
    run(
        [
            str(SCRIPT_DIR / "validate_evidence.py"),
            "--candidates",
            str(candidates),
            "--index",
            str(index),
            "--out",
            str(out),
            "--report",
            str(report),
            "--work-dir",
            str(work),
        ]
    )
    return common.load_json(out), common.load_json(report)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    work = pathlib.Path(args.work_dir)
    work.mkdir(parents=True, exist_ok=True)
    fixture = SCRIPT_DIR.parent / "examples" / "jats_mini" / "corpus.json"
    cand = SCRIPT_DIR.parent / "examples" / "jats_mini" / "candidates.json"
    index = work / "jats_index.json"
    candidates = work / "jats_candidates.json"
    validated = work / "jats_validated.json"
    report = work / "jats_validation_report.json"
    aligned = work / "jats_aligned.json"
    graph = work / "jats_graph.json"
    queries = work / "jats_queries.json"

    run([str(SCRIPT_DIR / "prepare_corpus.py"), "--jats", str(fixture), "--out", str(index), "--work-dir", str(work)])
    run(
        [
            str(SCRIPT_DIR / "extract_candidates.py"),
            "--index",
            str(index),
            "--mode",
            "curated",
            "--input",
            str(cand),
            "--out",
            str(candidates),
        ]
    )
    run(
        [
            str(SCRIPT_DIR / "validate_evidence.py"),
            "--candidates",
            str(candidates),
            "--index",
            str(index),
            "--out",
            str(validated),
            "--report",
            str(report),
            "--work-dir",
            str(work),
        ]
    )
    run([str(SCRIPT_DIR / "align_entities.py"), "--validated", str(validated), "--out", str(aligned)])
    run(
        [
            str(SCRIPT_DIR / "build_graph.py"),
            "--aligned",
            str(aligned),
            "--validated",
            str(validated),
            "--index",
            str(index),
            "--out",
            str(graph),
        ]
    )
    run([str(SCRIPT_DIR / "query_graph.py"), "--graph", str(graph), "--all", "--out", str(queries)])

    v = common.load_json(validated)
    g = common.load_json(graph)

    checks = []
    locs = [e.get("location", {}) for n in v["nodes"] for e in n["evidence"]] + [
        e.get("location", {}) for edge in v["edges"] for e in edge["evidence"]
    ]
    checks.append(("all_nodes_edges_kept", len(v["nodes"]) == 10 and len(v["edges"]) == 6, f"{len(v['nodes'])} nodes, {len(v['edges'])} edges"))
    checks.append(("no_pdf_page", all(loc.get("page") is None for loc in locs), "page must be null"))
    checks.append(("no_pdf_bbox", all(loc.get("bbox") is None for loc in locs), "bbox must be null"))
    checks.append(("paragraph_ids_present", all(loc.get("paragraph_id") for loc in locs), "paragraph_id required"))

    merged = {r["canonical_name"]: r["merged_names"] for r in g["merge_records"] if r["decision"] == "merge"}
    checks.append(("densenet_alias_merge", "Dense Convolutional Network" in merged.get("DenseNet", []), str(merged)))
    checks.append(("resnet_alias_merge", "Residual Networks" in merged.get("ResNet", []), str(merged)))

    # Tamper 1: claim a PDF page + bbox in text mode.
    tampered = copy.deepcopy(common.load_json(candidates))
    edge = next(e for e in tampered["edges"] if e["id"] == "R0001")
    edge["evidence"][0]["location"]["page"] = 1
    edge["evidence"][0]["location"]["bbox"] = [0, 0, 1, 1]
    tampered_path = work / "jats_tampered_page.json"
    common.save_json(tampered_path, tampered)
    tv, tr = run_validator(tampered_path, index, work, "tampered_page")
    kept = any(e["id"] == "R0001" for e in tv["edges"])
    items = [it for it in tr["items"] if it.get("item_id") == "R0001"]
    checks.append(
        (
            "text_mode_rejects_page_bbox",
            (not kept) and any(it.get("reason_code") == "unsupported_location" for it in items),
            f"kept={kept} items={[(it.get('status'), it.get('reason_code')) for it in items]}",
        )
    )

    # Tamper 2: change the quote.
    tampered2 = copy.deepcopy(common.load_json(candidates))
    edge2 = next(e for e in tampered2["edges"] if e["id"] == "R0001")
    edge2["evidence"][0]["quote"] = edge2["evidence"][0]["quote"].replace("lower error rates", "higher error rates")
    tampered2_path = work / "jats_tampered_quote.json"
    common.save_json(tampered2_path, tampered2)
    tv2, tr2 = run_validator(tampered2_path, index, work, "tampered_quote")
    kept2 = any(e["id"] == "R0001" for e in tv2["edges"])
    items2 = [it for it in tr2["items"] if it.get("item_id") == "R0001"]
    checks.append(
        (
            "text_mode_rejects_bad_quote",
            (not kept2) and any(it.get("reason_code") == "quote_not_found" for it in items2),
            f"kept={kept2} items={[(it.get('status'), it.get('reason_code')) for it in items2]}",
        )
    )

    all_passed = all(c[1] for c in checks)
    out = {
        "generated_at": common.now_iso(),
        "fixture": str(fixture),
        "checks": [{"name": n, "passed": p, "detail": d} for n, p, d in checks],
        "all_passed": all_passed,
    }
    common.save_json(args.out, out)
    for n, p, d in checks:
        print(f"{'PASS' if p else 'FAIL'} {n}: {d}")
    print(f"wrote {args.out} all_passed={all_passed}")
    raise SystemExit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
