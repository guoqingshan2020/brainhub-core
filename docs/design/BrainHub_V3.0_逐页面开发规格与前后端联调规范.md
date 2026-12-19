# BrainHub V3.0 逐页面开发规格与前后端联调规范

> 版本：1.0  
> 日期：2026-12-07  
> 对应原型：`BrainHub_V3.0_多角色功能页面设计与交互原型.html`  
> 文档用途：前端页面实现、后端 API 实现、数据库建模、权限联调、测试验收的共同依据。

---

## 0. 文档使用说明与边界

### 0.1 设计基线

本规格以现有 HTML 原型的页面、字段展示、按钮入口、角色菜单和交互为基础，并沿用 BrainHub V3.0 的核心约束：

1. 用户拥有独立私人 Workspace；书籍、原始文件、解析结果、蒸馏任务、私人卡片默认仅空间授权用户可访问。
2. 共享知识是用户主动提交并审核通过后生成的独立发布快照，不是私人卡片的实时别名。
3. 系统管理员管理账号、角色、工作空间元数据和平台配置，不因管理员身份自动获得私人正文读取权。
4. 运维管理员查看任务运行元数据、队列、服务状态、脱敏日志，不默认读取用户书籍正文和蒸馏结果。
5. 审核员只能访问用户提交的审核快照及必要的来源定位，不能访问提交者私人空间。
6. 检索必须先按权限限定数据集，再执行全文/向量检索；禁止全库 Top-K 后在前端过滤。
7. API、对象存储、Worker、MCP 均执行服务端授权；前端隐藏菜单不构成安全边界。

### 0.2 原型与生产实现的区别

原型使用静态模拟数据和 `toast()` 展示操作反馈。下文定义的是建议的生产 API 契约和状态规则。接口路径、字段名是本规格建议的统一命名，后端可以调整框架，但前后端必须共同确认后冻结，不允许前端自行猜测响应字段。

### 0.3 统一约定

- API 前缀：`/api/v1`。
- JSON 字段：`snake_case`；前端 TypeScript 可映射为 camelCase。
- 时间：RFC 3339 UTC 时间，例如 `2026-12-07T10:24:00Z`；前端按用户时区显示。
- ID：服务端生成的不可预测 ID；不得把 ID 当授权凭证。
- 分页：游标分页优先，统一 `limit`、`cursor`，返回 `next_cursor`。
- 列表筛选：服务端筛选，不能只靠前端隐藏行。
- 写操作：重要资源使用 `version`/`If-Match` 乐观锁；可重试操作支持 `Idempotency-Key`。
- 删除：默认软删除/归档；文件物理清理由异步任务完成并保留审计事件。
- 错误结构：

```json
{
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "资源不存在或无权访问",
    "details": {},
    "request_id": "req_xxx"
  }
}
```

建议状态码：`400` 参数错误、`401` 未登录、`403` 无权操作、`404` 不存在或不可见、`409` 状态冲突/版本冲突、`422` 业务校验失败、`429` 限流/配额、`500` 服务异常。

---

## 1. 角色、权限与数据范围

### 1.1 角色定义

| 角色代码 | 页面角色 | 核心职责 | 默认数据范围 |
|---|---|---|---|
| `user` | 普通用户 | 个人资料、蒸馏、私人知识、共享申请、检索 | 本人有权访问的 Workspace + 已发布共享知识 |
| `reviewer` | 内容审核员 | 审核共享申请、查看审核记录、浏览共享库 | 分配给自己的/审核池中的提交快照 + 已发布共享知识 |
| `admin` | 系统管理员 | 用户、空间元数据、共享治理、模型配额、平台任务管理 | 平台管理元数据；私人内容默认不可读 |
| `ops` | 运维管理员 | 队列、任务运行、服务健康、备份 | 运行元数据、脱敏日志、服务指标 |
| `auditor` | 安全审计员 | 审计事件、受控访问记录 | 只读审计数据；敏感字段脱敏 |

### 1.2 页面访问矩阵

| 页面 | user | reviewer | admin | ops | auditor |
|---|:---:|:---:|:---:|:---:|:---:|
| 工作台 `home` | ✓ | — | — | — | — |
| 我的书籍 `books` | ✓ | — | — | — | — |
| 蒸馏任务 `tasks` | ✓ | — | — | — | — |
| 我的知识卡片 `cards` | ✓ | — | — | — | — |
| 知识检索 `search` | ✓ | ✓（共享范围） | 按需只读共享 | — | — |
| 共享知识库 `shared` | ✓ | ✓ | ✓ | — | 按审计授权只读 |
| 我的共享申请 `submissions` | ✓ | — | — | — | — |
| 导入与导出 `exports` | ✓ | — | — | — | — |
| 账号与配额 `settings` | ✓ | — | — | — | — |
| 审核概览 `reviewHome` | — | ✓ | 可查看汇总 | — | — |
| 共享审核队列 `queue` | — | ✓ | 管理员治理权限下可查看 | — | — |
| 审核记录 `reviewHistory` | — | ✓ | 按治理职责 | — | 审计只读 |
| 管理总览 `adminHome` | — | — | ✓ | — | — |
| 用户管理 `users` | — | — | ✓ | — | 审计只读部分事件 |
| 工作空间管理 `workspaces` | — | — | ✓ | — | 审计只读部分事件 |
| 共享知识管理 `sharedAdmin` | — | — | ✓ | — | 审计只读 |
| 模型与配额 `models` | — | — | ✓ | — | — |
| 任务管理 `adminTasks` | — | — | ✓（业务管理字段） | ✓（运行字段） | — |
| 审计事件 `audit` | — | — | 管理员操作范围 | — | ✓ |
| 运行总览 `opsHome` | — | — | — | ✓ | — |
| 服务健康 `health` | — | — | — | ✓ | — |
| 备份状态 `backups` | — | — | — | ✓ | 审计只读摘要 |
| 审计概览 `auditHome` | — | — | — | — | ✓ |
| 受控访问记录 `accessReview` | — | — | — | — | ✓ |

注：角色切换在 HTML 中仅用于演示。生产系统角色由身份服务返回，不能允许用户在浏览器自行选择角色。多角色用户需由服务端返回可用角色并按当前授权上下文切换。

### 1.3 通用授权算法

每个请求执行以下顺序：

1. 校验登录态、令牌有效期、MFA/风险策略。
2. 从服务端身份上下文解析 `actor_user_id`、角色和授权范围，不信任请求体中的 `user_id`。
3. 读取资源并确认其归属空间/可见性；无权与不存在的资源按安全策略统一返回 404 或 403。
4. 校验操作级权限（例如 `book:read`、`task:cancel`、`user:password_reset`）。
5. 对私人资源同时校验 `workspace_id` 成员关系及 RLS；对共享资源校验发布状态和可见范围。
6. 对敏感写操作执行二次确认/审批/理由校验。
7. 写入审计事件；审计失败时按操作风险等级决定是否阻断（账号、角色、撤回发布、受控访问等必须保证审计成功）。

### 1.4 关键权限规则

- `user`：私人资源只能访问本人拥有或被明确授权的 Workspace。首期默认单人空间。
- `reviewer`：只可读取 `share_submissions.snapshot_json`/提交快照及必要来源说明；不得通过 `source_card_id` 读取私人卡片正文或原始书籍。
- `admin`：可管理用户、空间元数据、共享内容和平台配置；不可默认读取私人书籍、私人卡片正文、原始文件。
- `ops`：任务详情只返回任务类型、状态、队列、Worker、耗时、错误码、脱敏日志和 trace；不返回正文、提示词、原始文件 URL、模型密钥。
- `auditor`：只读；按审计策略展示脱敏字段；不得修改被审计资源。
- 所有列表、导出、搜索、下载、预览、MCP 工具都执行相同的数据范围约束。

---

## 2. 全局页面组件与交互规范

### 2.1 列表页通用字段

