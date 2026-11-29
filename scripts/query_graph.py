#!/usr/bin/env python3
"""Real graph queries with evidence.

Every query returns a subgraph plus the source quote / page+bbox (or paragraph
ID) for each hit.  Queries never invent a relation: they only filter edges that
already survived validate_evidence.py.

Run all:
  python query_graph.py --graph ../work/graph.json --all --out ../work/queries.json

Run one:
  python query_graph.py --graph ../work/graph.json --query q1
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common


def node_by_name(graph: dict, name: str) -> dict | None:
    target = common.norm_text(name).casefold()
    for node in graph["nodes"]:
        surfaces = [node["name"]] + list(node.get("aliases", []))
        if any(common.norm_text(s).casefold() == target for s in surfaces):
            return node
    return None


def edge_location_text(edge: dict) -> str:
    return edge.get("condition") or "no explicit condition"


def evidence_view(ev: dict) -> dict:
    loc = ev.get("location") or {}
    return {
        "evidence_id": ev.get("evidence_id"),
        "paper_id": ev.get("paper_id"),
        "quote": ev.get("quote"),
        "page": loc.get("page"),
        "bbox": loc.get("bbox"),
        "paragraph_id": loc.get("paragraph_id"),
        "char_span": loc.get("char_span"),
        "strength": ev.get("strength"),
        "verified": ev.get("verified"),
    }


def edge_view(graph: dict, edge: dict) -> dict:
    src = next(n for n in graph["nodes"] if n["id"] == edge["source"])
    tgt = next(n for n in graph["nodes"] if n["id"] == edge["target"])
    return {
        "edge_id": edge["id"],
        "source": src["name"],
        "target": tgt["name"],
        "relation": edge["relation"],
        "condition": edge.get("condition"),
        "confidence": edge.get("confidence"),
        "evidence": [evidence_view(e) for e in edge.get("evidence", [])],
    }


def edge_mentions(edge: dict, term: str) -> bool:
    t = common.norm_text(term).casefold()
    if t in common.norm_text(edge.get("condition") or "").casefold():
        return True
    return any(t in common.norm_text(e.get("quote", "")).casefold() for e in edge.get("evidence", []))


def q_outperforms(graph: dict, target_name: str = "ResNet") -> dict:
    target = node_by_name(graph, target_name)
    if not target:
        return {
            "query_id": "q1",
            "question": f"Which methods directly outperform {target_name}, and under what conditions?",
            "params": {"target": target_name},
            "result": {"matches": []},
            "evidence": [],
            "uncertainty": [f"entity {target_name!r} not found in graph"],
        }
    matches = []
    evs = []
    for edge in graph["edges"]:
        if edge["relation"] != "outperforms" or edge["target"] != target["id"]:
            continue
        src = next(n for n in graph["nodes"] if n["id"] == edge["source"])
        matches.append(
            {
                "source": src["name"],
                "source_type": src["type"],
                "target": target["name"],
                "condition": edge.get("condition"),
                "edge_id": edge["id"],
                "evidence": [evidence_view(e) for e in edge.get("evidence", [])],
            }
        )
        evs.extend(edge.get("evidence", []))
    return {
        "query_id": "q1",
        "question": f"Which methods directly outperform {target_name}, and under what conditions?",
        "params": {"target": target_name},
        "result": {"matches": matches},
        "evidence": [evidence_view(e) for e in evs],
        "uncertainty": [] if matches else [f"no direct outperforms edge to {target_name} in the graph"],
    }


def q_outperforms_imagenet(graph: dict, target_name: str = "ResNet", dataset: str = "ImageNet") -> dict:
    base = q_outperforms(graph, target_name)
    strict = [m for m in base["result"]["matches"] if dataset.lower() in (m.get("condition") or "").lower()]
    # near misses: compares_with edges that mention the dataset
    target = node_by_name(graph, target_name)
    near = []
    evaluated = []
    if target:
        for edge in graph["edges"]:
            if target["id"] not in (edge["source"], edge["target"]):
                continue
            if edge["relation"] == "compares_with" and edge_mentions(edge, dataset):
                near.append(edge_view(graph, edge))
            if edge["relation"] == "evaluated_on" and edge["target"] == target["id"] and edge_mentions(edge, dataset):
                evaluated.append(edge_view(graph, edge))
        # evaluated_on edges to the dataset node, for any method
        ds = node_by_name(graph, dataset)
        if ds:
            evaluated = [
                edge_view(graph, e)
                for e in graph["edges"]
                if e["relation"] == "evaluated_on" and e["target"] == ds["id"]
            ]
    uncertainty = []
    if not strict:
        uncertainty.append(
            f"No direct outperforms edge to {target_name} on {dataset} survives validation. "
            f"The graph keeps weaker comparisons separate."
        )
    if near:
        uncertainty.append(
            "Near-miss comparisons are reported as compares_with, not upgraded to outperforms."
        )
    evidence = []
    for m in strict:
        evidence.extend(m["evidence"])
    for n in near:
        evidence.extend(n["evidence"])
    for e in evaluated:
        evidence.extend(e["evidence"])
    return {
        "query_id": "q2",
        "question": f"Which methods outperform {target_name} specifically on {dataset}?",
        "params": {"target": target_name, "dataset": dataset},
        "result": {
            "strict_matches": strict,
            "near_misses_compares_with": near,
            "methods_evaluated_on_dataset": evaluated,
        },
        "evidence": evidence,
        "uncertainty": uncertainty,
    }


def q_outperforms_on_dataset(graph: dict, target_name: str = "ResNet", dataset: str = "SVHN") -> dict:
    """Positive counterpart of q2: strict outperforms filter for a dataset that
    actually has a direct claim (SVHN / CIFAR in the local self-test)."""
    base = q_outperforms(graph, target_name)
    matches = [
        m
        for m in base["result"]["matches"]
        if dataset.lower() in (m.get("condition") or "").lower()
        or any(dataset.lower() in (e.get("quote") or "").lower() for e in m.get("evidence", []))
    ]
    return {
        "query_id": "q7",
        "question": f"Which methods outperform {target_name} on {dataset}?",
        "params": {"target": target_name, "dataset": dataset},
        "result": {"strict_matches": matches},
        "evidence": [e for m in matches for e in m["evidence"]],
        "uncertainty": [] if matches else [f"no direct outperforms edge to {target_name} on {dataset}"],
    }


def q_neighborhood(graph: dict, name: str = "DenseNet") -> dict:
    node = node_by_name(graph, name)
    if not node:
        return {
            "query_id": "q3",
            "question": f"What is the evidence-backed neighbourhood of {name}?",
            "params": {"entity": name},
            "result": {"outgoing": [], "incoming": []},
            "evidence": [],
            "uncertainty": [f"entity {name!r} not found"],
        }
    outgoing, incoming, evs = [], [], []
    for edge in graph["edges"]:
        if edge["source"] == node["id"]:
            v = edge_view(graph, edge)
            outgoing.append(v)
            evs.extend(edge["evidence"])
        elif edge["target"] == node["id"]:
            v = edge_view(graph, edge)
            incoming.append(v)
            evs.extend(edge["evidence"])
    return {
        "query_id": "q3",
        "question": f"What is the evidence-backed neighbourhood of {name}?",
        "params": {"entity": name},
        "result": {"outgoing": outgoing, "incoming": incoming},
        "evidence": [evidence_view(e) for e in evs],
        "uncertainty": [],
    }


def q_cross_paper_merges(graph: dict) -> dict:
    shared = []
    evs = []
    for node in graph["nodes"]:
        if len(node.get("paper_ids", [])) >= 2:
            records = []
            for rec in graph["merge_records"]:
                if rec["decision"] != "merge":
                    continue
                if rec["canonical_id"] == node["id"] or node["id"] in rec.get("merged_node_ids", []):
                    records.append(
                        {
                            "merge_id": rec["merge_id"],
                            "basis": rec["basis"],
                            "merged_names": rec["merged_names"],
                            "confidence": rec["confidence"],
                        }
                    )
            shared.append(
                {
                    "node_id": node["id"],
                    "name": node["name"],
                    "type": node["type"],
                    "aliases": node.get("aliases", []),
                    "paper_ids": node.get("paper_ids", []),
                    "merge_records": records,
                    "evidence": [evidence_view(e) for e in node.get("evidence", [])],
                }
            )
            evs.extend(node.get("evidence", []))
    return {
        "query_id": "q4",
        "question": "Which entities are shared across P1 and P2, and why were their duplicate nodes merged?",
        "params": {},
        "result": {"shared_entities": shared},
        "evidence": [evidence_view(e) for e in evs],
        "uncertainty": [] if shared else ["no node has evidence from more than one paper"],
    }


def q_relations_between(graph: dict, a: str = "DenseNet", b: str = "ResNet") -> dict:
    na, nb = node_by_name(graph, a), node_by_name(graph, b)
    if not na or not nb:
        return {
            "query_id": "q5",
            "question": f"What evidence-backed relations connect {a} and {b}?",
            "params": {"a": a, "b": b},
            "result": {"relations": []},
            "evidence": [],
            "uncertainty": ["one or both entities not found"],
        }
    rels, evs = [], []
    for edge in graph["edges"]:
        if {edge["source"], edge["target"]} == {na["id"], nb["id"]}:
            rels.append(
                {
                    "edge_id": edge["id"],
                    "direction": "forward" if edge["source"] == na["id"] else "reverse",
                    "source": na["name"] if edge["source"] == na["id"] else nb["name"],
                    "target": nb["name"] if edge["target"] == nb["id"] else na["name"],
                    "relation": edge["relation"],
                    "condition": edge.get("condition"),
                    "evidence": [evidence_view(e) for e in edge["evidence"]],
                }
            )
            evs.extend(edge["evidence"])
    return {
        "query_id": "q5",
        "question": f"What evidence-backed relations connect {a} and {b}?",
        "params": {"a": a, "b": b},
        "result": {"relations": rels},
        "evidence": [evidence_view(e) for e in evs],
        "uncertainty": [] if rels else [f"no direct edge between {a} and {b}"],
    }


def q_quarantine(graph: dict) -> dict:
    by_reason: dict[str, int] = {}
    for q in graph.get("quarantine", []):
        by_reason[q.get("reason_code", "unknown")] = by_reason.get(q.get("reason_code", "unknown"), 0) + 1
    items = []
    for q in graph.get("quarantine", []):
        items.append(
            {
                "item_kind": q.get("item_kind"),
                "reason_code": q.get("reason_code"),
                "reason": q.get("reason"),
                "quote": (q.get("original_item") or {}).get("quote"),
                "failed_evidence_ids": q.get("failed_evidence_ids", []),
            }
        )
    return {
        "query_id": "q6",
        "question": "Which candidate nodes/edges/evidence were rejected, and why?",
        "params": {},
        "result": {"by_reason": by_reason, "items": items},
        "evidence": [],
        "uncertainty": [] if items else ["quarantine is empty (all candidates verified)"],
    }


QUERIES = {
    "q1": q_outperforms,
    "q2": q_outperforms_imagenet,
    "q3": q_neighborhood,
    "q4": q_cross_paper_merges,
    "q5": q_relations_between,
    "q6": q_quarantine,
    "q7": q_outperforms_on_dataset,
}


def escape_cypher(s: str) -> str:
    return str(s).replace("\\", "\\\\").replace("'", "\\'")


def export_cypher(graph: dict, path: pathlib.Path) -> None:
    lines = [
        "// Auto-generated from graph.json; safe to re-run (MERGE).",
        "CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.id IS UNIQUE;",
    ]
    for n in graph["nodes"]:
        aliases = json.dumps(n.get("aliases", []), ensure_ascii=False)
        papers = json.dumps(n.get("paper_ids", []), ensure_ascii=False)
        lines.append(
            f"MERGE (n:Entity {{id:'{escape_cypher(n['id'])}'}}) "
            f"SET n.name='{escape_cypher(n['name'])}', n.type='{escape_cypher(n['type'])}', "
            f"n.aliases={aliases}, n.paper_ids={papers};"
        )
    for e in graph["edges"]:
        cond = "null" if e.get("condition") is None else f"'{escape_cypher(e['condition'])}'"
        lines.append(
            f"MATCH (a:Entity {{id:'{escape_cypher(e['source'])}'}}), "
            f"(b:Entity {{id:'{escape_cypher(e['target'])}'}}) "
            f"MERGE (a)-[r:REL {{id:'{escape_cypher(e['id'])}'}}]->(b) "
            f"SET r.relation='{escape_cypher(e['relation'])}', r.condition={cond};"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def export_query_cypher(path: pathlib.Path) -> None:
    text = """// Query 1: methods that directly outperform ResNet
