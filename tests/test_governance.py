from __future__ import annotations

import pytest

from databricks_prompt_management.client import PromptManagementError
from tests.conftest import client_for


def test_governed_promotion_with_separation_of_duties(app):
    author = client_for(app, "author@example.com", "editor")
    approver = client_for(app, "approver@example.com", "approver")
    prompt = author.register_prompt("governed", "Answer {{question}}")
    request = author.create_change_request(
        "governed",
        prompt.version,
        reason="Evaluation passed",
        evidence={"mlflow_run_id": "run-123", "quality": 0.94},
    )

    with pytest.raises(PromptManagementError, match="403"):
        author.set_prompt_alias("governed", "production", prompt.version)

    approved = approver.decide_change_request(
        request["id"], "approved", reason="Metrics and samples reviewed"
    )
    approver.promote_change_request(approved)
    assert (
        author.load_prompt("prompts:/governed@production", cache_ttl_seconds=0).version
        == prompt.version
    )


def test_non_admin_cannot_self_approve(app):
    approver = client_for(app, "same@example.com", "approver")
    prompt = approver.register_prompt("self-review", "Hello")
    request = approver.create_change_request("self-review", prompt.version)
    with pytest.raises(PromptManagementError, match="Separation of duties"):
        approver.decide_change_request(request["id"], "approved")


def test_audit_captures_actor_and_alias_change(app):
    admin = client_for(app, "admin@example.com", "admin")
    prompt = admin.register_prompt("audited", "Hello", commit_message="Initial")
    admin.set_prompt_alias("audited", "production", prompt.version)
    events = admin._request("GET", "/api/v1/audit-events")
    assert events[0]["event_type"] == "prompt.alias.set"
    assert events[0]["actor"] == "admin@example.com"
    assert events[0]["after"]["content_hash"]


def test_deployed_first_user_bootstrap_and_role_assignment(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from databricks_prompt_management.api import create_app
    from databricks_prompt_management.repository import reset_repository_cache

    monkeypatch.setenv("DPM_DATABASE_URL", f"sqlite:///{tmp_path / 'deployed.db'}")
    monkeypatch.setenv("DATABRICKS_APP_NAME", "prompt-management")
    monkeypatch.delenv("DPM_ADMINS", raising=False)
    reset_repository_cache()
    deployed = create_app()

    first = TestClient(deployed, headers={"x-forwarded-email": "installer@example.com"})
    assert first.get("/api/v1/whoami").json()["role"] == "admin"
    assigned = first.put(
        "/api/v1/admin/roles",
        json={"subject": "author@example.com", "role": "editor"},
    )
    assert assigned.status_code == 200

    author = TestClient(deployed, headers={"x-forwarded-email": "author@example.com"})
    assert author.get("/api/v1/whoami").json()["role"] == "editor"
    stranger = TestClient(deployed, headers={"x-forwarded-email": "stranger@example.com"})
    assert stranger.get("/api/v1/whoami").json()["role"] == "viewer"
    reset_repository_cache()
