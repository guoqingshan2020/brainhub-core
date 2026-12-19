# 云模型合成质量验证（独立评测，不切换生产）

> 真实材料最新记录：用户另行授权的教材已在独立测试实例完成完整 PDF 本地上传/扫描/解析，
> 技术节选实际调用百炼后入库五张待审卡。两次引用失败保留，新版证据编号回填成功。
> 这不改变本文历史合成评测结果，也不构成整书/人工质量通过。
> 入口及限制见 [真实书籍运行记录](authorized-book-run.md)。

## 当前状态：云接口与 embedding 已跑通，蒸馏仍未通过严格验收

最新离线评审流程：固定虚构材料完成八类模拟场景，覆盖内容绑定、双份审核分歧与第三份裁决。
所有标注均 simulated，输出 publication_allowed=false；没有新增模型质量结论或云调用。
详见 [演练记录](../development/offline-distillation-review-2026-12-09-review.md)。

最新离线边界检查：新增独立准入层，18 个来源场景与 16 个候选变异符合开发预期；
10 个原本可渲染的复杂/保守匹配来源转待审。新增云调用 0 次，未修改冻结的云入口。
这是启发式筛查，存在“不锈钢”等误拦，不是独立人工语义审核。
详见 [离线记录](../development/template-boundary-offline-2026-12-09-review.md) 与
[后续验收标准](../development/open-distillation-acceptance.md)。

最新受限生成实验：云模型仅选择模板，本地绑定来源槽位生成正文，3/3 请求、9/9 卡通过自动受限检查，
共 1263 token。**不是自由总结通过**，人工语义验收仍 pending，生产未切换。
详见 [实验记录](../development/cloud-template-2026-12-09-review.md) 与
[ADR 0016](../architecture/0016-source-bound-template-experiment.md)。
默认预检无网络、不读密钥；协议已消耗，请勿删除标记重跑。

最新真实双评分结果：独立云入口已完成一次冻结执行，六次响应成功，输入/输出共 2854 token。
三组旧评分均未通过，旁路 9 张卡中 1 张匹配、8 张未知待审；发现新增“由小到大”排序方向。
没有继续扩模板/重试来追分。详见 [真实双评分实测](../development/cloud-sidecar-2026-12-09-review.md)。
本轮只用新虚构开发材料，旧报告不覆盖、生产不切换。

最新旁路集成：独立实验接口已串起来源计划校验、改写及旧/新双评分，
五个固定虚构场景完成离线联调；新增云调用 0 次，旧联网入口与生产均未替换。
详见 [旁路联调记录](../development/fact-sidecar-offline-2026-12-09.md)。
旁路结果只用于诊断，不覆盖旧失败，也不构成语义验收或发布许可。

最新离线进展：受限句型约束比较器已实现，支持有限的条件/过去否定/顺序/不确定比较等价表达，
并对语义槽位变化或未知句型拒绝/转待审。
68 项离线测试通过；未增加云请求，未重算旧报告，也未替换生产或实验门槛。
说明见 [ADR 0015](../architecture/0015-controlled-claim-constraints.md)，
可复现统计见 `docs/development/claim-constraints-offline-2026-12-09.json`。
离线报告 `passed=true` 只代表规则例子符合预期，`model_quality=not-evaluated`。

2026-12-09 两阶段开发实验更新：来源句计划/受限改写已实现并实际调用，6/6 响应成功；
9/9 来源单元完整、引用逐字匹配且不照抄，但三组均未通过严格词面保护规则。
同义表达误拒与程度增强风险同时存在，不能认定语义通过。
见 [两阶段开发实验报告](../development/cloud-fact-development-2026-12-09-review.md)
和 [ADR 0014](../architecture/0014-experimental-source-plan-rewrite.md)。
这是新虚构开发集，不是留出盲测，未改动生产或旧评分器。

2026-12-09 更新：已在调用前冻结 4 个未参与 v3 调参的虚构留出样本，
一次性调用 4/4 成功、自动评分 2/4 通过，总用量 2875 token；未重复测 embedding。
非照抄、实验范围和时态保真仍存在问题，未达到语义验收。
见 [留出集结果与后续修复任务](../development/cloud-holdout-2026-12-09-review.md)。
这四例已查看结果，不得再当作下一版的未见集；没有据此继续调参重试。

2026-12-08 已完成首轮、诊断和两次提示词版本验证。历史记录均保留，不覆盖失败、不调低门槛。

| 轮次 | 调用 | 自动规则结果 | 限制/检查发现 | 报告 |
| --- | --- | --- | --- | --- |
| 首轮 v1 | 7/7 成功，16.563 秒 | 蒸馏 2/3；embedding 通过 | 烘焙正文概念覆盖 1/3；未保留原始正文，无法重建失败语义 | `cloud-quality-2026-12-08.json` |
| 原提示词烘焙诊断 | 1/1 成功 | 未通过 schema | 新响应引用仅 7 字；补充室温和稳定效果；不是首轮响应的重建 | `cloud-quality-2026-12-08-diagnostic.json` |
| 提示词 v2 | 7/7 成功，16.687 秒 | 蒸馏 3/3；embedding 再次通过 | 编码代理检查仍发现新增效果/程度及遗漏时间，自动通过不代表语义接受 | `cloud-quality-2026-12-08-v2.json` |
| 提示词 v3，当前默认 | 3/3 成功，14.437 秒，只测蒸馏 | 园艺、步行通过；烘焙未通过 | 烘焙概念覆盖 3/3，但非照抄仅 1/3；两卡 body=quote。步行仍有“立即”等程度增强待审 | `cloud-quality-2026-12-08-v3-distillation.json` |

