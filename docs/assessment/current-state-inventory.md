# M0 仓库现状盘点

审计日期：2026-12-19  
被审计代码：`018c40f9b69339ed3db3e6647792f783be952dd8`（`feat: add multi-user platform, book workbench, and design references`）  
对照方案：`docs/design/BrainHub_Core融合知识蒸馏系统改造实施方案-2026-12-19.md`  
范围：只做 M0。本文件不实施 M1–M8，不授予生产验收。

本盘点以源码、迁移、入口和本轮测试为准。方案正文、静态 HTML、模块 README 和 `docs/development/` 下的实验记录只作为对照，不能单独充当完成证据。

## 1. 状态词

| 状态 | 含义 | 可进入下一阶段的方式 |
|---|---|---|
| 本地已实现 | CLI 写入 Vault/Markdown，SQLite FTS5 只做派生索引，且有 `tests/test_*.py` 证据 | 可复用为本地能力；不能当作在线权威 |
| 平台代码已有，未生产验收 | `create_platform_app()` 路径有源码和自动化测试 | 须补真实 PostgreSQL、权限和可重复验收后才能按方案放行 |
| 实验未放行 | 代码自标质量未评价，或只有留出集/实验 JSON | 保持实验；禁止改记为通过 |
| 仅设计或原型 | 方案、ADR、静态原型或 `pendingDesign` 页面 | 按对应里程碑新建对象和测试 |
| 未实现 | 仓库中没有对应业务实现 | 不计入已交付 |
| 文档过时 | 文档与 `018c40f` 代码冲突 | 以代码为准；本审计不改那些文档 |

生产验收按方案附录 B：业务对象、迁移、API、权限与 RLS、审计、幂等、自动化测试、真实 API 联调、可重复验收步骤、文档同步，须同时满足。临时库、脚本化数据库、虚构数据和 DOM 协议测试都不能单独满足该定义。

## 2. 模式边界

两条写路径在 `018c40f` 中没有自动同步。

| 模式 | 入口 | 写入 | 不写入 |
|---|---|---|---|
| 本地 | `brainhub` CLI，`src/brainhub/cli.py` | Vault Markdown、`data/originals/{sha256}.ext`、SQLite FTS5 | PostgreSQL |
| 平台 | 显式 `create_platform_app()`，`src/brainhub/api/app.py` | PostgreSQL `brainhub` schema、对象存储 | 默认进程不打开平台路由 |
| 归档消费者 | `src/brainhub/platform/archive_worker.py` | 活 Vault 之外的本地 Git 归档；代码禁止远程 Git 命令 | 拒绝把归档根目录放进活 Vault |

默认进程是 `app = create_app()`。`/health` 返回 `stage: scaffold`。只有传入 `platform_service` 时才挂载 `/api/v1` 业务路由。环境变量不能把健康检查进程悄悄变成平台进程。

平台 `cards.published_revision_id` 是当前用户私人已发布修订指针。共享发布走 `share_submissions` 和独立的 `shared_card_revisions`。Vault 状态 `published` 与平台共享状态 `shared_cards.status = published` 是两套词，不能自动等同。

## 3. 审计结论

本地 0.2.0 闭环已经实现：导入、解析、分块、候选 Schema、短证据精确匹配、Inbox、人工核验、归档和 SQLite FTS5。它仍以 Markdown 为权威。

平台工厂下已有身份、空间、书籍上传、解析/蒸馏任务、私人不可变修订、共享快照、书籍工作台和管理接口的代码与测试。这些测试覆盖临时库、脚本化连接或 HTTP 假服务。本机未配置 `BRAINHUB_TEST_PG_DSN`，也没有浏览器视觉验收。因此平台能力一律记为“平台代码已有，未生产验收”。

相对方案仍缺的一等对象：`Claim` / `ClaimEvidence` 表、`TaskStage`、SOLO 与评价量规、课程标准、教材知识、命题规范、SOLO 评价库、Redis、pgvector、RRF。概念/命题目前存在 `book_analysis_nodes.metadata` JSON 中，提示词版本为 `concept-atomic-evidence-v1`，代码要求逐条人工复核且禁止发布。

## 4. 能力盘点

测试结果的通过/跳过计数见 `docs/assessment/test-baseline.md`。下表“测试”列给出命令或文件；“本轮结果”只记录已经实际跑过的证据。

