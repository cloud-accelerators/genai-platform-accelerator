"""The WebSocket API needs a sign-in, pushes results to the caller's own connection, and never streams an answer that can be sent for review."""

import asyncio
import base64
import json
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
import websocket_check  # noqa: E402

pytestmark = pytest.mark.websocket


def test_connection_without_a_token_is_refused(deployment):
    async def connect():
        async with websockets.connect(deployment.outputs["WsApiUrl"]):
            pass

    with pytest.raises(websockets.InvalidStatus) as refused:
        asyncio.run(connect())
    assert refused.value.response.status_code == 401


def test_a_refused_connection_is_logged_without_its_token(deployment):
    token = f"not-a-token-{uuid.uuid4().hex}"

    async def connect():
        async with websockets.connect(f"{deployment.outputs['WsApiUrl'].rstrip('/')}?token={token}"):
            pass

    since = int((time.time() - 60) * 1000)
    with pytest.raises(websockets.InvalidStatus) as refused:
        asyncio.run(connect())
    # Finds this connection's own log entry, not another refused one's
    request_id = refused.value.response.headers["x-amz-apigw-id"]

    pages = deployment.session.client("logs").get_paginator("filter_log_events")
    deadline = time.monotonic() + 180   # access logs can take a minute or more to arrive
    entries: list[str] = []
    while not entries and time.monotonic() < deadline:
        time.sleep(5)
        entries = [event["message"] for page in pages.paginate(
            logGroupName=f"/{deployment.names.prefix}/ws-access", startTime=since,
            filterPattern=f'"{request_id}"') for event in page["events"]]
    assert entries, f"no access log entry for request {request_id}"
    entry = json.loads(entries[0])
    assert (entry["eventType"], entry["status"]) == ("CONNECT", str(refused.value.response.status_code)), entry
    assert not any(token in message for message in entries), "the access log holds the sign-in token"


def test_result_is_pushed_to_the_callers_connection(deployment, token, test_use_cases, test_documents, tmp_path):
    token_file = tmp_path / "id-token"
    token_file.write_text(token)
    args = SimpleNamespace(ws_url=deployment.outputs["WsApiUrl"], api_url=deployment.outputs["ApiEndpoint"],
                           token_file=str(token_file), use_case="system-test", timeout=90)
    assert asyncio.run(websocket_check.check(args)), "no result was pushed to this connection"


async def _messages(deployment, token: str, use_case: str) -> tuple[dict, list[dict]]:
    """Ask with a connection; returns the HTTP response and every message pushed, waiting a little after the result."""
    async with websockets.connect(f"{deployment.outputs['WsApiUrl'].rstrip('/')}?token={token}") as ws:
        await ws.send(json.dumps({"action": "whoami"}))
        connection_id = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))["connectionId"]
        status, body = await asyncio.to_thread(websocket_check.post_query, deployment.outputs["ApiEndpoint"],
                                               token, use_case, connection_id)
        assert status == 200, body
        messages: list[dict] = []
        while True:
            # Everything has been sent by the time the response arrives, so a pause means there's no more
            try:
                messages.append(json.loads(await asyncio.wait_for(ws.recv(), timeout=10)))
            except TimeoutError:
                return body, messages


def test_an_answer_sent_for_review_is_never_streamed(deployment, token, test_use_cases, test_documents):
    body, messages = asyncio.run(_messages(deployment, token, "system-test-hitl"))
    assert body["escalated"] is True, body
    # Only the review message: no part of the draft, and no "done" for one
    assert messages == [{**body, "status": "ESCALATED"}], messages


def test_an_answer_is_streamed_when_human_review_is_off(deployment, token, test_use_cases, test_documents):
    body, messages = asyncio.run(_messages(deployment, token, "system-test-stream"))
    assert "escalated" not in body, body
    assert body["judged"] is True, body   # the judge is on: it's human review being off that allows streaming
    chunks = [m["text"] for m in messages if m.get("type") == "chunk"]
    assert chunks and "".join(chunks) == body["answer"], messages
    assert messages[-2]["type"] == "done" and messages[-1] == body, messages


def test_a_streamed_answer_is_still_returned_when_its_connection_closes(deployment, token, test_use_cases,
                                                                       test_documents):
    """Closing the page partway through an answer mustn't lose it: the HTTP response still has all of it."""
    async def ask_then_close() -> tuple[int, dict, str]:
        async with websockets.connect(f"{deployment.outputs['WsApiUrl'].rstrip('/')}?token={token}") as ws:
            await ws.send(json.dumps({"action": "whoami"}))
            connection_id = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))["connectionId"]
            response = asyncio.create_task(asyncio.to_thread(
                websocket_check.post_query, deployment.outputs["ApiEndpoint"], token,
                "system-test-stream", connection_id))
            first = json.loads(await asyncio.wait_for(ws.recv(), timeout=60))
        # Closed after the first message, while the rest is being written
        status, body = await response
        return status, body, first.get("text", "")

    status, body, first_part = asyncio.run(ask_then_close())
    assert status == 200, body
    assert first_part and body["answer"].startswith(first_part), (first_part, body)
    assert len(body["answer"]) > len(first_part), body
    assert body["judged"] is True, body   # the router's later steps ran


def _audience(token: str) -> str:
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["aud"]


@pytest.mark.example_frontends
def test_a_token_from_another_app_client_is_accepted(deployment, example_frontends_token):
    """Each browser UI has its own app client on the pool, and $connect accepts an ID token from any of them."""
    assert _audience(example_frontends_token) == deployment.outputs["ExampleFrontendsClientId"]
    assert _audience(example_frontends_token) != deployment.outputs["UserPoolClientId"]

    async def connect() -> bool:
        url = f"{deployment.outputs['WsApiUrl'].rstrip('/')}?token={example_frontends_token}"
        async with websockets.connect(url):
            return True

    assert asyncio.run(connect())
