# 受控关系词表（v1.0.0，冻结）

> 机器可读版本：`config/relation_vocab.json`。边的 `relation` 只能取下列 12 个值。
> 词表外的谓词一律进 `quarantine`，`reason_code=relation_not_in_vocab`，**不做就近映射**。

## 方向约定

边写作 `source <relation> target`。`source` 是动作/部分/主张的发出者，`target` 是对象/整体/被支持的主张。

## 12 个谓词

| # | 谓词 | 中文 | source → target | 条件 | 典型证据 |
|-|-|-|-|-|-|
| 1 | `uses` | 使用 | method → method/component | 可选 | “DenseNet uses dense connectivity” |
| 2 | `improves` | 改进 | method → method/component | **必填** | 明确说比 target 更好/更低误差/更易训练 |
| 3 | `outperforms` | 优于 | method → method | **必填** | 明确的实测优越结果（数据集/指标） |
| 4 | `compares_with` | 对比 | method → method | 可选 | 中性比较；不主张优劣 |
| 5 | `evaluated_on` | 在……上评测 | method → dataset | 可选 | 在某个数据集/基准上训练或评测 |
| 6 | `targets` | 面向任务 | method → task | 可选 | 方法用于某任务 |
| 7 | `measured_by` | 以……度量 | method → metric | 可选 | 用某指标报告性能 |
| 8 | `part_of` | 属于 | component → method | 可选 | 组件属于某方法/架构 |
| 9 | `derived_from` | 衍生自 | method → method | 可选 | 明确扩展/改编自另一方法 |
| 10 | `supports` | 支持 | finding → finding | 可选 | 一个发现支持另一个结论 |
| 11 | `contradicts` | 矛盾 | finding → finding/method | 可选 | 明确反驳/挑战某结论 |
| 12 | `authored_by` | 作者 | method → researcher | 可选 | 论文署名/贡献声明 |

## 判定规则

1. **方向**：`A outperforms B` 表示 A 更好；反过来不自动成立。
2. **条件**：`improves/outperforms` 必须写 `condition`，如 `ImageNet top-1 error; 152 layers`、`CIFAR-10; lower error with fewer parameters`。没有条件的优劣边直接拒收（`condition_missing`）。
3. **直接证据**：边至少 1 条 `strength=direct` 的已验证证据，quote 同时提到两端并含触发词；仅共现/综述转述不算。
4. **中性优先**：原文说 “on par / comparable / similar” 时只能用 `compares_with`，不能升级为 `outperforms`。
5. **不合并条件**：不同论文/不同数据集的结果不能合成一个结论；不同条件的边保持独立。
6. **未知谓词**：模型自造谓词（如 `beats_on`、`related_to`）→ `quarantine`，不映射到 `outperforms`/`compares_with`。

## 端点类型约束

| 谓词 | 允许 source 类型 | 允许 target 类型 |
|-|-|-|
| `uses` | method | method, component |
| `improves` | method | method, component |
| `outperforms` | method | method |
| `compares_with` | method | method |
| `evaluated_on` | method | dataset |
| `targets` | method | task |
| `measured_by` | method | metric |
| `part_of` | component | method |
| `derived_from` | method | method |
| `supports` | finding | finding |
| `contradicts` | finding | finding, method |
| `authored_by` | method | researcher |

类型不符 → `type_invalid` 进 `quarantine`。

## 常见错误

- 把 “DenseNet performs on par with ResNet, with fewer parameters” 写成 `outperforms`。正确写法：`compares_with`，条件写 “ImageNet top-1; on par with fewer parameters”。
- 把 “ResNet reduces top-1 error by 3.5%” 写成 `outperforms ResNet`（自环）。应写成与 plain network 的对比，或 `compares_with`/`improves` 明确 target。
- 把 “we cite ResNet” 写成 `uses`。引用不等于采用。
- 把不同论文的同名方法当成同一实验对象。方法名相同不代表样品/模型实例/条件相同。
