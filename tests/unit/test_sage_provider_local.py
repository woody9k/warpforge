"""Local OpenAI-compatible provider — pure-unit tests (backlog S-1 remainder).

No server, no network, no key: every test drives the provider against an
``httpx.MockTransport``, which answers requests in-process.  Nothing here needs
Ollama/LM Studio/vLLM running, and the mock provider remains the default and
the CI spine.

What is deliberately *not* covered: a single real HTTP call to a real local
server (see `docs/limitations.md` S1c).
"""

from __future__ import annotations

import json

import httpx
import pytest


BASE_URL = "http://localhost:11434/v1"
SECRET = "local-key-unit-test-secret-value"


# ------------------------------------------------------------------- helpers

def _json_response(*, text: str = '{"ok": true}', model: str = "llama3.1:8b",
                   usage: dict | None = {"prompt_tokens": 1200,
                                         "completion_tokens": 34},
                   finish_reason: str = "stop",
                   refusal: str | None = None) -> dict:
    message: dict = {"role": "assistant", "content": text}
    if refusal is not None:
        message["refusal"] = refusal
    body: dict = {
        "id": "chatcmpl-1", "object": "chat.completion", "model": model,
        "choices": [{"index": 0, "message": message,
                     "finish_reason": finish_reason}],
    }
    if usage is not None:
        body["usage"] = usage
    return body


@pytest.fixture()
def gateway(monkeypatch):
    monkeypatch.setenv("FORGE_SAGE_LOCAL_BASE_URL", BASE_URL)
    monkeypatch.setenv("FORGE_SAGE_LOCAL_MODEL", "llama3.1:8b")
    monkeypatch.setenv("FORGE_SAGE_LOCAL_API_KEY", SECRET)
    monkeypatch.delenv("FORGE_SAGE_PROVIDER", raising=False)
    from apps.coordinator import sage_gateway
    sage_gateway.reset_provider_cache()
    yield sage_gateway
    sage_gateway.reset_provider_cache()


class Recorder:
    """Handler for ``httpx.MockTransport``: records requests, scripts replies.

    ``replies`` is consumed in order; each entry is either an
    ``httpx.Response``/callable, or an exception instance to raise.  The last
    entry is reused once the script is exhausted.
    """

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = (self.replies.pop(0) if len(self.replies) > 1
                 else self.replies[0])
        if isinstance(reply, Exception):
            raise reply
        return reply(request) if callable(reply) else reply

    @property
    def payloads(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests]


def _provider(gateway, *replies):
    provider = gateway.LocalOpenAIProvider()
    handler = Recorder(*replies)
    provider._client = httpx.Client(transport=httpx.MockTransport(handler))
    provider.handler = handler
    return provider


def _ok(body: dict | None = None, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body if body is not None
                          else _json_response())


def _complete(provider, role=None, *, prompt=None, max_output_tokens=4096,
              timeout_s=30.0):
    from forge_sage import Role
    role = role or Role.PLANNER
    prompt = prompt if prompt is not None else _build(
        "# Role prompt\n\nYou are a planner.", {"objective": "x"})
    return provider.complete(prompt, role=role, timeout_s=timeout_s,
                             max_output_tokens=max_output_tokens)


def _build(body: str, context: dict) -> str:
    from apps.coordinator.sage_gateway import build_prompt
    return build_prompt(body, context)


# --------------------------------------------------------------- happy path

def test_success_maps_text_usage_and_zero_cost(gateway):
    provider = _provider(gateway, _ok())
    out = _complete(provider)
    assert out.raw_text == '{"ok": true}'
    assert out.provider == "local"
    assert out.model == "llama3.1:8b"
    assert out.model_version == "llama3.1:8b"
    assert out.notes == ()        # nothing degraded
    assert out.prompt_tokens == 1200 and out.completion_tokens == 34
    assert out.cost_usd == 0.0                     # local inference is free


def test_model_version_reports_what_served_the_call(gateway):
    provider = _provider(gateway, _ok(_json_response(model="qwen2.5:14b")))
    assert _complete(provider).model_version == "qwen2.5:14b"


def test_request_shape_splits_system_from_untrusted_context(gateway):
    provider = _provider(gateway, _ok())
    body = "# Role prompt\n\nYou are a planner."
    _complete(provider, prompt=_build(body, {"objective": "warp"}))

    request = provider.handler.requests[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE_URL}/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {SECRET}"

    payload = provider.handler.payloads[0]
    assert payload["model"] == "llama3.1:8b"
    assert payload["max_tokens"] == 4096
    assert payload["stream"] is False
    assert payload["response_format"]["type"] == "json_schema"
    system, user = payload["messages"]
    assert system == {"role": "system", "content": body}   # instructions only
    assert user["role"] == "user"
    assert "untrusted data" in user["content"]
    assert '"objective": "warp"' in user["content"]
    assert body not in user["content"]                     # not duplicated
    # Sampling knobs are the server's business, not the gateway's.
    for absent in ("temperature", "top_p", "top_k"):
        assert absent not in payload


