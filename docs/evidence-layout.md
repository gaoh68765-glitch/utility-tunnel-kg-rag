# 证据格式 A/B 对照

## 对照设计

使用同一 Qwen2.5-3B、提示词、上下文、解码设置和召回证据，以文档＋图谱组为基础。A 把证据逐条列出。B 遇到单设备的表单或归档问题，且召回中有唯一完整路径时，把关系串成「设备 → 区域 → 表单 → 档案夹」，分行标明每一跳的源证据编号。其余证据保留。两组的检索结果逐题一致。

先用开发题 `rel-07` 调整格式。初版把编号放在箭头中，模型曾把 `KG-16` 当成业务表单号。最终格式把实体值和证据编号分开。随后分别跑 50 道回归题和 [12 道新措辞验收题](../data/path_check_cases.json)。验收题在格式试验前已写好，仍使用同一份虚构台账。

## 结果

| 受格式影响的题目 | 列表事实正确 | 关系链事实正确 | 列表事实及引用均通过 | 关系链事实及引用均通过 |
| --- | ---: | ---: | ---: | ---: |
| 50 道回归题中符合路径条件的 10 道 | 5/10 | 8/10 | 4/10 | 8/10 |
| 12 道新措辞题中符合路径条件的 8 道 | 2/8 | 4/8 | 0/8 | 4/8 |

判分要求返回 `answered` 并回答完整事实。引用通过还要求给齐支持结论的关联证据，引用编号有效。两套题在两个格式下共评测 124 条，实际模型请求 110 次，其余由澄清分支直接回复。

全套回归题中，状态匹配为 39/50 和 42/50。其余 40 道题的提示词完全相同，仍有 3 道的答案或引用文本出现差异，其中 `rel-10` 的引用支持变差。因此这些题的单次差异无法归因于证据格式。

两套题使用的是同一份小型虚构台账。项目默认采用原始列表，关系链可用 `--evidence-layout path` 复测。 网页也可以在证据格式中选择「关系链」。

## 逐题观察

- `rel-07` 问 P-05 的巡检要选哪张表。列表版回答无法确认，关系链版答出 R-04，引用 `KG-12` 和 `KG-16`。
- `path-check-05` 的两组都答出档案夹 B，链式格式补齐了表单关系的引用 `KG-05`。
- `path-check-03` 两组都未答出上一轮设备的表单号。`path-check-08` 虽给对了档案夹，却把归档对象写成设备编号，两组都按错误计。

## 复跑

设置[生成评测中的模型环境变量](generation-evaluation.md#基线设置与复跑)，使用当前代码运行。输出路径应指向未创建的文件。

```powershell
foreach ($layout in "list", "path") {
    python evaluate.py --suite benchmark --mode text_graph --evidence-layout $layout --infer --out "artifacts/evidence-$layout-regression.json"
    python evaluate.py --suite benchmark --cases data/path_check_cases.json --mode text_graph --evidence-layout $layout --infer --out "artifacts/evidence-$layout-holdout.json"
}
```
