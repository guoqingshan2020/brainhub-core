# BrainHub Core

> 本机已授权教材运行入口：<http://127.0.0.1:15174>。
> 登录信息只保存在 `.local/book-acceptance/login.json`；完整 PDF 本地解析成功，
> 技术节选云蒸馏生成五张待审卡，整书云蒸馏/人工质量未验收。
> 详见 [运行说明](docs/operations/authorized-book-run.md)。

AI 知识蒸馏与第二大脑系统代码仓库。**当前 0.2.0 本地模式仍以 Markdown/Vault 为知识权威，SQLite 是派生索引；目标多人平台已决定改用 PostgreSQL 在线权威，Markdown/Git 用于导出归档，尚未实施迁移。**

目标架构见 [ADR 0004](docs/architecture/0004-database-authority.md)、[附件详细评审及落地设计](docs/design/BrainHub_数据库权威与Markdown_Git归档_评审及落地设计.md)与[多人主方案 1.2](docs/design/BrainHub_V2.1_多用户隔离共享与跨设备部署详细设计方案.md)。下文“0.2.0 本地闭环”仍仅描述个人版；平台后端正在独立开发，尚未迁移或完成多人验收。

## 当前交付：0.2.0 本地人工审核闭环

已实现：

- Markdown / TXT / PDF / DOCX 本地导入、SHA256、版权说明与不可变原始快照。
- 有大小/解压/提取文本/页数/超时限制的解析；章节、段落、PDF 物理页码及版本化分块。
- JSON 候选知识输入、Schema 验证、短证据精确对齐、幂等写入 Inbox。
- 显式人工核验与发布、审核后修改拦截、归档、无覆盖写入、稳定 ID 和脱敏审计。
- SQLite FTS5 中文 trigram 与短词子串检索，published 硬过滤，增量/重命名/删除/全量重建及实时 Hash 防失效。
- 离线 CLI、临时 Vault 回归测试、健康检查 API 与容器模板。

**propose 接收人工或授权产生的候选 JSON，不是自动 AI 蒸馏。** 尚未实现模型网关/四级理解、OCR、向量与 RRF、自动问答、MCP、任务 Worker、Web 审核面板或跨设备写入。

## V3 平台开发进展（未部署）

已编写认证/会话和个人空间列表、详情、改名 API，以及 PostgreSQL 身份/空间迁移、RLS、审计/Outbox/幂等事务初版。默认应用仍只开放健康检查，必须显式启用平台工厂；本机未配置真实 PostgreSQL，集成测试暂跳过，不能作为生产或多用户隔离已验收。

入口：[运行与临时测试说明](docs/operations/platform-foundation.md)、[本轮实施记录](docs/development/v3.0-m2-identity-foundation.md)、[ADR 0005](docs/architecture/0005-identity-workspace-foundation.md)。前端、知识正文数据库迁移、共享、自动蒸馏和归档 Worker 均未实现。

