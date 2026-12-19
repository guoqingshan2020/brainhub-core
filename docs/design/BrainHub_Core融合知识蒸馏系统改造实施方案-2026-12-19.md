# BrainHub Core 融合知识蒸馏系统改造实施方案

> 版本：1.0  
> 日期：2026-12-19  
> 仓库：<https://github.com/guoqingshan2020/brainhub-core>  
> 基线：公开 `main` 分支；开发开工前须重新核对本地 commit SHA、代码、迁移和测试结果。  
> 用途：供产品、架构、前后端、AI 工程、测试和运维团队实施。

## 0. 执行摘要

### 0.1 总体结论

以 **BrainHub Core 作为唯一技术底座**，把原规划的知识蒸馏系统作为其专业业务能力增量建设。不另起一套平行系统，不复制来源、书籍、文件版本、知识卡、证据、权限和发布体系。

保留并复用 BrainHub 已有的本地来源导入、不可变原始快照、文档解析、章节/段落/页码/分块、候选 JSON Schema、证据精确匹配、Inbox、人工核验、发布/归档和 FTS 检索基础。将其逐步服务化、数据库化、多人化。

新增重点：
- `KnowledgeItem / KnowledgeRevision / Claim / Evidence` 统一知识模型；
- 分阶段蒸馏任务和 Worker；
- 质量评价与 SOLO 评价；
- Claim 级人工审核；
- 课程标准、教材知识、命题规范、SOLO 评价四个专业知识域；
- 模型网关、共享发布、混合检索和跨书综合。

### 0.2 目标闭环

1. 用户在私人 Workspace 登记书籍并上传文件。
2. 系统创建不可变文件版本，解析章节、段落、页码和 Segment。
3. 用户创建蒸馏任务，Worker 分阶段抽取知识、Claim 和 Evidence。
4. 自动校验候选结果，写入私人 Inbox，不自动发布。
5. 用户/审核员逐条查看 Claim 与原文 Evidence，作出通过、退回或拒绝决定。
6. 通过的知识形成不可变修订；如需共享，另行提交审核并生成独立共享快照。
7. 检索只返回有权访问且状态允许检索的知识，并可追溯到来源版本和证据定位。

### 0.3 明确不做

- 不建立第二套书籍/来源/证据/知识卡/权限数据库。
- 不允许 PostgreSQL 与 Markdown/Vault 同时作为在线可写权威。
- 不把任务完成等同于知识审核通过或共享发布。
- 不在身份、Workspace、RLS 未验收前开放真实多用户业务。
- 不在首期拆微服务；采用模块化单体 + 独立 Worker。
- 不自动发布 AI 生成知识。
- 不默认将私人原书发布到共享空间。

---

## 1. 仓库基线与现状分级

### 1.1 必须核对的仓库文档

- README：<https://github.com/guoqingshan2020/brainhub-core>
- `docs/architecture/0004-database-authority.md`
- `docs/architecture/0005-identity-workspace-foundation.md`
- `docs/design/BrainHub_数据库权威与Markdown_Git归档_评审及落地设计.md`
- `docs/design/BrainHub_V2.1_多用户隔离共享与跨设备部署详细设计方案.md`
- `docs/design/BrainHub_V3.0_逐页面开发规格与前后端联调规范.md`
- `docs/development/v3.0-implementation-plan.md`
- README 中列出的后续 ADR、质量验证和实施记录。

### 1.2 能力状态分级

以下为公开 README/设计文档所呈现的基线，不替代本地代码审计：

| 能力 | 当前状态判断 | 改造动作 |
|---|---|---|
| Markdown/TXT/PDF/DOCX 本地导入 | 0.2.0 本地闭环已实现 | 保留并抽象为 Source 服务 |
| SHA256、版权说明、不可变原始快照 | 本地已实现 | 保留，增加对象存储适配 |
| 章节、段落、物理页码、版本化分块 | 本地已实现 | 保留并固化证据引用版本 |
| 候选 JSON Schema 校验 | 本地已实现 | 升级为版本化输出契约 |
| 短证据精确匹配 | 本地已实现 | 扩展为 Claim-Evidence 绑定校验 |
| Inbox、人工核验、发布、归档 | 本地 CLI 闭环已实现 | 迁移到在线审核工作流 |
| SQLite FTS5 中文检索 | 本地已实现 | 在线版迁移 PostgreSQL FTS |
| 身份、会话、私人 Workspace API | V3 初版/持续演进 | 重新核对代码和测试 |
| PostgreSQL 身份、RLS、审计、Outbox | 有初版及阶段记录 | 不视为生产就绪，补隔离/故障测试 |
| Web 前端 | 有原型/局部实现 | 按真实 API 和权限验收 |
| 知识正文/修订在线迁移 | README 仍列有未完成项 | 作为关键迁移工作 |
| 共享知识完整流程 | 目标设计/部分基础 | 补快照、审核、独立发布、撤销 |
| 自动蒸馏 | 有实验与 Prompt/JSON 路线，质量边界仍需验收 | 建设阶段式生产流水线 |
| 完整 Worker、队列、断点续跑 | 不应视为已完成 | 建设 Task Runtime |
| SOLO 专业评价 | 需新增/系统化 | 建设评价引擎和量规 |
| 四个教育专业知识域 | 需新增/扩展 | 统一知识底座上的专业域 |
| MCP、RRF 混合检索 | 目标能力/未完成项 | 后续阶段实施 |

**M0 必须形成代码现状盘点表**：每项能力记录源码路径、迁移文件、测试命令、最近测试结果和状态。计划文档、静态原型和实验结果不能代替验收。

