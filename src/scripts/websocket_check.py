#!/usr/bin/env python3
"""WebSocket check — tests signing in on the WebSocket API and a pushed result.

Connects to the WebSocket API with the signed-in user's token (the same token as
the REST API, in the "token" query parameter), asks for the connection's ID by
sending a message, sends POST /query with that connectionId, and waits for the
result to be pushed to the connection. Used by step 8 of the smoke test guide.

Works for the cognito and oidc auth modes. iam mode signs the connection with
SigV4 instead, and api-key deployments and the private network modes have no
WebSocket API.

Usage:
  python src/scripts/websocket_check.py \
      --ws-url wss://abc123.execute-api.eu-west-2.amazonaws.com/live \
      --api-url https://def456.execute-api.eu-west-2.amazonaws.com/v1 \
      --token-file ~/.accelerator/id-token --use-case smoke-test

Needs the websockets package (in requirements-dev.txt).
"""

import argparse
import asyncio
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import websockets

QUESTION = "How much is the home office allowance?"


def post_query(api_url: str, token: str, use_case: str, connection_id: str) -> tuple[int, dict]:
    """POST /query with the connectionId; returns the HTTP status and body."""
    request = urllib.request.Request(
        f"{api_url.rstrip('/')}/query?useCaseId={use_case}",
        data=json.dumps({"query": QUESTION, "connectionId": connection_id}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 — the API URL is given by the user
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


async def check(args: argparse.Namespace) -> bool:
    """Run the check; True if the result was pushed to this connection."""
    token = Path(args.token_file).expanduser().read_text().strip()
    try:
        connection = await websockets.connect(f"{args.ws_url.rstrip('/')}?token={token}")
    except websockets.InvalidStatus as exc:
        print(f"Connection refused: HTTP {exc.response.status_code}. Is the token current (step 2)?")
        return False

    async with connection as ws:
        await ws.send(json.dumps({"action": "whoami"}))
        reply = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
        connection_id = reply["connectionId"]
        print(f"Connected; connectionId {connection_id}")

        status, body = await asyncio.to_thread(post_query, args.api_url, token, args.use_case, connection_id)
        print(f"POST /query: HTTP {status}, requestId {body.get('requestId')}")
        if status not in (200, 202):
            print(f"  {body}")
            return False

        # Streamed tokens ("chunk"/"done") may arrive first; wait for the result
        loop = asyncio.get_running_loop()
        deadline = loop.time() + args.timeout
        chunks = 0
        while loop.time() < deadline:
            try:
                message = json.loads(await asyncio.wait_for(ws.recv(), timeout=deadline - loop.time()))
            except TimeoutError:
                break
            if message.get("type") == "chunk":
                chunks += 1
            elif message.get("requestId") == body.get("requestId") and "answer" in message:
                print(f"Pushed result received ({chunks} streamed chunks first): "
                      f"{message['answer'][:100]!r}")
                return True
        print(f"No pushed result within {args.timeout} seconds ({chunks} streamed chunks).")
        return False


def main() -> None:
    """Parse arguments and run the check; exits non-zero if it fails."""
    parser = argparse.ArgumentParser(description="Check WebSocket sign-in and pushed results.")
    parser.add_argument("--ws-url", required=True, help="the WsApiUrl output (wss://…/live)")
    parser.add_argument("--api-url", required=True, help="the REST API endpoint (ApiEndpoint output)")
    parser.add_argument("--token-file", required=True, help="file holding the signed-in user's ID token")
    parser.add_argument("--use-case", default="smoke-test", help="use case to ask (default smoke-test)")
    parser.add_argument("--timeout", type=int, default=60, help="seconds to wait for the pushed result")
    args = parser.parse_args()
    sys.exit(0 if asyncio.run(check(args)) else 1)


if __name__ == "__main__":
    main()
