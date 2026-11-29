# 证据回读策略（防幻觉核心）

> 实现：`scripts/validate_evidence.py`；阈值：`config/validation.json`。
> 核心原则：**抽取阶段写的 quote/bbox/paragraph 一律当作“待验证声明”，验证器重新打开源文件自己算一遍。**

## 1. Evidence 对象

```json
{
  "evidence_id": "E0001",
  "paper_id": "P1",
  "source_kind": "pdf",
  "quote": "Deep Residual Learning for Image Recognition",
  "location": {
    "page": 1,
    "bbox": [153.448, 107.034, 441.778, 119.931],
    "bbox_space": "pdf_points_top_left",
    "paragraph_id": null,
    "char_span": [0, 44]
  },
  "strength": "direct",
  "verified": true,
  "verification": {
    "status": "verified",
    "method": "pdf_quote_bbox",
    "checked_at": "...",
    "quote_match": "exact_normalized",
    "bbox_iou": 1.0,
    "word_span": [0, 5],
    "reason_code": null,
    "detail": "bbox IoU=1.0"
  }
}
```

## 2. PDF 模式

1. 用 `pdftotext -bbox-layout` 把目标页解析成 word 列表（每个 word 有 `[xMin,yMin,xMax,yMax]`）。
2. 合并行末断词：`Convo- lutional` → `Convolutional`（soft-hyphen repair）。
3. 重建页文本，规范化后定位 quote：
   - 第一层：精确规范化匹配；
   - 第二层：soft-hyphen repair 后匹配；
   - **没有模糊匹配**。
4. 计算匹配区间覆盖的所有 word 的包围盒 union，与候选声明的 bbox 求 IoU：
   - `>= 0.60`：verified；
   - `0.30–0.60`：downgraded（不进入主图，证据进 quarantine）；
   - `< 0.30`、bbox 非 4 元组、页码越界：rejected。
5. 页码必须在 `1..page_count`；quote 不在声明页 → `quote_not_found`（若其他页存在，detail 会写出实际页，但不接受改页）。
6. 坐标约定：PDF 点（1/72 inch），**top-left 原点**，来自 `pdftotext -bbox-layout`。

## 3. JATS/纯文本模式

平台固定案例的输入是 JATS 文本，位置是 `source_id + paragraph_id`，**不是 PDF 页码**。

1. 必须提供 `paragraph_id`；`page` 和 `bbox` 必须为 `null`。
2. 验证器重新读取段落文本，规范化后 quote 必须是其子串；记录 `char_span`。
3. 若候选声称 `page`/`bbox` → `unsupported_location`，直接剔除。
4. **绝不把“自建页面 1”写成“原 PDF 第 1 页”。** 没有 PDF 页码就写 `page=null`，并在 `result.json.uncertainty.no_pdf_pages` 说明。

## 4. 端点提及检查

除了 quote 存在，验证器还检查 quote 是否真的提到节点/边的两端（名称、别名、单复数、缩写）。

- 节点证据：quote 必须提到该节点。
- 边证据：quote 必须同时提到 source 和 target。
- 不满足 → `endpoint_not_in_quote`；该条证据剔除；若节点/边没有其他已验证证据，整体进 quarantine。

这一步专门拦截“quote 真实存在，但跟这个实体/关系无关”的错绑。

## 5. 保留规则

| 对象 | 条件 |
|-|-|
| 节点 | ≥1 条 verified evidence；类型合法 |
| 边 | ≥1 条 verified **direct** evidence；端点类型符合词表；`improves/outperforms` 有 condition；无自环/重复 |
| 别名 | 必须能在已验证 quote 中找到，或是已验证全称的机械缩写 |
| 合并 | 见 `references/relation_vocab.md` 与 `scripts/align_entities.py` 的 guards |

被剔除项写入 `quarantine`：

| reason_code | 含义 |
|-|-|
| `quote_not_found` | quote 不在声明页/段 |
| `bbox_mismatch` | bbox IoU 低或格式错误 |
| `page_out_of_range` | 页码越界 |
| `paragraph_not_found` | JATS paragraph_id 不存在 |
| `unsupported_location` | 文本模式声称了 page/bbox |
| `endpoint_not_in_quote` | quote 未提到节点/边端点 |
| `relation_not_in_vocab` | 谓词不在受控词表 |
| `type_invalid` | 端点类型不符合词表 |
| `condition_missing` | `improves/outperforms` 缺 condition |
| `insufficient_direct_evidence` | 节点/边没有足够的 verified direct 证据 |
| `duplicate_edge` | 对齐后重复边 |
| `entity_alignment_conflict` | 合并冲突（无法确定同一对象） |

## 6. 篡改测试（自测已通过）

`scripts/selftest_tamper.py` 对一条边做四种篡改（只改候选 JSON，不改 PDF）：

| 篡改 | 预期 | 实测 |
|-|-|-|
| quote 换词（major difference → minor similarity） | `quote_not_found`，边剔除 | PASS |
| bbox 平移 +5 pt | IoU 0.5927，downgrade，边剔除 | PASS |
| bbox 平移 +50 pt | IoU 0.0，`bbox_mismatch`，边剔除 | PASS |
| 页码改成 999 | `page_out_of_range`，边剔除 | PASS |
| 未篡改对照 | 边保留 | PASS |

JATS 模式另测：给段落证据伪造 `page=1,bbox=[0,0,1,1]` → `unsupported_location`；改 quote → `quote_not_found`。

## 7. 已知限制

- PDF 行末断词用确定性 hyphen repair，不做语义猜测；跨页 quote 需要拆成两段。
- 表格/图片只有在 caption/行文本可抽取时才能作为证据；不推断图像像素。
- quote 规范化会统一引号/连字符/空白，但不会改变词序或同义词。
