#!/usr/bin/env python3
"""Shared helpers for paper-kg-builder.

Standard library only (plus the external `pdftotext` binary for PDF mode).
All paths that are written at runtime must live under the caller-provided
work directory; this keeps the platform sandbox happy.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path
from typing import Any, Iterable

SKILL_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = SKILL_ROOT / "config"
REFERENCES_DIR = SKILL_ROOT / "references"

# ---------------------------------------------------------------------------
# JSON / io
# ---------------------------------------------------------------------------


def load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path: str | Path, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Text normalisation (used identically by extraction and validation)
# ---------------------------------------------------------------------------

_DASHES = re.compile(r"[\u2010-\u2015]")
_QUOTES = re.compile(r"[\u2018\u2019\u201a\u201b\u201c\u201d\u201e]")
_SPACES = re.compile(r"\s+")


def norm_text(s: str) -> str:
    s = html.unescape(s or "")
    s = s.replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "")
    s = unicodedata.normalize("NFKC", s)
    s = _QUOTES.sub(lambda m: "'" if m.group(0) in "\u2018\u2019\u201a\u201b" else '"', s)
    s = _DASHES.sub("-", s)
    s = _SPACES.sub(" ", s).strip()
    return s


def dehyphenate(s: str) -> str:
    """Soft line-break repair: 'Convo- lutional' -> 'Convolutional'."""
    return re.sub(r"(?<=[A-Za-z])-\s+(?=[a-z])", "", s)


def sentence_split(text: str) -> list[str]:
    """Small, dependency-free sentence splitter with abbreviation repair."""
    text = norm_text(text)
    if not text:
        return []
    parts = re.split(r'(?<=[.!?])\s+(?=[A-Z0-9"\'“”‘’(])', text)
    abbrev = re.compile(r"\b(fig|figs|eq|eqn|eqns|al|e\.g|i\.e|vs|etc|ref|refs|sec|tab|no|approx|dr)\.$", re.I)
    merged: list[str] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if merged and abbrev.search(merged[-1]):
            merged[-1] = merged[-1] + " " + part
        else:
            merged.append(part)
    return merged


def word_regex(name: str) -> str:
    """Build a boundary-aware regex for a literal surface form."""
    return r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])"


# ---------------------------------------------------------------------------
# PDF parsing via pdftotext -bbox-layout
# ---------------------------------------------------------------------------

PAGE_RE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', re.S)
WORD_RE = re.compile(
    r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>',
    re.S,
)


def find_pdftotext() -> str:
    candidates = [
        os.environ.get("PDFTOTEXT"),
        shutil.which("pdftotext"),
        "/usr/bin/pdftotext",
        "/usr/local/bin/pdftotext",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return str(c)
    raise RuntimeError(
        "pdftotext not found. Install poppler-utils (Linux: apt install poppler-utils) "
        "or set the PDFTOTEXT environment variable to the binary path."
    )


def parse_bbox_html(xml: str) -> list[dict]:
    pages = []
    for m in PAGE_RE.finditer(xml):
        width, height = float(m.group(1)), float(m.group(2))
        words = []
        for wm in WORD_RE.finditer(m.group(3)):
            x0, y0, x1, y1 = (float(wm.group(i)) for i in range(1, 5))
            words.append(
                {
                    "text": norm_text(wm.group(5)),
                    "bbox": [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)],
                    "word_idx": len(words),
                }
            )
        tokens = build_tokens(words)
        page = {
            "page": len(pages) + 1,
            "width": width,
            "height": height,
            "words": words,
            "tokens": tokens,
            "text": " ".join(t["text"] for t in tokens),
        }
        page["sentences"] = page_sentences(page)
        pages.append(page)
    return pages


def build_tokens(words: list[dict]) -> list[dict]:
    """Merge line-break hyphenation; each token tracks its source word indices."""
    tokens: list[dict] = []
    i = 0
    while i < len(words):
        w = words[i]
        if (
            w["text"].endswith("-")
            and len(w["text"]) > 1
            and i + 1 < len(words)
            and re.match(r"^[a-z]", words[i + 1]["text"])
        ):
            nxt = words[i + 1]
            tokens.append(
                {
                    "text": w["text"][:-1] + nxt["text"],
                    "bbox": [
                        min(w["bbox"][0], nxt["bbox"][0]),
                        min(w["bbox"][1], nxt["bbox"][1]),
                        max(w["bbox"][2], nxt["bbox"][2]),
                        max(w["bbox"][3], nxt["bbox"][3]),
                    ],
                    "word_indices": [w["word_idx"], nxt["word_idx"]],
                }
            )
            i += 2
            continue
        tokens.append({"text": w["text"], "bbox": w["bbox"], "word_indices": [w["word_idx"]]})
        i += 1
    return tokens


def token_starts(tokens: list[dict]) -> list[int]:
    starts, pos = [], 0
    for t in tokens:
        starts.append(pos)
        pos += len(t["text"]) + 1
    return starts


def match_quote(tokens: list[dict], quote: str) -> dict | None:
    """Locate a quote in a page token stream.

    Tier 1: exact normalized string. Tier 2: soft-hyphen repair. Returns token
    span, word span, bbox, and the match tier; never fuzzy-matches.
    """
    q = norm_text(quote)
    text = " ".join(t["text"] for t in tokens)
    starts = token_starts(tokens)
    for tier, needle in (("exact_normalized", q), ("soft_hyphen_repaired", dehyphenate(q))):
        idx = text.find(needle)
        if idx < 0:
            continue
        start = max(i for i, s in enumerate(starts) if s <= idx)
        end = max(i for i, s in enumerate(starts) if s <= idx + len(needle) - 1)
        span = tokens[start : end + 1]
        bbox = [
            min(t["bbox"][0] for t in span),
            min(t["bbox"][1] for t in span),
            max(t["bbox"][2] for t in span),
            max(t["bbox"][3] for t in span),
        ]
        return {
            "match": tier,
            "token_span": [start, end],
            "word_span": [span[0]["word_indices"][0], span[-1]["word_indices"][-1]],
            "bbox": [round(v, 3) for v in bbox],
            "char_span": [idx, idx + len(needle)],
        }
    return None


def page_sentences(page: dict) -> list[dict]:
    text = page["text"]
    tokens = page["tokens"]
    starts = token_starts(tokens)
    out = []
    for sent in sentence_split(text):
        idx = text.find(sent)
        if idx < 0:
            continue
        start_tok = max(i for i, s in enumerate(starts) if s <= idx)
        end_tok = max(i for i, s in enumerate(starts) if s <= idx + len(sent) - 1)
        span = tokens[start_tok : end_tok + 1]
        bbox = [
            min(t["bbox"][0] for t in span),
            min(t["bbox"][1] for t in span),
            max(t["bbox"][2] for t in span),
            max(t["bbox"][3] for t in span),
        ]
        out.append(
            {
                "text": sent,
                "char_span": [idx, idx + len(sent)],
                "token_span": [start_tok, end_tok],
                "word_span": [span[0]["word_indices"][0], span[-1]["word_indices"][-1]],
                "bbox": [round(v, 3) for v in bbox],
            }
        )
    return out


def read_pdf(pdf_path: str | Path, work_dir: str | Path) -> list[dict]:
    """Run pdftotext once and return pages (independent of any index cache)."""
    pdf_path = Path(pdf_path)
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / f"_bbox_{pdf_path.stem}.html"
    exe = find_pdftotext()
    subprocess.run(
        [exe, "-bbox-layout", str(pdf_path), str(out)],
        check=True,
        capture_output=True,
    )
    try:
        xml = out.read_text(encoding="utf-8", errors="ignore")
    finally:
        out.unlink(missing_ok=True)
    pages = parse_bbox_html(xml)
    if not pages:
        raise RuntimeError(f"no pages parsed from {pdf_path}")
    return pages


def merge_bbox(boxes: Iterable[list[float]]) -> list[float]:
    boxes = list(boxes)
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def bbox_iou(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != 4 or len(b) != 4:
        return 0.0
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return round(inter / union, 4) if union > 0 else 0.0


# ---------------------------------------------------------------------------
# Vocab / config
# ---------------------------------------------------------------------------


def load_config(name: str = "validation.json") -> dict:
    return load_json(CONFIG_DIR / name)


def load_relation_vocab() -> dict:
    return load_json(CONFIG_DIR / "relation_vocab.json")


def load_entity_lexicon() -> dict:
    return load_json(CONFIG_DIR / "entity_lexicon.json")


def load_synonyms() -> dict:
    return load_json(CONFIG_DIR / "synonyms.json")


def relation_index() -> dict[str, dict]:
    return {r["name"]: r for r in load_relation_vocab()["relations"]}
