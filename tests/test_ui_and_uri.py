from __future__ import annotations

import pytest

from databricks_prompt_management.uri import parse_prompt_reference


@pytest.mark.parametrize(
    ("value", "name", "version", "alias"),
    [
        ("prompts:/rag-answer/3", "rag-answer", 3, None),
        ("prompts:/rag-answer@production", "rag-answer", None, "production"),
        ("prompts:/catalog.schema.name@latest", "catalog.schema.name", None, "latest"),
        ("rag-answer", "rag-answer", None, "latest"),
    ],
)
def test_prompt_uri_parsing(value, name, version, alias):
    result = parse_prompt_reference(value)
    assert (result.name, result.version, result.alias) == (name, version, alias)


def test_management_ui_is_served(api):
    response = api.get("/")
    assert response.status_code == 200
    assert "Prompt Management" in response.text
    assert "Promotion reviews" in response.text
    assert api.get("/static/app.js").status_code == 200


def test_openapi_exposes_runtime_and_governance_surfaces(api):
    paths = api.get("/openapi.json").json()["paths"]
    assert "/api/v1/prompt-versions/resolve" in paths
    assert "/api/v1/change-requests" in paths
    assert "/api/v1/audit-events" in paths
