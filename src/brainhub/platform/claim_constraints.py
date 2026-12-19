"""Offline controlled-Chinese constraint parser; never a general entailment oracle.

Only complete, explicitly supported sentence forms are recognized. Unknown language
requires review, not keyword-based acceptance. Not imported by production workers.
"""

from dataclasses import dataclass
import re

VERSION = "controlled-claim-constraints-v1"
TEXT = r"[\u4e00-\u9fff0-9]{1,80}"
CONTEXT = r"(?:这次|本次)(?:练习|记录|观察)"


@dataclass(frozen=True)
class Slot:
    role: str
    value: str
    surface: str
    start: int
    end: int


@dataclass(frozen=True)
class Claim:
    kind: str
    slots: tuple[Slot, ...]

    def signature(self):
        return self.kind, tuple(sorted((slot.role, slot.value) for slot in self.slots))


def group(name, expression=TEXT):
    return f"(?P<{name}>{expression})"


# Each alternative is a complete construction, not a bag of keywords.
# Alias only grammar operators with the same role; entity/action strings stay literal.
FORMS = (
    ("past_unperformed", group("context", CONTEXT) + group("polarity", "未|没有")
     + group("action", "测量|测试|比较") + group("object")),
    ("past_unperformed", group("context", CONTEXT) + group("polarity", "未|没有")
     + "对" + group("object") + "(?:进行|开展)" + group("action", "测量|测试|比较")),
    ("necessary_condition", group("necessity", "只有") + "(?:在)?" + group("condition_a")
     + "且" + group("condition_b") + "时，才" + group("action")),
    ("necessary_condition", group("condition_a") + "且" + group("condition_b")
     + "时，" + group("necessity", "方可") + group("action")),
    ("ordered_operations", "先将" + group("entity") + "按" + group("first_key")
     + "分组，(?:再|然后)在各组内部按" + group("second_key") + "排序"),
    ("ordered_operations", "先按" + group("first_key") + "对" + group("entity")
     + "分组，(?:再|然后)在各组内部按" + group("second_key") + "排序"),
    ("uncertain_comparison", group("left") + group("modality", "不一定|不必然")
     + "比" + group("right") + "更" + group("property")),
    ("uncertain_comparison", "与" + group("right") + "相比，" + group("left")
     + group("modality", "不一定|不必然") + "更" + group("property")),
)
PATTERNS = tuple((kind, re.compile(expression + r"[。！？]?")) for kind, expression in FORMS)


def canonical(role, value):
    if role == "context":
        return value.replace("这次", "本次", 1)
    if role == "polarity":
        return "past_not_performed"
    if role == "necessity":
        return "necessary_not_sufficient"
    if role == "modality":
        return "not_guaranteed"
    return value


def parse_claim(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        return None
    cleaned = text.strip()
    offset = len(text) - len(text.lstrip())
    matches = []
    for kind, pattern in PATTERNS:
        match = pattern.fullmatch(cleaned)
        if match is None:
            continue
        slots = tuple(Slot(role, canonical(role, value), value,
                           offset + match.start(role), offset + match.end(role))
                      for role, value in match.groupdict().items())
        matches.append(Claim(kind, slots))
    # Ambiguous grammars fail closed instead of choosing the first interpretation.
    if not matches or len({claim.signature() for claim in matches}) != 1:
        return None
    return matches[0]


def normalized(text):
    return re.sub(r"[\W_]+", "", text, flags=re.UNICODE)


def compare_constraints(source, body):
    """Compare supported full constructions; a match never grants publication."""
    original, rewritten = parse_claim(source), parse_claim(body)
    result = {"version": VERSION, "constraint_match": False, "status": "needs_review",
              "codes": [], "review_required": True, "semantic_acceptance": "not-established"}
    if original is None:
        result["codes"] = ["SOURCE_CONSTRUCTION_UNSUPPORTED"]
        return result
    if rewritten is None:
        result["codes"] = ["BODY_CONSTRUCTION_UNSUPPORTED"]
        return result
    if original.kind != rewritten.kind:
        result["status"] = "rejected"
        result["codes"] = ["CONSTRAINT_KIND_CHANGED"]
        return result
    left = {slot.role: slot.value for slot in original.slots}
    right = {slot.role: slot.value for slot in rewritten.slots}
    changed = sorted(role for role in left.keys() | right.keys()
                     if left.get(role) != right.get(role))
    if changed:
        result.update(status="rejected", codes=["CONSTRAINT_SLOT_CHANGED"], changed_roles=changed)
        return result
    result["constraint_match"] = True
    if normalized(source) == normalized(body):
        result.update(status="rejected", codes=["NONVERBATIM_REQUIRED"])
    else:
        result["status"] = "supported_constraints_match"
    return result
