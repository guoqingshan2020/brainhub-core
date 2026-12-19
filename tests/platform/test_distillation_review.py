"""Review workflow safety using only authored fictional fixtures."""

import copy
import json
import sys

import pytest

from brainhub.platform import distillation_review as review
from scripts import check_distillation_review as demo


@pytest.fixture
def package():
    return demo.fixture_package()


def panel(package):
    return [demo.fixture_review(package, who) for who in ("sim-a", "sim-b")]


def rebind_ledger(package):
    package["ledger_sha256"] = review.freeze_ledger({
        key: package[key] for key in ("sources", "core_claims")})


def test_default_no_review_cannot_pass(package):
    result = review.assess_reviews(package, [])
    assert result["status"] == "awaiting_review" and result["metrics"] is None
    assert result["review_basis"] == "none"
    assert result["publication_allowed"] is False


def test_single_reviewer_is_not_two(package):
    result = review.assess_reviews(package, panel(package)[:1])
    assert result["status"] == "awaiting_review"


def test_agreement_metrics_do_not_authorize_acceptance(package):
    result = review.assess_reviews(package, panel(package))
    assert result["status"] == "ready_for_quality_review"
    for metric in ("source_support", "required_coverage", "declared_evidence_validity"):
        assert result["metrics"][metric] == {"numerator": 4, "denominator": 4, "ratio": 1.0}
    assert result["review_basis"] == "simulated"
    assert not result["identity_verified"] and not result["publication_allowed"]
    assert result["acceptance"] == "not-established"
    assert result["human_semantic_review"] == "pending"


def test_declared_humans_still_not_attested(package):
    reviews = panel(package)
    for row in reviews:
        row["kind"] = "human-declared"
    result = review.assess_reviews(package, reviews)
    assert result["review_basis"] == "human-declared-unverified"
    assert result["identity_verified"] is False and result["human_semantic_review"] == "pending"


@pytest.mark.parametrize("label,expected", [
    ("contradicted", "blocked"), ("unsupported", "blocked"), ("unverifiable", "blocked"),
    ("ambiguous", "needs_review"),
])
def test_bad_or_ambiguous_labels_never_supported(package, label, expected):
    reviews = [demo.fixture_review(package, who, {"claim-0": label})
               for who in ("sim-a", "sim-b")]
    result = review.assess_reviews(package, reviews)
    assert result["status"] == expected
    assert result["metrics"]["source_support"]["numerator"] == 3
    assert result["metrics"]["required_coverage"]["numerator"] == 3


def test_disagreement_has_no_merged_metrics(package):
    a = demo.fixture_review(package, "sim-a")
    b = demo.fixture_review(package, "sim-b", {"claim-0": "unsupported"})
    result = review.assess_reviews(package, [a, b])
    assert result["status"] == "needs_adjudication" and result["metrics"] is None
    assert result["disagreement_count"] == 1


def test_evidence_or_coverage_disagreement_also_conflicts(package):
    reviews = panel(package)
    reviews[1]["decisions"][0]["covered_core_ids"] = []
    assert review.assess_reviews(package, reviews)["status"] == "needs_adjudication"


def adjudication(package, reviews, labels=None):
    return {"parent_review_sha256": [review.digest(r) for r in reviews],
            "review": demo.fixture_review(package, "sim-c", labels)}


def test_distinct_bound_adjudicator_resolves_conflict(package):
    reviews = panel(package)
    reviews[1] = demo.fixture_review(package, "sim-b", {"claim-0": "unsupported"})
    resolution = adjudication(package, reviews, {"claim-0": "unsupported"})
    result = review.assess_reviews(package, reviews, resolution)
    assert result["status"] == "blocked" and result["adjudicated_count"] == 1
    assert result["adjudication_sha256"] == review.digest(resolution["review"])


@pytest.mark.parametrize("mutation", [
    lambda a: a["parent_review_sha256"].__setitem__(0, "f" * 64),
    lambda a: a["review"].update(reviewer_id="sim-a"),
    lambda a: a["review"].update(package_sha256="f" * 64),
    lambda a: a.update(extra=True),
])
def test_invalid_adjudication_blocks(package, mutation):
    reviews = panel(package)
    reviews[1] = demo.fixture_review(package, "sim-b", {"claim-0": "unsupported"})
    resolution = adjudication(package, reviews)
    mutation(resolution)
    with pytest.raises(review.ReviewError):
        review.assess_reviews(package, reviews, resolution)


