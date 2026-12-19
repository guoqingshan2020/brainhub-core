# 内网模型 / Windows MinIO / WSL ClamAV 部署与验收

日期：2026-12-08。关联 ADR 0007。**区分已部署、已验收、仅准备配置，不能等同于业务平台已上线。**

> 最新状态见第 18 节：真实蒸馏与 CPU embedding 合成基线及临时库 Worker 链路通过；常驻服务未切换，真实书籍/人工质量仍未验收。早期章节保留分轮历史，不能据旧失败或旧未部署表格判断当前状态。

## 1. 初轮部署结果（历史；最新结果见第 18 节）

| 项目 | 当前结果 | 仍需处理 |
|---|---|---|
| Windows 原生 MinIO | 用户指定二进制已启动独立 BrainHub 实例；健康检查通过 | 当前是隐藏后台进程，不是 Windows 服务/开机自启；需生产备份、升级、安全审查 |
| 私有对象存储 | 建立独立私有 Bucket 和限定该 Bucket 的应用身份；凭据只在忽略且 ACL 保护的本地文件 | 没有迁移旧对象、没有切换运行中的 API/Worker |
| 真实 S3 验收 | boto3 随机临时 Bucket 读写/晋级/匿名拒绝通过；应用身份 SDK 读写/head/晋级通过；越桶读写和管理 API 拒绝通过 | 不代表生产容量/灾备通过 |
| 内网 Ollama | 首次 tags 查询确认用户提供的四个模型；完成精确 origin 授权和可选认证头配置 | 后续 TCP、version、show 持续超时；真实模型验收失败，未获得生成候选 |
| ClamAV | 独立 WSL Compose 和受控启动器就绪；保持 AV_MODE=required | 参考项目未检出 ClamAV 部署定义；已用本机现有凭据只读查询指定私仓，可见 24 个仓库但未发现对应镜像；需确认完整镜像路径/digest |
| 向量模型 | 未选定，也未下载模型 | 提供的 OCR/视觉/生成模型不自动当作 embedding 模型使用 |

### 拓扑选择与隔离边界

本轮选用 **Windows Python API/Worker + Windows MinIO + WSL PostgreSQL/ClamAV + 用户指定内网 Ollama**：

- MinIO API `127.0.0.1:19000`，控制台 `127.0.0.1:19001`；不监听所有网卡。
- 预留 ClamAV 主机入口 `127.0.0.1:13310`，容器内部 `3310`；独立项目 `brainhub-antivirus`，独立病毒库卷。
- 模型真实地址、批准 origin、凭据文件路径仅存 `.local/services/runtime.env`，不提交内部拓扑或凭据。
- PostgreSQL 仍为目标平台在线权威。此次服务部署不执行数据库迁移、权限切换或现有资料迁移。
- **现有 Docker API/Worker 容器没有被重启或重新配置。容器内的 127.0.0.1 不是 Windows 宿主机；不能直接把这份宿主配置塞入容器就宣称集成完成。** 如继续容器化应用，需另行验证网络拓扑或使用下文的受控侧车方案；不得为省事将 MinIO 绑定 0.0.0.0。
- WSL scanner 的 localhost 转发必须在实际部署后从 Windows 验收，不能只看容器 healthy。
- 没有修改参考项目、真实 Vault 或运行中的业务数据库，没有 Git push、云模型调用或远程资料同步。

### 原生 MinIO 启停与应用身份

```powershell
# 二进制路径由操作者提供。只启动独立 BrainHub 实例；端口占用时拒绝。
.\.venv\Scripts\python.exe scripts/start_native_minio.py --binary $env:BRAINHUB_MINIO_BINARY --confirm-brainhub-only
# 仅初次配置/复核应用权限时使用；需要 object-storage 和 service-admin 可选依赖。
.\.venv\Scripts\python.exe scripts/provision_native_minio.py --confirm-brainhub-only
# 先用受限应用身份执行可重复的实存储验收（只写虚构临时对象并清理）。
.\.venv\Scripts\python.exe scripts/run_with_services.py -- .\.venv\Scripts\python.exe scripts/check_minio_storage.py
# 运行明确的宿主进程，并且只加载服务项，不更改 .env 或 DSN。
.\.venv\Scripts\python.exe scripts/run_with_services.py -- .\.venv\Scripts\python.exe -m brainhub.worker --interval 1
# 停止时校验 PID、启动时间、二进制路径/hash 和数据目录，拒绝误杀其他服务。
powershell -NoProfile -File scripts/stop_native_minio.ps1
```

- 独立数据、日志、进程把手、根凭据和应用凭据位于 `.local/services/`，已被 Git 忽略；父目录限制当前 Windows 身份访问。不要把这些内容复制到日志、Issue 或对话。
- 根凭据只用于本机初始化与随机 Bucket 验收。应用 overlay 仅指向受限应用凭据；不使用根账号运行业务。
- 初始化器建立限定私有 Bucket 的读写/列举策略；验证匿名拒绝、其他临时 Bucket 读写拒绝、管理 API 拒绝。MinIO 可能返回过滤后的 Bucket 列表，不把“列举所有 Bucket 必须报错”作为错误假设。
- 服务权限是 Bucket 边界，**同一 Bucket 内多人隔离仍由 API/数据库 ACL 和受控对象 key 保证**；浏览器不得得到应用密钥或任意 key 访问权限。
- 初始化时如果发现既有自定义 Bucket policy，拒绝覆盖，要求人工审查。
- overlay 启用 S3 不等于迁移旧文件。已有来源若仍在旧 LocalStorage，禁止直接对现有业务进程加载新 overlay；需先制定对象清单/hash 校验、切换窗口和回滚方案。
- 没有注册 Windows 服务或任务计划。重启机器后需要明确启动；应在生产化时确定服务账号、ACL、恢复策略和备份。

### Ollama 的 API 与授权说明

