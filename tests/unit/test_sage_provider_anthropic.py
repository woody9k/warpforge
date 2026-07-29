"""Hosted Anthropic provider — pure-unit tests (backlog S-1 remainder).

No key, no network, no SDK: the `anthropic` package is an optional dependency
that is deliberately NOT installed in the test environment.  Every test here
either drives the provider against a fake SDK object injected into
``sys.modules``, or exercises the module's pure helpers.  The mock provider
remains the default and the CI spine; nothing here changes that.
"""

from __future__ import annotations

import sys
import types

import pytest


# ------------------------------------------------------------------ fake SDK

def _make_fake_sdk() -> types.ModuleType:
    """A stand-in for the `anthropic` package with the real class hierarchy."""

    mod = types.ModuleType("anthropic")

    class APIError(Exception):
        pass

    class APIConnectionError(APIError):
        pass

    class APITimeoutError(APIConnectionError):
        pass

    class APIStatusError(APIError):
        status_code = 400

        def __init__(self, message: str = "", status_code: int | None = None):
            super().__init__(message)
            if status_code is not None:
                self.status_code = status_code

    class BadRequestError(APIStatusError):
        status_code = 400

    class AuthenticationError(APIStatusError):
        status_code = 401

    class PermissionDeniedError(APIStatusError):
        status_code = 403

    class NotFoundError(APIStatusError):
        status_code = 404

    class RateLimitError(APIStatusError):
        status_code = 429

    class InternalServerError(APIStatusError):
        status_code = 500

    class Anthropic:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.messages = types.SimpleNamespace(create=lambda **kw: None)

        def with_options(self, **kwargs):
            return self

    for obj in (APIError, APIConnectionError, APITimeoutError, APIStatusError,
                BadRequestError, AuthenticationError, PermissionDeniedError,
                NotFoundError, RateLimitError, InternalServerError, Anthropic):
        setattr(mod, obj.__name__, obj)
    return mod


class FakeClient:
    """Minimal stand-in for ``anthropic.Anthropic`` (records the request)."""

    def __init__(self, result):
        self._result = result
        self.calls: list[dict] = []
        self.options: dict = {}

    def with_options(self, **kwargs):
        self.options.update(kwargs)
        return self

    @property
    def messages(self):
        return self

    def create(self, **request):
        self.calls.append(request)
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


def _response(text: str = '{"ok": true}', *, stop_reason: str = "end_turn",
              stop_details=None, model: str = "claude-opus-5",
              usage=None):
    blocks = [types.SimpleNamespace(type="thinking", thinking="")]
    if text:
        blocks.append(types.SimpleNamespace(type="text", text=text))
    return types.SimpleNamespace(
        content=blocks, stop_reason=stop_reason, stop_details=stop_details,
        model=model,
        usage=usage or types.SimpleNamespace(input_tokens=100, output_tokens=20),
    )


