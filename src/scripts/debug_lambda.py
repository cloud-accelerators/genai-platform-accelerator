"""
Local Lambda debugger — runs a handler in VS Code against a test event.

Edit the SERVICE and EVENT below, then press F5 with "Debug Lambda (direct)"
selected in VS Code.

Requires real AWS credentials (or moto patches if you add them).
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
