# 融合改造详细任务计划

日期：2026-12-19  
对照方案：`docs/design/BrainHub_Core融合知识蒸馏系统改造实施方案-2026-12-19.md`  
对照审计：`docs/assessment/current-state-inventory.md`、`test-baseline.md`、`data-mapping.md`  
当前分支基线：`7ba19ee`（M0 审计），被审计代码 `018c40f`  
范围：把 M1–M8 拆成可执行任务。本文件不把任何里程碑标成生产验收。

状态词沿用 M0：`done` 只表示该任务的代码和指定测试已完成；`ready` 可以开工；`blocked` 缺环境或人工决定；`later` 依赖前序放行。

## 1. 已由现有 ADR 和 M0 确定的事项

这些项不再作为开工阻塞。后续任务按此执行。

| 事项 | 决定 | 依据 |
|---|---|---|
| 在线权威 | PostgreSQL 是平台在线正文、权限、任务和共享的权威 | ADR 0004 |
| 本地模式 | 长期保留 CLI/Vault/SQLite，作为个人离线写入口 | M0 第 2 节；CLI 与平台无交叉导入 |
| 双写 | 同一进程不得同时把 Vault 和 PostgreSQL 当作同一资源的写权威 | 方案第 0.3 节；本轮增加导入边界测试 |
| 队列 | 任务状态在 PostgreSQL。Redis 不是首期硬依赖 | ADR 0004；仓库无 Redis 客户端 |
| 向量 | 现有 `embedding double precision[]` 保持实验。pgvector 放到 M7，且须先过权限过滤评测 | 迁移 `0011` |
| 前端 | 延续原生 ES modules。不在 M1–M4 重写成 Vue3 | `web/src/main.js`；方案第 3.1 节允许先沿用 |
| 默认进程 | `create_app()` 只提供健康检查。平台必须显式工厂 | ADR 0005 |
| 对象存储 | 开发默认受控本地资产卷；部署可选用已有 MinIO 适配。不新建第二套文件库 | `deploy/compose.platform-services.yaml`，ADR 0010 |
| 模型网关 | `configs/models.yaml` 保持 `gateway.enabled: false`，直到 M4 最小网关有独立放行 | 配置注释与 M0 |

## 2. 仍须人工决定，且不阻塞 M1–M4

| 编号 | 决定 | 阻塞 |
|---|---|---|
| D1 | 首期模型供应商、出站范围和脱敏策略 | M4 云路径放行、M5 质量阈值 |
| D2 | 试点学科、教材样本、任务类型、教研验收人 | M5/M6 业务验收 |
| D3 | 课程标准、教材、命题规范的版权和使用授权 | M6 |
| D4 | SOLO 量规维护者、审批者和生效版本 | M5/M6 |
| D5 | 共享是否跨组织，以及审核角色如何配置 | M6 放行 |
| D6 | 是否在本机安装可销毁 PostgreSQL 17，供 `BRAINHUB_TEST_PG_DSN` 使用 | M1 真实库放行 |

未获 D6 之前，不安装数据库服务，不连接任何已有业务库，不把跳过的 postgres 测试记为通过。

## 3. 总顺序

```text
M0 审计          done（7ba19ee，待 PR #1 人工评审）
M1 身份与权威    本轮只完成目录检查和写边界；真实库放行 blocked on D6
M2 来源与解析    later，依赖 M1 真实库放行
M3 统一知识模型  later，依赖 M2
M4 蒸馏 MVP      later，依赖 M3；云路径另等 D1
M5 评价与 SOLO   later，依赖 D1/D2/D4
M6 专业域与共享  later，依赖 D3/D5；共享快照代码已有，专业域未实现
M7 检索与 MCP    later；MCP 只读代码已有，混合检索未实现
M8 生产化        later，依赖 M1–M7 放行和负责人签署
```

每个任务完成须同时满足方案附录 B 中适用的条目。静态原型、实验 JSON 和 DOM 测试不能单独放行。

## 4. M1 任务

