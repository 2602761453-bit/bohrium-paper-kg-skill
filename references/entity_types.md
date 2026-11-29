# 实体类型（8 类，冻结）

> 机器可读版本：`config/entity_types.json`。节点 `type` 只能取下列之一；类型不符 → `type_invalid`。

| 类型 | 定义 | 例子 | 不是 |
|-|-|-|-|
| `method` | 可被使用/比较的方法、模型、框架、算法 | ResNet、DenseNet、Transformer、BERT | residual connection（component） |
| `component` | 架构元素、训练技巧、子模块 | shortcut connection、batch normalization、dense connectivity、ReLU | ResNet（method） |
| `dataset` | 数据集/基准 | ImageNet、CIFAR-10、SVHN | ILSVRC 2015（竞赛/task，除非原文明确等同） |
| `metric` | 量化指标 | top-1 error、top-5 error、accuracy、F1 | 3.57%（数值，不是指标） |
| `task` | 方法面向的任务 | image classification、object detection、machine translation | ImageNet（dataset） |
| `material` | 材料/化合物/样品（科学案例） | neotame、Li+、graphene | 方法名 |
| `researcher` | 论文作者/明确署名的研究者 | Kaiming He、Gao Huang | 被引用的相关工作作者（不是本文作者） |
| `finding` | 论文明确陈述的结论/发现 | degradation problem、vanishing gradient | 章节标题/宽泛主题 |

## 使用规则

1. **一个节点一个类型**；不要把方法同时标成 dataset。
2. 方法 vs 组件：可独立作为基线被比较的 → `method`；是某方法内部构造 → `component`。
3. 同名不同类：保持分开，写 `keep_separate`/`type_mismatch`，不要合并。
4. 研究者只在本文署名/明确贡献时建节点；被引作者是 related work，不是本文作者。
5. `material` 用于材料/化学/生物样品；通用方法术语不要放进来。
6. 结论/发现必须是原文明确说的，不是读者推断的主题。

## 与关系词表的配合

每个谓词对 source/target 类型有约束（见 `references/relation_vocab.md`）。例如：

- `evaluated_on` 只允许 `method → dataset`；
- `part_of` 只允许 `component → method`；
- `authored_by` 只允许 `method → researcher`。

类型不匹配的边会被 `build_graph.py` 拒绝，并写入 quarantine。
