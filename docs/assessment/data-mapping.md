# M0 数据映射

审计日期：2026-12-19  
被审计代码：`018c40f9b69339ed3db3e6647792f783be952dd8`  
对照方案：`docs/design/BrainHub_Core融合知识蒸馏系统改造实施方案-2026-12-19.md` 第 4 章与第 10 章。

本文只记录当前对象如何对应方案目标，以及哪些字段不能自动迁移。它不执行迁移，不创建映射表，不改写 Vault 或 PostgreSQL。

## 1. 两条写权威

| 权威 | 当前写入者 | 标识 | 正文位置 |
|---|---|---|---|
| 本地在线权威 | CLI | `KNO-YYYY-NNNNNN`，`SRC-YYYY-NNNNNN` | Vault Markdown front matter + 正文 |
| 本地派生索引 | `index-sync` / `index-rebuild` | 与 Vault ID 相同 | SQLite `cards_fts` |
| 本地原件 | `source-import` | SHA-256 文件名 | `data/originals/{sha256}.ext`，位于 Vault 外 |
| 平台在线权威 | 平台 API 与 Worker，仅在显式工厂启用后 | UUID | PostgreSQL `brainhub` |
| 平台原件 | 上传完成路径 | `book_files` 记录 Hash 与对象键 | 私有对象存储或受控资产卷 |
| 归档副本 | `archive_worker.py` | 归档仓库自己的 Git 历史 | 活 Vault 之外的本地 Git；禁止远程命令 |

没有代码把 Vault 写入自动复制到 PostgreSQL，也没有代码把 PostgreSQL 正文写回活 Vault。`src/brainhub/cli.py` 不引用平台服务。`src/brainhub/vault/` 不引用 `psycopg`。

因此当前风险是两套权威并存，而不是运行时双写。若后续同时开放两个写入口，同一知识会产生两套 ID 和两套状态。M1 必须先选定一个在线写入口，再做映射。

## 2. 对象映射

| 方案目标 | 本地现物 | 平台现物 | 映射结论 |
|---|---|---|---|
| Workspace | 单机 Vault，无空间 ID | `workspaces` + `memberships` | 平台对象已存在；本地 Vault 没有空间归属 |
| Source | `SRC-*` Markdown，类型见 `source.schema.json` | `books` | 可人工映射为一本书；字段不完整，不能自动生成来源类型、ISBN、学科、学段 |
| SourceVersion | 原件 SHA-256 与导入记录 | `book_files`，`upload_sessions` | Hash 可对齐；没有方案中的 `version_no` 一等字段名 |
| ParseRun | 解析器输出写回 Vault 派生结构 | `parsed_documents`，关联 `tasks` | 平台有解析结果行，没有名为 ParseRun 的表 |
| Chapter | 本地章节树 | `book_structure_revisions.sections` JSON | 章节是 JSON 版本，不是 `chapters` 表 |
| Segment | 本地分块与定位 | `parsed_chunks`，`locator jsonb` | 可引用，但新解析是否覆盖旧块尚未按方案的“已引用不得覆盖”验收 |
| KnowledgeItem | `KNO-*` 卡片身份 | `cards` | 稳定身份可对应；平台卡片必须有 `book_id` |
| KnowledgeRevision | Vault `version` 与状态流转 | `knowledge_revisions`，`predecessor_id` | 平台修订不可原地更新；本地发布是改状态，不是新修订行 |
| Claim | 无独立对象；知识正文内含主张 | `book_analysis_nodes.metadata` 中 `kind=claim` | 只存在分析 JSON；不能映射成已审核 Claim |
| Evidence | `evidence.schema.json`：`direct_quote`，`paraphrase_support`，`model_inference` | `revision_evidence` | 可保留引用文本和定位；字符串匹配不等于事实成立 |
| Relation | 11 种：`RELATED_TO`，`IS_A`，`PART_OF`，`SUPPORTS`，`CONTRADICTS`，`EXTENDS`，`APPLIES_TO`，`DERIVED_FROM`，`EXAMPLE_OF`，`PREREQUISITE_OF`，`IMPLEMENTS` | `revision_relations.kind` 仅 `supports`，`contradicts`，`extends`，`related` | 多出的 7 种没有平台枚举，不能静默折叠 |
| DistillationTask | 无 | `tasks.kind` 为 `parse` 或 `distill` | 可对应任务头；没有 Stage/Attempt/Output 表 |
| Evaluation / SOLO | 无 | 无 | 不迁移 |
| 四个专业域 | 无 | 无 | 不迁移 |
| PublicationSubmission | Vault `published` 只表示本地发布 | `share_submissions` | 必须人工判断后才能建立；禁止按状态名自动提交 |
| SharedKnowledgeRevision | 无独立共享副本 | `shared_card_revisions.snapshot` | 只有已经走过平台共享流的行才有快照 |