上述 JSON 均位于 `docs/development/`，仅保留指标与去原文的检查摘要。
当前 `prompt_version=cloud-evidence-distill-v3`；报告 `scope=synthetic-automated-rules-only`、
`acceptance=not-established`。`passed` 只表示所选自动规则的结果，不是发布许可。
`human_semantic_review=pending` 和 `production_quality=not-evaluated` 保留。

**Embedding 最近实测（v2）**：1024 维，12 查询，Recall@1=1.0、Recall@3=1.0、MRR=1.0。
本轮只蒸馏的 v3 报告不含 embedding 结果，不能把未运行的项目标成该轮通过。

**用量**：首轮 1744 token；v2 为 2078 token；v3 为 2141 token。
本次续作共 11 次请求（诊断 1 + v2 全量 7 + v3 定向 3），其中正式两轮有记录用量为 4219 token。
一次诊断未留存 usage，已在报告记为未知，不能按 0 token 或免费处理；费用以供应商账单为准。

**已实施的改进**：

- 提示词明确保留概念/条件/方向/程度，不新增效果或具体建议，以压缩或改写而非扩写满足非照抄要求。
- 提示词显式版本化；固定语料、概念组、8 字证据下限、非照抄和检索阈值均未改变。
- 逐例保留安全错误码，例如 `CLOUD_OUTPUT_SCHEMA_INVALID`，一例失败不再掩盖其他例子的结果。
- 增加 `--suite distillation|embedding|all`，避免诊断生成问题时重复调用已通过的 embedding。
- 离线回归明确证明“正文有关键词且引用真实”仍可能漏检新增指令；不再将此规则描述为通用忠实性保证。

**尚未完成**：稳定同时满足忠实性与非照抄的生成行为；独立人工语义审核；独立未参与调参的留出集；
真实长书完整性、生产并发与多用户链路验收。当前三个小样本已参与提示词调试，不应再当作盲测集。
后续扩大虚构留出集应先冻结来源、盲测规则和调用预算，再执行；不得持续在三例上重试直到变绿。

此前缺 Key 预检 `cloud-quality-2026-12-08-preflight.json` 仅是历史状态，当前凭据已可用。
凭据文件双配置项只提取 Key，不发送 Workspace ID。未重启服务、未切换生产、未外发真实资料。

本地真实模型和 CPU embedding 的已有通过结果不受影响。此工具不导入运行时服务配置，
不接入 Worker，不重启服务，不修改默认供应商，不开启自动回退，不访问数据库或 Vault。

## 验证边界和固定模型

- 此次用户授权仅用于云模型测试；只外发脚本中固定的虚构园艺、步行、烘焙等样本。
  不读取项目正文、书籍、数据库、连接信息、账号、个人资料或任意输入文件。
- 生成：`qwen-plus`，3 个虚构短文，逐例调用，最多每例 1536 个输出 token。
- 向量：`text-embedding-v4`，1024 维，12 个虚构文档和 12 个中文改写查询。
  每批不超过 10 条，共 4 次请求。
- 最多 7 次请求，无自动重试，无备用模型。请求上限不是货币费用硬上限；
  执行前在供应商控制台设置账单预算和告警，模型可能产生计费。
- 使用区域固定的官方 HTTPS 地址；不接受任意 baseURL、不继承 HTTP 代理、不跟随重定向。
  不读取 HTTP 错误正文。Key 只放在发给所选百炼地址的认证头中。
- 普通入口的生成仅保留内存评测结果，不入库、不发布。
  受控诊断及一次性留出入口另将固定虚构候选保存在本机 `.local/model-quality/` 以便审核，
  不默认纳入仓库，不读取真实书籍。
- 输出报告只含固定模型名、统计、token usage 和白名单错误码，不含请求/响应原文或 Key。

## 本机配置凭据（不要在聊天中发送）

默认使用北京区域；账号、Key 和区域必须匹配。也支持显式 `--region singapore`。
脚本默认只预检，有 Key 也不会联网，必须指定确认参数。

### 方式 A：当前 PowerShell 进程环境（推荐）

以下命令通过隐藏输入读取 Key，不将 Key 明文写入命令历史：