- 搜索：关键词、编号、标题/名称；服务端 `q` 参数。
- 筛选：状态、类型、时间范围、所属空间（仅有权角色）。
- 排序：`created_at`、`updated_at`、名称；必须采用白名单字段。
- 分页：默认 20 条，最大 100 条。
- 空状态：提示当前筛选无数据，并提供清除筛选入口。
- 错误状态：保留筛选条件，显示 request_id 和重试按钮。
- 加载状态：骨架屏；避免空白闪烁。

### 2.2 通用弹窗

| 弹窗 | 必填字段 | 确认行为 | 关闭规则 |
|---|---|---|---|
| 危险操作确认 | 操作对象、原因、影响范围 | 调用对应写接口，展示异步任务/结果 | 未提交可取消；提交中禁用关闭 |
| 表单弹窗 | 按页面字段定义 | 前端格式校验 + 服务端校验 | 脏数据关闭需二次确认 |
| 重置密码 | 重置方式、操作原因/工单号 | 请求身份服务生成一次性链接或临时密码流程 | 不展示现有密码；成功后清空敏感输入 |
| 审核结论 | 结论、意见 | 原子更新审核状态；通过时创建共享快照 | 结果提交后不可重复提交 |
| 版本冲突 | 当前版本、用户编辑版本 | 重新加载/另存副本/人工合并 | 不允许静默覆盖 |

### 2.3 通用按钮规则

- 按钮是否显示由前端权限配置决定，是否可执行由后端再次校验。
- 提交后按钮进入 loading，防止重复点击。
- 幂等写请求重复提交返回同一结果或 `409`，不得重复创建资源。
- 删除、禁用、撤回、拒绝、重置密码、角色变更必须显示对象和影响范围。
- 成功提示包含操作结果；失败提示展示可理解错误和 request_id，不展示堆栈/密钥。

---

## 3. 页面逐项开发规格

# A. 普通用户端

## A1. 工作台 `home`

**目标**：显示当前用户私人空间摘要、最近任务、最近编辑卡片、空间配额。

**字段**

| 区块 | 字段 | 类型/说明 |
|---|---|---|
| 统计卡片 | `book_count`、`active_task_count`、`private_card_count`、`pending_submission_count` | integer |
| 最近任务 | `task_id`、`title`、`book_title`、`status`、`progress`、`updated_at` | 仅当前用户可见 |
| 最近动态 | `event_type`、`resource_title`、`created_at` | 只展示本人事件 |
| 最近卡片 | `card_id`、`title`、`card_type`、`status`、`source_label` | 私人卡片 |
| 配额 | `storage_used_bytes`、`storage_limit_bytes`、`token_used`、`token_limit`、`active_tasks`、`concurrency_limit` | 数值由服务端计算 |

**按钮行为**
- 搜索知识：跳转 `search`，不带敏感查询历史。
- 添加书籍：打开 A2 上传流程。
- 查看全部任务/卡片：跳转对应列表页。
- 最近任务点击：进入 A3 任务详情。

**API**
- `GET /dashboard/summary`
- `GET /dashboard/recent-events?limit=10`
- `GET /dashboard/recent-tasks?limit=5`
- `GET /dashboard/recent-cards?limit=5`

**权限**：仅登录用户；所有数据按当前用户可访问 Workspace 过滤。禁止通过 query 参数指定其他用户 ID。

## A2. 我的书籍列表 `books`

**字段**

| 字段 | 类型 | 规则 |
|---|---|---|
| `book_id` | string | 主键 |
| `title` | string | 必填，1–300 字符 |
| `author` | string/null | 可选 |
| `file_name` | string | 原始文件名 |
| `file_type` | enum | `pdf/epub/docx/pptx/txt/other` |
| `file_size_bytes` | integer | 上传后服务端确认 |
| `chapter_count` | integer/null | 解析完成后填充 |
| `parse_status` | enum | `pending/uploading/queued/processing/completed/failed` |
| `latest_task` | object/null | 最近蒸馏任务摘要 |
| `updated_at` | datetime | 更新时间 |

**按钮/弹窗**
- 上传资料：打开“上传书籍/资料”弹窗。字段：`title`、`author`、`description`、`file`；文件类型、大小、配额由服务端校验。
- 详情：进入 A2.1。
- 列表搜索/状态筛选/排序：调用服务端查询。
- 删除书籍（详情页）：弹出删除确认；若有关联任务运行，提示先取消或确认归档策略。

**API**
- `GET /workspaces/{workspace_id}/books?q=&parse_status=&cursor=&limit=`
- `POST /workspaces/{workspace_id}/books` 创建书籍元数据
- `POST /books/{book_id}/uploads` 创建上传会话
- `POST /uploads/{upload_id}/complete` 完成上传并触发解析

**权限**：`book:read/create/update/delete`；`workspace_id` 从会话可访问空间中校验。对象存储 bucket 私有，浏览器仅使用短时上传凭证。

## A2.1 书籍详情 `bookDetail`

**页面区块与字段**

1. 基本信息：`book_id`、`title`、`author`、`publisher`、`isbn`、`description`、`created_at`、`updated_at`。
2. 文件信息：`file_id`、`file_name`、`mime_type`、`size_bytes`、`sha256`（前端仅展示短摘要）、`storage_status`。
3. 解析状态：`parse_status`、`parse_progress`、`parse_error_code`、`parse_error_message_safe`、`chapter_count`、`page_count`。
4. 目录：`chapter_id`、`parent_id`、`title`、`level`、`page_start`、`page_end`、`sort_order`。
5. 关联任务：`task_id`、`task_title`、`status`、`progress`、`created_at`。
6. 文件操作记录：上传、解析、重新解析的时间和操作者。

**按钮行为**
- 预览/下载原文件：请求短时 URL；API 先校验书籍权限。
- 重新解析：弹窗确认解析版本/是否覆盖当前解析产物；创建解析任务，旧产物保留版本。
- 新建蒸馏任务：进入 A3 创建弹窗，默认绑定当前 `book_id`。
- 编辑元数据：编辑标题、作者、出版社、ISBN、描述；`version` 乐观锁。
- 删除/归档：确认影响范围；默认软删除，异步清理文件；审计保留。
- 查看关联任务：跳转 A3 详情。

**API**
- `GET /books/{book_id}`
- `GET /books/{book_id}/chapters`
- `GET /books/{book_id}/files/{file_id}/download-url`
- `POST /books/{book_id}/parse-jobs`（重新解析）
- `PATCH /books/{book_id}`
- `POST /books/{book_id}/archive`
- `GET /books/{book_id}/tasks`

**权限**：所有接口必须验证书籍 `workspace_id`；下载 URL 有效期建议 1–5 分钟、限定单对象。管理员和审核员不能通过此接口读取他人私人书籍。

## A3. 蒸馏任务列表 `tasks`

**字段**：`task_id`、`title`、`book_id`、`book_title`、`task_type`、`status`、`progress`、`current_stage`、`created_at`、`started_at`、`completed_at`、`retry_count`。

**状态**：`queued`、`preparing`、`parsing`、`chunking`、`distilling`、`aligning_evidence`、`generating_cards`、`completed`、`failed`、`cancel_requested`、`cancelled`。

**按钮**
- 新建蒸馏任务：弹窗选择书籍、策略、范围、补充要求、模型策略（若允许用户选）。提交后返回 task ID。
- 查看详情：进入 A3.1。
- 取消：仅 `queued/preparing/parsing/chunking/distilling/aligning_evidence/generating_cards` 可请求取消；确认后状态先转 `cancel_requested`，Worker 到检查点转 `cancelled`。
- 重试：失败任务允许；创建新 attempt 或新任务，必须保留原任务记录。

**API**
- `GET /workspaces/{workspace_id}/distill-tasks?status=&q=&cursor=&limit=`
- `POST /books/{book_id}/distill-tasks`
- `POST /distill-tasks/{task_id}/cancel`
- `POST /distill-tasks/{task_id}/retry`

**权限**：仅任务所属 Workspace 成员且具备 `task:read/create/cancel/retry`；不能只凭 task ID 访问。

## A3.1 蒸馏任务详情 `taskDetail`

**页面字段**

