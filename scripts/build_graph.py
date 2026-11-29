#!/usr/bin/env python3
"""Assemble the final graph.json from validated + aligned artifacts.

This step is intentionally strict: it refuses to emit a graph whose nodes or
edges violate the schema, the closed relation vocabulary, the endpoint-type
constraints, or the evidence-location rules.  It also merges in the corpus
manifest and the validation summary so every node/edge is traceable.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common

NODE_ID = re.compile(r"^N[0-9]{4,}$")
EDGE_ID = re.compile(r"^R[0-9]{4,}$")
MERGE_ID = re.compile(r"^M[0-9]{4,}$")
EVID_ID = re.compile(r"^E[0-9]{4,}$")


def check_evidence(ev: dict, pdf_mode: bool) -> list[str]:
    errs = []
    if not ev.get("verified"):
        errs.append("evidence not verified")
    if not EVID_ID.match(ev.get("evidence_id", "")):
        errs.append(f"bad evidence_id {ev.get('evidence_id')!r}")
    if len(common.norm_text(ev.get("quote", ""))) < 8:
        errs.append("quote too short")
    loc = ev.get("location") or {}
    if pdf_mode:
        if not isinstance(loc.get("page"), int):
            errs.append("pdf evidence missing page")
        bbox = loc.get("bbox")
        if not isinstance(bbox, list) or len(bbox) != 4:
            errs.append("pdf evidence missing 4-number bbox")
    else:
        if loc.get("page") is not None or loc.get("bbox") is not None:
            errs.append("text-mode evidence must not have page/bbox")
        if not loc.get("paragraph_id"):
            errs.append("text-mode evidence missing paragraph_id")
    return errs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--aligned", required=True)
    ap.add_argument("--validated", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    aligned = common.load_json(args.aligned)
    validated = common.load_json(args.validated)
    index = common.load_json(args.index)
    manifest = common.load_json(args.manifest) if args.manifest else {"papers": []}
    manifest_by_id = {p["paper_id"]: p for p in manifest.get("papers", [])}

    vocab = common.relation_index()
    entity_types = {t["name"] for t in common.load_json(common.CONFIG_DIR / "entity_types.json")["types"]}

    papers = []
    pdf_mode = True
    for p in index["papers"]:
        if p.get("input_mode") != "pdf":
            pdf_mode = False
        mrec = manifest_by_id.get(p["paper_id"], {})
        papers.append(
            {
                "paper_id": p["paper_id"],
                "title": p.get("title", ""),
                "authors": p.get("authors", []),
                "source_path": p.get("source_path", ""),
                "source_sha256": p.get("source_sha256", ""),
                "input_mode": p.get("input_mode", "pdf"),
                "license": mrec.get("license") or None,
                "doi": mrec.get("doi") or None,
                "page_count": p.get("page_count"),
            }
        )
    pdf_mode = all(p["input_mode"] == "pdf" for p in papers)

    errors = []
    node_by_id = {}
    for node in aligned["nodes"]:
        if not NODE_ID.match(node.get("id", "")):
            errors.append(f"bad node id {node.get('id')!r}")
        if node.get("type") not in entity_types:
            errors.append(f"{node.get('id')}: bad type {node.get('type')!r}")
        if not node.get("evidence"):
            errors.append(f"{node.get('id')}: no evidence")
        for ev in node.get("evidence", []):
            for e in check_evidence(ev, pdf_mode):
                errors.append(f"{node.get('id')}: {e}")
        node_by_id[node["id"]] = node

    edge_keys = set()
    for edge in aligned["edges"]:
        if not EDGE_ID.match(edge.get("id", "")):
            errors.append(f"bad edge id {edge.get('id')!r}")
        if edge.get("relation") not in vocab:
            errors.append(f"{edge.get('id')}: relation not in vocab")
            continue
        src = node_by_id.get(edge.get("source"))
        tgt = node_by_id.get(edge.get("target"))
        if not src or not tgt:
            errors.append(f"{edge.get('id')}: missing endpoint")
            continue
        spec = vocab[edge["relation"]]
        if src["type"] not in spec["source_types"] or tgt["type"] not in spec["target_types"]:
            errors.append(f"{edge.get('id')}: endpoint type not allowed")
        if spec.get("condition_required") and not edge.get("condition"):
            errors.append(f"{edge.get('id')}: condition required")
        if not edge.get("verified"):
            errors.append(f"{edge.get('id')}: edge not verified")
        if not edge.get("evidence"):
            errors.append(f"{edge.get('id')}: no evidence")
        for ev in edge.get("evidence", []):
            for e in check_evidence(ev, pdf_mode):
                errors.append(f"{edge.get('id')}: {e}")
        key = (edge["source"], edge["target"], edge["relation"], edge.get("condition"))
        if key in edge_keys:
            errors.append(f"{edge.get('id')}: duplicate edge key")
        edge_keys.add(key)

    for rec in aligned.get("merge_records", []):
        if not MERGE_ID.match(rec.get("merge_id", "")):
            errors.append(f"bad merge id {rec.get('merge_id')!r}")
        if rec.get("decision") not in ("merge", "keep_separate"):
            errors.append(f"{rec.get('merge_id')}: bad decision")
        if not rec.get("basis"):
            errors.append(f"{rec.get('merge_id')}: empty basis")

    if errors:
        print("SCHEMA/INTEGRITY ERRORS:")
        for e in errors:
            print(" -", e)
        raise SystemExit(1)

    quarantine = list(validated.get("quarantine", []))
    for d in aligned.get("dropped_edges", []):
        quarantine.append(
            {
                "item_kind": "edge",
                "reason_code": "duplicate_edge",
                "reason": d.get("reason", "dropped during alignment"),
                "original_item": d.get("edge", {}),
            }
        )

    merge_records = aligned.get("merge_records", [])
    stats = {
        "papers": len(papers),
        "nodes": len(aligned["nodes"]),
        "edges": len(aligned["edges"]),
        "merge_records": len(merge_records),
        "conflicts": sum(1 for r in merge_records if r["decision"] == "keep_separate"),
        "quarantined_nodes": sum(1 for q in quarantine if q.get("item_kind") == "node"),
        "quarantined_edges": sum(1 for q in quarantine if q.get("item_kind") == "edge"),
    }

    graph = {
        "schema_version": "1.0.0",
        "graph_id": f"kg-{'-'.join(p['paper_id'].lower() for p in papers)}",
        "generated_at": common.now_iso(),
        "corpus": {"papers": papers},
        "nodes": aligned["nodes"],
        "edges": aligned["edges"],
        "merge_records": merge_records,
        "quarantine": quarantine,
        "validation_summary": validated.get("validation_summary"),
        "stats": stats,
    }
    common.save_json(args.out, graph)
    print(
        f"wrote {args.out}: papers={stats['papers']} nodes={stats['nodes']} "
        f"edges={stats['edges']} merges={stats['merge_records']} conflicts={stats['conflicts']}"
    )


if __name__ == "__main__":
    main()
