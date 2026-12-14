# 绘制规范与补丁格式

规范是 UTF-8 JSON 对象。完整可运行样例见 `examples/minimal_spec.json`，其中全部数值均为合成数据。字段不是科研内容的替代品：执行者必须先读原文和数据，再填写。

## 顶层字段

- `case_id`：原样保留案例 ID。
- `output_contract`：运行时由 `run_case.py` 从 `case.json` 完整复制，不能只保留已知字段。
- `title`：一页标题，不含超过证据的因果或效果断言。
- `canvas`：`width`、`height` 为正数用户单位，`thumbnail_width` 为实际缩略图宽度，`background` 为背景色。内置版式要求宽 800–5000、高 450–5000。
- `reading_order`：固定为 `question → method → result → conclusion`；不同阅读顺序应另制版式，不得只改标签。
- `question`：`text` 与 `source_ids`。
- `method`：1–4 个 `steps`，每步含 `label` 和 `kind:"schematic"`；另有 `source_ids`。
- `claims`：候选主张数组，详见下节。
- `primary_claim_id`：条形图必须等于唯一选中主张；缺证页必须为 `null`。
- `result`：`bar` 或 `evidence-gap`。
- `conclusion`：`text`、`qualifiers` 字符串数组、`source_ids`。
- `sources`：每个来源含稳定 `id`、实际 `path`、`kind`（如 `paper`、`data`、`user-svg`、`synthetic`）。页码、表号和行列定位写在主张的 `evidence.locator`，不只写文件名。
- `limitations`：尚未解决的提取、设计、字体、渲染或人工确认事项。

## 候选主张

每个主张包含：

- `id`、`statement`。
- `evidence.source_id`、`evidence.locator`，可另加 `design`。
- `relationship`：`association`、`causal`、`descriptive` 或 `uncertain`。`causal` 必须同时提供材料支持的 `causal_basis`；脚本不能替作者验证该依据是否充分。
- `selection.selected` 布尔值与 `selection.reason`。未选中也写取舍理由；核心定量图只能有一个选中主张。
- `qualifiers`：主要主张至少一项，例如研究对象、随访时间、单次实验或间接结局。
- 定量主要主张另填 `direction` 和 `comparison`。`reference_group`、`target_group` 必须是图中组 ID；`metric` 为 `absolute_difference` 或 `relative_percent`；`value` 必须与组值重新计算的结果一致；`unit` 明确写 `percentage points`、`%` 或实际量纲，不能混淆。`direction:"no_clear_difference"` 必须另填 `uncertainty_evidence`，说明置信区间、检验或其他不确定性依据；点估计非零并不单独否定该方向。

## 条形结果

```json
{
  "kind": "bar",
  "claim_id": "C1",
  "unit": "%",
  "error_meaning": "原文明确的 SD、SE、95% CI 或其他含义",
  "groups": [
    {"id": "a", "label": "Group A", "value": 62, "error": 4, "value_label": "62%", "color": "#276FBF"}
  ],
  "y_axis": {"label": "Response (%)", "min": 0, "max": 80, "ticks": [0, 20, 40, 60, 80]},
  "note": "Data status and necessary distinction"
}
```

支持 2–6 组、非负误差和正负值；坐标必须包含零，所有值及误差范围均在声明上下限内。非零 `min` 必须提供 `baseline_justification`。脚本不自动改轴、不自动计算误差、不把点估计差解释为显著性。

## 缺证降级

```json
{
  "kind": "evidence-gap",
  "message": "NO QUANTITATIVE RESULT PLOTTED — missing verified group values and scale."
}
```

缺证页不得有选中定量主张，也不得保留看似真实的装饰柱线。`run_case.py` 未找到规范时使用该分支，只陈述“未提供证据映射”，不自动解释论文。

## 局部补丁

补丁对象含非空 `operations`。每项都必须有 `reason`；科研内容改动还应有已登记的 `source_id` 和具体 `locator`。

```json
{
  "operations": [
    {"op": "set_text", "id": "question-text", "value": " Revised question", "reason": "Align with source wording", "source_id": "S1", "locator": "p. 2, final paragraph"},
    {"op": "set_attributes", "id": "bar-b-rect", "attributes": {"fill": "#D1495B"}, "reason": "Match the declared legend mapping"},
    {
      "op": "set_bar_value", "group_id": "b", "value": 48, "error": 5,
      "value_label": "48%", "comparison": {"reference_group": "a", "target_group": "b", "metric": "absolute_difference", "value": -14, "unit": "percentage points"},
      "direction": "decrease", "claim_statement": "Revised evidence-bound statement",
      "source_id": "S2", "locator": "data.csv, row 8", "reason": "Correct a transcription error"
    },
    {"op": "set_conclusion", "value": "Revised qualified conclusion", "reason": "Keep conclusion aligned with corrected result"}
  ]
}
```

`set_bar_value` 同步柱高、已有误差线和值标签，不自动改变比例尺；若主要主张引用该组，必须同步提供一致的 `comparison` 和必要的 `claim_statement`，否则校验失败。组标签与图例文本联动，柱体与图例色块的 `fill` 联动，并同步更新 `source_spec.json`。`set_attributes` 仅允许白名单几何、颜色与变换属性，不允许改 ID、URL、事件或脚本。补丁结束后，所有未授权 ID 的 XML 子树指纹必须保持不变，否则拒绝交付。
