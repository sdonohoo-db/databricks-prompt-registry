from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from databricks_prompt_management.auth import Principal, resolve_principal
from databricks_prompt_management.database import get_session_factory, initialize_database
from databricks_prompt_management.schemas import (
    AliasMutation,
    ChangeRequestCreate,
    ChangeRequestDecision,
    ChangeRequestRead,
    ModelConfigMutation,
    PromptRead,
    PromptVersionCreate,
    PromptVersionRead,
    RoleAssignmentMutation,
    RoleAssignmentRead,
    TagMutation,
)
from databricks_prompt_management.service import (
    ConflictError,
    NotFoundError,
    RegistryService,
)
from databricks_prompt_management.uri import PromptReference


def get_session() -> Iterator[Session]:
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


SessionDep = Annotated[Session, Depends(get_session)]
PrincipalDep = Annotated[Principal, Depends(resolve_principal)]


def _service(session: Session) -> RegistryService:
    return RegistryService(session)


def _translate(error: Exception) -> HTTPException:
    if isinstance(error, NotFoundError):
        return HTTPException(404, str(error))
    if isinstance(error, PermissionError):
        return HTTPException(403, str(error))
    if isinstance(error, ConflictError):
        return HTTPException(409, str(error))
    if isinstance(error, ValueError):
        return HTTPException(400, str(error))
    raise error


