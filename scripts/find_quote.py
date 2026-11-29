#!/usr/bin/env python3
"""Locate a quote in a prepared corpus index (PDF page+bbox or JATS paragraph).

Useful while authoring curated candidates.  Validation still re-reads the
source independently; this tool only helps pick a legal quote.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common


def find_in_pdf(paper: dict, quote: str) -> dict | None:
    for page in paper["pages"]:
        m = common.match_quote(page["tokens"], quote)
        if m:
            return {
                "paper_id": paper["paper_id"],
                "source_kind": "pdf",
                "page": page["page"],
                "bbox": m["bbox"],
                "bbox_space": "pdf_points_top_left",
                "char_span": m["char_span"],
                "match": m["match"],
                "word_span": m["word_span"],
            }
    return None


def find_in_jats(paper: dict, quote: str) -> dict | None:
    for para in paper.get("paragraphs", []):
        text = para["text"]
        idx = text.find(common.norm_text(quote))
        if idx >= 0:
            return {
                "paper_id": paper["paper_id"],
                "source_kind": "jats_json",
                "page": None,
                "bbox": None,
                "paragraph_id": para["paragraph_id"],
                "char_span": [idx, idx + len(common.norm_text(quote))],
                "match": "exact_normalized",
            }
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", required=True)
    ap.add_argument("--paper-id", default=None)
    ap.add_argument("--quote", action="append", default=[])
    ap.add_argument("--quotes-file", help="JSON array of strings or one quote per line")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    index = common.load_json(args.index)
    quotes = list(args.quote)
    if args.quotes_file:
        raw = pathlib.Path(args.quotes_file).read_text(encoding="utf-8")
        if raw.lstrip().startswith("["):
            quotes += json.loads(raw)
        else:
            quotes += [line for line in raw.splitlines() if line.strip()]

    results = []
    for q in quotes:
        hit = None
        for paper in index["papers"]:
            if args.paper_id and paper["paper_id"] != args.paper_id:
                continue
            if paper.get("input_mode") == "pdf":
                hit = find_in_pdf(paper, q)
            else:
                hit = find_in_jats(paper, q)
            if hit:
                break
        results.append({"quote": q, "found": bool(hit), "location": hit})
        print(json.dumps(results[-1], ensure_ascii=False))

    if args.out:
        common.save_json(args.out, results)


if __name__ == "__main__":
    main()
