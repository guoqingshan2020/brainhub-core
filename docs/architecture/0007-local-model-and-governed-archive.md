# ADR 0007：本地模型、检疫、修订关系与受控归档

- 日期：2026-12-08
- 状态：已实现开发候选；MinIO 已完成本机实存储/IAM 验收；模型和 ClamAV 未完成实服务验收，未批准上线。
- 继承 ADR 0004 数据库权威；更新 ADR 0006 中“只有抽取、无关系/平台 MCP/Outbox”的阶段性描述。

## 一、模型蒸馏不是抽取的改名

- 新增 Ollama 本地结构化生成通道，接入实际 `/api/show`、`/api/generate`、`/api/embed` HTTP 请求。
- 默认只接受数字 loopback HTTP；用户明确授权时，允许服务器环境精确指定的数字 RFC1918/ULA origin。仍禁用代理、重定向、DNS 地址和任意 URL 路径，不支持云端模型；认证仅走环境变量和请求头。
- 名称包含 cloud 或 show 返回远程模型标记时，必须在发送任何来源正文前拒绝。还要求受支持本地 GGUF/Safetensors 元数据与 modelfile，保存其指纹，不保存服务器路径。
- 输出 schema、标题/正文长度、完成标记、用量、source_index 及 exact quote 逐项校验；任何候选证据无效则整批拒收。模型内容只能进入 review，不能发布。
- 记录模型名/指纹、Prompt 版本及 Hash、输入 Hash、token 用量。正文仅作为不可信数据，不具备工具或系统指令权限。
- 每次实际领取/调用前保守预留最多 9728 tokens；失败和崩溃不返还。预留按 lease_token 唯一，不能通过手动重试重置 attempt 来重复使用预算。
- 默认平台后端改为 local-ollama；没有模型或配置时明确失败，不自动退回摘录。extractive 只可作为显式离线开发模式，并仍标明 local-extractive-v1。
- **该阶段前 20/6 分块的限制已由 [ADR 0008](0008-whole-document-distillation-batches.md) 的全解析文档逐批调度替代。** 当前支持全部分块的候选批次处理与断点续跑，仍不是跨章节综合、完整多阶段总结或质量通过证明；真实模型质量评测及 embedding 用量治理仍待完成。

## 二、私有存储和检疫必须可失败

- S3 只接受显式本地端点（数字 loopback 或受控 Compose minio 服务名），且必须提供服务器凭据文件，不回退 AWS 公网端点或隐式凭据探测。
- 默认 AV_MODE=required。ClamAV VERSION 校验签名日期、INSTREAM 分段扫描；超时、过旧签名、FOUND、ERROR、异常/不完整回复均不允许 verified 晋级。
- 报告保存引擎、病毒库版本、日期和 clean 状态；原始扫描消息不回显。Worker 在 required 模式下拒绝未扫描来源，包括历史解析来源。
- disabled 只用于显式虚构数据开发测试，报告必须是 not_scanned，不能包装成“病毒扫描通过”。
- ClamAV 不是完整内容安全沙箱；生产仍需解析器资源隔离、恶意 PDF/DOCX 测试集和可信更新源。
- 独立本地服务与容器侧车两种 Compose 配置见运维文档；均不挂载真实 Vault。

## 三、M4：关系、中文与向量查询

- 关系固定为 source revision → target published revision，和正文一样不可变、同空间且同作者。加关系创建新 review 修订，清除核验；普通编辑/补证据/恢复复制相应关系快照。
- 中文目前支持精确子串召回，保留 PostgreSQL simple FTS；不冒充中文分词或语义算法。
- 本地 embedding 可重建索引按模型名、模型指纹、正文 Hash 和维度隔离。模型改变后旧向量不参与新查询。
- 向量查询在数据库内用精确余弦计算；只连接用户当前可访问且 active 的 published 指针。撤权/归档即时过滤，不依赖缓存删除保证 ACL。
- 每次构建最多 20 个未索引修订，可重复调用推进；不是 HNSW/pgvector 大规模近似索引。
- 平台 MCP 为只读 stdio，只提供 search_published/read_published_card，经本机 API 每次重新鉴权，不直接读取 DB/Vault。不得将它自动连接到会把返回内容上传互联网的模型客户端。

## 四、M5：审核流程

实际运行状态：pending → in_review → approved / returned / rejected；可撤回，批准版本可被后继批准版本 superseded。

- submit 事务内执行发布/证据检查后进入 pending，不制造异步 auto-check 成功占位。与原设计 pending_auto_check/pending_review 的映射在此明确记录。
- claim/renew 为 30 分钟领取；release 由领取人或过期后的其他审核人执行。已有领取不能被其他审核人批准或拒绝。
- 兼容旧 API 对 pending 的直接批准，但它仍在同一锁事务内绑定审核人，不允许自审。
- returned/rejected 不改写原快照，用户用当前已发布卡片提交独立 successor。替代链不允许跨卡片/作者/空间，批准新版本与旧版本撤销在一个事务完成。
- 审核事件追加不可变，退回必须填写意见。所有者可读本申请的意见，不获得他人申请访问权。
- 审核队列、共享库和个人申请使用 UUID keyset 分页。完整历史可查但单次上限仍为 200，长期审计归档/检索另行治理。

