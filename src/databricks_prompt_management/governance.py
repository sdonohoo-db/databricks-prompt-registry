from __future__ import annotations

from typing import Any


def _client():
    from databricks_prompt_management import get_client

    client = get_client()
    if not hasattr(client, "create_change_request"):
        raise RuntimeError("The selected prompt backend does not provide governance workflows")
    return client


def submit_for_review(
    prompt: str,
    version: int,
    *,
    alias: str = "production",
    reason: str | None = None,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return _client().create_change_request(
        prompt,
        version,
        alias,
        reason=reason,
        evidence=evidence,
    )


def approve(request_id: str, *, reason: str | None = None) -> dict[str, Any]:
    return _client().decide_change_request(request_id, "approved", reason=reason)


def reject(request_id: str, *, reason: str | None = None) -> dict[str, Any]:
    return _client().decide_change_request(request_id, "rejected", reason=reason)


def promote(request: dict[str, Any]) -> None:
    _client().promote_change_request(request)
