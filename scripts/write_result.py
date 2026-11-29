#!/usr/bin/env python3
"""Write the case-level result.json envelope from graph/queries/validation.

Example:
  python scripts/write_result.py --graph ../work/graph.json \
      --queries ../work/queries.json --validation ../work/validation_report.json \
      --case-id case-001 --status success --out ../work/result.json
"""
from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", required=True)
    ap.add_argument("--queries", required=True)
    ap.add_argument("--validation", required=True)
    ap.add_argument("--case-id", required=True)
    ap.add_argument("--status", choices=["success", "partial", "failed"], default="success")
    ap.add_argument("--out", required=True)
    ap.add_argument("--extra", default=None, help="JSON file with extra output_contract fields")
    ap.add_argument("--uncertainty", default=None, help="JSON file with unreported/conflicts lists")
    args = ap.parse_args()

    graph = common.load_json(args.graph)
    queries = common.load_json(args.queries)
    validation = common.load_json(args.validation)
    extra = common.load_json(args.extra) if args.extra else {}
    user_unc = common.load_json(args.uncertainty) if args.uncertainty else {}

    quarantine_reasons: dict[str, int] = {}
    for q in graph.get("quarantine", []):
        code = q.get("reason_code", "unknown")
        quarantine_reasons[code] = quarantine_reasons.get(code, 0) + 1

    conflicts = [
        f"{r['canonical_name']} vs {', '.join(r['merged_names'])} ({', '.join(b['code'] for b in r['basis'])})"
        for r in graph.get("merge_records", [])
        if r.get("decision") == "keep_separate"
    ]
    sources = [
        {
            "paper_id": p.get("paper_id"),
            "title": p.get("title"),
            "path": p.get("source_path"),
            "sha256": p.get("source_sha256"),
        }
        for p in graph.get("corpus", {}).get("papers", [])
    ]
    no_pdf_pages = all(p.get("input_mode") != "pdf" for p in graph.get("corpus", {}).get("papers", []))

    result = {
        **extra,
        "case_id": args.case_id,
        "status": args.status,
        "graph_path": str(pathlib.Path(args.graph).name),
        "queries_path": str(pathlib.Path(args.queries).name),
        "validation_path": str(pathlib.Path(args.validation).name),
        "summary": {
            "papers": graph.get("stats", {}).get("papers"),
            "nodes": graph.get("stats", {}).get("nodes"),
            "edges": graph.get("stats", {}).get("edges"),
            "shared_entities": sum(
                1 for n in graph.get("nodes", []) if len(n.get("paper_ids", [])) >= 2
            ),
            "merge_records": graph.get("stats", {}).get("merge_records"),
            "queries_executed": len(queries.get("queries", [])),
            "evidence_verified": validation.get("summary", {}).get("evidence_verified"),
            "evidence_rejected": validation.get("summary", {}).get("evidence_rejected"),
        },
        "uncertainty": {
            "unreported": user_unc.get("unreported", []),
            "conflicts": conflicts + list(user_unc.get("conflicts", [])),
            "quarantine_reasons": quarantine_reasons,
            "no_pdf_pages": no_pdf_pages,
        },
        "sources": sources,
    }
    if args.status == "partial" and not result["uncertainty"]["unreported"]:
        result["uncertainty"]["unreported"] = [
            "partial result: see validation report and quarantine for unprocessed/uncertain items"
        ]
    common.save_json(args.out, result)
    print(f"wrote {args.out} status={args.status}")


if __name__ == "__main__":
    main()