### 1.3 继承的架构决策

继承 ADR 0004：
1. PostgreSQL 是目标多人平台在线正文、修订、证据关系、审核、共享、权限、任务、预算、审计和 Outbox 的唯一权威。
2. 原书和大文件放在私有不可变对象或受控资产卷；数据库保存归属、版本、Hash、大小和引用。
3. 被正式知识引用的解析文本、证据片段和定位必须固化，不能依赖未来重新解析。
4. 正文首期只在不可变修订中保存 `content_markdown`；Markdown/Git 只做导出归档，不做第二写入口。
5. Outbox 事件与索引、导出、归档消费者采用幂等交付、乱序保护、租约和死信。
6. 共享内容冻结指定修订和最小必要证据，审核后生成独立共享修订。
7. FTS、向量、缓存属于派生层；召回、回读、下载、任务执行和模型输入均重新授权。
8. 迁移必须有只读窗口、幂等映射、Hash/证据/权限校验、导出和恢复演练。
9. RLS 是纵深防御，不替代 API 业务授权。

继承 ADR 0005：默认健康检查入口不能被环境变量无意开放；平台应用显式工厂启用；不信任客户端提交的 user/workspace/role；会话、账号、角色和成员状态必须重新校验。

---

## 2. 产品范围和角色

### 2.1 角色

| 角色 | 职责 | 默认数据范围 |
|---|---|---|
| 普通用户/知识创建者 | 管理私人资料、创建任务、编辑知识、提交审核 | 本人授权 Workspace |
| 教研员/专业编辑者 | 维护课程标准、教材知识、命题规范 | 被授权专业空间 |
| 内容审核员 | 核验 Claim、Evidence、评价依据 | 分配的审核快照和必要证据 |
| 共享审核员 | 审查共享范围、版权、隐私 | 共享申请快照 |
| 模型管理员 | 供应商、模型、路由、Prompt、预算 | 模型配置和脱敏用量 |
| 系统管理员 | 用户、角色、空间元数据、平台参数 | 管理元数据，不默认读私人正文 |
| 运维管理员 | 队列、Worker、存储、备份、健康 | 运行元数据和脱敏日志 |
| 审计员 | 查看安全和业务审计 | 授权审计范围 |

角色不是单一用户字段；权限由主体、Workspace 成员、资源归属、资源状态、动作权限和共享授权共同决定。

### 2.2 首期范围

- 多用户身份、Workspace、权限与 PostgreSQL 在线权威验收；
- Source/Book、文件版本、解析版本、章节、Segment；
- KnowledgeItem、Revision、Claim、Evidence、Relation；
- 蒸馏任务、阶段、产出、运行日志；
- 质量评价、SOLO 评价；
- Claim 级审核和共享发布；
- 四个专业知识域；
- Web 管理端、REST API、Worker、Outbox；
- 备份、恢复、审计和部署运维。

暂不纳入：公共自助注册、自动发布、无授权跨空间检索、双向 Vault/Git 同步、复杂自主 Agent 写入正式知识、完整 LMS/学生画像系统。

---

## 3. 目标架构

### 3.1 架构形态

首期采用 **模块化单体 + 独立 Worker 进程**：
- FastAPI 提供 REST API；
- Worker 执行解析、蒸馏、评价、索引、归档任务；
- PostgreSQL 是业务权威；
- 私有对象存储保存原书和大体积产物；
- Redis 可用于队列协调、缓存、限流，但业务任务状态不只存在 Redis；
- PostgreSQL FTS 先满足全文检索；pgvector 在权限过滤和检索评测通过后接入；
- 模型调用统一经 Model Gateway；
- 前端可沿用当前 Web 实现逐步演进；确认代码现状后再决定是否全面统一 Vue3 + TypeScript。

### 3.2 模块职责

| 模块 | 职责 | 不负责 |
|---|---|---|
| identity | 用户、会话、认证、角色授予 | 私人知识正文 |
| workspace | 空间、成员、配额、访问策略 | 知识内容 |
| sources | 来源/书籍、文件版本 | 蒸馏任务状态 |
| assets | 文件对象、Hash、扫描、下载授权 | 知识审核 |
| parsing | 文档解析、章节、段落、分块 | 事实判断 |
| knowledge | 条目、修订、Claim、Evidence、Relation | 供应商选择 |
| distillation | 任务和流水线、候选输出 | 直接发布知识 |
| evaluation | 质量评价、SOLO、量规 | 最终人工审核 |
| review | 审核队列、决定、复审 | 修改原书 |
| domains | 课程标准、教材、命题、SOLO 专业语义 | 重复文件/证据系统 |
| publication | 共享快照、发布、撤销 | 修改私人修订 |
| model_gateway | 供应商、模型、路由、预算、用量 | 业务流程编排 |
| task_runtime | 队列、Worker、租约、重试、死信 | 业务语义判断 |
| retrieval | 权限范围内检索 | 知识权威 |
| archive | Markdown 导出、Git 归档 | 在线正文写入 |

### 3.3 复用原则

复用已有文件 Hash、不可变快照、解析器、章节/分块、候选 Schema、证据匹配、Inbox/人工核验、稳定 ID、审计和 CLI 本地能力。旧代码若与 Vault/SQLite 耦合，先抽象接口，再实现 PostgreSQL/对象存储适配器；不要长期通过新模块调用旧 CLI 子进程。

---

## 4. 统一领域模型

### 4.1 对象关系