| 区块 | 字段 |
|---|---|
| 基本信息 | `task_id`、`title`、`task_type`、`status`、`progress`、`created_at`、`started_at`、`completed_at`、`duration_ms` |
| 来源信息 | `book_id`、`book_title`、`source_file_id`、`source_file_name` |
| 配置 | `strategy`、`scope`、`chapter_ids`、`user_instruction`、`model_profile_name`（不返回密钥） |
| 执行阶段 | `stage_code`、`stage_name`、`stage_status`、`progress`、`started_at`、`ended_at` |
| 日志 | `timestamp`、`level`、`stage`、`message_safe`、`trace_id`；不得返回原文/密钥 |
| 结果 | `candidate_card_count`、`artifact_count`、`result_summary`、`output_card_ids` |
| 错误 | `error_code`、`error_message_safe`、`retryable`、`failed_stage` |

**按钮**
- 取消任务：确认弹窗说明任务可能在当前模型请求结束后停止；调用 cancel。
- 重试：失败且 `retryable=true` 时显示；弹窗确认重试策略，调用 retry。
- 查看生成卡片：完成后跳转知识卡片列表并带 task filter。
- 查看书籍：跳转书籍详情。
- 刷新：重新获取详情；实时进度使用 SSE，断线回退轮询。

**API**
- `GET /distill-tasks/{task_id}`
- `GET /distill-tasks/{task_id}/stages`
- `GET /distill-tasks/{task_id}/logs?cursor=&limit=`
- `GET /distill-tasks/{task_id}/events`（SSE）
- `GET /distill-tasks/{task_id}/outputs`
- `POST /distill-tasks/{task_id}/cancel`
- `POST /distill-tasks/{task_id}/retry`

**权限**：仅任务所属 Workspace 有权成员；日志与输出仍按私人空间授权。Worker 队列消息只带 task ID，Worker 从 DB 重新加载并校验归属。API 不返回模型原始请求/响应全文，除非专门的受控调试流程获批。

## A4. 我的知识卡片 `cards`

**字段**：`card_id`、`title`、`card_type`（概念/方法/实践/事实）、`summary`、`tags[]`、`status`（draft/formal/archived）、`source_book_title`、`source_task_id`、`updated_at`、`version`。

**按钮**
- 新建卡片：弹窗字段 `title`、`card_type`、`body_markdown`、`tags`、`trigger`、`source_refs`。
- 编辑：进入卡片编辑页/弹窗；保存时提交 `version`。
- 申请共享：打开共享申请弹窗，展示当前卡片版本和共享风险提示。
- 归档/删除：确认后软删除或归档。

**API**
- `GET /private/cards?q=&status=&card_type=&cursor=&limit=`
- `POST /private/cards`
- `GET /private/cards/{card_id}`
- `PATCH /private/cards/{card_id}`
- `POST /private/cards/{card_id}/archive`
- `POST /private/cards/{card_id}/share-submissions`

**权限**：`card:read/write/share`；卡片、证据和来源必须处于同一授权 Workspace。共享提交不能把私人文件对象 URL 复制给审核员。

## A5. 知识检索 `search`

**检索输入字段**
- `query`：必填，1–2000 字符。
- `scope`：`private/shared/combined`。
- `mode`：`hybrid/fulltext/vector`。
- `filters`：卡片类型、标签、来源书籍、时间范围（可选）。
- `limit`：默认 10，最大 50。

**结果字段**：`result_id`、`resource_type`、`card_id/shared_card_id`、`title`、`summary`、`scope`、`score`、`matched_fields[]`、`matched_snippets[]`、`source_labels[]`、`created_at`、`permission_label`。

**按钮**
- 开始检索：校验 query 后 POST 搜索。
- 查看详情：进入 A5.1，传递 `result_id`/资源 ID；详情 API 再次授权，不信任检索结果 ID。
- 收藏：仅私人检索结果可收藏；共享结果可加入个人收藏。
- 切换范围/模式：重新提交检索，不复用上次未授权结果。

**API**
- `POST /search` 请求体 `{query, scope, mode, filters, limit}`
- `GET /search/results/{result_id}`（可选；也可直接请求资源详情）
- `POST /me/favorites` / `DELETE /me/favorites/{favorite_id}`

**权限与安全**
- `private` 查询只在当前用户授权 Workspace 内执行。
- `shared` 查询只检索 `published` 且当前用户可见的共享卡片。
- `combined` 在数据库层分别执行授权查询后合并排序。
- 禁止先全库向量 Top-K 再过滤；禁止在结果摘要、命中片段、分数中泄露无权数据。

## A5.1 检索结果详情 `searchDetail`

**字段**：`result_id`、`title`、`summary`、`scope`、`card_type`、`body_excerpt`、`match_score`、`match_method`、`matched_fields[]`、`evidence[]`（来源标题、章节、页码/段落、证据类型、核验状态）、`related_cards[]`、`source_access`。

**按钮**
- 打开知识卡片：私人结果跳私人卡片详情；共享结果跳共享知识详情。
- 收藏/取消收藏：更新当前用户收藏关系。
- 复制引用：仅复制允许展示的引用元数据和短摘录。
- 反馈结果：弹窗填写反馈类型、说明；不改变原知识内容。

**API**
- `GET /private/cards/{card_id}` 或 `GET /shared/cards/{shared_card_id}`
- `POST /search/feedback`
- `POST /me/favorites`

**权限**：详情再次执行源资源授权。若源资源已撤回/删除/失权，返回 404 或 `RESULT_NO_LONGER_AVAILABLE`，不能保留旧摘要供访问。

## A6. 共享知识库列表 `shared`

**字段**：`shared_card_id`、`title`、`summary`、`card_type`、`tags[]`、`publisher_display_name`（脱敏策略）、`published_version`、`published_at`、`evidence_count`。

**按钮**
- 查看详情：进入 A6.1。
- 搜索/筛选：仅查已发布且有效共享版本。
- 收藏：保存到当前用户收藏。

**API**
- `GET /shared/cards?q=&card_type=&tag=&cursor=&limit=`
- `GET /shared/categories`

**权限**：普通用户、审核员、按需授权的管理员可读 `published` 状态。不得返回发布者私人 `workspace_id`、`source_card_id`、原始文件对象键。

## A6.1 共享知识详情 `sharedDetail`

**字段**：共享 ID、标题、摘要、正文 Markdown、类型、标签、版本、发布者展示名、发布时间、审核状态、来源说明、证据定位、版本摘要、可见范围。

**按钮**
- 复制引用：复制共享知识引用标识、标题、版本、链接；不复制未授权长篇原文。
- 反馈内容问题：弹窗字段 `feedback_type`（错误/版权/隐私/重复/其他）、`description`、可选证据。
- 收藏：添加个人收藏。
- 版本记录：读取公开给用户的版本摘要；旧版是否可见由平台策略决定。

**API**
- `GET /shared/cards/{shared_card_id}`
- `GET /shared/cards/{shared_card_id}/versions`
- `POST /shared/cards/{shared_card_id}/feedback`
- `POST /me/favorites`

**权限**：仅发布有效版本；撤回后详情、检索、缓存、公开链接均不可继续返回正文。审核内部意见不向普通用户暴露。

## A7. 我的共享申请 `submissions`

**字段**：`submission_id`、`source_card_title`、`submitted_at`、`status`、`risk_check_status`、`reviewer_comment`（本人可见）、`published_shared_card_id`。

**状态**：`draft` → `pending_auto_check` → `pending_review` → `approved` / `returned` / `rejected` / `withdrawn`。

**按钮**
- 查看申请：查看提交快照、状态、审核意见。
- 撤回申请：仅待审核状态可撤回；弹窗填写原因。
- 重新提交：`returned` 状态允许基于新卡片版本重新提交，创建新的 submission，不覆盖旧审核历史。

**API**
- `GET /share-submissions/mine`
- `GET /share-submissions/{submission_id}`
- `POST /share-submissions/{submission_id}/withdraw`
- `POST /private/cards/{card_id}/share-submissions`