- 用户提供的其他客户端配置使用 `/v1` 和 `openai-responses`。BrainHub 当前使用 **Ollama 原生** `/api/show`、`/api/generate`、`/api/embed`，因此本机 overlay 保存 origin 根地址，不将 `/v1` 直接拼接原生 API。
- 不声称已支持或验证 `/v1/responses`；原生 show 是本地 GGUF/Safetensors 与非远程模型检查的一部分，不能为了兼容另一个客户端跳过。
- 默认仍限数字 loopback。新增 `BRAINHUB_LOCAL_MODEL_APPROVED_ORIGIN`，仅精确批准的数字 RFC1918/ULA origin 可使用内网地址，不放开整个私网；禁用代理和重定向，拒绝 userinfo、任意路径、query、DNS 名和公网端点。
- `OLLAMA_LOCAL_API_KEY` 如由服务进程环境提供，仅发到批准目标的 Authorization 头，不进入 URL、请求正文、argv、日志或仓库。当前未发现该环境变量，不生成假密钥。
- 本机候选生成选择用户已提供的 `qwen3.5:9b`；配置 `BRAINHUB_LOCAL_MODEL_DISABLE_THINKING=1` 后请求显式 `think:false`。服务未恢复前不宣称模型能力或 schema 兼容性已通过。
- OCR/视觉/推理模型保留为后续用途，未自动下载、切换或调用。任何模型输出仍需 exact quote/schema 校验，且只生成待审候选。
- 当前用户授权内网服务为明文 HTTP；不是生产 TLS/出站网络安全验收。不得把这项定向授权用于其他远程模型服务。

### ClamAV 固定镜像启动

```powershell
# BRAINHUB_CLAMAV_IMAGE 仅在本机设置完整私仓 repository@sha256:...；
# 未设置时读取被 Git 忽略的 .local/services/clamav-image.txt。
# 镜像须由受控私仓导入 WSL Docker 缓存，认证使用本机安全机制，不粘贴密码。
.\.venv\Scripts\python.exe scripts/start_clamav.py --confirm-brainhub-only
```

启动器只执行专用 Compose 的 `up -d --pull never`；不会登录其他站点、拉取公共镜像、重配 Docker daemon 或启动其他业务。2026-12-08 用户批准的私仓镜像已单独拉取、锁定摘要并实测兼容 `/init`、`3310`、`/var/lib/clamav` 和 `clamdcheck.sh`；详情见第 10 节。资源上限不代表容量压测通过。

签名新鲜度与 clean/EICAR 必须实际通过；无镜像、无病毒库、过旧或不可达时上传失败，不切换为 disabled。

## 2. 两种拓扑，不要混用端口

### 主机 Python API/Worker + WSL 服务

使用 deploy/compose.local-services.yaml，专用项目名 brainhub-local-services：

| 服务 | 主机 loopback 端口 | 持久卷 |
|---|---:|---|
| MinIO API / 控制台 | 19000 / 19001 | minio_data |
| ClamAV | 13310 | clamav_signatures |
| Ollama | 11434 | ollama_models |

环境中的三个 IMAGE 必须是批准的 `repository@sha256:...`。镜像应先通过受控镜像源导入，脚本使用 `--pull never`，不会再次出站下载。

```powershell
# IMAGE 值通过本机安全环境提供；不要把连接/凭据粘贴到文档、日志或对话。
python scripts/prepare_local_services.py --confirm-local-services
python scripts/prepare_local_services.py --confirm-local-services --start --wsl-distro DevHub-Ubuntu
```

脚本生成独立测试用 MinIO 随机凭据文件到忽略目录 .local/services，并设置当前 Windows 账号目录 ACL。禁止提交这些文件；若本机挂载不保留 ACL，先由管理员确认访问权限，再启动。此账号只用于本地虚构数据验收，**不是生产应用凭据方案**。

### 容器 API/Worker + 侧车

组合 compose.yaml 与 compose.platform-services.yaml，启用 platform/worker/local-services profiles。

- Ollama/ClamAV 与 API 共享 network namespace；Worker 也共享该网络。API/Worker 内部使用 127.0.0.1:11434 和 127.0.0.1:3310。
- 不发布模型与扫描器端口。MinIO 服务名 minio:9000 不发布外网。
- 默认对象仍可用私有 volume。启用 s3 前，必须创建私有 Bucket，并把根测试账号换为最小权限应用账号；原生实例现有独立 IAM 初始化器；这些旧侧车模板没有自动 IAM 接入。
- 新镜像包含 object-storage extra；构建仍需批准的 Python 基础镜像和依赖源。
- 该侧车 Compose 目前仅完成静态结构校验，因镜像不可用尚未进行实际容器启动验收，不得包装为已经验证的生产配置。

## 3. 模型与扫描启用

- 平台默认 local-ollama；显式设置 BRAINHUB_LOCAL_MODEL 为经过许可/安全审查、已在受控服务加载的生成模型。
- BRAINHUB_EMBEDDING_MODEL 独立指定本地 GGUF embedding 模型。不要填云模型名，不会自动 pull 模型。
- 本地模型需 show 返回本地元数据、modelfile，且没有 remote_host/remote_model。只因服务在 localhost 并不能证明推理没有上云，代码会独立拒绝远程模型。
- BRAINHUB_AV_MODE=required 是默认安全模式。ClamAV 必须完成签名更新，VERSION 日期不能超过 7 天；签名获取失败时上传失败，不绕过。
- 未扫描的历史文件不会自动变成 clean；需要受控重检，不能手工批量伪造 scan_report。
- 生产模型进程应限制出站，并在权重/病毒库初始化后执行网络策略验收。当前没有实施生产防火墙或镜像供应链批准。

## 4. 实服务测试（仅虚构数据）

服务可用且配置正确后显式设置 BRAINHUB_TEST_LIVE_SERVICES=1，再执行：

```powershell
python -m pytest tests/platform/test_live_services.py -q
```

- 模型用虚构短段落，要求生成非纯复制的候选，并复核 exact quote 和模型指纹。
- ClamAV 必须通过 clean 文件并拒绝内存中的标准无害 EICAR 测试签名。
- MinIO 随机 Bucket 的 live test 需要在单独验收进程中指定根初始化凭据文件，最终删除该测试 Bucket/对象；不得为让测试通过而让业务使用根身份。日常受限身份复验使用上文 check_minio_storage.py，不授予创建任意 Bucket 的权限。
- 未启用时这三个测试是 skipped，不能记成 passed。无真实服务时，test_extensions 中的本地 HTTP/TCP 协议替身只证明客户端协议和安全边界。