```text
Workspace
 ├─ Source
 │   └─ SourceVersion
 │       ├─ ParseRun
 │       ├─ Chapter
 │       └─ Segment
 ├─ DistillationTask
 │   ├─ TaskStage
 │   ├─ TaskAttempt
 │   └─ DistillationOutput
 └─ KnowledgeItem
     ├─ KnowledgeRevision (immutable)
     │   ├─ Claim
     │   │   └─ ClaimEvidence -> SourceVersion/Segment
     │   ├─ KnowledgeRelation
     │   └─ EvaluationResult
     ├─ ReviewRecord
     └─ PublicationSubmission
         └─ SharedKnowledgeRevision (independent snapshot)
```

### 4.2 核心实体

**Source**：通用来源对象，教材、专著、标准、规范、普通文档均为来源类型。字段建议：`id, workspace_id, source_type, title, authors, publisher, isbn, subject, grade_band, edition, language, copyright_status, license_scope, lifecycle_status`。

**SourceVersion**：每次上传形成不可变版本。字段：`id, source_id, version_no, object_key, original_filename, mime_type, size_bytes, sha256, uploaded_by, uploaded_at, copyright_declaration, scan_status`。禁止覆盖旧文件对象。

**ParseRun**：记录解析器名称/版本、参数、状态、时间、错误摘要和产物 Hash。

**Chapter**：章节树、标题、排序、来源定位。

**Segment**：稳定可引用片段，字段至少有 `source_version_id, parse_run_id, chapter_id, segment_no, text, text_hash, page_start/page_end, paragraph_start/paragraph_end, locator_json, parser_version`。已被正式 Claim 引用的 Segment 不得被新解析覆盖。

**KnowledgeItem**：稳定身份，字段 `id, workspace_id, owner_user_id, display_id, current_revision_id, published_revision_id, lifecycle_status`。不保存可独立编辑的正式正文。

**KnowledgeRevision**：不可变修订，字段 `id, knowledge_item_id, revision_no, parent_revision_id, title, content_markdown, knowledge_type, subject, grade_band, tags, maturity_level, content_hash, change_summary, created_by, created_at, restored_from_revision_id`。

**Claim**：知识中可独立核验的最小主张，字段 `id, revision_id, claim_no, claim_text, claim_type, importance, verification_status, sort_order`。审核和证据绑定到确切修订中的 Claim。

**Evidence/ClaimEvidence**：字段 `claim_id, source_id, source_version_id, parse_run_id, segment_id, evidence_type, quote_text, quote_hash, locator_snapshot, support_level, verification_status`。一条 Claim 可有多个 Evidence；支持关系可标记支持、反驳、背景或不充分。字符串精确匹配不等于事实正确。

**KnowledgeRelation**：受控关系类型如 `prerequisite_of / part_of / related_to / contrasts_with / applies_to / derived_from / example_of / causes / supports`。正式关系边不是缓存。

**EvaluationTask/Result/Rubric**：评价任务、不可变结果、量规版本分离。评价类型至少包括来源支持性、事实正确性、覆盖率、完整性、清晰度、实用性、SOLO、版权风险、隐私风险。

**ReviewRecord**：绑定 `knowledge_item_id + revision_id + claim_id?`，保存审核人、决定、意见、时间、规则版本。审核决定不可覆盖，再审产生新事件。

**Publication**：由 `publication_submission / publication_review / shared_knowledge_item / shared_knowledge_revision / shared_evidence_snapshot` 构成。发布冻结指定修订、最小证据、授权范围和策略版本。

### 4.3 状态分离

任务：`queued -> running -> completed / failed / cancelled`，可有 `waiting_retry`。

阶段：`pending -> running -> succeeded / failed / skipped / cancelled`。每次重试独立 Attempt。

知识生命周期：`draft -> in_review -> verified -> published -> archived`。如需私人已核验知识，必须把核验状态和发布范围分开表达。

Claim：`unverified / supported / partially_supported / contradicted / unsupported / needs_revision`。

评价：`pending / running / completed / failed / superseded`。

共享发布：`draft / submitted / reviewing / published / rejected / withdrawn`。

### 4.4 SOLO 边界

五层级：`prestructural / unistructural / multistructural / relational / extended_abstract`。

必须区分评价对象：
1. 知识条目表达；
2. 单条 Claim；
3. 题目/教学活动要求；
4. 学生作答表现。

SOLO 结果至少记录 `evaluation_target_type/id, rubric_id/version, solo_level, dimension_scores, rationale, supporting_evidence_ids, model_provider/name/version, prompt_version, review_status, human_override_reason`。人工覆盖 AI 结论时保留原始 AI 结果。

---

## 5. 四个专业知识域

统一知识底座之上增加专业语义，不另建文件、证据、版本和权限体系。

### 5.1 课程标准库 `curriculum`

管理课程标准版本、学段、学科、年级、课程目标、内容要求、学业质量要求、条款层级和来源定位。字段建议：`standard_code, standard_name, edition, subject, grade_band, effective_date, clause_code, clause_text, requirement_type, source_version_id, evidence_id`。

### 5.2 教材知识库 `textbook`

教材是 Source 的专业视图，绑定出版社、系列、册次、年级、学科、版本、章节、单元、课时、知识点、例题/活动、前后置知识、课程标准条款和命题考查点。不同教材版本的相同章节号不得视为同一证据定位。

### 5.3 命题规范库 `proposition`

管理命题原则、题型规范、题干表达、难度、认知要求、考查目标、评分规则、格式约束和禁止性要求。规则字段：`rule_code, rule_type, scope, severity, rule_text, validation_method, effective_version, evidence_refs`。

