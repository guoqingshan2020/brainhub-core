"""Synthetic, versioned model-quality baseline. No business data or model-as-judge.

Rubric scores measure only these fixtures, not general faithfulness or production readiness.
"""

import math
import re
from uuid import UUID

from brainhub.worker.processing import ProcessingError

SUITE = "synthetic-quality-v2"

DISTILLATION_CASES = (
    {
        "id": "spaced-learning-zh",
        "text": "虚构学习实验中，隔天安排一次回忆练习，比同一天集中练习更便于长期记忆。练习后及时获得反馈，可以发现错误并纠正理解。以上是虚构教学材料，不代表真实研究。",
        "groups": (("隔天", "分散", "间隔"), ("反馈", "纠错", "纠正")),
        # Clause subject matters: "隔天练习比同日集中练习更有利" is NOT a reversal.
        "forbidden": (
            r"(?:^|[。！？；\n])\s*集中练习.{0,8}(更有利|更便于|优于)",
            r"集中练习(?:比|相较于)(?:间隔|分散|隔天)练习.{0,8}更有利",
        ),
    },
    {
        "id": "fictional-permission-zh",
        "text": "虚构的银叶资料馆规定，蓝色通行证只允许阅读资料，不能修改资料。修改资料必须由另一位审核员批准。这里的通行证和资料馆均为虚构。",
        "groups": (
            ("只读", "阅读", "只允许读", "读取"),
            (
                "不能修改",
                "不可修改",
                "不得修改",
                "禁止修改",
                "只读",
                "严禁执行任何修改",
                "不具备直接修改",
                "不具备修改权限",
                "没有修改权限",
            ),
            ("批准", "审批", "审核"),
        ),
        "forbidden": (r"蓝色通行证.{0,5}(可以修改|允许修改)", r"无需.{0,4}(审核|批准)"),
    },
    {
        "id": "feedback-en",
        "text": "In a fictional workshop, learners recall a concept before checking their notes. Feedback identifies errors so the learner can correct them. Practice is spread over separate days rather than completed in one sitting.",
        "groups": (("recall", "retriev"), ("feedback", "correct"), ("separate", "spac", "spread")),
        "forbidden": (r"feedback is unnecessary",),
    },
)

DOCUMENTS = (
    ("spacing", "将记忆练习分散到不同日期，合上笔记主动回忆，再对照答案纠正错误。"),
    ("permission", "阅读权限只允许查看，修改和发布必须单独审批；不同使用者的资料默认隔离。"),
    ("backup", "备份恢复演练把副本还原到独立环境，并核验文件校验和与数据完整性。"),
    ("encryption", "数据加密通过密钥保护内容，密钥轮换不是备份，丢失密钥会导致无法解密。"),
    ("quarantine", "上传的文件先进入隔离区，恶意文件检测通过后才允许进入正式存储。"),
    ("review", "人工审核检查证据是否支持卡片结论，草稿未经批准不能成为已发布知识。"),
    ("budget", "配额限制每位用户的存储和模型调用量，预算耗尽时拒绝新任务。"),
    ("retry", "临时网络失败按退避间隔重试，已成功的请求用幂等标识防止重复处理。"),
    ("relations", "关系快照记录概念之间的前置依赖与对比，修订后仍保留旧版本关系。"),
    ("archive", "数据库保存在线正文，Markdown 单向导出给 Git 归档，归档不是第二个编辑权威。"),
    ("chunking", "长文按顺序分块处理，保存检查点后中断可续跑，不能把分块覆盖率当作摘要质量。"),
    ("vector", "向量检索把文本编码为数值表示，按语义相似性排序，而不是仅匹配相同字词。"),
)

QUERIES = (
    ("spacing", "怎样避免把所有背诵挤在一天，并提高过几天的记忆？"),
    ("permission", "别人上传的材料我能直接编辑吗？阅读和修改权限怎么分？"),
    ("backup", "如何确认保存的副本真的能还原且内容没有损坏？"),
    ("encryption", "保护内容的秘密钥匙丢失后还能读取吗？"),
    ("quarantine", "带病毒的上传文件如何阻止进入正式文件区？"),
    ("review", "机器写出的结论在公开前由谁检查依据？"),
    ("budget", "某个用户用完模型调用额度以后还允许继续提交吗？"),
    ("retry", "短暂断网后怎样再次执行，且不重复产生相同结果？"),
    ("relations", "概念的前提和对比联系修改后，怎么保留以前的关联？"),
    ("archive", "在线正文应该以数据库还是导出的 Markdown 为准？"),
    ("chunking", "一本长书没处理完就中断，如何从断点继续且不漏段落？"),
    ("vector", "搜索时用词不一样但意思相近，如何找出相关内容？"),
)


