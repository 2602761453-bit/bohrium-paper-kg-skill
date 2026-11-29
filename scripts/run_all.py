#!/usr/bin/env python3
"""End-to-end runner: candidates -> validate -> align -> graph -> queries -> schema.

Example (PDF):
  python run_all.py --index ../work/corpus_index.json \
      --curated examples/curated_candidates.json \
      --manifest ../../papers/corpus_manifest.json \
      --work ../work --graph ../work/graph.json --queries ../work/queries.json

Example (JATS):
  python run_all.py --index ../work/jats_index.json \
      --curated examples/jats_mini/candidates.json \
      --work ../work/jats --graph ../work/jats/jats_graph.json
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent


def run(args: list[str]) -> None:
    print("$", " ".join(str(a) for a in args))
    proc = subprocess.run([sys.executable] + [str(a) for a in args], capture_output=True, text=True, cwd=str(SCRIPT_DIR))
    if proc.stdout.strip():
        print(proc.stdout.strip())
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        raise SystemExit(proc.returncode)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", required=True)
    ap.add_argument("--curated", required=True)
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--work", required=True)
    ap.add_argument("--graph", required=True)
    ap.add_argument("--queries", required=True)
    ap.add_argument("--schema", default=str(SCRIPT_DIR.parent / "references" / "graph_schema.json"))
    ap.add_argument("--result", default=None, help="optional result.json output path")
    ap.add_argument("--case-id", default="case", help="case id used when --result is set")
    ap.add_argument("--status", choices=["success", "partial", "failed"], default="success")
    args = ap.parse_args()

    work = pathlib.Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    candidates = work / "candidates.json"
    validated = work / "validated.json"
    report = work / "validation_report.json"
    aligned = work / "aligned.json"

    run([SCRIPT_DIR / "extract_candidates.py", "--index", args.index, "--mode", "curated", "--input", args.curated, "--out", candidates])
    run([SCRIPT_DIR / "validate_evidence.py", "--candidates", candidates, "--index", args.index, "--out", validated, "--report", report, "--work-dir", work])
    run([SCRIPT_DIR / "align_entities.py", "--validated", validated, "--out", aligned])

    build_cmd = [SCRIPT_DIR / "build_graph.py", "--aligned", aligned, "--validated", validated, "--index", args.index, "--out", args.graph]
    if args.manifest:
        build_cmd += ["--manifest", args.manifest]
    run(build_cmd)
    run([SCRIPT_DIR / "query_graph.py", "--graph", args.graph, "--all", "--out", args.queries, "--quiet"])
    run([SCRIPT_DIR / "validate_schema.py", "--schema", args.schema, "--graph", args.graph])
    if args.result:
        run(
            [
                SCRIPT_DIR / "write_result.py",
                "--graph",
                args.graph,
                "--queries",
                args.queries,
                "--validation",
                report,
                "--case-id",
                args.case_id,
                "--status",
                args.status,
                "--out",
                args.result,
            ]
        )
    print("OK:", args.graph)


if __name__ == "__main__":
    main()
