# BrainHub V3.0 多用户隔离与共享架构部署方案

> 日期：2026-12-07  
> 定位：多人独立蒸馏、精选知识共享、跨电脑访问  
> 本方案基于 BrainHub V2.0 调整，重点解决用户隔离、共享发布、统一部署和客户端安装问题。

## 1. 建设结论

BrainHub 应从个人知识库升级为**中心化 Web 平台**：

- 每位用户拥有独立私人工作空间，原始书籍、解析文件、蒸馏任务、AI 草稿、私人卡片默认只有本人可见。
- 平台另设共享知识空间。用户主动提交选定卡片，经审核后形成独立的共享发布版本。
- 其他用户只能访问共享发布版本，不能借共享卡片反向访问原始书籍、私人笔记或蒸馏过程。
- 书籍、任务和卡片都保存在服务器。用户在不同电脑登录同一账号即可继续工作。
- 用户电脑只需要浏览器，不必安装数据库、Docker、Python、Node.js、模型或向量库。
- PostgreSQL 负责在线业务数据、权限和知识卡片；对象存储负责原始文件；Redis/队列负责异步任务；Markdown 保留为导入导出和长期归档格式。

**关键变化：** V2.0 的 Markdown + Git 单人 Vault 不适合直接作为多人日常写入入口。V3.0 采用数据库作为在线业务权威存储，Markdown 作为开放交换格式；Obsidian 和 Git 变为可选工具。

## 2. 用户端需要安装什么

### 2.1 必需

- Chrome、Edge、Firefox 或 Safari 等现代浏览器。
- 通过 HTTPS 域名访问平台，例如 `https://brainhub.example.com`。
- 使用个人账号登录。

### 2.2 可选

| 软件 | 用途 | 是否必装 |
|---|---|---|
| Obsidian | 阅读、整理 Markdown 导出内容 | 否 |
| Git 客户端 | 下载知识归档、版本管理 | 否 |
| PDF 阅读器 | 本地阅读原始书籍 | 否 |
| 桌面上传助手 | 大批量文件夹上传、目录监控 | 首期不需要 |
| 本地模型环境 | 本地 LLM/Embedding | 用户端不需要 |

用户电脑不保存唯一知识副本。浏览器缓存清理、换电脑或重装系统不应造成服务器数据丢失。浏览器只保存会话、临时编辑缓存和上传断点信息。

### 2.3 跨电脑场景

用户 A 在电脑 1 上传一本书并启动蒸馏；任务、文件、进度和卡片都保存在服务器。用户 A 在电脑 2 登录同一账号后，看到完全相同的工作空间和任务状态。用户 B 即使获得 A 的书籍 ID、任务 ID 或文件 URL，也不能访问。

同一张卡片被多台设备同时编辑时，服务端使用版本号/乐观锁检测冲突，提示用户合并，禁止静默覆盖。

## 3. 空间模型：私人空间 + 共享空间

### 3.1 私人工作空间

每位用户默认有一个私人 Workspace，可按需扩展多个私人空间。内容包括：

- 书籍、PDF/EPUB/DOCX 等原始文件；
- 文件解析结果、章节切分、证据片段；
- 蒸馏任务、任务日志、中间结果；
- AI 生成草稿、待审核卡片；
- 私人正式知识卡片、标签、主题和关系；
- 私人收藏、笔记、Skill 和使用记录。

默认只有所有者本人可访问。若以后支持团队空间，必须由所有者主动邀请成员并明确角色。

### 3.2 共享知识空间

共享空间与任何个人私人空间分开存储和授权，保存：

- 经过审核发布的知识卡片；
- 允许共享的主题索引和知识关系；
- 共享 Skill；
- 来源说明、证据定位、发布版本和审核记录。

共享范围首期只做两种：**个人私有（默认）**、**平台共享（主动申请 + 审核）**。团队共享、指定用户共享、公开链接放到后续版本，避免首期权限模型过度复杂。

### 3.3 可见性规则

| 数据 | 所有者 | 其他普通用户 | 审核员 | 系统管理员 |
|---|---|---|---|---|
| 私人原始书籍 | 读写 | 不可见 | 默认不可见 | 默认不浏览 |
| 私人蒸馏任务 | 读写 | 不可见 | 默认不可见 | 仅运行元数据 |
| 私人草稿卡片 | 读写 | 不可见 | 仅用户提交后可见提交快照 | 默认不浏览 |
| 已发布共享卡片 | 可读 | 按共享权限可读 | 可审核管理 | 可管理 |
| 审核记录 | 查看本人申请 | 不可见 | 可读写 | 按职责 |
| 系统运行日志 | 不可见 | 不可见 | 不可见 | 运维可见，内容脱敏 |

