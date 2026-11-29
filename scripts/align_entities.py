#!/usr/bin/env python3
"""Rule + dictionary entity alignment.

Input : validated nodes/edges (all evidence already quote/bbox-verified).
Output: merged nodes, redirected/deduplicated edges, and merge_records that
        document *why* each merge happened and which quotes support it.

Signals (recorded as merge_records[].basis[].code):
  exact_normalized, case_variant, plural_variant, punctuation_variant,
  explicit_apposition, acronym_initialism, synonym_lexicon,
  cross_paper_same_surface.

Guards (recorded as merge_records[].decision == "keep_separate"):
  type_mismatch, different_referent, generic_term, acronym_collision,
  insufficient_evidence.  The curated non_merges list in config/synonyms.json
  is enforced here.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common

STOPWORDS = {"of", "the", "for", "and", "in", "on", "with", "via", "a", "an", "to"}
APPOS_RE = re.compile(r"([A-Z][A-Za-z0-9 .&/-]{2,80}?)\s*\(([A-Z][A-Za-z0-9-]{1,16})\)")


def norm_key(name: str) -> str:
    s = common.norm_text(name).casefold()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    tokens = s.split()
    if tokens and tokens[-1].endswith("s") and not tokens[-1].endswith("ss") and len(tokens[-1]) > 3:
        tokens[-1] = tokens[-1][:-1]
    return " ".join(tokens)


def display_norm(name: str) -> str:
    return common.norm_text(name).casefold()


def surface_set(node: dict) -> set[str]:
    return {display_norm(node["name"])} | {display_norm(a) for a in node.get("aliases", [])}


def surface_match(node: dict, surface: str) -> bool:
    target = display_norm(surface)
    for s in surface_set(node):
        if s == target:
            return True
        # plural / hyphen / punctuation tolerant
        if norm_key(s) == norm_key(target):
            return True
    return False


def initials(full: str) -> str:
    words = [w for w in re.findall(r"[A-Za-z0-9]+", full) if w.lower() not in STOPWORDS]
    return "".join(w[0].upper() for w in words)


def apposition_pairs(nodes: list[dict]) -> list[dict]:
    pairs = []
    for node in nodes:
        for ev in node.get("evidence", []):
            q = common.norm_text(ev.get("quote", ""))
            for m in APPOS_RE.finditer(q):
                full = m.group(1).strip()
                abbr_raw = m.group(2).strip()
                pairs.append(
                    {
                        "full": full,
                        "abbr": abbr_raw,
                        "abbr_norm": abbr_raw.rstrip("s"),
                        "quote": q,
                        "evidence_id": ev.get("evidence_id"),
                        "node_id": node.get("id"),
                    }
                )
    return pairs


def load_synonym_maps() -> tuple[dict[str, str], list[dict]]:
    data = common.load_synonyms()
    surface_to_canonical: dict[str, str] = {}
    canonical_names = set()
    for entry in data.get("entries", []):
        canonical = entry["canonical"]
        canonical_names.add(display_norm(canonical))
        for surface in [canonical] + entry.get("aliases", []):
            surface_to_canonical[display_norm(surface)] = canonical
    return surface_to_canonical, data.get("non_merges", [])


def canonical_of(node: dict, surface_to_canonical: dict[str, str]) -> set[str]:
    out = set()
    for surface in surface_set(node):
        if surface in surface_to_canonical:
            out.add(display_norm(surface_to_canonical[surface]))
    return out


def node_name_in(node: dict, surface: str) -> bool:
    return surface_match(node, surface)


class DSU:
    def __init__(self, ids: list[str]):
        self.parent = {i: i for i in ids}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def conflict_check(a: dict, b: dict, non_merges: list[dict]) -> dict | None:
    for nm in non_merges:
        c = nm.get("candidates", [])
        if len(c) != 2:
            continue
        s1, s2 = display_norm(c[0]), display_norm(c[1])
        if (surface_match(a, s1) and surface_match(b, s2)) or (
            surface_match(a, s2) and surface_match(b, s1)
        ):
            return {
                "code": nm.get("reason_code", "different_referent"),
                "detail": nm.get("detail", "curated non-merge pair"),
            }
    if norm_key(a["name"]) == norm_key(b["name"]) and a.get("type") != b.get("type"):
        return {"code": "type_mismatch", "detail": "same normalized name but different entity types"}
    return None


def pair_signals(
    a: dict,
    b: dict,
    appositions: list[dict],
    surface_to_canonical: dict[str, str],
) -> list[dict]:
    signals = []
    ka, kb = norm_key(a["name"]), norm_key(b["name"])
    if display_norm(a["name"]) == display_norm(b["name"]):
        signals.append({"code": "exact_normalized", "confidence": 0.98, "detail": "identical normalized names"})
    elif ka == kb:
        signals.append({"code": "plural_variant", "confidence": 0.95, "detail": "singular/plural or punctuation variant"})
    elif re.sub(r"[^a-z0-9]", "", display_norm(a["name"])) == re.sub(r"[^a-z0-9]", "", display_norm(b["name"])):
        signals.append({"code": "punctuation_variant", "confidence": 0.9, "detail": "punctuation/hyphen variant"})

    for ap in appositions:
        a_full = node_name_in(a, ap["full"])
        b_full = node_name_in(b, ap["full"])
        a_abbr = node_name_in(a, ap["abbr"]) or node_name_in(a, ap["abbr_norm"])
        b_abbr = node_name_in(b, ap["abbr"]) or node_name_in(b, ap["abbr_norm"])
        if (a_full and b_abbr) or (a_abbr and b_full):
            signals.append(
                {
                    "code": "explicit_apposition",
                    "confidence": 0.95,
                    "detail": f"{ap['full']} ({ap['abbr']})",
                    "evidence_ids": [ap["evidence_id"]] if ap.get("evidence_id") else [],
                }
            )
            break

    for full_node, abbr_node in ((a, b), (b, a)):
        full = full_node["name"]
        acr = initials(full)
        if len(acr) < 2:
            continue
        for surface in surface_set(abbr_node):
            if (
                len(surface) <= 8
                and surface != display_norm(full)
                and display_norm(surface) == display_norm(acr)
            ):
                signals.append(
                    {
                        "code": "acronym_initialism",
                        "confidence": 0.85,
                        "detail": f"initials({full}) == {surface}",
                    }
                )
                break

    ca = canonical_of(a, surface_to_canonical)
    cb = canonical_of(b, surface_to_canonical)
    if ca & cb:
        signals.append(
            {
                "code": "synonym_lexicon",
                "confidence": 0.85,
                "detail": f"synonym lexicon maps both to {sorted(ca & cb)[0]}",
            }
        )

    papers_a = set(a.get("paper_ids", []))
    papers_b = set(b.get("paper_ids", []))
    if norm_key(a["name"]) == norm_key(b["name"]) and papers_a and papers_b and not (papers_a & papers_b):
        signals.append(
            {
                "code": "cross_paper_same_surface",
                "confidence": 0.85,
                "detail": f"same surface in {'/'.join(sorted(papers_a))} and {'/'.join(sorted(papers_b))}",
            }
        )
    return signals


def merge_nodes(group: list[dict], merge_id: str, appositions: list[dict], surface_to_canonical: dict[str, str], lexicon_canonicals: set[str]) -> tuple[dict, dict]:
    # Prefer a node whose name is a curated synonym canonical (ResNet, DenseNet, ...).
    canonical = None
    for node in group:
        if display_norm(node["name"]) in lexicon_canonicals:
            canonical = node
            break
    if canonical is None:
        canonical = sorted(group, key=lambda n: (-len(n.get("evidence", [])), n["id"]))[0]

    merged = dict(canonical)
    aliases = []
    all_names = []
    evidence_by_key = {}
    paper_ids = set()
    basis_by_code: dict[str, dict] = {}

    def ev_key(ev: dict):
        loc = ev.get("location") or {}
        bbox = tuple(loc["bbox"]) if isinstance(loc.get("bbox"), list) else None
        return (
            ev.get("paper_id"),
            common.norm_text(ev.get("quote", "")),
            loc.get("page"),
            bbox,
            loc.get("paragraph_id"),
        )

    for node in group:
        all_names.append(node["name"])
        for a in [node["name"]] + list(node.get("aliases", [])):
            if display_norm(a) != display_norm(canonical["name"]):
                aliases.append(a)
        for ev in node.get("evidence", []):
            evidence_by_key[ev_key(ev)] = ev
        paper_ids |= set(node.get("paper_ids", []))
        if node["id"] == canonical["id"]:
            continue
        signals = pair_signals(canonical, node, appositions, surface_to_canonical)
        for sig in signals:
            key = sig["code"]
            if key not in basis_by_code:
                basis_by_code[key] = {
                    "code": key,
                    "detail": sig.get("detail", ""),
                    "evidence_ids": list(sig.get("evidence_ids", [])),
                    "confidence": sig["confidence"],
                }
            else:
                detail = sig.get("detail", "")
                if detail and detail not in basis_by_code[key]["detail"]:
                    basis_by_code[key]["detail"] = (
                        basis_by_code[key]["detail"] + "; " + detail
                    ).strip("; ")
                basis_by_code[key]["evidence_ids"] = list(
                    dict.fromkeys(
                        basis_by_code[key]["evidence_ids"] + sig.get("evidence_ids", [])
                    )
                )
                basis_by_code[key]["confidence"] = max(
                    basis_by_code[key]["confidence"], sig["confidence"]
                )

    merged["name"] = canonical["name"]
    merged["aliases"] = sorted(dict.fromkeys(aliases), key=lambda s: (len(s), s))
    merged["paper_ids"] = sorted(paper_ids)
    merged["evidence"] = sorted(evidence_by_key.values(), key=lambda e: e.get("evidence_id", ""))
    merged["confidence"] = max([n.get("confidence", 0.8) for n in group] + [0.8])
    merged["notes"] = "merged " + ", ".join(f"{n['id']}({n['name']})" for n in group if n["id"] != canonical["id"])

    if not basis_by_code:
        basis_by_code["synonym_lexicon"] = {
            "code": "synonym_lexicon",
            "detail": "grouped by transitive rule match",
            "evidence_ids": [],
            "confidence": 0.8,
        }
    record = {
        "merge_id": merge_id,
        "canonical_id": canonical["id"],
        "merged_node_ids": [n["id"] for n in group if n["id"] != canonical["id"]],
        "canonical_name": canonical["name"],
        "merged_names": [n["name"] for n in group if n["id"] != canonical["id"]],
        "basis": list(basis_by_code.values()),
        "confidence": max(b["confidence"] for b in basis_by_code.values()),
        "decision": "merge",
        "review": {"reviewer": "rule+lexicon", "reviewed_at": common.now_iso()},
    }
    return merged, record


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--validated", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    data = common.load_json(args.validated)
    nodes = data["nodes"]
    edges = data["edges"]
    surface_to_canonical, non_merges = load_synonym_maps()
    lexicon_canonicals = set(surface_to_canonical.values())
    appositions = apposition_pairs(nodes)

    dsu = DSU([n["id"] for n in nodes])
    by_id = {n["id"]: n for n in nodes}
    merge_signals: dict[tuple[str, str], list[dict]] = {}
    conflicts: list[dict] = []

    ids = [n["id"] for n in nodes]
    for i, aid in enumerate(ids):
        for bid in ids[i + 1 :]:
            a, b = by_id[aid], by_id[bid]
            if a["type"] != b["type"]:
                if norm_key(a["name"]) == norm_key(b["name"]):
                    conflicts.append(
                        {
                            "a": aid,
                            "b": bid,
                            "code": "type_mismatch",
                            "detail": f"{a['name']} ({a['type']}) vs {b['name']} ({b['type']})",
                        }
                    )
                continue
            conflict = conflict_check(a, b, non_merges)
            if conflict:
                conflicts.append({"a": aid, "b": bid, **conflict})
                continue
            sigs = pair_signals(a, b, appositions, surface_to_canonical)
            if sigs:
                dsu.union(aid, bid)
                merge_signals.setdefault((aid, bid), sigs)

    groups: dict[str, list[dict]] = {}
    for n in nodes:
        groups.setdefault(dsu.find(n["id"]), []).append(n)

    merged_nodes = []
    merge_records = []
    id_map: dict[str, str] = {}
    merge_seq = 0
    for root, group in groups.items():
        if len(group) == 1:
            merged_nodes.append(group[0])
            id_map[group[0]["id"]] = group[0]["id"]
            continue
        merge_seq += 1
        merged, record = merge_nodes(
            group, f"M{merge_seq:04d}", appositions, surface_to_canonical, lexicon_canonicals
        )
        merged_nodes.append(merged)
        merge_records.append(record)
        for n in group:
            id_map[n["id"]] = merged["id"]

    # keep_separate records for curated conflicts, deduplicated at group level
    merged_by_id = {n["id"]: n for n in merged_nodes}
    seen_conflicts = set()
    for conf in conflicts:
        final_a = id_map.get(conf["a"])
        final_b = id_map.get(conf["b"])
        if not final_a or not final_b or final_a == final_b:
            continue
        key = (tuple(sorted([final_a, final_b])), conf["code"])
        if key in seen_conflicts:
            continue
        seen_conflicts.add(key)
        a_name = merged_by_id[final_a]["name"]
        b_name = merged_by_id[final_b]["name"]
        merge_seq += 1
        merge_records.append(
            {
                "merge_id": f"M{merge_seq:04d}",
                "canonical_id": final_a,
                "merged_node_ids": [final_b],
                "canonical_name": a_name,
                "merged_names": [b_name],
                "basis": [
                    {
                        "code": conf["code"],
                        "detail": conf["detail"],
                        "evidence_ids": [],
                        "confidence": 0.9,
                    }
                ],
                "confidence": 0.9,
                "decision": "keep_separate",
                "review": {"reviewer": "rule+lexicon", "reviewed_at": common.now_iso()},
            }
        )

    # Redirect and deduplicate edges.
    out_edges = []
    seen: dict[tuple, dict] = {}
    dropped = []
    for edge in edges:
        src = id_map.get(edge["source"])
        tgt = id_map.get(edge["target"])
        if not src or not tgt:
            dropped.append({"edge": edge, "reason": "endpoint missing after merge"})
            continue
        if src == tgt:
            dropped.append({"edge": edge, "reason": "self-loop after merge"})
            continue
        key = (src, tgt, edge["relation"], edge.get("condition"))
        if key in seen:
            existing = seen[key]
            existing["evidence"] = existing["evidence"] + [
                e for e in edge["evidence"] if e.get("evidence_id") not in {x.get("evidence_id") for x in existing["evidence"]}
            ]
            existing["confidence"] = max(existing.get("confidence", 0.8), edge.get("confidence", 0.8))
            continue
        new_edge = dict(edge)
        new_edge["source"] = src
        new_edge["target"] = tgt
        seen[key] = new_edge
        out_edges.append(new_edge)

    aligned = {
        "created_at": common.now_iso(),
        "nodes": merged_nodes,
        "edges": out_edges,
        "merge_records": merge_records,
        "dropped_edges": dropped,
        "stats": {
            "nodes_in": len(nodes),
            "nodes_out": len(merged_nodes),
            "edges_in": len(edges),
            "edges_out": len(out_edges),
            "merge_records": len(merge_records),
            "merged_groups": sum(1 for r in merge_records if r["decision"] == "merge"),
            "conflicts": sum(1 for r in merge_records if r["decision"] == "keep_separate"),
        },
    }
    common.save_json(args.out, aligned)
    print(
        f"wrote {args.out}: nodes {len(nodes)} -> {len(merged_nodes)}, "
        f"edges {len(edges)} -> {len(out_edges)}, merge_records={len(merge_records)}"
    )
    for r in merge_records:
        print(
            f"  {r['merge_id']} {r['decision']}: {r['canonical_name']} <- {r['merged_names']} "
            f"({', '.join(b['code'] for b in r['basis'])})"
        )


if __name__ == "__main__":
    main()
