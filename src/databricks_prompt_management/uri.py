from __future__ import annotations

import re
from dataclasses import dataclass

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,254}$")
_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


@dataclass(frozen=True)
class PromptReference:
    name: str
    version: int | None = None
    alias: str | None = None

    @property
    def is_alias(self) -> bool:
        return self.alias is not None


def validate_name(name: str) -> str:
    if not _NAME_RE.fullmatch(name):
        raise ValueError(
            "Prompt names must start with an alphanumeric character and contain only "
            "letters, digits, '.', '_', '-', or '/'."
        )
    return name


def validate_alias(alias: str) -> str:
    if not _ALIAS_RE.fullmatch(alias):
        raise ValueError(
            "Aliases must start with an alphanumeric character and contain only letters, "
            "digits, '.', '_', or '-'."
        )
    return alias


def parse_prompt_reference(name_or_uri: str, version: str | int | None = None) -> PromptReference:
    if name_or_uri.startswith("prompts:/"):
        if version is not None:
            raise ValueError("version cannot be supplied when name_or_uri is a prompt URI")
        value = name_or_uri[len("prompts:/") :]
        if "@" in value:
            name, alias = value.rsplit("@", 1)
            return PromptReference(validate_name(name), alias=validate_alias(alias))
        if "/" in value:
            name, possible_version = value.rsplit("/", 1)
            if possible_version.isdigit():
                return PromptReference(validate_name(name), version=int(possible_version))
        return PromptReference(validate_name(value), alias="latest")

    name = validate_name(name_or_uri)
    if version is None:
        return PromptReference(name, alias="latest")
    if isinstance(version, int) or str(version).isdigit():
        return PromptReference(name, version=int(version))
    return PromptReference(name, alias=validate_alias(str(version)))