**权限**：提交者本人可读本人申请；不能访问其他用户申请。审核员通过独立审核 API 访问快照。

## A8. 导入与导出 `exports`

**字段**：`job_id`、`job_type`、`format`、`scope`、`status`、`progress`、`created_at`、`expires_at`、`file_size_bytes`。

**按钮/弹窗**
- 创建导出：选择范围（书籍/卡片/整个私人空间）、格式（Markdown/ZIP/JSON）、是否包含证据定位；默认不导出原始文件。
- 下载：完成后申请短时下载 URL。
- 导入：上传 Markdown/ZIP，先预检并返回新增/更新/冲突报告；用户确认后写入。
- 取消/删除导出：确认后取消或清除导出文件。

**API**
- `POST /exports`
- `GET /exports/{job_id}`
- `GET /exports/{job_id}/download-url`
- `POST /imports/preview`
- `POST /imports/commit`
- `POST /exports/{job_id}/cancel`

**权限**：导出内容只包含当前用户有权访问的私人资源；共享资源单独按可见规则导出。不得混入其他用户数据。对象 URL 短时有效。

## A9. 账号与配额 `settings`

**字段**：`user_id`、`display_name`、`email`、`mfa_enabled`、`login_methods[]`、`workspace_quota`、`storage_used_bytes`、`token_usage`、`concurrency_limit`、`api_tokens[]`（只显示 token 前缀和末次使用时间）。

**按钮**
- 编辑资料：修改显示名；邮箱变更需验证新邮箱。
- 修改密码：走身份服务验证旧密码/MFA。
- 配额查看：只读；超限时显示原因和申请入口。
- 撤销 API Token：二次确认，立即撤销并写审计。
- 注销账号：强验证、明确数据处理和保留策略，首期可不开放自助执行。

**API**
- `GET /me`
- `PATCH /me/profile`
- `POST /auth/password/change`
- `GET /me/quotas`
- `GET /me/api-tokens`
- `DELETE /me/api-tokens/{token_id}`

**权限**：仅本人；不得读取密码哈希、MFA 秘钥或完整 token。

---

# B. 内容审核员端

## B1. 审核概览 `reviewHome`

**字段**：待审核数量、本人处理中数量、今日已审核数量、退回数量、平均处理时长、近期审核记录。

**按钮**：进入审核队列、查看审核记录；点击统计卡片带筛选条件跳转。

**API**：`GET /reviewer/dashboard`、`GET /reviewer/recent-reviews`。

**权限**：`review:dashboard:read`；统计只覆盖该审核员有权查看的审核池，不展示私人空间信息。

## B2. 共享审核队列 `queue`

**列表字段**：`submission_id`、`title`、`publisher_display_name`、`card_type`、`submitted_at`、`risk_status`、`evidence_count`、`status`、`assigned_reviewer`。

**筛选**：待分配/待审核/处理中/已完成；风险等级；卡片类型；提交时间。

**按钮**：查看详情；领取审核（若采用抢单模式）；释放任务（需原因）；批量操作首期不建议开放。

**API**
- `GET /review/submissions?status=&risk_level=&cursor=&limit=`
- `POST /review/submissions/{id}/claim`
- `POST /review/submissions/{id}/release`

**权限**：`review:queue:read/claim`。队列 API 仅返回提交快照，不返回 `source_workspace_id` 以外的私人数据；最好连 `source_workspace_id` 都不返回前端。

## B2.1 审核任务详情 `queueDetail`

**字段**
- 提交信息：`submission_id`、提交者展示名、提交时间、卡片类型、提交版本。
- 快照正文：`snapshot.title`、`summary`、`body_markdown`、`tags`、`scope`。
- 来源证据：来源书目信息、章节/页码/段落定位、引用长度、授权说明；不包含可下载原文件链接。
- 自动检查：隐私风险、密钥风险、版权风险、重复检测、证据完整度、风险结论。
- 审核检查项：准确性、证据可定位、隐私密钥、版权、分类与适用范围。
- 审核历史：操作人、动作、意见、时间。

**按钮与弹窗**
- 通过并发布：弹窗显示“将创建独立共享快照并加入共享索引”；意见可选；提交后不可重复审核。
- 退回修改：意见必填，至少指出需修改项；提交后申请状态 `returned`。
- 拒绝发布：拒绝原因必填；高风险内容可要求二次确认。
- 导出审核记录：仅导出该提交审核元数据和必要快照，需有权限并审计。

**API**
- `GET /review/submissions/{submission_id}`
- `GET /review/submissions/{submission_id}/evidence`
- `POST /review/submissions/{submission_id}/approve`
- `POST /review/submissions/{submission_id}/return`
- `POST /review/submissions/{submission_id}/reject`
- `GET /review/submissions/{submission_id}/history`

**审核状态流转**

```text
pending_auto_check -> pending_review -> in_review
                                      |-> approved -> shared snapshot published
                                      |-> returned -> submitter revises -> new submission
                                      |-> rejected
                                      |-> withdrawn (submitter withdraws before decision)
```

**权限**：审核员仅访问提交快照。通过时后端在一个事务中锁定 submission、检查当前状态、创建 `shared_card` 新版本、写审核记录、更新 submission；事务提交后通过 Outbox 异步更新索引/缓存。不得通过源卡片 ID 读取私人正文。

## B3. 审核记录 `reviewHistory`

**字段**：`review_event_id`、`submission_id`、`title`、`decision`、`reviewer_comment`、`reviewed_at`、`shared_card_id`。

**按钮**：查看记录详情；按结论/时间筛选；导出需权限控制。

**API**：`GET /review/history?decision=&from=&to=&cursor=&limit=`、`GET /review/history/{event_id}`。

**权限**：审核员只能读取本人执行或被授权审核组的记录；系统管理员可按治理权限读取元数据；审计员只读审计事件。

---

# C. 系统管理员端

## C1. 管理总览 `adminHome`

**字段**：用户总数/活跃用户、Workspace 数、共享知识发布数、待审核数、任务状态统计、模型调用用量、关键配置告警。

**API**：`GET /admin/dashboard`。

**权限**：`admin:dashboard:read`；统计聚合，不返回私人内容正文。

## C2. 用户管理列表 `users`

**列表字段**：`user_id`、`display_name`、`email_masked`、`role_codes[]`、`status`、`workspace_count`、`created_at`、`last_login_at`。

**筛选**：状态、角色、创建时间、关键词。

**按钮/弹窗**
- 添加用户：字段 `display_name`、`email`、`initial_role`、`invite_method`；提交创建用户并发邀请，不在页面设置可长期使用的明文密码。
- 查看详情：进入 C2.1。
- 编辑：修改显示名、邮箱（需验证）、角色、账号状态；角色变更显示权限影响摘要并二次确认。
- 重置密码：重置方式（一次性链接/临时密码）、原因或工单号；默认发送一次性链接；临时密码必须强制首次修改且不能在日志中记录。
- 禁用/启用：确认影响，包括撤销会话、Token、阻止新登录；禁用不自动删除数据。
- 重置 MFA：高风险二次验证，记录原因；不返回 MFA 秘钥。

**API**
- `GET /admin/users?q=&status=&role=&cursor=&limit=`
- `POST /admin/users`
- `GET /admin/users/{user_id}`
- `PATCH /admin/users/{user_id}`
- `POST /admin/users/{user_id}/password-reset`
- `POST /admin/users/{user_id}/disable`
- `POST /admin/users/{user_id}/enable`
- `POST /admin/users/{user_id}/mfa-reset`

**权限**：`admin:user:read/create/update/disable/password_reset/mfa_reset`。禁止管理员读取或设置用户当前密码；用户角色变更不得把最后一个系统管理员降权；高权限角色分配可要求双人审批。

## C2.1 用户管理详情 `userDetail`

**字段**：`user_id`、`display_name`、`email`（按管理策略显示）、`status`、`created_at`、`last_login_at`、`login_methods`、`mfa_enabled`、`role_assignments[]`、`workspace_count`、`risk_event_count`、`session_count`。