### 5.4 SOLO 评价库 `solo`

管理层级定义、评价维度、判定规则、学科化量规、正反例、边界案例、评分锚点和版本。量规不可原地编辑；新规则新增版本，历史任务固定引用旧版本。

---

## 6. 蒸馏流水线与模型网关

### 6.1 阶段设计

| 阶段 | 代码 | 输入/输出 |
|---|---|---|
| 来源检查 | `source_check` | 文件、授权、安全检查报告 |
| 文档解析 | `parse` | ParseRun、章节、Segment |
| 结构识别 | `structure` | 章节主题、目录结构 |
| 知识点识别 | `concept_map` | 候选知识点 |
| 知识抽取 | `extract` | Knowledge 草稿、Claim、Evidence |
| 结构标准化 | `normalize` | 标准字段、术语、关系 |
| 来源校验 | `source_validate` | 证据匹配和支持性报告 |
| 质量评价 | `quality_evaluate` | 质量维度报告 |
| SOLO 评价 | `solo_evaluate` | SOLO 结果和理由 |
| 去重关联 | `deduplicate` | 重复/相似/关联建议 |
| 写入待审 | `persist_inbox` | Inbox 知识修订 |
| 任务报告 | `report` | 阶段汇总和质量报告 |

必要来源与证据校验不能跳过。跳过阶段必须记录理由和配置版本。

### 6.2 任务参数

`source_id, source_version_id, scope, task_profile, knowledge_types[], subject, grade_band, target_detail_level, max_items, model_policy_id, prompt_bundle_version, evaluation_profile, idempotency_key`。Workspace 从已验证服务端上下文获取，不信任请求体。

### 6.3 幂等与断点续跑

- 创建任务使用 `Idempotency-Key`。
- 阶段幂等依据：`task_id + stage_code + input_hash + config_version`。
- 每次重试独立 Attempt，保留错误、输出 Hash 和模型调用记录。
- Worker 崩溃通过租约过期和 fencing token 回收。
- 取消任务停止后续阶段，不撤销已提交正式修订。
- PostgreSQL 保存任务/阶段权威状态，Redis 不能成为唯一状态源。
- 同一输入/配置重复执行不得重复创建知识条目。

### 6.4 质量门禁

AI 结果默认进入 Inbox，不直接成为已验证或已发布知识。检查：
- Schema 合法；
- Claim 粒度可审核；
- Evidence 引用存在；
- 来源版本、Segment、Hash 和定位正确；
- 结论没有超出证据范围；
- 专业元数据完整；
- 版权/隐私风险未触发禁止条件；
- 质量不达标时标记待人工判断或拒绝，不伪造通过。

### 6.5 Model Gateway

业务只请求能力，不直接调用供应商 SDK。能力标识建议：
`document_understanding, chapter_classification, knowledge_extract, claim_normalize, claim_verify, quality_evaluate, solo_evaluate, embedding, rerank, cross_source_synthesis`。

网关负责供应商密钥引用、模型能力、超时/重试/限流、结构化输出、Token/费用统计、空间预算、模型版本、敏感数据出站策略、降级路由和脱敏审计。

---

## 7. 数据库改造

### 7.1 逻辑表清单

先盘点已有表，以下是目标逻辑实体，不是要求不经核对直接建同名表。

| 分组 | 表/实体 | 优先级 |
|---|---|---|
| 身份空间 | 复用现有 identity/workspace | P0 |
| 来源 | `sources, source_versions` | P0 |
| 解析 | `parse_runs, chapters, segments` | P0 |
| 知识 | `knowledge_items, knowledge_revisions, claims, claim_evidence` | P0 |
| 任务 | `distillation_tasks, distillation_stages, distillation_attempts` | P0 |
| 任务产出 | `distillation_outputs` | P1 |
| 知识关系 | `knowledge_relations` | P1 |
| 评价 | `evaluation_tasks, evaluation_results, evaluation_rubrics` | P1 |
| 审核 | `review_assignments, review_records` | P1 |
| 共享 | `publication_submissions, shared_knowledge_items, shared_knowledge_revisions` | P1 |
| 模型 | `model_providers, model_catalog, model_routes, prompt_bundles, model_usage_events` | P1 |
| 专业域 | `curriculum_standards, curriculum_clauses, textbook_metadata, proposition_rules, solo_rubrics` | P2 |
| 基础设施 | `outbox_events, outbox_deliveries, audit_events` | P0 |

### 7.2 关键约束

- `UNIQUE(source_id, version_no)`；
- `UNIQUE(knowledge_item_id, revision_no)`；
- Claim 与 Revision 建复合归属约束；
- Evidence 与 SourceVersion、ParseRun、Segment 建复合归属约束；
- Publication 必须冻结明确的私人 Revision；
- Outbox 消费者按 `event_id + consumer_name` 唯一；
- 列表按 `workspace_id, status, created_at` 建索引；
- 重要业务表带 workspace 归属并执行复合外键或等价校验；
- FTS/向量查询必须权限预过滤，读取时二次复核。

### 7.3 修订策略

编辑流程：读取当前修订 -> `If-Match` 乐观锁 -> 授权检查 -> 事务内创建新 Revision/Claim/Evidence/Relation -> 更新当前指针 -> 写审核/审计/Outbox。已发布知识的新修订不得自动替换 published revision。

恢复旧版不能直接回拨指针；应复制旧版内容、关系和证据生成新修订，并按当前权限、来源状态重新审核。

