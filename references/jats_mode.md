# JATS / 纯文本模式（平台固定案例的形态）

平台题面明确：本案例输入是两篇论文的 JATS 文本，位置是**组织方 JATS 段落 ID**，**不是 PDF 页码**；本包无 PDF 页码。

## 1. 为什么需要这个模式

- 平台材料是 `corpus-manifest.json`、`material.json`、`primary-material.json`、`secondary-material.json`。
- 这些材料提供段落文本与段落 ID，不提供 PDF 页面/像素。
- 因此证据位置必须是 `source_id + paragraph_id + quote`，`page`/`bbox` 为 `null`。
- **绝对不要**把自建页面的第 1 页说成原 PDF 第 1 页；这是题面明确禁止的。

## 2. 输入适配

### 2.1 标准包装格式

如果材料是 `material.json` / JATS 段落列表，整理成：

```json
{
  "papers": [
    {
      "paper_id": "P1",
      "title": "Paper A",
      "authors": ["A. Author"],
      "paragraphs": [
        {"paragraph_id": "P1-p0001", "text": "..."},
        {"paragraph_id": "P1-p0002", "text": "..."}
      ]
    }
  ]
}
```

- `paper_id` 必须与 `corpus-manifest.json` 一致。
- `paragraph_id` 使用组织方原始 ID；不要自己编一个“页 1 段 1”冒充。
- 根 DOI/title/authors 属于第一篇；不要把第一篇的元数据套到第二篇。

### 2.2 扁平段落列表

也接受：

```json
{
  "paragraphs": [
    {"source_id": "P1", "paragraph_id": "P1-p0001", "text": "..."}
  ]
}
```

`prepare_corpus.py` 会按 `source_id` 分组。

### 2.3 纯文本

如果只有 `.txt`：

1. 按空行/段落切分；
2. 生成稳定 ID：`<paper_id>-p0001`、`<paper_id>-p0002`；
3. 写入上面的包装 JSON；
4. 使用 `--jats` 模式。

不要为纯文本生成 PDF 页码或 bbox。

## 3. 命令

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
```

`build_graph.py` 检测到非 PDF 输入时会自动按文本模式校验证据（`page/bbox` 必须为 null）。

## 4. 候选 JSON 示例（JATS）

```json
{
  "nodes": [
    {
      "name": "DenseNet",
      "type": "method",
      "aliases": ["DenseNets", "Dense Convolutional Network"],
      "evidence": [
        {"paper_id": "J1", "quote": "Dense Convolutional Network (DenseNet)"}
      ]
    }
  ],
  "edges": [
    {
      "source_name": "DenseNet",
      "target_name": "ResNet",
      "relation": "outperforms",
      "condition": "lower error rates on CIFAR-10",
      "evidence": [
        {"paper_id": "J1", "quote": "DenseNets achieve lower error rates than ResNet on CIFAR-10."}
      ]
    }
  ]
}
```

`extract_candidates.py --mode curated` 会自动填入 `paragraph_id` 与 `char_span`，并保持 `page=null, bbox=null`。

## 5. 自测

```bash
python scripts/selftest_jats.py --work-dir /app/work/jats \
  --out /app/work/jats_selftest_report.json
```

自测断言：

- 所有证据 `page=null, bbox=null`；
- 每条证据有 `paragraph_id`；
- `Dense Convolutional Network ↔ DenseNet`、`Residual Networks ↔ ResNet` 正确合并；
- 伪造 `page=1,bbox=[0,0,1,1]` → `unsupported_location` 并剔除；
- 改 quote → `quote_not_found` 并剔除。

## 6. 常见错误

| 错误 | 正确做法 |
|-|-|
| 把 `material.json` 的段落 ID 改写成 `p1`、`p2` | 保留组织方原始 `paragraph_id` |
| 给 JATS 证据编造 PDF 页码/bbox | `page=null,bbox=null`，并在 `uncertainty.no_pdf_pages=true` 说明 |
| 把第一篇的 DOI/title/authors 套到第二篇 | 每篇独立 `paper_id`/元数据 |
| 把“同篇另一种格式”当成“跨篇证据” | 只承认不同 `paper_id` 的跨篇证据 |
| 把两篇的样本/条件/数值合成一个结论 | 分篇、分条件保留；冲突写 `keep_separate` |
