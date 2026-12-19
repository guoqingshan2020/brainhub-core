# BrainHub WSL2 + Docker Compose 本地部署说明

本文件仅描述 BrainHub Core 的本地开发/联调部署，不部署或修改其他项目。

## 1. 运行边界

- 目标环境：Windows + WSL2 + Docker Engine/ Docker Desktop WSL 集成。
- PostgreSQL 是目标多人平台的在线权威数据库；本地 0.2.0 Vault 工作流不自动迁移。
- `docker compose` 不会自动执行数据库迁移；迁移必须由操作者显式运行。
- API 不使用迁移连接，也不使用 PostgreSQL 超级用户连接。
- 默认只绑定 `127.0.0.1`，不对局域网开放。
- `.env`、DSN、密码、实际 Vault 内容不得提交到 Git。

## 2. 目录映射

Windows：

```text
D:\GitData\brainhub-core
```

WSL：

```text
/mnt/d/GitData/brainhub-core
```

进入环境：

```powershell
wsl.exe -d DevHub-Ubuntu
```

```bash
cd /mnt/d/GitData/brainhub-core
```

## 3. 准备本地变量

```bash
cp .env.example .env
chmod 600 .env
```

`.env` 只允许填写本地、可销毁实例的配置。至少准备：

```dotenv
BRAINHUB_POSTGRES_IMAGE=<已审批的 PostgreSQL digest 镜像>
BRAINHUB_PYTHON_BASE_IMAGE=<已审批的 Python 3.11 digest 镜像>
BRAINHUB_CONTAINER_PLATFORM=linux/amd64
BRAINHUB_POSTGRES_PASSWORD=<随机本地密码>
BRAINHUB_POSTGRES_DB=brainhub_dev
BRAINHUB_POSTGRES_USER=brainhub_admin
BRAINHUB_POSTGRES_PORT=55432
```

平台 API 还需要两个受限连接：

```dotenv
BRAINHUB_PLATFORM_DSN=postgresql://<app-login>:<password>@postgres:5432/brainhub_dev
BRAINHUB_AUTH_DSN=postgresql://<auth-login>:<password>@postgres:5432/brainhub_dev
```

这两个账号必须分别继承 `brainhub_app` 和 `brainhub_auth`，不能是超级用户、`brainhub_owner`、迁移账号或 `BYPASSRLS` 账号。当前迁移工具不会自动创建 LOGIN 账号；账号创建必须由受控管理流程完成。

## 4. 显式迁移流程

先验证 Compose：

```bash
docker compose -f deploy/compose.yaml config
```

启动本地 PostgreSQL：

```bash
docker compose -f deploy/compose.yaml up -d postgres
```

执行一次迁移：

```bash
docker compose -f deploy/compose.yaml --profile migration run --rm migrate
```

迁移成功后才可使用平台 API profile：

```bash
docker compose -f deploy/compose.yaml --profile platform up -d api
```

当前 API profile 只适用于已准备好两个受限 DSN 的环境；没有 DSN 时不要用占位连接或超级用户回退。

## 5. 检查与停止

```bash
docker compose -f deploy/compose.yaml ps
curl http://127.0.0.1:8000/health
```

停止容器但保留数据库：

```bash
docker compose -f deploy/compose.yaml down
```

删除本地数据库卷前必须确认数据可销毁：

```bash
docker compose -f deploy/compose.yaml down -v
```

## 6. 当前未覆盖能力

- 没有自动创建真实用户或密码。
- 没有迁移实际 Vault。
- 没有对象存储、解析 Worker、蒸馏 Worker、前端和生产反向代理。
- 没有把 Markdown/Git 作为在线权威。
- 真实 PostgreSQL/RLS 联调仍必须使用专门的本地测试实例验证，Compose 能启动不等于隔离验收通过。


## 7. 2026-12-08 ????

?????????????

```text
PostgreSQL 16?healthy
0001/0002 migration???
?? PostgreSQL ?????11 passed
?? API ??? Workspace ?????
```

?? API ? DSN ????????? LOGIN ??????????????????????? API ???