## 5. 平台 MCP

```powershell
python -m brainhub.mcp.platform_server
```

环境：BRAINHUB_MCP_API_ORIGIN（数字本机 HTTP）、BRAINHUB_MCP_WORKSPACE、BRAINHUB_MCP_TOKEN（已有用户的短期会话，仅本机环境）。不要把访问令牌放入命令行、提交配置或对话。每次调用由 API 重新鉴权；默认没有写工具。

必须使用不会把工具结果上传互联网的获批本地客户端。本轮没有把 MCP 自动注册给任何云模型或远程客户端。

## 6. 归档 Worker

新迁移建立 brainhub_archive_worker NOLOGIN 组。管理员建立仅属于该组的独立 LOGIN；不要使用迁移或任务 Worker DSN。

```powershell
# BRAINHUB_ARCHIVE_DSN 通过本机安全环境提供；root 必须是新建专用目录，不是实际 Vault。
python -m brainhub.platform.archive_worker --root <独立本地归档目录> --confirm-local-archive
```

每次消费一个任务，返回 idle/succeeded/retrying/cancelled 等脱敏状态。独立本地 Git 不设 remote，不执行 push。归档 Worker 当前使用主机 Git；现有 API Dockerfile 不包含 Git，不能直接冒充归档容器。

生产需要补齐定时消费/进程守护、归档磁盘加密与保留、备份/恢复、Git 历史销毁及报警通知；本轮未修改实际业务库或归档库。

## 继续实施测试记录

本轮普通回归 154 passed / 37 skipped；真实临时 PostgreSQL 另跑 34 passed；前端协议测试 2 passed。三个实服务测试（模型、MinIO、ClamAV）没有运行通过，因本机服务/镜像/权重不具备。更多说明见 docs/development/v3.0-gap-closure.md。

## 7. 本轮可复核的服务验收记录

- MinIO 健康检查通过；专用实例安全停止、重启后再次健康，原应用身份持续有效。
- `tests/platform/test_live_services.py -k minio`：**1 passed / 2 deselected**，只在独立验收进程使用初始化凭据创建随机临时 Bucket，结束清理。
- `check_minio_storage.py`：受限应用身份的写入、head/hash、晋级、删除暂存、读取正式对象通过；结束清理虚构对象。
- `provision_native_minio.py`：私有策略、匿名拒绝、跨临时 Bucket 读写拒绝和管理 API 拒绝通过；未操作业务知识库。
- 模型真实候选验收失败：连接超时，未获得候选，不计入通过；ClamAV 未部署，不计可信扫描通过。
- Node：2 passed；前端静态构建、Python 编译、Ruff、Compose 隔离静态检查通过。
- 本机敏感值比对：未被忽略的文件未匹配本轮生成的凭据或实际模型内网地址；凭据和 runtime.env 均确认 Git ignore。

- 最终普通 Python 回归：**159 passed / 37 skipped / 1 warning**；跳过为 34 个需显式临时 PostgreSQL 环境的测试及 3 个 opt-in 实服务测试。MinIO 的单独 live 结果如上，模型/ClamAV 未通过，不能把 skipped 算成功。数据库用例本轮未重复执行，沿用上一阶段单独验证记录，不意味着现有业务库升级。

## 8. 全书分批版本接入注意

- 新版 Worker 依赖迁移 0016，与旧版单任务 run 结构不兼容；本轮只迁移随机临时测试库，不将旧业务进程直接重启到新代码。
- 开始一项 distill 后每次 run_once 只执行一个批次；中间成功返回 batch_committed，任务仍 queued。直到所有分块批次提交后才 succeeded。
- 默认配额下大型书籍可能在约 10 次模型预算预留后因额度失败；经配额审批或次日手动重试从断点继续，不能自动绕过额度。
- 取消/失败仍保留已提交的待审候选和覆盖率；没有把局部草稿清掉，也不会自动发布。
- 模型 show 本轮曾恢复并返回 Safetensors 格式，已纳入兼容；生成仍不稳定，因此此前“真实模型未通过”的结论保持不变。
- 具体运行/迁移/回滚边界见 [ADR 0008](../architecture/0008-whole-document-distillation-batches.md)。

- 续轮检查曾发现原生 MinIO 后台 PID 已退出、端口无监听；在不改数据/凭据的情况下重启独立实例，健康及受限应用 SDK 验收恢复通过。原因尚未诊断，未宣称服务持续可用；进程退出不是数据损坏证明。运行方式仍需服务守护，不应依赖交互会话长期承载业务。
- 全书分批续轮自动化：175 普通 Python 用例通过；37 个真实临时 PostgreSQL 用例另行全部通过。以上不代表可信扫描、真实模型质量或现有业务升级已完成。

## 9. 模型脱敏诊断与虚构样本检查

模型链路不再将所有异常合并为同一错误。HTTP 错误正文不读取，不输出服务地址、认证头、模型候选或源文本。

- `LOCAL_MODEL_TIMEOUT`、`LOCAL_MODEL_CONNECTION_FAILED`、`LOCAL_MODEL_BUSY`（429）、`LOCAL_MODEL_SERVER_ERROR`（5xx）允许按既有任务次数限制重试。
- `LOCAL_MODEL_AUTH_REQUIRED`（401）、`LOCAL_MODEL_ACCESS_DENIED`（403）、`LOCAL_MODEL_OR_API_NOT_FOUND`（404）、`LOCAL_MODEL_REQUEST_REJECTED`（400）直接结束当前尝试为永久失败，需修复配置后显式重试。
- 非对象/非 JSON 响应归为 `LOCAL_MODEL_UNAVAILABLE_OR_INVALID`，仍有限重试；超限响应、证据校验失败不自动重试。重试仍消耗既有预算，不能绕过配额。
- 同一客户端的 show 与 generate/embed 共享单调时钟预算；Worker 使用 `min(55, max(1, lease_seconds - 10))` 秒，尽量给提交留余量。socket timeout 不是严格的整段传输墙钟看门狗；慢速持续响应可能迟于预算返回，但返回后会被拒绝，租约检查仍是最终提交保护。

