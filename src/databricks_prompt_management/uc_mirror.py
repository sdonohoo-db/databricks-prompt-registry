from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from configparser import ConfigParser
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from databricks_prompt_management.database import get_session_factory
from databricks_prompt_management.models import AuditEventRow, PromptVersionRow

_FULL_TABLE_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")


def quote_full_name(name: str) -> str:
    if not _FULL_TABLE_RE.fullmatch(name):
        raise ValueError(f"Invalid Unity Catalog table name: {name}")
    return ".".join(f"`{part}`" for part in name.split("."))


def _statement(statement: str, parameters: list[dict[str, Any]] | None = None):
    from databricks.sdk import WorkspaceClient

    body = {
        "warehouse_id": os.environ["DPM_WAREHOUSE_ID"],
        "statement": statement,
        "wait_timeout": "30s",
        "on_wait_timeout": "CONTINUE",
    }
    if parameters:
        body["parameters"] = parameters
    return WorkspaceClient().api_client.do("POST", "/api/2.0/sql/statements", body=body)


def bootstrap_uc(catalog: str, schema: str, warehouse_id: str, profile: str) -> None:
    """Create the UC mirror tables before the App resource binds them."""
    from databricks.sdk import WorkspaceClient

    if not re.fullmatch(r"[A-Za-z0-9_-]+", catalog) or not re.fullmatch(r"[A-Za-z0-9_-]+", schema):
        raise ValueError("Catalog and schema names may contain letters, digits, '_' and '-'")
    config_path = os.path.expanduser(os.getenv("DATABRICKS_CONFIG_FILE", "~/.databrickscfg"))
    config = ConfigParser()
    config.read(config_path)
    if profile not in config or not config[profile].get("host"):
        raise ValueError(f"Databricks profile has no host: {profile}")
    host = config[profile]["host"]

    # Resolve credentials from the explicitly requested profile. Constructing
    # WorkspaceClient(profile=...) can still inherit DATABRICKS_HOST from the
    # caller's shell and accidentally combine the selected token with a
    # different workspace host.
    try:
        cli_env = os.environ.copy()
        cli_env.pop("DATABRICKS_HOST", None)
        cli_env.pop("DATABRICKS_CONFIG_PROFILE", None)
        token_result = subprocess.run(
            ["databricks", "auth", "token", profile, "-o", "json"],
            check=True,
            capture_output=True,
            env=cli_env,
            text=True,
        )
        access_token = json.loads(token_result.stdout)["access_token"]
        # Force bearer-token auth so an ambient DATABRICKS_AUTH_TYPE cannot
        # override the explicit token selected above.
        workspace = WorkspaceClient(host=host, token=access_token, auth_type="pat")
    except (FileNotFoundError, subprocess.CalledProcessError, KeyError, json.JSONDecodeError):
        profile_config = config[profile]
        workspace = WorkspaceClient(
            host=host,
            token=profile_config.get("token"),
            client_id=profile_config.get("client_id"),
            client_secret=profile_config.get("client_secret"),
        )
    prefix = f"`{catalog}`.`{schema}`"
    statements = [
        f"CREATE SCHEMA IF NOT EXISTS {prefix}",
        f"""CREATE TABLE IF NOT EXISTS {prefix}.approved_prompt_versions (
          prompt_name STRING NOT NULL,
          version BIGINT NOT NULL,
          alias STRING NOT NULL,
          template_json STRING NOT NULL,
          commit_message STRING,
          tags_json STRING NOT NULL,
          response_format_json STRING,
          model_config_json STRING,
          content_hash STRING NOT NULL,
          approved_by STRING NOT NULL,
          approved_at TIMESTAMP NOT NULL
        ) USING DELTA""",
        f"""CREATE TABLE IF NOT EXISTS {prefix}.audit_events (
          event_id STRING NOT NULL,
          event_type STRING NOT NULL,
          actor STRING NOT NULL,
          resource_type STRING NOT NULL,
          resource_id STRING NOT NULL,
          before_json STRING,
          after_json STRING,
          reason STRING,
          event_time TIMESTAMP NOT NULL
        ) USING DELTA""",
    ]
    for statement in statements:
        response = workspace.statement_execution.execute_statement(
            warehouse_id=warehouse_id,
            statement=statement,
            wait_timeout="30s",
        )
        state = str(getattr(getattr(response, "status", None), "state", ""))
        if state.upper().endswith("FAILED"):
            raise RuntimeError(f"UC bootstrap failed: {response.status}")


