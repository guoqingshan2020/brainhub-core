# V3 本地验证、部署和恢复边界

> 新增模型/MinIO/ClamAV、MCP 和归档 Worker 的配置见 [继续部署手册](local-model-minio-clamav.md)。新默认值为 local-ollama / AV required；本文历史的结构检查与 staging 限制以 ADR 0007 更新。

## 本地质量门禁

不安装依赖、不出站、不推送：

```powershell
powershell -File scripts/check-local.ps1
```

前端无需 npm 下载：

```powershell
node web/server.mjs
node --test web/tests/events.test.mjs
node web/build.mjs
```

普通 pytest 的 PostgreSQL 跳过不代表真实验收完成。

## 真实 PostgreSQL 集成测试

测试只接受 localhost 及 `brainhub_test_*` 控制数据库，随后创建随机数据库和随机登录角色，结束后清理这些生成资源。不要把实际业务数据库连接填入测试变量。

- `BRAINHUB_TEST_PG_DSN`：本机可销毁的测试控制库管理员连接，在本地安全配置，不提交、不打印。
- 运行 `python -m pytest tests/platform/test_postgres.py -q`。
- 恢复演练另需 `BRAINHUB_TEST_WSL_DISTRO` 与 `BRAINHUB_TEST_PG_CONTAINER`；它们应指向该本地测试 PostgreSQL 容器。
- 恢复用例在容器内调用真正 `pg_dump --format=custom`、`pg_restore`，生成单独恢复库；只复制临时对象目录并核对 Hash、正式指针、证据、撤回状态和恢复后的隔离。不会恢复到实际知识库。

## Worker 权限

新迁移 0005 需要具备角色初始化权限的受信迁移身份，用于建立 NOLOGIN `brainhub_task_worker` 权限组。独立 Worker LOGIN 账号必须仅继承该组，不能继承 owner/app/auth，不能是超级用户、BYPASSRLS、CREATEDB、CREATEROLE。

登录角色与密码由本地管理员通过受控工具创建。不要将密码写入 SQL 文件、命令行历史、Git 或日志。`BRAINHUB_WORKER_DSN` 仅配置到 Worker，不能使用迁移 DSN 替代。

旧 0004 迁移因角色不存在而跳过不代表 Worker 已配置；不要修改已应用 SQL 的 checksum。

## 对象存储

- 默认本地：API 与 Worker 共用 `/objects` 私有 volume，容器 UID 1000 拥有目录。若已有卷不是该 UID，先备份并由管理员对明确的卷进行初始化；不要给实际 Vault 递归改权。
- 新镜像安装 `platform,parsers`，现有 API 容器不会自动升级。
- S3：显式安装 `object-storage` extra，配置 `BRAINHUB_STORAGE_BACKEND=s3`、本地端点 `BRAINHUB_S3_ENDPOINT`、私有 Bucket `BRAINHUB_S3_BUCKET`，凭据仅由服务器环境或 SDK provider 提供。此后端必须实存储验收后才能启用。
- 默认上传经 API 代理，客户端不会获得私有对象 Key 或无认证 URL。不启用公开 Bucket、不自动放宽策略。
- 当前 passed 是文档结构检查，不是病毒扫描；生产必须补足可信检疫。

## 上线或本地升级前

1. 停止写入口并确认备份窗口。
2. 备份数据库、对象、版本化配置和已有归档 manifest；核对 Hash。
3. 使用显式迁移入口执行增量迁移；迁移不是 API 启动副作用。
4. 核对 RLS、证据/修订关联、shared 撤回和 Worker 受限权限。
5. 构建匹配镜像并启动 API/Worker，再打开本地前端联调。
6. 若失败，关闭入口，按匹配版本恢复 DB+对象；不能仅回退代码或删除所谓缓存。

## Markdown 归档 staging

`scripts/stage_local_archive.py` 只把授权的已发布 revision 写到显式指定的本地独立目录，需 `--confirm`。短期访问令牌通过本地环境变量 `BRAINHUB_ARCHIVE_TOKEN` 提供，不放命令行。它不执行 Git commit/push、不触碰实际 Vault，也不替代尚未完成的 Outbox 单写入归档器。

## 仍未完成的运维验收

正式 SLO、容量压测、持续监控/告警、灾备异地目的地、生产账号治理、审批制度、完整 DB/MU 验收矩阵和灰度签署。不要因临时库恢复通过就宣称生产灾备就绪。

## 本轮验证结果（2026-12-08）

- 普通回归 132 passed / 23 skipped；显式临时 PostgreSQL 集成另跑 23 passed。
- Node 协议测试 2 passed；静态构建、JS 语法、Ruff、compileall、diff 检查通过。
- 集成测试覆盖真实解析/抽取、隔离、不可变修订/证据、共享撤回、并发领取、取消/过期 fencing、失败重试及临时 dump/restore。
- 详细记录和剩余缺口见 [1–16 交付矩阵](../development/v3.0-delivery-status.md)。这些结果不是生产上线批准。
