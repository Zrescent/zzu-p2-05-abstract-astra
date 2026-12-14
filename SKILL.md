---
name: graphical-abstract
description: 将论文、数据与任务约束整理为一页有证据链的图形摘要，并对已有 SVG 做可追踪的局部修改；交付分层可编辑 SVG、真实 PNG/PDF、主张—证据—图元映射和可读性检查。适用于 graphical abstract、研究摘要图、论文单页图文摘要及原稿局部修订。不适用于无研究内容的一般海报、纯装饰插画、多页幻灯片或脱离证据自动编造科研结论。
---

# Graphical Abstract

把研究问题、方法、一个核心结果和限定后的结论压缩到一页。科学判断与确定性绘制分离：先从实际材料建立主张和证据，再生成图；不得由题名、领域或常见模式补造实验、数值或结论。

## 运行目录与输入发现

安装后技能根目录为 `/skills/weekly-skill`。所有脚本以 `__file__` 定位资源，不能依赖开发机路径。默认读取：

- `/input/case.json`：保留 `case_id` 与原始 `output_contract` 的全部字段，不改写契约。
- `/input/task.md`：提取画布、受众、必含内容、禁止改动项和交付格式。
- `/input/` 中实际论文、图、表、数据和起始 SVG：逐个登记相对路径、SHA-256、格式与可用性；不假定文件名。
- `/app/work/graphical_abstract.json`：执行者根据材料填写的绘制规范，字段见 `references/spec-schema.md`。

在 `/app/work` 处理，在 `/app/output` 交付。不得把自测示例当成正式案例答案。若 `environment/resources.yaml` 存在，先检查可用资源；不得安装任务未授权的软件或访问凭证。

## 执行顺序

1. **列约束检查表。** 记录目标宽高或物理尺寸、阅读顺序、允许的编辑范围、必须原样保留的组别/单位/比例尺/图例，以及输出契约。起始稿存在时先复制到工作目录并计算哈希，原文件不覆盖。
2. **先写候选主张，再设计画面。** 每个候选主张包含稳定 `C*` ID、原文或数据 `S*` 来源、页/图表/行列定位、证据类型、方向、数值、单位、组别、限定条件、相关或因果属性。列出未选主张及取舍理由。优先选择直接回答研究问题且证据完整的一个结果，不以视觉冲击力替代证据强度。
3. **审查因果与尺度。** 观察性相关只写关联；因果措辞须有任务材料明确支持的设计或识别依据，并填入 `causal_basis`。条形图默认从零起始；非零基线须写明理由。核对差值是相对变化还是百分点，保留误差含义和原比例尺。示意图标注 `schematic`，实测图标注数据状态，二者不共用会让读者误认为实测的视觉编码。
4. **建立主张—图元映射。** 用 `C*`、`S*`、SVG 元素 `id` 连接来源、主张、图形、图例和注释。结果区只突出 `primary_claim_id` 对应结果；次要候选没有充分证据时删除或降级为限定文字，不增设无来源图标。
5. **填写规范并渲染。** 按 `references/spec-schema.md` 写 `/app/work/graphical_abstract.json`。新图使用 `render`；已有 SVG 且仅改局部时使用 `patch`，不得为局部修订重建整页。
6. **尽早保存首版与结果。** 首版即输出 SVG、PNG、PDF、来源记录、映射、检查和 `result.json`；后续修订覆盖工作副本但保留起始稿、补丁和变更报告。`result.json` 的 `output_contract` 必须是输入对象的完整副本。
7. **复查科学内容和渲染。** 逐项核对方向、量纲、组名、数值、比例尺、图例、限定词和来源定位；检查 SVG 分层、文本可选择、ID 唯一、无外链脚本。重开 PNG，生成缩略图，检查目标尺寸与缩略尺寸的字号、裁切和重叠；验证 PDF 文件头，环境有 PyMuPDF 时再解析页数和页面尺寸。
8. **按证据降级。** 缺少核心数据时改用 `evidence-gap`，明确“未绘制定量结果”，不得生成看似真实的柱、线或数值。依赖缺失、SVG 不支持或导出失败时将状态记为 `degraded` 或 `failed`，列出已完成文件和缺口；不能用伪 PNG、伪 PDF 或“验证通过”替代实际检查。

