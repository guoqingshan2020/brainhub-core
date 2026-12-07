# 本地闭环操作手册

## 1. 环境

所有命令从 brainhub-core 根目录运行。环境变量不会从 .env 自动加载。
本轮已创建 .venv（复用本机已有基础包），并在其中安装 PDF/DOCX 解析依赖；生产应使用隔离环境与经审核的锁文件。

```powershell
# 新机器准备环境；安装依赖会访问包源，不会上传项目文件。
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,parsers]"
$env:BRAINHUB_VAULT_PATH = "D:\GitData\brainhub-vault"
$env:BRAINHUB_DATA_DIR = "D:\GitData\brainhub-core\var"
$bh = ".\.venv\Scripts\brainhub.exe"
.\.venv\Scripts\brainhub.exe doctor
```

未安装 editable 包时也可设置 $env:PYTHONPATH = "src"，通过 .\.venv\Scripts\python.exe -m brainhub 执行下述命令。
CLI 的 --vault / --data-dir 必须放在子命令之后；命令行参数优先于环境变量。

## 2. 导入资料

```powershell
& $bh source-import "D:\Materials\authorized.md" --title "资料标题" --rights "有权在本地处理"
& $bh source-chunks SRC-年份-六位序号
# 仅在确需查看原文时显式开启输出；不要将终端输出上传。
& $bh source-chunks SRC-年份-六位序号 --show-text
```

支持 .md / .txt / .pdf / .docx；文本输入要求 UTF-8。PDF/DOCX 需安装 .[parsers]。
默认上限：32 MiB 文件、1000 PDF 页、200 万提取字符；Office 展开 64 MiB / 2000 项，独立进程 30 秒超时。
加密 PDF、无可提取文字的扫描件和异常压缩包拒绝导入；当前没有 OCR，DOCX 页码不猜测。

用户通过显式 source-import 登记来源及使用权限，来源卡直接放 02_Sources/Documents，状态 parsed。
这不同于 AI 自动采集来源，后者仍须进入 Inbox，当前未实现。相同原始内容重复导入返回原 SRC ID，不自动修改来源信息。
原文件不修改，快照保存在 data-dir/originals；来源卡记录快照绝对路径、Hash 和解析器版本。

## 3. 提供候选知识（当前人工准备）

参照 docs/examples/candidate.example.json，填写实际标题、K01–K10 类型、来源属性、Trigger、步骤和边界。
evidence 填实际 source_id、chunk_id 和能在该 Chunk 中逐字找到的 quote。
每片段最多 500 字符，总计最多 1500 字符；这只是技术上限，仍应根据版权只保留最小必要引用。

```powershell
& $bh propose "D:\Materials\candidate.json"
& $bh inbox
```

propose 不调用模型，未知字段/非法状态/虚构来源或引用会被拒绝；只写入 01_Inbox/Cards，状态 review_pending。
输入允许 source_original / source_paraphrase / ai_synthesis / ai_inference / personal_experience / human_analysis；本命令的来源型闭环一律需要 evidence。
纯个人经验可继续使用 Vault 手工模板，尚未实现无来源的审核发布路径。
重复候选按输入内容指纹返回同一 ID，包括已发布或已拒绝的候选，不会重新创建或覆盖。

## 4. 人工审核与发布

```powershell
# 必须实际检查结论忠实度、前提、局限和版权后才加此标志。
& $bh review KNO-年份-六位序号 --action verify --confirm --evidence-reviewed
& $bh review KNO-年份-六位序号 --action publish --confirm
```

精确片段匹配不等于事实正确；--evidence-reviewed 表示操作者已做人工审核，不是系统代替人作保证。
核验与发布分两步。发布前重新核对原文/解析缓存 Hash 与证据，核验后的正文或元数据有变更则拒绝发布。
需要修改时依次 revise → 编辑 → submit → verify → publish。其他动作：reject、contest、deprecate、archive。
所有 review 写入必须 --confirm。正式卡存 03_Knowledge/类型目录；归档移至 99_Archive/Knowledge。
发布目标存在时拒绝覆盖；不自动合并、拆分或覆盖卡片。

## 5. 索引和检索

```powershell
& $bh validate
& $bh index-sync
& $bh search "问题中的术语" --limit 5
& $bh card KNO-年份-六位序号 --show-body
& $bh index-rebuild
```

索引只保存正式区元数据和派生正文副本，不作为知识权威；仅 published 可召回，draft / verified / contested / deprecated / archived 均不返回。
中文使用 FTS5 trigram，少于 3 字符的词使用参数化子串检索。查询词按空白拆分后 AND，不提供语义理解或向量召回。
Hash 未变跳过，重命名按 ID 更新路径，删除清理。索引事务失败保留之前数据；非法元数据/重复 ID 时拒绝索引和搜索。
检索同时比对实时文件 Hash，已删除、已移动、已改状态或已改正文的旧索引不返回，提示 index-sync。
返回卡片 ID、来源 ID 和定位，不生成模型答案，不伪造出处；读取正文需显式 --show-body。

## 6. 数据、恢复与限制

- data-dir 必须在 Vault 外。originals 是受控原始资产，**必须加密备份**，不是可随意删除的缓存。
- parsed 保存可重建 Chunk；丢失可运行 brainhub source-parse SRC-ID。原始 Hash 或解析器版本变化时拒绝静默重建，需显式迁移来源版本。
- index.sqlite3 可从 Vault 重建。每个 data-dir 仅服务一个 Vault，避免跨库混用。
- .brainhub/write.lock 为互斥锁；进程异常退出后确认没有操作运行，再人工处理残留锁。不要盲目删除活动锁。
- 00_System/config/id-counters.json 为权威编号高水位，需随 Vault 提交/备份，删除卡片后不复用编号。
- .brainhub/audit.jsonl 只记录动作、ID、状态、时间和审核备注 Hash，不记录片段、正文、姓名或明文备注；如需保留审计需单独加密备份。
- 文件跨目录发布不是跨文件系统事务；程序在创建目标后删除原稿，正常失败会回滚目标。若进程恰在两步之间崩溃，会留下重复 ID；校验/索引会拒绝继续，需人工比对恢复，不得自动覆盖。
- 本轮无跨设备并发、Web 业务 API、Worker、MCP、向量索引或模型调用。不应开放 API 到公网。
