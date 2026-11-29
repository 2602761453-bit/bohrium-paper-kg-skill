# 图谱查询手册

所有查询只过滤已经通过 `validate_evidence.py` 的节点/边；不会把 `compares_with` 升级成 `outperforms`。

## 运行

```bash
# 全部 7 个
python scripts/query_graph.py --graph /app/output/graph.json --all \
  --out /app/output/queries.json --quiet

# 单个
python scripts/query_graph.py --graph /app/output/graph.json --query q1
```

## q1 — 哪些方法直接优于 ResNet，条件是什么？

```bash
python scripts/query_graph.py --graph graph.json --query q1
```

返回：

```json
{
  "query_id": "q1",
  "result": {
    "matches": [
      {
        "source": "DenseNet",
        "target": "ResNet",
        "relation": "outperforms",
        "condition": "lower error rates with fewer parameters; CIFAR/SVHN (Table 2)",
        "evidence": [
          {
            "quote": "DenseNets achieve lower error rates while using fewer parameters than ResNet.",
            "page": 5,
            "bbox": [50.112, 360.273, 545.111, 379.248]
          }
        ]
      }
    ]
  }
}
```

用途：验证有向关系与适用条件；没有命中时返回空 + `uncertainty`，不猜。

## q2 — 哪些方法在 ImageNet 上优于 ResNet？

```bash
python scripts/query_graph.py --graph graph.json --query q2
```

关键设计：**严格过滤** `outperforms` 且条件/证据含 `ImageNet`。当前图里没有这样的边，因此：

- `strict_matches = []`；
- `near_misses_compares_with` 返回 DenseNet 与 ResNet 在 ImageNet 上 “perform on par … fewer parameters” 的 `compares_with` 边；
- `uncertainty` 明确写“没有直接 outperforms 边；不把 on par 升级成 outperforms”。

这是“查得到、回得去”与“不夸大”的平衡：查询可以返回空，但必须解释为什么空、附近有什么证据。

## q7 — 哪些方法在 SVHN/CIFAR 上优于 ResNet？（q2 的正向对照）

```bash
python scripts/query_graph.py --graph graph.json --query q7
```

与 q2 同样的严格 `outperforms` 过滤，但数据集换成图里确实有直接证据的 `SVHN`：

```json
{
  "query_id": "q7",
  "result": {
    "strict_matches": [
      {
        "source": "DenseNet",
        "target": "ResNet",
        "condition": "lower error rates with fewer parameters; CIFAR/SVHN (Table 2)",
        "evidence": [
          {
            "quote": "DenseNets achieve lower error rates while using fewer parameters than ResNet.",
            "page": 5,
            "bbox": [50.112, 360.273, 545.111, 379.248]
          }
        ]
      }
    ]
  }
}
```

q2 与 q7 一起用，说明“同一查询模板在不同数据集上返回不同结果”，且空结果不是脚本失败。

## q3 — DenseNet 的证据邻域

```bash
python scripts/query_graph.py --graph graph.json --query q3
```

返回 DenseNet 的全部出边/入边：`uses` dense connectivity、`evaluated_on` ImageNet/CIFAR-10/CIFAR-100/SVHN、`measured_by` error rate/top-1 error、`compares_with` ResNet（两种条件）、`outperforms` ResNet、`authored_by` Gao Huang。每条边带 quote 与 page+bbox。

## q4 — 两篇论文共享哪些实体，为什么合并？

```bash
python scripts/query_graph.py --graph graph.json --query q4
```

返回 `paper_ids` 长度 ≥2 的节点（ResNet、ImageNet、CIFAR-10、top-1 error），并列出对应的 `merge_records`：

```json
{
  "name": "ResNet",
  "paper_ids": ["P1", "P2"],
  "merge_records": [
    {
      "merge_id": "M0001",
      "basis": [
        {"code": "explicit_apposition", "detail": "Residual Networks (ResNets)", "evidence_ids": ["E0004"]},
        {"code": "synonym_lexicon", "detail": "Deep Residual Learning -> ResNet", "evidence_ids": ["E0006"]},
        {"code": "cross_paper_same_surface", "detail": "same surface in P1 and P2"}
      ]
    }
  ]
}
```

用途：证明“防重复节点”和“合并依据可审计”。

## q5 — DenseNet 与 ResNet 之间到底有哪些证据关系？

```bash
python scripts/query_graph.py --graph graph.json --query q5
```

返回 3 条边：

- `DenseNet outperforms ResNet`（CIFAR/SVHN，更低的 error、更少参数）；
- `DenseNet compares_with ResNet`（“major difference”，无优劣）；
- `DenseNet compares_with ResNet`（ImageNet，on par，更少参数/计算）。

三条边各自带 quote/page/bbox，条件不同，不能合并成一个结论。

## q6 — 哪些候选被剔除，为什么？

```bash
python scripts/query_graph.py --graph graph.json --query q6
```

返回 `quarantine` 汇总，例如 `endpoint_not_in_quote: 1`，并列出原始 quote 与 `failed_evidence_ids`。这是“找不到证据就剔除/降级”的可审计输出。

## 可选：Cypher

```bash
python scripts/query_graph.py --graph graph.json --all --out queries.json \
  --export-cypher graph.cypher --export-query-cypher queries.cypher --quiet
```

`graph.cypher`：

```cypher
MERGE (n:Entity {id:'N0001'}) SET n.name='ResNet', n.type='method';
MATCH (a:Entity {id:'N0005'}), (b:Entity {id:'N0001'})
MERGE (a)-[r:REL {id:'R0001'}]->(b)
SET r.relation='outperforms', r.condition='lower error rates...';
```

`queries.cypher` 给出 3 条示例：

```cypher
// 直接优于 ResNet 的方法
MATCH (s:Entity)-[r:REL {relation:'outperforms'}]->(t:Entity {name:'ResNet'})
RETURN s.name, r.condition, r.id;

// DenseNet 邻域
MATCH (n:Entity {name:'DenseNet'})-[r:REL]-(m:Entity)
RETURN m.name, r.relation, r.condition;

// 跨篇共享实体
MATCH (n:Entity)
WHERE size(n.paper_ids) >= 2
RETURN n.name, n.type, n.paper_ids;
```

注意：Cypher 里的 `paper_ids` 依赖 Neo4j 列表属性；如果使用其他图数据库，请按该库的类型系统调整导入脚本。