class UnityCatalogMirror:
    """Retryable Lakebase-to-Unity-Catalog exporter for approved assets and audit."""

    def __init__(self):
        self.audit_table = quote_full_name(os.environ["DPM_UC_AUDIT_TABLE"])
        self.approved_table = quote_full_name(os.environ["DPM_UC_APPROVED_TABLE"])

    @staticmethod
    def enabled() -> bool:
        return all(
            os.getenv(key)
            for key in ("DPM_WAREHOUSE_ID", "DPM_UC_AUDIT_TABLE", "DPM_UC_APPROVED_TABLE")
        )

    def drain(self, limit: int = 100) -> int:
        session = get_session_factory()()
        count = 0
        try:
            events = list(
                session.scalars(
                    select(AuditEventRow)
                    .where(AuditEventRow.exported_at.is_(None))
                    .order_by(AuditEventRow.created_at)
                    .limit(limit)
                )
            )
            for event in events:
                self._export_audit(event)
                if event.event_type == "prompt.alias.set":
                    after = json.loads(event.after_json or "{}")
                    name, alias = event.resource_id.rsplit("@", 1)
                    if alias == "production" and after.get("version"):
                        row = session.scalar(
                            select(PromptVersionRow).where(
                                PromptVersionRow.prompt_name == name,
                                PromptVersionRow.version == int(after["version"]),
                            )
                        )
                        if row:
                            self._export_approved(event, row, alias)
                event.exported_at = datetime.now(UTC)
                session.commit()
                count += 1
        finally:
            session.close()
        return count

    def _export_audit(self, event: AuditEventRow) -> None:
        _statement(
            f"""MERGE INTO {self.audit_table} t USING (
              SELECT :event_id event_id, :event_type event_type, :actor actor,
                     :resource_type resource_type, :resource_id resource_id,
                     :before_json before_json, :after_json after_json, :reason reason,
                     CAST(:event_time AS TIMESTAMP) event_time
            ) s ON t.event_id = s.event_id
            WHEN NOT MATCHED THEN INSERT *""",
            [
                {"name": "event_id", "value": event.id},
                {"name": "event_type", "value": event.event_type},
                {"name": "actor", "value": event.actor},
                {"name": "resource_type", "value": event.resource_type},
                {"name": "resource_id", "value": event.resource_id},
                {"name": "before_json", "value": event.before_json or ""},
                {"name": "after_json", "value": event.after_json or ""},
                {"name": "reason", "value": event.reason or ""},
                {"name": "event_time", "value": event.created_at.isoformat()},
            ],
        )

    def _export_approved(self, event: AuditEventRow, row: PromptVersionRow, alias: str) -> None:
        _statement(
            f"""MERGE INTO {self.approved_table} t USING (
              SELECT :prompt_name prompt_name, CAST(:version AS BIGINT) version, :alias alias,
                     :template_json template_json, :commit_message commit_message,
                     :tags_json tags_json, :response_format_json response_format_json,
                     :model_config_json model_config_json, :content_hash content_hash,
                     :approved_by approved_by, CAST(:approved_at AS TIMESTAMP) approved_at
            ) s ON t.prompt_name=s.prompt_name AND t.version=s.version AND t.alias=s.alias
            WHEN NOT MATCHED THEN INSERT *""",
            [
                {"name": "prompt_name", "value": row.prompt_name},
                {"name": "version", "value": str(row.version), "type": "LONG"},
                {"name": "alias", "value": alias},
                {"name": "template_json", "value": row.template_json},
                {"name": "commit_message", "value": row.commit_message or ""},
                {"name": "tags_json", "value": row.tags_json},
                {"name": "response_format_json", "value": row.response_format_json or ""},
                {"name": "model_config_json", "value": row.model_config_json or ""},
                {"name": "content_hash", "value": row.content_hash},
                {"name": "approved_by", "value": event.actor},
                {"name": "approved_at", "value": event.created_at.isoformat()},
            ],
        )


def start_background_mirror(stop: threading.Event | None = None) -> threading.Thread | None:
    if not UnityCatalogMirror.enabled():
        return None
    stop = stop or threading.Event()
    interval = int(os.getenv("DPM_UC_SYNC_INTERVAL_SECONDS", "30"))

    def worker():
        mirror = UnityCatalogMirror()
        while not stop.is_set():
            try:
                while mirror.drain():
                    pass
            except Exception as error:
                print(f"Unity Catalog mirror failed; will retry: {error}", flush=True)
            stop.wait(interval)

    thread = threading.Thread(target=worker, name="uc-prompt-mirror", daemon=True)
    thread.start()
    return thread
