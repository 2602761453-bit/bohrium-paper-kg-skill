#!/usr/bin/env python3
"""Build a uniform corpus index from PDFs or JATS/JSON paragraph text.

PDF mode (local self-test):
  python prepare_corpus.py --manifest ../papers/corpus_manifest.json \
      --pdf-dir ../papers --out ../work/corpus_index.json --work-dir ../work

JATS/text mode (platform-like cases, no PDF pages):
  python prepare_corpus.py --jats examples/jats_mini/corpus.json \
      --out ../work/jats_index.json --work-dir ../work

The index is an extraction convenience only.  validate_evidence.py re-reads
the original PDF / JATS file and never trusts this cache.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import common


def load_manifest(path: pathlib.Path, pdf_dir: pathlib.Path) -> list[dict]:
    data = common.load_json(path)
    papers = data.get("papers", data if isinstance(data, list) else [])
    out = []
    for rec in papers:
        pdf_file = rec.get("pdf_file") or rec.get("file")
        if not pdf_file:
            continue
        out.append(
            {
                "paper_id": rec["paper_id"],
                "title": rec.get("title", ""),
                "authors": rec.get("authors", []),
                "source_path": str((pdf_dir / pdf_file).resolve()),
                "source_sha256": rec.get("sha256", ""),
                "input_mode": "pdf",
            }
        )
    return out


def normalise_jats(data: dict) -> list[dict]:
    papers = data.get("papers")
    if papers:
        out = []
        for p in papers:
            out.append(
                {
                    "paper_id": p.get("paper_id") or p.get("source_id") or p.get("id"),
                    "title": p.get("title", ""),
                    "authors": p.get("authors", []),
                    "source_path": p.get("source_path", ""),
                    "source_sha256": p.get("source_sha256") or p.get("sha256", ""),
                    "input_mode": "jats_json",
                    "paragraphs": p.get("paragraphs", []),
                }
            )
        return out
    flat = data.get("paragraphs", [])
    grouped: dict[str, list] = {}
    for para in flat:
        sid = para.get("source_id") or para.get("paper_id") or "DOC"
        grouped.setdefault(sid, []).append(para)
    return [
        {
            "paper_id": sid,
            "title": sid,
            "authors": [],
            "source_path": "",
            "source_sha256": "",
            "input_mode": "jats_json",
            "paragraphs": paras,
        }
        for sid, paras in grouped.items()
    ]


def prepare_jats(papers: list[dict]) -> list[dict]:
    out = []
    for p in papers:
        paragraphs = []
        for i, para in enumerate(p.get("paragraphs", []), start=1):
            text = common.norm_text(para.get("text", ""))
            if not text:
                continue
            pid = str(para.get("paragraph_id") or para.get("id") or f"{p['paper_id']}-p{i:04d}")
            sentences = []
            pos = 0
            for sent in common.sentence_split(text):
                idx = text.find(sent, pos)
                if idx < 0:
                    continue
                sentences.append({"text": sent, "char_span": [idx, idx + len(sent)]})
                pos = idx + len(sent)
            paragraphs.append(
                {
                    "paragraph_id": pid,
                    "text": text,
                    "char_span": [0, len(text)],
                    "sentences": sentences,
                }
            )
        p["paragraphs"] = paragraphs
        p["page_count"] = None
        out.append(p)
    return out


def prepare_pdf(meta: dict, work_dir: pathlib.Path) -> dict:
    pdf_path = pathlib.Path(meta["source_path"])
    if not pdf_path.exists():
        raise FileNotFoundError(pdf_path)
    pages = common.read_pdf(pdf_path, work_dir)
    sha = meta.get("source_sha256") or common.sha256_file(pdf_path)
    return {
        **{k: v for k, v in meta.items() if k not in ("pages", "paragraphs")},
        "source_path": str(pdf_path),
        "source_sha256": sha,
        "input_mode": "pdf",
        "page_count": len(pages),
        "pages": pages,
        "paragraphs": [],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", help="corpus_manifest.json with papers[].pdf_file")
    ap.add_argument("--pdf-dir", default=".", help="directory containing the PDFs")
    ap.add_argument("--pdf", action="append", default=[], help="paper_id=path (repeatable)")
    ap.add_argument("--jats", help="JSON with papers[].paragraphs[] or paragraphs[]")
    ap.add_argument("--out", required=True)
    ap.add_argument("--work-dir", default=".")
    ap.add_argument("--title", default="", help="title for a single --jats/--pdf paper")
    args = ap.parse_args()

    work_dir = pathlib.Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    if args.jats:
        data = common.load_json(args.jats)
        papers = normalise_jats(data)
        source_path = str(pathlib.Path(args.jats).resolve())
        for p in papers:
            if not p.get("source_path"):
                p["source_path"] = source_path
            if not p.get("source_sha256"):
                p["source_sha256"] = common.sha256_file(source_path)
        papers = prepare_jats(papers)
        mode = "jats_json"
    else:
        if args.manifest:
            papers = load_manifest(pathlib.Path(args.manifest), pathlib.Path(args.pdf_dir))
        else:
            papers = []
            for item in args.pdf:
                if "=" not in item:
                    raise SystemExit("--pdf must be paper_id=path")
                pid, path = item.split("=", 1)
                papers.append(
                    {
                        "paper_id": pid,
                        "title": args.title or pathlib.Path(path).stem,
                        "authors": [],
                        "source_path": path,
                        "source_sha256": "",
                        "input_mode": "pdf",
                    }
                )
        if not papers:
            raise SystemExit("no input papers: use --manifest or --pdf paper_id=path")
        papers = [prepare_pdf(p, work_dir) for p in papers]
        mode = "pdf"

    index = {
        "created_at": common.now_iso(),
        "mode": mode,
        "papers": papers,
    }
    common.save_json(args.out, index)
    print(f"wrote {args.out} mode={mode} papers={len(papers)}")
    for p in papers:
        if mode == "pdf":
            print(
                f"  {p['paper_id']}: {p['page_count']} pages, "
                f"{sum(len(pg['tokens']) for pg in p['pages'])} tokens, sha256={p['source_sha256'][:12]}"
            )
        else:
            print(
                f"  {p['paper_id']}: {len(p['paragraphs'])} paragraphs, "
                f"{sum(len(par['sentences']) for par in p['paragraphs'])} sentences"
            )


if __name__ == "__main__":
    main()