| ID | 状态 | 工作 | 文件 | 验收 |
|---|---|---|---|---|
| M1-01 | done | 启动时检查全部 FORCE RLS 业务表，不只旧的 37 张 | `src/brainhub/platform/db.py` | `credential_proposals`、`workspace_model_policies`、`task_cloud_consents` 进入 `TENANT_RLS_TABLES`；旧计数 37 被拒绝 |
| M1-02 | done | 禁止 CLI 与平台写模块互相导入 | `tests/test_mode_boundary.py` | 默认 pytest 覆盖该测试 |
| M1-03 | blocked | 安装或指定可销毁本机 PostgreSQL 17 控制库 | 本机环境，不入库 | DSN 只指向 localhost 且库名以 `brainhub_test_` 开头 |
| M1-04 | blocked | 运行 `pytest -m postgres` | `tests/platform/test_postgres.py` 等 | 两用户互不可读、搜、下载；管理员/运维接口不返回私人正文 |
| M1-05 | blocked | 在临时库做 `pg_dump` / `pg_restore` 演练 | 现有 postgres 测试与 `docs/operations/v3-local-validation.md` | 恢复后权限和撤销状态仍成立；不恢复到业务库 |
| M1-06 | later | 用 M1-04 的结果更新 README 中“平台未实现”的过时句 | `README.md` | 只改已被真实库测试证明的句子，不写生产已验收 |

M1 放行仍取决于 M1-04 和 M1-05。M1-01 只说明连接检查与迁移 0017/0019 对齐，不说明 RLS 已在真实库执行通过。

身份表 `users`、`user_roles`、`sessions`、`auth_events`、`schema_migrations` 继续不启用 RLS，由角色授权保护。不要为了凑表数把它们加进 `TENANT_RLS_TABLES`。

## 5. M2 任务

现有平台对象是 `books`、`book_files`、`upload_sessions`、`parsed_documents`、`parsed_chunks.locator`、`book_structure_revisions`。没有名为 Source、SourceVersion、ParseRun、Chapter、Segment 的表。

| ID | 状态 | 工作 | 验收 |
|---|---|---|---|
| M2-01 | later | 冻结来源契约：在现有书籍/文件表上补齐方案字段，不建第二套来源库 | 新迁移只扩展 `books` / `book_files`；旧文件对象键不被覆盖 |
| M2-02 | later | 把解析结果固化为可引用片段，已被正式证据引用的片段拒绝被新解析覆盖 | 页码、章节、段落和 Hash 可复现 |
| M2-03 | later | 原文件下载授权。当前 Web 按钮写明“尚未接入” | 无权用户下载和读解析文本均失败；对象键不可猜测直链 |
| M2-04 | later | 书籍详情页的编辑元数据和删除资料接入真实 API | 浏览器走通主路径；DOM 测试不能单独算完成 |

M2 不把本地 `SRC-*` 自动导入平台。映射规则见 `data-mapping.md`。

## 6. M3 任务

| ID | 状态 | 工作 | 验收 |
|---|---|---|---|
| M3-01 | later | 新增一等 `claims` 与 `claim_evidence`，绑定不可变修订 | 一条知识可有多条 Claim；一条 Claim 可有多条 Evidence |
| M3-02 | later | Evidence 保存来源版本、片段 Hash 和定位快照 | 字符串精确匹配不记为事实成立 |
| M3-03 | later | 关系枚举扩展或显式映射。本地 11 种，平台目前 4 种 | 不能静默丢掉 `IS_A`、`PART_OF`、`APPLIES_TO`、`DERIVED_FROM`、`EXAMPLE_OF`、`PREREQUISITE_OF`、`IMPLEMENTS` |
| M3-04 | later | 恢复旧修订时生成新修订，不回拨指针 | 旧修订字节不变 |
| M3-05 | later | 私人卡片 PostgreSQL FTS 与 SQLite FTS 的查询对照 | 只比较授权结果；SQLite 仍只服务本地模式 |

`book_analysis_nodes.metadata` 里的 concept/claim 保持实验，不迁移成已审核 Claim。

## 7. M4 任务

