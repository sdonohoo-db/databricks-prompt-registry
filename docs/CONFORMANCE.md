# Prompt Registry conformance

The executable conformance cases are in `tests/test_documented_examples.py` and
`tests/test_governance.py`.

| Documented behavior | Status |
| --- | --- |
| Register text and chat templates | Implemented and tested |
| Immutable, monotonically numbered versions | Implemented and tested |
| Commit messages and version tags | Implemented and tested |
| Numeric, `@latest`, and custom-alias URI resolution | Implemented and tested |
| Alias creation, movement, deletion, and rollback | Implemented and tested |
| `PromptVersion.format()` and single-brace conversion | Uses MLflow's entity; tested |
| Sandboxed Jinja templates | Uses MLflow's entity; tested |
| Pydantic/dictionary response formats | Implemented and tested |
| `PromptModelConfig` storage and mutation | Implemented and tested |
| Prompt and version tag mutation | Implemented and tested |
| Prompt search and `MlflowClient` pagination shape | Implemented and tested |
| Alias/version cache TTL behavior | Implemented and tested |
| Version deletion without version-number reuse | Implemented and tested |
| Active MLflow trace linkage | Implemented and tested |
| UI create/version/history/compare/preview | Implemented; HTTP-smoke-tested |
| Governed promotion and separation of duties | Implemented and tested |
| Attributable audit history | Implemented and tested |
| UC immutable-version and append-only governance tables | Implemented; requires workspace validation |
| Pluggable UC App and native MLflow SDK backends | Implemented and tested |
| MLflow evaluation/optimization | Continues through MLflow; external-model examples not run locally |
| LLM Playground model execution | Not included in this test version; preview rendering is included |

Live Databricks validation requires a user-selected profile, SQL warehouse, and UC catalog. No
profile is selected automatically.

