from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import uuid
from abc import ABC, abstractmethod
from configparser import ConfigParser
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def utcnow() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None = None) -> str:
    return (value or utcnow()).isoformat()


def _quote_part(value: str) -> str:
    if not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"Invalid Unity Catalog identifier: {value}")
    return f"`{value}`"


def quote_schema(catalog: str, schema: str) -> str:
    return f"{_quote_part(catalog)}.{_quote_part(schema)}"


def quote_full_name(value: str) -> str:
    parts = value.split(".")
    if len(parts) != 3:
        raise ValueError(f"Expected a three-part Unity Catalog table name: {value}")
    return ".".join(_quote_part(part) for part in parts)


@dataclass(frozen=True)
class PromptVersionRecord:
    record_id: str
    prompt_name: str
    version: int
    template_json: str
    commit_message: str | None
    tags_json: str
    response_format_json: str | None
    model_config_json: str | None
    content_hash: str
    created_by: str
    created_at: str


@dataclass(frozen=True)
class GovernanceEvent:
    event_id: str
    event_type: str
    aggregate_type: str
    aggregate_id: str
    actor: str
    payload_json: str
    reason: str | None
    occurred_at: str


class Repository(ABC):
    @abstractmethod
    def initialize(self) -> None: ...

    @abstractmethod
    def create_version(
        self,
        *,
        prompt_name: str,
        template_json: str,
        commit_message: str | None,
        tags_json: str,
        response_format_json: str | None,
        model_config_json: str | None,
        content_hash: str,
        created_by: str,
    ) -> PromptVersionRecord: ...

    @abstractmethod
    def get_version(self, prompt_name: str, version: int) -> PromptVersionRecord | None: ...

    @abstractmethod
    def list_versions(self, prompt_name: str | None = None) -> list[PromptVersionRecord]: ...

    @abstractmethod
    def append_event(
        self,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        actor: str,
        payload: dict[str, Any],
        reason: str | None = None,
    ) -> GovernanceEvent: ...

    @abstractmethod
    def list_events(
        self,
        *,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
        event_types: set[str] | None = None,
        limit: int | None = None,
    ) -> list[GovernanceEvent]: ...


