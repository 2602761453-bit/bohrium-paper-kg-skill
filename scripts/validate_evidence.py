#!/usr/bin/env python3
"""Evidence re-read validator (the anti-hallucination core).

For every candidate node/edge evidence record this script re-opens the original
PDF (or JATS/JSON) — never the extraction index — and checks:

  1. the quote exists on the claimed page / in the claimed paragraph;
  2. the claimed bbox matches the bbox recomputed from the source words
     (IoU >= pass => verified; downgrade band => downgraded; else rejected);
  3. the quote actually mentions the node (or both edge endpoints);
  4. the relation is in the closed vocabulary and the endpoint types are legal;
  5. improves/outperforms edges carry an explicit condition.

Nodes/edges with no verified direct evidence go to quarantine, with a reason
code and the original item.  Failed evidence on a surviving node/edge is also
recorded.  No quote is ever "fuzzy matched".
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common


def load_jats_source(path: pathlib.Path, paper_id: str) -> dict:
    data = common.load_json(path)
    papers = data.get("papers") or []
    target = None
    if papers:
        for p in papers:
            pid = p.get("paper_id") or p.get("source_id") or p.get("id")
            if pid == paper_id:
                target = p
                break
        if target is None and len(papers) == 1:
            target = papers[0]
    else:
        target = {"paper_id": paper_id, "paragraphs": data.get("paragraphs", [])}
    if target is None:
        raise RuntimeError(f"paper {paper_id} not found in {path}")
    paragraphs = {}
    for para in target.get("paragraphs", []):
        pid = str(para.get("paragraph_id") or para.get("id"))
        paragraphs[pid] = common.norm_text(para.get("text", ""))
    return {"mode": "jats_json", "path": str(path), "paragraphs": paragraphs}


def load_sources(index: dict, work_dir: pathlib.Path) -> dict[str, dict]:
    sources = {}
    for paper in index["papers"]:
        pid = paper["paper_id"]
        path = pathlib.Path(paper.get("source_path") or "")
        mode = paper.get("input_mode")
        if mode == "pdf":
            if not path.exists():
                raise FileNotFoundError(f"{pid}: {path}")
            sources[pid] = {
                "mode": "pdf",
                "path": str(path),
                "sha256": paper.get("source_sha256") or common.sha256_file(path),
                "pages": common.read_pdf(path, work_dir),
            }
        else:
            if not path.exists():
                raise FileNotFoundError(
                    f"{pid}: JATS source_path {path} not found. Evidence re-read requires "
                    f"the actual wrapper/JATS file; write it to disk and set source_path."
                )
            src = load_jats_source(path, pid)
            src["sha256"] = common.sha256_file(path)
            sources[pid] = src
    return sources


def surface_variants(name: str) -> set[str]:
    base = common.norm_text(name).casefold()
    out = {base}
    if len(base) > 3:
        if base.endswith("s"):
            out.add(base[:-1])
        else:
            out.add(base + "s")
    return {v for v in out if v}


def quote_mentions(quote: str, entity: dict) -> bool:
    q = common.norm_text(quote).casefold()
    surfaces = [entity.get("name", "")] + list(entity.get("aliases", []))
    for surface in surfaces:
        for variant in surface_variants(surface):
            if re.search(r"(?<![a-z0-9])" + re.escape(variant) + r"(?![a-z0-9])", q):
                return True
    return False


def alias_supported(alias: str, quotes: list[str], node: dict) -> bool:
    fake = {"name": alias, "aliases": []}
    return any(quote_mentions(q, fake) for q in quotes)


def verify_evidence(ev: dict, src: dict, config: dict) -> dict:
    """Return a result dict; never raises for malformed evidence."""
    quote = common.norm_text(ev.get("quote", ""))
    loc = ev.get("location") or {}
    paper_id = ev.get("paper_id")
    result = {
        "evidence_id": ev.get("evidence_id"),
        "paper_id": paper_id,
        "status": "rejected",
        "reason_code": None,
        "detail": None,
        "quote": quote,
        "quote_match": "none",
        "bbox_iou": None,
        "found": None,
        "claimed": {
            "page": loc.get("page"),
            "bbox": loc.get("bbox"),
            "paragraph_id": loc.get("paragraph_id"),
            "char_span": loc.get("char_span"),
        },
    }
    if len(quote) < config.get("min_quote_chars", 8):
        result["reason_code"] = "quote_not_found"
        result["detail"] = f"quote shorter than {config.get('min_quote_chars', 8)} chars"
        return result

    if src["mode"] == "pdf":
        page_no = loc.get("page")
        if not isinstance(page_no, int) or page_no < 1 or page_no > len(src["pages"]):
            result["reason_code"] = "page_out_of_range"
            result["detail"] = f"page {page_no!r} outside 1..{len(src['pages'])}"
            return result
        page = src["pages"][page_no - 1]
        m = common.match_quote(page["tokens"], quote)
        if not m:
            # helpful diagnostic only; the quote must be on the claimed page
            for other in src["pages"]:
                if other["page"] == page_no:
                    continue
                if common.match_quote(other["tokens"], quote):
                    result["detail"] = f"quote found on page {other['page']}, not claimed page {page_no}"
                    break
            result["reason_code"] = "quote_not_found"
            if not result["detail"]:
                result["detail"] = f"quote not found on page {page_no}"
            return result

        result["quote_match"] = m["match"]
        result["found"] = {
            "page": page_no,
            "bbox": m["bbox"],
            "bbox_space": "pdf_points_top_left",
            "char_span": m["char_span"],
            "word_span": m["word_span"],
        }
        result["page"] = page_no
        result["quote_match_tier"] = m["match"]

        claimed_bbox = loc.get("bbox")
        if claimed_bbox is None:
            result["status"] = "verified"
            result["detail"] = "bbox missing in candidate; filled from source re-read"
            result["bbox_iou"] = 1.0
            return result
        if not isinstance(claimed_bbox, list) or len(claimed_bbox) != 4:
            result["reason_code"] = "bbox_mismatch"
            result["detail"] = "claimed bbox is not a 4-number list"
            return result
        iou = common.bbox_iou(claimed_bbox, m["bbox"])
        result["bbox_iou"] = iou
        if iou >= config["bbox_iou_pass"]:
            result["status"] = "verified"
            result["detail"] = f"bbox IoU={iou}"
        elif iou >= config["bbox_iou_downgrade"]:
            result["status"] = "downgraded"
            result["reason_code"] = "bbox_mismatch"
            result["detail"] = f"bbox IoU={iou} in downgrade band"
        else:
            result["status"] = "rejected"
            result["reason_code"] = "bbox_mismatch"
            result["detail"] = f"bbox IoU={iou} below downgrade threshold"
        return result

    # JATS / text mode: page and bbox must be absent, paragraph must contain quote.
    if loc.get("page") is not None or loc.get("bbox") is not None:
        result["reason_code"] = "unsupported_location"
        result["detail"] = "text mode must not claim a PDF page or bbox"
        return result
    para_id = loc.get("paragraph_id")
    text = src["paragraphs"].get(str(para_id))
    if text is None:
        result["reason_code"] = "paragraph_not_found"
        result["detail"] = f"paragraph_id {para_id!r} not found in {src['path']}"
        return result
    idx = text.find(quote)
    if idx < 0:
        result["reason_code"] = "quote_not_found"
        result["detail"] = f"quote not found in paragraph {para_id}"
        return result
    result["status"] = "verified"
    result["quote_match"] = "exact_normalized"
    result["found"] = {
        "paragraph_id": str(para_id),
        "char_span": [idx, idx + len(quote)],
        "page": None,
        "bbox": None,
    }
    result["detail"] = f"paragraph {para_id} contains quote"
    return result


def make_verified_evidence(ev: dict, res: dict) -> dict:
    out = dict(ev)
    out["verified"] = True
    loc = {
        "page": res["found"].get("page"),
        "bbox": res["found"].get("bbox"),
        "bbox_space": res["found"].get("bbox_space"),
        "paragraph_id": res["found"].get("paragraph_id"),
        "char_span": res["found"].get("char_span"),
    }
    out["location"] = loc
    out["verification"] = {
        "status": res["status"],
        "method": "pdf_quote_bbox" if res["found"].get("page") is not None else "jats_text_exact",
        "checked_at": common.now_iso(),
        "quote_match": res["quote_match"],
        "bbox_iou": res["bbox_iou"],
        "word_span": (res["found"] or {}).get("word_span"),
        "reason_code": None,
        "detail": res["detail"],
    }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--work-dir", default=".")
    args = ap.parse_args()

    config = common.load_config()
    index = common.load_json(args.index)
    candidates = common.load_json(args.candidates)
    work_dir = pathlib.Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    sources = load_sources(index, work_dir)

    vocab = common.relation_index()
    entity_types = {t["name"] for t in common.load_json(common.CONFIG_DIR / "entity_types.json")["types"]}

    kept_nodes = []
    kept_edges = []
    quarantine = []
    report_items = []
    evidence_checked = evidence_verified = evidence_rejected = evidence_downgraded = 0

    # Validate nodes first.
    node_by_id = {}
    for node in candidates.get("nodes", []):
        if node.get("type") not in entity_types:
            quarantine.append(
                {
                    "item_kind": "node",
                    "reason_code": "type_invalid",
                    "reason": f"entity type {node.get('type')!r} not in vocabulary",
                    "original_item": node,
                }
            )
            continue
        verified_ev = []
        failed_ids = []
        quotes_for_alias = []
        for ev in node.get("evidence", []):
            src = sources.get(ev.get("paper_id"))
            evidence_checked += 1
            if not src:
                res = {
                    "status": "rejected",
                    "reason_code": "quote_not_found",
                    "detail": f"unknown paper_id {ev.get('paper_id')!r}",
                    "quote": ev.get("quote", ""),
                    "quote_match": "none",
                    "bbox_iou": None,
                    "found": None,
                }
            else:
                res = verify_evidence(ev, src, config)
            item = {
                "item_kind": "node",
                "item_id": node.get("id"),
                "item_name": node.get("name"),
                "evidence_id": ev.get("evidence_id"),
                "paper_id": ev.get("paper_id"),
                "status": res["status"],
                "reason_code": res.get("reason_code"),
                "detail": res.get("detail"),
                "quote": res.get("quote"),
                "claimed": res.get("claimed"),
                "found": res.get("found"),
                "bbox_iou": res.get("bbox_iou"),
            }
            report_items.append(item)
            if res["status"] == "verified":
                if not quote_mentions(ev.get("quote", ""), node):
                    item["status"] = "rejected"
                    item["reason_code"] = "endpoint_not_in_quote"
                    item["detail"] = "node surface does not appear in the quote"
                    failed_ids.append(ev.get("evidence_id"))
                    evidence_rejected += 1
                    quarantine.append(
                        {
                            "item_kind": "evidence",
                            "reason_code": "endpoint_not_in_quote",
                            "reason": f"evidence {ev.get('evidence_id')}: node {node.get('name')} not mentioned",
                            "original_item": ev,
                            "failed_evidence_ids": [ev.get("evidence_id")],
                        }
                    )
                    continue
                verified_ev.append(make_verified_evidence(ev, res))
                quotes_for_alias.append(ev.get("quote", ""))
                evidence_verified += 1
            elif res["status"] == "downgraded":
                evidence_downgraded += 1
                failed_ids.append(ev.get("evidence_id"))
                quarantine.append(
                    {
                        "item_kind": "evidence",
                        "reason_code": "bbox_mismatch",
                        "reason": f"evidence {ev.get('evidence_id')} downgraded: {res.get('detail')}",
                        "original_item": ev,
                        "failed_evidence_ids": [ev.get("evidence_id")],
                    }
                )
            else:
                evidence_rejected += 1
                failed_ids.append(ev.get("evidence_id"))
                quarantine.append(
                    {
                        "item_kind": "evidence",
                        "reason_code": res.get("reason_code") or "quote_not_found",
                        "reason": f"evidence {ev.get('evidence_id')}: {res.get('detail')}",
                        "original_item": ev,
                        "failed_evidence_ids": [ev.get("evidence_id")],
                    }
                )
        if not verified_ev:
            quarantine.append(
                {
                    "item_kind": "node",
                    "reason_code": "insufficient_direct_evidence",
                    "reason": f"node {node.get('name')} has no verified evidence",
                    "original_item": node,
                    "failed_evidence_ids": failed_ids,
                }
            )
            continue
        node = dict(node)
        node["evidence"] = verified_ev
        node["paper_ids"] = sorted({e["paper_id"] for e in verified_ev})
        node["aliases"] = [a for a in node.get("aliases", []) if alias_supported(a, quotes_for_alias, node)]
        kept_nodes.append(node)
        node_by_id[node["id"]] = node

    # Validate edges.
    for edge in candidates.get("edges", []):
        relation = edge.get("relation")
        spec = vocab.get(relation)
        if not spec:
            quarantine.append(
                {
                    "item_kind": "edge",
                    "reason_code": "relation_not_in_vocab",
                    "reason": f"relation {relation!r} is not in the controlled vocabulary",
                    "original_item": edge,
                }
            )
            continue
        src_node = node_by_id.get(edge.get("source"))
        tgt_node = node_by_id.get(edge.get("target"))
        if not src_node or not tgt_node:
            quarantine.append(
                {
                    "item_kind": "edge",
                    "reason_code": "evidence_missing",
                    "reason": "edge endpoint node was dropped or not found",
                    "original_item": edge,
                }
            )
            continue
        if src_node["type"] not in spec["source_types"] or tgt_node["type"] not in spec["target_types"]:
            quarantine.append(
                {
                    "item_kind": "edge",
                    "reason_code": "type_invalid",
                    "reason": (
                        f"{src_node['type']} -{relation}-> {tgt_node['type']} violates "
                        f"{spec['source_types']} -> {spec['target_types']}"
                    ),
                    "original_item": edge,
                }
            )
            continue
        if spec.get("condition_required") and not edge.get("condition"):
            quarantine.append(
                {
                    "item_kind": "edge",
                    "reason_code": "condition_missing",
                    "reason": f"relation {relation} requires an explicit condition",
                    "original_item": edge,
                }
            )
            continue

        verified_ev = []
        failed_ids = []
        for ev in edge.get("evidence", []):
            src = sources.get(ev.get("paper_id"))
            evidence_checked += 1
            if not src:
                res = {
                    "status": "rejected",
                    "reason_code": "quote_not_found",
                    "detail": f"unknown paper_id {ev.get('paper_id')!r}",
                    "quote": ev.get("quote", ""),
                    "quote_match": "none",
                    "bbox_iou": None,
                    "found": None,
                }
            else:
                res = verify_evidence(ev, src, config)
            item = {
                "item_kind": "edge",
                "item_id": edge.get("id"),
                "item_name": f"{src_node.get('name')} -{relation}-> {tgt_node.get('name')}",
                "evidence_id": ev.get("evidence_id"),
                "paper_id": ev.get("paper_id"),
                "status": res["status"],
                "reason_code": res.get("reason_code"),
                "detail": res.get("detail"),
                "quote": res.get("quote"),
                "claimed": res.get("claimed"),
                "found": res.get("found"),
                "bbox_iou": res.get("bbox_iou"),
            }
            report_items.append(item)
            if res["status"] == "verified":
                if not quote_mentions(ev.get("quote", ""), src_node):
                    item["status"] = "rejected"
                    item["reason_code"] = "endpoint_not_in_quote"
                    item["detail"] = f"source {src_node.get('name')} not mentioned in quote"
                    failed_ids.append(ev.get("evidence_id"))
                    evidence_rejected += 1
                    quarantine.append(
                        {
                            "item_kind": "evidence",
                            "reason_code": "endpoint_not_in_quote",
                            "reason": f"evidence {ev.get('evidence_id')}: source {src_node.get('name')} not mentioned",
                            "original_item": ev,
                            "failed_evidence_ids": [ev.get("evidence_id")],
                        }
                    )
                    continue
                if not quote_mentions(ev.get("quote", ""), tgt_node):
                    item["status"] = "rejected"
                    item["reason_code"] = "endpoint_not_in_quote"
                    item["detail"] = f"target {tgt_node.get('name')} not mentioned in quote"
                    failed_ids.append(ev.get("evidence_id"))
                    evidence_rejected += 1
                    quarantine.append(
                        {
                            "item_kind": "evidence",
                            "reason_code": "endpoint_not_in_quote",
                            "reason": f"evidence {ev.get('evidence_id')}: target {tgt_node.get('name')} not mentioned",
                            "original_item": ev,
                            "failed_evidence_ids": [ev.get("evidence_id")],
                        }
                    )
                    continue
                verified_ev.append(make_verified_evidence(ev, res))
                evidence_verified += 1
            elif res["status"] == "downgraded":
                evidence_downgraded += 1
                failed_ids.append(ev.get("evidence_id"))
                quarantine.append(
                    {
                        "item_kind": "evidence",
                        "reason_code": "bbox_mismatch",
                        "reason": f"evidence {ev.get('evidence_id')} downgraded: {res.get('detail')}",
                        "original_item": ev,
                        "failed_evidence_ids": [ev.get("evidence_id")],
                    }
                )
            else:
                evidence_rejected += 1
                failed_ids.append(ev.get("evidence_id"))
                quarantine.append(
                    {
                        "item_kind": "evidence",
                        "reason_code": res.get("reason_code") or "quote_not_found",
                        "reason": f"evidence {ev.get('evidence_id')}: {res.get('detail')}",
                        "original_item": ev,
                        "failed_evidence_ids": [ev.get("evidence_id")],
                    }
                )
        if not verified_ev:
            quarantine.append(
                {
                    "item_kind": "edge",
                    "reason_code": "insufficient_direct_evidence",
                    "reason": f"edge {edge.get('id')} has no verified direct evidence",
                    "original_item": edge,
                    "failed_evidence_ids": failed_ids,
                }
            )
            continue
        edge = dict(edge)
        edge["evidence"] = verified_ev
        edge["verified"] = True
        kept_edges.append(edge)

    # Drop edges whose endpoints disappeared (should already be handled) and self-loops.
    ids = set(node_by_id)
    kept_edges = [e for e in kept_edges if e["source"] in ids and e["target"] in ids and e["source"] != e["target"]]

    mode = "pdf" if all(s["mode"] == "pdf" for s in sources.values()) else "jats_json"
    if any(s["mode"] == "pdf" for s in sources.values()) and any(
        s["mode"] != "pdf" for s in sources.values()
    ):
        mode = "mixed"

    summary = {
        "checked_at": common.now_iso(),
        "mode": mode,
        "evidence_checked": evidence_checked,
        "evidence_verified": evidence_verified,
        "evidence_rejected": evidence_rejected,
        "evidence_downgraded": evidence_downgraded,
        "nodes_in": len(candidates.get("nodes", [])),
        "nodes_kept": len(kept_nodes),
        "edges_in": len(candidates.get("edges", [])),
        "edges_kept": len(kept_edges),
        "quarantine_items": len(quarantine),
    }

    validated = {
        "created_at": common.now_iso(),
        "mode": mode,
        "nodes": kept_nodes,
        "edges": kept_edges,
        "quarantine": quarantine,
        "validation_summary": {
            "checked_at": summary["checked_at"],
            "mode": mode,
            "evidence_checked": evidence_checked,
            "evidence_verified": evidence_verified,
            "evidence_rejected": evidence_rejected,
            "min_bbox_iou": config["bbox_iou_pass"],
            "report_path": str(pathlib.Path(args.report).resolve()),
        },
    }
    common.save_json(args.out, validated)

    report = {
        "checked_at": common.now_iso(),
        "config": config,
        "sources": {
            pid: {
                "mode": s["mode"],
                "path": s.get("path"),
                "sha256": s.get("sha256"),
                "fallback": s.get("fallback"),
            }
            for pid, s in sources.items()
        },
        "summary": summary,
        "items": report_items,
    }
    common.save_json(args.report, report)
    print(
        f"wrote {args.out}: nodes {len(kept_nodes)}/{len(candidates.get('nodes', []))}, "
        f"edges {len(kept_edges)}/{len(candidates.get('edges', []))}, quarantine={len(quarantine)}"
    )
    print(
        f"evidence: checked={evidence_checked} verified={evidence_verified} "
        f"rejected={evidence_rejected} downgraded={evidence_downgraded}"
    )


if __name__ == "__main__":
    main()