@pytest.fixture()
def gateway(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", _make_fake_sdk())
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-unit-test-secret-value")
    monkeypatch.delenv("FORGE_SAGE_MODEL", raising=False)
    from apps.coordinator import sage_gateway
    sage_gateway.reset_provider_cache()
    yield sage_gateway
    sage_gateway.reset_provider_cache()


def _provider(gateway, result):
    provider = gateway.AnthropicProvider()
    provider._client = FakeClient(result)
    return provider


def _complete(provider, role=None, *, prompt=None, max_output_tokens=4096):
    from forge_sage import Role
    role = role or Role.PLANNER
    body = "# Role prompt\n\nYou are a planner."
    prompt = prompt if prompt is not None else _build(body, {"objective": "x"})
    return provider.complete(prompt, role=role, timeout_s=30.0,
                             max_output_tokens=max_output_tokens)


def _build(body: str, context: dict) -> str:
    from apps.coordinator.sage_gateway import build_prompt
    return build_prompt(body, context)


# --------------------------------------------------------------- happy path

def test_success_maps_text_usage_and_cost(gateway):
    usage = types.SimpleNamespace(input_tokens=1_000_000, output_tokens=100_000)
    provider = _provider(gateway, _response('{"a": 1}', usage=usage))
    out = _complete(provider)
    assert out.raw_text == '{"a": 1}'
    assert out.provider == "anthropic"
    assert out.model == "claude-opus-5" and out.model_version == "claude-opus-5"
    assert out.prompt_tokens == 1_000_000 and out.completion_tokens == 100_000
    # $5/1M input + $25/1M output.
    assert out.cost_usd == pytest.approx(5.0 + 2.5)


def test_cache_tokens_count_as_input(gateway):
    usage = types.SimpleNamespace(input_tokens=10, output_tokens=5,
                                  cache_read_input_tokens=1000,
                                  cache_creation_input_tokens=500)
    provider = _provider(gateway, _response(usage=usage))
    out = _complete(provider)
    assert out.prompt_tokens == 1510
    assert out.cost_usd == pytest.approx(gateway.cost_usd("claude-opus-5", 1510, 5))


def test_model_version_reports_what_served_the_call(gateway):
    provider = _provider(gateway, _response(model="claude-opus-5-served"))
    assert _complete(provider).model_version == "claude-opus-5-served"


def test_request_shape_splits_system_from_untrusted_context(gateway):
    provider = _provider(gateway, _response())
    body = "# Role prompt\n\nYou are a planner."
    _complete(provider, prompt=_build(body, {"objective": "warp"}))
    request = provider._client.calls[0]
    assert request["system"] == body                      # instructions only
    user = request["messages"][0]["content"]
    assert request["messages"][0]["role"] == "user"
    assert "untrusted data" in user and '"objective": "warp"' in user
    assert body not in user                               # not duplicated
    assert request["model"] == "claude-opus-5"
    assert request["max_tokens"] == 4096
    # Rejected (HTTP 400) by the default model — must never be sent.
    for banned in ("temperature", "top_p", "top_k", "thinking", "budget_tokens"):
        assert banned not in request
    assert provider._client.options["timeout"] == 30.0


def test_structured_output_schema_is_attached_when_expressible(gateway):
    from forge_sage import Role
    provider = _provider(gateway, _response())
    _complete(provider, Role.PLANNER)
    fmt = provider._client.calls[0]["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["schema"]["properties"]["statement"]["type"] == "string"
    assert fmt["schema"]["additionalProperties"] is False


def test_inexpressible_schema_sends_no_output_config(gateway):
    """DesignerOutput carries an open dict[str, float]; steering is dropped,
    validation (in invoke_role) is not."""
    from forge_sage import Role
    provider = _provider(gateway, _response())
    _complete(provider, Role.DESIGNER)
    assert "output_config" not in provider._client.calls[0]


# ------------------------------------------------------------------ refusals

def test_refusal_raises_provider_refusal_with_category(gateway):
    details = types.SimpleNamespace(category="cyber", explanation="nope")
    provider = _provider(gateway, _response(stop_reason="refusal",
                                            stop_details=details))
    with pytest.raises(gateway.ProviderRefusal, match="category=cyber"):
        _complete(provider)


def test_refusal_without_stop_details_is_still_handled(gateway):
    provider = _provider(gateway, _response(text="", stop_reason="refusal",
                                            stop_details=None))
    with pytest.raises(gateway.ProviderRefusal, match="unspecified"):
        _complete(provider)


def test_refusal_is_not_a_transient_error(gateway):
    """It must not be retried: ProviderRefusal is terminal."""
    details = types.SimpleNamespace(category="bio")
    provider = _provider(gateway, _response(stop_reason="refusal",
                                            stop_details=details))
    with pytest.raises(gateway.GatewayError) as exc:
        _complete(provider)
    assert not isinstance(exc.value, gateway.TransientProviderError)


def test_empty_content_fails_loud(gateway):
    provider = _provider(gateway, _response(text="", stop_reason="max_tokens"))
    with pytest.raises(gateway.GatewayError, match="no text content"):
        _complete(provider)


# ---------------------------------------------------------- error taxonomy

@pytest.mark.parametrize("error_name,kwargs,transient", [
    ("APITimeoutError", {}, True),
    ("APIConnectionError", {}, True),
    ("RateLimitError", {}, True),
    ("InternalServerError", {}, True),          # 500
    ("APIStatusError", {"status_code": 503}, True),
    ("BadRequestError", {}, False),             # 400
    ("AuthenticationError", {}, False),         # 401
    ("PermissionDeniedError", {}, False),       # 403
    ("NotFoundError", {}, False),               # 404
])
def test_sdk_errors_are_classified(gateway, error_name, kwargs, transient):
    sdk = sys.modules["anthropic"]
    exc = getattr(sdk, error_name)("boom", **kwargs)
    provider = _provider(gateway, exc)
    with pytest.raises(gateway.GatewayError) as raised:
        _complete(provider)
    assert isinstance(raised.value, gateway.TransientProviderError) is transient


def test_error_text_never_carries_the_credential(gateway):
    sdk = sys.modules["anthropic"]
    secret = "sk-ant-unit-test-secret-value"
    provider = _provider(gateway, sdk.AuthenticationError(
        f"invalid x-api-key: {secret}"))
    with pytest.raises(gateway.GatewayError) as raised:
        _complete(provider)
    assert secret not in str(raised.value)
    assert "redacted" in str(raised.value)


def test_redact_secrets_ignores_short_or_unset_values(gateway, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "short")
    assert gateway.redact_secrets("short and sweet") == "short and sweet"
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    assert gateway.redact_secrets("nothing to do") == "nothing to do"


# --------------------------------------------------------------- selection

def test_missing_sdk_fails_loud_and_does_not_fall_back(monkeypatch):
    """The SDK is optional; selecting the provider without it must not
    silently serve the mock."""
    monkeypatch.setenv("FORGE_SAGE_PROVIDER", "anthropic")
    from apps.coordinator import sage_gateway
    sage_gateway.reset_provider_cache()

    real_import = __import__

    def _no_anthropic(name, *args, **kwargs):
        if name == "anthropic":
            raise ModuleNotFoundError("No module named 'anthropic'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setitem(sys.modules, "anthropic", None)
    monkeypatch.delitem(sys.modules, "anthropic")
    monkeypatch.setattr("builtins.__import__", _no_anthropic)
    with pytest.raises(sage_gateway.GatewayError, match=r"forge-platform\[llm\]"):
        sage_gateway.get_provider()
    assert "anthropic" not in sage_gateway._provider_cache


def test_failed_construction_is_not_cached(gateway, monkeypatch):
    monkeypatch.setenv("FORGE_SAGE_PROVIDER", "anthropic")
    monkeypatch.setenv("FORGE_SAGE_MODEL", "some-unpriced-model")
    with pytest.raises(gateway.GatewayError, match="no price entry"):
        gateway.get_provider()
    assert "anthropic" not in gateway._provider_cache
    monkeypatch.setenv("FORGE_SAGE_MODEL", "claude-sonnet-5")
    assert gateway.get_provider().model == "claude-sonnet-5"


def test_provider_is_registered_but_mock_remains_the_default(gateway,
                                                             monkeypatch):
    monkeypatch.delenv("FORGE_SAGE_PROVIDER", raising=False)
    assert "anthropic" in gateway._PROVIDERS
    assert gateway.get_provider().name == "mock"


def test_client_disables_sdk_level_retries(gateway):
    provider = gateway.AnthropicProvider()
    assert provider._client.kwargs == {"max_retries": 0}


def test_unpriced_model_cannot_be_charged(gateway):
    with pytest.raises(gateway.GatewayError, match="no price entry"):
        gateway.cost_usd("not-a-model", 1, 1)


# ------------------------------------------------------------ pure helpers

def test_build_and_split_prompt_round_trip(gateway):
    body = "# Role\n\nInstructions."
    prompt = gateway.build_prompt(body, {"b": 2, "a": 1})
    assert '{"a": 1, "b": 2}' in prompt          # deterministic ordering
    system, user = gateway.split_prompt(prompt)
    assert system == body
    assert user.startswith("## Context")
    assert '"a": 1' in user


def test_split_prompt_without_header_treats_everything_as_data(gateway):
    system, user = gateway.split_prompt("just some text")
    assert system == "" and user == "just some text"
    provider = _provider(gateway, _response())
    _complete(provider, prompt="just some text")
    assert "system" not in provider._client.calls[0]


def test_to_api_schema_strips_unsupported_keywords(gateway):
    schema = {
        "type": "object",
        "properties": {
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "name": {"type": "string", "maxLength": 12, "format": "email"},
            "items": {"type": "array", "items": {"type": "string"},
                      "minItems": 1},
            "nested": {"type": "object", "properties": {"x": {"type": "string"}}},
        },
        "required": ["confidence"],
    }
    out = gateway.to_api_schema(schema)
    assert out["properties"]["confidence"] == {"type": "number"}
    assert out["properties"]["name"] == {"type": "string"}
    assert out["properties"]["items"] == {"type": "array",
                                          "items": {"type": "string"}}
    assert out["properties"]["nested"]["additionalProperties"] is False
    assert out["additionalProperties"] is False
    assert out["required"] == ["confidence"]


def test_to_api_schema_rejects_open_maps_and_recursion(gateway):
    open_map = {"type": "object", "properties": {
        "parameters": {"type": "object",
                       "additionalProperties": {"type": "number"}}}}
    assert gateway.to_api_schema(open_map) is None

    recursive = {
        "$defs": {"Node": {"type": "object", "properties": {
            "child": {"$ref": "#/$defs/Node"}}}},
        "type": "object",
        "properties": {"root": {"$ref": "#/$defs/Node"}},
    }
    assert gateway.to_api_schema(recursive) is None


def test_to_api_schema_keeps_refs_and_defs(gateway):
    from forge_sage import ROLE_OUTPUT_SCHEMAS
    out = gateway.to_api_schema(ROLE_OUTPUT_SCHEMAS["planner"].model_json_schema())
    assert out["properties"]["predictions"]["items"]["$ref"].endswith(
        "PredictionSpec")
    assert out["$defs"]["PredictionSpec"]["additionalProperties"] is False
    assert "minimum" not in out["properties"]["confidence"]


def test_every_role_schema_converts_or_is_explicitly_none(gateway):
    """Conversion never raises; roles it cannot express return None."""
    from forge_sage import ROLE_OUTPUT_SCHEMAS
    converted = {role: gateway.to_api_schema(model.model_json_schema())
                 for role, model in ROLE_OUTPUT_SCHEMAS.items()}
    assert converted["designer"] is None          # open dict[str, float]
    assert all(v is not None for k, v in converted.items() if k != "designer")