仅在授权的本地/内网模型配置上执行以下命令：

```powershell
.\.venv\Scripts\python.exe scripts/run_with_services.py -- .\.venv\Scripts\python.exe scripts/check_local_model.py --confirm-synthetic-model-calls
```

脚本只使用内置中英文虚构样本；失败立即停止，输出白名单错误码和耗时，不打印候选。成功只证明协议、引用子串、非直接照抄及模型身份一致，`semantic_quality=not-evaluated`，不能代替人工质量验收或全书验收。

2026-12-08 本轮实测：首个虚构样本约 21 秒后返回 `LOCAL_MODEL_TIMEOUT`，未获得候选，不把真实模型算作通过。MinIO 受限应用 SDK 写入/head/hash/晋级/清理复验通过；先前进程退出原因尚无证据，仍未配置持续守护。ClamAV 按用户要求等待镜像，不放宽检疫条件。

## 10. ClamAV 实部署记录（2026-12-08，取代此前待镜像结论）

- 用户批准版本 `1.5.5-security-r1`；实际 RepoDigest 为 `sha256:ce34c8f4e079ffb978e3822cd486c04ad969b77b2524b8533dc5ddee9498f02f`。具体私仓路径只保存在被忽略的本机镜像文件，不写入公共模板。
- 通过本机已有安全环境凭据和临时 Docker config 登录指定私仓，仅拉取该镜像；临时认证目录已删除，未改原 Docker 登录、daemon 或其他项目。启动器仍只使用缓存摘要，不自动拉取。
- WSL 独立项目 `brainhub-antivirus`，容器 `brainhub-antivirus-clamav-1`；仅发布主机 `127.0.0.1:13310` 到容器 3310，签名存于独立命名卷。配置 `restart: unless-stopped`，依赖 WSL/Docker 正常运行，不意味着 Windows 重启后 WSL 自动启动。
- 首次加载镜像附带库 28196（2026-11-29），超 7 天，应用按预期拒绝。FreshClam 下载并验证更新到 28205（2026-12-08 06:27 UTC）；对 clamd 发 RELOAD 后确认 VERSION 已更新，再执行 clean/EICAR。没有调宽日期阈值或禁用扫描。
- FreshClam 当前使用镜像默认病毒库更新网络路径；未配置企业离线签名镜像，未上传业务文件。生产若限制外网须提前导入可信签名或配置受控更新源，否则过期后 fail closed。
- 真实服务测试 `tests/platform/test_live_services.py -k clamav`：**1 passed / 2 deselected**。只发送内存中虚构干净文本和 EICAR 标准测试串，不使用真实恶意文件或真实书籍。该测试不是复杂恶意样本检测率评测。
- Docker healthcheck 只证明 PING/PONG，不能替代应用的病毒库日期检查；上传仍须 VERSION 新鲜度与 INSTREAM clean 均通过。更新/重新加载期间暂时不可用或旧库将拒绝上传，不能切换 disabled。
- 本次并发重载曾观察约 1.93 GiB / 2 GiB 内存占用，不能作为生产并发容量保证；需监控内存、更新失败、病毒库年龄和重启次数，结合负载调整资源/重载策略。
- Windows 服务 overlay 已为 required / loopback / 13310，无需修改业务配置。容器化 API 不得复制该主机 loopback 配置；容器扫描拓扑仍需按前文单独集成验收，本轮未重启或切换现有 API。
- 独立扫描容器重启后，再通过本机服务 overlay 运行同一 clean/EICAR 用例仍通过，容器 running/healthy、OOM=false；不表示已完成主机重启恢复演练。

复验命令（只测试 ClamAV，不调用模型、不使用 MinIO 根身份）：

```powershell
$env:BRAINHUB_TEST_LIVE_SERVICES = '1'
try {
    .\.venv\Scripts\python.exe scripts/run_with_services.py -- .\.venv\Scripts\python.exe -m pytest tests/platform/test_live_services.py -k clamav -q
} finally {
    Remove-Item Env:BRAINHUB_TEST_LIVE_SERVICES -ErrorAction SilentlyContinue
}
```

## 11. 主机真实上传集成验收与只读健康检查

2026-12-08 新增 `tests/platform/test_live_upload_pipeline.py`，使用进程内 TestClient 调用真实 API 路由，同时通过网络访问真实 MinIO、ClamAV 与随机临时 PostgreSQL 库。不是浏览器/反向代理验收，也不代表容器 API 网络已经验证。

- 创建两个虚构用户及独立书籍，调用创建上传、写入正文和完成上传接口。
- 干净文本必须返回 `clamav+structural-v1`；数据库 scan_report 保存真实引擎/库版本/日期，正式对象 hash 正确；重复 complete 幂等。
- 使用受限 Worker DSN 从真实存储解析成功，不调用模型、不生成或发布卡片。
- 另一用户对上传查询、正文写入、完成操作均返回 404。
- EICAR 和指定不可达的临时 loopback 端口均得到 `QUARANTINE_FAILED`；上传仍 verifying，不生成正式对象/文件记录，不允许创建 parse 任务。不停止真实共享扫描器。
- finally 只删除本次随机 workspace 下明确记录的暂存/正式对象，并确认该随机前缀无剩余；临时数据库及临时角色由既有 fixture 清理。不新建 Bucket、不使用 MinIO 根身份、不改真实知识库。

本次修复 scan_report 的 RLS 零行 UPDATE 问题：改在文件 INSERT 中原子写入，不放宽策略，也不补写历史 clean。已保存为 not_scanned 的历史文件仍需重新可信扫描和显式处置。