class SQLiteRepository(Repository):
    def __init__(self, path: str):
        self.path = path
        self._write_lock = threading.RLock()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS prompt_versions (
                  record_id TEXT NOT NULL PRIMARY KEY,
                  prompt_name TEXT NOT NULL,
                  version INTEGER NOT NULL,
                  template_json TEXT NOT NULL,
                  commit_message TEXT,
                  tags_json TEXT NOT NULL,
                  response_format_json TEXT,
                  model_config_json TEXT,
                  content_hash TEXT NOT NULL,
                  created_by TEXT NOT NULL,
                  created_at TEXT NOT NULL,
                  UNIQUE(prompt_name, version)
                );
                CREATE INDEX IF NOT EXISTS ix_prompt_versions_name_version
                  ON prompt_versions(prompt_name, version);
                CREATE TABLE IF NOT EXISTS governance_events (
                  event_id TEXT NOT NULL PRIMARY KEY,
                  event_type TEXT NOT NULL,
                  aggregate_type TEXT NOT NULL,
                  aggregate_id TEXT NOT NULL,
                  actor TEXT NOT NULL,
                  payload_json TEXT NOT NULL,
                  reason TEXT,
                  occurred_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_governance_events_aggregate
                  ON governance_events(aggregate_type, aggregate_id, occurred_at);
                """
            )

    @staticmethod
    def _version(row: sqlite3.Row) -> PromptVersionRecord:
        return PromptVersionRecord(**dict(row))

    @staticmethod
    def _event(row: sqlite3.Row) -> GovernanceEvent:
        return GovernanceEvent(**dict(row))

    def create_version(self, **values: Any) -> PromptVersionRecord:
        with self._write_lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS version "
                "FROM prompt_versions WHERE prompt_name = ?",
                (values["prompt_name"],),
            ).fetchone()
            record = PromptVersionRecord(
                record_id=str(uuid.uuid4()),
                version=int(row["version"]),
                created_at=_iso(),
                **values,
            )
            connection.execute(
                """
                INSERT INTO prompt_versions (
                  record_id, prompt_name, version, template_json, commit_message,
                  tags_json, response_format_json, model_config_json, content_hash,
                  created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tuple(record.__dict__.values()),
            )
            return record

    def get_version(self, prompt_name: str, version: int) -> PromptVersionRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM prompt_versions WHERE prompt_name = ? AND version = ?",
                (prompt_name, version),
            ).fetchone()
        return None if row is None else self._version(row)

    def list_versions(self, prompt_name: str | None = None) -> list[PromptVersionRecord]:
        statement = "SELECT * FROM prompt_versions"
        parameters: tuple[Any, ...] = ()
        if prompt_name is not None:
            statement += " WHERE prompt_name = ?"
            parameters = (prompt_name,)
        statement += " ORDER BY prompt_name, version"
        with self._connect() as connection:
            return [self._version(row) for row in connection.execute(statement, parameters)]

    def append_event(self, **values: Any) -> GovernanceEvent:
        event = GovernanceEvent(
            event_id=str(uuid.uuid4()),
            payload_json=json.dumps(values.pop("payload"), sort_keys=True, separators=(",", ":")),
            occurred_at=_iso(),
            **values,
        )
        with self._write_lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO governance_events (
                  event_id, event_type, aggregate_type, aggregate_id, actor,
                  payload_json, reason, occurred_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tuple(event.__dict__.values()),
            )
        return event

    def list_events(
        self,
        *,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
        event_types: set[str] | None = None,
        limit: int | None = None,
    ) -> list[GovernanceEvent]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if aggregate_type is not None:
            clauses.append("aggregate_type = ?")
            parameters.append(aggregate_type)
        if aggregate_id is not None:
            clauses.append("aggregate_id = ?")
            parameters.append(aggregate_id)
        if event_types:
            clauses.append(f"event_type IN ({','.join('?' for _ in event_types)})")
            parameters.extend(sorted(event_types))
        statement = "SELECT * FROM governance_events"
        if clauses:
            statement += " WHERE " + " AND ".join(clauses)
        statement += " ORDER BY occurred_at, event_id"
        if limit is not None:
            statement += " LIMIT ?"
            parameters.append(limit)
        with self._connect() as connection:
            return [self._event(row) for row in connection.execute(statement, parameters)]


