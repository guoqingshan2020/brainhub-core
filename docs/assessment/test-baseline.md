# M0 测试基线

审计日期：2026-12-19  
被审计代码：`018c40f9b69339ed3db3e6647792f783be952dd8`  
工作目录：`D:\GitData\brainhub-core`  
解释规则：未运行不是通过。跳过不是通过。DOM 协议测试不是浏览器验收。临时库或脚本化数据库不是生产验收。

## 1. 环境

| 项 | 值 |
|---|---|
| 操作系统 | Windows，PowerShell |
| 被审计提交 | `018c40f9b69339ed3db3e6647792f783be952dd8` |
| Python | 3.11.7，解释器 `.venv\Scripts\python.exe` |
| pytest | 9.2.0 |
| 默认应用依赖 | 审计开始时 `.venv` 缺少 `yaml`，导致平台外的本地测试无法收集 |
| 平台额外依赖 | 本轮执行 `.venv\Scripts\python.exe -m pip install -e ".[dev,parsers,api,platform]"`，只为跑测试；不改变业务源码 |
| `BRAINHUB_TEST_PG_DSN` | 未设置 |
| `BRAINHUB_TEST_LIVE_SERVICES` | 未设置 |
| `psql` | 不在 PATH |
| `docker` | 本机未安装 |
| Node 测试 | `web/package.json` 脚本为 `node --test tests/*.test.mjs` |

postgres 标记定义在 `pyproject.toml`：只允许指向本机 `brainhub_test_*` 临时库。`tests/platform/test_postgres.py` 在 DSN 缺失时跳过。live 测试在 `BRAINHUB_TEST_LIVE_SERVICES` 不等于 `1` 时跳过。本轮不创建、不猜测、不连接任何业务数据库。

## 2. 已运行：前端

命令：

```powershell
node --test web/tests/*.test.mjs
```

结果：139 通过，0 失败，0 跳过，0 取消。`duration_ms` 1255.5582。

覆盖文件：`web/tests/events.test.mjs`，`web/tests/pages.test.mjs`。  
`pages.test.mjs` 文件头写明这是离线 DOM 契约测试，不能代替浏览器或布局验收。夹具使用虚构用户和虚构空间。

## 3. 已运行：修复依赖前的 Python 收集

命令：

```powershell
.venv\Scripts\python.exe -m pytest -q --tb=no -p no:cacheprovider
```

结果：17 跳过，33 收集错误。退出码非 0。

直接原因：`src/brainhub/vault/store.py` 导入 `yaml`，可编辑安装环境缺少核心依赖 PyYAML。该次结果只证明环境不完整，不证明业务失败，也不证明业务通过。

## 4. Python 默认套件

依赖安装完成后的命令：

```powershell
.venv\Scripts\python.exe -m pytest -q --tb=line -p no:cacheprovider
```

结果：2 失败，791 通过，72 跳过。耗时 82.26 秒。退出码 1。

失败用例：

- `tests/contracts/test_contracts.py::test_checked_in_openapi_matches_actual_routes`
- `tests/platform/test_exports.py::test_exported_openapi_matches_current_routes`

两条都是已提交的 `docs/api/openapi-v3-contract.yaml` 与 `scripts/export_platform_contract.py` 的当前导出不一致。路径集合和 schema 名称集合相同。差异是当前导出多了 `additionalProperties`：

- 路径 `/api/v1/health` 的 200 JSON schema
- schema `DirectManagementBody.payload`
- schema `DistillTaskBody.payload`
- schema `ErrorData.details`
- schema `GovernanceBody.payload`
- schema `StructureCorrectionBody.sections.items`
- schema `TaskBody.payload`

本审计不改契约文件，也不把这两条失败改记为通过。

72 条跳过的原因：

| 数量 | 原因 |
|---|---|
| 65 | `explicit local disposable PostgreSQL test instance not configured` |
| 3 | `explicit live local service acceptance not enabled` |
| 1 | `explicit native MinIO container acceptance not enabled` |
| 1 | `explicit synthetic disposable container acceptance not enabled` |
| 1 | `explicit synthetic live upload acceptance not enabled` |
| 1 | `explicit synthetic private-model pipeline acceptance not enabled` |

PostgreSQL 跳过分布：`test_postgres.py` 39，`test_task_consent.py` 8，`test_identity_management.py` 6，`test_book_workbench.py` 4，`test_block_correction_workflow.py` 3，`test_book_knowledge_workflow.py` 3，`test_source_preview.py` 1，`test_structure_preview.py` 1。

安装日志另有一条非测试警告：已安装的 `minio 7.2.20` 声明需要 `urllib3`，当前环境没有该包。本轮没有安装 `object-storage` 额外依赖，默认套件未因此失败。

## 5. 本轮明确未运行

| 命令或标记 | 原因 | 记录 |
|---|---|---|
| `pytest -m postgres` | `BRAINHUB_TEST_PG_DSN` 未设置，且本机无 `psql` | 未运行 |
| `pytest -m live_services` | `BRAINHUB_TEST_LIVE_SERVICES` 未设置 | 未运行 |
| 容器上传、原生 MinIO、ClamAV、真实模型流水线 | 需要 live 开关和本机没有的 docker | 未运行 |
| 浏览器点击、登录、上传、审核 | 无本轮浏览器验收 | 未运行 |
| 备份恢复、故障注入、越权双用户演练 | 无生产或预发环境 | 未运行 |
| `ruff` | 不在 M0 必跑门禁内；安装完成后若执行，另记结果 | 默认未作为验收 |

这些未运行项保持未运行。后续 PR 若只重复本文件的前端 139 通过，仍不能宣称 M1 放行。

## 6. 测试文件与能力的对应

本地闭环证据在：

- `tests/test_parsers.py`
- `tests/test_workflow.py`
- `tests/test_validation.py`
- `tests/test_document_structure.py`
- `tests/test_source_layout.py`
- `tests/test_source_blocks.py`
- `tests/test_source_block_corrections.py`
- `tests/test_structural_chunks.py`
- `tests/test_api.py`

平台 HTTP 与服务控制流证据在 `tests/platform/test_http.py`、`tests/platform/test_service.py`、`tests/contracts/test_contracts.py`。前两个文件的模块说明写明：假服务或脚本化数据库不证明 PostgreSQL RLS。

须显式临时 PostgreSQL 的文件包括：

- `tests/platform/test_postgres.py`
- `tests/platform/test_identity_management.py`
- `tests/platform/test_book_workbench.py`
- `tests/platform/test_book_knowledge_workflow.py`
- `tests/platform/test_block_correction_workflow.py`
- `tests/platform/test_structure_preview.py`
- `tests/platform/test_task_consent.py`

实验质量测试即使在默认套件中通过，也只证明校验和夹具行为。`quality_status` 与 `production_quality` 在源码中仍是 `not-evaluated`。

## 7. 基线结论

前端 DOM 契约在本轮通过。Python 默认套件在补齐 PyYAML、FastAPI、httpx、psycopg 后为 791 通过、2 失败、72 跳过。两处失败是 OpenAPI 快照落后于当前导出，未在本审计中修复。65 条 PostgreSQL 集成测试和 7 条活服务/容器/真实模型测试未运行。浏览器和恢复演练未运行。

M0 因此建立的是代码与测试入口基线，不是生产验收基线。