| 能力 | 状态 | 模式 | 源码 | 迁移 | 测试 | 本轮结果 | 不得当作 |
|---|---|---|---|---|---|---|---|
| Markdown/TXT/PDF/DOCX 导入、SHA-256、版权声明、不可变原件 | 本地已实现 | 本地 | `src/brainhub/capture/service.py`；CLI `source-import` | 无 | `tests/test_parsers.py`，`tests/test_workflow.py` | 见测试基线 | 在线 SourceVersion |
| 章节、段落、物理页码、版本化分块 | 本地已实现 | 本地 | `src/brainhub/parsers/`，`src/brainhub/vault/` | 无 | `tests/test_document_structure.py`，`tests/test_source_layout.py`，`tests/test_source_blocks.py`，`tests/test_structural_chunks.py` | 见测试基线 | 在线 ParseRun/Chapter/Segment |
| 候选 JSON Schema 与短证据精确匹配 | 本地已实现 | 本地 | `src/brainhub/schemas/`，`src/brainhub/evidence/service.py`，CLI `propose` | 无 | `tests/test_validation.py`，`tests/test_workflow.py` | 见测试基线 | Claim-Evidence 一等绑定 |
| Inbox、人工核验、发布、归档 | 本地已实现 | 本地 | `src/brainhub/review/service.py`；CLI `inbox`/`review`/`card` | 无 | `tests/test_workflow.py` | 见测试基线 | 在线审核或共享发布 |
| SQLite FTS5 中文检索 | 本地已实现 | 本地 | `src/brainhub/indexer/service.py`，`src/brainhub/retriever/service.py` | 无 | `tests/test_workflow.py` | 见测试基线 | PostgreSQL FTS 评测或混合检索 |
| 默认健康检查 API | 本地已实现 | 默认进程 | `src/brainhub/api/app.py` `health()` | 无 | `tests/test_api.py` | 见测试基线 | 平台业务可用 |
| 身份、会话、角色、密码 | 平台代码已有，未生产验收 | 平台 | `src/brainhub/api/platform.py`，`src/brainhub/platform/service.py` | `0001_identity.sql`，`0017_identity_management.sql`，`0018_direct_identity_membership.sql` | `tests/platform/test_http.py` 使用假服务；`tests/platform/test_postgres.py`，`tests/platform/test_identity_management.py` 需显式临时 PostgreSQL | 真实 PostgreSQL 本轮未运行 | 生产多用户隔离已验收 |
| Workspace、成员、配额 | 平台代码已有，未生产验收 | 平台 | `src/brainhub/platform/service.py` | `0001`，`0010_local_model_quarantine_quotas.sql`，`0018` | 同上 | 真实 PostgreSQL 本轮未运行 | 管理员不可读私人正文已在生产证明 |
| 书籍、上传、对象存储适配 | 平台代码已有，未生产验收 | 平台 | `src/brainhub/platform/` 上传与存储模块；API `createBook`，`createUpload` | `0002_books_upload_tasks.sql` | `tests/platform/test_storage.py`；容器与 live 测试需额外环境 | live/容器测试本轮未运行 | 在线 Source/SourceVersion 已放行 |
| 解析/蒸馏任务、租约、fencing、取消、重试 | 平台代码已有，未生产验收 | 平台 | `src/brainhub/worker/runtime.py` `claim()` | `0002`，`0003_processing.sql`，`0004_worker_role.sql`，`0016_distillation_batches.sql` | `tests/platform/test_processing.py`，`tests/platform/test_batching.py`；完整租约路径在 postgres 标记测试中 | 真实 PostgreSQL 本轮未运行 | TaskStage/TaskAttempt 已完成 |
| 私人卡片与不可变修订 | 平台代码已有，未生产验收 | 平台 | `src/brainhub/platform/knowledge_service.py` | `0003`，`0005_processing_integrity.sql`，`0006_private_cards.sql`，`0009_snapshot_integrity.sql` | `tests/platform/test_service.py` 为脚本化数据库；`tests/platform/test_card_detail.py` | 脚本化测试不能代替真实库 | KnowledgeItem/Claim 一等模型 |
| 共享申请与独立共享修订 | 平台代码已有，未生产验收 | 平台 | `src/brainhub/platform/sharing_service.py` | `0007_shared_snapshots.sql`，`0012_review_workflow.sql` | `tests/platform/test_sharing_detail.py` | 见测试基线中的实际执行范围 | 共享撤销后的缓存/索引失效已生产验收 |
| 书籍结构、原书预览、源块校正 | 平台代码已有，未生产验收 | 平台 | `src/brainhub/platform/book_workbench.py` 及源块模块 | `0021_document_structure.sql`，`0022_book_workbench.sql` | `tests/test_source_block_corrections.py`；`tests/platform/test_book_workbench.py` 等为 postgres 标记 | postgres 标记测试本轮未运行 | 正式 Chapter/Segment 不可覆盖契约 |
| 概念/命题抽取 | 实验未放行 | 平台 | `src/brainhub/platform/knowledge_model.py`；结果写入 `book_analysis_nodes.metadata` | `0022`，`0023_book_knowledge_units.sql` | `tests/platform/test_book_knowledge_model.py` | 见测试基线；质量状态仍为未评价 | 一等 Claim，或已审核知识 |
| 蒸馏质量、云端、模板准入、claim constraint、sidecar | 实验未放行 | 平台实验 | `src/brainhub/worker/batching.py`，`src/brainhub/platform/template_admission.py`，`src/brainhub/platform/model_quality.py`，`src/brainhub/platform/cloud_model.py` | `0019_task_cloud_consent.sql` | `tests/platform/test_template_admission.py`，`tests/platform/test_claim_constraints.py`，`tests/platform/test_cloud_*.py`，`tests/platform/test_model_quality.py` | 代码写明 `quality_status = not-evaluated`，`production_quality = not-evaluated` | 质量验收通过 |
| PostgreSQL 全文检索 | 平台代码已有，未生产验收 | 平台 | `knowledge_revisions.search_vector`；API `searchPublished` | `0006` | `tests/platform/test_http.py` 不证明数据库检索 | 无固定中文问题集评测 | FTS 评测通过 |
| 向量索引 | 实验未放行 | 平台 | `embedding_index.embedding double precision[]`；API `vectorSearchPublished` | `0011_relations_embedding_index.sql` | `tests/platform/test_embedding_backend.py`，`tests/platform/test_embedding_preparation.py` | 无 pgvector，无 RRF | 混合检索已放行 |
| MCP 只读门面 | 平台代码已有，未生产验收 | 平台，仅 loopback | `src/brainhub/mcp/platform_server.py`：stdio JSON-RPC，工具 `search_published`、`read_published_card` | 无独立迁移 | `tests/platform/test_extensions.py` | 见测试基线 | 模块 README 所称“尚未实现”；也未证明与 REST 同权限的生产行为 |
| Web 已接页面 | 平台代码已有，未生产验收 | 浏览器原生 ES modules | `web/src/main.js` 及同目录页面模块 | 无 | `node --test web/tests/*.test.mjs` | 139 通过，0 失败 | 浏览器视觉验收或 Vue3 迁移完成 |
| 模型网关 | 仅设计或原型 | 配置契约 | `configs/models.yaml` 中 `gateway.enabled: false`；`src/brainhub/model_gateway/README.md` 仍为预留 | 无 | 无网关实现测试 | 未运行 | `prompts/distill.v1.txt` 被自动加载 |
| SOLO、评价量规、四个教育专业域 | 未实现 | — | 无对应表或服务 | 无 | 无 | 未运行 | V4 原型或方案正文 |
| Redis、pgvector、RRF、问答证据链 | 未实现 | — | 检索 README 写明向量、RRF 与问答未实现；向量列不是 pgvector | 无 | 无 | 未运行 | 架构图中的目标组件 |
| OCR、EPUB | 未实现 | — | 导入路径为 md/txt/docx/pdf | 无 | 无 | 未运行 | 解析器已覆盖全部格式 |