**操作**：编辑资料/角色、重置密码、重置 MFA、禁用/启用、查看账号操作审计。

**API**：复用 C2 接口；补充 `GET /admin/users/{id}/sessions`、`GET /admin/users/{id}/audit-events`、`POST /admin/users/{id}/sessions/revoke`。

**权限**：仅身份和账号管理元数据；不显示用户书籍、卡片正文、原始文件和私人任务产物。

## C3. 工作空间管理列表 `workspaces`

**字段**：`workspace_id`、`name`、`workspace_type`、`owner_display_name`、`status`、`member_count`、`resource_counts`、`storage_used_bytes`、`storage_quota_bytes`、`updated_at`。

**按钮**：查看元数据、按所有者/状态筛选、导出元数据（脱敏）。

**API**：`GET /admin/workspaces?q=&status=&owner_id=&cursor=&limit=`。

**权限**：只返回管理所需元数据，不返回私人正文。

## C3.1 工作空间元数据详情 `workspaceDetail`

**字段**
- 基础：`workspace_id`、`name`、`type`、`owner_user_id`、`owner_display_name`、`created_at`、`status`、`region`。
- 隔离：RLS 状态、对象存储策略标识（不含密钥）、数据保留策略。
- 资源统计：书籍数、文件数、任务数、卡片数、导出数、存储量、最近活动时间。
- 配额：存储额度、任务并发、月 Token 额度、单文件上限。
- 成员：`user_id`、展示名、成员角色、状态、加入时间（首期私人空间通常 1 人）。

**按钮/弹窗**
- 导出元数据：生成脱敏 JSON；不得包含正文、对象键、密钥。
- 成员与授权：查看成员授权记录；修改成员权限必须校验 Workspace 所有权和审批策略。
- 调整配额：字段 `storage_quota_bytes`、`monthly_token_quota`、`concurrency_limit`、`reason`；超过平台上限需拒绝或审批。
- 暂停/恢复空间：填写原因；暂停后阻止新写入/新任务，读取策略由产品确定；恢复需记录审计。

**API**
- `GET /admin/workspaces/{workspace_id}/metadata`
- `GET /admin/workspaces/{workspace_id}/members`
- `GET /admin/workspaces/{workspace_id}/quota`
- `PATCH /admin/workspaces/{workspace_id}/quota`
- `POST /admin/workspaces/{workspace_id}/suspend`
- `POST /admin/workspaces/{workspace_id}/resume`
- `POST /admin/workspaces/{workspace_id}/metadata-export`

**权限**：`admin:workspace:metadata_read/quota_update/suspend/resume`。严禁返回 `body_markdown`、`text_content`、解析全文、预签名 URL、对象存储凭证。

## C4. 共享审核管理

管理员菜单中的 `queue` 是审核治理入口，与审核员队列复用列表组件，但可拥有审核分配/查看全局状态等额外治理权限。管理员是否能直接作出审核结论，应通过独立权限 `share:review:decide` 控制，不应因 `admin` 角色默认获得。

**API**：复用 `/review/submissions`，额外提供 `GET /admin/review/metrics`、`POST /admin/review/submissions/{id}/assign`。

## C5. 共享知识管理列表 `sharedAdmin`

**字段**：`shared_card_id`、`title`、`publisher_display_name`、`current_version`、`status`、`submission_id`、`published_at`、`index_status`、`feedback_count`。

**按钮**：查看详情、搜索/筛选、批量重建索引（建议异步、限速）；下架/撤回需进入详情执行并填写原因。

**API**：`GET /admin/shared-cards?q=&status=&index_status=&cursor=&limit=`。

**权限**：`admin:shared:read/manage`；列表只展示已发布快照内容的治理元数据，内容读取权限应单独授予。

## C5.1 共享知识管理详情 `sharedManageDetail`

**字段**：共享资源 ID、标题、摘要、当前版本、发布者展示名、发布时间、关联 submission、审核人/审核时间、状态、索引状态、缓存状态、版本列表、反馈统计。

**按钮/弹窗**
- 编辑分类/标签：仅修改共享快照元数据；提交 `version`，不可更改审核正文。若要改正文，必须新建版本并重新审核。
- 发起复核：填写原因、风险类型、是否临时隐藏；创建复核工单。
- 撤回发布：填写原因、处理范围（当前版本/全部版本）；二次确认；撤回后立即使检索索引、缓存、链接失效。
- 重建索引：选择当前版本/全部有效版本；创建异步索引任务。
- 查看版本与审核历史：只读。

**API**
- `GET /admin/shared-cards/{shared_card_id}`
- `GET /admin/shared-cards/{shared_card_id}/versions`
- `PATCH /admin/shared-cards/{shared_card_id}/metadata`
- `POST /admin/shared-cards/{shared_card_id}/review-cases`
- `POST /admin/shared-cards/{shared_card_id}/revoke`
- `POST /admin/shared-cards/{shared_card_id}/reindex`

**状态**：`published` → `under_review`（可选临时隐藏）→ `published`（复核通过）或 `revoked`；索引状态独立为 `pending/indexing/indexed/failed`。

**权限**：撤回/下架、元数据修改、重建索引均要求 `admin:shared:*` 对应细粒度权限并写审计。撤回必须通过 Outbox 可靠触发向量索引、全文索引、缓存、CDN/公开链接清理；失败必须重试并告警。

## C6. 模型与配额 `models`

**字段**：模型供应商、模型别名、能力标签、启用状态、超时、重试策略、并发上限、Token 单价/成本参数、用户/空间配额策略。密钥只允许写入密钥管理系统，列表不回显。

**按钮**：新增/编辑模型配置、启停、测试连接、调整默认路由、调整配额。密钥更新仅支持“替换”，不显示原值。

**API**：`GET/POST /admin/model-profiles`、`PATCH /admin/model-profiles/{id}`、`POST /admin/model-profiles/{id}/test`、`GET/PATCH /admin/quota-policies`。

**权限**：`admin:model:manage`；模型密钥不可通过 GET 返回；所有配置变更审计。

## C7. 平台任务管理列表 `adminTasks`

**字段**：`task_id`、`task_type`、`workspace_ref_masked`、`status`、`queue_name`、`worker_id`、`created_at`、`started_at`、`duration_ms`、`error_code`。

**按钮**：查看详情、筛选状态/队列/任务类型；重试/取消必须根据任务类型和状态控制。

**API**：`GET /admin/tasks?status=&queue=&task_type=&cursor=&limit=`。

**权限**：管理员查看业务治理所需任务元数据；正文、提示词、产物内容不返回。取消/重试权限独立。

## C7.1 平台任务详情 `adminTaskDetail`

**字段**：任务 ID、类型、脱敏 Workspace 引用、状态、Worker、队列、执行耗时、重试次数、阶段时间线、错误码、脱敏日志、Trace ID、资源用量。

**按钮**：导出脱敏日志、重试、取消、查看 Worker 指标、创建故障工单。

**API**
- `GET /admin/tasks/{task_id}`
- `GET /admin/tasks/{task_id}/stages`
- `GET /admin/tasks/{task_id}/logs`
- `POST /admin/tasks/{task_id}/retry`
- `POST /admin/tasks/{task_id}/cancel`
- `GET /admin/workers/{worker_id}/metrics`

**权限**：管理员只操作被授权任务类型。日志字段经过脱敏；不返回原文、模型密钥、完整 prompt/response、对象存储路径。运维任务控制权限与管理员业务管理权限分开。

## C8. 审计与操作记录 `audit`

**字段**：`event_id`、`actor_id`、`actor_role`、`action`、`resource_type`、`resource_id_masked`、`result`、`ip_masked`、`request_id`、`created_at`、`reason`。

**按钮**：搜索、按动作/结果/时间筛选、查看事件详情、导出（受控）。

**API**：`GET /admin/audit-events`、`GET /admin/audit-events/{event_id}`、`POST /admin/audit-exports`。

**权限**：系统管理员仅查看平台管理职责范围内的事件；安全审计员有更完整只读范围。不可修改/删除审计事件。

---

# D. 运维管理员端

