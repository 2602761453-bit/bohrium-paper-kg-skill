---
name: paper-kg-builder
description: Build an evidence-first literature knowledge graph from 1-2 scientific papers (PDF or JATS/JSON text). Extracts entities and relations, enforces a closed relation vocabulary, merges aliases with recorded bases, re-reads every quote/page/bbox or paragraph before accepting it, and runs real graph queries with evidence. Use when a task asks for a paper knowledge graph, entity/relation extraction with citations, cross-paper entity alignment, or verifiable graph queries.
---

# paper-kg-builder

Build a **small, verifiable** knowledge graph from one or two papers. The goal is not maximum extraction; it is a graph where **every node and every edge can be traced back to a real source fragment**.

## What this Skill guarantees

1. **Closed relation vocabulary** — 12 predicates only (`uses`, `improves`, `outperforms`, `compares_with`, `evaluated_on`, `targets`, `measured_by`, `part_of`, `derived_from`, `supports`, `contradicts`, `authored_by`). An unknown predicate is quarantined, never mapped to a nearby one.
2. **Evidence re-read** — the validator re-opens the original PDF or JATS/JSON file and checks the quote, page/paragraph, and bbox itself. It does not trust the extraction cache.
3. **PDF mode** — quote must be on the claimed page, and the claimed bbox must match the recomputed word-box union (IoU >= 0.60 pass; 0.30–0.60 downgrade; below 0.30 reject).
4. **JATS/text mode** — quote must occur in the claimed `paragraph_id`; `page` and `bbox` must be null. **Never invent a PDF page or bbox when the source has no PDF pages.**
5. **Alias alignment with records** — case/plural/punctuation, explicit `Full Name (ABBR)`, acronyms, and a curated synonym lexicon. Every merge writes a `merge_records` entry with basis codes and evidence IDs. Conflicts are `decision=keep_separate`.
6. **Real queries** — every returned edge carries its quote and page+bbox (PDF) or paragraph ID (JATS), plus an honest `uncertainty` note.

## When to use

- "Build a knowledge graph from these papers / this corpus."
- "Extract entities and relations with citations."
- "Merge aliases across two papers and show the merge basis."
- "Answer a question over the corpus and show the evidence."
- "Verify whether this graph quote/bbox really exists in the PDF."

Not for: writing a literature review without a graph, or extracting data from figures/tables whose pixels are unavailable.

## Inputs

The platform case normally provides:

- `/input/case.json` — case metadata, paper list, task-specific `output_contract`.
- `/input/task.md` — the task text.
- materials — `corpus-manifest.json`, `material.json`, `primary-material.json`, `secondary-material.json`, or actual PDFs.

### Adapter rules (important)

1. **Read the actual files**, not the labels. The case may provide one paper or two; do not assume two.
2. If the material is JSON/JATS-like with `paragraphs[].paragraph_id` + `text`, build a wrapper:
   ```json
   {"papers":[{"paper_id":"P1","title":"...","paragraphs":[{"paragraph_id":"p1","text":"..."}]}]}
   ```
   and use `prepare_corpus.py --jats wrapper.json`.
3. If the material is an actual PDF, use `prepare_corpus.py --manifest ... --pdf-dir ...` or `--pdf P1=path.pdf`.
4. If only plain text is available, split it into stable paragraph IDs (`<paper_id>-p0001`, ...) and use the JATS path. Do not claim PDF pages.
5. Copy any unknown fields from the case's `output_contract` into `result.json`; do not drop them.

## Outputs

Write to `/app/output` (or a work directory followed by a copy):

- `graph.json` — final graph, schema v1.0.0.
- `queries.json` — 3+ executed queries with evidence.
- `validation_report.json` — every checked evidence item and rejection reason.
- `result.json` — case-level envelope (see "Result contract").
- Optional: `graph.cypher`, `queries.cypher`, `tamper_test_report.json`.

## Quick start

### A. JATS/text case (the usual platform shape)

```bash
python scripts/prepare_corpus.py --jats /app/work/wrapper.json \
  --out /app/work/corpus_index.json --work-dir /app/work

python scripts/extract_candidates.py --index /app/work/corpus_index.json \
  --mode curated --input /app/work/candidates.json \
  --out /app/work/candidates_resolved.json

python scripts/validate_evidence.py --candidates /app/work/candidates_resolved.json \
  --index /app/work/corpus_index.json \
  --out /app/work/validated.json --report /app/work/validation_report.json \
  --work-dir /app/work

python scripts/align_entities.py --validated /app/work/validated.json \
  --out /app/work/aligned.json

python scripts/build_graph.py --aligned /app/work/aligned.json \
  --validated /app/work/validated.json --index /app/work/corpus_index.json \
  --out /app/output/graph.json

python scripts/query_graph.py --graph /app/output/graph.json --all \
  --out /app/output/queries.json --quiet

python scripts/validate_schema.py --schema references/graph_schema.json \
  --graph /app/output/graph.json

python scripts/write_result.py --graph /app/output/graph.json \
  --queries /app/output/queries.json --validation /app/work/validation_report.json \
  --case-id "$CASE_ID" --status success --out /app/output/result.json
```