## 5. 方案场景对照

| 场景 | 当前证据 | 状态 |
|---|---|---|
| F01 上传 PDF 并记录 Hash | 本地导入和平台上传都记录 SHA-256 | 平台代码已有，未生产验收 |
| F02 同书新文件不覆盖旧版本 | 平台 `book_files` 追加版本；本地原件按 Hash 存放且不覆盖 | 平台代码已有，未生产验收 |
| F03 解析出章节、页码、段落、Segment | 本地解析和 `parsed_chunks.locator`、`book_structure_revisions` 可保存定位；没有名为 Segment 的表 | 平台代码已有，未生产验收 |
| F04 创建任务返回 queued | `tasks.status` 默认 `queued`，kind 仅为 `parse`/`distill` | 平台代码已有，未生产验收 |
| F05 Worker 阶段和 Attempt 可追踪 | 有 `attempt`、租约和 `task_events`；没有 `TaskStage` 表 | 部分字段已有，阶段机未实现 |
| F06 非法 JSON 不写正式知识 | 候选 Schema 与平台 JSON 校验存在 | 平台代码已有，未生产验收 |
| F07 Claim 无 Evidence 失败 | 短证据精确匹配和实验性来源校验存在；没有一等 Claim 表 | 实验未放行 |
| F08 一条 Claim 多条 Evidence | 本地证据数组和 `revision_evidence` 可存多条；Claim 不是独立行 | 部分实现，未放行 |
| F09 编辑已审核知识生成新修订 | 平台修订有 `predecessor_id`，触发器拒绝原地更新 | 平台代码已有，未生产验收 |
| F10 SOLO 评价 | 无评价对象、量规版本或评价结果表 | 未实现 |
| F11 Claim 审核退回 | 平台有卡片/共享审核动作；没有 Claim 级退回 | 仅共享/卡片层部分实现 |
| F12 内容审核通过只核验该修订 | 本地 `verify` 进入 `verified`；平台私人发布指针与共享提交分离 | 平台代码已有，未生产验收 |
| F13 提交共享冻结修订 | `share_submissions.snapshot` 与 `snapshot_sha256` | 平台代码已有，未生产验收 |
| F14 共享审核生成独立修订 | `shared_card_revisions` | 平台代码已有，未生产验收 |
| F15 修改私人知识不影响共享版本 | 共享表独立于私人 `current_revision_id` | 平台代码已有，未生产验收 |
| F16 撤销后详情、检索、缓存、外链失效 | 有 `revoked` 状态；缓存和外链失效未做生产演练 | 平台代码已有，未生产验收 |
| F17 全文检索只返回授权内容 | 本地 published 过滤；平台检索带 workspace 与 owner 条件。无越权评测报告 | 平台代码已有，未生产验收 |
| F18 跨书综合可追溯 Claim | 无跨书综合一等对象 | 未实现 |