def create_app(*, initialize: bool = True) -> FastAPI:
    if initialize:
        initialize_database()
    app = FastAPI(
        title="Databricks Prompt Management",
        version="0.1.0",
        description="Governed prompt management with an MLflow-compatible client contract.",
    )

    static_dir = Path(__file__).with_name("static")
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/v1/whoami")
    def whoami(principal: PrincipalDep):
        return {"subject": principal.subject, "role": principal.role}

    @app.post("/api/v1/prompt-versions", response_model=PromptVersionRead, status_code=201)
    def register_prompt(request: PromptVersionCreate, session: SessionDep, principal: PrincipalDep):
        try:
            return _service(session).register_prompt(request, principal)
        except Exception as error:
            raise _translate(error) from error

    @app.get("/api/v1/prompt-versions/resolve", response_model=PromptVersionRead)
    def resolve_prompt(
        session: SessionDep,
        name: str,
        version: int | None = None,
        alias: str | None = None,
    ):
        try:
            return _service(session).resolve(PromptReference(name, version=version, alias=alias))
        except Exception as error:
            raise _translate(error) from error

    @app.get("/api/v1/prompt-versions", response_model=list[PromptVersionRead])
    def list_prompt_versions(session: SessionDep, name: str):
        try:
            return _service(session).list_versions(name)
        except Exception as error:
            raise _translate(error) from error

    @app.delete("/api/v1/prompt-versions", status_code=204)
    def delete_prompt_version(
        session: SessionDep, principal: PrincipalDep, name: str, version: int
    ):
        try:
            _service(session).delete_version(name, version, principal)
        except Exception as error:
            raise _translate(error) from error

    @app.get("/api/v1/prompts", response_model=list[PromptRead])
    def search_prompts(
        session: SessionDep,
        filter_string: str | None = None,
        max_results: int | None = Query(default=None, ge=1, le=1000),
    ):
        try:
            return _service(session).search_prompts(filter_string, max_results)
        except Exception as error:
            raise _translate(error) from error

    @app.put("/api/v1/aliases", status_code=204)
    def set_alias(request: AliasMutation, session: SessionDep, principal: PrincipalDep):
        try:
            _service(session).set_alias(
                request.name,
                request.alias,
                request.version,
                principal,
                reason=request.reason,
                change_request_id=request.change_request_id,
            )
        except Exception as error:
            raise _translate(error) from error

    @app.delete("/api/v1/aliases", status_code=204)
    def delete_alias(session: SessionDep, principal: PrincipalDep, name: str, alias: str):
        try:
            _service(session).delete_alias(name, alias, principal)
        except Exception as error:
            raise _translate(error) from error

    @app.put("/api/v1/prompts/{name:path}/tags", status_code=204)
    def set_prompt_tag(
        name: str, request: TagMutation, session: SessionDep, principal: PrincipalDep
    ):
        try:
            _service(session).set_prompt_tag(name, request.key, request.value, principal)
        except Exception as error:
            raise _translate(error) from error

    @app.get("/api/v1/prompts/{name:path}/tags")
    def get_prompt_tags(name: str, session: SessionDep):
        try:
            return _service(session).get_prompt_tags(name)
        except Exception as error:
            raise _translate(error) from error

    @app.delete("/api/v1/prompts/{name:path}/tags/{key}", status_code=204)
    def delete_prompt_tag(name: str, key: str, session: SessionDep, principal: PrincipalDep):
        try:
            _service(session).delete_prompt_tag(name, key, principal)
        except Exception as error:
            raise _translate(error) from error

    @app.put("/api/v1/prompt-version-tags", status_code=204)
    def set_version_tag(
        request: TagMutation,
        session: SessionDep,
        principal: PrincipalDep,
        name: str,
        version: int,
    ):
        try:
            _service(session).set_version_tag(name, version, request.key, request.value, principal)
        except Exception as error:
            raise _translate(error) from error

    @app.delete("/api/v1/prompt-version-tags", status_code=204)
    def delete_version_tag(
        session: SessionDep,
        principal: PrincipalDep,
        name: str,
        version: int,
        key: str,
    ):
        try:
            _service(session).delete_version_tag(name, version, key, principal)
        except Exception as error:
            raise _translate(error) from error

    @app.put("/api/v1/prompt-model-config", status_code=204)
    def set_model_config(
        request: ModelConfigMutation,
        session: SessionDep,
        principal: PrincipalDep,
        name: str,
        version: int,
    ):
        try:
            _service(session).set_model_config(name, version, request.model_config_data, principal)
        except Exception as error:
            raise _translate(error) from error

    @app.delete("/api/v1/prompt-model-config", status_code=204)
    def delete_model_config(session: SessionDep, principal: PrincipalDep, name: str, version: int):
        try:
            _service(session).delete_model_config(name, version, principal)
        except Exception as error:
            raise _translate(error) from error

    @app.post("/api/v1/change-requests", response_model=ChangeRequestRead, status_code=201)
    def create_change_request(
        request: ChangeRequestCreate, session: SessionDep, principal: PrincipalDep
    ):
        try:
            return _service(session).create_change_request(
                request.name,
                request.version,
                request.alias,
                request.reason,
                request.evidence,
                principal,
            )
        except Exception as error:
            raise _translate(error) from error

    @app.get("/api/v1/change-requests", response_model=list[ChangeRequestRead])
    def list_change_requests(session: SessionDep):
        return _service(session).list_change_requests()

    @app.post("/api/v1/change-requests/{request_id}/{decision}", response_model=ChangeRequestRead)
    def decide_change_request(
        request_id: str,
        decision: str,
        request: ChangeRequestDecision,
        session: SessionDep,
        principal: PrincipalDep,
    ):
        try:
            return _service(session).decide_change_request(
                request_id, decision, request.reason, principal
            )
        except Exception as error:
            raise _translate(error) from error

    @app.get("/api/v1/audit-events")
    def audit_events(session: SessionDep, limit: int = Query(default=200, ge=1, le=1000)):
        return _service(session).audit_events(limit)

    @app.get("/api/v1/admin/roles", response_model=list[RoleAssignmentRead])
    def list_roles(session: SessionDep, principal: PrincipalDep):
        try:
            return _service(session).list_roles(principal)
        except Exception as error:
            raise _translate(error) from error

    @app.put("/api/v1/admin/roles", response_model=RoleAssignmentRead)
    def set_role(request: RoleAssignmentMutation, session: SessionDep, principal: PrincipalDep):
        try:
            return _service(session).set_role(request.subject, request.role, principal)
        except Exception as error:
            raise _translate(error) from error

    @app.get("/", response_class=HTMLResponse)
    def index(_request: Request):
        return (static_dir / "index.html").read_text()

    return app
