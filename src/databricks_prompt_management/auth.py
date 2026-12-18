from __future__ import annotations

import os
from dataclasses import dataclass

from fastapi import Header

ROLE_ORDER = {"viewer": 0, "editor": 1, "approver": 2, "admin": 3}


def _csv_env(name: str) -> set[str]:
    return {item.strip().lower() for item in os.getenv(name, "").split(",") if item.strip()}


@dataclass(frozen=True)
class Principal:
    subject: str
    role: str

    def require(self, minimum_role: str) -> None:
        if ROLE_ORDER.get(self.role, -1) < ROLE_ORDER[minimum_role]:
            raise PermissionError(f"{minimum_role} role required")


def resolve_principal(
    x_forwarded_email: str | None = Header(default=None),
    x_prompt_management_actor: str | None = Header(default=None),
    x_prompt_management_role: str | None = Header(default=None),
) -> Principal:
    """Resolve identity from trusted Databricks proxy headers.

    The explicit prompt-management headers are accepted only in local/test mode. In a deployed
    Databricks App the platform-authenticated email is authoritative and roles come from configured
    allowlists.
    """
    deployed = bool(os.getenv("DATABRICKS_APP_NAME"))
    subject = x_forwarded_email or (None if deployed else x_prompt_management_actor) or "local-user"
    normalized = subject.lower()

    if normalized in _csv_env("DPM_ADMINS"):
        role = "admin"
    elif normalized in _csv_env("DPM_APPROVERS"):
        role = "approver"
    elif normalized in _csv_env("DPM_EDITORS"):
        role = "editor"
    elif not deployed:
        role = x_prompt_management_role or "admin"
    else:
        from databricks_prompt_management.repository import get_repository
        from databricks_prompt_management.service import RegistryService

        service = RegistryService(get_repository())
        assignment = service.role_for(normalized)
        if assignment:
            role = assignment
        elif not get_repository().list_events(aggregate_type="role_assignment"):
            # App ACLs should initially expose the app only to its installer. That first
            # authenticated user becomes the bootstrap administrator and can assign roles.
            bootstrap = Principal(subject="first-user-bootstrap", role="admin")
            service.set_role(normalized, "admin", bootstrap)
            role = "admin"
        else:
            role = "viewer"
    return Principal(subject=subject, role=role)
