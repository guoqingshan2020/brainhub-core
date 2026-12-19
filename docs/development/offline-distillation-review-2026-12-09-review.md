# 逐命题审核流程离线演练（2026-12-09）

## 已完成

新增 `src/brainhub/platform/distillation_review.py`：评审包结构校验、来源字符区间证据、
内容 hash 绑定、核心命题覆盖、双份审核合并、分歧阻断及第三份裁决绑定。
新增 `scripts/check_distillation_review.py`：仅固定虚构材料和模拟标签，不读取外部输入材料。

八个模拟场景全部符合预期：

1. 无审核等待；
2. 一份审核等待；
3. 两份一致进入质量评审（不是验收通过）；
4. 发生分歧进入裁决，暂不计算合并指标；
5. 裁决确认 unsupported，阻断候选；
6. ambiguous 保留待审；
7. 所有输出 supported 但漏掉必需核心命题，记录覆盖缺口；
8. 候选变更导致旧审核失效。

统计见 [JSON](offline-distillation-review-2026-12-09.json)。
源码中的正文、证据及标注理由均为新编虚构内容；输出统计不含正文、代号或理由。

## 可复现

```powershell
.\.venv\Scripts\python.exe -m scripts.check_distillation_review
.\.venv\Scripts\python.exe -m pytest tests/platform/test_distillation_review.py -q
```

默认只打印；`--report <新路径>` 独占写入，不覆盖旧报告。
不读本机凭据，不调用云模型，不同步资料，不读取或修改真实数据库/Vault。

## 仍未完成的验收

- 本轮所有审核都是 simulated，不是独立人员阅读后提交的标注。
- 模块只检查标注一致性与引用结构，不判断正文真实语义是否被证据支持。
- human-declared 也没有身份认证；不同代号不能证明实际为不同审核者。
- hash 不证明评审者身份、时间顺序或核心命题清单完整。
- 核心命题和候选都为开发代理可见，不是盲测；没有真实自由总结质量结论。
- 可读性、实用性、长文覆盖、拒绝/待审率及业务阈值批准仍需另行执行。

所有输出保持 acceptance=not-established，publication_allowed=false。
详见 [ADR 0018](../architecture/0018-offline-claim-review.md)。

## 回归与完整性

新增 59 项离线测试，全量 **682 passed / 46 skipped**（69.44 秒）。
本轮三个代码文件 Ruff、compileall 及差异检查通过；跳过项不计作验收。
旧留出、双评分、模板云协议的冻结 manifest 未变化，模拟报告可离线完全复现。