| ID | 状态 | 工作 | 验收 |
|---|---|---|---|
| M4-01 | later | 在 `tasks` 上增加阶段记录，而不是只保留 `attempt` 和 `task_events` | `parse -> structure -> extract -> source_validate -> persist_inbox` 可查询 |
| M4-02 | later | 最小模型网关接口。调用从 `local_model.py` / `cloud_model.py` 收口，网关默认仍关闭 | 未启用网关时不发模型请求 |
| M4-03 | later | 非法 JSON、无 Evidence、证据不匹配都不写正式知识 | 失败留在任务错误码，不进合格候选 |
| M4-04 | later | Worker 重启、取消、过期租约和重试幂等 | 真实 PostgreSQL 测试证明不重复写入 |
| M4-05 | blocked | 云模型路径 | 等待 D1；现有云蒸馏保持 `not-evaluated` |

现有 `worker/runtime.py` 的 `claim()` 可以复用。不要另起 Redis 队列。

## 8. M5 任务

| ID | 状态 | 工作 | 验收 |
|---|---|---|---|
| M5-01 | later | Claim 级审核队列，决定绑定修订和 Claim | 不能跳过核验；新修订使旧审核失效 |
| M5-02 | blocked | SOLO 五层级、评价对象和量规版本 | 等待 D4；模型评价不获得发布资格 |
| M5-03 | blocked | 固定留出集质量报告 | 等待 D1/D2；禁止改评分方向宣称通过 |

## 9. M6 任务

共享快照、独立共享修订和撤销状态已经有平台代码，仍未生产验收。四个专业域没有表。

| ID | 状态 | 工作 | 验收 |
|---|---|---|---|
| M6-01 | later | 用真实库补共享提交、审核、撤销测试 | 私人修改不改变共享快照；撤销后详情和检索失效 |
| M6-02 | blocked | 课程标准、教材知识、命题规范、SOLO 评价库 | 等待 D3/D4；挂在统一知识模型上，不建第二套证据库 |
| M6-03 | blocked | 跨组织共享策略 | 等待 D5 |

Vault `published` 和平台 `cards.published_revision_id` 都不得自动变成 `shared_cards.status = published`。

## 10. M7 任务

| ID | 状态 | 工作 | 验收 |
|---|---|---|---|
| M7-01 | later | 权限预过滤后的 PostgreSQL FTS 评测集 | 无权内容不出现在结果、分数或模型上下文 |
| M7-02 | later | MCP 与 REST 使用同一授权。现有只读 loopback 工具保留 | 写工具另行授权；模块 README 在测试通过后更新 |
| M7-03 | later | pgvector 与 RRF | 仅在 M7-01 通过后；当前数组向量保持实验 |
| M7-04 | later | 跨书综合 | 每条结论保留来源 Claim 和 Evidence |

## 11. M8 任务

| ID | 状态 | 工作 | 验收 |
|---|---|---|---|
| M8-01 | later | Compose 启动、健康、备份和恢复演练 | 数据库与对象联合恢复；恢复后权限和撤销正确 |
| M8-02 | later | 日志脱敏、密钥轮换、积压和死信告警 | 日志无原书全文、模型密钥和敏感 Prompt |
| M8-03 | later | 负载、故障注入和回滚 | P0/P1 关闭后由负责人签署生产发布 |

本机当前没有 Docker，也没有 `psql`。M8 不能在此环境宣称完成。

## 12. 本轮已执行

| 任务 | 结果 |
|---|---|
| M1-01 | `TENANT_RLS_TABLES` 从 37 张扩到 40 张，补上迁移 0017/0019 已强制 RLS 的三张表。计数不符或 RLS 未强制时，业务连接在查询前拒绝。 |
| M1-02 | 新增 AST 测试，平台包不导入 Vault/CLI，CLI 不导入平台包。 |
| M1-03 至 M1-05 | 未执行。`BRAINHUB_TEST_PG_DSN` 未设置，本机无 `psql` 和 Docker。安装数据库服务会影响本机，需先确认 D6。 |
| OpenAPI 契约漂移 | 未在本轮改文件。默认 pytest 仍有 2 条契约失败，留在 M0 基线中，避免把快照更新混进权限修复。 |

本轮没有迁移真实数据，没有改 `origin`，没有把实验质量改记为通过。

## 13. 下一步

1. 评审人确认 D6 后，在可销毁实例上跑 M1-04 和 M1-05。
2. 契约失败单独开任务：重新导出 `docs/api/openapi-v3-contract.yaml` 并复跑两条契约测试。
3. M1 真实库放行前不开始 M2 的新迁移。
