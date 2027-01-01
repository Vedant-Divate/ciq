"""Send one synthetic signed workflow_run.completed webhook to a local API.

Example (after seeding an active workspace/repository in the dev database):

    uv run python scripts/simulate_workflow_webhook.py \
        --installation-id 187882769 --repository-id 555001

The webhook secret is read locally and never printed. The payload is
synthetic and contains no repository code, logs or credentials.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
from pathlib import Path

import httpx


def build_payload(args: argparse.Namespace) -> dict:
    return {
        "action": "completed",
        "installation": {"id": args.installation_id},
        "repository": {"id": args.repository_id, "full_name": "synthetic/example"},
        "workflow_run": {
            "id": args.run_id,
            "run_attempt": args.attempt,
            "workflow_id": args.workflow_id,
            "name": "CI",
            "event": "push",
            "head_branch": "main",
            "head_sha": "a" * 40,
            "status": "completed",
            "conclusion": args.conclusion,
            "created_at": "2026-12-09T10:00:00Z",
            "updated_at": "2026-12-09T10:05:00Z",
            "html_url": (f"https://github.com/synthetic/example/actions/runs/{args.run_id}"),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--installation-id", type=int, required=True)
    parser.add_argument("--repository-id", type=int, required=True)
    parser.add_argument("--run-id", type=int, default=987654321)
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--workflow-id", type=int, default=424242)
    parser.add_argument(
        "--conclusion",
        choices=["failure", "success", "timed_out", "cancelled"],
        default="failure",
    )
    parser.add_argument("--delivery-id", default=f"simulated-{int(time.time())}")
    parser.add_argument(
        "--secret-file",
        default=os.environ.get("CIQ_GITHUB_WEBHOOK_SECRET_FILE", ".secrets/webhook-secret.txt"),
    )
    args = parser.parse_args()

    secret = os.environ.get("CIQ_GITHUB_WEBHOOK_SECRET", "").strip()
    if not secret:
        secret = Path(args.secret_file).read_text(encoding="utf-8").strip()
    if not secret:
        parser.error("webhook secret is empty")

    body = json.dumps(build_payload(args)).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    response = httpx.post(
        f"{args.base_url.rstrip('/')}/api/webhooks/github",
        content=body,
        headers={
            "content-type": "application/json",
            "x-github-event": "workflow_run",
            "x-github-delivery": args.delivery_id,
            "x-hub-signature-256": f"sha256={signature}",
        },
        timeout=10,
    )
    print(f"status: {response.status_code}")
    print(response.text)
    return 0 if response.status_code == 202 else 1


if __name__ == "__main__":
    sys.exit(main())
