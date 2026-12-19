# 平台身份与 Workspace 初版运行、迁移和测试

日期：2026-12-07。状态：开发实现，真实 PostgreSQL 联调待验收，不是生产部署手册。

## 1. 默认行为保持不变

- 本地 CLI 和实际 Vault 不变；SQLite 仍只服务个人版派生检索。
- `brainhub.api.app:app` 只提供 `/health` 与 `/api/v1/health`。
- `.env` 不自动读取；平台启用、迁移和创建账号均须显式操作。
- 本轮没有建立前端、共享库、知识正文迁移或自动蒸馏。

## 2. 依赖及数据库准备

按组织批准方式安装 `.[platform,dev]`，并准备受控 PostgreSQL。开发验收目标为 PostgreSQL 17；具体维护版本、驱动锁定、许可证和漏洞审查须实施环境另外确认。本轮没有下载或安装数据库服务。

平台需要三个连接配置，仅通过本机安全环境或 Secret 系统提供，不写进 Git、不打印、不传给浏览器：

| 环境变量 | 使用者 | 权限 |
| --- | --- | --- |
| BRAINHUB_MIGRATION_DSN | 显式管理员工具 | 受控 DDL/角色创建/离线账号创建；不用于 API |
| BRAINHUB_PLATFORM_DSN | 业务服务连接 | 只继承 brainhub_app，不继承 auth/owner，不可 superuser/BYPASSRLS/CREATEROLE/CREATEDB |
| BRAINHUB_AUTH_DSN | 认证服务连接 | 只继承 brainhub_auth，不继承 app/owner，同样禁止提升权限 |

迁移创建 brainhub_owner、brainhub_app、brainhub_auth 三个 NOLOGIN 组。由管理员另行创建两个独立的受限 LOGIN 角色并授予相应组；API 不代办登录角色和密码。平台启动后每次连接检查当前权限角色及强制 RLS 状态，错误配置返回脱敏 503，不回退成管理员模式。业务查询仍显式限制当前主体、角色、活跃成员和活跃空间，RLS 为额外防线。

认证角色能读凭据、更新失败计数、创建/撤销会话并追加认证审计；业务角色不能读取这些表。业务角色只拥有本人空间读取、有限列更新、审计/Outbox/幂等追加。NOLOGIN owner 的固定安全函数负责把会话摘要映射为实时主体与授权。

## 3. 显式迁移与账号引导

仅对已批准目标操作；先安全配置本机迁移环境，再执行：

```powershell
python -m brainhub.platform.admin migrate --confirm
python -m brainhub.platform.admin provision-user --login <内部登录标识> --roles user --confirm
```

密码交互输入两次，不通过命令行参数/文件传递，也不打印账号详情。用户名只允许 3–64 位小写字母、数字、下划线、点和连字符；本轮不将邮箱或真实姓名作为必要登录标识。

迁移使用事务锁和脚本校验和：首次创建专用 brainhub Schema；重复执行校验历史后无变更；同名陌生 Schema、旧角色危险属性、已应用脚本被修改均拒绝。无自动 down/drop，也不会在 API 启动时迁移。只有管理员工具拥有 DDL，禁止把其连接提供给 API。

受控部署时还需审查实际 LOGIN 角色的继承、现有数据库权限、public schema 权限、网络隔离、TLS 与凭据轮换；本文角色组不是完整的集群加固清单。

## 4. 显式启用 API

在本机注入两个受限连接后：

```powershell
python -m uvicorn brainhub.api.app:create_platform_app --factory --host 127.0.0.1 --port 8000
```

禁止使用迁移/超级用户连接“先跑起来”。没有配置时工厂失败，不读取 Vault 代替数据库，不生成演示用户。

