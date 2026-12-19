# 模板来源边界：离线开发回归（2026-12-09）

## 本轮结果

| 项目 | 结果 |
|---|---|
| 来源准入场景 | 18/18 符合手写预期 |
| 候选变异场景 | 16/16 符合手写预期（12 个负例、4 个正例） |
| 原模板可渲染、现转待审 | 10 个来源场景 |
| 新增 pytest | 50 项通过 |
| 新增云请求 | 0 |
| 独立人工语义审核 | pending |
| 真实模型质量 | not-evaluated |

统计见 [JSON](template-boundary-offline-2026-12-09.json)。
可复现命令（只打印，不覆盖历史报告）：

```powershell
.\.venv\Scripts\python.exe -m scripts.check_template_boundary
.\.venv\Scripts\python.exe -m pytest tests/platform/test_template_admission.py -q
```

`--report <新路径>` 以独占方式写入，不覆盖已有报告。没有密钥读取或网络调用。
JSON 只含固定代码、结果和角色/区间元数据，不含来源正文/槽位值。
测试与源码中的所有例句均为新编虚构内容。

## 观察与处置

原完整句式解析允许槽位内继续含“且/或/未/必须/至少/并”等逻辑或规范表达。
签名一致只说明不透明值保留，不能说明复杂逻辑已被理解或转述得到独立验证。
新准入层以子串信号将这些来源转人工复核，不改动冻结的解析器/模板/云实验。

这不是证明原来的 10 个输出全都错误：其中“不锈钢”就是明确的保守误拦。
来源自带“由小到大”的场景允许进入受限实验；与候选自行新增排序方向的负例分开计分。
来源不确定比较中的语法否定不会因为位于 modality 槽而被误当嵌套否定，
但属性槽中的“不易断裂”会转待审。没有尝试用关键词规则解决通用语义。

预期由开发代理手写，执行与预期生成分开，但不是外部独立人员审核，也不构成盲测。
本轮 passed 仅表示回归符合预期，不代表模型质量或生产验收通过。
旧云模板结果保持原样，不能宣称旧入口已自动使用这层防护。

## 代码与后续

- `src/brainhub/platform/template_admission.py`：独立准入及批次全有或全无包装。
- `scripts/check_template_boundary.py`：固定虚构反例与候选变异统计。
- `tests/platform/test_template_admission.py`：拒绝路径、元数据、原始字符区间、整批阻断、
  既有渲染器无变化及报告不可覆盖等回归。
- [ADR 0017](../architecture/0017-template-source-admission.md) 记录作用范围与盲区。
- [开放式蒸馏验收标准](open-distillation-acceptance.md) 区分支持性、覆盖率、实用性、
  待审率与独立人工审核，列出剩余任务。

未改写真实数据库/Vault、未调用云端或同步资料，未提交或推送。

## 全量回归与完整性

完整回归 **623 passed / 46 skipped**（57.04 秒）；跳过项不视为已验收。
本轮三个代码文件 Ruff、compileall 与 `git diff --check` 通过。
旧留出、旧双评分及模板云实验的冻结 manifest 均未变化；
新离线报告可在无网络/无凭据读取的情况下完全复现。
