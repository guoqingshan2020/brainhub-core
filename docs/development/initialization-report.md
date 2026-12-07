# 初始化验证记录

日期：2026-12-07。

## 本地操作

- Core 保留原有 origin，未提交或推送。
- Vault 在相邻 brainhub-vault 初始化独立 Git main，未设置远程、未提交。
- 原始方案字节级 SHA256 对比一致；Core/Vault 六份 Schema 副本逐字节一致。
- Vault 建立方案所有目录，补充 K10 对应 Insights。
- 提供 18 份模板，其中 15 份含 Frontmatter；替换占位符后的元数据均通过对应 Schema。
- 所有校验、打包均在本地完成，没有调用云模型、上传资料或查询外部站点。

## 验证结果

- python -m pytest -q：16 passed。
- python -m brainhub doctor --vault ../brainhub-vault：通过，SQLite FTS5 可用。
- python -m brainhub validate --vault ../brainhub-vault：通过，0 个真实知识资产。
- FastAPI TestClient：GET /health 返回 200；未实现的审核写入路径返回 404。
- pip wheel . --no-deps --no-build-isolation --no-index：离线构建成功。
- 文本 UTF-8 与控制字符检查通过。

## 尚未验证/尚未完成

- Docker 构建和运行未执行。
- 依赖使用兼容范围，未生成跨平台锁文件；本次使用当前机器已有依赖。
- 本机已有 Starlette/httpx 测试客户端发出兼容性弃用提示，未影响健康接口检查；后续锁定依赖时处理。
- 业务模块除只读校验外均为预留骨架，不宣称实现检索、蒸馏、MCP 或 Worker。
- 未创建真实知识卡或原始资料，仍需手工试运行与事实/引用审核。