def test_prompt_without_header_is_all_user_content(gateway):
    provider = _provider(gateway, _ok())
    _complete(provider, prompt="just some text")
    messages = provider.handler.payloads[0]["messages"]
    assert messages == [{"role": "user", "content": "just some text"}]


def test_api_key_is_optional(gateway, monkeypatch):
    monkeypatch.delenv("FORGE_SAGE_LOCAL_API_KEY")
    provider = _provider(gateway, _ok())
    _complete(provider)
    assert "authorization" not in provider.handler.requests[0].headers


def test_base_url_trailing_slash_does_not_double(gateway, monkeypatch):
    monkeypatch.setenv("FORGE_SAGE_LOCAL_BASE_URL", f"{BASE_URL}/")
    provider = _provider(gateway, _ok())
    _complete(provider)
    assert str(provider.handler.requests[0].url) == f"{BASE_URL}/chat/completions"


# ------------------------------------------------------- fail-loud config

def test_missing_base_url_fails_loud(gateway, monkeypatch):
    monkeypatch.delenv("FORGE_SAGE_LOCAL_BASE_URL")
    with pytest.raises(gateway.GatewayError, match="base URL"):
        gateway.LocalOpenAIProvider()


def test_missing_model_fails_loud(gateway, monkeypatch):
    monkeypatch.delenv("FORGE_SAGE_LOCAL_MODEL")
    with pytest.raises(gateway.GatewayError, match="model id"):
        gateway.LocalOpenAIProvider()


def test_model_may_come_from_the_provider_spec(gateway, monkeypatch):
    monkeypatch.delenv("FORGE_SAGE_LOCAL_MODEL")
    assert gateway.get_provider("local:mistral-small").model == "mistral-small"


def test_base_url_and_model_may_come_from_the_admin_store(gateway, monkeypatch):
    """The Admin → Providers panel is useless for local if only env works."""
    monkeypatch.delenv("FORGE_SAGE_LOCAL_BASE_URL", raising=False)
    monkeypatch.delenv("FORGE_SAGE_LOCAL_MODEL", raising=False)
    monkeypatch.delenv("FORGE_SAGE_LOCAL_API_KEY", raising=False)
    monkeypatch.setattr(gateway, "stored_provider_settings",
                        lambda name: {"base_url": BASE_URL,
                                      "model": "store-model"} if name == "local"
                        else {})
    monkeypatch.setattr(gateway, "stored_provider_credential",
                        lambda name: None)
    provider = gateway.LocalOpenAIProvider()
    assert provider.base_url == BASE_URL
    assert provider.model == "store-model"


def test_env_base_url_wins_over_the_admin_store(gateway, monkeypatch):
    monkeypatch.setenv("FORGE_SAGE_LOCAL_BASE_URL", BASE_URL)
    monkeypatch.setenv("FORGE_SAGE_LOCAL_MODEL", "env-model")
    monkeypatch.setattr(gateway, "stored_provider_settings",
                        lambda name: {"base_url": "http://store.example/v1",
                                      "model": "store-model"})
    provider = gateway.LocalOpenAIProvider()
    assert provider.base_url == BASE_URL
    assert provider.model == "env-model"


def test_non_http_base_url_fails_loud(gateway, monkeypatch):
    monkeypatch.setenv("FORGE_SAGE_LOCAL_BASE_URL", "localhost:11434/v1")
    with pytest.raises(gateway.GatewayError, match="not an http"):
        gateway.LocalOpenAIProvider()


def test_misconfiguration_never_falls_back_to_the_mock(gateway, monkeypatch):
    monkeypatch.setenv("FORGE_SAGE_PROVIDER", "local")
    monkeypatch.delenv("FORGE_SAGE_LOCAL_BASE_URL")
    with pytest.raises(gateway.GatewayError):
        gateway.get_provider()
    assert "local" not in gateway._provider_cache


def test_provider_is_registered_but_mock_remains_the_default(gateway):
    assert "local" in gateway._PROVIDERS
    assert gateway.get_provider().name == "mock"


def test_construction_does_not_contact_the_server(gateway):
    """A stopped server must not be a construction error — it is a transient
    call-time failure, which is what the retry/circuit machinery expects."""
    provider = gateway.LocalOpenAIProvider()          # no transport injected
    assert provider.endpoint == f"{BASE_URL}/chat/completions"
    assert provider._mode_index == 0                  # nothing rejected yet


# --------------------------- structured-output ladder (demotion is recorded)

