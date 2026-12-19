"""Source-bound template rendering experiment, not free-form LLM summarization."""

from jsonschema import ValidationError, validate

from brainhub.platform.claim_constraints import compare_constraints, parse_claim
from brainhub.platform.local_model import SCHEMA

VERSION = "source-bound-templates-v1"
LABELS = {"past_unperformed": "过去未执行", "necessary_condition": "必要条件",
          "ordered_operations": "操作顺序", "uncertain_comparison": "不确定比较"}
SAFE_CODES = {"TEMPLATE_SOURCE_UNSUPPORTED", "TEMPLATE_PLAN_INVALID", "TEMPLATE_RENDER_INVALID"}


class TemplateError(Exception):
    pass


def _variants(claim):
    s = {slot.role: slot.surface for slot in claim.slots}
    if claim.kind == "past_unperformed":
        return (
            f"{s['context']}未对{s['object']}进行{s['action']}。",
            f"{s['context']}没有{s['action']}{s['object']}。",
        )
    if claim.kind == "necessary_condition":
        return (
            f"只有在{s['condition_a']}且{s['condition_b']}时，才{s['action']}。",
            f"{s['condition_a']}且{s['condition_b']}时，方可{s['action']}。",
        )
    if claim.kind == "ordered_operations":
        return (
            f"先将{s['entity']}按{s['first_key']}分组，然后在各组内部按{s['second_key']}排序。",
            f"先按{s['first_key']}对{s['entity']}分组，再在各组内部按{s['second_key']}排序。",
        )
    return (
        f"与{s['right']}相比，{s['left']}不必然更{s['property']}。",
        f"{s['left']}不一定比{s['right']}更{s['property']}。",
    )


def source_options(sources):
    if (not isinstance(sources, (list, tuple)) or not 1 <= len(sources) <= 6
            or any(not isinstance(s, str) or not 8 <= len(s) <= 1200 for s in sources)):
        raise TemplateError("TEMPLATE_SOURCE_UNSUPPORTED")
    options = []
    for source in sources:
        claim = parse_claim(source)
        if claim is None or claim.kind not in LABELS:
            raise TemplateError("TEMPLATE_SOURCE_UNSUPPORTED")
        valid = {f"{claim.kind}-{index}": body for index, body in enumerate(_variants(claim))
                 if compare_constraints(source, body)["status"] == "supported_constraints_match"}
        if not valid:
            raise TemplateError("TEMPLATE_SOURCE_UNSUPPORTED")
        options.append(valid)
    return options


def plan_schema(sources):
    options = source_options(sources)
    return {"type": "object", "required": ["facts"], "additionalProperties": False,
            "properties": {"facts": {"type": "array", "minItems": len(sources),
                "maxItems": len(sources), "items": {"oneOf": [
                    {"type": "object", "required": ["sentence_id", "template"],
                     "additionalProperties": False,
                     "properties": {"sentence_id": {"type": "integer", "const": i},
                                    "template": {"type": "string", "enum": list(allowed)}}}
                    for i, allowed in enumerate(options)]}}}}


def render_plan(sources, plan):
    try:
        validate(plan, plan_schema(sources))
        rows = plan["facts"]
        ids = [row["sentence_id"] for row in rows]
        if any(type(i) is not int for i in ids) or sorted(ids) != list(range(len(sources))):
            raise ValueError
    except (ValidationError, ValueError, KeyError, TypeError):
        raise TemplateError("TEMPLATE_PLAN_INVALID") from None
    options = source_options(sources)
    cards = []
    for row in sorted(rows, key=lambda item: item["sentence_id"]):
        index = row["sentence_id"]
        source = sources[index]
        body = options[index][row["template"]]
        if compare_constraints(source, body)["status"] != "supported_constraints_match":
            raise TemplateError("TEMPLATE_RENDER_INVALID")
        kind = parse_claim(source).kind
        cards.append({"title": "来源约束：" + LABELS[kind], "body": body,
                      "source_index": 0, "quote": source, "sentence_id": index,
                      "generation_method": VERSION, "model_role": "template-selection-only",
                      "review_required": True, "acceptance": "not-established"})
    # Check the unchanged generic card schema; annotations are local metadata only.
    try:
        validate({"cards": [{k: card[k] for k in ("title", "body", "source_index", "quote")}
                            for card in cards]}, SCHEMA)
    except ValidationError:
        raise TemplateError("TEMPLATE_RENDER_INVALID") from None
    return cards
