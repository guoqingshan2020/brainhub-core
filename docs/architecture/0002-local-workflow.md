# ADR 0002：先交付离线人工审核闭环

日期：2026-12-07；状态：采用。

1. 不因未配置模型而伪造自动蒸馏。propose 接收人工或明确授权产生的 JSON 候选，只做结构与证据校验；四级模型蒸馏列为后续批次。
2. 显式人工 source-import 视为来源登记，直接进入 02_Sources/Documents；AI 采集/来源审核的 Inbox 流程另行实施。所有来源先统一 document 类型，书籍等人工补充元数据，不自动猜作者或版本。
3. 原始快照放 Vault 外的 data-dir/originals，不随 Git 自动上传；来源 Markdown 是元数据权威，原始资产需单独备份。parsed 由 Hash 与解析器版本约束，可重建但不得静默改变证据版本。
4. 编号在 Vault 写锁内分配，持久高水位保存在可跟踪的系统配置中，避免删除后重用。新资产用 fsync + 原子硬链接无覆盖发布，已有文件用同目录临时文件 + os.replace；要求支持硬链接的本地文件系统。
5. 审核 verify 要求人工声明证据忠实度核验；publish 要求原始及解析 Hash 完整、引用精确、卡片核验指纹不变。程序不声称能自动判断论证真实性。
6. SQLite 首期只实现 files / knowledge_cards / cards_fts / index_meta。chunks 保存在派生 JSON；relations / usage_events 随对应业务实施，不先建空表冒充功能。
7. 中文基线采用 trigram；1–2 字符检索采用参数化子串。检索始终 published 硬过滤并对照实时权威文件 Hash，旧索引无法泄漏退役或修改后的内容。向量、RRF、关系扩展与自然语言问答尚未实现。
8. CLI 的明确命令是本地写入授权；review 额外要求 --confirm。REST 仍只暴露健康检查；不在缺乏鉴权时开放业务写接口。
