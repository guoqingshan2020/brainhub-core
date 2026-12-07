# ADR 0001：V2.0 阶段 0 初始化

日期：2026-12-07；状态：采用。

1. 两个独立 Git 仓库；Core 不包含 Vault 正文、素材或索引。Vault 暂不配置远程，不假定远端仓库已创建。
2. Python 3.11+ src 布局的模块化单体，首期只提供离线校验 CLI 和可选健康接口。
3. Markdown 为权威，SQLite FTS5 为未来可重建派生层；不提前引入 PostgreSQL、Neo4j、Redis 或多 Agent。
4. 设计第 6 章有 K10 Insight，但第 5 章目录遗漏 Insights，补充 03_Knowledge/Insights。
5. Prompt 从设计附录提取；Schema 是本次可执行的初始约束，需要真实资料试运行校准。JSON Schema 权威版本在 Core，Vault 带同版本副本供离线使用。
6. 模板使用 {{占位符}}，不能直接作为知识资产。CLI 跳过 00_System 等管理目录；空库合法，显示 0 张卡而非虚构内容。
7. 向量、关系扩展、外部模型均默认关闭；启用前验证隐私、平台和质量。YAML 目前是配置契约，未接入尚未实现的服务。
8. 不生成个人姓名、账户或连接信息；不自动提交或推送。