## 快速开始（PowerShell）

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,parsers]"
$env:BRAINHUB_VAULT_PATH = "D:\GitData\brainhub-vault"
$env:BRAINHUB_DATA_DIR = "D:\GitData\brainhub-core\var"
.\.venv\Scripts\brainhub.exe doctor
.\.venv\Scripts\brainhub.exe validate
.\.venv\Scripts\brainhub.exe index-sync
.\.venv\Scripts\brainhub.exe search "待查术语"
.\.venv\Scripts\python.exe -m pytest -q
```

首次安装访问包源，业务流程不联网、不调用模型。.env 不自动加载，参数优先于环境变量，相对路径基于当前目录。
不安装包时可设置 $env:PYTHONPATH="src"，使用 python -m brainhub。PDF/DOCX 需 .[parsers]，API 需 .[api]。

完整流程与审核命令见 [本地闭环操作手册](docs/operations/workflow.md)。
原始快照位于 Vault 外 data-dir/originals，**必须单独加密备份**；parsed 与 SQLite 可重建。

## 项目导航

- [原始 V2.0 详细方案](docs/design/BrainHub_V2_融合优化版详细设计方案.md)（原样保留）
- [分批实施计划](docs/development/implementation-plan.md)
- [开发路线与完成状态](docs/development/roadmap.md)
- [V3.0 多角色页面与联调规范](docs/design/BrainHub_V3.0_逐页面开发规格与前后端联调规范.md)
- [V3.0 实施计划](docs/development/v3.0-implementation-plan.md)
- [本地闭环 ADR](docs/architecture/0002-local-workflow.md)
- docs/examples/candidate.example.json：候选 JSON 结构示例，占位值不可直接发布。
- src/brainhub/：加工、审核、索引、检索与接口模块。
- src/brainhub/schemas/：七份本地资产 JSON Schema（Vault 带相应副本），另有独立平台 Workspace 事件 Schema。
- prompts/ / configs/：Prompt 和未来服务配置契约；CLI 不自动加载 YAML。
- tests/：仅使用虚构资料与临时目录，不改写正式知识库。
- deploy/：健康接口容器模板，不是完整业务部署。

知识库独立位于 ../brainhub-vault，不作为子模块纳入代码库，可直接用 Obsidian 打开。

## API 与安全边界

安装 .[api] 后可用 python -m uvicorn brainhub.api.app:app --host 127.0.0.1 --port 8000。
默认 REST 仅 GET /health 与 /api/v1/health；个人版写入仍通过显式 CLI，review 要求 --confirm。平台工厂的认证/空间接口为独立开发候选，见上方运行说明，不操作当前 Vault。

不自动 commit/push、读取凭据、上传资料或调用外部模型。默认只检索 published，过时索引不返回变更后的权威文件。
真实知识的忠实度、结论与边界必须人工审核，精确片段匹配不等于事实正确。权限、云模型与远程发布另行审查。


## V3 本轮开发交付

- [任务 1–16 交付矩阵（含未完成项）](docs/development/v3.0-delivery-status.md)
- [本地验证与部署边界](docs/operations/v3-local-validation.md)
- [真实处理与不可变修订 ADR](docs/architecture/0006-processing-and-staged-delivery.md)
- 前端使用零远程依赖原生 ES modules：`node web/server.mjs`，只监听本机。

- [本地模型与治理/归档继续实施记录](docs/development/v3.0-gap-closure.md)
- [本地模型、MinIO 与 ClamAV 部署和实服务验收](docs/operations/local-model-minio-clamav.md)
- [显式 prompt-json 蒸馏兼容与质量边界（ADR 0013）](docs/architecture/0013-explicit-prompt-json-distillation.md)：真实合成基线和临时库链路通过，不等于真实书籍或生产上线验收。

全解析文档分批蒸馏、断点与覆盖率说明见 [ADR 0008](docs/architecture/0008-whole-document-distillation-batches.md)：逐批产生待审候选，不等于自动完成全书质量审核；迁移仅在临时测试库验证。

- [独立云模型合成质量验证](docs/operations/cloud-synthetic-quality.md)：显式确认、固定虚构样本、无业务数据外发；真实云测 embedding 通过；蒸馏仍有非照抄与语义保真未通过项，各版本失败/检查结果均保留。

- [2026-12-09 一次性留出集验证](docs/development/cloud-holdout-2026-12-09-review.md)：冻结四例后调用，自动评分 2/4；没有放宽规则或切换生产。

- [来源句计划与受限改写实验（ADR 0014）](docs/architecture/0014-experimental-source-plan-rewrite.md)：来源完整性与非照抄通过，但词面误拒和语义风险尚未解决，不接生产。

- [受限句型来源约束校验（ADR 0015）](docs/architecture/0015-controlled-claim-constraints.md)：离线槽位比较支持有限等价改写，未知句型待审，不代表模型质量或发布许可。

- [两阶段实验旁路双评分](docs/development/fact-sidecar-offline-2026-12-09.md)：旧来源关卡先行，新诊断不覆盖旧评分；仅离线联调，不接生产。

- [真实云端双评分开发实验](docs/development/cloud-sidecar-2026-12-09-review.md)：六次响应成功，严格质量仍未通过；发现新增排序方向，不接生产。

- [来源绑定模板云端实验](docs/development/cloud-template-2026-12-09-review.md)：3 次请求、9 张模板卡通过受限检查；仅模板选择，不代表自由总结验收。

- [模板来源边界离线回归](docs/development/template-boundary-offline-2026-12-09-review.md)：嵌套逻辑保守待审，不重算旧云结果。
- [开放式蒸馏验收标准草案](docs/development/open-distillation-acceptance.md)：来源支持性、核心命题覆盖、实用性与独立人工审核任务。

- [逐命题审核流程离线演练](docs/development/offline-distillation-review-2026-12-09-review.md)：内容绑定、双份分歧和裁决流程，仅模拟，不授予验收/发布权限。
