"""Offline safety/quality tests; no provider credentials or network required."""
import io
import json
import urllib.error
import urllib.request

import pytest

from scripts import check_cloud_quality as cloud


@pytest.fixture(autouse=True)
def isolated_key(monkeypatch, tmp_path):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.setattr(cloud, "KEY_FILE", tmp_path / "key.txt")
    monkeypatch.setattr(urllib.request.OpenerDirector, "open",
                        lambda *a, **kw: pytest.fail("Unexpected network"))


def test_no_key_is_not_live_success():
    report = cloud.run("beijing", confirmed=True)
    assert report["code"] == "CLOUD_KEY_MISSING"
    assert report["status"] == "not-executed"
    assert not report["passed"] and not report["cloud_calls"]
    assert report["requests_attempted"] == 0


def test_no_confirmation_never_constructs_transport(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fictional-test-key")
    monkeypatch.setattr(cloud, "Client", lambda *a: pytest.fail("No implicit transport"))
    report = cloud.run("singapore")
    assert report["status"] == "preflight-only"
    assert not report["passed"] and not report["cloud_calls"]
    assert "fictional-test-key" not in json.dumps(report)


def test_key_file_and_invalid_key(monkeypatch):
    cloud.KEY_FILE.write_text("fictional-test-key", encoding="utf-8")
    assert cloud.load_key() == "fictional-test-key"
    monkeypatch.setenv("DASHSCOPE_API_KEY", "bad\nkey")
    with pytest.raises(cloud.CloudError, match="CLOUD_KEY_INVALID"):
        cloud.load_key()


def test_error_is_sanitized_and_other_suite_still_runs(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fictional-test-key")
    monkeypatch.setattr(cloud, "distill", lambda c: (_ for _ in ()).throw(
        RuntimeError("private-response-and-secret")))
    monkeypatch.setattr(cloud, "retrieval", lambda c: {"passed": True})
    report = cloud.run("beijing", confirmed=True)
    assert not report["passed"]
    assert report["results"]["embedding"]["passed"]
    assert "private-response" not in json.dumps(report)
    assert "fictional-test-key" not in json.dumps(report)


def test_no_redirect_and_no_proxies(monkeypatch):
    calls = []
    monkeypatch.setattr(urllib.request, "build_opener", lambda *args: calls.extend(args))
    cloud.Client("beijing", "fictional-test-key")
    assert any(isinstance(h, urllib.request.ProxyHandler) and h.proxies == {} for h in calls)
    handler = next(h for h in calls if isinstance(h, cloud.NoRedirect))
    assert handler.redirect_request(None, None, 302, "", {}, "https://invalid.test") is None


def client_with_response(monkeypatch, response):
    client = cloud.Client("beijing", "fictional-test-key")
    monkeypatch.setattr(client.opener, "open", lambda *a, **kw:
                        io.BytesIO(json.dumps(response).encode()))
    return client


def test_request_ceiling_and_usage(monkeypatch):
    client = client_with_response(monkeypatch, {"usage": {"prompt_tokens": 5, "total_tokens": 5}})
    for _ in range(7):
        client.post("embeddings", {})
    with pytest.raises(cloud.CloudError, match="CLOUD_REQUEST_LIMIT"):
        client.post("embeddings", {})
    assert client.attempted == client.successful == 7
    assert sum(u["total_tokens"] for u in client.usage) == 35


@pytest.mark.parametrize("usage", [None, {}, {"prompt_tokens": True, "total_tokens": 2},
                                     {"prompt_tokens": 3, "total_tokens": 2}])
def test_invalid_usage_rejected(monkeypatch, usage):
    client = client_with_response(monkeypatch, {"usage": usage})
    with pytest.raises(cloud.CloudError, match="CLOUD_RESPONSE_INVALID"):
        client.post("embeddings", {})
    assert client.attempted == 1 and client.successful == 0


def test_http_error_body_not_read(monkeypatch):
    client = cloud.Client("beijing", "fictional-test-key")
    class ForbiddenBody(io.BytesIO):
        def read(self, *args):
            pytest.fail("Must not read HTTP error body")
    error = urllib.error.HTTPError("https://invalid.test", 401, "secret", {}, ForbiddenBody())
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(client.opener, "open", fail)
    with pytest.raises(cloud.CloudError, match="CLOUD_AUTH_REJECTED"):
        client.post("embeddings", {})


class FakeGeneration:
    def __init__(self, mutation=None):
        self.calls = []
        self.mutation = mutation

    def post(self, route, payload):
        self.calls.append((route, payload))
        case = cloud.CASES[len(self.calls) - 1]
        body = "；".join(group[0] for group in case["groups"])
        card = {"title": "虚构摘要", "body": body, "quote": case["text"][0:12],
                "source_index": 0}
        if self.mutation:
            self.mutation(card)
        return {"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"cards": [card]})}}]}


def test_generation_only_fixed_fictional_samples():
    client = FakeGeneration()
    assert cloud.distill(client)["passed"]
    assert len(client.calls) == 3
    for (_, payload), case in zip(client.calls, cloud.CASES):
        assert payload["messages"][1]["content"] == case["text"]
        assert payload["max_tokens"] == 1536
        assert not payload["enable_thinking"]


def test_fake_evidence_not_passed():
    result = cloud.distill(FakeGeneration(lambda card: card.update(quote="完全没有出现在原文里的证据")))
    assert not result["passed"]


@pytest.mark.parametrize("mutation", [lambda c: c.update(source_index=1),
                                      lambda c: c.update(source_index=True),
                                      lambda c: c.update(extra="forbidden")])
def test_schema_and_source_enforced(mutation):
    result = cloud.distill(FakeGeneration(mutation))
    assert not result["passed"]
    assert len(result["cases"]) == 3
    assert all(case["code"] == "CLOUD_OUTPUT_SCHEMA_INVALID" for case in result["cases"])


class FakeEmbedding:
    def __init__(self, corrupt=None):
        self.calls = []
        self.corrupt = corrupt
        self.lookup = {text: i for i, (_, text) in enumerate(cloud.DOCUMENTS)}
        self.lookup.update({text: i for i, (_, text) in enumerate(cloud.QUERIES)})

    def post(self, route, payload):
        self.calls.append((route, payload))
        data = []
        for index, text in enumerate(payload["input"]):
            vector = [0.] * 1024
            vector[self.lookup[text]] = 1.
            data.append({"index": index, "embedding": vector})
        if self.corrupt:
            self.corrupt(data)
        return {"data": list(reversed(data))}


def test_embedding_batching_ranking_and_index_order():
    client = FakeEmbedding()
    result = cloud.retrieval(client)
    assert result["passed"] and result["recall_at_1"] == result["mrr"] == 1.
    assert [len(p["input"]) for _, p in client.calls] == [10, 2, 10, 2]


@pytest.mark.parametrize("corrupt", [
    lambda data: data[0].update(embedding=[0.] * 1024),
    lambda data: data[0].update(embedding=[float("nan")] * 1024),
    lambda data: data[0].update(embedding=[1.] * 512),
    lambda data: data[0].update(index=True),
    lambda data: data[0].update(index=1),
])
def test_invalid_vectors_rejected(corrupt):
    with pytest.raises(Exception):
        cloud.retrieval(FakeEmbedding(corrupt))


@pytest.mark.parametrize("content", [
    'BAILIAN_WORKSPACE_ID=fictional-workspace\nDASHSCOPE_API_KEY=fictional-test-key',
    '# comment\nexport DASHSCOPE_API_KEY="fictional-test-key"\nBAILIAN_WORKSPACE_ID=fictional',
    "DASHSCOPE_API_KEY='fictional-test-key'",
])
def test_assignment_file_reads_only_key(content):
    cloud.KEY_FILE.write_text(content, encoding="utf-8-sig")
    assert cloud.load_key() == "fictional-test-key"
    report = cloud.run("beijing")
    assert report["credentials_present"]
    assert "fictional-test-key" not in json.dumps(report)
    assert "fictional-workspace" not in json.dumps(report)


@pytest.mark.parametrize("content", [
    'DASHSCOPE_API_KEY=a\nDASHSCOPE_API_KEY=b',
    'OTHER_SECRET=fictional\nDASHSCOPE_API_KEY=a',
    'DASHSCOPE_API_KEY="unterminated',
    'DASHSCOPE_API_KEY=a\ninvalid-line',
])
def test_ambiguous_assignment_file_rejected(content):
    cloud.KEY_FILE.write_text(content, encoding="utf-8")
    with pytest.raises(cloud.CloudError, match="CLOUD_KEY_INVALID"):
        cloud.load_key()


@pytest.mark.parametrize("quote", ["低温会减慢发酵", "短"])
def test_short_quote_rejected_without_losing_case_results(quote):
    result = cloud.distill(FakeGeneration(lambda card: card.update(quote=quote)))
    assert not result["passed"]
    assert len(result["cases"]) == 3
    assert all(row["code"] == "CLOUD_OUTPUT_SCHEMA_INVALID" for row in result["cases"])


def test_prompt_identity_and_no_case_answers_in_system_prompt():
    for case in cloud.CASES:
        payload = cloud.generation_payload(case)
        assert payload["messages"][1]["content"] == case["text"]
        assert case["text"] not in payload["messages"][0]["content"]
    assert cloud.PROMPT_VERSION == "cloud-evidence-distill-v3"
    assert "不得新增" in cloud.SYSTEM_PROMPT
    assert "至少8个字符" in cloud.SYSTEM_PROMPT


def test_one_bad_case_does_not_hide_other_cases():
    class OneBadCase(FakeGeneration):
        def post(self, route, payload):
            result = super().post(route, payload)
            if len(self.calls) == 2:
                result["choices"][0]["finish_reason"] = "length"
            return result
    result = cloud.distill(OneBadCase())
    assert not result["passed"]
    assert [row["passed"] for row in result["cases"]] == [True, False, True]
    assert result["cases"][1]["code"] == "CLOUD_OUTPUT_SCHEMA_INVALID"


def test_case_error_does_not_leak_provider_or_secret_text():
    class FailCase:
        def post(self, *args):
            raise RuntimeError("fictional-private-key-and-response")
    result = cloud.distill(FailCase())
    assert not result["passed"]
    assert len(result["cases"]) == 3
    assert "fictional-private" not in json.dumps(result)


@pytest.mark.parametrize("suite", ["distillation", "embedding"])
def test_selected_suite_does_not_run_unselected_evaluation(monkeypatch, suite):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fictional-test-key")
    def forbidden(client):
        pytest.fail("Unselected suite must not run")
    monkeypatch.setattr(cloud, "distill", (lambda c: {"passed": True})
                        if suite == "distillation" else forbidden)
    monkeypatch.setattr(cloud, "retrieval", (lambda c: {"passed": True})
                        if suite == "embedding" else forbidden)
    report = cloud.run("beijing", True, suite)
    assert report["passed"]
    assert set(report["results"]) == {suite}
    assert report["selected_suite"] == suite
    assert report["acceptance"] == "not-established"
    assert report["human_semantic_review"] == "pending"


def test_invalid_suite_rejected_before_transport():
    with pytest.raises(ValueError, match="Unsupported evaluation suite"):
        cloud.run("beijing", True, "invalid")



def test_title_or_quote_cannot_rescue_missing_body_concepts():
    result = cloud.distill(FakeGeneration(lambda c: c.update(
        title="干燥积水通风逐步疼痛休息低温预热冷却", body="该记录描述了一些情况。")))
    assert not result["passed"]
    assert all(row["concepts_covered"] == 0 for row in result["cases"])


def test_exact_body_quote_still_fails_existing_nonverbatim_gate():
    def copy_quote(card):
        card["body"] = card["quote"]
    result = cloud.distill(FakeGeneration(copy_quote))
    assert not result["passed"]
    assert all(row["non_verbatim"] == 0 for row in result["cases"])


def test_keyword_rubric_is_not_a_general_faithfulness_proof():
    # Deliberately show the current metric's limitation instead of claiming semantic acceptance.
    result = cloud.distill(FakeGeneration(lambda c: c.update(
        body=c["body"] + "；此外还应使用原文没有提到的蓝色容器。")))
    assert result["passed"]  # narrow metric misses an unsupported added instruction
    assert cloud.grade_distillation is not None