class UnityCatalogRepository(Repository):
    def __init__(
        self,
        warehouse_id: str,
        catalog: str | None = None,
        schema: str | None = None,
        *,
        versions_table: str | None = None,
        events_table: str | None = None,
    ):
        from databricks.sdk import WorkspaceClient

        self.workspace = WorkspaceClient()
        self.warehouse_id = warehouse_id
        if versions_table and events_table:
            self.schema = None
            self.versions_table = quote_full_name(versions_table)
            self.events_table = quote_full_name(events_table)
        elif catalog and schema:
            self.schema = quote_schema(catalog, schema)
            self.versions_table = f"{self.schema}.prompt_versions"
            self.events_table = f"{self.schema}.governance_events"
        else:
            raise ValueError("Provide UC table names or a catalog and schema")
        self._write_lock = threading.RLock()

    @staticmethod
    def _state_name(response: Any) -> str:
        state = getattr(getattr(response, "status", None), "state", None)
        return str(getattr(state, "value", state) or "").upper()

    def _statement(
        self,
        statement: str,
        parameters: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        body: dict[str, Any] = {
            "warehouse_id": self.warehouse_id,
            "statement": statement,
            "wait_timeout": "50s",
            "on_wait_timeout": "CONTINUE",
        }
        if parameters:
            body["parameters"] = parameters
        response = self.workspace.api_client.do("POST", "/api/2.0/sql/statements", body=body)
        while str(response.get("status", {}).get("state", "")).upper() in {
            "PENDING",
            "RUNNING",
        }:
            time.sleep(0.25)
            response = self.workspace.api_client.do(
                "GET", f"/api/2.0/sql/statements/{response['statement_id']}"
            )
        state = str(response.get("status", {}).get("state", "")).upper()
        if state and not state.endswith("SUCCEEDED"):
            message = response.get("status", {}).get("error")
            raise RuntimeError(f"Databricks SQL statement failed ({state}): {message}")
        columns = [
            column["name"]
            for column in response.get("manifest", {}).get("schema", {}).get("columns", [])
        ]
        data = response.get("result", {}).get("data_array", [])
        return [dict(zip(columns, row, strict=False)) for row in data]

    @staticmethod
    def _params(values: dict[str, Any]) -> list[dict[str, Any]]:
        result = []
        for name, value in values.items():
            if isinstance(value, bool):
                parameter_type = "BOOLEAN"
                rendered = str(value).lower()
            elif isinstance(value, int):
                parameter_type = "BIGINT"
                rendered = str(value)
            else:
                parameter_type = "STRING"
                rendered = "" if value is None else str(value)
            result.append({"name": name, "value": rendered, "type": parameter_type})
        return result

    def initialize(self) -> None:
        self._statement(f"SELECT record_id FROM {self.versions_table} LIMIT 0")
        self._statement(f"SELECT event_id FROM {self.events_table} LIMIT 0")

    @staticmethod
    def _version(row: dict[str, Any]) -> PromptVersionRecord:
        return PromptVersionRecord(
            record_id=row["record_id"],
            prompt_name=row["prompt_name"],
            version=int(row["version"]),
            template_json=row["template_json"],
            commit_message=row.get("commit_message"),
            tags_json=row["tags_json"],
            response_format_json=row.get("response_format_json"),
            model_config_json=row.get("model_config_json"),
            content_hash=row["content_hash"],
            created_by=row["created_by"],
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _event(row: dict[str, Any]) -> GovernanceEvent:
        return GovernanceEvent(
            event_id=row["event_id"],
            event_type=row["event_type"],
            aggregate_type=row["aggregate_type"],
            aggregate_id=row["aggregate_id"],
            actor=row["actor"],
            payload_json=row["payload_json"],
            reason=row.get("reason"),
            occurred_at=str(row["occurred_at"]),
        )

    def create_version(self, **values: Any) -> PromptVersionRecord:
        with self._write_lock:
            for _attempt in range(5):
                rows = self._statement(
                    f"SELECT COALESCE(MAX(version), 0) + 1 AS version "
                    f"FROM {self.versions_table} WHERE prompt_name = :prompt_name",
                    self._params({"prompt_name": values["prompt_name"]}),
                )
                candidate = int(rows[0]["version"])
                record = PromptVersionRecord(
                    record_id=str(uuid.uuid4()),
                    version=candidate,
                    created_at=_iso(),
                    **values,
                )
                fields = record.__dict__
                self._statement(
                    f"""
                    MERGE INTO {self.versions_table} AS target
                    USING (SELECT
                      :record_id AS record_id, :prompt_name AS prompt_name,
                      :version AS version, :template_json AS template_json,
                      NULLIF(:commit_message, '') AS commit_message,
                      :tags_json AS tags_json,
                      NULLIF(:response_format_json, '') AS response_format_json,
                      NULLIF(:model_config_json, '') AS model_config_json,
                      :content_hash AS content_hash, :created_by AS created_by,
                      CAST(:created_at AS TIMESTAMP) AS created_at
                    ) AS source
                    ON target.prompt_name = source.prompt_name AND target.version = source.version
                    WHEN NOT MATCHED THEN INSERT *
                    """,
                    self._params(fields),
                )
                stored = self.get_version(record.prompt_name, record.version)
                if stored and stored.record_id == record.record_id:
                    return stored
            raise RuntimeError("Could not allocate a prompt version after five attempts")

    def get_version(self, prompt_name: str, version: int) -> PromptVersionRecord | None:
        rows = self._statement(
            f"SELECT * FROM {self.versions_table} "
            "WHERE prompt_name = :prompt_name AND version = :version LIMIT 1",
            self._params({"prompt_name": prompt_name, "version": version}),
        )
        return None if not rows else self._version(rows[0])

    def list_versions(self, prompt_name: str | None = None) -> list[PromptVersionRecord]:
        statement = f"SELECT * FROM {self.versions_table}"
        parameters = None
        if prompt_name is not None:
            statement += " WHERE prompt_name = :prompt_name"
            parameters = self._params({"prompt_name": prompt_name})
        statement += " ORDER BY prompt_name, version"
        return [self._version(row) for row in self._statement(statement, parameters)]

    def append_event(self, **values: Any) -> GovernanceEvent:
        event = GovernanceEvent(
            event_id=str(uuid.uuid4()),
            payload_json=json.dumps(values.pop("payload"), sort_keys=True, separators=(",", ":")),
            occurred_at=_iso(),
            **values,
        )
        self._statement(
            f"""
            INSERT INTO {self.events_table} (
              event_id, event_type, aggregate_type, aggregate_id, actor,
              payload_json, reason, occurred_at
            ) VALUES (
              :event_id, :event_type, :aggregate_type, :aggregate_id, :actor,
              :payload_json, NULLIF(:reason, ''), CAST(:occurred_at AS TIMESTAMP)
            )
            """,
            self._params(event.__dict__),
        )
        return event

    def list_events(
        self,
        *,
        aggregate_type: str | None = None,
        aggregate_id: str | None = None,
        event_types: set[str] | None = None,
        limit: int | None = None,
    ) -> list[GovernanceEvent]:
        clauses: list[str] = []
        values: dict[str, Any] = {}
        if aggregate_type is not None:
            clauses.append("aggregate_type = :aggregate_type")
            values["aggregate_type"] = aggregate_type
        if aggregate_id is not None:
            clauses.append("aggregate_id = :aggregate_id")
            values["aggregate_id"] = aggregate_id
        if event_types:
            names = []
            for index, event_type in enumerate(sorted(event_types)):
                key = f"event_type_{index}"
                names.append(f":{key}")
                values[key] = event_type
            clauses.append(f"event_type IN ({', '.join(names)})")
        statement = f"SELECT * FROM {self.events_table}"
        if clauses:
            statement += " WHERE " + " AND ".join(clauses)
        statement += " ORDER BY occurred_at, event_id"
        if limit is not None:
            statement += f" LIMIT {int(limit)}"
        return [self._event(row) for row in self._statement(statement, self._params(values))]


def _sqlite_path() -> str:
    url = os.getenv("DPM_DATABASE_URL", "sqlite:///./prompt_management.db")
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        raise ValueError("Local DPM_DATABASE_URL must use sqlite:///path")
    return url.removeprefix(prefix)


@lru_cache(maxsize=1)
def get_repository() -> Repository:
    backend = os.getenv("DPM_STORAGE_BACKEND")
    if backend is None:
        backend = (
            "sqlite"
            if os.getenv("DPM_DATABASE_URL")
            else "unity-catalog" if os.getenv("DATABRICKS_APP_NAME") else "sqlite"
        )
    if backend == "sqlite":
        return SQLiteRepository(_sqlite_path())
    if backend == "unity-catalog":
        required = ("DPM_WAREHOUSE_ID",)
        missing = [name for name in required if not os.getenv(name)]
        if missing:
            raise RuntimeError(f"Missing Unity Catalog configuration: {', '.join(missing)}")
        versions_table = os.getenv("DPM_UC_PROMPT_VERSIONS_TABLE")
        events_table = os.getenv("DPM_UC_GOVERNANCE_EVENTS_TABLE")
        if versions_table and events_table:
            return UnityCatalogRepository(
                os.environ["DPM_WAREHOUSE_ID"],
                versions_table=versions_table,
                events_table=events_table,
            )
        if os.getenv("DPM_UC_CATALOG") and os.getenv("DPM_UC_SCHEMA"):
            return UnityCatalogRepository(
                os.environ["DPM_WAREHOUSE_ID"],
                os.environ["DPM_UC_CATALOG"],
                os.environ["DPM_UC_SCHEMA"],
            )
        raise RuntimeError(
            "Set DPM_UC_PROMPT_VERSIONS_TABLE and DPM_UC_GOVERNANCE_EVENTS_TABLE, "
            "or set DPM_UC_CATALOG and DPM_UC_SCHEMA"
        )
    raise ValueError(f"Unsupported DPM_STORAGE_BACKEND: {backend}")


def initialize_repository() -> None:
    get_repository().initialize()


def reset_repository_cache() -> None:
    get_repository.cache_clear()


def _workspace_for_profile(profile: str):
    from databricks.sdk import WorkspaceClient

    config_path = os.path.expanduser(os.getenv("DATABRICKS_CONFIG_FILE", "~/.databrickscfg"))
    config = ConfigParser()
    config.read(config_path)
    if profile not in config or not config[profile].get("host"):
        raise ValueError(f"Databricks profile has no host: {profile}")
    host = config[profile]["host"]
    try:
        environment = os.environ.copy()
        environment.pop("DATABRICKS_HOST", None)
        environment.pop("DATABRICKS_CONFIG_PROFILE", None)
        result = subprocess.run(
            ["databricks", "auth", "token", profile, "-o", "json"],
            check=True,
            capture_output=True,
            env=environment,
            text=True,
        )
        token = json.loads(result.stdout)["access_token"]
        return WorkspaceClient(host=host, token=token, auth_type="pat")
    except (FileNotFoundError, subprocess.CalledProcessError, KeyError, json.JSONDecodeError):
        section = config[profile]
        return WorkspaceClient(
            host=host,
            token=section.get("token"),
            client_id=section.get("client_id"),
            client_secret=section.get("client_secret"),
        )


def bootstrap_uc(catalog: str, schema: str, warehouse_id: str, profile: str) -> None:
    repository = UnityCatalogRepository.__new__(UnityCatalogRepository)
    repository.workspace = _workspace_for_profile(profile)
    repository.warehouse_id = warehouse_id
    repository.schema = quote_schema(catalog, schema)
    repository.versions_table = f"{repository.schema}.prompt_versions"
    repository.events_table = f"{repository.schema}.governance_events"
    repository._write_lock = threading.RLock()
    repository._statement(f"CREATE SCHEMA IF NOT EXISTS {repository.schema}")
    repository._statement(
        f"""
        CREATE TABLE IF NOT EXISTS {repository.versions_table} (
          record_id STRING NOT NULL,
          prompt_name STRING NOT NULL,
          version BIGINT NOT NULL,
          template_json STRING NOT NULL,
          commit_message STRING,
          tags_json STRING NOT NULL,
          response_format_json STRING,
          model_config_json STRING,
          content_hash STRING NOT NULL,
          created_by STRING NOT NULL,
          created_at TIMESTAMP NOT NULL
        ) USING DELTA
        """
    )
    repository._statement(
        f"""
        CREATE TABLE IF NOT EXISTS {repository.events_table} (
          event_id STRING NOT NULL,
          event_type STRING NOT NULL,
          aggregate_type STRING NOT NULL,
          aggregate_id STRING NOT NULL,
          actor STRING NOT NULL,
          payload_json STRING NOT NULL,
          reason STRING,
          occurred_at TIMESTAMP NOT NULL
        ) USING DELTA
        """
    )