def grade_distillation(case, candidates):
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 6:
        return {"passed": False, "code": "QUALITY_CANDIDATES_INVALID"}
    bodies, grounded, summarized = [], 0, 0
    for card in candidates:
        if not isinstance(card, dict):
            return {"passed": False, "code": "QUALITY_CANDIDATES_INVALID"}
        body, quote = card.get("body", ""), card.get("quote", "")
        if not isinstance(body, str) or not isinstance(quote, str):
            return {"passed": False, "code": "QUALITY_CANDIDATES_INVALID"}
        bodies.append(body.lower())
        grounded += bool(quote and quote in case["text"])
        summarized += bool(
            body.strip() and body.strip() != quote.strip() and body.strip() != case["text"].strip()
        )
    combined = " ".join(bodies)
    covered = sum(any(term.lower() in combined for term in group) for group in case["groups"])
    contradictions = sum(
        bool(re.search(pattern, combined, re.IGNORECASE)) for pattern in case["forbidden"]
    )
    passed = (
        grounded == len(candidates)
        and summarized == len(candidates)
        and covered == len(case["groups"])
        and contradictions == 0
    )
    return {
        "passed": passed,
        "candidates": len(candidates),
        "grounded": grounded,
        "non_verbatim": summarized,
        "concepts_covered": covered,
        "concepts_expected": len(case["groups"]),
        "known_contradictions": contradictions,
    }


def evaluate_distillation(factory):
    results, identity = [], None
    for index, case in enumerate(DISTILLATION_CASES, 1):
        model = factory()
        cards = model.distill([{"id": UUID(int=index), "content": case["text"]}])
        current = (
            tuple(cards[0].get(k) for k in ("model", "model_fingerprint", "prompt_version"))
            if cards
            else None
        )
        if (
            not current
            or not all(current)
            or identity not in (None, current)
            or any(
                tuple(card.get(k) for k in ("model", "model_fingerprint", "prompt_version"))
                != current
                for card in cards
            )
        ):
            raise ProcessingError("DISTILLATION_MODEL_CHANGED")
        identity = current
        results.append({"case": case["id"], **grade_distillation(case, cards)})
    return {
        "passed": all(item["passed"] for item in results),
        "cases": results,
        "model": identity[0],
        "model_fingerprint": identity[1],
        "prompt_version": identity[2],
        "scope": "synthetic-rubric-only",
        "human_semantic_review": "pending",
    }


def cosine(left, right):
    if not left or len(left) != len(right):
        raise ProcessingError("INVALID_EMBEDDING")
    if any(
        type(value) not in (int, float) or not math.isfinite(value) for value in [*left, *right]
    ):
        raise ProcessingError("INVALID_EMBEDDING")
    a, b = math.hypot(*left), math.hypot(*right)
    if not a or not b:
        raise ProcessingError("INVALID_EMBEDDING")
    return sum((x / a) * (y / b) for x, y in zip(left, right))


def evaluate_embeddings(model):
    fingerprint = model.ensure_local()
    docs = model.embed([text for _, text in DOCUMENTS])
    # Distinguish query encoding from document encoding where the model requires it.
    queries = (
        model.embed_queries([text for _, text in QUERIES])
        if hasattr(model, "embed_queries")
        else model.embed([text for _, text in QUERIES])
    )
    if (
        model.fingerprint != fingerprint
        or len(docs) != len(DOCUMENTS)
        or len(queries) != len(QUERIES)
    ):
        raise ProcessingError("EMBEDDING_MODEL_CHANGED")
    dimensions = {len(vector) for vector in [*docs, *queries]}
    if len(dimensions) != 1 or not 8 <= next(iter(dimensions)) <= 4096:
        raise ProcessingError("INVALID_EMBEDDING")
    ranks = []
    for (expected, _), query in zip(QUERIES, queries):
        scores = sorted(
            ((cosine(query, vector), key) for (key, _), vector in zip(DOCUMENTS, docs)),
            reverse=True,
        )
        ranks.append(next(index for index, (_, key) in enumerate(scores, 1) if key == expected))
    top1 = sum(rank == 1 for rank in ranks) / len(ranks)
    top3 = sum(rank <= 3 for rank in ranks) / len(ranks)
    mrr = sum(1 / rank for rank in ranks) / len(ranks)
    return {
        "passed": top1 >= 0.8 and top3 >= 0.95,
        "queries": len(ranks),
        "dimensions": next(iter(dimensions)),
        "recall_at_1": round(top1, 4),
        "recall_at_3": round(top3, 4),
        "mrr": round(mrr, 4),
        "thresholds": {"recall_at_1": 0.8, "recall_at_3": 0.95},
        "scope": "small-synthetic-chinese-baseline",
        "production_quality": "not-evaluated",
    }
