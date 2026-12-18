from __future__ import annotations

from types import SimpleNamespace

from databricks_prompt_management.repository import UnityCatalogRepository


class FakeApiClient:
    def __init__(self):
        self.calls = []

    def do(self, method, path, *, body=None):
        self.calls.append((method, path, body))
        if method == "POST":
            return {
                "statement_id": "statement-1",
                "status": {"state": "PENDING"},
            }
        return {
            "statement_id": "statement-1",
            "status": {"state": "SUCCEEDED"},
            "manifest": {
                "schema": {
                    "columns": [
                        {"name": "prompt_name"},
                        {"name": "version"},
                    ]
                }
            },
            "result": {"data_array": [["rag-answer", "3"]]},
        }


def test_uc_statement_execution_polls_and_maps_named_parameters(monkeypatch):
    api_client = FakeApiClient()
    repository = UnityCatalogRepository.__new__(UnityCatalogRepository)
    repository.workspace = SimpleNamespace(api_client=api_client)
    repository.warehouse_id = "warehouse-1"
    monkeypatch.setattr("databricks_prompt_management.repository.time.sleep", lambda _: None)

    parameters = repository._params({"prompt_name": "rag-answer", "version": 3})
    rows = repository._statement(
        "SELECT prompt_name, version FROM prompts WHERE prompt_name = :prompt_name",
        parameters,
    )

    assert rows == [{"prompt_name": "rag-answer", "version": "3"}]
    assert api_client.calls == [
        (
            "POST",
            "/api/2.0/sql/statements",
            {
                "warehouse_id": "warehouse-1",
                "statement": (
                    "SELECT prompt_name, version FROM prompts "
                    "WHERE prompt_name = :prompt_name"
                ),
                "wait_timeout": "50s",
                "on_wait_timeout": "CONTINUE",
                "parameters": [
                    {"name": "prompt_name", "value": "rag-answer", "type": "STRING"},
                    {"name": "version", "value": "3", "type": "BIGINT"},
                ],
            },
        ),
        ("GET", "/api/2.0/sql/statements/statement-1", None),
    ]
