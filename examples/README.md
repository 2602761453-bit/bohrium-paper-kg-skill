# 示例目录

## `curated_candidates.json`

本地自测用的两篇真实论文（ResNet + DenseNet）的候选图谱。

- **不是**平台正式案例答案；只用于证明抽取、回读校验、对齐、查询链路可运行。
- 30 个候选节点（含刻意重复的别名节点）、19 条候选边。
- 每条 evidence 的 quote 都来自 PDF 原文；`extract_candidates.py --mode curated` 会把它解析成真实 `page + bbox`。
- 故意保留的别名重复：
  - `ResNet` / `ResNets` / `Residual Networks` / `Deep Residual Learning`
  - `DenseNet` / `Dense Convolutional Network`
  - `ImageNet` ×2、`CIFAR-10` ×2、`top-1 error` ×2（用于测试跨篇合并）

运行：

```bash
python scripts/extract_candidates.py --index ../work/corpus_index.json \
  --mode curated --input examples/curated_candidates.json \
  --out ../work/candidates.json
```

## `jats_mini/`

**合成**的 JATS 小样本，仅用于测试段落模式（`page=null, bbox=null`）。它不是真实论文，不能当作科研证据或正式案例结果。

- `corpus.json`：两篇合成论文，每篇 3 个段落，带 `paragraph_id`。
- `candidates.json`：10 个节点、6 条边，quote 都是段落原文子串。
- 自测会断言：DenseNet/Dense Convolutional Network、ResNet/Residual Networks 正确合并；伪造 `page/bbox` 被 `unsupported_location` 拒绝。

运行：

```bash
python scripts/selftest_jats.py --work-dir ../work/jats \
  --out ../work/jats_selftest_report.json
```

## 标注

| 标记 | 含义 |
|-|-|
| 真实 PDF | arXiv:1512.03385、arXiv:1608.06993，本地自测用 |
| 合成 JATS | `jats_mini/`，仅测接口/校验逻辑 |
| 示例输出 | 文档中标“示例”的 JSON 片段，不是正式案例结果 |