## 脚本接口

依赖与安装见 `references/dependencies.md`。以下命令均可从任意工作目录运行。

### 完整运行时入口

```bash
python /skills/weekly-skill/scripts/run_case.py \
  --input-dir /input --work-dir /app/work --output-dir /app/output
```

入口读取 `case.json`、`task.md` 和材料清单，使用 `/app/work/graphical_abstract.json`；若 case 内嵌 `graphical_abstract_spec` 也可直接使用。未提供规范时生成无科研主张的降级占位页并说明缺证，不自动抽取或编造论文内容。

### 最小新图示例

```bash
python /skills/weekly-skill/scripts/ga.py render \
  /skills/weekly-skill/examples/minimal_spec.json \
  --output-dir /app/output
```

该示例全部是合成数据，页面带有合成示例标记；预期生成一页三分区加底部结论的 SVG/PNG/PDF、缩略图、主张证据表、图元映射和检查记录。

### 原图局部修改

```bash
python /skills/weekly-skill/scripts/ga.py patch \
  /app/work/original.svg --spec /app/work/graphical_abstract.json \
  --patch /app/work/patch.json --output-dir /app/output/patched
```

补丁格式见 `references/spec-schema.md`。支持按 ID 修改文本、白名单属性和条形值；条形值修改同步更新柱高、误差线和值标签，但默认不改变原比例尺，越界时拒绝。输出补丁前后哈希、实际改动 ID、未改元素计数和来源理由。外部原稿不要求预先具有本 Skill 的六个层 ID，保留其原结构并在缺少语义分层时记录警告；只有本 Skill 新建图强制六层。

### 仅复核

```bash
python /skills/weekly-skill/scripts/ga.py validate \
  /app/output/graphical_abstract.svg \
  --spec /app/work/graphical_abstract.json \
  --png /app/output/graphical_abstract.png \
  --pdf /app/output/graphical_abstract.pdf \
  --report /app/output/validation.json
```

脚本对结构错误、缺失来源、比例尺越界和无效数值返回非零。依赖不可用或 PDF 深度解析不可用必须记录为未检查，不得静默算作通过。

## 输出与状态

标准输出包括：

- `graphical_abstract.svg`：背景、问题、方法、结果、结论、注释分层，真实文本与稳定 ID。
- `graphical_abstract.png`、`graphical_abstract.pdf`、`graphical_abstract_thumb.png`。
- `source_spec.json`、`claim_evidence.json`、`claim_element_map.json`、`sources.json`。
- `validation.json`、`export_manifest.json`、`result.json`；局部修改另有 `original.svg`、`patch.json`、`patch_report.json`。

`status=complete` 仅表示约定文件已实际生成且自动检查通过，不等于科学内容已由作者确认。`limitations` 中保留需要人工确认的数据提取、字体替换、视觉阅读和因果依据；`changes` 记录每次修改及未改范围。

## 1.1 证据复核与图形选择

遇到生物机制原图，先逐条登记原论文页码、图号、实验对象、区室、时间点、扰动和对照。把每条边记成起点、终点、激活或抑制、直接证据或推断、原图定位及稳定 ID。关联用无向连线，抑制用平头端，推断用虚线并在图例解释。保持原空间拓扑与比例尺。不要把机制压成柱图。可在工作区用标准库 XML 创建分层 SVG，再以原稿补丁流程交付实际要求的修改。若原稿是位图，保留原件并将新增内容独立分层，标明无法逐对象编辑的区域。对比修改前后同尺寸栅格，逐一核对差异是否落在允许区域，另查箭头端点、文字遮挡和颜色。

对每组一行的 UTF-8 CSV，优先在 result 内增加如下字段，列名按真实文件调整，路径相对执行目录或指向实际输入。

```json
"csv": {"path":"data.csv","group":"arm","value":"rate","error":"spread","unit":"unit"}
```

按 label 精确匹配唯一组名，单位、数值、误差须一致。无误差时两处均省略 error。source_spec.json 记载 SHA-256 和 csv_line。版本变化须先回查材料、更新来源和规范，再重新绘制。原始重复测量须另存有脚本可复现的汇总表并记录样本量与统计定义。value_label 可省略，显式时须为数字加单位。修改数值时自动重建标签。检查结论和自由文本是否仍成立。
