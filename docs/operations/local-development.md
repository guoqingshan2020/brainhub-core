# 本地开发、安全与备份

详细命令见 [本地闭环操作手册](workflow.md)。

- Core 与 Vault 分别维护 Git 历史；不自动 commit/push。
- 使用 Obsidian 打开 Vault 根目录，不依赖社区插件。
- CLI doctor / validate 为只读检查；source-import / propose / review / index-* 是显式本地操作。review 写入额外要求 --confirm。
- 用户手动登记的来源卡进入 02_Sources/Documents；候选知识只进入 01_Inbox/Cards。AI 自动采集尚未实现。
- validate 只检查 Frontmatter、ID 和正式区状态，不代替事实/引用完整性审核。verify/publish 会检查本地来源、解析 Hash 和短片段；论证忠实度仍由人负责。
- .env、私钥、连接凭据不得提交；不调用外部模型。YAML 配置目前仍是契约，不应认为修改它就改变了运行权限。
- 日志不记录原文、证据片段或审核备注明文；审计记录位于 Vault 的 .brainhub/audit.jsonl，本地索引和审计不随 Git 推送。
- Vault 外 data-dir/originals 为不可变原始资产，必须单独加密备份；解析 Chunk 和 SQLite 为派生层，可在固定解析器版本下重建。
- 当前开发环境通过 .venv --system-site-packages 复用了本机依赖，不是生产锁定环境。PDF/DOCX 解析包在 .venv 内；第三方许可需在发布/部署前审查。
- API/MCP 写入功能在鉴权、用户确认和审计实现前不得开放；REST 目前仅健康检查。容器不是业务部署。
- Git 不能是唯一备份，定期做加密异地备份和恢复演练。
- 首次提交前分别审查 git status / git diff --cached；不要未经审查自动提交真实知识或原始资料。