### B. PDF case

```bash
python scripts/prepare_corpus.py --manifest /input/corpus-manifest.json \
  --pdf-dir /input --out /app/work/corpus_index.json --work-dir /app/work
# then the same steps as A
```

`pdftotext` (poppler-utils) is required for PDF mode; set `PDFTOTEXT=/path/to/pdftotext` if it is not on `PATH`. If the environment has no PDF text tool, use the platform's `pdf-text-tool`/`pdf-render-tool` to obtain text, write it as paragraphs, and use the JATS path. Do not fabricate page/bbox.

## Extract candidates (the Agent's job)

The scripts do not "understand" the paper; they verify. The Agent must read the source and write `candidates.json`.

```json
{
  "nodes": [
    {
      "name": "ResNet",
      "type": "method",
      "aliases": ["ResNets", "Residual Networks", "Deep Residual Learning"],
      "evidence": [
        {"paper_id": "P1", "quote": "Deep Residual Learning for Image Recognition"}
      ]
    }
  ],
  "edges": [
    {
      "source_name": "DenseNet",
      "target_name": "ResNet",
      "relation": "outperforms",
      "condition": "lower error rates with fewer parameters; CIFAR/SVHN",
      "evidence": [
        {"paper_id": "P2", "quote": "DenseNets achieve lower error rates while using fewer parameters than ResNet."}
      ]
    }
  ]
}
```

Rules for candidates:

- **Quote is copied verbatim from the source paragraph/page**, not paraphrased. A quote must be >= 8 characters and should include both endpoints for an edge.
- Every node and edge needs at least one evidence item. No evidence -> no candidate.
- For `improves`/`outperforms`, write a concrete `condition` (dataset, metric, model scale, setting).
- Prefer `compares_with` / `on par` over `outperforms` when the source does not assert superiority.
- Cross-paper: use a separate `paper_id` per evidence item. Do not merge conditions or numbers from different papers.
- If the source says "our method" without naming it, either combine it with a nearby naming sentence in one quote or set the edge aside; do not silently substitute the paper's method.

### Optional rule-based pool

`python scripts/extract_candidates.py --index ... --mode rules --out candidates_rules.json` proposes a pool from a lexicon + cue phrases. **This is a candidate pool, not the final graph** — review it, then write the curated file. It is useful for recall and for showing how an LLM-free baseline behaves.

## Evidence policy (hard rules)

| Source | Location fields | Validator |
|---|---|---|
| PDF | `page` (1-based) + `bbox` `[xMin,yMin,xMax,yMax]` + `quote` | re-parse PDF, rebuild page text, locate quote, union word boxes, compare IoU |
| JATS/JSON | `paragraph_id` + `char_span` + `quote`; `page=null`, `bbox=null` | re-read the paragraph, exact normalized substring |

- Normalization: NFKC, whitespace collapse, quote/dash unification, soft-hyphen repair (e.g. `Convo- lutional` -> `Convolutional`). No fuzzy match.
- PDF bbox IoU thresholds: `>= 0.60` verified, `0.30–0.60` downgraded (not admitted), `< 0.30` rejected. Thresholds are in `config/validation.json`.
- Node survives only with >= 1 verified evidence. Edge survives only with >= 1 verified **direct** evidence and a legal endpoint type.
- Failed node/edge/evidence goes to `quarantine` with `reason_code` and the original item. Never silently drop.
- **No PDF pages in JATS mode.** Claiming `page`/`bbox` there is `unsupported_location` and gets rejected.

## Entity alignment policy

- Signals: `exact_normalized`, `case_variant`, `plural_variant`, `punctuation_variant`, `explicit_apposition`, `acronym_initialism`, `synonym_lexicon`, `cross_paper_same_surface`.
- Every merge -> `merge_records[merge_id]` with `canonical_id`, `merged_node_ids`, `basis[]` (code + detail + evidence IDs), confidence, reviewer.
- Guards -> `decision=keep_separate`: `type_mismatch`, `different_referent`, `generic_term`, `acronym_collision`, `insufficient_evidence`. The curated `non_merges` list in `config/synonyms.json` is enforced.
- Do not merge "same generic term" across papers when the source only shares a word. Same method name does not mean the same sample/model instance/experiment.

## Query cookbook

Run all:

```bash
python scripts/query_graph.py --graph /app/output/graph.json --all \
  --out /app/output/queries.json --quiet
```

