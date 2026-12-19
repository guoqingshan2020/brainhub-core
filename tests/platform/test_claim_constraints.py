"""New offline positive/negative grammar examples, not regraded cloud responses."""

import pytest

from brainhub.platform.claim_constraints import compare_constraints, parse_claim

PAIRS = (
    ("本次练习未测量纸桥的承重能力。", "这次练习未对纸桥的承重能力进行测量。"),
    ("这次记录没有比较不同木块的重量。", "本次记录未对不同木块的重量开展比较。"),
    ("本次观察未测试转动木片的噪声。", "这次观察没有对转动木片的噪声进行测试。"),
    ("只有纸板干燥且边角对齐时，才开始压印。", "纸板干燥且边角对齐时，方可开始压印。"),
    ("只有木片平整且表面干燥时，才进行拼接。", "只有在木片平整且表面干燥时，才进行拼接。"),
    ("先将木块按长度分组，再在各组内部按重量排序。",
     "先按长度对木块分组，然后在各组内部按重量排序。"),
    ("折叠三次不一定比折叠两次更牢固。", "与折叠两次相比，折叠三次不必然更牢固。"),
)


@pytest.mark.parametrize("source,body", PAIRS)
def test_equivalent_supported_constructions(source, body):
    result = compare_constraints(source, body)
    assert result["constraint_match"]
    assert result["status"] == "supported_constraints_match"
    assert result["review_required"] and result["semantic_acceptance"] == "not-established"


@pytest.mark.parametrize("text", [text for pair in PAIRS for text in pair])
def test_every_slot_has_exact_offsets_in_original_text(text):
    text = "  " + text + " \n"
    claim = parse_claim(text)
    assert claim is not None
    for slot in claim.slots:
        assert 0 <= slot.start < slot.end <= len(text)
        assert text[slot.start:slot.end] == slot.surface


@pytest.mark.parametrize("source,body", PAIRS)
def test_relation_is_symmetric_for_supported_rewrites(source, body):
    assert compare_constraints(body, source)["constraint_match"]


@pytest.mark.parametrize("body", [
    "本次练习测量纸桥的承重能力。",
    "本次练习不测量纸桥的承重能力。",
    "本次练习禁止测量纸桥的承重能力。",
    "本次练习未对木桥的承重能力进行测量。",
    "本次观察未测量纸桥的承重能力。",
    "本次练习未测试纸桥的承重能力。",
    "本次练习未测量纸桥的承重能力，但测量已经完成。",
    "本次练习未测量纸桥的承重能力。建议增加蓝色盒子。",
])
def test_past_negative_cannot_become_policy_positive_other_scope_or_added_claim(body):
    result = compare_constraints(PAIRS[0][0], body)
    assert not result["constraint_match"]
    assert result["status"] in {"rejected", "needs_review"}


@pytest.mark.parametrize("body", [
    "只要纸板干燥且边角对齐时，才开始压印。",
    "只有纸板干燥或边角对齐时，才开始压印。",
    "只有纸板干燥时，才开始压印。",
    "纸板干燥且边角对齐时，方可立即开始压印。",
    "纸板干燥且边角对齐时，方可开始压印并确保安全。",
    "纸板干燥且边角对齐时，方可开始涂布。",
])
def test_conditions_cannot_change_connective_strength_or_action(body):
    assert not compare_constraints(PAIRS[3][0], body)["constraint_match"]


@pytest.mark.parametrize("body", [
    "先按重量对木块分组，然后在各组内部按长度排序。",
    "先按长度对石块分组，然后在各组内部按重量排序。",
    "先按长度对木块分组，然后按重量排序。",
    "先按长度对木块分组，然后在各组内部按重量排序以提高效率。",
])
def test_order_entities_and_group_scope_cannot_change(body):
    assert not compare_constraints(PAIRS[5][0], body)["constraint_match"]


@pytest.mark.parametrize("body", [
    "与折叠两次相比，折叠三次一定更牢固。",
    "与折叠两次相比，折叠四次不必然更牢固。",
    "与折叠三次相比，折叠两次不必然更牢固。",
    "与折叠两次相比，折叠三次不必然更美观。",
    "与折叠两次相比，折叠三次不必然更牢固并应添加胶水。",
])
def test_uncertainty_values_comparison_direction_and_additions_cannot_change(body):
    assert not compare_constraints(PAIRS[6][0], body)["constraint_match"]


@pytest.mark.parametrize("source,body", PAIRS)
def test_punctuation_only_copy_is_still_rejected(source, body):
    result = compare_constraints(source, source.replace("。", "！"))
    assert result["constraint_match"]  # constraint preservation and rewrite quality are separate
    assert result["status"] == "rejected"
    assert result["codes"] == ["NONVERBATIM_REQUIRED"]


@pytest.mark.parametrize("value", [None, 0, True, "", "陌生句型。", "a" * 2001])
def test_unknown_inputs_never_accepted(value):
    result = compare_constraints(value, PAIRS[0][1])
    assert not result["constraint_match"]
    assert result["status"] == "needs_review"


def test_keyword_salad_does_not_prove_equivalence():
    result = compare_constraints(PAIRS[0][0], "未测量；纸桥的承重能力；本次练习；禁止测量。")
    assert not result["constraint_match"]


def test_constraints_must_not_be_taken_from_title_or_quote():
    result = compare_constraints(PAIRS[0][0], "纸桥使用蓝色纸盒。")
    assert not result["constraint_match"]


def test_offline_report_distinguishes_rule_tests_from_model_quality():
    from scripts.check_claim_constraints import run

    report = run()
    assert report["passed"] and len(report["cases"]) == 10
    assert not report["cloud_calls"]
    assert report["model_quality"] == "not-evaluated"
    assert report["production_acceptance"] == "not-established"


def test_all_unknown_or_unsupported_additions_require_review():
    for source, body in PAIRS:
        result = compare_constraints(source, body + "附加任意建议")
        assert result["status"] != "supported_constraints_match"
        assert result["review_required"]
