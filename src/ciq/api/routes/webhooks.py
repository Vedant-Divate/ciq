"""GitHub webhook receiver for installation lifecycle events.

The receiver is protected by the raw-body HMAC-SHA256 signature that GitHub
sends in ``X-Hub-Signature-256``. It handles only the installation lifecycle
events CIQ needs in Phase 2:

* ``installation`` — created / suspended / unsuspended / deleted /
  ``new_permissions_accepted``
* ``installation_repositories`` — added / removed

Every other event (including ``workflow_run``, which Phase 3 owns) is
acknowledged safely without being processed. No payload body is persisted:
only the resulting workspace status and a minimal audit event.
"""

from __future__ import annotations

import contextlib
import json
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ciq.api.dependencies import get_optional_github_client
from ciq.api.errors import ApiError
from ciq.config import get_settings
from ciq.integrations.github.webhooks import verify_signature
from ciq.services.workspaces import (
    STATUS_ACTIVE,
    STATUS_PERMISSIONS_CHANGED,
    STATUS_REMOVED,
    STATUS_SUSPENDED,
    WorkspaceError,
    WorkspaceService,
)

router = APIRouter(tags=["webhooks"])

SUPPORTED_EVENTS = {"installation", "installation_repositories"}


class WebhookAck(BaseModel):
    """Acknowledgement returned to GitHub."""

    status: str
    event: str | None = None
    action: str | None = None


def _installation_id(payload: dict[str, Any]) -> int | None:
    installation = payload.get("installation")
    if isinstance(installation, dict) and installation.get("id") is not None:
        try:
            return int(installation["id"])
        except (TypeError, ValueError):
            return None
    if payload.get("id") is not None:
        try:
            return int(payload["id"])
        except (TypeError, ValueError):
            return None
    return None


@router.post("/api/webhooks/github", response_model=WebhookAck)
async def github_webhook(
    request: Request,
    github_client=Depends(get_optional_github_client),  # noqa: B008
) -> JSONResponse:
    """Receive a GitHub App webhook delivery."""

    settings = get_settings()
    raw_body = await request.body()
    if len(raw_body) > settings.max_webhook_bytes:
        raise ApiError(
            "PAYLOAD_TOO_LARGE",
            "Webhook payload exceeds the configured size limit",
            413,
        )

    if not settings.github_webhook_secret:
        raise ApiError(
            "WEBHOOK_NOT_CONFIGURED",
            "Webhook secret is not configured on this server",
            500,
        )

    signature = request.headers.get("x-hub-signature-256")
    if not verify_signature(raw_body, signature, settings.github_webhook_secret):
        raise ApiError(
            "INVALID_SIGNATURE",
            "Webhook signature verification failed",
            401,
        )

    event = request.headers.get("x-github-event")
    delivery_id = request.headers.get("x-github-delivery")

    try:
        payload = json.loads(raw_body or b"{}")
    except json.JSONDecodeError as exc:
        raise ApiError("INVALID_PAYLOAD", "Webhook payload is not valid JSON", 400) from exc
    if not isinstance(payload, dict):
        raise ApiError("INVALID_PAYLOAD", "Webhook payload must be a JSON object", 400)

    action = str(payload.get("action") or "") or None
    installation_id = _installation_id(payload)

    if event not in SUPPORTED_EVENTS or installation_id is None:
        return JSONResponse(
            status_code=202,
            content=WebhookAck(
                status="ignored",
                event=event,
                action=action,
            ).model_dump(),
            headers={"X-GitHub-Delivery": delivery_id} if delivery_id else None,
        )

    workspace_service = WorkspaceService(github_client=github_client)
    try:
        if event == "installation":
            status = _installation_status_for_action(action)
            if status is None:
                return JSONResponse(
                    status_code=202,
                    content=WebhookAck(status="ignored", event=event, action=action).model_dump(),
                    headers={"X-GitHub-Delivery": delivery_id} if delivery_id else None,
                )
            workspace_id = workspace_service.apply_installation_status(
                installation_id=installation_id,
                status=status,
                revoked=status == STATUS_REMOVED,
            )
            return JSONResponse(
                status_code=202,
                content=WebhookAck(
                    status="processed" if workspace_id else "ignored",
                    event=event,
                    action=action,
                ).model_dump(),
                headers={"X-GitHub-Delivery": delivery_id} if delivery_id else None,
            )

        # installation_repositories
        if action not in {"added", "removed"}:
            return JSONResponse(
                status_code=202,
                content=WebhookAck(status="ignored", event=event, action=action).model_dump(),
                headers={"X-GitHub-Delivery": delivery_id} if delivery_id else None,
            )

        workspace_id = workspace_service.find_workspace_id_by_installation(installation_id)
        if workspace_id is not None:
            # A transient GitHub failure must not fail the delivery; the
            # repository list is refreshed on the next manual sync.
            with contextlib.suppress(WorkspaceError):
                workspace_service.sync_repositories(workspace_id)
        return JSONResponse(
            status_code=202,
            content=WebhookAck(status="processed", event=event, action=action).model_dump(),
            headers={"X-GitHub-Delivery": delivery_id} if delivery_id else None,
        )
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code) from exc


def _installation_status_for_action(action: str | None) -> str | None:
    if action == "suspended":
        return STATUS_SUSPENDED
    if action == "unsuspended":
        return STATUS_ACTIVE
    if action == "deleted":
        return STATUS_REMOVED
    if action == "new_permissions_accepted":
        return STATUS_PERMISSIONS_CHANGED
    if action == "created":
        # The workspace is created by the connect flow, which knows the CIQ
        # user. The webhook only confirms that the installation exists.
        return None
    return None
