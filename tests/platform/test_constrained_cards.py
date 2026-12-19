"""Bound source roles, never model-authored values or unsupported additions."""

import copy

import pytest

from brainhub.platform import constrained_cards as templates
from brainhub.platform.claim_constraints import compare_constraints

SOURCES = (
    "本次练习未测量木框的承重能力。",
    "只有木框干燥且四边对齐时，才开始组装。",
    "先将木条按长度分组，再在各组内部按宽度排序。",
    "叠放三次不一定比叠放两次更平稳。",
)


def plan(sources=SOURCES):
    return {"facts": [{"sentence_id": i, "template": next(iter(allowed))}
                      for i, allowed in enumerate(templates.source_options(sources))]}


def test_render_preserves_roles_and_never_adds_direction():
    cards = templates.render_plan(SOURCES, plan())
    assert len(cards) == 4
    for source, card in zip(SOURCES, cards):
        assert card["quote"] == source and card["body"] != source
        assert compare_constraints(source, card["body"])["status"] == "supported_constraints_match"
        assert card["review_required"] and card["acceptance"] == "not-established"
        assert card["model_role"] == "template-selection-only"
    assert "由小到大" not in cards[2]["body"] and "升序" not in cards[2]["body"]


@pytest.mark.parametrize("source", SOURCES)
def test_every_allowed_variant_reparses_and_does_not_copy(source):
    for choice, body in templates.source_options((source,))[0].items():
        cards = templates.render_plan((source,), {"facts": [{"sentence_id": 0, "template": choice}]})
        assert cards[0]["body"] == body
        assert compare_constraints(source, body)["status"] == "supported_constraints_match"


@pytest.mark.parametrize("mutation", [
    lambda p: p["facts"].pop(),
    lambda p: p["facts"].append(p["facts"][0]),
    lambda p: p["facts"][0].update(sentence_id=1),
    lambda p: p["facts"][0].update(sentence_id=True),
    lambda p: p["facts"][0].update(template="invented-direction"),
    lambda p: p["facts"][0].update(body="由小到大排序"),
    lambda p: p["facts"][0].update(object="另一对象"),
    lambda p: p.update(advice="必须立即执行"),
    lambda p: p["facts"][0].update(template=p["facts"][1]["template"]),
])
def test_model_cannot_edit_body_slots_or_break_coverage(mutation):
    selected = plan()
    mutation(selected)
    with pytest.raises(templates.TemplateError, match="TEMPLATE_PLAN_INVALID"):
        templates.render_plan(SOURCES, selected)


@pytest.mark.parametrize("source", ["陌生句型不应由模板自动处理。", "", "a" * 1201,
                                      "纸板只要干燥就开始压印。"])
def test_unknown_sources_rejected(source):
    with pytest.raises(templates.TemplateError, match="TEMPLATE_SOURCE_UNSUPPORTED"):
        templates.source_options((source,))


def test_cannot_select_exact_copy_variant():
    source = SOURCES[0]
    allowed = templates.source_options((source,))[0]
    rendered = next(iter(allowed.values()))
    alternate = templates.source_options((rendered,))[0]
    assert rendered not in alternate.values()


def test_reordering_plan_does_not_reorder_source_cards():
    selected = plan()
    selected["facts"].reverse()
    cards = templates.render_plan(SOURCES, selected)
    assert [c["sentence_id"] for c in cards] == [0, 1, 2, 3]


def test_input_not_modified():
    selected = plan()
    previous = copy.deepcopy(selected)
    templates.render_plan(SOURCES, selected)
    assert selected == previous


def test_output_is_not_free_form_llm_summary():
    card = templates.render_plan(SOURCES, plan())[0]
    assert card["generation_method"] == "source-bound-templates-v1"
    assert card["model_role"] == "template-selection-only"
    assert "summary_quality_passed" not in card
