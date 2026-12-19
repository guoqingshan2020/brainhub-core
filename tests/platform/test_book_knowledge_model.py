"""Fictional table/knowledge data; no model, network or production database."""

import json
from types import SimpleNamespace

import pytest

from brainhub.platform.book_knowledge import semantic_pairs
from brainhub.platform.knowledge_model import KnowledgeModel, bind_units
from brainhub.platform.summary_model import raw_source
from brainhub.platform.table_context import attach_table_context
from brainhub.worker.processing import ProcessingError


def source(text, ident="fictional", region="table-1"):
    return {
        "id": ident,
        "content": text,
        "locator": {"page_start": 1, "table_region_id": region, "block_type": "table"},
    }


def test_whole_table_requires_every_cell_in_same_permitted_scope():
    chunks = [source("Fictional label"), source("Fictional value", "second")]
    structure = {
        "layout": {
            "regions": [
                {
                    "kind": "table",
                    "id": "table-1",
                    "page": 1,
                    "rows": [["Fictional label", "Fictional value"]],
                }
            ]
        }
    }
    attach_table_context(chunks[:1], structure, chunks)
    ctx = chunks[0]["table_context"]
    assert (
        ctx["status"] == "unverified" and ctx["rows"] == structure["layout"]["regions"][0]["rows"]
    )
    prepared = raw_source(chunks[0])
    assert any(e["chunk_id"] == "second" for e in prepared["evidence"])
    attach_table_context(chunks[:1], structure, chunks[:1])
    assert chunks[0]["table_context"]["reason"] == "CELLS_OUTSIDE_SCOPE_OR_UNRESOLVED"
    assert "rows" not in chunks[0]["table_context"]
    assert "second" not in json.dumps(raw_source(chunks[0]))


def test_table_budget_drops_whole_not_partial_cells():
    chunk = source("x" * 1800)
    structure = {
        "layout": {
            "regions": [{"kind": "table", "id": "table-1", "page": 1, "rows": [["x" * 1800]]}]
        }
    }
    attach_table_context([chunk], structure, [chunk])
    assert chunk["table_context"]["reason"] == "TABLE_CONTEXT_BUDGET"
    assert "rows" not in chunk["table_context"]


def unit(citations=None):
    return {
        "kind": "claim",
        "name": "Dry assembly",
        "statement": "Assemble only when dry.",
        "conditions": ["The fictional box is dry"],
        "exceptions": [],
        "citations": citations or [{"source_index": 0, "evidence_index": 0}],
    }


def test_units_bound_independently_and_account_for_unextracted_sources():
    sources = [raw_source(source("Fictional box must be dry."))] * 2
    result = {"units": [unit()], "uncovered_sources": [1]}
    units = bind_units(result, sources)
    assert units[0]["conditions"] == ["The fictional box is dry"]
    assert units[0]["evidence"] == [sources[0]["evidence"][0]]
    for missed in ([], [0, 1], [9], [True]):
        with pytest.raises(Exception):
            bind_units({**result, "uncovered_sources": missed}, sources)


@pytest.mark.parametrize("index", [-1, True, 99])
def test_unit_invalid_evidence_rejected(index):
    with pytest.raises(Exception):
        bind_units(
            {
                "units": [unit([{"source_index": index, "evidence_index": 0}])],
                "uncovered_sources": [],
            },
            [raw_source(source("Fictional original evidence."))],
        )


def test_knowledge_model_uses_separate_schema_and_keeps_review_status():
    model = KnowledgeModel.__new__(KnowledgeModel)
    model.backend, model.model, model.identity = (
        "authorized-cloud",
        "fixture",
        {"review_required": True},
    )
    output = {"units": [unit()], "uncovered_sources": []}
    calls = []

    def post(payload):
        calls.append(payload)
        return {
            "model": "fixture",
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(output)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        }

    model.transport = SimpleNamespace(_post=post)
    sources = [raw_source(source("Fictional box must be dry."))]
    result = model.summarize(sources, "knowledge-extraction")
    assert result["metadata"]["units"][0]["kind"] == "claim"
    assert result["metadata"]["review_required"] is True
    assert "uncovered_sources" in calls[0]["messages"][0]["content"]
    output["units"][0]["statement"] = " "
    with pytest.raises(ProcessingError, match="KNOWLEDGE_EVIDENCE_INVALID"):
        model.summarize(sources, "knowledge-extraction")


def test_cosine_suggestions_not_cross_kind_or_equivalence():
    units = [
        {"id": "a", "kind": "concept", "name": "A"},
        {"id": "b", "kind": "concept", "name": "B"},
        {"id": "c", "kind": "claim", "name": "C"},
    ]
    vectors = [[1.0] + [0.0] * 7] * 3
    pairs = semantic_pairs(units, vectors)
    assert len(pairs) == 1 and pairs[0]["left"] == "a" and pairs[0]["right"] == "b"
    for bad in ([[0.0] * 8] * 3, [[float("nan")] * 8] * 3, vectors[:1], [[1.0] * 7] * 3):
        with pytest.raises(ValueError):
            semantic_pairs(units, bad)
