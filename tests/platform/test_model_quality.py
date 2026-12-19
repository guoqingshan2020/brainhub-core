"""Synthetic scoring tests. Fake vectors test the evaluator, never claim model quality."""

from types import SimpleNamespace

import pytest

from brainhub.platform.model_quality import (
    DISTILLATION_CASES,
    DOCUMENTS,
    QUERIES,
    cosine,
    evaluate_distillation,
    evaluate_embeddings,
    grade_distillation,
)
from brainhub.worker.processing import ProcessingError


def card(body, case=None):
    case = case or DISTILLATION_CASES[0]
    return {
        "body": body,
        "quote": case["text"][:35],
        "model": "fictional-model",
        "model_fingerprint": "f" * 64,
        "prompt_version": "fixture-v1",
    }


def test_rubric_accepts_supported_synthetic_concepts():
    result = grade_distillation(
        DISTILLATION_CASES[0], [card("将回忆间隔安排，并通过反馈纠正理解。")]
    )
    assert result["passed"] and result["grounded"] == 1


def test_verbatim_extraction_does_not_pass_as_summary():
    case = DISTILLATION_CASES[0]
    value = card(case["text"], case)
    value["quote"] = case["text"]
    assert not grade_distillation(case, [value])["passed"]


def test_quote_not_in_source_is_rejected():
    value = card("间隔安排并提供反馈。")
    value["quote"] = "invented quote"
    assert not grade_distillation(DISTILLATION_CASES[0], [value])["passed"]


def test_missing_concepts_are_not_full_coverage():
    result = grade_distillation(DISTILLATION_CASES[0], [card("间隔练习有帮助。")])
    assert not result["passed"] and result["concepts_covered"] == 1


def test_known_contradiction_fails_even_with_concepts_present():
    result = grade_distillation(
        DISTILLATION_CASES[0], [card("集中练习更有利于记忆，隔天反馈也可以。")]
    )
    assert not result["passed"] and result["known_contradictions"] == 1


@pytest.mark.parametrize("candidates", [None, [], [{}] * 7, [{"body": None, "quote": "fixture"}]])
def test_malformed_candidates_fail_without_echoing_input(candidates):
    assert not grade_distillation(DISTILLATION_CASES[0], candidates)["passed"]


def test_rubric_does_not_claim_human_semantic_review():
    index = [0]

    def distill(chunks):
        case = DISTILLATION_CASES[index[0]]
        index[0] += 1
        return [card(" ".join(group[0] for group in case["groups"]), case)]

    result = evaluate_distillation(lambda: SimpleNamespace(distill=distill))
    assert result["passed"]
    assert result["scope"] == "synthetic-rubric-only"
    assert result["human_semantic_review"] == "pending"


def test_generation_identity_drift_fails_closed():
    index = [0]

    def distill(chunks):
        index[0] += 1
        value = card("间隔反馈")
        value["model_fingerprint"] = str(index[0]) * 64
        return [value]

    with pytest.raises(ProcessingError, match="DISTILLATION_MODEL_CHANGED"):
        evaluate_distillation(lambda: SimpleNamespace(distill=distill))


class PerfectSyntheticVectors:
    fingerprint = "fixture"

    def ensure_local(self):
        return self.fingerprint

    def embed(self, texts):
        assert texts == [text for _, text in DOCUMENTS]
        return [[float(i == j) for j in range(len(DOCUMENTS))] for i in range(len(texts))]

    def embed_queries(self, texts):
        assert texts == [text for _, text in QUERIES]
        return [[float(i == j) for j in range(len(DOCUMENTS))] for i in range(len(texts))]


def test_perfect_fake_vectors_validate_metric_calculation_only():
    result = evaluate_embeddings(PerfectSyntheticVectors())
    assert result["passed"] and result["recall_at_1"] == result["recall_at_3"] == result["mrr"] == 1
    assert result["production_quality"] == "not-evaluated"


def test_constant_fake_vectors_cannot_pass_retrieval():
    model = PerfectSyntheticVectors()
    model.embed = lambda texts: [[1.0] * 12 for text in texts]
    model.embed_queries = lambda texts: [[1.0] * 12 for text in texts]
    result = evaluate_embeddings(model)
    assert not result["passed"]


def test_embedding_identity_drift_rejected():
    model = PerfectSyntheticVectors()

    def queries(texts):
        model.fingerprint = "changed"
        return [[1.0] * 12 for text in texts]

    model.embed_queries = queries
    with pytest.raises(ProcessingError, match="EMBEDDING_MODEL_CHANGED"):
        evaluate_embeddings(model)


@pytest.mark.parametrize(
    "left,right",
    [([], []), ([0.0] * 8, [1.0] * 8), ([float("nan")] * 8, [1.0] * 8), ([1.0] * 8, [1.0] * 9)],
)
def test_invalid_vectors_fail_closed(left, right):
    with pytest.raises(ProcessingError, match="INVALID_EMBEDDING"):
        cosine(left, right)


def test_cosine_uses_normalized_vectors():
    assert cosine([2.0, 0], [8.0, 0]) == 1
    assert cosine([2.0, 0], [0, 8.0]) == 0


def test_candidate_provenance_must_match_within_batch():
    def distill(chunks):
        left, right = card("间隔反馈"), card("间隔反馈")
        right["model_fingerprint"] = "different"
        return [left, right]

    with pytest.raises(ProcessingError, match="DISTILLATION_MODEL_CHANGED"):
        evaluate_distillation(lambda: SimpleNamespace(distill=distill))


def test_non_object_candidates_are_invalid():
    assert not grade_distillation(DISTILLATION_CASES[0], [None])["passed"]


@pytest.mark.parametrize(
    "body",
    [
        "隔天进行回忆练习比同日集中练习更有利于长期记忆，练习后反馈纠正错误。",
        "间隔练习比集中练习更有利于记忆，并利用反馈纠正理解。",
    ],
)
def test_comparison_object_is_not_mistaken_for_reversed_subject(body):
    result = grade_distillation(DISTILLATION_CASES[0], [card(body)])
    assert result["passed"] and result["known_contradictions"] == 0


def test_clause_subject_reversal_still_fails():
    result = grade_distillation(
        DISTILLATION_CASES[0], [card("间隔练习有反馈。集中练习更有利于记忆。")]
    )
    assert not result["passed"] and result["known_contradictions"] >= 1


def test_permission_paraphrase_keeps_all_required_concepts():
    case = DISTILLATION_CASES[1]
    result = grade_distillation(
        case, [card("持有者仅允许读取资料，严禁执行任何修改；修改必须由另一位审核员批准。", case)]
    )
    assert result["passed"] and result["concepts_covered"] == 3


def test_no_direct_edit_permission_is_supported_paraphrase():
    case = DISTILLATION_CASES[1]
    result = grade_distillation(
        case, [card("仅允许阅读资料，不具备直接修改资料的权限。修改必须由另一位审核员批准。", case)]
    )
    assert result["passed"]


def test_missing_edit_restriction_is_not_inferred_from_plain_reading():
    case = DISTILLATION_CASES[1]
    result = grade_distillation(case, [card("可以阅读资料；流程由审核员批准。", case)])
    assert not result["passed"] and result["concepts_covered"] == 2
