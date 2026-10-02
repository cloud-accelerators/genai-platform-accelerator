"""
Tests for services/runtimes/strands/src/agentcore_handler.py

Covers: MCP helper functions, /ping, /invocations happy path and error handling.
External dependencies (boto3, strands.Agent, MCPClient, sse_client) are patched
so no real AWS or MCP calls are made.
"""
import importlib
import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

# Ensure the src package is importable

# ── helpers to get a fresh module with patches applied ───────────────────────

def _fresh_module(extra_env: dict | None = None):
    """
    Import (or re-import) agentcore_handler with patched boto3 and a clean env.
    Returns the module object; the module-level globals are reset on each call.
    """
    for key in list(sys.modules):
        if "agentcore_handler" in key:
            del sys.modules[key]

    env = {
        "BEDROCK_MODEL_ID": "test-model",
        "INBOUND_RAG_FN": "accelerator-inbound-rag",
        "MCP_SERVERS": "[]",
        **(extra_env or {}),
    }
    with patch.dict(os.environ, env, clear=False), \
         patch("boto3.client", return_value=MagicMock()):
        return importlib.import_module("src.agentcore_handler")

@pytest.fixture()
def handler_mod():
    return _fresh_module()

@pytest.fixture()
def test_client(handler_mod):
    from fastapi.testclient import TestClient
    env = {
        "BEDROCK_MODEL_ID": "test-model",
        "INBOUND_RAG_FN": "accelerator-inbound-rag",
        "MCP_SERVERS": "[]",
    }
    with patch.dict(os.environ, env, clear=False):
        with TestClient(handler_mod.app) as client:
            yield client

# ── _resolve_headers ─────────────────────────────────────────────────────────

class TestResolveHeaders:
    def test_literal_values_pass_through(self, handler_mod):
        result = handler_mod._resolve_headers({"X-Custom": "literal-value"})
        assert result == {"X-Custom": "literal-value"}

    def test_env_var_reference_is_expanded(self, handler_mod, monkeypatch):
        monkeypatch.setenv("MY_SECRET", "super-secret")
        result = handler_mod._resolve_headers({"Authorization": "${MY_SECRET}"})
        assert result == {"Authorization": "super-secret"}

    def test_missing_env_var_gives_empty_string(self, handler_mod):
        os.environ.pop("DEFINITELY_NOT_SET", None)
        result = handler_mod._resolve_headers({"X-Key": "${DEFINITELY_NOT_SET}"})
        assert result == {"X-Key": ""}

    def test_partial_substitution_is_not_expanded(self, handler_mod, monkeypatch):
        monkeypatch.setenv("VAR", "value")
        # Not a full-string ${VAR} match — should pass through unchanged
        result = handler_mod._resolve_headers({"X-Key": "prefix-${VAR}"})
        assert result == {"X-Key": "prefix-${VAR}"}

# ── _parse_mcp_servers ───────────────────────────────────────────────────────

class TestParseMcpServers:
    def test_empty_default(self, handler_mod, monkeypatch):
        monkeypatch.delenv("MCP_SERVERS", raising=False)
        assert handler_mod._parse_mcp_servers() == []

    def test_valid_json(self, handler_mod, monkeypatch):
        cfg = [{"name": "s1", "url": "http://s1/sse"}]
        monkeypatch.setenv("MCP_SERVERS", json.dumps(cfg))
        assert handler_mod._parse_mcp_servers() == cfg

    def test_invalid_json_returns_empty(self, handler_mod, monkeypatch):
        monkeypatch.setenv("MCP_SERVERS", "not-json{")
        assert handler_mod._parse_mcp_servers() == []

# ── _connect_mcp_servers ─────────────────────────────────────────────────────