## D1. 运行总览 `opsHome`

**字段**：队列积压、运行中任务、失败任务、Worker 在线数、API 成功率、数据库/Redis/对象存储健康摘要、近期告警。

**按钮**：跳转任务队列、服务健康、备份状态；刷新数据。

**API**：`GET /ops/overview`。

**权限**：`ops:overview:read`；不返回用户内容。

## D2. 任务队列 `adminTasks`（ops 视图）

**字段**：队列名称、待处理数、运行中数、失败数、最老任务等待时长、消费者数、Worker 心跳、重试数。

**按钮**：查看队列详情、暂停/恢复消费（高风险，建议仅值班负责人）、重试死信任务（必须按 task ID 逐条确认）、查看任务详情。

**API**
- `GET /ops/queues`
- `GET /ops/queues/{queue_name}`
- `POST /ops/queues/{queue_name}/pause`
- `POST /ops/queues/{queue_name}/resume`
- `POST /ops/dead-letter/{task_id}/requeue`

**权限**：`ops:queue:read/control/requeue`；暂停队列、批量重入队需二次确认和审计。队列查看只返回任务元数据。

## D3. 平台任务详情 `adminTaskDetail`（ops 视图）

**额外字段**：`queue_name`、`worker_id`、`heartbeat_at`、`attempt_no`、`retryable`、`resource_metrics`、`trace_id`、`sanitized_log_excerpt`。

**按钮**：查看 Worker 指标、导出脱敏日志、取消任务、重试任务、创建故障工单。

**API**：复用 C7.1，运行操作改用 `/ops/tasks/{task_id}/...`，避免管理员和运维权限混用。

**权限**：运维只拥有运行控制权限，不拥有私人知识内容读取权。Worker 诊断接口仅返回 CPU、内存、队列、心跳和错误摘要。

## D4. 服务健康列表 `health`

**字段**：`service_id`、`service_name`、`status`、`availability_30d`、`p95_latency_ms`、`error_rate`、`last_check_at`、`active_alert_count`。

**按钮**：查看详情、刷新检查、按服务状态筛选。

**API**：`GET /ops/services/health`。

**权限**：`ops:health:read`。

## D4.1 服务健康详情 `healthDetail`

**字段**
- 服务基本信息：服务名、环境、版本、部署实例数、最近部署时间。
- 状态：`healthy/degraded/unhealthy/unknown`、最近探测时间、连续失败次数。
- 指标：成功率、P50/P95/P99 延迟、错误率、CPU、内存、连接数、队列积压。
- 依赖：PostgreSQL、Redis、MinIO、Model Gateway 等依赖状态。
- 检查记录：探测时间、结果、耗时、错误摘要。
- 告警：告警规则、阈值、触发时间、确认人、恢复时间。

**按钮**
- 立即检查：发起单次健康探测；避免前端高频点击，服务端限流。
- 查看日志：跳日志检索，默认脱敏和时间范围限制。
- 资源趋势：选择时间范围（15m/1h/24h/7d）。
- 告警规则：只读查看规则；修改规则需独立配置权限。
- 创建故障工单：字段 `severity`、`summary`、`description`、`service_id`。

**API**
- `GET /ops/services/{service_id}/health`
- `POST /ops/services/{service_id}/health-checks`
- `GET /ops/services/{service_id}/metrics?from=&to=&step=`
- `GET /ops/services/{service_id}/dependencies`
- `GET /ops/services/{service_id}/alerts`
- `GET /ops/services/{service_id}/logs`（脱敏）
- `POST /ops/incidents`

**权限**：运维管理员只访问运行指标与脱敏日志；不得返回请求正文、用户文档、模型 prompt/response、密钥、Cookie、Authorization Header。

## D5. 备份状态 `backups`

**字段**：备份对象（PostgreSQL/MinIO/Git 归档）、最近成功时间、备份大小、保留策略、校验状态、异地副本状态、最近恢复演练。

**按钮**：查看详情、触发备份（如允许）、验证备份、恢复演练。生产恢复必须走审批/变更窗口，不允许普通页面直接覆盖生产数据。

**API**：`GET /ops/backups`、`GET /ops/backups/{backup_id}`、`POST /ops/backups/{backup_id}/verify`、`POST /ops/restore-drills`。

**权限**：`ops:backup:read/verify/restore_drill`；真实恢复操作需要额外审批和双人复核。

---

# E. 安全审计员端

## E1. 审计概览 `auditHome`

**字段**：近期敏感操作数、失败授权数、角色变更数、受控访问数、异常登录数、审计事件趋势。

**API**：`GET /audit/dashboard`。

**权限**：只读；聚合数据按审计范围返回。

## E2. 安全审计事件 `audit`

**字段**：`event_id`、`actor_id_masked`、`actor_role`、`action`、`resource_type`、`resource_id_masked`、`result`、`reason`、`request_id`、`ip_masked`、`created_at`。

**筛选**：操作者、动作、资源类型、成功/失败、时间范围、风险级别。

**按钮**：查看事件、导出审计报告（受控）；不可编辑、删除事件。

**API**：`GET /audit/events`、`GET /audit/events/{event_id}`、`POST /audit/exports`。

**权限**：`audit:event:read/export`；导出需记录导出人、条件、文件哈希和下载事件。

## E3. 受控访问记录 `accessReview`

**字段**：`access_request_id`、申请人、审批人、访问对象类型/脱敏 ID、访问理由、工单号、批准范围、开始/结束时间、访问结果、审计链路。

**按钮**：查看访问记录、查看审批链、导出报告；安全审计员只读，不在此页面直接批准访问。

**API**：`GET /audit/controlled-access`、`GET /audit/controlled-access/{id}`、`GET /audit/controlled-access/{id}/events`。

**权限**：`audit:controlled_access:read`；内容访问需另行申请、审批、限时授权，不能因审计员可查看记录而获得被访问内容的读取权。

---

## 4. 核心状态机与并发规则

### 4.1 书籍解析状态

```text
uploaded -> queued -> processing -> completed
                            |             
                            +-----------> failed
```

重新解析应创建新的 parse job/version，不覆盖历史解析结果。若重复提交相同文件且 hash 相同，可提示重复文件或复用解析结果，但必须在同一授权 Workspace 内判断。

### 4.2 蒸馏任务状态

```text
created -> queued -> preparing -> parsing -> chunking
                                      -> distilling -> aligning_evidence
                                      -> generating_cards -> completed
任一可取消阶段 -> cancel_requested -> cancelled
任一执行阶段 -> failed -> retry（创建新 attempt 或新 task）
```

- `progress` 为 0–100；由服务端阶段权重计算，不接受客户端直接写入。
- `completed/failed/cancelled` 为终态，不允许原任务直接恢复执行。
- 重试必须记录 `parent_task_id` 或 `attempt_no`。
- SSE 事件应包含 `event_id`、`task_id`、`status`、`progress`、`stage`、`occurred_at`；断线可用 `Last-Event-ID` 补发。

### 4.3 共享申请与发布状态

```text
submitted -> pending_auto_check -> pending_review -> in_review
                                                    |-> approved -> published snapshot
                                                    |-> returned -> new submission
                                                    |-> rejected
                                                    |-> withdrawn
published -> under_review -> published / revoked
```

通过审核必须保证共享快照、审核事件和状态变更原子一致。搜索索引、缓存更新使用 Transactional Outbox 异步处理。撤回后先将共享资源标记不可见，再异步清理索引和缓存；清理失败必须重试并告警。

### 4.4 用户账号状态

```text
invited -> active -> disabled
              |       |
              +-> locked
locked -> active（验证/管理员解锁）
disabled -> active（管理员启用）
```

- 禁用账号立即撤销登录会话和个人 API Token。
- 密码重置不等于账号启用；被禁用账号不能凭重置链接登录。
- 角色变更应刷新权限缓存和会话授权上下文。

### 4.5 Workspace 状态

`active -> suspended -> active`；暂停后拒绝新写入和新任务。读取是否允许由策略明确配置；不能仅在 UI 上改变状态。

### 4.6 服务健康状态