管理员权限拆分为账号管理、系统运维、内容审核、安全审计等。运维人员默认只能看任务状态、耗时、错误码和资源用量，不应默认读取私人书籍正文。任何受控支持访问都要有工单/理由、审批人、访问对象、时间范围和审计记录。

### 3.4 共享发布流程

```text
用户私人空间
  原始书籍 / 解析文本 / 蒸馏任务 / 草稿卡片
                         |
                   用户主动选择卡片
                         v
                    共享申请
                         |
          自动检查：隐私、密钥、版权、重复、证据
                         |
                      人工审核
                   /      |      \
                通过    退回修改   拒绝
                  |
           创建独立共享卡片版本
                  |
             更新共享索引
                  |
             其他用户可检索
```

共享卡片必须是内容快照，不是私人卡片的实时别名。私人卡片后续修改，不得静默改变共享卡片；需要重新提交并审核。共享卡片保存发布者、审核人、版本、发布时间、来源说明和授权策略。

**默认只共享结构化知识、概括性观点、必要的短引用和书目信息，不共享整本书、原始 PDF、扫描页或完整章节文本。** 对版权、商业秘密或个人信息不明确的内容，默认不发布，进入人工审核。

## 4. 总体架构

```text
用户电脑/平板/手机
  浏览器（无需安装专用客户端）
             | HTTPS
             v
反向代理 / TLS / 安全限流
             |
             v
BrainHub Web 前端
  工作台 / 书籍 / 任务 / 卡片 / 共享库 / 搜索
             | REST API / SSE
             v
API Server + 身份认证 + 权限策略
  用户与工作空间 | RBAC/ACL | 书籍文件
  蒸馏任务 | 卡片管理 | 共享审核 | 检索
  MCP/API | 配额 | 审计
             |
       +-----+------------------+
       |                        |
       v                        v
   Redis 队列                数据存储
       |                 +------+------+
       v                 |             |
  Distill Worker     PostgreSQL    对象存储
  解析/OCR/切分       业务数据       原始文件/产物
  模型调用/蒸馏       FTS/pgvector
  证据对齐/卡片生成
       |
       v
  Model Gateway
  国内云模型 API / 可选本地模型节点

独立可选：MCP Server（使用同一套身份与授权策略）
```

### 4.1 服务清单

| 服务 | 作用 | 说明 |
|---|---|---|
| Web | 浏览器界面 | 可与 API 分离 |
| API | 业务接口、认证、授权 | 核心服务 |
| Worker | 解析、OCR、蒸馏、索引 | 可横向扩容 |
| PostgreSQL | 用户、空间、任务、知识卡片、审核、审计 | 在线权威业务数据 |
| Redis | 队列、缓存、限流 | 内部网络 |
| MinIO/S3 | 原始书籍、解析产物、导出文件 | 私有 Bucket |
| Model Gateway | 模型路由、密钥管理、供应商适配 | 密钥只在服务端 |
| MCP | 外部 AI 客户端访问 | 可后续启用 |
| Nginx/Caddy | HTTPS、反向代理、安全头 | 对外唯一入口 |

### 4.2 推荐技术栈

| 层 | 建议 |
|---|---|
| 前端 | React + TypeScript + Vite；Ant Design 或 shadcn/ui |
| API | FastAPI（Python）或 NestJS（TypeScript），选定后统一 |
| Worker | Python，利用 PDF/Office/OCR/AI 处理生态 |
| 数据库 | PostgreSQL 16+ |
| 向量 | pgvector，首期不额外引入向量数据库 |
| 队列 | Redis + Celery 或 Dramatiq |
| 文件存储 | MinIO 或兼容 S3 的对象存储 |
| 解析 | PyMuPDF、python-docx、python-pptx 等 |
| OCR | PaddleOCR 等可替换服务 |
| 模型 | 统一 Model Gateway，适配国内云 API |
| 部署 | Docker Compose 起步 |

---

## 5. 数据隔离与安全设计

**隔离必须由服务端强制执行，不能依赖前端隐藏按钮、目录命名或 Prompt。**

### 5.1 身份与资源关系

核心实体：