## 五、M6：元数据治理与配额

- 账号状态、角色集合、空间配额通过双管理员请求/审批执行。禁止申请人自批、禁止借目标账号自批，审批重新检查申请者仍 active/admin。
- 单事务撤销受影响账号全部会话；账号/角色变更不能让已签发令牌继续生效。审批过期或版本冲突不应用。
- 管理员没有私人正文访问入口；不做支持人员冒用、不做隐式超级用户查询。
- 配额在 DB 锁内检查：书籍、逻辑文件字节与上传预留、活动任务及蒸馏每日 token 预算；任务 retry 同样受活动配额约束。上传副本/暂存/历史对象的物理占用仍需清理与磁盘治理，当前不是文件系统硬配额。
- 运行健康返回队列年龄、过期租约、失败数、未扫描对象、预算预留、待审批量和告警代码，不包含正文/密钥/对象键。
- 账号邀请/自助密码恢复、SSO/MFA、受控正文访问审批、完整安全审计、外部监控告警投递和备份 SLA 尚未实现。当前双人审批仅覆盖元数据治理，不等于正式受控正文访问。

## 六、M7：归档与 ZIP 导入

- 发布指针变更事务内追加 archive_jobs，不依赖网络；现有已发布数据迁移时回填待归档事件。
- 独立 brainhub_archive_worker NOLOGIN 组与 LOGIN 账号；禁止 owner/app/auth/task_worker 混合角色。仅能读归档快照、更新任务租约和结果，不直接读取其他私人表。
- 单写入由数据库 advisory lock + OS 文件锁共同保证。领取使用 SKIP LOCKED，过期重新领取、token fencing、尝试上限与新事务退避重试。
- 生成前及提交前重新核验作者/空间/成员/角色/卡片当前 published 指针。按 workspace→card 的固定顺序持有共享 ACL 行锁至本地提交，阻止提交期间的撤权竞态。
- 仅接受独立专用 repo，拒绝 Vault 树、陌生 checkout、remote、hooks/attributes 与路径跳转。生成 UUID 固定路径、固定 ZIP 元数据；重放不生成重复空 commit，旧版本不能覆盖新指针。
- 没有任何 fetch/pull/push/远程同步代码；恢复和归档缺口为显式元数据查询。已本地归档的历史不能通过撤权从 Git 历史远程抹除，保留/加密/销毁策略需要治理。
- ZIP 限定 card.md 与 manifest.json 两个成员，禁止重复/越界路径、符号链接和加密，限制压缩输入和真实解压读取大小，复算内容 Hash。
- 预检记录 15 分钟有效的 preview_id，绑定 actor/workspace/book/target/version/ZIP Hash。确认不能切换目标或重复消费；修改目标版本、文件或 ACL 均会冲突。
- 替换会创建新 review 修订，不继承旧证据与核验，不更改 published 指针。幂等结果与预检消费在同一事务。

## 七、迁移与边界

### 扫描凭证的原子写入补充（2026-12-08）

真实上传集成验收发现：原实现 INSERT 文件后 UPDATE scan_report，但 book_files 对 app 没有 UPDATE 的 RLS 策略。列级 GRANT 不绕过 RLS，UPDATE 静默影响零行，导致响应显示已扫描而 Worker 读到默认 not_scanned。

修正为 INSERT book_files 时同时写入 scan_report，扫描凭证、文件元数据、上传 verified 状态和审计仍在同一事务内。不扩大 RLS/GRANT，不修改历史迁移，不把业务账号升级为 owner。不自动将历史 not_scanned 改成 clean；历史文件必须重新接受可信扫描及显式处置，现有 Worker 门禁保持不变。

新增两层验收：受控协议的真实临时 PostgreSQL 回归，以及真实 ClamAV + 受限 MinIO + 临时 PostgreSQL 的 HTTP 集成测试。后者证明扫描凭证落库、Worker 解析、跨用户拒绝、EICAR/不可达拒绝与对象清理；不是生产数据迁移、容器网络或恶意样本检测率验收。

- 新增 0010–0015，旧迁移不改写。app 的强制 RLS 预检扩至 29 张表，并拒绝混入任务/归档 Worker 权限。
- 只在随机临时库及虚构文件中验证，不自动迁移实际开发库或实际 Vault。
- 服务镜像和模型下载失败、实服务未验收，都不能用离线协议测试代替“部署成功”。

## 八、本机部署补充（2026-12-08）

- 用户指定原生 MinIO 二进制，采用专用隐藏进程、独立数据目录、ACL 保护凭据、回环绑定；不复用参考项目的数据和身份。
- 独立应用 IAM 只允许指定私有 Bucket 的必要 S3 操作；匿名、跨 Bucket 和管理 API 拒绝已实测。具体上线/回滚边界见运维手册；当前没有将现有业务切换到 S3。
- 用户授权内网 Ollama，不等于授权任意远程模型；原生 API、GGUF/非远程检查与证据约束不变。生成请求可以显式关闭思考，仍受原有 token/输出预算限制。
- WSL 私仓 scanner 仅准备专用容器模板；镜像未定位，不伪造“可信扫描完成”。
