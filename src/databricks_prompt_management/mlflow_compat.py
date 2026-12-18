from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Any

from mlflow.store.entities.paged_list import PagedList

from databricks_prompt_management.client import PromptManagementClient

_LOCK = RLock()
_ACTIVE: CompatibilityHandle | None = None


@dataclass
class CompatibilityHandle:
    client: PromptManagementClient
    originals: list[tuple[Any, str, Any]]

    def disable(self) -> None:
        disable_mlflow_compat(self)

    def __enter__(self) -> CompatibilityHandle:
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self.disable()


def _patch(handle: CompatibilityHandle, target: Any, name: str, replacement: Any) -> None:
    handle.originals.append((target, name, getattr(target, name)))
    setattr(target, name, replacement)


def enable_mlflow_compat(
    client: PromptManagementClient | None = None,
) -> CompatibilityHandle:
    """Route only MLflow prompt-registry APIs to Prompt Management Support."""
    global _ACTIVE
    with _LOCK:
        if _ACTIVE is not None:
            if client is not None and _ACTIVE.client is not client:
                raise RuntimeError("MLflow compatibility is already enabled with another client")
            return _ACTIVE

        import mlflow
        import mlflow.genai.prompts as prompt_module

        registry = client or PromptManagementClient.from_environment()
        handle = CompatibilityHandle(registry, [])
        fluent_names = [
            "register_prompt",
            "load_prompt",
            "search_prompts",
            "set_prompt_alias",
            "delete_prompt_alias",
            "set_prompt_tag",
            "get_prompt_tags",
            "delete_prompt_tag",
            "set_prompt_version_tag",
            "delete_prompt_version_tag",
            "set_prompt_model_config",
            "delete_prompt_model_config",
        ]
        for name in fluent_names:
            replacement = getattr(registry, name)
            _patch(handle, mlflow.genai, name, replacement)
            if hasattr(prompt_module, name):
                _patch(handle, prompt_module, name, replacement)

        client_class = mlflow.MlflowClient

        def search_prompts(
            _self,
            filter_string=None,
            max_results=None,
            order_by=None,
            page_token=None,
        ):
            if page_token:
                return PagedList([], None)
            items = registry.search_prompts(filter_string, max_results, order_by)
            return PagedList(items, None, total_count=len(items))

        client_replacements = {
            "search_prompts": search_prompts,
            "delete_prompt_version": lambda _self, name, version: registry.delete_prompt_version(
                name, int(version)
            ),
            "set_prompt_alias": lambda _self, name, alias, version: registry.set_prompt_alias(
                name, alias, int(version)
            ),
            "delete_prompt_alias": lambda _self, name, alias: registry.delete_prompt_alias(
                name, alias
            ),
            "set_prompt_version_tag": (
                lambda _self, name, version, key, value: registry.set_prompt_version_tag(
                    name, int(version), key, value
                )
            ),
            "delete_prompt_version_tag": (
                lambda _self, name, version, key: registry.delete_prompt_version_tag(
                    name, int(version), key
                )
            ),
        }
        for name, replacement in client_replacements.items():
            if hasattr(client_class, name):
                _patch(handle, client_class, name, replacement)

        _ACTIVE = handle
        return handle


def disable_mlflow_compat(handle: CompatibilityHandle | None = None) -> None:
    global _ACTIVE
    with _LOCK:
        active = handle or _ACTIVE
        if active is None:
            return
        if active is not _ACTIVE:
            raise RuntimeError("Compatibility handle is not active")
        for target, name, original in reversed(active.originals):
            setattr(target, name, original)
        _ACTIVE = None