`healthy/degraded/unhealthy/unknown` 由监控规则计算。单次探测失败不必立即判定 unhealthy，可按连续失败次数和时间窗口计算；规则阈值由配置中心管理。

---

## 5. 建议 API 汇总（按资源域）

| 资源域 | 方法 | 路径 | 说明 |
|---|---|---|---|
| Dashboard | GET | `/dashboard/summary` | 用户工作台摘要 |
| Books | GET/POST | `/workspaces/{wid}/books` | 书籍列表/创建 |
| Books | GET/PATCH | `/books/{bid}` | 书籍详情/更新 |
| Upload | POST | `/books/{bid}/uploads` | 上传会话 |
| Upload | POST | `/uploads/{uid}/complete` | 完成上传 |
| Parse | POST | `/books/{bid}/parse-jobs` | 重新解析 |
| Distill | GET/POST | `/workspaces/{wid}/distill-tasks` | 任务列表/创建 |
| Distill | GET | `/distill-tasks/{tid}` | 任务详情 |
| Distill | GET | `/distill-tasks/{tid}/events` | SSE 进度 |
| Distill | POST | `/distill-tasks/{tid}/cancel` | 取消任务 |
| Distill | POST | `/distill-tasks/{tid}/retry` | 重试任务 |
| Private Cards | GET/POST | `/private/cards` | 私人卡片列表/创建 |
| Private Cards | GET/PATCH | `/private/cards/{cid}` | 卡片详情/更新 |
| Search | POST | `/search` | 私人/共享/混合检索 |
| Shared | GET | `/shared/cards` | 共享列表 |
| Shared | GET | `/shared/cards/{sid}` | 共享详情 |
| Submission | POST | `/private/cards/{cid}/share-submissions` | 申请共享 |
| Submission | GET | `/share-submissions/mine` | 我的申请 |
| Review | GET | `/review/submissions` | 审核队列 |
| Review | POST | `/review/submissions/{id}/approve` | 通过发布 |
| Review | POST | `/review/submissions/{id}/return` | 退回 |
| Review | POST | `/review/submissions/{id}/reject` | 拒绝 |
| Admin Users | GET/POST | `/admin/users` | 用户列表/创建 |
| Admin Users | PATCH | `/admin/users/{id}` | 用户编辑 |
| Admin Users | POST | `/admin/users/{id}/password-reset` | 重置密码 |
| Admin Users | POST | `/admin/users/{id}/disable` | 禁用账号 |
| Admin Users | POST | `/admin/users/{id}/enable` | 启用账号 |
| Workspaces | GET | `/admin/workspaces` | 空间列表 |
| Workspaces | GET | `/admin/workspaces/{id}/metadata` | 空间元数据 |
| Workspaces | PATCH | `/admin/workspaces/{id}/quota` | 调整配额 |
| Shared Admin | GET | `/admin/shared-cards` | 共享知识治理列表 |
| Shared Admin | POST | `/admin/shared-cards/{id}/revoke` | 撤回发布 |
| Admin Tasks | GET | `/admin/tasks` | 平台任务列表 |
| Ops Queue | GET | `/ops/queues` | 队列概览 |
| Ops Health | GET | `/ops/services/health` | 服务健康列表 |
| Ops Health | GET | `/ops/services/{id}/health` | 服务健康详情 |
| Audit | GET | `/audit/events` | 安全审计事件 |
| Audit | GET | `/audit/controlled-access` | 受控访问记录 |
| Exports | POST | `/exports` | 创建导出任务 |
| Imports | POST | `/imports/preview` | 导入预检 |
| Imports | POST | `/imports/commit` | 确认导入 |

---

## 6. 数据模型与字段约束建议

在 V3.0 既有模型基础上，建议补充以下表/字段，供页面字段落库和状态审计使用：

| 表 | 关键字段 | 说明 |
|---|---|---|
| `users` | `id, username, email, password_hash, status, created_at, last_login_at` | 身份信息；密码哈希不可返回 |
| `user_roles` | `user_id, role_code, granted_by, granted_at` | 支持多角色及授权审计 |
| `workspaces` | `id, owner_user_id, name, type, status, quota_json` | 私人/团队空间 |
| `workspace_members` | `workspace_id, user_id, role, status` | 空间成员授权 |
| `books` | `id, workspace_id, title, author, metadata_json, status, version` | 书籍元数据 |
| `source_files` | `id, workspace_id, book_id, object_key, filename, mime_type, size_bytes, sha256, parse_status` | 私有文件对象引用 |
| `parse_jobs` | `id, workspace_id, book_id, status, progress, error_code, version` | 解析任务 |
| `distill_tasks` | `id, workspace_id, book_id, created_by, status, progress, config_json, error_code, parent_task_id` | 蒸馏任务 |
| `task_stages` | `id, task_id, stage_code, status, started_at, ended_at, metrics_json` | 阶段时间线 |
| `task_logs` | `id, task_id, level, message_safe, trace_id, created_at` | 脱敏日志 |
| `knowledge_cards` | `id, workspace_id, title, body_markdown, card_type, status, version, content_hash` | 私人卡片权威记录 |
| `card_evidence` | `id, workspace_id, card_id, source_chunk_id, locator_json, quote_text` | 私人证据定位 |
| `share_submissions` | `id, source_card_id, submitted_by, snapshot_json, status, reviewer_id, version` | 独立提交快照 |
| `review_events` | `id, submission_id, reviewer_id, decision, comment, created_at` | 审核历史不可覆盖 |
| `shared_cards` | `id, submission_id, title, body_markdown, published_version, status, published_at` | 共享发布快照 |
| `shared_card_revisions` | `id, shared_card_id, version, snapshot_json, content_hash` | 共享版本历史 |
| `audit_events` | `id, actor_id, action, resource_type, resource_id, result, metadata_json, created_at` | 安全审计事件 |
| `controlled_access_requests` | `id, requester_id, approver_id, reason, scope_json, expires_at, status` | 受控访问审批 |
| `outbox_events` | `id, aggregate_type, aggregate_id, event_type, payload, published_at` | 索引/缓存异步一致性 |

约束：私人业务表必须包含 `workspace_id`；外键关联需避免跨 Workspace 误关联；RLS 对私人表强制生效；应用数据库角色不能绕过 RLS；连接池每事务设置并清理用户上下文。

---

## 7. 前后端联调约定

### 7.1 接口联调顺序

1. 身份认证：登录、登出、`GET /auth/me`、角色/权限列表。
2. Workspace：当前用户空间列表、空间上下文切换、权限验证。
3. 书籍上传：创建书籍、创建上传会话、直传对象存储、完成上传、解析状态。
4. 蒸馏任务：创建、列表、详情、SSE、取消、失败重试。
5. 私人卡片：列表、详情、编辑、证据、共享申请。
6. 检索：private/shared/combined 三种 scope 的隔离测试。
7. 审核：队列、详情快照、通过/退回/拒绝、共享快照生成。
8. 管理：用户管理、密码重置、Workspace 元数据、共享治理、平台任务。
9. 运维：队列、Worker、服务健康、备份状态。
10. 审计：敏感事件、受控访问链路、导出。

### 7.2 前端统一响应处理

- `401`：清除本地会话并跳登录。
- `403`：显示无权操作，不重试。
- `404`：显示资源不存在或无权访问。
- `409`：提示状态/版本冲突，重新加载后处理。
- `422`：将字段级错误映射到表单。
- `429`：显示配额/限流信息和 `Retry-After`。
- `5xx`：展示 request_id，提供安全重试。

### 7.3 乐观锁

书籍、卡片、用户、Workspace 配额、共享元数据等更新接口使用 `version` 或 `ETag`。前端提交 `If-Match`。版本不一致返回 `409 VERSION_CONFLICT`，响应包含当前版本号（不返回无权字段）。

### 7.4 异步任务

创建导入、导出、解析、蒸馏、索引、重建索引、备份验证任务均立即返回 `job_id/task_id`。前端统一使用 SSE 或轮询：

