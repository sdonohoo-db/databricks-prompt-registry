from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from databricks_prompt_management.auth import Principal
from databricks_prompt_management.repository import (
    GovernanceEvent,
    PromptVersionRecord,
    Repository,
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


def _datetime(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _millis(value: str) -> int:
    return int(_datetime(value).timestamp() * 1000)


def _hash_template(template: Any) -> str:
    return hashlib.sha256(_json(template).encode()).hexdigest()


def _protected_aliases() -> set[str]:
    return {
        item.strip().lower()
        for item in os.getenv("DPM_PROTECTED_ALIASES", "production").split(",")
        if item.strip()
    }


class RegistryService:
    def __init__(self, repository: Repository):
        self.repository = repository

    @staticmethod
    def _payload(event: GovernanceEvent) -> dict[str, Any]:
        return _loads(event.payload_json, {})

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
        extra: dict[str, Any] | None = None,
    ) -> GovernanceEvent:
        payload = {"before": before, "after": after}
        if extra:
            payload.update(extra)
        return self.repository.append_event(
            event_type=event_type,
            aggregate_type=resource_type,
            aggregate_id=resource_id,
            actor=principal.subject,
            payload=payload,
            reason=reason,
        )

    def _deleted_versions(self) -> set[str]:
        return {
            event.aggregate_id
            for event in self.repository.list_events(
                aggregate_type="prompt_version", event_types={"prompt.version.deleted"}
            )
        }

    def _base_version(self, name: str, version: int) -> PromptVersionRecord:
        name = validate_name(name)
        row = self.repository.get_version(name, version)
        if row is None or f"{name}/{version}" in self._deleted_versions():
            raise NotFoundError(f"Prompt version not found: {name}/{version}")
        return row

    def _alias_state(self) -> dict[tuple[str, str], dict[str, Any]]:
        aliases: dict[tuple[str, str], dict[str, Any]] = {}
        for event in self.repository.list_events(aggregate_type="prompt_alias"):
            payload = self._payload(event)
            name, alias = event.aggregate_id.rsplit("@", 1)
            key = (name, alias)
            if event.event_type == "prompt.alias.set":
                aliases[key] = {
                    "version": int(payload["after"]["version"]),
                    "actor": event.actor,
                    "updated_at": event.occurred_at,
                }
            elif event.event_type == "prompt.alias.deleted":
                aliases.pop(key, None)
        deleted = self._deleted_versions()
        return {
            key: value
            for key, value in aliases.items()
            if f"{key[0]}/{value['version']}" not in deleted
        }

    def _prompt_tags(self, name: str) -> dict[str, str]:
        tags: dict[str, str] = {}
        for event in self.repository.list_events(aggregate_type="prompt", aggregate_id=name):
            payload = self._payload(event)
            if event.event_type == "prompt.tag.set":
                tags[payload["key"]] = payload["after"]
            elif event.event_type == "prompt.tag.deleted":
                tags.pop(payload["key"], None)
        return tags

    def _version_overlay(self, name: str, version: int) -> dict[str, Any]:
        tags: dict[str, str] = {}
        model_config_marker: Any = ...
        aggregate_id = f"{name}/{version}"
        for event in self.repository.list_events(
            aggregate_type="prompt_version", aggregate_id=aggregate_id
        ):
            payload = self._payload(event)
            if event.event_type == "prompt.version_tag.set":
                tags[payload["key"]] = payload["after"]
            elif event.event_type == "prompt.version_tag.deleted":
                tags.pop(payload["key"], None)
            elif event.event_type == "prompt.model_config.set":
                model_config_marker = payload["after"]
            elif event.event_type == "prompt.model_config.deleted":
                model_config_marker = None
        return {"tags": tags, "model_config": model_config_marker}

    def register_prompt(self, request: PromptVersionCreate, principal: Principal) -> dict[str, Any]:
        principal.require("editor")
        row = self.repository.create_version(
            prompt_name=request.name,
            template_json=_json(request.template),
            commit_message=request.commit_message,
            tags_json=_json(request.tags),
            response_format_json=(
                None if request.response_format is None else _json(request.response_format)
            ),
            model_config_json=(
                None if request.model_config_data is None else _json(request.model_config_data)
            ),
            content_hash=_hash_template(request.template),
            created_by=principal.subject,
        )
        self._audit(
            "prompt.version.created",
            principal,
            "prompt_version",
            f"{request.name}/{row.version}",
            after={"version": row.version, "content_hash": row.content_hash},
            reason=request.commit_message,
        )
        return self.version_dict(row)

    def resolve(self, reference: PromptReference) -> dict[str, Any]:
        version = reference.version
        if reference.alias:
            if reference.alias == "latest":
                versions = self.list_versions(reference.name)
                version = versions[0]["version"] if versions else None
            else:
                alias = self._alias_state().get((reference.name, reference.alias))
                version = None if alias is None else alias["version"]
        if version is None:
            raise NotFoundError(f"Prompt reference not found: {reference}")
        return self.version_dict(self._base_version(reference.name, int(version)))

    def version_dict(self, row: PromptVersionRecord) -> dict[str, Any]:
        overlay = self._version_overlay(row.prompt_name, row.version)
        tags = _loads(row.tags_json, {})
        tags.update(overlay["tags"])
        model_config = _loads(row.model_config_json)
        if overlay["model_config"] is not ...:
            model_config = overlay["model_config"]
        aliases = sorted(
            alias
            for (name, alias), state in self._alias_state().items()
            if name == row.prompt_name and state["version"] == row.version
        )
        return {
            "name": row.prompt_name,
            "version": row.version,
            "template": _loads(row.template_json),
            "commit_message": row.commit_message,
            "tags": tags,
            "aliases": aliases,
            "creation_timestamp": _millis(row.created_at),
            "last_updated_timestamp": _millis(row.created_at),
            "user_id": row.created_by,
            "response_format": _loads(row.response_format_json),
            "model_config": model_config,
            "content_hash": row.content_hash,
        }

    def list_versions(self, name: str) -> list[dict[str, Any]]:
        name = validate_name(name)
        deleted = self._deleted_versions()
        rows = [
            row
            for row in self.repository.list_versions(name)
            if f"{row.prompt_name}/{row.version}" not in deleted
        ]
        return [self.version_dict(row) for row in sorted(rows, key=lambda row: -row.version)]

    def search_prompts(
        self, filter_string: str | None = None, max_results: int | None = None
    ) -> list[dict[str, Any]]:
        tag_filter = None
        name_filter = None
        if filter_string:
            match = re.fullmatch(
                r"\s*([A-Za-z0-9_.-]+)\s*=\s*['\"]([^'\"]+)['\"]\s*", filter_string
            )
            if not match:
                raise ValueError("Supported filters use field='value' syntax")
            field, value = match.groups()
            if field == "name":
                name_filter = value
            else:
                tag_filter = (field.removeprefix("tags."), value)

        by_name: dict[str, list[PromptVersionRecord]] = {}
        deleted = self._deleted_versions()
        for row in self.repository.list_versions():
            if f"{row.prompt_name}/{row.version}" not in deleted:
                by_name.setdefault(row.prompt_name, []).append(row)
        aliases = self._alias_state()
        results = []
        for name in sorted(by_name):
            if name_filter and name != name_filter:
                continue
            versions = by_name[name]
            prompt_tags = self._prompt_tags(name)
            if tag_filter:
                key, value = tag_filter
                version_match = any(
                    self.version_dict(row)["tags"].get(key) == value for row in versions
                )
                if prompt_tags.get(key) != value and not version_match:
                    continue
            results.append(
                {
                    "name": name,
                    "description": None,
                    "tags": prompt_tags,
                    "creation_timestamp": min(_millis(row.created_at) for row in versions),
                    "latest_version": max(row.version for row in versions),
                    "aliases": {
                        alias: state["version"]
                        for (prompt_name, alias), state in aliases.items()
                        if prompt_name == name
                    },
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
        target = self._base_version(name, version)
        if change_request_id:
            request = self._change_requests().get(change_request_id)
            if request is None or request["status"] != "approved":
                raise ConflictError("change request must be approved before promotion")
            if (request["name"], request["version"], request["alias"]) != (
                name,
                version,
                alias,
            ):
                raise ConflictError("change request target does not match alias mutation")
        existing = self._alias_state().get((name, alias))
        before = None if existing is None else {"version": existing["version"]}
        self._audit(
            "prompt.alias.set",
            principal,
            "prompt_alias",
            f"{name}@{alias}",
            before=before,
            after={"version": version, "content_hash": target.content_hash},
            reason=reason,
            extra={"change_request_id": change_request_id},
        )
        if change_request_id:
            self.repository.append_event(
                event_type="change_request.promoted",
                aggregate_type="change_request",
                aggregate_id=change_request_id,
                actor=principal.subject,
                payload={"status": "promoted"},
                reason=reason,
            )

    def delete_alias(self, name: str, alias: str, principal: Principal) -> None:
        name, alias = validate_name(name), validate_alias(alias)
        minimum_role = "approver" if alias.lower() in _protected_aliases() else "editor"
        principal.require(minimum_role)
        existing = self._alias_state().get((name, alias))
        if existing is None:
            raise NotFoundError(f"Prompt alias not found: {name}@{alias}")
        self._audit(
            "prompt.alias.deleted",
            principal,
            "prompt_alias",
            f"{name}@{alias}",
            before={"version": existing["version"]},
        )

    def set_prompt_tag(self, name: str, key: str, value: str, principal: Principal) -> None:
        principal.require("editor")
        name = validate_name(name)
        if not self.list_versions(name):
            raise NotFoundError(f"Prompt not found: {name}")
        before = self._prompt_tags(name).get(key)
        self._audit(
            "prompt.tag.set",
            principal,
            "prompt",
            name,
            before=before,
            after=value,
            extra={"key": key},
        )

    def get_prompt_tags(self, name: str) -> dict[str, str]:
        name = validate_name(name)
        if not self.list_versions(name):
            raise NotFoundError(f"Prompt not found: {name}")
        return self._prompt_tags(name)

    def delete_prompt_tag(self, name: str, key: str, principal: Principal) -> None:
        principal.require("editor")
        before = self.get_prompt_tags(name).get(key)
        self._audit(
            "prompt.tag.deleted",
            principal,
            "prompt",
            validate_name(name),
            before=before,
            extra={"key": key},
        )

    def set_version_tag(
        self, name: str, version: int, key: str, value: str, principal: Principal
    ) -> None:
        principal.require("editor")
        current = self.version_dict(self._base_version(name, version))["tags"].get(key)
        self._audit(
            "prompt.version_tag.set",
            principal,
            "prompt_version",
            f"{name}/{version}",
            before=current,
            after=value,
            extra={"key": key},
        )

    def delete_version_tag(self, name: str, version: int, key: str, principal: Principal) -> None:
        principal.require("editor")
        current = self.version_dict(self._base_version(name, version))["tags"].get(key)
        self._audit(
            "prompt.version_tag.deleted",
            principal,
            "prompt_version",
            f"{name}/{version}",
            before=current,
            extra={"key": key},
        )

    def set_model_config(
        self, name: str, version: int, model_config: dict[str, Any], principal: Principal
    ) -> None:
        principal.require("editor")
        current = self.version_dict(self._base_version(name, version))["model_config"]
        self._audit(
            "prompt.model_config.set",
            principal,
            "prompt_version",
            f"{name}/{version}",
            before=current,
            after=model_config,
        )

    def delete_model_config(self, name: str, version: int, principal: Principal) -> None:
        principal.require("editor")
        current = self.version_dict(self._base_version(name, version))["model_config"]
        self._audit(
            "prompt.model_config.deleted",
            principal,
            "prompt_version",
            f"{name}/{version}",
            before=current,
        )

    def delete_version(self, name: str, version: int, principal: Principal) -> None:
        principal.require("admin")
        row = self._base_version(name, version)
        self._audit(
            "prompt.version.deleted",
            principal,
            "prompt_version",
            f"{name}/{version}",
            before={"content_hash": row.content_hash},
        )

    def _change_requests(self) -> dict[str, dict[str, Any]]:
        requests: dict[str, dict[str, Any]] = {}
        for event in self.repository.list_events(aggregate_type="change_request"):
            payload = self._payload(event)
            if event.event_type == "change_request.created":
                requests[event.aggregate_id] = {
                    "id": event.aggregate_id,
                    "name": payload["name"],
                    "version": int(payload["version"]),
                    "alias": payload["alias"],
                    "status": "pending",
                    "requested_by": event.actor,
                    "decided_by": None,
                    "reason": event.reason,
                    "evidence": payload.get("evidence", {}),
                    "created_at": event.occurred_at,
                    "decided_at": None,
                }
            elif event.aggregate_id in requests and event.event_type.startswith("change_request."):
                status = event.event_type.removeprefix("change_request.")
                request = requests[event.aggregate_id]
                request["status"] = status
                request["decided_by"] = event.actor
                request["decided_at"] = event.occurred_at
                if event.reason:
                    request["reason"] = event.reason
        return requests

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
        name, alias = validate_name(name), validate_alias(alias)
        self._base_version(name, version)
        request_id = str(uuid.uuid4())
        self.repository.append_event(
            event_type="change_request.created",
            aggregate_type="change_request",
            aggregate_id=request_id,
            actor=principal.subject,
            payload={"name": name, "version": version, "alias": alias, "evidence": evidence},
            reason=reason,
        )
        return self._change_requests()[request_id]

    def decide_change_request(
        self, request_id: str, decision: str, reason: str | None, principal: Principal
    ) -> dict[str, Any]:
        principal.require("approver")
        request = self._change_requests().get(request_id)
        if request is None:
            raise NotFoundError(f"Change request not found: {request_id}")
        if request["status"] != "pending":
            raise ConflictError(f"Change request is already {request['status']}")
        same_actor = request["requested_by"].lower() == principal.subject.lower()
        if same_actor and principal.role != "admin":
            raise ConflictError("Separation of duties prevents self-approval")
        if decision not in {"approved", "rejected"}:
            raise ValueError("decision must be approved or rejected")
        self.repository.append_event(
            event_type=f"change_request.{decision}",
            aggregate_type="change_request",
            aggregate_id=request_id,
            actor=principal.subject,
            payload={"status": decision},
            reason=reason,
        )
        return self._change_requests()[request_id]

    def list_change_requests(self) -> list[dict[str, Any]]:
        return sorted(
            self._change_requests().values(),
            key=lambda request: request["created_at"],
            reverse=True,
        )

    def audit_events(self, limit: int = 200) -> list[dict[str, Any]]:
        events = self.repository.list_events()
        return [
            {
                "id": event.event_id,
                "event_type": event.event_type,
                "actor": event.actor,
                "resource_type": event.aggregate_type,
                "resource_id": event.aggregate_id,
                "before": self._payload(event).get("before"),
                "after": self._payload(event).get("after"),
                "reason": event.reason,
                "created_at": event.occurred_at,
                "exported_at": event.occurred_at,
            }
            for event in reversed(events[-limit:])
        ]

    def role_for(self, subject: str) -> str | None:
        normalized = subject.strip().lower()
        role = None
        for event in self.repository.list_events(
            aggregate_type="role_assignment", aggregate_id=normalized
        ):
            if event.event_type == "role.assigned":
                role = self._payload(event)["after"]["role"]
        return role

    def set_role(self, subject: str, role: str, principal: Principal) -> dict[str, Any]:
        principal.require("admin")
        normalized = subject.strip().lower()
        if role not in {"viewer", "editor", "approver", "admin"}:
            raise ValueError("role must be viewer, editor, approver, or admin")
        before = self.role_for(normalized)
        event = self._audit(
            "role.assigned",
            principal,
            "role_assignment",
            normalized,
            before=None if before is None else {"role": before},
            after={"role": role},
        )
        return {
            "subject": normalized,
            "role": role,
            "assigned_by": principal.subject,
            "assigned_at": event.occurred_at,
        }

    def list_roles(self, principal: Principal) -> list[dict[str, Any]]:
        principal.require("admin")
        roles: dict[str, dict[str, Any]] = {}
        for event in self.repository.list_events(aggregate_type="role_assignment"):
            if event.event_type == "role.assigned":
                roles[event.aggregate_id] = {
                    "subject": event.aggregate_id,
                    "role": self._payload(event)["after"]["role"],
                    "assigned_by": event.actor,
                    "assigned_at": event.occurred_at,
                }
        return [roles[subject] for subject in sorted(roles)]