class TestConnectMcpServers:
    def test_no_servers_is_noop(self, handler_mod, monkeypatch):
        monkeypatch.setenv("MCP_SERVERS", "[]")
        handler_mod._mcp_tools.clear()
        handler_mod._active_mcp_clients.clear()
        handler_mod._connect_mcp_servers()
        assert handler_mod._mcp_tools == []
        assert handler_mod._active_mcp_clients == []

    def test_successful_connection_populates_tools(self, handler_mod, monkeypatch):
        cfg = [{"name": "test-srv", "url": "http://mcp-test/sse"}]
        monkeypatch.setenv("MCP_SERVERS", json.dumps(cfg))

        mock_tool = MagicMock()
        mock_client = MagicMock()
        mock_client.list_tools_sync.return_value = [mock_tool]

        handler_mod._mcp_tools.clear()
        handler_mod._active_mcp_clients.clear()

        with patch("src.agentcore_handler.MCPClient", return_value=mock_client), \
             patch("src.agentcore_handler.sse_client"):
            handler_mod._connect_mcp_servers()

        assert handler_mod._mcp_tools == [mock_tool]
        assert mock_client.__enter__.called

    def test_failed_connection_does_not_abort_startup(self, handler_mod, monkeypatch):
        cfg = [{"name": "bad-srv", "url": "http://bad/sse"}]
        monkeypatch.setenv("MCP_SERVERS", json.dumps(cfg))

        bad_client = MagicMock()
        bad_client.__enter__.side_effect = ConnectionRefusedError("unreachable")

        handler_mod._mcp_tools.clear()
        handler_mod._active_mcp_clients.clear()

        with patch("src.agentcore_handler.MCPClient", return_value=bad_client), \
             patch("src.agentcore_handler.sse_client"):
            # Should not raise
            handler_mod._connect_mcp_servers()

        assert handler_mod._mcp_tools == []

# ── /ping ────────────────────────────────────────────────────────────────────

class TestPing:
    def test_ping_returns_healthy(self, test_client):
        resp = test_client.get("/ping")
        assert resp.status_code == 200
        assert resp.json() == {"status": "healthy"}

# ── /invocations ─────────────────────────────────────────────────────────────

class TestInvocations:
    def _make_result(self, answer="The answer is 42."):
        result = MagicMock()
        result.__str__ = lambda self: answer
        result.metrics = {"inputTokens": 100, "outputTokens": 50, "toolUse": []}
        return result

    def test_happy_path(self, handler_mod, test_client):
        mock_result = self._make_result()
        with patch("src.agentcore_handler.Agent") as MockAgent, \
             patch("src.agentcore_handler.BedrockModel"):
            MockAgent.return_value.return_value = mock_result
            resp = test_client.post("/invocations", json={
                "query": "What is the policy on annual leave?",
                "activeModel": "test-model",
            })

        assert resp.status_code == 200
        body = resp.json()
        assert body["answer"] == "The answer is 42."
        assert body["sources"] == []
        assert "inputTokens" in body
        assert "outputTokens" in body

    def test_mcp_tools_injected_into_agent(self, handler_mod, test_client):
        mock_mcp_tool = MagicMock()
        handler_mod._mcp_tools.clear()
        handler_mod._mcp_tools.append(mock_mcp_tool)

        mock_result = self._make_result()
        with patch("src.agentcore_handler.Agent") as MockAgent, \
             patch("src.agentcore_handler.BedrockModel"):
            MockAgent.return_value.return_value = mock_result
            test_client.post("/invocations", json={"query": "test"})

            _, kwargs = MockAgent.call_args
            # search_knowledge_base + the MCP tool must both be present
            assert len(kwargs.get("tools", [])) == 2

        handler_mod._mcp_tools.clear()

    def test_guardrail_config_forwarded(self, handler_mod, test_client):
        mock_result = self._make_result()
        with patch("src.agentcore_handler.Agent") as MockAgent, \
             patch("src.agentcore_handler.BedrockModel") as MockModel:
            MockAgent.return_value.return_value = mock_result
            test_client.post("/invocations", json={
                "query": "test",
                "guardrailId": "gr-abc123",
            })
            _, model_kwargs = MockModel.call_args
            assert model_kwargs.get("guardrail_config", {}).get("guardrailIdentifier") == "gr-abc123"

    def test_long_term_memories_appended_to_system_prompt(self, handler_mod, test_client):
        mock_result = self._make_result()
        with patch("src.agentcore_handler.Agent") as MockAgent, \
             patch("src.agentcore_handler.BedrockModel"):
            MockAgent.return_value.return_value = mock_result
            test_client.post("/invocations", json={
                "query": "test",
                "longTermMemories": ["User prefers bullet points"],
            })
            _, kwargs = MockAgent.call_args
            assert "User prefers bullet points" in kwargs["system_prompt"]

    def test_agent_exception_returns_500(self, test_client):
        with patch("src.agentcore_handler.Agent") as MockAgent, \
             patch("src.agentcore_handler.BedrockModel"):
            MockAgent.return_value.side_effect = RuntimeError("bedrock down")
            resp = test_client.post("/invocations", json={"query": "test"})

        assert resp.status_code == 500
        assert "error" in resp.json()
