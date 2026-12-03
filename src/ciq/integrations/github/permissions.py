"""Canonical read-only GitHub App permission manifest (ADR-0004).

The same definition drives:

* validation of an actual installation's permission map, and
* the permission text returned by ``GET /api/permissions``.

Nothing in this module performs network I/O or persists data.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class RequiredPermission:
    """One read-only permission CIQ requires from its GitHub App."""

    scope: str
    access: str
    reason: str


#: Approved MVP permission set. Do not duplicate this list elsewhere.
REQUIRED_PERMISSIONS: tuple[RequiredPermission, ...] = (
    RequiredPermission(
        scope="metadata",
        access="read",
        reason="Identify the installation and the repositories it contains.",
    ),
    RequiredPermission(
        scope="actions",
        access="read",
        reason="Read workflow run metadata and job logs after a failure.",
    ),
    RequiredPermission(
        scope="contents",
        access="read",
        reason="Read commit metadata and selected changed-file context.",
    ),
    RequiredPermission(
        scope="pull_requests",
        access="read",
        reason="Read linked pull request titles and numbers for context.",
    ),
)

READ_ONLY_GUARANTEES: tuple[str, ...] = (
    "CIQ never writes to a repository, reruns a workflow, creates a branch or pull request.",
    "CIQ never executes repository code or shell commands.",
    "Installation access tokens are minted per request and never stored.",
)


class InstallationPermissionError(Exception):
    """Raised when an installation lacks an approved read-only permission."""

    def __init__(self, missing: list[dict[str, str | None]]) -> None:
        super().__init__("Installation is missing required read permissions")
        self.missing = missing


def validate_installation_permissions(permissions: Mapping[str, str]) -> None:
    """Require every approved permission at exactly its approved read level.

    Elevated access (``write``/``admin``) is also rejected: ADR-0004 fixes a
    strictly read-only App, and an unexpected level means the installation
    must be updated through GitHub before CIQ activates a workspace.
    """

    missing: list[dict[str, str | None]] = []
    for required in REQUIRED_PERMISSIONS:
        actual = permissions.get(required.scope)
        if actual != required.access:
            missing.append(
                {
                    "scope": required.scope,
                    "required": required.access,
                    "actual": actual,
                }
            )
    if missing:
        raise InstallationPermissionError(missing)


def permission_manifest() -> list[dict[str, str]]:
    """Return the canonical manifest as plain API-friendly mappings."""

    return [
        {"scope": item.scope, "access": item.access, "reason": item.reason}
        for item in REQUIRED_PERMISSIONS
    ]
