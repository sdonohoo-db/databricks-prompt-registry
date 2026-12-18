from __future__ import annotations

import argparse
import os


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="databricks-prompt-management")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run the API and management UI")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=int(os.getenv("DATABRICKS_APP_PORT", "8000")))
    bootstrap = commands.add_parser(
        "bootstrap-uc", help="Create the Unity Catalog prompt management tables"
    )
    bootstrap.add_argument("--profile", required=True)
    bootstrap.add_argument("--warehouse-id", required=True)
    bootstrap.add_argument("--catalog", required=True)
    bootstrap.add_argument("--schema", default="prompt_management")
    return parser


def main() -> None:
    args = _parser().parse_args()
    if args.command == "serve":
        import uvicorn

        uvicorn.run("databricks_prompt_management.server:app", host=args.host, port=args.port)
        return
    from databricks_prompt_management.repository import bootstrap_uc

    bootstrap_uc(args.catalog, args.schema, args.warehouse_id, args.profile)
    print(f"Created {args.catalog}.{args.schema}.prompt_versions and governance_events")


if __name__ == "__main__":
    main()
