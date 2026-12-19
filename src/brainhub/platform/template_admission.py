"""Conservative experimental source admission, not semantic entailment.

Separate from frozen parser/renderer protocols. Never imported by production.
"""

from brainhub.platform import claim_constraints, constrained_cards

VERSION = "template-source-admission-v1"
# Deliberately over-restrictive: substring hits can reject harmless compounds.
# These are review signals, not a complete Chinese logical-operator lexicon.
REVIEW_MARKERS = (
    "且", "或", "如果", "除非", "否则", "只有", "只要", "才", "方可",
    "不", "未", "没有", "禁止", "必须", "应当", "先", "再", "然后",
    "按", "比", "更", "至少", "至多", "所有", "任何", "每", "并", "以及",
)
GRAMMAR_ROLES = frozenset({"context", "polarity", "necessity", "modality"})


class AdmissionError(Exception):
    pass


def assess_source(source):
    """Only span metadata and fixed codes; never return source text or slot values."""
    result = {"version": VERSION, "eligible": False, "status": "needs_review",
              "codes": [], "flagged_slots": [], "review_required": True,
              "semantic_acceptance": "not-established"}
    claim = claim_constraints.parse_claim(source)
    if claim is None:
        result["codes"] = ["SOURCE_CONSTRUCTION_UNSUPPORTED"]
        return result
    for slot in claim.slots:
        if slot.role not in GRAMMAR_ROLES and any(m in slot.surface for m in REVIEW_MARKERS):
            result["flagged_slots"].append({"role": slot.role, "start": slot.start,
                                            "end": slot.end})
    if result["flagged_slots"]:
        result["codes"] = ["SOURCE_OPAQUE_SLOT_REVIEW_REQUIRED"]
        return result
    try:
        constrained_cards.source_options((source,))
    except constrained_cards.TemplateError:
        result["codes"] = ["SOURCE_NO_RENDERABLE_VARIANT"]
        return result
    result.update(eligible=True, status="eligible_for_template_experiment")
    return result


def assess_sources(sources):
    if (not isinstance(sources, (list, tuple)) or not 1 <= len(sources) <= 6):
        raise AdmissionError("TEMPLATE_ADMISSION_INVALID_INPUT")
    return [assess_source(source) for source in sources]


def render_admitted_plan(sources, plan):
    """Preflight all sources before inspecting model plan; no partial rendering."""
    assessments = assess_sources(sources)
    if not all(row["eligible"] for row in assessments):
        raise AdmissionError("TEMPLATE_ADMISSION_REVIEW_REQUIRED")
    cards = constrained_cards.render_plan(sources, plan)
    for card in cards:
        card["admission_version"] = VERSION
    return cards
