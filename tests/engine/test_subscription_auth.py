"""A Claude subscription token (CLAUDE_CODE_OAUTH_TOKEN) may drive the director on a development
host. The API key remains the deployment's credential; when the token is set it wins, the box's
gateway authenticates upstream as a bearer with the OAuth beta named, and the session's auth
self-check expects the source the runtime reports for it ("none")."""

import asyncio
from pathlib import Path

import httpx
import pytest

from engine.agent.session import (AgentAuthError, AgentSession, AgentUnavailable,
                                  anthropic_credential, session_env)
from engine.sandbox.box import _SERVER_ONLY, secret_names
from engine.sandbox.gateway import _OAUTH_BETA, _with_beta, ClaudeGateway
from claude_agent_sdk import SystemMessage


# -- which credential wins -------------------------------------------------------------


def test_the_subscription_token_wins_over_the_api_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-server")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-dev")
    assert anthropic_credential(tmp_path) == ("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-dev")


def test_without_the_token_the_api_key_is_the_credential(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-server")
    assert anthropic_credential(tmp_path) == ("ANTHROPIC_API_KEY", "sk-ant-api03-server")


def test_without_either_the_agent_is_unavailable(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(AgentUnavailable):
        anthropic_credential(tmp_path)


def test_an_unboxed_session_env_carries_exactly_the_chosen_credential(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-server")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-dev")
    env = session_env(tmp_path)
    assert env.get("CLAUDE_CODE_OAUTH_TOKEN") == "sk-ant-oat01-dev"
    assert "ANTHROPIC_API_KEY" not in env
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    env = session_env(tmp_path)
    assert env.get("ANTHROPIC_API_KEY") == "sk-ant-api03-server"


def test_the_subscription_token_never_reaches_a_providers_box():
    assert "CLAUDE_CODE_OAUTH_TOKEN" in _SERVER_ONLY
    names = secret_names({"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-dev", "FAL_KEY": "x"})
    assert names == ["FAL_KEY"]


# -- the session's auth self-check -----------------------------------------------------


def _session(tmp_path: Path) -> AgentSession:
    return AgentSession(repo_root=tmp_path, journal_path=tmp_path / "journal.jsonl",
                        transcript_path=tmp_path / "transcript.jsonl", model="claude-opus-4-6",
                        max_turns=1)


def _init_message(source: str) -> SystemMessage:
    return SystemMessage(subtype="init", data={"session_id": "s1", "apiKeySource": source})


def test_the_self_check_accepts_what_each_credential_reports(tmp_path):
    from engine.agent.session import RunOutcome

    session = _session(tmp_path)
    session._expected_auth = "ANTHROPIC_API_KEY"
    session._record(_init_message("ANTHROPIC_API_KEY"), RunOutcome())
    with pytest.raises(AgentAuthError):
        session._record(_init_message("none"), RunOutcome())

    session = _session(tmp_path)
    session._expected_auth = "none"  # an unboxed session on the subscription token
    session._record(_init_message("none"), RunOutcome())
    with pytest.raises(AgentAuthError):
        session._record(_init_message("ANTHROPIC_API_KEY"), RunOutcome())


# -- the gateway's upstream auth -------------------------------------------------------


def test_with_beta_appends_once_and_never_doubles():
    assert _with_beta([], _OAUTH_BETA) == [("anthropic-beta", _OAUTH_BETA)]
    merged = _with_beta([("anthropic-beta", "context-1m-2025-08-07")], _OAUTH_BETA)
    assert merged == [("anthropic-beta", f"context-1m-2025-08-07,{_OAUTH_BETA}")]
    assert _with_beta(merged, _OAUTH_BETA) == merged


class _Head:
    method = "POST"
    target = "/v1/messages"
    headers = [("content-type", "application/json"), ("anthropic-beta", "context-1m-2025-08-07")]


class _Writer:
    def __init__(self) -> None:
        self.chunks: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.chunks.append(data)

    async def drain(self) -> None:
        pass


def _forwarded_request(api_key: str) -> httpx.Request:
    seen: list[httpx.Request] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    gateway = ClaudeGateway(socket_path=Path("unused.sock"), token="job-token", api_key=api_key,
                            models={"claude-opus-4-6"}, model_prefixes=("claude-haiku-",), cap_usd=1.0)
    gateway._client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))

    async def run() -> None:
        try:
            await gateway._forward(_Head(), b'{"model": "claude-opus-4-6"}', _Writer())
        finally:
            await gateway._client.aclose()

    asyncio.run(run())
    assert len(seen) == 1
    return seen[0]


def test_an_api_key_goes_upstream_as_x_api_key():
    request = _forwarded_request("sk-ant-api03-server")
    assert request.headers.get("x-api-key") == "sk-ant-api03-server"
    assert "authorization" not in request.headers
    assert request.headers.get("anthropic-beta") == "context-1m-2025-08-07"


def test_a_subscription_token_goes_upstream_as_a_bearer_with_the_oauth_beta():
    request = _forwarded_request("sk-ant-oat01-dev")
    assert request.headers.get("authorization") == "Bearer sk-ant-oat01-dev"
    assert "x-api-key" not in request.headers
    assert request.headers.get("anthropic-beta") == f"context-1m-2025-08-07,{_OAUTH_BETA}"