运行前，通过本机安全环境提供指向本地 `brainhub_test_*` 控制库的 `BRAINHUB_TEST_PG_DSN`，仅用于创建/清理随机测试库。不得使用实际业务数据库作为测试库。现有被忽略的服务 overlay 必须是受限 MinIO 应用身份及 required 扫描配置。

```powershell
$env:BRAINHUB_TEST_LIVE_UPLOADS = '1'
try {
    .\.venv\Scripts\python.exe scripts/run_with_services.py -- .\.venv\Scripts\python.exe -m pytest tests/platform/test_live_upload_pipeline.py -q
} finally {
    Remove-Item Env:BRAINHUB_TEST_LIVE_UPLOADS -ErrorAction SilentlyContinue
}
```

新增只读 readiness 命令：

```powershell
.\.venv\Scripts\python.exe scripts/run_with_services.py -- .\.venv\Scripts\python.exe scripts/check_service_health.py
# 也可追加 --service clamav 或 --service minio
```

只向 clamd 发送虚构干净探针，检查 VERSION 时效与 INSTREAM；MinIO 只 GET 专用 loopback 的 `/minio/health/ready`。不访问业务数据库、不读取 Bucket、不使用凭据、不写对象、不调用模型、不启动/停止任何服务。输出脱敏 JSON，ready 时退出 0，否则退出 1；不因 AV_MODE=disabled 跳过健康检查。

此命令是监控接入入口，不是已部署告警平台：尚未注册计划任务、发送外部告警或自动重启。生产还需签名更新失败/内存/OOM/持续进程守护及备份恢复监控。MinIO readiness 200 不证明应用 IAM、备份或对象完整性，后者需单独验收。

## 12. 原生 MinIO 当前用户监督（2026-12-08）

本节更新此前“无计划任务”的状态：当前已安装专用任务 `BrainHub-NativeMinIO-Guard`。不改变 API/Worker 存储配置，不自动启动 WSL 或其他项目。

### 检查与恢复

```powershell
# 默认不恢复，只核验已记录的本项目实例。
.\.venv\Scripts\python.exe scripts/guard_native_minio.py --binary D:\ZyTools\minio\minio.exe --confirm-brainhub-only
# 显式恢复仅适用于旧进程已不存在、原文件/凭据完好且端口空闲。
.\.venv\Scripts\python.exe scripts/guard_native_minio.py --binary D:\ZyTools\minio\minio.exe --confirm-brainhub-only --recover
```

- 活进程要匹配 PID/创建时间/程序路径/精确参数和程序哈希；不健康但仍存活时只报 `SERVICE_RUNNING_NOT_READY`，不杀掉它。端口占用、身份不符、查询失败、凭据缺失或坏状态均拒绝启动，不覆盖其他服务。
- 自动恢复不 bootstrap 新凭据或数据目录。失败也计次，60 秒冷却、滚动 15 分钟最多 3 次；限流后留待后续窗口或人工排障，不删除计数绕过保护。
- 最新脱敏状态位于被忽略的 `.local/services/minio-guard-status.json`；恢复时间预留位于 `minio-recovery-attempts.json`。最新状态不是完整审计历史，更不是已投递的外部报警。
- 生命周期锁 `minio-lifecycle.lock` 由启动器/监督器/停止脚本共享；忙时拒绝并行，不删除锁文件重试。
- 后续启动只继承必要 Windows 环境和专用 MinIO 配置，排除调用者数据库/私仓/模型凭据；不会为了更换环境而重启现有健康进程。

### 人工维护

```powershell
.\scripts\stop_native_minio.ps1
# 停止脚本先核验身份并写 minio-maintenance 标记，监督不会将人工停机误判为崩溃。
# 维护结束，显式启动成功后才清除此标记：
.\.venv\Scripts\python.exe scripts/start_native_minio.py --binary D:\ZyTools\minio\minio.exe --confirm-brainhub-only
```

维护标记存在时监督返回 maintenance（退出 0），不是服务健康承诺。若活进程仍占用端口，人工启动不会强杀替换；先检查运行状态，不直接删除进程记录或凭据。

### 计划任务安装/移除

```powershell
.\scripts\register_minio_guard.ps1 -Binary D:\ZyTools\minio\minio.exe -ConfirmBrainHubOnly
# 只删除本项目且身份/动作完全匹配的任务；不停止 MinIO、不删数据。
.\scripts\register_minio_guard.ps1 -Binary D:\ZyTools\minio\minio.exe -ConfirmBrainHubOnly -Remove
```

安装前仅做检查，不恢复。任务在当前用户登录时和每分钟触发，Interactive/Limited、pythonw 隐藏窗口、不保存密码、不用 SYSTEM；重名未知任务拒绝覆盖。重复安装不修改已匹配任务。当前周期触发器期限为安装后 3650 天，应在到期前复核/续订。

已实际触发验证：任务 Ready、LastTaskResult=0、最新状态 healthy；幂等安装通过，未重启已有 MinIO。恢复/维护/限流/身份冲突通过临时虚构状态测试，未强制终止真实服务演练。该任务依赖用户已登录，不保证注销后运行，也不证明 Windows 重启/无人登录恢复或子进程退出恢复已做真实演练。历史退出根因仍未确定。

正式服务账号、无人登录启动、外部报警投递、磁盘/日志治理和灾备仍需独立实施。决策见 ADR 0009。

## 13. 临时容器 API / 扫描器 / Worker 真实链路（2026-12-08）

新增 `scripts/container_upload_acceptance.py` 与 `tests/platform/test_container_upload_pipeline.py`。当轮真实容器验收 **1 passed / 1 warning**，104.19 秒；使用独立临时 LocalStorage 卷，不是容器 S3 验收。第 16 节另行验证复用原生 MinIO 的真实链路，不混计结果。

### 拓扑与安全

