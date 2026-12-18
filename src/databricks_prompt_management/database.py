from __future__ import annotations

import os
from functools import lru_cache

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import Session, sessionmaker

from databricks_prompt_management.models import DB_SCHEMA, Base


def _lakebase_engine() -> Engine:
    from databricks.sdk import WorkspaceClient

    required = ["PGHOST", "PGDATABASE", "PGUSER", "LAKEBASE_ENDPOINT"]
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise RuntimeError(f"Missing Lakebase environment variables: {', '.join(missing)}")

    url = URL.create(
        "postgresql+psycopg",
        username=os.environ["PGUSER"],
        host=os.environ["PGHOST"],
        port=int(os.getenv("PGPORT", "5432")),
        database=os.environ["PGDATABASE"],
        query={"sslmode": os.getenv("PGSSLMODE", "require")},
    )
    workspace = WorkspaceClient()
    engine = create_engine(
        url,
        pool_size=int(os.getenv("DPM_DB_POOL_SIZE", "5")),
        max_overflow=int(os.getenv("DPM_DB_MAX_OVERFLOW", "10")),
        pool_pre_ping=True,
        pool_recycle=3300,
    )

    @event.listens_for(engine, "do_connect")
    def inject_token(_dialect, _record, _args, params):
        params["password"] = workspace.postgres.generate_database_credential(
            endpoint=os.environ["LAKEBASE_ENDPOINT"]
        ).token

    return engine


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    if url := os.getenv("DPM_DATABASE_URL"):
        kwargs = {"pool_pre_ping": True}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        return create_engine(url, **kwargs)
    if os.getenv("LAKEBASE_ENDPOINT"):
        return _lakebase_engine()
    return create_engine(
        "sqlite:///./prompt_management.db",
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
    )


def initialize_database(engine: Engine | None = None) -> None:
    engine = engine or get_engine()
    if engine.dialect.name == "postgresql" and DB_SCHEMA:
        if not DB_SCHEMA.replace("_", "").isalnum():
            raise ValueError(
                "DPM_DATABASE_SCHEMA must contain only letters, digits, and underscores"
            )
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{DB_SCHEMA}"'))
    Base.metadata.create_all(engine)


@lru_cache(maxsize=1)
def get_session_factory():
    return sessionmaker(bind=get_engine(), expire_on_commit=False, class_=Session)


def reset_database_caches() -> None:
    get_session_factory.cache_clear()
    get_engine.cache_clear()