```powershell
$secret = Read-Host '请输入百炼 API Key（仅本机隐藏输入）' -AsSecureString
$credential = [System.Management.Automation.PSCredential]::new('cloud', $secret)
try {
    $env:DASHSCOPE_API_KEY = $credential.GetNetworkCredential().Password
    # 不联网预检；passed=false 是预检的正常语义，不代表质量通过
    .\.venv\Scripts\python.exe scripts/check_cloud_quality.py --region beijing
    # 最多 7 次真实云请求，只发送固定虚构样本
    .\.venv\Scripts\python.exe scripts/check_cloud_quality.py --region beijing --confirm-cloud-synthetic-calls
} finally {
    Remove-Item Env:DASHSCOPE_API_KEY -ErrorAction SilentlyContinue
    $credential = $null
    $secret.Dispose()
}
```

### 方式 B：本机专用文件（需要代理后续代跑时）

在 `.local/services/cloud-api-key.txt` 中可仅保存一行 Key，也支持以下配置格式（值仅在本机填写）：

```dotenv
DASHSCOPE_API_KEY=<在本机填写>
BAILIAN_WORKSPACE_ID=<可选，在本机填写>
```

支持空行、整行注释、匹配的单/双引号及 `export` 前缀；不执行变量展开或文件内指令。
仅接受上述两个字段，重复字段或其他字段会拒绝。公共接口评测仅提取 API Key，
不发送、不记录 Workspace ID。`.local/` 已被 Git 忽略。
通过本地编辑器写入，不要在聊天粘贴，不要放入业务 runtime.env、`.env.example` 或报告。
使用前确保该文件 ACL 仅允许执行账号及必要的系统管理员读取；Git 忽略并不等于访问控制。
当前环境变量优先于文件。工具不自动创建或放宽文件 ACL。

配置完成后可再次要求执行本轮验证，无需提供 Key 内容。

## 执行与判定

默认 `--suite all` 最多 7 次请求；`--suite distillation` 为 3 次，`--suite embedding` 为 4 次。
各轮没有自动重试/回退。示例只评测蒸馏（同样需要明确确认）：

```powershell
.\.venv\Scripts\python.exe scripts/check_cloud_quality.py --region beijing --suite distillation --confirm-cloud-synthetic-calls
```


```powershell
.\.venv\Scripts\python.exe scripts/check_cloud_quality.py --region beijing --confirm-cloud-synthetic-calls
```

- `status=not-executed`、`requests_attempted=0`：没有真正调用，不能报告通过。
- `status=preflight-only`：仅检查凭据存在性，不验证其有效性，不评价模型质量。
- `status=live-evaluation`：进入真实评测；仍必须检查所选 `selected_suite`、`passed` 和实际存在的 `results`。
- `requests_successful` 指收到且通过 usage 格式检查的响应，不表示内容质量通过。
- 蒸馏要求 schema 合法、source_index=0、quote 为原文逐字片段、非整段照抄、
  覆盖预设概念，且不命中已知反例。严格 JSON 检查在客户端进行，服务端使用 JSON object 模式。
- 检索门槛：Recall@1≥0.8、Recall@3≥0.95，同时记录 MRR；维度、有限数值、非零向量均校验。
- 这是非常小的合成基线，不代表长书、行业材料、多用户 ACL、生产并发或通用忠实性达标。
  `human_semantic_review=pending`、`production_quality=not-evaluated` 必须保留。
- 与本地评测使用不同的非项目语料，不应把两者分数直接当成同一测试集上的模型对比。
- 不同供应商/不同维度的向量不允许混入现有索引；将来切换需单独设计版本化和重建。

## 官方接口核对记录

2026-12-08 读取公开官方页面核对：向量 v4 支持 1024 维、单批 10 条；
OpenAI 兼容接口提供 JSON object 响应格式（提示词需包含 JSON），并以客户端 schema/证据校验补足结构保证。
官方说明已有北京/新加坡公共域名仍可使用，同时推荐业务空间专属域名；
本评测固定公共域名，不为此收集或上传业务空间信息。
此次真实请求已验证所选公共北京端点的模型访问权限；文档核对本身不代替真实调用。

- https://help.aliyun.com/zh/model-studio/embedding
- https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope
- https://help.aliyun.com/zh/model-studio/qwen-structured-output
- https://help.aliyun.com/zh/model-studio/get-api-key

## 离线测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests/platform/test_cloud_quality.py -q
```

覆盖无确认不联网、缺 Key、脱敏、请求上限、不使用代理、不跟随重定向、
HTTP 错误正文不读取、usage 合法性、固定语料、schema/来源/伪证据、向量维度/NaN/零向量/批次索引。
这些均为离线测试，不是云模型通过证明。

2026-12-08 本轮结果：新增离线测试 **22 passed**；完整 Python 回归 **392 passed / 46 skipped**（56.65 秒）；定向 Ruff、Python 编译及 `git diff --check` 通过。没有真实云调用，没有 Git 提交或推送。

- 配置格式适配后离线安全测试 **29 passed**；完整 Python 回归 **399 passed / 46 skipped**（56.67 秒）；定向 Ruff、编译和 diff 检查通过。真实云测结果与离线回归分别报告。

- 本轮最终回归：云评测离线测试 **40 passed**；完整 Python **410 passed / 46 skipped**（69.34 秒）；定向 Ruff、编译、差异检查通过。凭据本机比对检查未发现 API Key 或空间 ID 出现在云评测报告中。