| ID | Question | What it demonstrates |
|---|---|---|
| q1 | Which methods directly outperform ResNet, and under what conditions? | directional relation + condition |
| q2 | Which methods outperform ResNet **on ImageNet**? | strict filter; returns `strict_matches=[]` plus `near_misses_compares_with` rather than upgrading "on par" to "outperforms" |
| q7 | Which methods outperform ResNet **on SVHN/CIFAR**? | positive counterpart of q2; strict filter returns DenseNet with condition + evidence |
| q3 | What is DenseNet's evidence-backed neighbourhood? | entity-centric subgraph |
| q4 | Which entities are shared across the papers, and why merged? | alignment + merge records |
| q5 | What relations connect DenseNet and ResNet? | pairwise evidence |
| q6 | What was rejected and why? | quarantine audit |

Every result includes `evidence[]` with `quote`, `page`/`bbox` or `paragraph_id`, and `uncertainty[]`. If a query has no direct hit, return the near-miss/uncertainty rather than a weaker claim.

Optional Cypher:

```bash
python scripts/query_graph.py --graph graph.json --all --out queries.json \
  --export-cypher graph.cypher --export-query-cypher queries.cypher --quiet
```

## Result contract (`result.json`)

```json
{
  "case_id": "<from case.json>",
  "status": "success | partial | failed",
  "graph_path": "graph.json",
  "queries_path": "queries.json",
  "validation_path": "validation_report.json",
  "summary": {
    "papers": 2,
    "nodes": 23,
    "edges": 19,
    "shared_entities": 4,
    "merge_records": 7,
    "queries_executed": 7,
    "evidence_verified": 57,
    "evidence_rejected": 1
  },
  "uncertainty": {
    "unreported": [],
    "conflicts": ["..."],
    "quarantine_reasons": {"endpoint_not_in_quote": 1},
    "no_pdf_pages": true
  },
  "sources": [
    {"paper_id": "P1", "title": "...", "path": "...", "sha256": "..."}
  ]
}
```

- Copy all task-specific `output_contract` fields; the above is the Skill's own envelope.
- `partial`: some material missing/unparsable, or only the evidence-verified subset is reported. State exactly what is missing.
- `failed`: no paper could be read. Do not fabricate a graph.
- Never report a benchmark score or a result that the case did not produce.

## Failure handling

| Situation | Action |
|---|---|
| `pdftotext` missing | use platform PDF text tool, write paragraphs, switch to JATS mode |
| PDF extraction garbled | keep the pages you can read; mark `partial`; list unreadable pages |
| Quote not found | reject that evidence; do not "fix" the quote by paraphrase |
| bbox mismatch | reject/downgrade; never keep a bbox you did not recompute |
| Unknown relation | quarantine with `relation_not_in_vocab`; do not map |
| Same name, different type | keep separate + `type_mismatch` record |
| Two papers disagree | keep both claims separate; do not average or merge conditions |
| No query hit | return empty result + `uncertainty`; do not weaken the predicate |
| Budget low | save `partial` graph + evidence report early; improve incrementally |

## Resource map

```
SKILL.md
config/            entity_lexicon.json, relation_vocab.json, entity_types.json,
                   synonyms.json, validation.json
scripts/           prepare_corpus.py, extract_candidates.py, validate_evidence.py,
                   align_entities.py, build_graph.py, query_graph.py,
                   write_result.py, validate_schema.py, find_quote.py, run_all.py,
                   selftest_tamper.py, selftest_jats.py
references/        graph_schema.json, relation_vocab.md, evidence_policy.md,
                   entity_types.md, jats_mode.md, query_cookbook.md,
                   output_contract.md
examples/          curated_candidates.json, jats_mini/, README.md
使用与方法说明.md    full Chinese usage / method notes
```

## Self-check before finishing

- [ ] `validate_schema.py` passes on `graph.json`.
- [ ] Every node/edge has >= 1 verified evidence; no unverified edge in the main graph.
- [ ] `queries.json` has >= 3 queries with evidence, including a negative/uncertainty case.
- [ ] `merge_records` has basis + evidence IDs; conflicts are `keep_separate`.
- [ ] JATS mode has no page/bbox; PDF mode bbox recomputed, not copied from a guess.
- [ ] `result.json` has `case_id`, honest `status`, `uncertainty`, `sources`.
- [ ] `tamper_test_report.json` (if run) shows a tampered quote/bbox is rejected.

## Known limits

- Tables/figures are only usable when their caption/rows are extractable as text; image-only results are not inferred.
- PDF hyphenation is repaired deterministically, not semantically; a quote spanning a page break may need to be split.
- The synonym lexicon is intentionally small and conservative; when in doubt, keep separate and record a conflict.
- The rule extractor is a recall aid, not an oracle; the curated path is the quality path.