## 6. 目录盘点

| 路径 | 实际内容 | 与文档的差异 |
|---|---|---|
| `src/brainhub/cli.py` | `doctor`，`validate`，`source-import`，`source-parse`，`source-chunks`，`propose`，`inbox`，`review`，`index-sync`，`index-rebuild`，`search`，`card` | 与 0.2.0 本地说明一致 |
| `src/brainhub/api/` | 默认健康检查；平台路由在 `platform.py` | README 仍写前端和平台业务未实现 |
| `src/brainhub/platform/migrations/` | `0001`–`0023`，23 个文件，45 张 `CREATE TABLE` | 方案中的目标表名多数尚未出现 |
| `src/brainhub/worker/` | `runtime.py` 已实现 `claim()`、租约和 fencing | `worker/README.md` 仍写“业务能力尚未实现” |
| `src/brainhub/mcp/` | `platform_server.py` 为只读 loopback stdio | `mcp/README.md` 仍写尚未实现协议服务 |
| `src/brainhub/model_gateway/` | 只有 README | 实际调用在 `platform/local_model.py` 与 `platform/cloud_model.py` |
| `src/brainhub/analytics/`，`relations/`，`skills/` | README 预留 | 平台关系在 `revision_relations`，不在该包 |
| `web/` | 原生 ES modules，无 Vue3 | 方案允许延续当前 Web，再决定是否统一 Vue3 |
| `tests/` | 本地 `test_*.py`，`tests/contracts/`，`tests/platform/` | postgres 与 live_services 默认不执行 |
| `web/tests/` | `events.test.mjs`，`pages.test.mjs`；文件头写明离线 DOM 契约 | 不能代替浏览器验收 |
| `deploy/` | `Dockerfile`，`compose.yaml`，平台/本地服务和 ClamAV compose | 本机没有 docker，未做恢复演练 |
| `configs/models.yaml` | 网关关闭，provider 为空 | 不是运行中的网关 |
| `prompts/` | `distill.v1.txt`，`retrieve.v1.txt` | 未被 CLI 自动加载为在线网关 |
| `docs/design/references/V4.0/` | 规划与静态原型 | 仅设计或原型 |
| `docs/development/*quality*`，`*holdout*`，`*sidecar*`，`*template*` | 实验记录 | 实验未放行 |

## 7. 平台 API、表和 RLS

`src/brainhub/api/platform.py` 登记 94 个 `operation_id`。默认应用另有 `GET /health` 与 `GET /api/v1/health`。平台路由覆盖登录、空间、书籍、上传、解析/蒸馏任务、卡片、证据、关系、检索、向量检索、共享审核、管理、导入、归档、书籍结构、源块、分析和知识单元。

45 张表：