- `users`：用户；
- `organizations`：组织（可选）；
- `workspaces`：私人/团队工作空间；
- `workspace_members`：空间成员及角色；
- `books`：书籍/资料项目；
- `source_files`：原始文件；
- `source_chunks`：解析分块；
- `distill_tasks`：蒸馏任务；
- `knowledge_cards`：私人知识卡片；
- `share_submissions`：共享申请；
- `shared_cards`：共享发布卡片；
- `audit_events`：审计事件。

每个私人业务资源必须带 `workspace_id`，必要时同时带 `created_by`。不能仅凭客户端传入的 `user_id`、`workspace_id` 或 `book_id` 决定授权。

### 5.2 每次请求的授权流程

1. 从服务端会话/令牌解析当前用户。
2. 获取目标资源。
3. 检查用户是否为该工作空间成员。
4. 检查角色是否允许当前操作。
5. 下载、预览、导出、检索、MCP 调用执行同样的授权检查。
6. 写入敏感操作审计事件。

对外部请求可统一采用 404 或 403 策略，避免资源枚举。不可预测 ID 只能降低猜测风险，不能替代权限校验。

### 5.3 PostgreSQL RLS

建议私人业务表启用 PostgreSQL Row-Level Security：

- API 在每个事务中设置可信的当前用户上下文；
- RLS 限制只能访问当前用户有权访问的 workspace 数据；
- 业务数据库账号不能拥有绕过 RLS 的权限；
- 连接池归还连接前清理会话变量，防止用户上下文串号；
- 管理员跨空间操作使用独立受控接口、角色和审计流程。

RLS 是纵深防御，不能替代 API 层业务授权。

### 5.4 对象存储隔离

建议对象键：

```text
brainhub/
  private/
    ws_<workspace_id>/
      books/<book_id>/original/<file_id>
      books/<book_id>/parsed/<artifact_id>
      tasks/<task_id>/output/<artifact_id>
      exports/<export_id>
  shared/
    cards/<shared_card_id>/attachments/<file_id>
  system/
    templates/
```

- Bucket 默认私有；
- 浏览器不获得长期对象存储密钥；
- 上传先申请上传会话，服务端校验 workspace 和配额；
- 下载通过 API 代理或短时、单对象预签名 URL；
- URL 不可长期有效、不可批量列目录；
- 不在日志记录令牌、预签名 URL、文件正文或模型密钥。

### 5.5 检索隔离

检索模式：

- `private`：当前用户可访问的私人空间；
- `shared`：用户有权访问的共享空间；
- `combined`：服务端分别执行授权检索，再合并排序。

必须在数据库查询阶段绑定 workspace/visibility 条件。**禁止先对全库做向量 Top-K，再在前端过滤**，否则可能泄露摘要、分数、结果数量或其他侧信道。私人卡片发布共享后，要生成独立共享索引记录。

### 5.6 Worker 与模型安全

- 队列消息只传任务 ID 和必要元数据，不信任客户端传入的对象路径；
- Worker 根据任务 ID 从数据库重新加载任务并校验 workspace；
- 临时文件按任务隔离，完成后清理；
- 模型 API Key 只保存在服务端；
- 上传文档是非可信输入，防止 Prompt Injection 诱导模型越权；
- 模型只接收完成任务所需的内容片段；
- 如要求原文不出内网，应部署内网解析、Embedding 和模型服务，或限制外部模型输入。

---

## 6. 数据库核心模型

以下为逻辑示意，正式开发需补充字段类型、索引、约束和迁移脚本。

```sql
users (
  id, username, email, password_hash,
  status, created_at, last_login_at
);

workspaces (
  id, organization_id, owner_user_id,
  name, workspace_type, status, created_at
);

workspace_members (
  id, workspace_id, user_id, role, status
);

books (
  id, workspace_id, created_by,
  title, author, publisher, isbn,
  description, status, created_at, updated_at
);

source_files (
  id, workspace_id, book_id, uploaded_by,
  object_key, filename, mime_type, size_bytes,
  sha256, parse_status, created_at
);

source_chunks (
  id, workspace_id, book_id, source_file_id,
  chapter_path, chunk_index, text_content,
  page_start, page_end, locator_json, content_hash
);

distill_tasks (
  id, workspace_id, book_id, created_by,
  task_type, status, progress, config_json,
  error_code, error_message, started_at, completed_at
);

knowledge_cards (
  id, workspace_id, created_by,
  source_book_id, source_task_id,
  card_type, title, summary, body_markdown,
  trigger_json, tags_json, status, version, content_hash
);

card_evidence (
  id, workspace_id, card_id, source_chunk_id,
  locator_json, quote_text, evidence_type, confidence
);

share_submissions (
  id, source_workspace_id, source_card_id,
  submitted_by, status, reviewer_id,
  review_comment, submitted_at, reviewed_at
);

shared_cards (
  id, submission_id, publisher_user_id,
  title, summary, body_markdown, card_type,
  tags_json, source_reference_json,
  status, published_version, published_at
);

audit_events (
  id, actor_user_id, workspace_id,
  action, resource_type, resource_id,
  result, metadata_json, created_at
);
```