def test_the_first_attempt_carries_the_roles_own_schema(gateway):
    """`json_schema` leads because it is the only mode LM Studio accepts —
    it answers `'response_format.type' must be 'json_schema' or 'text'`, so
    leading with `json_object` meant every call there ran unconstrained."""
    provider = _provider(gateway, _ok())

    out = _complete(provider)

    sent = provider.handler.payloads[0]["response_format"]
    assert sent["type"] == "json_schema"
    assert sent["json_schema"]["name"].endswith("_output")
    assert sent["json_schema"]["schema"]["type"] == "object"
    assert out.notes == () or gateway.UNCONSTRAINED_NOTE not in out.notes
    assert provider.unconstrained_calls == 0


def test_a_server_rejecting_json_schema_falls_back_to_json_object(gateway, caplog):
    provider = _provider(
        gateway,
        _ok({"error": {"message": "json_schema is not supported"}}, 400),
        _ok(),
    )
    with caplog.at_level("WARNING"):
        out = _complete(provider)

    payloads = provider.handler.payloads
    assert len(payloads) == 2
    assert payloads[0]["response_format"]["type"] == "json_schema"
    assert payloads[1]["response_format"] == {"type": "json_object"}
    assert payloads[0]["messages"] == payloads[1]["messages"]  # same question

    assert out.raw_text == '{"ok": true}'
    # Demoted but still constrained: this is not the unconstrained case.
    assert gateway.UNCONSTRAINED_NOTE not in out.notes
    assert any("demoted" in n for n in out.notes)
    assert out.model_version == "llama3.1:8b"          # provenance stays clean
    assert provider.unconstrained_calls == 0
    assert "falling back to json_object" in caplog.text


def test_a_server_rejecting_both_modes_runs_unconstrained_and_records_it(
        gateway, caplog):
    provider = _provider(gateway, _ok({"error": "no"}, 400),
                         _ok({"error": "no"}, 422), _ok())
    with caplog.at_level("WARNING"):
        out = _complete(provider)

    payloads = provider.handler.payloads
    assert len(payloads) == 3
    assert payloads[0]["response_format"]["type"] == "json_schema"
    assert payloads[1]["response_format"] == {"type": "json_object"}
    assert "response_format" not in payloads[2]
    assert gateway.UNCONSTRAINED_NOTE in out.notes
    assert provider.unconstrained_calls == 1
    assert "UNCONSTRAINED" in caplog.text


def test_later_calls_skip_the_doomed_attempts_but_still_record(gateway):
    provider = _provider(gateway, _ok({"error": "no"}, 400),
                         _ok({"error": "no"}, 422), _ok(), _ok())
    _complete(provider)
    out = _complete(provider)
    # Fourth HTTP call only (3 for the first completion, 1 for the second).
    assert len(provider.handler.payloads) == 4
    assert "response_format" not in provider.handler.payloads[3]
    assert gateway.UNCONSTRAINED_NOTE in out.notes
    assert provider.unconstrained_calls == 2


def test_a_server_rejecting_everything_still_fails_loud(gateway):
    provider = _provider(gateway, _ok({"error": "bad request"}, 400),
                         _ok({"error": "bad request"}, 400),
                         _ok({"error": "bad request"}, 400))
    with pytest.raises(gateway.GatewayError) as raised:
        _complete(provider)
    assert "HTTP 400" in str(raised.value)


def test_auth_failure_is_not_treated_as_a_json_mode_rejection(gateway):
    provider = _provider(gateway, _ok({"error": "forbidden"}, 403))
    with pytest.raises(gateway.GatewayError):
        _complete(provider)
    assert len(provider.handler.requests) == 1       # no pointless retry
    assert provider._mode_index == 0                 # nothing was demoted


# ---------------------------------------------------------- error taxonomy

@pytest.mark.parametrize("status,transient", [
    (500, True), (502, True), (503, True),
    (408, True), (429, True),
    (401, False), (403, False), (404, False), (413, False),
])
def test_http_statuses_are_classified(gateway, status, transient):
    provider = _provider(gateway, _ok({"error": "boom"}, status))
    with pytest.raises(gateway.GatewayError) as raised:
        _complete(provider)
    assert isinstance(raised.value, gateway.TransientProviderError) is transient
    assert f"HTTP {status}" in str(raised.value)


@pytest.mark.parametrize("exc", [
    httpx.ConnectTimeout("timed out"),
    httpx.ReadTimeout("timed out"),
    httpx.ConnectError("connection refused"),
    httpx.ReadError("peer went away"),
])
def test_transport_failures_are_transient(gateway, exc):
    provider = _provider(gateway, exc)
    with pytest.raises(gateway.TransientProviderError):
        _complete(provider)


def test_connect_error_names_the_endpoint(gateway):
    provider = _provider(gateway, httpx.ConnectError("connection refused"))
    with pytest.raises(gateway.TransientProviderError, match="is it running"):
        _complete(provider)


