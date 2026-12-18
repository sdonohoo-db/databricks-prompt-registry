from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from databricks_prompt_management.auth import Principal
from databricks_prompt_management.models import (
    AliasRow,
    AuditEventRow,
    ChangeRequestRow,
    PromptRow,
    PromptVersionRow,
    RoleAssignmentRow,
)
from databricks_prompt_management.schemas import PromptVersionCreate
from databricks_prompt_management.uri import PromptReference, validate_alias, validate_name


class NotFoundError(LookupError):
    pass


class ConflictError(RuntimeError):
    pass


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _loads(value: str | None, default=None):
    return default if value is None else json.loads(value)


def _millis(value: datetime) -> int:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return int(value.timestamp() * 1000)


def _hash_template(template: Any) -> str:
    return hashlib.sha256(_json(template).encode()).hexdigest()


def _protected_aliases() -> set[str]:
    return {
        item.strip().lower()
        for item in os.getenv("DPM_PROTECTED_ALIASES", "production").split(",")
        if item.strip()
    }


class RegistryService:
    def __init__(self, session: Session):
        self.session = session

    def _audit(
        self,
        event_type: str,
        principal: Principal,
        resource_type: str,
        resource_id: str,
        *,
        before: Any = None,
        after: Any = None,
        reason: str | None = None,
    ) -> None:
        self.session.add(
            AuditEventRow(
                event_type=event_type,
                actor=principal.subject,
                resource_type=resource_type,
                resource_id=resource_id,
                before_json=None if before is None else _json(before),
                after_json=None if after is None else _json(after),
                reason=reason,
            )
        )

    def register_prompt(self, request: PromptVersionCreate, principal: Principal) -> dict[str, Any]:
        principal.require("editor")
        prompt = self.session.scalar(
            select(PromptRow).where(PromptRow.name == request.name).with_for_update()
        )
        if prompt is None:
            prompt = PromptRow(name=request.name)
            self.session.add(prompt)
            self.session.flush()
        version = prompt.next_version
        prompt.next_version += 1
        model_config = request.model_config_data
        row = PromptVersionRow(
            prompt_name=request.name,
            version=version,
            template_json=_json(request.template),
            commit_message=request.commit_message,
            tags_json=_json(request.tags),
            response_format_json=(
                None if request.response_format is None else _json(request.response_format)
            ),
            model_config_json=None if model_config is None else _json(model_config),
            content_hash=_hash_template(request.template),
            user_id=principal.subject,
        )
        self.session.add(row)
        self.session.flush()
        self._audit(
            "prompt.version.created",
            principal,
            "prompt_version",
            f"{request.name}/{version}",
            after={"version": version, "content_hash": row.content_hash},
            reason=request.commit_message,
        )
        self.session.commit()
        return self.version_dict(row)

    def resolve(self, reference: PromptReference) -> dict[str, Any]:
        version = reference.version
        if reference.alias:
            if reference.alias == "latest":
                version = self.session.scalar(
                    select(func.max(PromptVersionRow.version)).where(
                        PromptVersionRow.prompt_name == reference.name
                    )
                )
            else:
                alias = self.session.get(AliasRow, (reference.name, reference.alias))
                version = alias.version if alias else None
        if version is None:
            raise NotFoundError(f"Prompt reference not found: {reference}")
        row = self.session.scalar(
            select(PromptVersionRow).where(
                PromptVersionRow.prompt_name == reference.name,
                PromptVersionRow.version == int(version),
            )
        )
        if row is None:
            raise NotFoundError(f"Prompt version not found: {reference.name}/{version}")
        return self.version_dict(row)

    def version_dict(self, row: PromptVersionRow) -> dict[str, Any]:
        aliases = list(
            self.session.scalars(
                select(AliasRow.alias)
                .where(
                    AliasRow.prompt_name == row.prompt_name,
                    AliasRow.version == row.version,
                )
                .order_by(AliasRow.alias)
            )
        )
        return {
            "name": row.prompt_name,
            "version": row.version,
            "template": _loads(row.template_json),
            "commit_message": row.commit_message,
            "tags": _loads(row.tags_json, {}),
            "aliases": aliases,
            "creation_timestamp": _millis(row.created_at),
            "last_updated_timestamp": _millis(row.updated_at),
            "user_id": row.user_id,
            "response_format": _loads(row.response_format_json),
            "model_config": _loads(row.model_config_json),
            "content_hash": row.content_hash,
        }

    def list_versions(self, name: str) -> list[dict[str, Any]]:
        rows = self.session.scalars(
            select(PromptVersionRow)
            .where(PromptVersionRow.prompt_name == validate_name(name))
            .order_by(PromptVersionRow.version.desc())
        )
        return [self.version_dict(row) for row in rows]

    def search_prompts(
        self, filter_string: str | None = None, max_results: int | None = None
    ) -> list[dict[str, Any]]:
        statement = select(PromptRow).order_by(PromptRow.name)
        rows = list(self.session.scalars(statement))
        tag_filter = None
        name_filter = None
        if filter_string:
            match = re.fullmatch(
                r"\s*([A-Za-z0-9_.-]+)\s*=\s*['\"]([^'\"]+)['\"]\s*",
                filter_string,
            )
            if not match:
                raise ValueError("Supported filters use field='value' syntax")
            field, value = match.groups()
            if field == "name":
                name_filter = value
            else:
                tag_filter = (field.removeprefix("tags."), value)

        results = []
        for row in rows:
            tags = _loads(row.tags_json, {})
            if name_filter and row.name != name_filter:
                continue
            if tag_filter and tags.get(tag_filter[0]) != tag_filter[1]:
                version_tag_match = any(
                    _loads(item.tags_json, {}).get(tag_filter[0]) == tag_filter[1]
                    for item in self.session.scalars(
                        select(PromptVersionRow).where(PromptVersionRow.prompt_name == row.name)
                    )
                )
                if not version_tag_match:
                    continue
            latest = self.session.scalar(
                select(func.max(PromptVersionRow.version)).where(
                    PromptVersionRow.prompt_name == row.name
                )
            )
            aliases = {
                item.alias: item.version
                for item in self.session.scalars(
                    select(AliasRow).where(AliasRow.prompt_name == row.name)
                )
            }
            results.append(
                {
                    "name": row.name,
                    "description": row.description,
                    "tags": tags,
                    "creation_timestamp": _millis(row.created_at),
                    "latest_version": int(latest or 0),
                    "aliases": aliases,
                }
            )
            if max_results and len(results) >= max_results:
                break
        return results

    def set_alias(
        self,
        name: str,
        alias: str,
        version: int,
        principal: Principal,
        *,
        reason: str | None = None,
        change_request_id: str | None = None,
    ) -> None:
        name, alias = validate_name(name), validate_alias(alias)
        minimum_role = "approver" if alias.lower() in _protected_aliases() else "editor"
        principal.require(minimum_role)
        target = self.session.scalar(
            select(PromptVersionRow).where(
                PromptVersionRow.prompt_name == name, PromptVersionRow.version == version
            )
        )
        if target is None:
            raise NotFoundError(f"Prompt version not found: {name}/{version}")

        if change_request_id:
            request = self.session.get(ChangeRequestRow, change_request_id)
            if request is None or request.status != "approved":
                raise ConflictError("change request must be approved before promotion")
            if (request.prompt_name, request.version, request.alias) != (name, version, alias):
                raise ConflictError("change request target does not match alias mutation")

        existing = self.session.get(AliasRow, (name, alias))
        before = None if existing is None else {"version": existing.version}
        if existing is None:
            self.session.add(
                AliasRow(
                    prompt_name=name,
                    alias=alias,
                    version=version,
                    updated_by=principal.subject,
                )
            )
        else:
            existing.version = version
            existing.updated_by = principal.subject
        if change_request_id:
            request.status = "promoted"
            request.decided_by = request.decided_by or principal.subject
            request.decided_at = request.decided_at or datetime.now(UTC)
        self._audit(
            "prompt.alias.set",
            principal,
            "prompt_alias",
            f"{name}@{alias}",
            before=before,
            after={"version": version, "content_hash": target.content_hash},
            reason=reason,
        )
        self.session.commit()

    def delete_alias(self, name: str, alias: str, principal: Principal) -> None:
        minimum_role = "approver" if alias.lower() in _protected_aliases() else "editor"
        principal.require(minimum_role)
        row = self.session.get(AliasRow, (validate_name(name), validate_alias(alias)))
        if row is None:
            raise NotFoundError(f"Prompt alias not found: {name}@{alias}")
        before = {"version": row.version}
        self.session.delete(row)
        self._audit(
            "prompt.alias.deleted",
            principal,
            "prompt_alias",
            f"{name}@{alias}",
            before=before,
        )
        self.session.commit()

    def set_prompt_tag(self, name: str, key: str, value: str, principal: Principal) -> None:
        principal.require("editor")
        row = self.session.get(PromptRow, validate_name(name))
        if row is None:
            raise NotFoundError(f"Prompt not found: {name}")
        tags = _loads(row.tags_json, {})
        before = tags.get(key)
        tags[key] = value
        row.tags_json = _json(tags)
        self._audit("prompt.tag.set", principal, "prompt", name, before=before, after=value)
        self.session.commit()

    def get_prompt_tags(self, name: str) -> dict[str, str]:
        row = self.session.get(PromptRow, validate_name(name))
        if row is None:
            raise NotFoundError(f"Prompt not found: {name}")
        return _loads(row.tags_json, {})

    def delete_prompt_tag(self, name: str, key: str, principal: Principal) -> None:
        principal.require("editor")
        row = self.session.get(PromptRow, validate_name(name))
        if row is None:
            raise NotFoundError(f"Prompt not found: {name}")
        tags = _loads(row.tags_json, {})
        before = tags.pop(key, None)
        row.tags_json = _json(tags)
        self._audit("prompt.tag.deleted", principal, "prompt", name, before=before)
        self.session.commit()

    def _version_row(self, name: str, version: int) -> PromptVersionRow:
        row = self.session.scalar(
            select(PromptVersionRow).where(
                PromptVersionRow.prompt_name == validate_name(name),
                PromptVersionRow.version == version,
            )
        )
        if row is None:
            raise NotFoundError(f"Prompt version not found: {name}/{version}")
        return row

    def set_version_tag(
        self, name: str, version: int, key: str, value: str, principal: Principal
    ) -> None:
        principal.require("editor")
        row = self._version_row(name, version)
        tags = _loads(row.tags_json, {})
        before = tags.get(key)
        tags[key] = value
        row.tags_json = _json(tags)
        self._audit(
            "prompt.version_tag.set",
            principal,
            "prompt_version",
            f"{name}/{version}",
            before=before,
            after=value,
        )
        self.session.commit()

    def delete_version_tag(self, name: str, version: int, key: str, principal: Principal) -> None:
        principal.require("editor")
        row = self._version_row(name, version)
        tags = _loads(row.tags_json, {})
        before = tags.pop(key, None)
        row.tags_json = _json(tags)
        self._audit(
            "prompt.version_tag.deleted",
            principal,
            "prompt_version",
            f"{name}/{version}",
            before=before,
        )
        self.session.commit()

    def set_model_config(
        self, name: str, version: int, model_config: dict[str, Any], principal: Principal
    ) -> None:
        principal.require("editor")
        row = self._version_row(name, version)
        before = _loads(row.model_config_json)
        row.model_config_json = _json(model_config)
        self._audit(
            "prompt.model_config.set",
            principal,
            "prompt_version",
            f"{name}/{version}",
            before=before,
            after=model_config,
        )
        self.session.commit()

    def delete_model_config(self, name: str, version: int, principal: Principal) -> None:
        principal.require("editor")
        row = self._version_row(name, version)
        before = _loads(row.model_config_json)
        row.model_config_json = None
        self._audit(
            "prompt.model_config.deleted",
            principal,
            "prompt_version",
            f"{name}/{version}",
            before=before,
        )
        self.session.commit()

    def delete_version(self, name: str, version: int, principal: Principal) -> None:
        principal.require("admin")
        row = self._version_row(name, version)
        aliases = list(
            self.session.scalars(
                select(AliasRow).where(AliasRow.prompt_name == name, AliasRow.version == version)
            )
        )
        for alias in aliases:
            self.session.delete(alias)
        self.session.delete(row)
        self._audit(
            "prompt.version.deleted",
            principal,
            "prompt_version",
            f"{name}/{version}",
            before={"content_hash": row.content_hash},
        )
        remaining = self.session.scalar(
            select(func.count())
            .select_from(PromptVersionRow)
            .where(
                PromptVersionRow.prompt_name == name,
                PromptVersionRow.version != version,
            )
        )
        if not remaining:
            prompt = self.session.get(PromptRow, name)
            if prompt:
                self.session.delete(prompt)
        self.session.commit()

    def create_change_request(
        self,
        name: str,
        version: int,
        alias: str,
        reason: str | None,
        evidence: dict[str, Any],
        principal: Principal,
    ) -> dict[str, Any]:
        principal.require("editor")
        self._version_row(name, version)
        row = ChangeRequestRow(
            prompt_name=validate_name(name),
            version=version,
            alias=validate_alias(alias),
            requested_by=principal.subject,
            reason=reason,
            evidence_json=_json(evidence),
        )
        self.session.add(row)
        self.session.flush()
        self._audit(
            "change_request.created",
            principal,
            "change_request",
            row.id,
            after={"name": name, "version": version, "alias": alias, "evidence": evidence},
            reason=reason,
        )
        self.session.commit()
        return self.change_request_dict(row)

    def decide_change_request(
        self, request_id: str, decision: str, reason: str | None, principal: Principal
    ) -> dict[str, Any]:
        principal.require("approver")
        row = self.session.get(ChangeRequestRow, request_id)
        if row is None:
            raise NotFoundError(f"Change request not found: {request_id}")
        if row.status != "pending":
            raise ConflictError(f"Change request is already {row.status}")
        if row.requested_by.lower() == principal.subject.lower() and principal.role != "admin":
            raise ConflictError("Separation of duties prevents self-approval")
        if decision not in {"approved", "rejected"}:
            raise ValueError("decision must be approved or rejected")
        row.status = decision
        row.decided_by = principal.subject
        row.decided_at = datetime.now(UTC)
        if reason:
            row.reason = reason
        self._audit(
            f"change_request.{decision}",
            principal,
            "change_request",
            row.id,
            before={"status": "pending"},
            after={"status": decision},
            reason=reason,
        )
        self.session.commit()
        return self.change_request_dict(row)

    def list_change_requests(self) -> list[dict[str, Any]]:
        return [
            self.change_request_dict(row)
            for row in self.session.scalars(
                select(ChangeRequestRow).order_by(ChangeRequestRow.created_at.desc())
            )
        ]

    @staticmethod
    def change_request_dict(row: ChangeRequestRow) -> dict[str, Any]:
        return {
            "id": row.id,
            "name": row.prompt_name,
            "version": row.version,
            "alias": row.alias,
            "status": row.status,
            "requested_by": row.requested_by,
            "decided_by": row.decided_by,
            "reason": row.reason,
            "evidence": _loads(row.evidence_json, {}),
            "created_at": row.created_at.isoformat(),
            "decided_at": None if row.decided_at is None else row.decided_at.isoformat(),
        }

    def audit_events(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = self.session.scalars(
            select(AuditEventRow).order_by(AuditEventRow.created_at.desc()).limit(limit)
        )
        return [
            {
                "id": row.id,
                "event_type": row.event_type,
                "actor": row.actor,
                "resource_type": row.resource_type,
                "resource_id": row.resource_id,
                "before": _loads(row.before_json),
                "after": _loads(row.after_json),
                "reason": row.reason,
                "created_at": row.created_at.isoformat(),
                "exported_at": None if row.exported_at is None else row.exported_at.isoformat(),
            }
            for row in rows
        ]

    def set_role(self, subject: str, role: str, principal: Principal) -> dict[str, Any]:
        principal.require("admin")
        normalized = subject.strip().lower()
        if role not in {"viewer", "editor", "approver", "admin"}:
            raise ValueError("role must be viewer, editor, approver, or admin")
        row = self.session.get(RoleAssignmentRow, normalized)
        before = None if row is None else {"role": row.role}
        if row is None:
            row = RoleAssignmentRow(
                subject=normalized,
                role=role,
                assigned_by=principal.subject,
            )
            self.session.add(row)
        else:
            row.role = role
            row.assigned_by = principal.subject
            row.assigned_at = datetime.now(UTC)
        self._audit(
            "role.assigned",
            principal,
            "role_assignment",
            normalized,
            before=before,
            after={"role": role},
        )
        self.session.commit()
        return self.role_dict(row)

    def list_roles(self, principal: Principal) -> list[dict[str, Any]]:
        principal.require("admin")
        return [
            self.role_dict(row)
            for row in self.session.scalars(
                select(RoleAssignmentRow).order_by(RoleAssignmentRow.subject)
            )
        ]

    @staticmethod
    def role_dict(row: RoleAssignmentRow) -> dict[str, Any]:
        return {
            "subject": row.subject,
            "role": row.role,
            "assigned_by": row.assigned_by,
            "assigned_at": row.assigned_at.isoformat(),
        }