- 缓存 API 镜像解析为不可变 ID，只读挂载当前 src，不安装依赖或 build/pull；不是正式发布镜像验收。
- API 位于本项目 PostgreSQL 网络，ClamAV/一次性 Worker 共享临时 API 网络命名空间；API 仅发布随机主机 loopback 端口，clamd 不发布主机端口。
- 核验 PostgreSQL 工作目录/服务标签/网络，使用随机临时数据库和受限 API/Auth/Worker DSN；管理员 DSN 不进容器。
- 现有签名卷只读挂给断网复制容器，复制到独立临时卷；临时扫描器关闭 FreshClam，ClamScanner 仍验证病毒库七天时效与 INSTREAM。快照不是生产更新方案。
- 环境文件位于被忽略、已有 ACL 保护的 `.local/services/container-acceptance-*`；结束删除，不打印环境、完整 inspect 或原始日志。
- 所有启动 `--pull never`，使用 UUID 名称与标签；清理必须同时匹配名称/标签，先删容器再删卷。daemon 错误不能视为已清理，故障用例仅停止自己的扫描器。

### 实测与复验

真实 HTTP 上传、hash/clean 凭证、complete 幂等、跨用户 404、独立 Worker 解析通过。EICAR 和临时扫描器停止后的干净文本均被拒绝，无正式文件记录且不能提交解析任务；未生成知识修订或发布卡片。结束定向标签查询确认容器/卷无残留，随机数据库/角色清理。

安全环境提供 `BRAINHUB_TEST_PG_DSN`，须指向本机 `brainhub_test_*` 控制库，不用实际业务库：

```powershell
$env:BRAINHUB_TEST_CONTAINER_UPLOADS = '1'
try {
    .\.venv\Scripts\python.exe -m pytest tests/platform/test_container_upload_pipeline.py -q --tb=short
} finally {
    Remove-Item Env:BRAINHUB_TEST_CONTAINER_UPLOADS -ErrorAction SilentlyContinue
}
```

无需主机 runtime overlay。新增离线生命周期测试 10 项，覆盖缓存启动、身份门禁、daemon 错误、清理顺序、异常脱敏及临时文件清理。该轮普通回归 **236 passed / 43 skipped / 1 warning**，Node **2 passed**，构建/编译/Ruff/diff 通过。没有现有业务切换、API 重启或 Vault 修改。

## 14. 平台容器 S3 密钥分离预检（2026-12-08）

修正平台 overlay 将 MinIO root 文件挂给 API/Worker 的问题：

| 使用方 | `.local/services/` 文件 | 用途 |
|---|---|---|
| MinIO 服务 | `minio_user` / `minio_password` | 管理员，禁止授予应用 |
| API、Worker | `minio_app_user` / `minio_app_password` | 受限应用身份 |

默认桶统一为 `brainhub-private`，backend 默认仍 local，不切换真实服务。**原生 MinIO 与另建的容器 MinIO 是不同实例，原生用户不会自动出现在新实例中；当前优先复用原生实例，不要求再部署一套。** 原生 provisioning 脚本不是通用容器初始化工具，不可用 root 文件伪装 app 凭据。

```powershell
# 仅检查已知 overlay，不读取凭据。
.\.venv\Scripts\python.exe scripts/check_platform_storage_config.py
# 显式只读核验文件及身份分离，不联网、不生成或轮换密钥。
.\.venv\Scripts\python.exe scripts/check_platform_storage_config.py --check-secret-files
```

预检拒绝错误挂载/来源、缺失/空/异常/超长文件、软/硬链接别名和重复内容；固定错误码不输出原始异常。17 项离线测试通过，本机实际文件分离检查通过。纯虚构 env-file 的 Docker Compose 合并校验确认 API/Worker 只有 app secret、MinIO 只有 root secret，侧车网络不变；没有 up/build/pull 或输出渲染内容。

`ready: true` 仅说明检查范围内通过，不证明 IAM、OS ACL、网络、镜像依赖或灾备。输出保留 `iam_verified: false`、`container_s3_verified: false`。其他 overlay 需另审最终合并结果，普通 compose up 不会自动运行预检。ADR 0010 记录边界；该轮普通回归 **253 passed / 43 skipped / 1 warning**，Node **2 passed**。

## 15. 缓存 API 镜像的离线 S3 SDK 验证（2026-12-08）

新增 `scripts/container_s3_sdk.py`，仅从本机已安装的白名单公开包导出临时纯 Python 快照：boto3、botocore、s3transfer、jmespath、dateutil、urllib3、six。保留服务模型数据，six 仅复制单文件；不复制整个环境、包元数据、字节码或凭据，拒绝软链接及原生二进制。

```powershell
.\.venv\Scripts\python.exe scripts/container_s3_sdk.py --confirm-local-container-check
```

只在受保护的忽略目录创建临时快照，记录版本/逐文件 SHA-256 并核验文件集合及内容。清单是复制一致性校验，不是签名、漏洞审查或正式依赖 lock。使用本地缓存不可变镜像、`--pull never --network none --read-only --cap-drop ALL` 以及非 root 身份，只读挂载 SDK。

虚构静态凭据验证全部包导入、S3 模型/PutObject 操作加载和本地预签名计算；不访问 S3、不输出签名 URL，不调用 metadata discovery。不安装依赖、不改镜像或本机 Python 环境。结束先清理自有容器，再删除临时文件；输出固定脱敏错误码。

断网容器实测通过，输出明确 `container_s3_verified: false`、`release_image_verified: false`。18 项离线测试覆盖白名单、单文件模块、模型数据、二进制/字节码拒绝、篡改/增删/清单注入、断网启动、确认门禁、清理顺序及输出脱敏。该轮普通回归 **271 passed / 43 skipped / 1 warning**，Node **2 passed**。

### 历史探测及更正

当轮 WSL 到 Windows MinIO loopback 连接失败，且未找到缓存的 Linux MinIO 镜像。**这不表示 MinIO 未部署；缺少 Linux 镜像不是复用原生实例的必要阻塞。** 第 16 节已接入同一 SDK 快照工具和独立 S3 fixture，优先复用既有服务。不能为了验收监听所有网卡、使用 root 应用身份或放宽端点守卫。正式镜像依赖仍需固化。

## 16. 复用既有原生 MinIO 的容器真实验收（2026-12-08）

**MinIO 已经部署并可用，不需要再提供 Linux 镜像才能继续。** 本节用受控本机标准流通道，跨越 Windows/容器 loopback 边界，验证真实存储而不是重建实例。

