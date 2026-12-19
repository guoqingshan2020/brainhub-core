# ADR 0018：离线逐命题审核绑定与分歧处理

- 日期：2026-12-09
- 状态：独立离线实验，不接生产，不替代人工验收
- 关联：[开放式蒸馏验收标准](../development/open-distillation-acceptance.md)

## 决策与数据流

新增 `distillation_review.py`，不调用模型，不读凭据，不访问数据库/Vault。
先组织来源和核心命题 ledger，校验引用后生成 SHA256，再加入候选命题和生成元数据。
评审包 hash 包括来源、核心命题、候选、证据和生成元数据。
哈希采用排序键、保留数组顺序的 UTF-8 JSON；证据为 Python 字符区间 `[start, end)`，
不是字节偏移。每条引用必须指向存在的来源、区间有效且 quote 逐字一致。
核心命题必须有证据；候选可无证据用于表示不可核实，但不能获得 supported 标注。

审核记录绑定整个评审包 hash，必须逐项覆盖所有候选、不得重复编号或包含未知命题。
判断由外部标注提供：supported / contradicted / unsupported / ambiguous / unverifiable。
不对正文做关键词推断，也不把引用存在当作来源语义支持的证明。
supported 必须有结构有效的证据且标注 evidence_valid=true；非 supported 不得贡献核心命题覆盖。
所有理由必须非空，摘要不回显理由、来源正文、候选或审核者代号。

## 合并与裁决

- 零或一份审核：awaiting_review，不计算合并质量指标。
- 两份不同 reviewer_id 的审核分别校验；不同代号不证明实际为不同自然人。
- 对任一候选的标签、证据有效性或覆盖集合有分歧：needs_adjudication，指标为空。
- 裁决者必须使用不同代号，裁决记录绑定两份原审核 hash 和同一内容包 hash。
  原审核修改（包括理由）后，旧裁决不能沿用。
- 裁决提交完整决策表；不得顺便推翻双方已一致的命题判断。
- 有明确冲突/新增事实/不可核实：blocked；有歧义：needs_review；
  支持但未覆盖全部必需核心命题：coverage_gap。
- 全部支持且必需覆盖完整：仅 ready_for_quality_review，不是 accepted。

分别给出 supported/全部输出命题、已覆盖必需/全部必需核心命题、
声明证据有效/全部输出命题的分子分母；分母为零则 ratio=null，不伪造百分之百。
不报告冗余/实用性或成本目标已达标，当前没有相应人工输入或批准门槛。

## 权限与可信边界

所有结果固定 review_required=true、acceptance=not-established、publication_allowed=false。
kind=simulated 永远只是模拟；human-declared 也只表示外部自述，identity_verified 始终为 false，
human_semantic_review 始终 pending。此模块没有鉴权、签名、审计存储或真实身份认证。
哈希只能检查内容绑定，不能证明是谁审核、何时审核或 ledger 真正在候选生成前编写。
同样不能证明引用支持候选、候选已充分拆成原子命题、核心命题清单完整或标注没有串通。

本模块不读取磁盘的真实业务材料，不写正式证据关系、状态或发布记录。
未来生产接入必须另行设计服务端身份/授权/审计及数据库修订绑定，不将离线 JSON 作为权威数据库。
不修改现有 Worker/API、模板准入层、已冻结云协议或历史结果。

## 离线演练

固定新编双段虚构材料，先构造四个核心命题 ledger，再创建手写候选和模拟审核。
这不是云输出，不是新留出集，也不是人工语义验收。
包含等待、单人、共识、分歧、裁决阻断、歧义、覆盖缺口与内容修改失效八类场景。
见 [演练报告](../development/offline-distillation-review-2026-12-09-review.md)。
