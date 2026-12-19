# ADR 0017：模板来源的保守准入层（独立实验）

- 日期：2026-12-09
- 状态：离线实现，未接生产或已冻结云入口
- 关联：[ADR 0015](0015-controlled-claim-constraints.md)、[ADR 0016](0016-source-bound-template-experiment.md)

## 背景：槽位一致不等于已理解槽位

受控解析器允许中文/数字槽位，槽位内部可能继续包含逻辑运算。
例如多重“且”、嵌套“或”、条件内否定、动作内建议和量词，仍可能被当作不透明文本解析。
模板复制这些槽位不一定产生错误，但系统并未证明改写前后的作用域等价。
不能因为两个签名相同，就把复杂来源纳入“已验证受控语法”的能力声明。

## 决策

新增 `template_admission.py`，不改动已冻结的解析器、渲染器和云实验。
独立实验入口 `render_admitted_plan(sources, plan)` 在检查计划/生成任何卡片前，
对整批来源检查；任一来源需要复核就阻断整批，不做部分生成或隐式降级。

- 完整句式不能解析：`SOURCE_CONSTRUCTION_UNSUPPORTED`。
- 非语法槽位含保守逻辑/规范/顺序等标记：`SOURCE_OPAQUE_SLOT_REVIEW_REQUIRED`。
- 没有有效非照抄模板：`SOURCE_NO_RENDERABLE_VARIANT`。
- 来源集合错误：固定异常码 `TEMPLATE_ADMISSION_INVALID_INPUT`。
- 被阻断批次：固定异常码 `TEMPLATE_ADMISSION_REVIEW_REQUIRED`。
- 准入仅叫 `eligible_for_template_experiment`；不叫语义通过或发布许可。

assessment 只返回代码、角色和原始字符起止区间，不返回正文、槽位值或命中的词。
受准入包装的卡片追加 admission_version，保留既有 generation_method、
model_role、review_required 和 acceptance。原始 renderer 行为不变。

## 有意保守及不能保证的事项

标记列表是子串启发式，只能提示复核，既不是完整中文逻辑词表，也不是安全或语义证明。
“不锈钢”会因“不”被转待审，存在已知误拦；不通过放宽规则追求本轮分数。
来源中本来就明确给出的排序方向仍可作为槽位文本保留；这不是模型擅自增加方向。
未列出的复杂结构仍可能通过，槽位内部逻辑理解并没有被解决。

当前阻断只作用于新包装接口，既有云 CLI 和生产没有自动获得保护。
不能据此重算旧云报告；未来接入需新协议、新材料和独立审核。
所有结果仍需审核；没有真实模型质量或人工语义验收结论。

## 验证与后续

新编固定虚构开发例包含 18 个来源准入场景、16 个候选变异场景，
旧模板可渲染但新层转待审的场景为 10 个。判断预期在运行前手写，
但仍由同一开发代理编写，不是外部人员独立语义审核，也不是留出盲测。
详见 [离线报告](../development/template-boundary-offline-2026-12-09-review.md)。
下一步应按 [开放式蒸馏验收标准草案](../development/open-distillation-acceptance.md)
组织独立标注与盲测；没有经过此流程，不将模板渲染提升为通用总结能力。
