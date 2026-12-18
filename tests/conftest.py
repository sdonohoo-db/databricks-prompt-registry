from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from databricks_prompt_management.api import create_app
from databricks_prompt_management.client import PromptManagementClient
from databricks_prompt_management.repository import reset_repository_cache


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("DPM_DATABASE_URL", f"sqlite:///{tmp_path / 'registry.db'}")
    monkeypatch.delenv("DATABRICKS_APP_NAME", raising=False)
    reset_repository_cache()
    application = create_app()
    yield application
    reset_repository_cache()


@pytest.fixture
def api(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client(api):
    return PromptManagementClient("http://testserver", http_client=api)


def client_for(app, actor: str, role: str) -> PromptManagementClient:
    transport = TestClient(
        app,
        headers={
            "x-prompt-management-actor": actor,
            "x-prompt-management-role": role,
        },
    )
    return PromptManagementClient("http://testserver", http_client=transport)