| 方法 | 路径 | 规则 |
| --- | --- | --- |
| POST | /api/v1/auth/login | 内部用户名 + 密码；服务端返回一次原始会话 token，数据库只存摘要 |
| GET | /api/v1/auth/me | 认证主体、实时角色和可见空间 ID，不含凭据或身份个人资料 |
| POST | /api/v1/auth/logout | 幂等撤销当前摘要对应会话 |
| GET | /api/v1/workspaces | 当前可见空间；limit 默认 20，上限 100；UUID 游标 |
| GET | /api/v1/workspaces/{id} | 不存在/不可见同为 404；返回当前强 ETag |
| PATCH | /api/v1/workspaces/{id} | 仅本人空间 name；其他字段拒绝；版本/幂等/审计/Outbox 同事务 |

Bearer 只从 Authorization 读取，不从 Query/Cookie/角色头读取。前端后续需单独确定安全的会话保存方式；本轮不提供自动长期保存 token 的页面。登录还限制每进程两个并发校验任务，防止短时 scrypt 内存/CPU 洪峰；该限制不替代多实例统一限流。平台 API 响应 no-store，请求 ID 受字符/长度限制，校验错误不回显密码、输入、数据库异常或 SQL。

改名请求要求 `If-Match: "1"` 这种强版本标签和 1–128 位安全字符的 `Idempotency-Key`。缺少前置条件为 428；版本冲突/幂等键内容冲突为 409。幂等摘要包含操作、规范化名称及期望版本；相同请求重放返回原结果，但必须先复验当前角色和资源权限。审计和事件不保存空间名称原文。

## 5. 迁移/导出与文档合同

`docs/api/openapi-v3-contract.yaml` 从实际平台路由生成：

```powershell
python scripts/export_platform_contract.py
```

生成器不连接数据库、不请求网络；差异测试比较路径和 Schema。该文件路径已含 `/api/v1`，不要再给客户端叠加同一前缀。OpenAPI 描述实现候选，不表示数据库联调通过。

Workspace 事件 Schema 是 `workspace-event.schema.json`，只包含事件和资源版本元数据，不保存用户名、空间名称或正文。本轮 Outbox 仅持久化，尚无投递 Worker/重试/死信处理，不应标记 M7 归档完成。

## 6. 测试与安全限制

常规测试只用纯内存替身/虚构数据，不访问数据库：

```powershell
python -m pytest -q
python -m ruff check src tests scripts
```

真实 PostgreSQL 测试必须显式设置 `BRAINHUB_TEST_PG_DSN`，仅允许 localhost/127.0.0.1/::1 和 brainhub_test_ 前缀的控制数据库，不接受 service/hostaddr 间接目标。控制库必须位于**可销毁的本机隔离实例**，不是在真实业务集群随意建一个测试库。

真实用例为每个测试创建随机命名的数据库和两个随机 LOGIN 角色，写入虚构账号，结束时只删除本次生成数据库及其登录角色；固定 NOLOGIN 权限组可留在测试实例。控制连接需要创建数据库/角色的管理权限。未设置变量时用例明确跳过，不尝试发现系统已有凭据，不将 SQLite 当作 RLS 的替代。

覆盖：双账号直接 SQL/RLS、无上下文拒绝、同连接跨事务清理、管理员不越权、停用/到期/撤销、成员移除、角色收回、幂等/乐观锁、并发写、审计失败事务回滚、失败登录计数提交、暂停空间阻断幂等重放，以及 RLS 被关闭时拒绝服务而非回退全库读取。

## 7. 上线前仍必须完成

- 真实 PostgreSQL 上执行所有集成用例并复核迁移和最小权限；池化连接后需重新验收。
- 冻结生产登录/SSO/MFA、密码找回和账号停用管理流程。
- 入口 HTTPS、可信代理配置、分布式限流和请求大小/超时限制；API 内置 16 KiB JSON 限制不替代反向代理预算。
- 会话/幂等记录清理、认证和审计保留政策、备份恢复、监控告警、依赖锁定和安全审查。
- 迁移后再建设卡片正文修订与证据存储，不启用文件/数据库双写。

未完成这些门槛，不允许公开部署、不迁移实际 Vault，不把管理角色等同私人读取许可。