MATCH (s:Entity)-[r:REL {relation:'outperforms'}]->(t:Entity {name:'ResNet'})
RETURN s.name AS method, r.condition AS condition, r.id AS edge_id;

// Query 2: DenseNet neighbourhood
MATCH (n:Entity {name:'DenseNet'})-[r:REL]-(m:Entity)
RETURN m.name AS other, r.relation AS relation, r.condition AS condition;

// Query 3: entities shared by the two papers
MATCH (n:Entity)
WHERE size(n.paper_ids) >= 2
RETURN n.name AS entity, n.type AS type, n.paper_ids AS papers;
"""
    path.write_text(text, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", required=True)
    ap.add_argument("--query", choices=list(QUERIES), default=None)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--export-cypher", default=None)
    ap.add_argument("--export-query-cypher", default=None)
    ap.add_argument("--quiet", action="store_true", help="do not print each result")
    args = ap.parse_args()

    graph = common.load_json(args.graph)
    if args.all:
        selected = list(QUERIES)
    elif args.query:
        selected = [args.query]
    else:
        selected = ["q1"]

    results = []
    for qid in selected:
        res = QUERIES[qid](graph)
        results.append(res)
        if not args.quiet:
            print(json.dumps(res, ensure_ascii=False, indent=2))

    if args.out:
        common.save_json(
            args.out,
            {
                "generated_at": common.now_iso(),
                "graph": str(pathlib.Path(args.graph).resolve()),
                "queries": results,
            },
        )
        print(f"wrote {args.out}")
    if args.export_cypher:
        export_cypher(graph, pathlib.Path(args.export_cypher))
        print(f"wrote {args.export_cypher}")
    if args.export_query_cypher:
        export_query_cypher(pathlib.Path(args.export_query_cypher))
        print(f"wrote {args.export_query_cypher}")


if __name__ == "__main__":
    main()
