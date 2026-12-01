"""Throwaway Phase 0 GitHub App spike — NOT production webhook/ingestion code.

Two commands:
    uv run python scripts/github_app_spike.py serve --port 3001
    uv run python scripts/github_app_spike.py check

Secrets are read from ignored local files and never printed. Only sanitized
metadata is logged; raw bodies, signatures, tokens and log bytes are discarded.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from ciq.integrations.github.webhooks import verify_signature

ROOT = Path(__file__).resolve().parents[1]
SECRET_FILE = ROOT / ".secrets/webhook-secret.txt"
KEY_FILE = ROOT / ".secrets/github-app.pem"
API_VERSION = "2022-11-28"
MAX_BODY = 1_048_576
MAX_LOG_BYTES = 1_048_576
EVIDENCE_FILE = Path(
    os.environ.get(
        "CIQ_SPIKE_EVIDENCE",
        str(Path(tempfile.gettempdir()) / "ciq-app-spike" / "deliveries.jsonl"),
    )
)


def _secret() -> str:
    return SECRET_FILE.read_text(encoding="utf-8").strip()


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _jwt(app_id: str) -> str:
    now = int(time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    payload = {"iat": now - 60, "exp": now + 540, "iss": app_id}
    signing_input = ".".join(
        _b64url(json.dumps(part, separators=(",", ":")).encode()) for part in (header, payload)
    )
    key = serialization.load_pem_private_key(KEY_FILE.read_bytes(), password=None)
    signature = key.sign(  # type: ignore[attr-defined]
        signing_input.encode(), padding.PKCS1v15(), hashes.SHA256()
    )
    return f"{signing_input}.{_b64url(signature)}"


def _sanitize(payload: dict[str, Any]) -> dict[str, Any]:
    run = payload.get("workflow_run") or {}
    repo = payload.get("repository") or {}
    return {
        "event": payload.get("action"),
        "delivery": payload.get("delivery"),
        "installation_id": (payload.get("installation") or {}).get("id"),
        "repository": repo.get("full_name"),
        "run_id": run.get("id"),
        "workflow": run.get("name"),
        "conclusion": run.get("conclusion"),
        "sender": (payload.get("sender") or {}).get("login"),
    }


def serve(port: int) -> int:
    secret = _secret()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0"))
            if length <= 0 or length > MAX_BODY:
                self.send_response(413)
                self.end_headers()
                return
            raw = self.rfile.read(length)
            valid = verify_signature(raw, self.headers.get("x-hub-signature-256"), secret)
            if not valid:
                rejection = {
                    "delivery_id": self.headers.get("x-github-delivery"),
                    "event_name": self.headers.get("x-github-event"),
                    "signature_valid": False,
                }
                EVIDENCE_FILE.parent.mkdir(parents=True, exist_ok=True)
                with EVIDENCE_FILE.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(rejection, sort_keys=True) + "\n")
                print("webhook rejected: " + json.dumps(rejection, sort_keys=True), flush=True)
                self.send_response(401)
                self.end_headers()
                return

            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {}
            summary = _sanitize(payload if isinstance(payload, dict) else {})
            summary["signature_valid"] = True
            summary["event_name"] = self.headers.get("x-github-event")
            summary["delivery_id"] = self.headers.get("x-github-delivery")
            EVIDENCE_FILE.parent.mkdir(parents=True, exist_ok=True)
            with EVIDENCE_FILE.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(summary, sort_keys=True) + "\n")
            print("webhook accepted: " + json.dumps(summary, sort_keys=True), flush=True)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, fmt: str, *args: object) -> None:
            return

    print(f"spike receiver on 127.0.0.1:{port} (evidence: {EVIDENCE_FILE})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
    return 0


def _header(client: httpx.Client, token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
    }


def check() -> int:
    app_id = os.environ.get("CIQ_SPIKE_APP_ID", "")
    repo = os.environ.get("CIQ_SPIKE_REPO", "")
    if not app_id or not repo:
        print("set CIQ_SPIKE_APP_ID and CIQ_SPIKE_REPO")
        return 2

    with httpx.Client(base_url="https://api.github.com", timeout=20) as app_client:
        jwt_token = _jwt(app_id)
        installations = app_client.get("/app/installations", headers=_header(app_client, jwt_token))
        rows = installations.json()
        print(f"GET /app/installations -> {installations.status_code} count={len(rows)}")
        selected = next(
            (row for row in rows if row.get("account", {}).get("login") in repo.split("/")),
            rows[0] if rows else None,
        )
        if selected is None:
            print("no installation found for the App")
            return 1
        installation_id = selected["id"]
        print(
            f"installation id={installation_id} account={selected.get('account', {}).get('login')}"
        )
        token_response = app_client.post(
            f"/app/installations/{installation_id}/access_tokens",
            headers=_header(app_client, jwt_token),
        )
        if token_response.status_code != 201:
            print(f"POST access_tokens -> {token_response.status_code}")
            return 1
        token = token_response.json()["token"]
        print(f"POST /app/installations/{installation_id}/access_tokens -> 201")

    with httpx.Client(
        base_url="https://api.github.com",
        headers=_header(app_client, token),
        timeout=20,
        follow_redirects=False,
    ) as client:
        run_id = os.environ.get("CIQ_SPIKE_RUN_ID", "")
        if not run_id:
            runs = client.get(f"/repos/{repo}/actions/runs", params={"per_page": 1})
            run_id = str(runs.json()["workflow_runs"][0]["id"])
        run_path = f"/repos/{repo}/actions/runs/{run_id}"
        run_response = client.get(run_path)
        run = run_response.json()
        print(
            f"GET {run_path} -> {run_response.status_code} "
            f"conclusion={run.get('conclusion')} event={run.get('event')}"
        )
        jobs_response = client.get(f"{run_path}/jobs")
        jobs = jobs_response.json().get("jobs", [])
        failed = [job for job in jobs if job.get("conclusion") == "failure"]
        print(f"GET {run_path}/jobs -> {jobs_response.status_code} failed_jobs={len(failed)}")
        if failed:
            log_path = f"/repos/{repo}/actions/jobs/{failed[0]['id']}/logs"
            first = client.get(log_path)
            print(
                f"GET {log_path} -> {first.status_code} "
                f"location_present={'location' in first.headers}"
            )
            location = first.headers.get("location")
            if location and first.status_code in (302, 303, 307):
                with (
                    httpx.Client(timeout=20, follow_redirects=False) as log_client,
                    log_client.stream("GET", location) as streamed,
                ):
                    chunks = bytearray()
                    for chunk in streamed.iter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) >= MAX_LOG_BYTES:
                            break
                    print(f"log redirect GET -> {streamed.status_code} bytes_read={len(chunks)}")
        sha = str(run.get("head_sha", ""))
        if sha:
            commit_response = client.get(f"/repos/{repo}/commits/{sha}")
            print(f"GET commit -> {commit_response.status_code} sha_prefix={sha[:7]}")
            pulls_response = client.get(f"/repos/{repo}/commits/{sha}/pulls")
            print(
                f"GET linked pulls -> {pulls_response.status_code} "
                f"count={len(pulls_response.json())}"
            )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    server = sub.add_parser("serve")
    server.add_argument("--port", type=int, default=3001)
    sub.add_parser("check")
    args = parser.parse_args()
    if args.command == "serve":
        return serve(args.port)
    return check()


if __name__ == "__main__":
    raise SystemExit(main())
