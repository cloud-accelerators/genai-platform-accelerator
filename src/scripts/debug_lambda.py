"""
Local Lambda debugger — runs one Lambda's handler directly against a test event.

Set SERVICE and EVENT below, and the environment variables that handler reads,
as its stack sets them, then run this file under any debugger and set
breakpoints in the handler. See "Debugging" in docs/guides/testing.md.

It calls real AWS services, so it needs credentials for a deployment.
"""
import json
import os
import sys

# ── Which Lambda to invoke ────────────────────────────────────────────────────
SERVICE = "runtime-router"

# ── Test event ────────────────────────────────────────────────────────────────
EVENT = {
    "body": json.dumps({
        "query": "What is the annual leave policy?",
        "useCaseId": "hr-assistant",
    }),
    "requestContext": {
        "authorizer": {
            "claims": {"sub": "debug-user"}
        }
    },
}

# ── Inject service src onto path and invoke ───────────────────────────────────
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "services", SERVICE, "src"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "services", "shared", "src"))

import handler  # type: ignore[import-not-found]  # noqa: E402 — the Lambda chosen above; set breakpoints in its handler.py

result = handler.handler(EVENT, None)
print(json.dumps(result, indent=2))