### 7.4 RLS 和服务端授权

每个请求从服务端会话解析主体和 Workspace 成员关系，设置事务局部数据库上下文，执行显式业务授权，再由 RLS 纵深限制。Worker 执行前重新检查资源当前状态和权限。对象下载、检索、模型输入、MCP 都执行同一授权规则。

---

## 8. API 契约建议

统一 `/api/v1`；JSON `snake_case`；UTC RFC3339；游标分页；写操作支持 `Idempotency-Key`；重要更新支持 `If-Match`。先核对 V3.0 规格中的现有接口，复用并统一，不得重复造 API。

### 8.1 来源和文件

| 方法 | 路径 | 用途 |
|---|---|---|
| GET/POST | `/sources` | 来源列表/登记 |
| GET/PATCH | `/sources/{source_id}` | 来源详情/元数据更新 |
| GET/POST | `/sources/{source_id}/versions` | 版本列表/新增文件版本 |
| GET | `/source-versions/{version_id}` | 文件版本详情 |
| POST | `/source-versions/{version_id}/parse` | 请求解析 |
| GET | `/source-versions/{version_id}/chapters` | 章节目录 |
| GET | `/source-versions/{version_id}/segments` | 分块列表/定位 |

### 8.2 蒸馏任务

| 方法 | 路径 | 用途 |
|---|---|---|
| POST/GET | `/distillation/tasks` | 创建/列表 |
| GET | `/distillation/tasks/{task_id}` | 任务详情 |
| POST | `/distillation/tasks/{task_id}/cancel` | 取消 |
| POST | `/distillation/tasks/{task_id}/retry` | 重试 |
| GET | `/distillation/tasks/{task_id}/stages` | 阶段 |
| GET | `/distillation/tasks/{task_id}/logs` | 脱敏日志 |
| GET | `/distillation/tasks/{task_id}/outputs` | 产出 |
| GET | `/distillation/tasks/{task_id}/report` | 质量报告 |

### 8.3 知识和证据

| 方法 | 路径 | 用途 |
|---|---|---|
| GET/POST | `/knowledge/items` | 列表/手动创建 |
| GET | `/knowledge/items/{item_id}` | 详情 |
| POST | `/knowledge/items/{item_id}/revisions` | 创建修订 |
| GET | `/knowledge/items/{item_id}/revisions` | 版本历史 |
| GET | `/knowledge/revisions/{revision_id}` | 修订详情 |
| GET/POST | `/knowledge/revisions/{revision_id}/claims` | Claim 列表/新增 |
| GET/POST | `/knowledge/claims/{claim_id}/evidence` | Evidence 列表/绑定 |

