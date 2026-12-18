from __future__ import annotations

import json
import math
import os
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx
from mlflow.entities.model_registry import Prompt, PromptModelConfig, PromptVersion
from pydantic import BaseModel

from databricks_prompt_management.uri import PromptReference, parse_prompt_reference


@dataclass
class _CacheEntry:
    value: PromptVersion
    stored_at: float


class PromptManagementError(RuntimeError):
    pass


class PromptManagementClient:
    """Client with an MLflow-shaped prompt API and MLflow-compatible return objects."""

    backend_name = "uc-app"

    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        *,
        http_client: httpx.Client | Any | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._http = http_client or httpx.Client(
            base_url=self.base_url, headers=headers, timeout=30.0
        )
        self._cache: dict[str, _CacheEntry] = {}
        self._cache_lock = threading.RLock()

    @classmethod
    def from_environment(cls) -> PromptManagementClient:
        base_url = os.getenv("DATABRICKS_PROMPT_MANAGEMENT_URL")
        if not base_url:
            raise RuntimeError(
                "Set DATABRICKS_PROMPT_MANAGEMENT_URL or call "
                "databricks_prompt_management.configure(base_url=...)."
            )
        token = os.getenv("DATABRICKS_TOKEN") or os.getenv("DATABRICKS_PROMPT_MANAGEMENT_TOKEN")
        return cls(base_url, token)

    def close(self) -> None:
        close = getattr(self._http, "close", None)
        if close:
            close()

    def _request(self, method: str, path: str, **kwargs):
        response = self._http.request(method, path, **kwargs)
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except Exception:
                detail = response.text
            raise PromptManagementError(f"{response.status_code}: {detail}")
        if response.status_code == 204:
            return None
        return response.json()

    @staticmethod
    def _response_schema(response_format: Any) -> dict[str, Any] | None:
        if response_format is None:
            return None
        if isinstance(response_format, type) and issubclass(response_format, BaseModel):
            return response_format.model_json_schema()
        if isinstance(response_format, dict):
            return response_format
        raise TypeError("response_format must be a Pydantic model class or dictionary")

    @staticmethod
    def _model_config_dict(model_config: Any) -> dict[str, Any] | None:
        if model_config is None:
            return None
        if isinstance(model_config, PromptModelConfig):
            return model_config.to_dict()
        if isinstance(model_config, dict):
            return PromptModelConfig.from_dict(model_config).to_dict()
        raise TypeError("model_config must be PromptModelConfig or dictionary")

    @staticmethod
    def _version(payload: dict[str, Any]) -> PromptVersion:
        entity = PromptVersion(
            name=payload["name"],
            version=int(payload["version"]),
            template=payload["template"],
            commit_message=payload.get("commit_message"),
            creation_timestamp=payload.get("creation_timestamp"),
            tags=payload.get("tags") or {},
            aliases=payload.get("aliases") or [],
            last_updated_timestamp=payload.get("last_updated_timestamp"),
            user_id=payload.get("user_id"),
            response_format=payload.get("response_format"),
            model_config=payload.get("model_config"),
        )
        # Preserve the governed content identity without changing MLflow's public constructor.
        entity._dpm_content_hash = payload.get("content_hash")
        entity._dpm_registry_backend = "uc-app"
        return entity

    def register_prompt(
        self,
        name: str,
        template: str | list[dict[str, Any]],
        commit_message: str | None = None,
        tags: dict[str, str] | None = None,
        response_format: type[BaseModel] | dict[str, Any] | None = None,
        model_config: PromptModelConfig | dict[str, Any] | None = None,
    ) -> PromptVersion:
        payload = self._request(
            "POST",
            "/api/v1/prompt-versions",
            json={
                "name": name,
                "template": template,
                "commit_message": commit_message,
                "tags": tags or {},
                "response_format": self._response_schema(response_format),
                "model_config": self._model_config_dict(model_config),
            },
        )
        self._invalidate(name)
        return self._version(payload)

    def load_prompt(
        self,
        name_or_uri: str,
        version: str | int | None = None,
        allow_missing: bool = False,
        link_to_model: bool = True,
        model_id: str | None = None,
        cache_ttl_seconds: float | None = None,
    ) -> PromptVersion | None:
        # Registry transport is separate; trace linking is handled by attach_to_span.
        del link_to_model, model_id
        reference = parse_prompt_reference(name_or_uri, version)
        cache_key = self._cache_key(reference)
        ttl = self._cache_ttl(reference, cache_ttl_seconds)
        if ttl != 0:
            with self._cache_lock:
                entry = self._cache.get(cache_key)
                if entry and (math.isinf(ttl) or time.monotonic() - entry.stored_at < ttl):
                    self._link_to_active_trace(entry.value)
                    return entry.value

        params = {"name": reference.name}
        if reference.version is not None:
            params["version"] = str(reference.version)
        if reference.alias is not None:
            params["alias"] = reference.alias
        try:
            payload = self._request("GET", "/api/v1/prompt-versions/resolve", params=params)
        except PromptManagementError as error:
            if allow_missing and str(error).startswith("404:"):
                return None
            raise
        result = self._version(payload)
        self._link_to_active_trace(result)
        if ttl != 0:
            with self._cache_lock:
                self._cache[cache_key] = _CacheEntry(result, time.monotonic())
        return result

    @staticmethod
    def _link_to_active_trace(prompt: PromptVersion) -> None:
        """Use MLflow's trace-local prompt representation without changing its registry URI."""
        try:
            from mlflow.tracing.constant import SpanAttributeKey
            from mlflow.tracing.fluent import get_active_trace_id, get_current_active_span
            from mlflow.tracing.trace_manager import InMemoryTraceManager
            from mlflow.tracing.utils.prompt import update_linked_prompts_tag

            if trace_id := get_active_trace_id():
                InMemoryTraceManager.get_instance().register_prompt(
                    trace_id=trace_id, prompt=prompt
                )
            if span := get_current_active_span():
                current = span.attributes.get(SpanAttributeKey.LINKED_PROMPTS)
                span.set_attribute(
                    SpanAttributeKey.LINKED_PROMPTS,
                    update_linked_prompts_tag(current, [prompt]),
                )
        except Exception:
            # Prompt resolution is critical; optional observability linking must not break it.
            return

    @staticmethod
    def _cache_key(reference: PromptReference) -> str:
        if reference.version is not None:
            return f"{reference.name}/{reference.version}"
        return f"{reference.name}@{reference.alias}"

    @staticmethod
    def _cache_ttl(reference: PromptReference, explicit: float | None) -> float:
        if explicit is not None:
            return explicit
        if reference.alias is not None:
            return float(os.getenv("MLFLOW_ALIAS_PROMPT_CACHE_TTL_SECONDS", "60"))
        value = os.getenv("MLFLOW_VERSION_PROMPT_CACHE_TTL_SECONDS")
        return float(value) if value is not None else math.inf

    def _invalidate(self, name: str) -> None:
        with self._cache_lock:
            for key in list(self._cache):
                if key.startswith(f"{name}/") or key.startswith(f"{name}@"):
                    self._cache.pop(key, None)

    def search_prompts(
        self,
        filter_string: str | None = None,
        max_results: int | None = None,
        order_by: list[str] | None = None,
    ) -> list[Prompt]:
        del order_by
        params = {}
        if filter_string:
            params["filter_string"] = filter_string
        if max_results:
            params["max_results"] = max_results
        payload = self._request("GET", "/api/v1/prompts", params=params)
        return [
            Prompt(
                name=item["name"],
                description=item.get("description"),
                creation_timestamp=item.get("creation_timestamp"),
                tags=item.get("tags") or {},
            )
            for item in payload
        ]

    def list_prompt_versions(self, name: str) -> list[PromptVersion]:
        payload = self._request("GET", "/api/v1/prompt-versions", params={"name": name})
        return [self._version(item) for item in payload]

    def set_prompt_alias(self, name: str, alias: str, version: int) -> None:
        self._request(
            "PUT",
            "/api/v1/aliases",
            json={"name": name, "alias": alias, "version": version},
        )
        self._invalidate(name)

    def delete_prompt_alias(self, name: str, alias: str) -> None:
        self._request("DELETE", "/api/v1/aliases", params={"name": name, "alias": alias})
        self._invalidate(name)

    def set_prompt_tag(self, name: str, key: str, value: str) -> None:
        self._request("PUT", f"/api/v1/prompts/{name}/tags", json={"key": key, "value": value})

    def get_prompt_tags(self, name: str) -> dict[str, str]:
        return self._request("GET", f"/api/v1/prompts/{name}/tags")

    def delete_prompt_tag(self, name: str, key: str) -> None:
        self._request("DELETE", f"/api/v1/prompts/{name}/tags/{key}")

    def set_prompt_version_tag(self, name: str, version: int, key: str, value: str) -> None:
        self._request(
            "PUT",
            "/api/v1/prompt-version-tags",
            params={"name": name, "version": version},
            json={"key": key, "value": value},
        )
        self._invalidate(name)

    def delete_prompt_version_tag(self, name: str, version: int, key: str) -> None:
        self._request(
            "DELETE",
            "/api/v1/prompt-version-tags",
            params={"name": name, "version": version, "key": key},
        )
        self._invalidate(name)

    def set_prompt_model_config(
        self,
        name: str,
        version: int,
        model_config: PromptModelConfig | dict[str, Any],
    ) -> None:
        self._request(
            "PUT",
            "/api/v1/prompt-model-config",
            params={"name": name, "version": version},
            json={"model_config": self._model_config_dict(model_config)},
        )
        self._invalidate(name)

    def delete_prompt_model_config(self, name: str, version: int) -> None:
        self._request(
            "DELETE",
            "/api/v1/prompt-model-config",
            params={"name": name, "version": version},
        )
        self._invalidate(name)

    def delete_prompt_version(self, name: str, version: int) -> None:
        self._request(
            "DELETE", "/api/v1/prompt-versions", params={"name": name, "version": version}
        )
        self._invalidate(name)

    def create_change_request(
        self,
        name: str,
        version: int,
        alias: str = "production",
        *,
        reason: str | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/v1/change-requests",
            json={
                "name": name,
                "version": version,
                "alias": alias,
                "reason": reason,
                "evidence": evidence or {},
            },
        )

    def decide_change_request(
        self, request_id: str, decision: str, *, reason: str | None = None
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/api/v1/change-requests/{request_id}/{decision}",
            json={"reason": reason},
        )

    def promote_change_request(self, request: dict[str, Any]) -> None:
        self._request(
            "PUT",
            "/api/v1/aliases",
            json={
                "name": request["name"],
                "alias": request["alias"],
                "version": request["version"],
                "change_request_id": request["id"],
                "reason": request.get("reason"),
            },
        )
        self._invalidate(request["name"])

    @staticmethod
    def attach_to_span(prompt: PromptVersion, span=None) -> None:
        """Attach resolved prompt identity to an active or supplied MLflow span."""
        if span is None:
            try:
                import mlflow

                span = mlflow.get_current_active_span()
            except Exception:
                span = None
        if span is None:
            return
        attributes = {
            "prompt.name": prompt.name,
            "prompt.version": str(prompt.version),
            "prompt.aliases": json.dumps(prompt.aliases),
            "prompt.uri": prompt.uri,
            "prompt.content_hash": getattr(prompt, "_dpm_content_hash", None),
            "prompt.registry_backend": getattr(prompt, "_dpm_registry_backend", "uc-app"),
        }
        for key, value in attributes.items():
            if value is not None:
                span.set_attribute(key, value)