- 身份与空间：`schema_migrations`，`users`，`user_roles`，`sessions`，`auth_events`，`workspaces`，`memberships`，`workspace_events`，`outbox_events`，`idempotency_keys`
- 书籍与任务：`books`，`upload_sessions`，`book_files`，`tasks`，`task_events`，`parsed_documents`，`parsed_chunks`，`distillation_runs`
- 私人知识与共享：`knowledge_revisions`，`revision_evidence`，`cards`，`domain_events`，`share_submissions`，`shared_cards`，`shared_card_revisions`，`review_events`，`revision_relations`，`embedding_index`
- 治理与归档：`workspace_quotas`，`model_reservations`，`governance_requests`，`governance_events`，`archive_jobs`，`import_previews`，`credential_proposals`，`workspace_model_policies`，`task_cloud_consents`
- 书籍工作台：`book_structure_revisions`，`book_analysis_nodes`，`book_summary_reviews`，`book_duplicate_decisions`，`book_unit_reviews`，`book_unit_merges`，`book_unit_review_events`，`book_merge_states`

RLS 在业务表上为 `ENABLE` 且 `FORCE`。`users`，`user_roles`，`sessions`，`auth_events`，`schema_migrations` 不启用 RLS，由角色授权保护。平台角色为 `user`，`reviewer`，`admin`，`ops`，`auditor`。空间成员角色为 `owner` 或 `member`。

本审计没有连上真实 PostgreSQL，因此 RLS 策略未被本轮执行证明。

## 8. Web 边界

已接到真实 API 调用形状的路由包括：工作台、书籍、任务、卡片、检索、共享库、共享申请、导入导出、账号、审核员队列、审计员审计、管理员用户与空间、候选、导入、归档和书籍预览。

`pendingDesign` 仍覆盖：审核概览、审核记录、管理总览、共享知识管理、模型与配额、任务管理、运行总览、服务健康、备份、审计概览、受控访问。非审核员的队列和非审计员的审计也走该占位。

页面上仍有明确禁用且标题为“尚未接入”的控件，包括原文件下载、编辑元数据、删除资料、配额数值、MFA、共享批量导出、稳定引用、反馈、检索证据详情和收藏。这些控件保持未实现。

## 9. 过时文档

以下文件与 `018c40f` 冲突，本审计不修改它们：

- `README.md`：仍写平台迁移尚未实施，前端、知识正文迁移、共享、自动蒸馏和归档 Worker 均未实现；也写 MCP 与任务 Worker 尚未实现。
- `docs/development/roadmap.md`：阶段 V3 仍标为“规划，未实施”；阶段 2 仍把只读 MCP 列为未完成。
- `src/brainhub/worker/README.md`，`src/brainhub/mcp/README.md`，`src/brainhub/model_gateway/README.md`，`src/brainhub/analytics/README.md`，`src/brainhub/relations/README.md`，`src/brainhub/skills/README.md`。

`src/brainhub/distiller/README.md` 与 `src/brainhub/retriever/README.md` 对本地能力的描述仍可用；其中“模型网关、向量、RRF、问答、MCP 未实现”需要按本盘点拆开：MCP 只读代码已存在，网关、RRF 和问答仍未实现。

`docs/api/openapi-v3-contract.yaml` 的路径和 schema 名称与当前导出一致。差异是 `/api/v1/health` 和 6 个请求或错误 schema 缺少当前代码导出的 `additionalProperties`。默认 pytest 因此失败 2 条。详见 `test-baseline.md`。本审计不改该契约。

## 10. M0 放行结论

本盘点满足方案 M0 的文档交付和证据要求：每项能力有源码路径，已有测试的写明测试文件，未运行的写明未运行。本地模式与平台模式的写边界已分开。

本盘点不满足方案附录 B 的功能完成定义，也不满足 M1 放行条件。M1 仍须在真实 PostgreSQL 上证明两个用户不能读、搜、下载或操作对方私人资源，且管理员/运维不因身份读取私人正文。

## 11. 人工评审清单

- [ ] 同意第 1 节状态词，并同意实验记录和静态原型不能改记为通过。
- [ ] 同意第 2 节两条写路径没有自动同步，归档消费者不能写入活 Vault。
- [ ] 同意平台代码一律保持“未生产验收”，直到真实 PostgreSQL 与可重复验收完成。
- [ ] 同意 `test-baseline.md` 中未运行项不是通过。
- [ ] 同意 `data-mapping.md` 中 Vault `published` 不能自动变成共享发布。
- [ ] 同意本审计之后才能讨论 M1，且 M1 不能把本文件当作生产发布证明。
