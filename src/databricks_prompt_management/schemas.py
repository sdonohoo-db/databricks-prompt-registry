from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from databricks_prompt_management.uri import validate_alias, validate_name


class PromptVersionCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str
    template: str | list[dict[str, Any]]
    commit_message: str | None = None
    tags: dict[str, str] = Field(default_factory=dict)
    response_format: dict[str, Any] | None = None
    model_config_data: Annotated[dict[str, Any] | None, Field(alias="model_config")] = None

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        return validate_name(value)

    @field_validator("template")
    @classmethod
    def valid_template(cls, value):
        if isinstance(value, str):
            if not value:
                raise ValueError("template cannot be empty")
            return value
        if not value:
            raise ValueError("chat template cannot be empty")
        for message in value:
            if not isinstance(message, dict) or "role" not in message or "content" not in message:
                raise ValueError("each chat message must contain role and content")
        return value


class PromptVersionRead(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str
    version: int
    template: str | list[dict[str, Any]]
    commit_message: str | None
    tags: dict[str, str]
    aliases: list[str]
    creation_timestamp: int
    last_updated_timestamp: int
    user_id: str | None
    response_format: dict[str, Any] | None
    model_config_data: Annotated[dict[str, Any] | None, Field(alias="model_config")]
    content_hash: str


class PromptRead(BaseModel):
    name: str
    description: str | None
    tags: dict[str, str]
    creation_timestamp: int
    latest_version: int
    aliases: dict[str, int]


class AliasMutation(BaseModel):
    name: str
    alias: str
    version: int
    reason: str | None = None
    change_request_id: str | None = None

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        return validate_name(value)

    @field_validator("alias")
    @classmethod
    def valid_alias(cls, value: str) -> str:
        return validate_alias(value)


class TagMutation(BaseModel):
    key: str = Field(min_length=1, max_length=250)
    value: str = Field(max_length=5000)


class ModelConfigMutation(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    model_config_data: Annotated[dict[str, Any], Field(alias="model_config")]


class ChangeRequestCreate(BaseModel):
    name: str
    version: int
    alias: str = "production"
    reason: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        return validate_name(value)

    @field_validator("alias")
    @classmethod
    def valid_alias(cls, value: str) -> str:
        return validate_alias(value)


class ChangeRequestDecision(BaseModel):
    reason: str | None = None


class ChangeRequestRead(BaseModel):
    id: str
    name: str
    version: int
    alias: str
    status: str
    requested_by: str
    decided_by: str | None
    reason: str | None
    evidence: dict[str, Any]
    created_at: str
    decided_at: str | None


class RoleAssignmentMutation(BaseModel):
    subject: str = Field(min_length=3, max_length=255)
    role: str

    @field_validator("role")
    @classmethod
    def valid_role(cls, value: str) -> str:
        if value not in {"viewer", "editor", "approver", "admin"}:
            raise ValueError("role must be viewer, editor, approver, or admin")
        return value


class RoleAssignmentRead(BaseModel):
    subject: str
    role: str
    assigned_by: str
    assigned_at: str