### 实现与边界

- `minio_stdio_tunnel.py` 在临时容器网络命名空间内，以非 root 身份监听数字 loopback；通过本机 `docker exec -i` 二进制 stdin/stdout 连接 Windows 测试进程，固定转发到已有 MinIO 的 `127.0.0.1:19000`。
- 无新主机监听、端口映射、地址协商或系统代理读取；不改既有 MinIO 监听、防火墙、WSL 网络及应用 endpoint 守卫。已定向核验本机 Docker 使用本地 Unix socket。
- `container_s3_acceptance.py` 复用临时容器工具，只读挂载离线 SDK 与受保护的 app 密钥临时副本。API/Worker 显式用 s3，root 文件不进容器，不更改桶/用户/IAM 策略。
- 仅本轮 UUID/标签容器可启动通道；最大帧 64 KiB、最多 16 连接，目标固定无协商字段，错误只关闭连接、不回退本地存储。标准流不落盘、不记录正文或签名。
- API/Worker/测试扫描器共享网络，扫描器仍使用独立新鲜库快照；使用临时 PostgreSQL 与虚构文本，不迁移业务库或修改实际 Vault。

### 首轮实际结果

`test_container_native_s3_pipeline.py` **1 passed / 1 warning**，180.41 秒：

1. 容器 HTTP API 写入现有 MinIO 暂存对象；主机受限 SDK 独立读取核验内容。
2. 真实 ClamAV clean 后生成正式对象，独立读取内容/hash、数据库扫描凭证、complete 幂等通过。
3. 跨用户查询/完成 404；最终版本补充跨用户正文写入 404。
4. 独立 Worker 容器从同一 MinIO 读取并解析成功，仅生成 parsed_document，不生成知识修订或发布卡片，也不调用模型。
5. EICAR、停止本轮扫描器后的干净文本均被拒绝；无正式对象/文件，不能提交解析任务。暂存对象不算正式知识发布。
6. finally 先清理自有容器/通道、SDK/环境/app 文件副本，再用受限身份只清理本轮随机 workspace 前缀，确认前缀空；临时库/角色由既有 fixture 清理。

### 复验

须已运行原生 MinIO、本项目 PostgreSQL 测试控制库与本机 WSL Docker，已有私有桶/受限应用账号以及缓存 API/固定扫描镜像。安全环境提供 `BRAINHUB_TEST_PG_DSN`，控制库须满足 `brainhub_test_*`，不要在命令行或日志粘贴 DSN。无需主机 runtime overlay：

```powershell
$env:BRAINHUB_TEST_CONTAINER_NATIVE_S3 = '1'
try {
    .\.venv\Scripts\python.exe -m pytest tests/platform/test_container_native_s3_pipeline.py -q --tb=short
} finally {
    Remove-Item Env:BRAINHUB_TEST_CONTAINER_NATIVE_S3 -ErrorAction SilentlyContinue
}
```

新增 23 项离线安全测试，使用内存流、虚构字节和临时 loopback 套接字，覆盖协议、固定目标、超长/未知帧、短管道写入、断开/上游失败、多帧往返、连接限制、非 root、app 挂载、标签门禁、超时及清理顺序。不是实际 MinIO 宕机演练。

### 仍未证明

本次证明容器经**临时本机通道**访问既有 MinIO 的实存储链路，不是永久网络、发布镜像、TLS、容量或生产放行。SDK 挂载不是已固化的镜像依赖；通道随测试退出，不注册常驻任务或接管现有 API。真实存储崩溃/断电/备份恢复、告警和正式常驻接入仍需独立部署决策。模型及 embedding 质量不因存储验收通过而完成。

ADR 0011 记录完整安全边界。所有轮次均未执行 Git commit/push 或远程资料同步。


最终版本复验：容器 S3 与原 LocalStorage 两条真实链路合计 **2 passed / 1 warning**，269.93 秒（不与首轮重复累计覆盖）。包含跨用户正文写入 404、短管道写入及非 root 通道门禁的最终版本。结束定向核验临时验收容器/卷、SDK/环境目录均为 0；S3 fixture 已核验随机 workspace 对象前缀为空，临时库/角色完成清理。原 API 仍 running，现有 MinIO/ClamAV 健康。


## 17. 真实模型质量基线与本地 CPU embedding（2026-12-08）

本轮仅内网模型和本地 CPU 推理，全部使用虚构样本，没有外部模型 API 调用、真实书籍上传、知识发布或现有服务重启。

### 已跑通：独立 CPU embedding

- BAAI/bge-small-zh-v1.5 ONNX，512 维；权重约 95 MB，保存在被忽略的 `.local/models/bge-small-zh-v1.5`。文件固定 SHA-256 校验，推理时不联网。
- 安装依赖：`python -m pip install -e ".[local-embedding]"`。公开模型准备是单独显式步骤：`python scripts/prepare_local_embedding.py --confirm-public-download`。
- 官方下载不可达时，可明确使用 `--source public-mirrors`：仅访问预定义公开制品地址，模型来自 HF 镜像，tokenizer 来自 ModelScope；必须通过相同固定哈希，不发送业务数据和凭据。此路径不等于正式供应链审计。
- 在服务器 `.local/services/runtime.env` 配置 `BRAINHUB_EMBEDDING_BACKEND=local-onnx`；本机已设置，后续显式启动子进程才生效。现有 API/Worker 未自动重启。默认配置仍是 local-ollama，其他机器必须显式选择。可用 `BRAINHUB_EMBEDDING_MODEL_DIR` 指定服务器绝对目录。
- 运行：`python scripts/run_with_services.py -- python scripts/check_model_quality.py --suite embedding --confirm-synthetic-model-calls`。
- 12 文档、12 中文改写查询真实推理结果：Recall@1=1.0、Recall@3=1.0、MRR=1.0，超过预设 0.8/0.95 门槛。合成集小且领域有限，不代表真实书籍与长文质量验收。
- 已接入知识服务索引/查询，保留发布与 ACL 复核。真实临时 PostgreSQL 验收通过：512 维入库、幂等、草稿不入索引、跨用户 404、归档后不检出。该用例的生成 fixture 仍是抽取，不算真实模型蒸馏通过。
- 禁用自动截断，长文本按 token 全覆盖分块；CLS 归一化、按块长度聚合，再归一化。查询单独添加检索前缀，算法与依赖版本进入指纹。聚合策略仍需真实长文标注集评估。