重要约束：

- 私人表必须有 `workspace_id`；
- 私人资源关联应尽可能同时校验 workspace，防止跨空间误关联；
- `shared_cards` 保存审核后的内容快照，不通过 join 私人正文给其他用户；
- 私人源卡片 ID 不向共享用户暴露；
- 索引是派生数据，必须可从权威记录重建；
- 删除采用软删除和异步清理结合，保留必要审计记录。

---

## 7. 蒸馏任务与共享发布

### 7.1 私人蒸馏流程

```text
创建书籍
  -> 上传文件到私人对象存储
  -> 文件解析/章节切分
  -> 创建异步任务
  -> Worker 调用模型网关
  -> 生成私人草稿卡片
  -> 用户审核、修改、合并、删除
  -> 私人知识库检索使用
```

API 创建任务后立即返回 `task_id`。浏览器通过 SSE 或轮询查看进度，不需要一直保持请求连接。

### 7.2 任务隔离与幂等

- Worker 执行前重新验证任务与 workspace；
- 临时文件目录按 task_id 隔离；
- 失败重试使用幂等键，避免重复生成；
- 用户取消任务后，Worker 在安全检查点停止；
- 任务日志只显示必要摘要，不把其他用户的全文混入日志；
- 每用户设置并发任务、文件容量、每日 Token 和单任务页数配额。

### 7.3 共享审核规则

提交共享前自动检查：

- 是否含个人信息、密码、密钥或商业机密；
- 是否包含大段受版权保护原文；
- 来源和证据定位是否完整；
- 是否存在重复卡片；
- 卡片是否具有足够的知识价值和可读性。

审核结果：通过、退回修改、拒绝。通过后创建新的 `shared_card_id` 和版本快照。用户后续修改私人卡片，需重新提交审核。

---

## 8. API 设计清单

统一前缀 `/api/v1`。

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/auth/login` | 登录 |
| POST | `/auth/logout` | 退出 |
| GET | `/auth/me` | 当前用户 |
| GET | `/workspaces` | 当前用户可访问空间 |
| GET/POST | `/workspaces/{id}/books` | 书籍列表/创建 |
| POST | `/books/{id}/uploads` | 创建上传会话 |
| POST | `/uploads/{id}/complete` | 完成上传 |
| POST | `/books/{id}/distill` | 创建蒸馏任务 |
| GET | `/tasks/{id}` | 任务状态 |
| GET | `/tasks/{id}/events` | 任务进度事件 |
| POST | `/tasks/{id}/cancel` | 取消任务 |
| GET | `/private/cards` | 私人卡片列表 |
| GET/PATCH | `/private/cards/{id}` | 查看/修改私人卡片 |
| POST | `/private/cards/{id}/share-submissions` | 申请共享 |
| GET | `/share-submissions` | 本人共享申请 |
| GET | `/admin/share-submissions` | 审核队列 |
| POST | `/admin/share-submissions/{id}/approve` | 审核通过 |
| POST | `/admin/share-submissions/{id}/reject` | 审核驳回 |
| GET | `/shared/cards` | 共享知识列表 |
| POST | `/search` | 私人/共享/混合检索 |
| POST | `/exports` | 创建导出任务 |

所有资源 API 必须做服务端授权。写操作采用版本号或幂等键。API 不返回内部对象存储键、内部文件路径和其他用户的私人 ID。

---

## 9. MCP 与外部 AI 客户端

MCP 是受控访问入口，不是绕过 Web 权限的后门。首期可提供：

- `search_my_knowledge`
- `search_shared_knowledge`
- `search_brainhub`
- `get_knowledge_card`
- `get_source_evidence`
- `create_distill_task`（按角色开放）
- `get_task_status`

身份认证优先 OAuth/OIDC；无法完成 OAuth 的客户端可使用管理员发放的个人访问令牌。令牌必须支持过期、撤销、权限范围和最后使用时间。**禁止所有用户共用一个具有全库读取权限的 MCP Key。** 每次调用按当前用户身份授权并记录审计。

---

## 10. Markdown、Obsidian 与 Git 的新定位

V2.0 中 Markdown + Git 是个人知识正文权威来源。V3.0 调整为：

- PostgreSQL：在线业务和知识卡片权威记录；
- 对象存储：原始文件、解析产物、导出包；
- Markdown：开放交换、离线阅读和长期归档；
- Obsidian：用户可选的个人整理工具；
- Git：用户可选的导出归档/版本管理，不作为多人日常写入入口。

支持按书籍、卡片或整个私人空间导出 Markdown/ZIP。导出必须按当前用户权限过滤。导入时解析 frontmatter、稳定 ID、正文和链接，先预览新增/更新/冲突，再由用户确认。首期不做本地 Git 自动双向同步。

---

## 11. 部署拓扑与资源建议

### 11.1 部署拓扑

```text
Internet / 企业内网
       |
  DNS + HTTPS
       |
  Nginx / Caddy
       |
  Web + API
       |
  +----+---------+-----------+
  |              |           |
