"""GitHub webhook receiver.

The receiver is protected by the raw-body HMAC-SHA256 signature that GitHub
sends in ``X-Hub-Signature-256``. It handles:

* ``installation`` lifecycle events;
* ``installation_repositories`` added/removed events; and
* ``workflow_run`` ``completed`` events through the durable Phase 3
  ingestion service (tenant validation, delivery/run idempotency, outbox).

Every other event/action is acknowledged safely without processing. No raw
payload body is persisted: lifecycle handling stores workspace status/audit
metadata, and workflow ingestion stores only validated minimal fields plus a
payload hash.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ciq.api.dependencies import get_optional_github_client, get_workflow_ingestion_service
from ciq.api.errors import ApiError
from ciq.config import get_settings
from ciq.integrations.github.webhooks import verify_signature
from ciq.integrations.github.workflow_run import (
    WorkflowRunPayloadError,
    parse_workflow_run_completed,
)
from ciq.services.webhook_ingestion import (
    WebhookIngestionService,
    WebhookIngestionUnavailable,
)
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
    reason: str | None = None
    workflow_run_id: str | None = None
    webhook_delivery_id: str | None = None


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


def _ack_response(
    *,
    status: str,
    event: str | None,
    action: str | None,
    delivery_id: str | None,
    reason: str | None = None,
    workflow_run_id: str | None = None,
    webhook_delivery_id: str | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=202,
        content=WebhookAck(
            status=status,
            event=event,
            action=action,
            reason=reason,
            workflow_run_id=workflow_run_id,
            webhook_delivery_id=webhook_delivery_id,
        ).model_dump(),
        headers={"X-GitHub-Delivery": delivery_id} if delivery_id else None,
    )


async def _read_body_within_limit(request: Request, max_bytes: int) -> tuple[bytes, bool]:
    """Read request body in bounded chunks.

    Consumes the request stream incrementally and stops as soon as the
    cumulative size exceeds ``max_bytes``. Returns ``(body, within_limit)``.
    When ``within_limit`` is ``False``, ``body`` contains only the partial
    chunks read before the limit was exceeded and must not be used for HMAC
    verification or persistence. When within the limit, ``body`` is the
    complete raw request body, byte-for-byte identical to what the client
    sent, suitable for HMAC verification.
    """

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():  # type: ignore[attr-defined]
        total += len(chunk)
        if total > max_bytes:
            # Exceeded the limit: stop consuming immediately, do not retain
            # or read the remainder. The partial body is discarded.
            return b"".join(chunks), False
        chunks.append(chunk)
    return b"".join(chunks), True


def _handle_workflow_run(
    *,
    ingestion_service: WebhookIngestionService,
    payload: dict[str, Any],
    raw_body: bytes,
    delivery_id: str | None,
    action: str | None,
    counters,
) -> JSONResponse:
    if action != "completed":
        return _ack_response(
            status="ignored",
            event="workflow_run",
            action=action,
            delivery_id=delivery_id,
            reason="UNSUPPORTED_ACTION",
        )
    if not delivery_id:
        counters.increment_rejected()
        raise ApiError(
            "INVALID_PAYLOAD",
            "Webhook delivery ID is required",
            422,
            details={"field": "x-github-delivery"},
        )
    try:
        event = parse_workflow_run_completed(payload)
    except WorkflowRunPayloadError as exc:
        counters.increment_rejected()
        raise ApiError(
            "INVALID_PAYLOAD",
            "Webhook payload is missing or has invalid required fields",
            422,
            details={"field": exc.field},
        ) from exc

    # HMAC + JSON + delivery ID + payload field validation all passed:
    # this is a valid signed and structurally valid webhook. Increment valid
    # before database persistence so a DB outage still counts it as valid.
    counters.increment_valid()

    payload_sha256 = hashlib.sha256(raw_body).hexdigest()
    try:
        receipt = ingestion_service.receive_completed(
            event=event,
            delivery_id=delivery_id,
            payload_sha256=payload_sha256,
        )
    except WebhookIngestionUnavailable as exc:
        # valid was already incremented above; DB outage does not undo it.
        raise ApiError(
            "INGESTION_UNAVAILABLE",
            "Workflow webhook could not be durably accepted",
            503,
        ) from exc

    # Increment counters based on receipt outcome
    if receipt.outcome == "duplicate":
        counters.increment_duplicate()
    elif receipt.outcome == "ignored":
        # Ignored deliveries (unknown installation, inactive workspace,
        # etc.) are valid but not queued
        pass
    elif receipt.outcome == "accepted":
        pass  # Will increment queued or retrying/dead_letter below

    status = receipt.outcome
    if receipt.outbox_id is not None and receipt.workspace_id is not None:
        dispatched = ingestion_service.dispatch_outbox(
            workspace_id=receipt.workspace_id,
            outbox_id=receipt.outbox_id,
        )
        if receipt.outcome == "accepted":
            # _dispatch_claim increments queued after successful DB
            # acknowledgement; do not double-count here.
            status = "queued" if dispatched else "accepted"
    return _ack_response(
        status=status,
        event="workflow_run",
        action=action,
        delivery_id=delivery_id,
        reason=receipt.reason,
        workflow_run_id=str(receipt.workflow_run_id) if receipt.workflow_run_id else None,
        webhook_delivery_id=(
            str(receipt.webhook_delivery_pk) if receipt.webhook_delivery_pk else None
        ),
    )


@router.post("/api/webhooks/github", response_model=WebhookAck)
async def github_webhook(
    request: Request,
    github_client=Depends(get_optional_github_client),  # noqa: B008
    ingestion_service: WebhookIngestionService = Depends(  # noqa: B008
        get_workflow_ingestion_service
    ),
) -> JSONResponse:
    """Receive a GitHub App webhook delivery."""

    settings = get_settings()
    counters = ingestion_service.counters
    counters.increment_received()

    # Read the body in bounded chunks so an oversized request is rejected
    # without buffering the entire payload. Preserve exact raw bytes for HMAC
    # verification when within the configured limit.
    raw_body, within_limit = await _read_body_within_limit(request, settings.max_webhook_bytes)
    if not within_limit:
        counters.increment_rejected()
        raise ApiError(
            "PAYLOAD_TOO_LARGE",
            "Webhook payload exceeds the configured size limit",
            413,
        )

    if not settings.github_webhook_secret:
        # received was already incremented above; a missing server secret
        # is not a malformed payload, so do not increment rejected.
        raise ApiError(
            "WEBHOOK_NOT_CONFIGURED",
            "Webhook secret is not configured on this server",
            500,
        )

    signature = request.headers.get("x-hub-signature-256")
    if not verify_signature(raw_body, signature, settings.github_webhook_secret):
        counters.increment_rejected()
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
        counters.increment_rejected()
        raise ApiError("INVALID_PAYLOAD", "Webhook payload is not valid JSON", 400) from exc
    if not isinstance(payload, dict):
        counters.increment_rejected()
        raise ApiError("INVALID_PAYLOAD", "Webhook payload must be a JSON object", 400)

    action = str(payload.get("action") or "") or None
    installation_id = _installation_id(payload)

    if event == "workflow_run":
        return _handle_workflow_run(
            ingestion_service=ingestion_service,
            payload=payload,
            raw_body=raw_body,
            delivery_id=delivery_id,
            action=action,
            counters=counters,
        )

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
