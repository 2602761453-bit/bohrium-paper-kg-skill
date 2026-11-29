#!/usr/bin/env python3
"""Create graph candidates from a prepared corpus index.

Two entry points:
  --mode curated --input examples/curated_candidates.json
      The Agent/author supplies entity names, relations, and exact quotes.
      This script only resolves each quote to a real PDF page+bbox (or JATS
      paragraph) and assigns stable IDs.

  --mode rules
      A lexicon + relation-cue extractor proposes a candidate pool from the
      corpus index.  These candidates are deliberately a *pool*: the Agent
      should review/filter them before validation.

Unknown relations never reach the graph: validate_evidence.py drops them.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common

# Cue phrases per relation. Order matters: more specific first.
CUES = {
    "outperforms": [
        r"outperform", r"surpass", r"better than", r"lower error", r"higher accuracy",
        r"more accurate", r"significantly lower", r"beats",
    ],
    "improves": [r"improv", r"reduce", r"gain accuracy", r"gain", r"ease"],
    "compares_with": [r"compare", r"comparison", r"in contrast", r"difference between", r"on par"],
    "evaluated_on": [r"evaluat", r"trained on", r"experiments on", r"test set", r"validation set", r"benchmark"],
    "uses": [r"use", r"employ", r"adopt", r"based on", r"built with", r"incorporat", r"via", r"insert"],
    "targets": [r"for image", r"task", r"recognition", r"detection", r"classification", r"applied to"],
    "measured_by": [r"error", r"accuracy", r"top-1", r"top-5"],
    "part_of": [r"part of", r"component", r"consists of", r"contains", r"block"],
    "derived_from": [r"derive", r"extend", r"build on", r"based on"],
    "supports": [r"support", r"suggest", r"consistent with", r"confirm"],
    "contradicts": [r"contradict", r"contrary", r"challenge", r"not caused by"],
}


def load_lexicon() -> list[dict]:
    entries = []
    for e in common.load_entity_lexicon()["entities"]:
        for pattern in e["patterns"]:
            entries.append(
                {
                    "canonical": e["canonical"],
                    "type": e["type"],
                    "alias_list": e.get("aliases", []),
                    "pattern": pattern,
                    "regex": re.compile(common.word_regex(pattern), re.I),
                    "length": len(pattern),
                }
            )
    entries.sort(key=lambda x: x["length"], reverse=True)
    return entries


def find_mentions(sentence: str, lexicon: list[dict]) -> list[dict]:
    matches = []
    for entry in lexicon:
        for m in entry["regex"].finditer(sentence):
            matches.append(
                {
                    "start": m.start(),
                    "end": m.end(),
                    "surface": m.group(0),
                    "canonical": entry["canonical"],
                    "type": entry["type"],
                }
            )
    # longest first, then non-overlapping
    matches.sort(key=lambda x: (-(x["end"] - x["start"]), x["start"]))
    chosen: list[dict] = []
    for m in matches:
        if any(not (m["end"] <= c["start"] or m["start"] >= c["end"]) for c in chosen):
            continue
        chosen.append(m)
    chosen.sort(key=lambda x: x["start"])
    return chosen


def cue_match(sentence: str) -> tuple[str, re.Match] | None:
    low = sentence.lower()
    for rel, patterns in CUES.items():
        for pat in patterns:
            m = re.search(pat, low)
            if m:
                return rel, m
    return None


def condition_from_mentions(mentions: list[dict]) -> str | None:
    cond = []
    for m in mentions:
        if m["type"] in ("dataset", "metric", "task"):
            if m["canonical"] not in cond:
                cond.append(m["canonical"])
    return "; ".join(cond) if cond else None


def edge_roles(relation: str, sentence: str, mentions: list[dict], vocab: dict) -> tuple[dict, dict] | None:
    by_type: dict[str, list[dict]] = {}
    for m in mentions:
        by_type.setdefault(m["type"], []).append(m)

    def first(t: str) -> dict | None:
        return by_type.get(t, [None])[0]

    def last(t: str) -> dict | None:
        arr = by_type.get(t, [])
        return arr[-1] if arr else None

    if relation == "evaluated_on":
        src, tgt = first("method"), first("dataset")
    elif relation == "uses":
        src, tgt = first("method"), first("component") or first("method")
    elif relation == "targets":
        src, tgt = first("method"), first("task")
    elif relation == "measured_by":
        src, tgt = first("method"), first("metric")
    elif relation == "part_of":
        src, tgt = first("component"), first("method")
    elif relation in ("outperforms", "improves", "compares_with"):
        # use cue position: nearest method before cue -> nearest method after cue
        cue = None
        low = sentence.lower()
        for pat in CUES[relation]:
            m = re.search(pat, low)
            if m:
                cue = m
                break
        methods = [m for m in mentions if m["type"] == "method"]
        if len(methods) < 2:
            return None
        if cue:
            before = [m for m in methods if m["end"] <= cue.start()]
            after = [m for m in methods if m["start"] >= cue.end()]
            src = before[-1] if before else methods[0]
            tgt = after[0] if after else methods[-1]
            if src is tgt:
                return None
        else:
            src, tgt = methods[0], methods[1]
    elif relation in ("supports", "contradicts"):
        fs = [m for m in mentions if m["type"] == "finding"]
        if len(fs) < 2:
            return None
        src, tgt = fs[0], fs[1]
    else:
        return None

    if not src or not tgt or src["canonical"] == tgt["canonical"]:
        return None
    spec = vocab.get(relation)
    if not spec:
        return None
    # type check against vocab (canonical type is the entity type)
    if src["type"] not in spec["source_types"] or tgt["type"] not in spec["target_types"]:
        return None
    return src, tgt


# ---------------------------------------------------------------------------
# Rules mode
# ---------------------------------------------------------------------------


def rules_extract(index: dict) -> dict:
    lexicon = load_lexicon()
    vocab = common.relation_index()
    nodes: dict[tuple[str, str], dict] = {}
    edges: dict[tuple[str, str, str], dict] = {}
    nid = 0
    rid = 0

    for paper in index["papers"]:
        pid = paper["paper_id"]
        units = []
        if paper.get("input_mode") == "pdf":
            for page in paper["pages"]:
                for sent in page["sentences"]:
                    units.append((page["page"], sent))
        else:
            for para in paper.get("paragraphs", []):
                for sent in para.get("sentences", []):
                    units.append((None, {**sent, "paragraph_id": para["paragraph_id"]}))

        for page_no, sent in units:
            text = sent["text"]
            if len(text) < 25 or "http" in text.lower():
                continue
            mentions = find_mentions(text, lexicon)
            if not mentions:
                continue
            # node candidates, one per canonical entity per paper
            for m in mentions:
                key = (pid, m["canonical"])
                if key not in nodes:
                    nid += 1
                    nodes[key] = {
                        "id": f"N{nid:04d}",
                        "name": m["canonical"],
                        "type": m["type"],
                        "aliases": [],
                        "paper_ids": [pid],
                        "evidence": [],
                        "confidence": 0.6,
                    }
                node = nodes[key]
                if m["surface"].lower() != node["name"].lower() and m["surface"] not in node["aliases"]:
                    node["aliases"].append(m["surface"])
                if len(node["evidence"]) < 2:
                    loc = locate_in_index(index, pid, text)
                    if loc:
                        node["evidence"].append(make_evidence(pid, text, loc))

            # edge candidates
            if len(mentions) >= 2:
                hit = cue_match(text)
                if hit:
                    relation, _ = hit
                    roles = edge_roles(relation, text, mentions, vocab)
                    if roles:
                        src, tgt = roles
                        src_key = (pid, src["canonical"])
                        tgt_key = (pid, tgt["canonical"])
                        if src_key in nodes and tgt_key in nodes:
                            ek = (pid, src["canonical"], tgt["canonical"], relation)
                            if ek not in edges:
                                cond = condition_from_mentions(mentions)
                                if relation in ("improves", "outperforms") and not cond:
                                    continue
                                loc = locate_in_index(index, pid, text)
                                if not loc:
                                    continue
                                rid += 1
                                edges[ek] = {
                                    "id": f"R{rid:04d}",
                                    "source": nodes[src_key]["id"],
                                    "target": nodes[tgt_key]["id"],
                                    "relation": relation,
                                    "directed": True,
                                    "condition": cond,
                                    "evidence": [make_evidence(pid, text, loc)],
                                    "confidence": 0.55,
                                    "verified": False,
                                }

    return {
        "mode": "rules",
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
    }


# ---------------------------------------------------------------------------
# Curated / Agent mode
# ---------------------------------------------------------------------------


def make_evidence(paper_id: str, quote: str, loc: dict) -> dict:
    return {
        "evidence_id": "",  # assigned later
        "paper_id": paper_id,
        "source_kind": loc["source_kind"],
        "quote": quote,
        "location": {
            "page": loc.get("page"),
            "bbox": loc.get("bbox"),
            "bbox_space": loc.get("bbox_space"),
            "paragraph_id": loc.get("paragraph_id"),
            "char_span": loc.get("char_span"),
        },
        "strength": "direct",
        "verified": False,
        "verification": {
            "status": "not_checked",
            "method": "not_checked",
            "checked_at": common.now_iso(),
            "quote_match": "none",
            "bbox_iou": None,
            "word_span": loc.get("word_span"),
            "reason_code": None,
            "detail": None,
        },
    }


def locate_in_index(index: dict, paper_id: str, quote: str) -> dict | None:
    for paper in index["papers"]:
        if paper["paper_id"] != paper_id:
            continue
        if paper.get("input_mode") == "pdf":
            for page in paper["pages"]:
                m = common.match_quote(page["tokens"], quote)
                if m:
                    return {
                        "source_kind": "pdf",
                        "page": page["page"],
                        "bbox": m["bbox"],
                        "bbox_space": "pdf_points_top_left",
                        "char_span": m["char_span"],
                        "word_span": m["word_span"],
                    }
            return None
        for para in paper.get("paragraphs", []):
            q = common.norm_text(quote)
            idx = para["text"].find(q)
            if idx >= 0:
                return {
                    "source_kind": "jats_json",
                    "page": None,
                    "bbox": None,
                    "bbox_space": None,
                    "paragraph_id": para["paragraph_id"],
                    "char_span": [idx, idx + len(q)],
                }
        return None
    return None


def curated_extract(index: dict, data: dict) -> dict:
    nodes = []
    by_name: dict[str, dict] = {}
    ev_counter = 0
    for i, raw in enumerate(data.get("nodes", []), start=1):
        name = raw["name"]
        node = {
            "id": raw.get("id") or f"N{i:04d}",
            "name": name,
            "type": raw["type"],
            "aliases": list(dict.fromkeys(raw.get("aliases", []))),
            "paper_ids": [],
            "evidence": [],
            "confidence": raw.get("confidence", 0.9),
        }
        for ev in raw.get("evidence", []):
            pid = ev["paper_id"]
            quote = ev["quote"]
            loc = locate_in_index(index, pid, quote)
            if not loc:
                raise SystemExit(f"quote not found in index: {pid} :: {quote[:80]!r}")
            ev_counter += 1
            e = make_evidence(pid, quote, loc)
            e["evidence_id"] = f"E{ev_counter:04d}"
            e["strength"] = ev.get("strength", "direct")
            node["evidence"].append(e)
            if pid not in node["paper_ids"]:
                node["paper_ids"].append(pid)
        if not node["evidence"]:
            raise SystemExit(f"node {name} has no evidence")
        nodes.append(node)
        by_name[name] = node

    # Resolve edge endpoints by name (exact first, then normalized/casefold).
    norm = {k.casefold(): v for k, v in by_name.items()}

    def resolve(name: str) -> dict | None:
        if name in by_name:
            return by_name[name]
        return norm.get(name.casefold())

    edges = []
    for i, raw in enumerate(data.get("edges", []), start=1):
        src = resolve(raw["source_name"])
        tgt = resolve(raw["target_name"])
        if not src or not tgt:
            raise SystemExit(f"edge endpoints not found: {raw.get('source_name')} -> {raw.get('target_name')}")
        edge = {
            "id": raw.get("id") or f"R{i:04d}",
            "source": src["id"],
            "target": tgt["id"],
            "relation": raw["relation"],
            "directed": True,
            "condition": raw.get("condition"),
            "evidence": [],
            "confidence": raw.get("confidence", 0.9),
            "verified": False,
        }
        for ev in raw.get("evidence", []):
            pid = ev["paper_id"]
            quote = ev["quote"]
            loc = locate_in_index(index, pid, quote)
            if not loc:
                raise SystemExit(f"edge quote not found: {pid} :: {quote[:80]!r}")
            ev_counter += 1
            e = make_evidence(pid, quote, loc)
            e["evidence_id"] = f"E{ev_counter:04d}"
            e["strength"] = ev.get("strength", "direct")
            edge["evidence"].append(e)
        if not edge["evidence"]:
            raise SystemExit(f"edge {edge['id']} has no evidence")
        edges.append(edge)

    return {"mode": "curated", "nodes": nodes, "edges": edges}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", required=True)
    ap.add_argument("--mode", choices=["rules", "curated"], default="curated")
    ap.add_argument("--input", help="curated candidates JSON (required for --mode curated)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    index = common.load_json(args.index)
    if args.mode == "curated":
        if not args.input:
            raise SystemExit("--input is required for --mode curated")
        data = common.load_json(args.input)
        result = curated_extract(index, data)
    else:
        result = rules_extract(index)

    common.save_json(args.out, result)
    print(
        f"wrote {args.out} mode={result['mode']} "
        f"nodes={len(result['nodes'])} edges={len(result['edges'])}"
    )


if __name__ == "__main__":
    main()