PostgreSQL     Redis       MinIO
  |              |
  +-------+------+
          |
     Worker 节点
          |
     Model Gateway
      /          \
国内云模型 API   本地模型节点（可选）
```

### 11.2 网络边界

- 对外只开放 HTTPS 443；
- PostgreSQL、Redis、MinIO 管理端口只允许内网访问；
- Worker 不接受公网请求；
- 管理端使用 VPN、堡垒机或内网访问；
- 模型网关出口按业务策略限制；
- 数据库、对象存储和备份放在不同故障域更稳妥。

### 11.3 起步资源估算

以下为规划起点，不是性能承诺；需结合并发、书籍页数、OCR 比例和模型 API 延迟压测。

| 用户规模 | API/Web | 数据库 | Worker | 备注 |
|---|---|---|---|---|
| 5–20 人 | 4 vCPU / 8 GB | 4 vCPU / 8–16 GB | 4–8 vCPU / 8–16 GB | 可先单机 Compose，生产数据需独立备份 |
| 20–100 人 | 4–8 vCPU / 8–16 GB | 8 vCPU / 16–32 GB | 8–16 vCPU / 16–32 GB | 建议拆分 DB、Worker、对象存储 |
| 100–500 人 | 多实例 | 8–16 vCPU / 32–64 GB 起 | 多 Worker 横向扩展 | 需要压测、HA 和容量规划 |

如果使用国内云模型 API，应用服务器无需 GPU。若使用本地大模型，GPU 节点单独部署，不要让用户电脑承担模型推理。

### 11.4 Docker Compose 服务

```text
brainhub-proxy
brainhub-web
brainhub-api
brainhub-worker
brainhub-scheduler
brainhub-postgres
brainhub-redis
brainhub-minio
brainhub-model-gateway
brainhub-mcp   # 可选
```

首期 Web 与 API 可以合并部署，Worker 独立。数据库、对象存储必须使用持久化卷，并配置异地备份。不要把所有服务端口直接映射到公网。

---

## 12. 页面规划

### 普通用户

1. 登录；
2. 个人工作台；
3. 我的工作空间；
4. 我的书籍/资料；
5. 书籍详情与文件目录；
6. 蒸馏任务详情与进度；
7. 我的知识卡片；
8. 卡片编辑器（正文、Trigger、证据、来源、标签、关系）；
9. 共享申请与审核状态；
10. 共享知识库；
11. 统一搜索（我的知识/共享知识/混合）；
12. Markdown 导入导出；
13. 个人账号、安全和配额设置。

### 管理员

1. 用户与组织管理；
2. 工作空间管理；
3. 角色权限；
4. 共享知识审核；
5. 共享知识版本和撤回；
6. 任务队列、失败任务；
7. 模型路由与配额；
8. 系统用量与成本；
9. 安全审计；
10. 系统健康、备份状态。

---

## 13. 备份与运维

备份对象：

- PostgreSQL 全量备份及按恢复目标配置 WAL/PITR；
- 对象存储原始文件和产物；
- Prompt、模板、配置和数据库迁移脚本；
- 共享知识发布版本和审核历史；
- 审计日志。

数据库与对象存储需要协调恢复，否则会出现数据库有书籍记录但文件丢失，或文件存在但无法定位的问题。定期演练单用户误删、单书恢复、数据库故障恢复和全站灾难恢复。

监控指标：

- 登录成功/失败；
- API 延迟和错误率；
- 队列长度、任务等待时间、成功率；
- 解析时间、模型调用时间；
- Token 用量和费用；
- DB 连接池、存储容量；
- 对象存储容量；
- Worker CPU/内存；
- 检索延迟和无结果率；
- 跨空间访问拒绝次数；
- 最近备份和恢复演练时间。

---

## 14. 实施阶段与验收

### 阶段一：多用户隔离 MVP

实现登录、私人 Workspace、书籍上传、对象存储、异步蒸馏、私人卡片、RLS、跨设备访问、私人检索和审计基础。

验收：

- A 上传书籍，B 无法通过列表、详情、文件 URL、任务 ID 或检索 API 访问；
- A 在电脑 1 创建任务，电脑 2 登录后可继续查看；
- 清理浏览器缓存不影响数据；
- Worker 不能通过伪造 task_id 越权读取其他空间；
- 同时编辑同一卡片能检测版本冲突。

### 阶段二：共享知识库

实现共享申请、审核、独立发布版本、共享索引、混合检索、引用控制、撤回和版本管理。

验收：

- 未提交的私人卡片不会出现在共享搜索；
- 审核员只看到用户主动提交的快照；
- 共享卡片不暴露原始文件和私人笔记；
- 私人卡片修改不会自动改变共享版本；
- 撤回后共享检索不再返回该卡片。

### 阶段三：MCP 与外部集成

实现用户级 MCP 身份、私人/共享检索工具、任务创建与状态查询、Obsidian 导出导入、DevHub API 集成。

验收：MCP 使用当前用户权限；没有全局万能 Key；越权测试通过；导入导出不跨空间泄露。

### 阶段四：组织级扩展

按实际需要增加团队空间、组织租户、企业 SSO、细粒度 ACL、多 Worker 扩缩、独立向量服务和 GPU 模型节点。

### 上线前必须执行的安全测试

1. A 读取 B 的书籍列表、详情、文件；
2. A 查询 B 的 task_id；
3. A 通过全文或向量检索命中 B 的私人卡片；
4. A 调用 MCP 读取 B 的卡片；
5. A 伪造 workspace_id 创建任务；
6. Worker 参数被篡改后访问其他 workspace；
7. 普通管理员读取私人书籍正文；
8. 用户退出后旧会话继续下载文件；
9. 预签名 URL 过期后仍可访问；
10. 共享卡片撤回后旧索引仍返回；
11. 导出 ZIP 混入其他用户文件；
12. 连接池复用导致 RLS 用户上下文串号。

跨用户数据读取测试失败是上线阻断问题。

---

## 15. V2.0 与 V3.0 的变化

| 维度 | V2.0 个人版 | V3.0 多用户版 |
|---|---|---|
| 使用方式 | 个人 Obsidian/Vault | 浏览器 Web 平台 |
| 存储 | Markdown + Git 权威 | PostgreSQL 在线权威，Markdown 导出 |
| 索引 | 本地 SQLite/向量 | PostgreSQL FTS + pgvector 起步 |
| 用户隔离 | 默认单用户 | Workspace + RBAC/ACL + RLS |
| 原始文件 | 本地/个人存储 | 私有对象存储 |
| 任务 | 本地或单人任务 | 中心化异步队列 |
| 共享 | 非核心 | 主动提交、审核、独立发布 |
| MCP | 个人调用 | 用户级身份和权限 |
| 客户端 | Obsidian 为主 | Web 为主，Obsidian 可选 |

继续保留 V2.0 的知识方法论：原子卡片、Trigger、证据对齐、来源定位、隐式语义关联与显式关系分离、AI 草稿人工审核、混合检索、Skill、索引可重建、模型可替换。

## 16. 最终推荐

首期按以下组合落地：

**中心化 Web + PostgreSQL + Redis + MinIO + Worker + Model Gateway + 私人 Workspace + 共享知识空间。**

用户电脑只需浏览器。每个人独立蒸馏自己的书籍，所有原始资料和未发布结果保持私有；用户主动选择知识卡片申请共享，审核通过后复制成独立共享版本，其他用户只访问共享版本。不同电脑登录同一账号即可无缝继续工作。

这套架构同时满足三个目标：

1. **个人资料隔离**：不同用户的书籍、任务和草稿互不可见；
2. **知识成果共享**：精选知识通过审核沉淀到公共知识资产；
3. **跨设备使用**：客户端轻量化，数据和任务由服务器统一管理。