知识类型 `K01`–`K10` 仍是本地 Schema 枚举。平台修订没有这 10 类列。迁移时要保留原始类型，不能把全部卡片收成一种平台正文。

## 3. 状态映射

方案建议只作为人工核对表。本审计不执行该映射。

| 来源状态 | 所在权威 | 建议落点 | 禁止的自动动作 |
|---|---|---|---|
| Vault `draft` | 本地 | 平台草稿，未核验 | 不要写成已核验 |
| Vault `review_pending` | 本地 | 待人工核验 | 不要写成共享待审 |
| Vault `needs_revision` | 本地 | 待修改 | 不要覆盖已有平台修订 |
| Vault `verified` | 本地 | 已人工核验、未共享 | 不要创建 `share_submissions` |
| Vault `published` | 本地 | 先核对审核证据；私人已核验候选 | 不要写成 `shared_cards.status = published` |
| Vault `contested`，`deprecated` | 本地 | 保留历史，单独标记争议或弃用 | 不要恢复成可共享 |
| Vault `rejected` | 本地 | 拒绝记录 | 不要重新进入 Inbox |
| Vault `archived` | 本地 | 归档，保留历史核验 | 不要删除证据 |
| 平台 `cards.status = active` 且有 `published_revision_id` | 平台 | 私人已发布指针 | 不要当成共享库可见 |
| 平台 `knowledge_revisions.status = published` | 平台 | 该修订的状态词 | 不要与 `shared_cards.status` 合并成一个枚举 |
| 平台 `share_submissions.status` | 平台 | `pending`，`approved`，`rejected`，`withdrawn` | 不要用 Vault 状态覆盖 |
| 平台 `shared_cards.status` | 平台 | `published` 或 `revoked` | 撤销后不得继续当可检索正文 |
| `quality_status = not-evaluated` | 平台蒸馏结果 | 保持未评价 | 不要改记为通过 |
| `production_quality = not-evaluated` | `model_quality.py` | 保持未评价 | 不要用实验 JSON 覆盖 |

本地审核动作定义在 `src/brainhub/review/service.py`：`submit`，`verify`，`publish`，`revise`，`reject`，`contest`，`deprecate`，`archive`。`verify` 要求 `--confirm` 与 `--evidence-reviewed`。这些动作只改 Vault。

## 4. 标识映射

| 本地 | 平台 | 迁移要求 |
|---|---|---|
| `KNO-YYYY-NNNNNN` | `cards.id` UUID | 建立外部映射表后再导入；不能把本地 ID 截断进 UUID |
| `SRC-YYYY-NNNNNN` | `books.id` UUID | 一本书可对应多个文件版本，不能用标题去重 |
| 原件 SHA-256 | `book_files` Hash | Hash 相同只证明字节相同，不证明权利声明相同 |
| Vault `version` 整数 | `cards.version` 与 `knowledge_revisions.version` | 两边都叫 version，语义独立，不能取较大值覆盖 |
| SQLite FTS `id` | `knowledge_revisions.search_vector` | 索引可重建；不能把 SQLite 行当作权威正文 |

映射表本身尚不存在。M0 不创建它。

## 5. 不能自动迁移的内容

- Vault `published` 到共享发布。
- 实验蒸馏结果到正式知识。`template_admission.py` 写明这是保守实验准入，不是语义蕴含。
- `book_analysis_nodes.metadata` 里的 concept/claim 到已审核 Claim。提示词要求逐条人工复核且禁止发布。
- 本地 11 种关系中平台枚举没有的 7 种。
- 模型推理证据 `model_inference` 到事实成立。
- `docs/development/` 中的质量、holdout、sidecar、template JSON。
- V4 HTML 原型中的示例书籍、标准条款和 SOLO 样例。
- 任何 `.env`、`.local/`、`var/` 运行数据。这些路径已在 `.gitignore`，本审计未读取密钥。

## 6. 双写与恢复风险

若 M1 之前同时使用 CLI 和平台 API 修改同一本书，会出现：

- 两套 ID，无法用标题或 Hash 唯一决定哪边更新。
- 两套 `published` 词，检索范围不同。
- 本地 SQLite 与平台 `search_vector` 各自失效，互不通知。
- 归档 Worker 只消费平台 Outbox，不会把 CLI 新卡带进归档仓库。

恢复时必须以选定的在线权威为准，另一边只读。方案要求的只读窗口、幂等映射、Hash/证据/权限校验和抽样复核都还没有执行记录。本文件不把这些步骤标成已完成。
