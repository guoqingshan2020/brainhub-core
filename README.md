# BrainHub Core

个人 AI 第二大脑系统代码仓库。**Markdown + Git 是权威来源，索引与 AI 能力均可重建。**

## 当前交付：0.2.0 本地人工审核闭环

已实现：

- Markdown / TXT / PDF / DOCX 本地导入、SHA256、版权说明与不可变原始快照。
- 有大小/解压/提取文本/页数/超时限制的解析；章节、段落、PDF 物理页码及版本化分块。
- JSON 候选知识输入、Schema 验证、短证据精确对齐、幂等写入 Inbox。
- 显式人工核验与发布、审核后修改拦截、归档、无覆盖写入、稳定 ID 和脱敏审计。
- SQLite FTS5 中文 trigram 与短词子串检索，published 硬过滤，增量/重命名/删除/全量重建及实时 Hash 防失效。
- 离线 CLI、临时 Vault 回归测试、健康检查 API 与容器模板。

**propose 接收人工或授权产生的候选 JSON，不是自动 AI 蒸馏。** 尚未实现模型网关/四级理解、OCR、向量与 RRF、自动问答、MCP、任务 Worker、Web 审核面板或跨设备写入。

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
- [本地闭环 ADR](docs/architecture/0002-local-workflow.md)
- docs/examples/candidate.example.json：候选 JSON 结构示例，占位值不可直接发布。
- src/brainhub/：加工、审核、索引、检索与接口模块。
- src/brainhub/schemas/：七份版本化 JSON Schema（Vault 带同版本副本）。
- prompts/ / configs/：Prompt 和未来服务配置契约；CLI 不自动加载 YAML。
- tests/：仅使用虚构资料与临时目录，不改写正式知识库。
- deploy/：健康接口容器模板，不是完整业务部署。

知识库独立位于 ../brainhub-vault，不作为子模块纳入代码库，可直接用 Obsidian 打开。

## API 与安全边界

安装 .[api] 后可用 python -m uvicorn brainhub.api.app:app --host 127.0.0.1 --port 8000。
REST 仍仅 GET /health；业务写入只通过显式 CLI 命令，review 额外要求 --confirm。

不自动 commit/push、读取凭据、上传资料或调用外部模型。默认只检索 published，过时索引不返回变更后的权威文件。
真实知识的忠实度、结论与边界必须人工审核，精确片段匹配不等于事实正确。权限、云模型与远程发布另行审查。