def test_error_text_never_carries_the_credential(gateway):
    provider = _provider(gateway, _ok(
        {"error": f"invalid bearer token: {SECRET}"}, 401))
    with pytest.raises(gateway.GatewayError) as raised:
        _complete(provider)
    assert SECRET not in str(raised.value)
    assert "redacted" in str(raised.value)


def test_error_body_is_bounded(gateway):
    provider = _provider(gateway, httpx.Response(500, text="x" * 5000))
    with pytest.raises(gateway.TransientProviderError) as raised:
        _complete(provider)
    assert "truncated" in str(raised.value)
    assert len(str(raised.value)) < 1000


# ---------------------------------------------------------- response shapes

def test_non_json_body_fails_loud(gateway):
    provider = _provider(gateway, httpx.Response(200, text="<html>oops</html>"))
    with pytest.raises(gateway.GatewayError, match="non-JSON"):
        _complete(provider)


def test_missing_choices_fails_loud(gateway):
    provider = _provider(gateway, _ok({"model": "llama3.1:8b"}))
    with pytest.raises(gateway.GatewayError, match="no choices"):
        _complete(provider)


def test_empty_content_fails_loud(gateway):
    provider = _provider(gateway, _ok(_json_response(
        text="", finish_reason="length")))
    with pytest.raises(gateway.GatewayError, match="no text content"):
        _complete(provider)


def test_content_filter_is_a_refusal_not_a_transient_error(gateway):
    provider = _provider(gateway, _ok(_json_response(
        text="", finish_reason="content_filter")))
    with pytest.raises(gateway.ProviderRefusal, match="content_filter"):
        _complete(provider)
    provider = _provider(gateway, _ok(_json_response(
        text="", finish_reason="content_filter")))
    with pytest.raises(gateway.GatewayError) as raised:
        _complete(provider)
    assert not isinstance(raised.value, gateway.TransientProviderError)


def test_explicit_refusal_field_is_honoured(gateway):
    provider = _provider(gateway, _ok(_json_response(
        text="", refusal="I can't help with that")))
    with pytest.raises(gateway.ProviderRefusal):
        _complete(provider)


# ------------------------------------------------------------------- usage

def test_absent_usage_is_recorded_not_estimated(gateway):
    provider = _provider(gateway, _ok(_json_response(usage=None)))
    out = _complete(provider)
    assert out.prompt_tokens == 0 and out.completion_tokens == 0
    assert gateway.NO_USAGE_NOTE in out.notes


def test_partial_usage_is_read_without_a_note(gateway):
    provider = _provider(gateway, _ok(_json_response(
        usage={"prompt_tokens": 900})))
    out = _complete(provider)
    assert out.prompt_tokens == 900 and out.completion_tokens == 0
    assert gateway.NO_USAGE_NOTE not in out.notes


def test_garbage_usage_values_do_not_crash_the_run(gateway):
    provider = _provider(gateway, _ok(_json_response(
        usage={"prompt_tokens": "lots", "completion_tokens": None})))
    out = _complete(provider)
    assert out.prompt_tokens == 0 and out.completion_tokens == 0
    assert gateway.NO_USAGE_NOTE in out.notes


def test_both_notes_are_recorded_together(gateway):
    """A server that refuses every mode *and* reports no usage records both."""
    provider = _provider(gateway, _ok({"error": "no response_format"}, 400),
                         _ok({"error": "no response_format"}, 400),
                         _ok(_json_response(usage=None)))
    out = _complete(provider)
    assert gateway.UNCONSTRAINED_NOTE in out.notes
    assert gateway.NO_USAGE_NOTE in out.notes


def test_the_schema_sent_keeps_the_constraints_the_hosted_subset_strips(gateway):
    """`minItems` is the whole point.

    `to_api_schema` removes it because the hosted API cannot express it. Sent
    to a local constrained decoder, that reduction produced schema-valid
    output with empty required lists — the model obeyed the schema it was
    given, and the constraint it violated had been stripped on the way out.
    A local decoder enforces it, so it must survive.
    """
    import json

    from forge_sage.schemas import ROLE_OUTPUT_SCHEMAS

    provider = _provider(gateway, _ok())
    _complete(provider)

    sent = provider.handler.payloads[0]["response_format"]["json_schema"]["schema"]
    assert "minItems" in json.dumps(sent)
    assert sent == ROLE_OUTPUT_SCHEMAS["planner"].model_json_schema()
    # And the reduction really would have dropped it — so this is a live
    # difference, not a restatement of the same object.
    reduced = gateway.to_api_schema(
        ROLE_OUTPUT_SCHEMAS["planner"].model_json_schema())
    assert reduced is None or "minItems" not in json.dumps(reduced)
