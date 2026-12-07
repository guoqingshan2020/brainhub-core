# 实施验收记录：0.2.0 本地闭环

日期：2026-12-07。

## 交付

- 四种格式本地导入（Markdown/TXT/PDF/DOCX）、来源登记、SHA256 与外置不可变快照。
- 有限资源/30 秒超时解析、章节/段落/PDF 物理页码、版本化 Chunk 和缓存校验。
- 候选 JSON Schema、精确短证据校验、指纹幂等 Inbox 写入。
- verify / publish 两步人工审核、核验后变更拦截、退回/拒绝/争议/退役/归档。
- Vault 写锁、原子无覆盖文件发布、持久 ID 高水位、脱敏审计。
- SQLite 增量/重建、重命名/删除、中文 trigram/短词、Trigger 召回、published 硬过滤及过时索引隔离。
- CLI 可执行入口、操作手册、分批计划及架构决策。

## 自动验证

- .venv/Scripts/python.exe -m pytest -q：**65 passed**。
- python -m ruff check src tests：通过。
- python -m ruff format --check src tests：通过。
- 离线 wheel 构建：brainhub_core-0.2.0-py3-none-any.whl 成功，运行包包含七份 Schema。
- 原始方案文件字节级对比不变；Core 与 Vault 同名 Schema 一致。
- 覆盖完整本地闭环、四种格式、PDF 加密/空白、Office DTD/展开限制、解析超时、引用不存在/超长、原始及缓存篡改、幂等、未审核发布、核验后修改、原子无覆盖、写锁/路径隔离、重复 YAML 字段、归档 ID、失败回滚、重命名/删除、短中文词和 Trigger、SQL/FTS 特殊字符、失效索引、API 无业务写路由、日志脱敏。

## 正式目录检查

- 对实际 brainhub-vault 执行 doctor / validate / index-sync / search 均成功。
- Vault 仍为 0 个真实知识资产，无测试来源或测试卡；仅新建本地派生空索引与脱敏操作审计。
- Vault 的候选 Schema/示例和使用规范已同步。
- .venv 内安装解析依赖并离线 editable 安装 Core；没有修改系统全局包。

## 可复现环境快照（不是完整生产锁文件）

- Python 3.11.7；SQLite 3.43.1。
- PyMuPDF 1.28.2；python-docx 1.2.0。
- PyYAML 6.0.3；jsonschema 4.26.0；pytest 8.3.5。
- FastAPI 0.141.1；uvicorn 0.34.0（API 仍仅健康检查）。

## 未完成及边界

- 没有配置或调用本地/云端模型；没有实现四级 AI 蒸馏、向量/RRF、自然语言问答、MCP、Worker 或 Web 审核端。
- 没有创建真实卡或代替用户做事实审核；阶段 0 的 10–20 张真实卡仍待合法素材和人工校准。
- 没有做生产安全认证、完整依赖锁定/许可法律评估或 Docker 运行验证。
- 不自动提交、推送或上传项目与知识资料；只下载通用依赖包并在本地构建/测试。

后续批次见 implementation-plan.md；本轮不将阶段 1/2 整体标记完成。
