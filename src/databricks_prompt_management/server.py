from __future__ import annotations

import os

import uvicorn

from databricks_prompt_management.api import create_app
from databricks_prompt_management.uc_mirror import start_background_mirror

app = create_app()
_mirror_thread = start_background_mirror()


def main() -> None:
    uvicorn.run(
        "databricks_prompt_management.server:app",
        host="0.0.0.0",
        port=int(os.getenv("DATABRICKS_APP_PORT", "8000")),
        log_level=os.getenv("LOG_LEVEL", "info").lower(),
    )


if __name__ == "__main__":
    main()
