# V3.0 HTTP 契约与领域事件

- `openapi-v3-contract.yaml` 由实际平台工厂的路由和模型生成，包含健康检查、登录/当前用户/退出及个人空间列表/详情/改名。
- 默认应用仍仅健康检查；平台必须显式启用。该契约不表示 PostgreSQL/RLS 实测通过，更不表示已发布 V3.0 软件。
- 运行 `python scripts/export_platform_contract.py` 更新；测试比较 paths/components 防止漂移，不连接数据库和网络。
- JSON 使用 snake_case，时间使用 RFC 3339，列表 limit 默认 20、最多 100，UUID 游标。重要写入要求强 If-Match 和 Idempotency-Key。
- API 错误统一 error.code/message/details/request_id；校验不回显密码、输入或底层异常。
- OpenAPI 路径已含 /api/v1，不再设置重复服务器前缀。原型角色切换和前端路由不能替代服务端授权。
- Workspace 领域事件 Schema：`src/brainhub/schemas/workspace-event.schema.json`；本轮只持久化 Outbox，投递 Worker 待实现。
- 详细边界与测试见 [平台说明](../operations/platform-foundation.md)。