def test_adjudicator_cannot_overturn_agreed_claim(package):
    reviews = panel(package)
    reviews[1] = demo.fixture_review(package, "sim-b", {"claim-0": "unsupported"})
    resolution = adjudication(package, reviews, {"claim-1": "unsupported"})
    with pytest.raises(review.ReviewError, match="REVIEW_ADJUDICATION_SCOPE_INVALID"):
        review.assess_reviews(package, reviews, resolution)


def test_adjudication_requires_two_conflicting_reviews(package):
    reviews = panel(package)
    with pytest.raises(review.ReviewError, match="REVIEW_ADJUDICATION_INVALID"):
        review.assess_reviews(package, reviews, adjudication(package, reviews))
    with pytest.raises(review.ReviewError, match="REVIEW_ADJUDICATION_INVALID"):
        review.assess_reviews(package, reviews[:1], adjudication(package, reviews))


@pytest.mark.parametrize("change", [
    lambda p: p["claims"][0].update(text="不同候选，旧审核不能沿用。"),
    lambda p: p["generation"].update(run_id="another-run"),
    lambda p: p["core_claims"][0].update(required=False),
    lambda p: p["sources"][0].update(text=p["sources"][0]["text"] + "新句子。"),
    lambda p: p["claims"][0]["evidence"].clear(),
])
def test_any_content_change_invalidates_old_reviews(package, change):
    reviews = panel(package)
    change(package)
    rebind_ledger(package)
    with pytest.raises(review.ReviewError, match="REVIEW_CONTENT_CHANGED"):
        review.assess_reviews(package, reviews)


def test_ledger_change_without_rebind_is_invalid(package):
    package["core_claims"][0]["required"] = False
    with pytest.raises(review.ReviewError, match="REVIEW_LEDGER_BINDING_INVALID"):
        review.validate_package(package)


@pytest.mark.parametrize("change", [
    lambda e: e.update(start=True), lambda e: e.update(start=0.0),
    lambda e: e.update(end=1000000), lambda e: e.update(start=-1),
    lambda e: e.update(end=0), lambda e: e.update(quote="不是指定证据。"),
    lambda e: e.update(source_id="unknown-source"),
])
def test_bad_evidence_references_fail_closed(package, change):
    change(package["claims"][0]["evidence"][0])
    with pytest.raises(review.ReviewError):
        review.validate_package(package)


def test_duplicate_evidence_rejected(package):
    evidence = package["claims"][0]["evidence"]
    evidence.append(copy.deepcopy(evidence[0]))
    with pytest.raises(review.ReviewError, match="REVIEW_EVIDENCE_DUPLICATE"):
        review.validate_package(package)


@pytest.mark.parametrize("part", ["sources", "core_claims", "claims"])
def test_duplicate_ids_rejected(package, part):
    package[part].append(copy.deepcopy(package[part][0]))
    with pytest.raises(review.ReviewError, match="REVIEW_DUPLICATE_ID"):
        review.validate_package(package)


@pytest.mark.parametrize("mutation", [
    lambda r: r["decisions"].pop(),
    lambda r: r["decisions"].append(copy.deepcopy(r["decisions"][0])),
    lambda r: r["decisions"][0].update(claim_id="unknown"),
    lambda r: r["decisions"][0].update(label="accepted"),
    lambda r: r["decisions"][0].update(reason="  "),
    lambda r: r["decisions"][0].update(evidence_valid=False),
    lambda r: r["decisions"][0].update(covered_core_ids=["unknown"]),
    lambda r: r["decisions"][0].update(label="unsupported"),
    lambda r: r["decisions"][0].update(extra="bad"),
    lambda r: r.update(kind="authenticated-human"),
    lambda r: r.update(reviewer_id="sim-a\n"),
    lambda r: r.update(package_sha256="f" * 64 + "\n"),
])
def test_invalid_review_records_rejected(package, mutation):
    record = demo.fixture_review(package, "sim-a")
    mutation(record)
    with pytest.raises(review.ReviewError):
        review.validate_review(package, record)


