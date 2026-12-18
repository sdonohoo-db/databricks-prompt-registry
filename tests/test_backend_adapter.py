from __future__ import annotations

import databricks_prompt_management
from databricks_prompt_management.backends import NativeMlflowPromptClient


def test_native_backend_can_be_selected_without_app_configuration(monkeypatch):
    monkeypatch.setattr(databricks_prompt_management, "_default_client", None)
    client = databricks_prompt_management.configure(backend="mlflow")
    assert isinstance(client, NativeMlflowPromptClient)


def test_uc_backend_requires_app_url():
    try:
        databricks_prompt_management.configure(backend="uc-app")
    except ValueError as error:
        assert "base_url is required" in str(error)
    else:
        raise AssertionError("uc-app backend accepted a missing base_url")
