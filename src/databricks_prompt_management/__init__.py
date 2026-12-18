"""MLflow-shaped client API for governed prompt registries."""

import os
from typing import Any

from databricks_prompt_management.backends import NativeMlflowPromptClient
from databricks_prompt_management.client import PromptManagementClient
from databricks_prompt_management.mlflow_compat import (
    disable_mlflow_compat,
    enable_mlflow_compat,
)

_default_client: Any | None = None


def get_client():
    global _default_client
    if _default_client is None:
        backend = os.getenv("DATABRICKS_PROMPT_BACKEND", "uc-app")
        if backend == "uc-app":
            _default_client = PromptManagementClient.from_environment()
        elif backend == "mlflow":
            _default_client = NativeMlflowPromptClient.from_environment()
        else:
            raise ValueError(f"Unsupported DATABRICKS_PROMPT_BACKEND: {backend}")
    return _default_client


def configure(
    *,
    backend: str = "uc-app",
    base_url: str | None = None,
    token: str | None = None,
):
    """Configure the process-wide client used by fluent functions."""
    global _default_client
    if backend == "uc-app":
        if not base_url:
            raise ValueError("base_url is required for the uc-app backend")
        _default_client = PromptManagementClient(base_url=base_url, token=token)
    elif backend == "mlflow":
        _default_client = NativeMlflowPromptClient()
    else:
        raise ValueError(f"Unsupported prompt backend: {backend}")
    return _default_client


def register_prompt(*args, **kwargs):
    return get_client().register_prompt(*args, **kwargs)


def load_prompt(*args, **kwargs):
    return get_client().load_prompt(*args, **kwargs)


def search_prompts(*args, **kwargs):
    return get_client().search_prompts(*args, **kwargs)


def set_prompt_alias(*args, **kwargs):
    return get_client().set_prompt_alias(*args, **kwargs)


def delete_prompt_alias(*args, **kwargs):
    return get_client().delete_prompt_alias(*args, **kwargs)


def set_prompt_tag(*args, **kwargs):
    return get_client().set_prompt_tag(*args, **kwargs)


def get_prompt_tags(*args, **kwargs):
    return get_client().get_prompt_tags(*args, **kwargs)


def delete_prompt_tag(*args, **kwargs):
    return get_client().delete_prompt_tag(*args, **kwargs)


def set_prompt_version_tag(*args, **kwargs):
    return get_client().set_prompt_version_tag(*args, **kwargs)


def delete_prompt_version_tag(*args, **kwargs):
    return get_client().delete_prompt_version_tag(*args, **kwargs)


def set_prompt_model_config(*args, **kwargs):
    return get_client().set_prompt_model_config(*args, **kwargs)


def delete_prompt_model_config(*args, **kwargs):
    return get_client().delete_prompt_model_config(*args, **kwargs)


__all__ = [
    "PromptManagementClient",
    "NativeMlflowPromptClient",
    "configure",
    "delete_prompt_alias",
    "delete_prompt_model_config",
    "delete_prompt_tag",
    "delete_prompt_version_tag",
    "disable_mlflow_compat",
    "enable_mlflow_compat",
    "get_client",
    "get_prompt_tags",
    "load_prompt",
    "register_prompt",
    "search_prompts",
    "set_prompt_alias",
    "set_prompt_model_config",
    "set_prompt_tag",
    "set_prompt_version_tag",
]
