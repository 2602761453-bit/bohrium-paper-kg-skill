# result.json 输出契约

平台要求每个案例返回结构化结果：保留输入标识、主结果、证据/来源定位、运行状态和不确定性。本 Skill 的 `result.json` 在平台 `output_contract` 字段之外，补充以下信封字段。

## 1. 最小结构

```json
{
  "case_id": "case-001",
  "status": "success",
  "graph_path": "graph.json",
  "queries_path": "queries.json",
  "validation_path": "validation_report.json",
  "summary": {
    "papers": 2,
    "nodes": 23,
    "edges": 19,
    "shared_entities": 4,
    "merge_records": 7,
    "queries_executed": 6,
    "evidence_verified": 57,
    "evidence_rejected": 1
  },
  "uncertainty": {
    "unreported": ["..."],
    "conflicts": ["..."],
    "quarantine_reasons": {"endpoint_not_in_quote": 1},
    "no_pdf_pages": true
  },
  "sources": [
    {"paper_id": "P1", "title": "...", "path": "...", "sha256": "..."}
  ]
}
```

## 2. 字段说明

| 字段 | 要求 |
|-|-|
| `case_id` | 从 `case.json` 原样复制，不得自造 |
| `status` | `success` / `partial` / `failed`，见下 |
| `graph_path` | 相对 `/app/output` 的路径 |
| `queries_path` | ≥3 个真实查询结果 |
| `validation_path` | 每条证据的校验记录与剔除原因 |
| `summary` | 只放实际运行得到的计数，不自造分数 |
| `uncertainty.unreported` | 源文未报告、无法判断的项 |
| `uncertainty.conflicts` | 保留为 `keep_separate` 的冲突/不同对象 |
| `uncertainty.quarantine_reasons` | 按 reason_code 的剔除计数 |
| `uncertainty.no_pdf_pages` | 文本模式必须为 true，并在说明中写“无 PDF 页码” |
| `sources` | 每篇论文的 `paper_id`、标题、路径、sha256 |

## 3. status 判定

| status | 条件 |
|-|-|
| `success` | 所有输入材料可读；节点/边均有已验证证据；查询跑通；schema 校验通过 |
| `partial` | 部分材料不可读/无法解析；或只提交通过校验的子图；或查询部分无结果但已说明 |
| `failed` | 没有可读材料，或无法生成任何有证据的节点/边 |

`partial` 必须写清限制，例如：

```json
{
  "status": "partial",
  "uncertainty": {
    "unreported": ["secondary paper has 2 unreadable scanned pages; their claims were not extracted"],
    "no_pdf_pages": true
  }
}
```

## 4. 合并平台 output_contract

1. 从 `case.json` 读取 `output_contract`（字段名以实际输入为准）。
2. 在 `result.json` 中保留所有原始字段；本 Skill 的字段作为补充，不改名、不删除。
3. 如果平台要求 `main_result`/`answer`/`structured_fields`，把图谱摘要或查询结果填进去，并在 `graph_path` 指向完整图。
4. 不写“模拟分数”“预期得分”“benchmark 结果”；这些应由平台记录。

## 5. 产物清单

| 文件 | 内容 |
|-|-|
| `graph.json` | 最终图谱（schema v1.0.0） |
| `queries.json` | 查询结果 + 证据 |
| `validation_report.json` | 逐条证据校验与 quarantine |
| `result.json` | 案例信封 |
| `graph.cypher` | 可选 Neo4j 导入 |
| `queries.cypher` | 可选 Cypher 查询 |
| `tamper_test_report.json` | 可选防篡改自测 |

## 6. 诚实性检查

- [ ] 每个节点/边在 `graph.json` 中有 `verified=true` 证据。
- [ ] JATS 模式 `page/bbox=null`，没有伪造页码。
- [ ] `summary` 的计数与 `graph.json` 一致。
- [ ] `status=partial` 时写清缺什么。
- [ ] 没有把 `compares_with` 写成 `outperforms`。
- [ ] 没有把不同论文的条件/样本/数值合成一个结论。
