"""Throwaway Phase 0 GitHub read-only API spike.

Not production ingestion code. Prints only status codes and sanitized metadata;
never prints tokens, redirect URLs or raw log bytes, and never writes logs.

Usage:
    CIQ_SPIKE_REPO=owner/repo CIQ_SPIKE_RUN_ID=123 uv run python scripts/github_spike.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import httpx

API_VERSION = "2022-11-28"
MAX_LOG_BYTES = 1_048_576
SAFE_RUN_KEYS = ("id", "name", "status", "conclusion", "event", "run_attempt")
SAFE_JOB_KEYS = ("id", "name", "status", "conclusion")


def _token() -> str:
    gh = shutil.which("gh")
    if gh is None:
        raise RuntimeError("gh CLI not found on PATH")
    result = subprocess.run(  # noqa: S603 - fixed path resolved via shutil.which
        [gh, "auth", "token"],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _client(token: str) -> httpx.Client:
    return httpx.Client(
        base_url="https://api.github.com",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
        },
        timeout=20,
        follow_redirects=False,
    )


def _safe(data: dict[str, object], keys: tuple[str, ...]) -> dict[str, object]:
    return {key: data[key] for key in keys if key in data}


def main() -> int:
    repo = os.environ.get("CIQ_SPIKE_REPO", "")
    run_id = os.environ.get("CIQ_SPIKE_RUN_ID", "")
    if not repo or not run_id:
        print("set CIQ_SPIKE_REPO and CIQ_SPIKE_RUN_ID")
        return 2

    client = _client(_token())
    run_path = f"/repos/{repo}/actions/runs/{run_id}"
    print(f"repo={repo} run_id={run_id} api_version={API_VERSION}")

    run_response = client.get(run_path)
    run = run_response.json()
    print(f"GET {run_path} -> {run_response.status_code} {_safe(run, SAFE_RUN_KEYS)}")

    jobs_response = client.get(f"{run_path}/jobs")
    jobs = jobs_response.json().get("jobs", [])
    print(f"GET {run_path}/jobs -> {jobs_response.status_code} jobs={len(jobs)}")
    failed_jobs = [job for job in jobs if job.get("conclusion") == "failure"]
    print("failed jobs: " + repr([_safe(job, SAFE_JOB_KEYS) for job in failed_jobs]))

    if failed_jobs:
        job_id = failed_jobs[0]["id"]
        log_path = f"/repos/{repo}/actions/jobs/{job_id}/logs"
        first = client.get(log_path)
        print(
            f"GET {log_path} -> {first.status_code} location_present={'location' in first.headers}"
        )
        location = first.headers.get("location")
        if location and first.status_code in (302, 303, 307):
            # The redirect is pre-signed: sending the API Bearer token to it
            # produces 401. Use a clean client and never persist the bytes.
            with httpx.Client(timeout=20, follow_redirects=False) as log_client:
                with log_client.stream("GET", location) as streamed:
                    chunks = bytearray()
                    for chunk in streamed.iter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) >= MAX_LOG_BYTES:
                            break
                    print(
                        "log redirect GET -> "
                        f"{streamed.status_code} bytes_read={len(chunks)} "
                        f"truncated={len(chunks) >= MAX_LOG_BYTES}"
                    )
                second = log_client.get(location)
                print(f"reuse of log redirect -> {second.status_code}")

    head_sha = str(run.get("head_sha", ""))
    if head_sha:
        commit_path = f"/repos/{repo}/commits/{head_sha}"
        commit_response = client.get(commit_path)
        print(f"GET {commit_path} -> {commit_response.status_code} sha_prefix={head_sha[:7]}")
        pull_path = f"{commit_path}/pulls"
        pull_response = client.get(pull_path, headers={"Accept": "application/vnd.github+json"})
        print(
            f"GET {pull_path} -> {pull_response.status_code} linked_prs={len(pull_response.json())}"
        )

    client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