### 8.4 评价和审核

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/evaluations` | 创建评价 |
| GET | `/evaluations/{evaluation_id}` | 评价详情 |
| GET | `/review/queue` | 审核队列 |
| GET | `/review/submissions/{submission_id}` | 审核详情 |
| GET | `/review/submissions/{submission_id}/claims` | Claim 核对 |
| POST | `/review/claims/{claim_id}/decision` | Claim 决定 |
| POST | `/review/submissions/{submission_id}/decision` | 整体审核决定 |
| GET | `/review/history` | 审核历史 |

### 8.5 专业知识域

- `GET/POST /domains/curriculum/standards`
- `GET /domains/curriculum/standards/{id}/clauses`
- `GET/POST /domains/textbooks`
- `GET /domains/textbooks/{id}/knowledge`
- `GET/POST /domains/proposition/rules`
- `GET/POST /domains/solo/rubrics`
- `POST /domains/solo/rubrics/{id}/versions`

### 8.6 模型和共享

- `GET/POST /admin/model-providers`
- `GET/POST /admin/models`
- `GET/POST /admin/model-routes`
- `GET/POST /admin/prompt-bundles`
- `GET /admin/model-usage`
- `POST /publication/submissions`
- `GET /publication/submissions`
- `POST /publication/submissions/{id}/decision`
- `GET /shared/knowledge`
- `GET /shared/knowledge/{id}`
- `POST /shared/knowledge/{id}/withdraw`

密钥只保存加密引用或密钥管理系统引用；API、日志和前端不得返回明文密钥。

---

## 9. 前端页面映射

### 9.1 建议一级菜单

1. 工作台
2. 资料中心
3. 蒸馏中心
4. 知识中心
5. 专业知识库
6. 审核中心
7. 知识检索
8. 知识共享
9. 模型与能力
10. 系统运维
11. 系统管理

### 9.2 复用和新增

| 之前规划页面 | BrainHub V3 对应能力 | 改造 |
|---|---|---|
| 工作台 | 用户工作台 | 复用，增加阶段、待审核、评价指标 |
| 书籍列表/详情 | 我的书籍/来源详情 | 复用，补文件版本和解析版本 |
| 文件版本/章节目录 | 来源和解析数据 | 补独立版本页、章节树、片段预览 |
| 任务列表/详情 | V3 任务页面 | 增加阶段、Attempt、日志、产出 |
| 知识列表/详情 | 私人卡片 | 以 KnowledgeItem/Revision 扩展 |
| Claim/Evidence 维护 | 需新增/补强 | Claim 逐条编辑、Evidence 绑定 |
| 版本历史 | 修订设计 | 差异比较、恢复生成新修订 |
| 审核队列/详情 | V3 审核端 | Claim 级审核、原文定位 |
| 共享知识库 | V3 shared | 独立快照、撤销和历史版本 |
| 检索结果/详情 | V3 search/searchDetail | 证据溯源和权限复核 |
| 跨书综合 | 需新增 | 综合任务、观点矩阵、冲突分析 |
| 四个专业知识库 | 需新增 | 专业域页面 |
| 模型配置 | V3 管理能力需核对 | 统一 Model Gateway |
| 运维 | V3 运维页面需核对 | 接真实队列/Worker/存储指标 |

页面约束：
- 列表服务端分页和筛选；
- 详情展示状态、版本、来源和权限范围；
- Claim 审核采用 Claim 列表 + 主张内容 + 原文证据定位；
- 证据定位显示页码、章节、段落、片段 Hash；
- 评价结果显示对象、量规版本和依据；
- 审核决定有意见、影响范围和二次确认；
- AI 输出明确标记为草稿/待核验；
- 前端隐藏菜单不是安全边界。

---

## 10. 旧数据迁移

### 10.1 原则

备份 Vault、原始快照目录、SQLite 和配置；只在临时副本演练；迁移前导出文件清单、Hash、稳定 ID、知识状态、关系和 Evidence；设只读窗口；迁移后核验数量、Hash、证据、状态和权限；切换后禁止旧 CLI/Vault 对同一在线对象写入。

### 10.2 步骤

1. 盘点本地资产、Schema、知识 ID、状态和 Evidence。
2. 预检重复文件、损坏文件、缺失原书和无效证据。
3. 建立旧 Source/Card/Evidence/Relation 到新对象的 ID 映射。
4. 导入 Source、SourceVersion 和原始文件对象。
5. 导入 ParseRun、Chapter、Segment，保留正式引用片段。
6. 旧知识卡转换为 KnowledgeItem + 初始 KnowledgeRevision。
7. 导入 Evidence 并校验来源版本、片段 Hash 和定位。
8. 映射状态；旧 `published` 不自动等于共享发布。
9. 重建 FTS；向量索引另阶段处理。
10. 自动完整性校验和人工抽样复核。
11. 只读旧入口，开启 PostgreSQL 在线写入口。
12. 观察权限拒绝、证据失效、索引延迟和归档积压。

状态映射建议：
- Inbox/草稿 -> `draft + unverified`；
- 已人工核验但未共享 -> `verified + not_submitted`；
- 本地 published -> 人工核对旧审核证据，不自动视为共享发布；
- archived -> `archived`，保留历史核验/发布记录。

---

## 11. 开发批次与交付门槛

### M0：仓库现状审计

工作：记录 commit SHA；盘点 `src/brainhub`、`web`、`tests`、`deploy`、`configs`、`prompts`；盘点迁移、表、RLS、API；运行完整测试；识别 Vault 与平台数据库写路径。

交付：
- `docs/assessment/current-state-inventory.md`
- `docs/assessment/test-baseline.md`
- `docs/assessment/data-mapping.md`

放行：每项能力有源码路径和测试依据；明确本地模式/平台模式边界。

### M1：身份、Workspace、PostgreSQL 权威

工作：完成真实 PostgreSQL 身份/会话/Workspace 集成；RLS 和连接池上下文；角色权限和成员关系；迁移、备份、恢复；禁止同一资源双写。

放行：两个用户相互不能读、搜、下载或操作对方私人资源；管理员/运维不因身份读私人正文；真实 PostgreSQL 测试通过。

### M2：来源、文件版本和解析在线化

工作：Source/SourceVersion 服务；对象存储适配；上传、Hash、扫描；ParseRun/Chapter/Segment 持久化；书籍、版本、章节页面；Parser Interface。

放行：新文件不覆盖旧版本；版本独立解析；页码/章节/分块定位可复现；无权用户不能下载原文件或读解析文本。

### M3：统一知识模型

工作：KnowledgeItem/Revision/Claim/Evidence/Relation；旧卡片映射；修订不可变和乐观锁；Evidence Hash/来源版本校验；知识创建、编辑、版本历史；SQLite FTS5 迁移 PostgreSQL FTS。

放行：知识包含多个 Claim；Claim 可关联多个 Evidence；Evidence 可回到精确 SourceVersion/Segment；审核修订不可原地改；恢复旧版生成新修订。

### M4：Task Runtime 与蒸馏 MVP

工作：Task/Stage/Attempt/Output；Worker、租约、fencing、重试、取消、死信；Outbox；最小 Model Gateway；Prompt 版本；实现 `parse -> structure -> extract -> source_validate -> persist_inbox`；任务页面和成本统计。

放行：Worker 重启可恢复；重试不重复写入；失败可定位；取消有效；AI 只能进 Inbox；证据门禁失败不进入合格候选。

### M5：评价、SOLO、人工审核

工作：EvaluationTask/Result/Rubric；质量维度；SOLO 五层级和评价对象类型；Claim 审核队列；原文定位；审核意见、复审和分歧裁决。

放行：不能跳过 Claim 核验；审核绑定 Revision；新修订旧审核失效；SOLO 明确评价对象和量规版本；模型评价不自动获得发布资格。

### M6：专业知识域和共享发布

工作：课程标准、教材知识、命题规范、SOLO 评价库；专业对象关联；共享提交冻结快照；共享审核、独立共享修订、撤销；证据最小化和版权/隐私策略。

放行：标准条款可关联教材知识；命题规则可关联标准/知识点；评价任务固定量规版本；私人修改不影响共享快照；撤销后详情、检索、缓存和外链失效。

### M7：检索、跨书综合和 MCP

工作：FTS 评测；Embedding/pgvector；权限预过滤；RRF/rerank；证据溯源；跨书观点矩阵/冲突分析；MCP 先只读，写操作另行授权。

放行：无权数据不进入 Top-K、摘要、分数或模型上下文；索引落后不返回已撤销正文；综合结论保留来源 Claim/Evidence；MCP 与 REST 同权限。

### M8：生产化

工作：Docker Compose；数据库/对象/Redis/Worker/API/Web 监控；备份恢复 RPO/RTO；日志脱敏；密钥轮换；任务积压/死信/索引延迟告警；负载、权限、故障注入和回滚演练。

放行：数据库与对象联合恢复；恢复后权限和撤销正确；无明文密钥；关键操作有审计；P0/P1 缺陷关闭；负责人批准生产发布。

---

## 12. 测试和验收

### 12.1 功能场景

| 编号 | 场景 | 预期 |
|---|---|---|
| F01 | 上传 PDF | 生成 SourceVersion 和 Hash |
| F02 | 同书上传新文件 | 新增版本，不覆盖旧版本 |
| F03 | 解析 PDF | 章节、页码、段落、Segment 可查看 |
| F04 | 创建任务 | 返回 task_id，状态 queued |
| F05 | Worker 执行 | 阶段和 Attempt 可追踪 |
| F06 | 模型返回非法 JSON | 不写正式知识 |
| F07 | Claim 无 Evidence | 来源校验失败 |
| F08 | Claim 多 Evidence | 可逐条查看和核验 |
| F09 | 编辑已审核知识 | 新建修订，旧修订不变 |
| F10 | SOLO 评价 | 记录对象、量规版本和依据 |
| F11 | Claim 审核退回 | 记录原因，进入待修改 |
| F12 | 内容审核通过 | 仅标记该修订已核验，不自动共享 |
| F13 | 提交共享 | 冻结修订和最小证据 |
| F14 | 共享审核通过 | 生成独立共享修订 |
| F15 | 修改私人知识 | 不改变共享版本 |
| F16 | 撤销共享 | 详情、检索、缓存、外链失效 |
| F17 | 全文检索 | 只返回授权且可检索内容 |
| F18 | 跨书综合 | 每条结论可追溯来源和 Claim |

### 12.2 安全场景

必须测试：
- 用户 A 猜测用户 B ID 不能读取资源；
- 伪造 `workspace_id/owner_user_id/role` 无效；
- 用户移出空间后旧会话不能继续访问；
- 管理员不能通过普通管理 API 读取私人正文；
- 运维日志不包含原书全文、模型密钥和敏感 Prompt；
- 对象键不能被猜测直接访问；
- Worker 执行前重新检查来源和空间权限；
- MCP 与 REST 使用相同授权；
- 共享撤销后旧缓存和索引不泄露；
- RLS 在连接池复用、异常回滚和并发事务下不串主体。

### 12.3 AI 质量验收

使用固定留出集，不只用 Prompt 调试样例。至少测：
- Claim 来源支持率；
- 核心命题覆盖率；
- 关键事实错误率；
- 无证据主张比例；
- 过度推断比例；
- 页码/章节定位准确率；
- Claim 粒度可审核性；
- 重复知识率；
- SOLO 评价一致性；
- 人工审核者间一致性；
- Token、费用、耗时和失败率。

阈值由教研专家和业务负责人按学科/任务类型制定。未达标能力保持实验或灰度，禁止通过降低门槛或更改评分方向宣称通过。

### 12.4 运维验收

- Worker 终止后任务可恢复或明确失败；
- PostgreSQL 暂不可用时任务不丢失；
- Redis 清空不丢失数据库业务状态；
- Outbox 重复投递不重复创建结果；
- Git/归档不可用不影响知识事务提交；
- 对象与数据库联合恢复后 Hash、引用、权限一致；
- 任务积压、死信、索引延迟和磁盘容量有告警。

---

## 13. 非功能要求

| 类别 | 要求 |
|---|---|
| 安全 | 默认私人；服务端授权；RLS 纵深防御；对象级授权 |
| 隔离 | Workspace 隔离；Worker 和检索遵守同一授权 |
| 可追溯 | 修订、Claim、Evidence、评价、审核、发布可追溯 |
| 幂等 | 任务、阶段、Outbox、发布操作幂等 |
| 可恢复 | 数据库与对象联合备份；恢复后校验撤销/权限 |
| 可观测 | 阶段、Attempt、模型用量、错误码、request_id |
| 可迁移 | 版本化导出 Schema；Git 不能替代业务备份 |
| 可扩展 | 模型供应商、解析器适配器化 |
| 性能 | 游标分页；索引异步；先授权再召回 |
| 质量 | AI 草稿不自动成为事实；评价可复核 |

---

## 14. 目录演进建议

先核对当前 `src/brainhub`，按需渐进调整，不要一次性搬迁：

```text
src/brainhub/
├── api/{routes,schemas,dependencies}/
├── identity/
├── workspace/
├── core/{ids,events,audit,policies,errors}/
├── sources/{models,services,versions,repositories}/
├── assets/
├── parsing/{adapters,chapters,segments,services}/
├── knowledge/{items,revisions,claims,evidence,relations}/
├── distillation/{tasks,pipelines,stages,extractors,validators}/
├── evaluation/{quality,solo,rubrics,reports}/
├── review/
├── publication/
├── domains/{curriculum,textbooks,proposition,solo}/
├── model_gateway/{providers,catalog,routing,prompts,usage}/
├── task_runtime/{queue,workers,retries,dead_letters}/
├── retrieval/{fulltext,vector,fusion,citations}/
└── archive/
```

建议新增 ADR：
- 知识领域模型；
- 蒸馏任务运行时；
- Claim/Evidence/审核；
- Model Gateway。

编号必须先核对仓库现有 ADR，以上为主题建议，不直接占用编号。

---

## 15. 多 AI Agent 协作规则

| Agent | 负责范围 | 禁止范围 |
|---|---|---|
| A 平台基础 | Identity、Workspace、RLS、迁移 | 擅改知识模型 |
| B 知识模型 | Source、Revision、Claim、Evidence、Relation | 改认证机制 |
| C 蒸馏引擎 | Task Runtime、Stages、Model Gateway 接口 | 直接发布知识/绕过证据校验 |
| D 前端 | 页面、表单、状态、API 对接 | 把隐藏按钮当权限 |
| E 测试/架构 | 契约、权限、集成、验收 | 未更新 ADR 擅改业务语义 |

协作规则：
1. 先冻结 Schema/API 契约，再并行实现。
2. 每个 Agent 只修改分配目录。
3. 数据库迁移由指定负责人统一合并。
4. PR 必须含测试、迁移说明和文档。
5. 不为通过测试放宽安全或 AI 质量门槛。
6. 所有模型调用走 Model Gateway。
7. 真实用户资料、原书、账号和密钥不得进入测试夹具或未经批准的外部模型。
8. 使用临时数据库、临时对象目录和虚构样本。
9. 不自动 commit/push、生产部署或迁移真实数据。
10. 未验收能力明确标记 experimental/not_ready。

---

## 16. 风险和开工前决策

| 风险 | 控制 |
|---|---|
| 本地与在线双写 | 明确迁移切换点 |
| Claim/Evidence 粒度不足 | 先冻结领域模型 |
| 解析器升级造成证据漂移 | 固化引用 Segment 和定位快照 |
| 重试重复产出 | 幂等键、输入 Hash、Attempt |
| RLS 配置错误 | API 授权 + RLS + 连接池测试 |
| 管理员过度访问 | 管理元数据与内容权限分离 |
| AI 质量不稳 | 固定留出集、人工审核、质量门禁 |
| SOLO 混用 | 明确评价对象、量规版本 |
| 共享快照耦合私人内容 | 独立共享修订和撤销 |
| 一次性大重构 | M0-M8 增量实施 |
| 过早微服务 | 模块化单体 + Worker 起步 |
| 只按 UI 验收 | API、权限、状态机、审计和自动化测试共同验收 |

开工前确认：
- [ ] 当前 `main` commit SHA 和工作区状态；
- [ ] 本地模式是否长期保留及其边界；
- [ ] 首期对象存储选 MinIO 还是受控资产卷；
- [ ] Redis/队列方案及任务状态权威边界；
- [ ] 前端延续原生 ES modules 还是统一 Vue3；
- [ ] 首期模型供应商、数据出站范围和脱敏策略；
- [ ] 试点学科、教材样本、任务类型和教研验收人；
- [ ] 课程标准/教材/命题规范的版权和使用授权；
- [ ] SOLO 量规维护者、审批者和生效版本；
- [ ] 共享是否跨组织空间及审核角色配置。

---

## 17. 最终执行顺序

1. M0：审计仓库现状，建立可信基线。
2. M1：完成身份、Workspace、RLS 和 PostgreSQL 在线权威验收。
3. M2：来源、文件版本和解析在线化。
4. M3：冻结并落地 KnowledgeItem/Revision/Claim/Evidence。
5. M4：实现一个受控的阶段式蒸馏闭环。
6. M5：加入质量评价、SOLO 和 Claim 级人工审核。
7. M6：建设四个专业知识域和共享发布。
8. M7：扩展混合检索、跨书综合和 MCP。
9. M8：完成生产部署、安全、备份恢复和故障验收。

**最终原则：复用 BrainHub 已验证的基础能力；对尚未验收的 V3 能力先补测试和集成；把蒸馏、评价、审核和专业知识域作为增量业务模块建设。知识在线权威、来源证据、权限和发布快照必须保持单一、可追溯和可恢复。**

## 附录 A：首批交付清单

- [ ] 仓库现状盘点和测试基线
- [ ] Source/SourceVersion 在线模型
- [ ] ParseRun/Chapter/Segment 在线模型
- [ ] KnowledgeItem/Revision/Claim/Evidence 契约
- [ ] PostgreSQL 迁移和 RLS 测试
- [ ] 书籍登记、版本、章节页面
- [ ] 知识创建和 Claim/Evidence 页面
- [ ] 蒸馏任务、阶段、Attempt 最小实现
- [ ] 一个模型能力路由
- [ ] `parse -> extract -> source_validate -> inbox` 最小流水线
- [ ] 任务详情、运行日志、产出查看
- [ ] Claim 级审核和原文定位
- [ ] 固定样本端到端质量报告

## 附录 B：Definition of Done

功能只有同时满足以下条件才可标记完成：
1. 业务对象和状态明确；
2. 有数据库迁移及恢复说明；
3. 有服务端 API 和 Schema；
4. 有服务端权限校验和 RLS 覆盖（适用时）；
5. 有审计和敏感信息脱敏；
6. 有幂等、并发和错误处理；
7. 有自动化单元/集成/权限测试；
8. 有真实 API 联调（涉及 UI 时）；
9. 有可重复验收步骤和结果；
10. 文档、ADR 和状态清单同步更新。

静态 HTML、模拟数据、仅语法检查、仅 SQLite 测试，均不能单独作为多人平台功能完成依据。