def test_missing_evidence_cannot_be_supported(package):
    package["claims"][0]["evidence"] = []
    record = demo.fixture_review(package, "sim-a")
    with pytest.raises(review.ReviewError, match="REVIEW_SUPPORTED_EVIDENCE_REQUIRED"):
        review.validate_review(package, record)
    record["decisions"][0].update(label="unverifiable", covered_core_ids=[])
    review.validate_review(package, record)


def test_missing_core_coverage_not_hidden_by_all_supported(package):
    reviews = panel(package)
    for row in reviews:
        row["decisions"][0]["covered_core_ids"] = []
    result = review.assess_reviews(package, reviews)
    assert result["status"] == "coverage_gap"
    assert result["metrics"]["source_support"]["ratio"] == 1
    assert result["metrics"]["required_coverage"]["ratio"] == 0.75


def test_no_required_claims_coverage_is_not_fake_100_percent(package):
    for core in package["core_claims"]:
        core["required"] = False
    rebind_ledger(package)
    result = review.assess_reviews(package, panel(package))
    assert result["metrics"]["required_coverage"] == {
        "numerator": 0, "denominator": 0, "ratio": None}


@pytest.mark.parametrize("kind", ["same-id", "three-reviewers", "not-list"])
def test_panel_contract(package, kind):
    reviews = panel(package)
    if kind == "same-id":
        reviews[1]["reviewer_id"] = reviews[0]["reviewer_id"]
    elif kind == "three-reviewers":
        reviews.append(demo.fixture_review(package, "sim-c"))
    else:
        reviews = None
    with pytest.raises(review.ReviewError):
        review.assess_reviews(package, reviews)


def test_reason_differences_not_semantic_disagreement(package):
    reviews = panel(package)
    reviews[1]["decisions"][0]["reason"] = "不同的模拟审核理由。"
    assert review.assess_reviews(package, reviews)["disagreement_count"] == 0


def test_json_key_order_is_not_content_change(package):
    reordered = {key: package[key] for key in reversed(list(package))}
    assert review.validate_package(reordered) == review.validate_package(package)


def test_reports_never_echo_content_or_reviewer_ids(package):
    reviews = panel(package)
    before = copy.deepcopy((package, reviews))
    text = json.dumps(review.assess_reviews(package, reviews), ensure_ascii=False)
    assert all(c["text"] not in text for c in package["claims"] + package["core_claims"])
    assert all(r["reviewer_id"] not in text for r in reviews)
    assert (package, reviews) == before


def test_validation_error_is_fixed_code_not_private_content(package):
    package["secret-field"] = "PRIVATE_DATA_MUST_NOT_ESCAPE"
    with pytest.raises(review.ReviewError) as caught:
        review.validate_package(package)
    assert str(caught.value) == "REVIEW_PACKAGE_INVALID"


def test_offline_rehearsal_is_not_model_quality():
    result = demo.run()
    assert result["passed"] and result["case_count"] == 8
    assert not result["cloud_calls"] and not result["publication_allowed"]
    assert result["human_semantic_review"] == "pending"
    assert result["model_quality"] == "not-evaluated"


def test_report_exclusive_write(tmp_path, monkeypatch, capsys):
    target = tmp_path / "report.json"
    monkeypatch.setattr(sys, "argv", ["demo", "--report", str(target)])
    assert demo.main() == 0
    before = target.read_bytes()
    with pytest.raises(FileExistsError):
        demo.main()
    assert target.read_bytes() == before
    capsys.readouterr()


def test_evidence_validity_metric_cannot_count_missing_evidence(package):
    package["claims"][0]["evidence"] = []
    record = demo.fixture_review(package, "sim-a", {"claim-0": "unverifiable"})
    record["decisions"][0]["evidence_valid"] = True
    with pytest.raises(review.ReviewError, match="REVIEW_EVIDENCE_DECLARATION_INVALID"):
        review.validate_review(package, record)