### 未通过：真实模型蒸馏

内网服务能返回模型元数据；一个最小虚构生成请求曾返回 done=true，但正式结构化蒸馏请求出现 HTTP 501，其他请求多次在约 21 秒后连接超时。WSL 访问版本接口也曾超时。代码请求预算上限 55 秒，不存在 20 秒硬限制，不能仅靠增大超时解释或修复。

已把 HTTP 501 单独映射为 `LOCAL_MODEL_API_NOT_IMPLEMENTED`，不再按普通瞬态 5xx 无限重试。未添加自动格式降级、未改抽取为模型总结、未放松证据/JSON 校验。501 原因及网络不稳定仍需服务端管理员核查；客户端未取得共享模型主机管理权限，不远程重启或调整显存。

排查应检查模型服务是否为原生 Ollama、实际版本及结构化输出支持、服务/网关日志中的 501、runner 状态、同时间连接失败和资源状况。只查看脱敏状态码/能力，不把原始响应或业务资料发到外网。修复后用 `--suite distillation` 重跑，再执行 all；若更换端点，需要明确提供并批准新的内网地址。

### 报告与后续

脱敏真实结果见 `docs/development/model-quality-2026-12-08.json`；当前整体 passed=false，不能把 embedding 单项成功当作全部完成。蒸馏 3 个中英文案例只做证据/非照抄/概念/已知矛盾窄规则评估，人工语义审核仍 pending。

容器镜像尚未固化 CPU 依赖与权重；生产容量、领域标注集、难负例、长书聚合、人工事实审核和模型端点稳定性仍待完成。决策见 ADR 0012。切回旧后端仅改配置并受控重启，按指纹重建派生索引；不删除权威正文。


## 18. 蒸馏兼容模式跑通及质量复验（2026-12-08，更新第 17 节状态）

**最新状态：真实模型蒸馏与 CPU embedding 的合成基线均通过。** 第 17 节未通过记录保留为历史，并非当前最新结论。网络长期稳定、人工事实审核及真实书籍质量仍未验收。

### 本次实际修复

对同一已批准内网服务分别发送虚构请求，确认服务器对 Schema 和 JSON format 都返回 501，而不带 format 的普通生成成功。新增显式 `BRAINHUB_LOCAL_MODEL_OUTPUT_MODE=prompt-json`：把完整 Schema 写入系统提示词，不传服务器 format；输出仍经过原严格 JSON Schema、逐字证据、token 和完成状态检查。不自动降级，不修复非法 JSON，不放宽权限，不调用云模型。默认仍为 schema。

本机 `.local/services/runtime.env` 已显式配置 prompt-json 和 local-onnx；现有 API/Worker 未重启，只有之后通过 overlay 启动的进程使用新配置。需要在受控服务升级时应用，不应声称现有常驻实例已切换。

### 复验命令

在项目虚拟环境中执行：

```powershell
.\.venv\Scripts\python.exe scripts/run_with_services.py -- .\.venv\Scripts\python.exe scripts/check_local_model.py --confirm-synthetic-model-calls
.\.venv\Scripts\python.exe scripts/run_with_services.py -- .\.venv\Scripts\python.exe scripts/check_model_quality.py --confirm-synthetic-model-calls
```

第一条是接口/来源契约检查，不等于语义质量；第二条是固定合成质量基线。不配置或准备 embedding 时会明确失败，不会静默跳过或下载。

### 实际结果与边界

- 接口契约：中文、英文两例均通过，真实生成而非抽取。
- v2 蒸馏规则基线：3/3 通过，每例生成 3 张卡，逐字证据、非整段照抄、概念覆盖和已知矛盾规则均通过；两次独立进程复验约 17.9 秒与 17.8 秒。人工语义审核仍 pending，不能据此宣布通用事实忠实性通过。
- embedding：两次均为 512 维，12 查询 Recall@1=1.0、Recall@3=1.0、MRR=1.0；门槛仍为 0.8/0.95。没有降低标准来使测试通过。
- v1 规则曾误把正确比较句识别为反转，并漏识别“读取”“不具备直接修改”等同义表达；v2 修正规则并加正反例测试。原始失败报告单独保留，v1/v2 不能冒充同版分数提升。规则仍不具备完整中文语义理解能力。
- 临时库真实链路：内网模型 → 受限 Worker → PostgreSQL 待审修订与逐字证据；核验实际 prompt_version/output_mode、模型指纹、token 用量、9728 预算预留、跨用户 404、无发布、无索引、幂等空队列。上传使用临时 LocalStorage 且关闭扫描，仅验模型专项，不重复宣称 S3/ClamAV 全链路验收。
- 测试显式开关 `BRAINHUB_TEST_REAL_DISTILLATION=1`，另需安全配置的本机临时测试控制库 `BRAINHUB_TEST_PG_DSN`；运行 `python -m pytest tests/platform/test_real_model_pipeline.py -q`。不要将正式数据库配置到该测试；控制库只能是本机 brainhub_test_*，用例再创建随机数据库/角色并清理。

新来源版本为 `evidence-distill-v1-prompt-json-v1`；切换模式不能续跑旧模式 checkpoint，不删预算或修订记录。决策/回滚见 ADR 0013。完整与独立复验报告分别为 `model-quality-2026-12-08.json`、`model-quality-2026-12-08-repeat.json`；初始失败为 `model-quality-2026-12-08-initial.json`。

尚待：实际书籍领域标注与人工事实审核、长书质量/容量/稳定性、容器依赖权重制品固化，以及现有常驻服务受控应用新配置。本轮没有业务知识发布、真实 Vault 改写或 Git commit/push。