- SSE：`GET /{resource}/{id}/events`，支持断线恢复。
- 轮询：初期 2–5 秒，进入终态后停止；服务端限流。
- 任务结果通过详情 API 读取，不把大文件或完整正文塞进事件流。

### 7.5 审计字段

敏感写接口统一接受 `reason`、`ticket_id`（适用时）；服务端自动记录 actor、角色、资源、前后状态摘要、IP/设备摘要、request_id、时间和结果。客户端不能指定 actor。

---

## 8. 安全验收与测试用例

### 8.1 多用户隔离

- 用户 A 访问用户 B 的 book/task/card/workspace ID：返回 404/403，且响应不泄露标题、摘要、状态、文件大小。
- 用户 A 修改请求体中的 `workspace_id` 为 B：拒绝。
- 用户 A 使用 B 的短时下载 URL：过期/签名校验失败，不能下载。
- 连接池连续处理 A、B 请求：RLS 上下文不串号。
- 搜索 private/combined：B 的内容不能影响 A 的 Top-K、分数、摘要、结果总数。
- 导出 A 的 Workspace：压缩包中不存在 B 的资源。

### 8.2 审核隔离

- 审核员可读提交快照，但无法读取提交者 `source_card_id` 对应私人卡片。
- 审核员无法调用书籍下载/解析/任务详情接口读取提交者原始资料。
- 通过审核只创建共享快照；源卡片后续编辑不会修改共享版本。
- 退回、拒绝、通过不可对同一 submission 重复成功执行。

### 8.3 管理员与运维边界

- 系统管理员用户详情不能读取私人书籍正文和知识卡片正文。
- Workspace 元数据导出不包含对象键、正文、解析全文、密钥。
- 运维任务日志不包含 prompt、文档文本、模型 API Key、Cookie、Authorization Header。
- 运维暂停队列/重试任务需独立权限和审计。
- 管理员密码重置不显示现有密码；重置链接一次性、限时、可撤销。

### 8.4 共享撤回与索引一致性

- 撤回后 API 立即不返回共享正文。
- FTS、向量索引、缓存、CDN、公开链接全部最终失效。
- Outbox 失败可重试，失败积压触发告警。
- 共享版本撤回不影响发布者私人源卡片。

### 8.5 操作与审计

- 禁用用户立即撤销会话和 Token。
- 角色变更后旧会话权限刷新或失效。
- 敏感操作缺少 reason/ticket_id 时拒绝。
- 审计事件不可由普通 API 修改/删除。
- 所有导出、下载、重置密码、撤回、配额变更均有审计记录。

---

## 9. 开发任务拆分与交付清单

### 9.1 前端

- [ ] 建立角色权限路由守卫（角色来自 `/auth/me`）。
- [ ] 建立通用列表、分页、筛选、详情布局、确认弹窗、表单校验组件。
- [ ] 实现用户端 A1–A9。
- [ ] 实现审核端 B1–B3。
- [ ] 实现管理员端 C1–C8。
- [ ] 实现运维端 D1–D5。
- [ ] 实现审计端 E1–E3。
- [ ] SSE 进度、断线重连、轮询降级。
- [ ] 统一错误处理、权限拒绝、空状态、加载状态。
- [ ] 对危险操作实现二次确认和操作原因。

### 9.2 后端

- [ ] 身份认证、角色授权、权限策略服务。
- [ ] Workspace 上下文与 PostgreSQL RLS。
- [ ] 私人书籍/文件/解析/下载服务。
- [ ] 异步蒸馏任务、状态机、SSE、重试/取消。
- [ ] 私人卡片、证据和版本管理。
- [ ] 授权检索（FTS + 向量）和结果反馈。
- [ ] 共享申请快照、审核事务、共享版本。
- [ ] 用户管理、密码重置、MFA 重置、会话撤销。
- [ ] Workspace 元数据/配额管理。
- [ ] 共享治理、撤回、索引重建、Outbox。
- [ ] 模型配置与配额策略。
- [ ] 运维队列、健康、备份接口。
- [ ] 审计事件、受控访问审批和审计导出。

### 9.3 联调交付物

- OpenAPI 3.1 文档及可运行 Swagger UI。
- 数据库迁移脚本、RLS 策略脚本、索引脚本。
- 状态机与事件 Schema。
- 前后端共享 TypeScript 类型/JSON Schema。
- RBAC 权限矩阵及 API 权限测试。
- Postman/Bruno 环境与接口用例。
- 多用户隔离自动化测试报告。
- 任务队列与 Outbox 重试/告警测试报告。

---

## 10. 联调冻结项（开发前必须确认）

以下事项原型没有给出完整业务规则，需产品/技术负责人在编码前确认；本规格暂按推荐值描述，不应由开发人员自行猜测：

1. 登录体系：邮箱密码、OIDC/企业 SSO、MFA 的首期组合。
2. Workspace：首期是否严格一用户一私人空间，还是允许用户创建多个空间。
3. 文件限制：允许格式、单文件大小、单空间容量、页数上限。
4. 解析策略：扫描 PDF OCR 是否自动触发、失败重试次数、解析产物保留期限。
5. 蒸馏策略：全书/章节/主题模式的参数结构、模型选择权限、最大并发。
6. 卡片编辑：是否独立页面、Markdown 编辑器能力、证据编辑与引用校验规则。
7. 审核模式：审核员抢单还是管理员分配；管理员是否允许直接审核。
8. 共享撤回：撤回当前版本还是全部版本的默认行为；是否支持临时隐藏。
9. 管理员密码重置：仅一次性链接还是允许临时密码；邮件服务与过期时间。
10. 受控访问：管理员/运维是否存在紧急内容访问机制；审批人、有效期和访问范围。
11. 监控平台：Prometheus/Grafana 或其他系统；日志平台与告警通道。
12. 备份恢复：RPO/RTO、异地备份周期、恢复审批流程。

---

## 附录 A. 前端路由建议

```text
/app
  /dashboard
  /books
  /books/:bookId
  /tasks
  /tasks/:taskId
  /cards
  /cards/:cardId
  /search
  /search/results/:resultId
  /shared
  /shared/:sharedCardId
  /submissions
  /submissions/:submissionId
  /exports
  /settings
/reviewer
  /dashboard
  /queue
  /queue/:submissionId
  /history
/admin
  /dashboard
  /users
  /users/:userId
  /workspaces
  /workspaces/:workspaceId
  /shared-cards
  /shared-cards/:sharedCardId
  /models
  /tasks
  /tasks/:taskId
  /audit
/ops
  /overview
  /queues
  /queues/:queueName
  /tasks/:taskId
  /services
  /services/:serviceId
  /backups
/audit
  /overview
  /events
  /events/:eventId
  /controlled-access
  /controlled-access/:requestId
```

## 附录 B. TypeScript 核心枚举建议

```ts
type UserRole = 'user' | 'reviewer' | 'admin' | 'ops' | 'auditor';
type AccountStatus = 'invited' | 'active' | 'locked' | 'disabled';
type WorkspaceStatus = 'active' | 'suspended' | 'archived';
type ParseStatus = 'pending' | 'queued' | 'processing' | 'completed' | 'failed';
type TaskStatus =
  | 'created' | 'queued' | 'preparing' | 'parsing' | 'chunking'
  | 'distilling' | 'aligning_evidence' | 'generating_cards'
  | 'cancel_requested' | 'cancelled' | 'completed' | 'failed';
type CardStatus = 'draft' | 'formal' | 'archived';
type SubmissionStatus =
  | 'pending_auto_check' | 'pending_review' | 'in_review'
  | 'approved' | 'returned' | 'rejected' | 'withdrawn';
type SharedCardStatus = 'published' | 'under_review' | 'revoked';
type HealthStatus = 'healthy' | 'degraded' | 'unhealthy' | 'unknown';
```

---

**本规格的核心验收原则：页面展示的数据必须有明确 API 来源；每个写按钮必须对应一个明确的服务端动作；每个状态变更必须有合法状态机约束；每个资源访问必须执行服务端权限校验；每个敏感操作必须有审计记录。**
