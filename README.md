# Databricks Prompt Management Support

A customer-installed prompt registry for Databricks that preserves the public MLflow Prompt
Registry programming model while adding governed promotion workflows. It does **not** depend on the
Databricks Prompt Registry beta.

This test implementation provides:

- MLflow-compatible `PromptVersion` and `Prompt` return objects.
- MLflow prompt URI syntax: `prompts:/name/3`, `prompts:/name@production`, and `@latest`.
- Immutable text, chat, and Jinja prompt versions with commit messages and content hashes.
- Aliases, prompt/version tags, model configuration, response schemas, search, caching, deletion,
  and single-brace conversion through MLflow's own entity implementation.
- A management UI for creation, history, comparison, variable preview, promotion reviews, and audit.
- Protected aliases, editor/approver/admin roles, separation of duties, evidence-bearing change
  requests, and attributable audit events.
- Lakebase as the operational store and an asynchronous Unity Catalog Delta mirror for approved
  production versions and audit events.

See [architecture](docs/ARCHITECTURE.md) and the [executable conformance matrix](docs/CONFORMANCE.md).

## Agent integration

Only the prompt-registry import changes. Normal MLflow tracing and evaluation remain untouched.

```python
import mlflow
from databricks_prompt_management import configure, load_prompt

configure(base_url="https://<prompt-management-app>")
prompt = load_prompt("prompts:/rag-answer@production")

with mlflow.start_span("answer"):
    messages = prompt.format(context="...", question="...")
```

The returned object is `mlflow.entities.model_registry.PromptVersion`, not a private replacement.

For notebooks or applications that must run the published MLflow examples unchanged, enable the
opt-in compatibility adapter at process startup:

```python
import mlflow
from databricks_prompt_management import configure, enable_mlflow_compat

client = configure(base_url="https://<prompt-management-app>")
enable_mlflow_compat(client)

prompt = mlflow.genai.register_prompt("rag-answer", "Answer {{question}}")
mlflow.genai.set_prompt_alias("rag-answer", "production", prompt.version)
prompt = mlflow.genai.load_prompt("prompts:/rag-answer@production")
```

The adapter patches only prompt-related `mlflow.genai` and `MlflowClient` methods in the current
Python process. It does not change the tracking URI or intercept tracing, evaluation, models, runs,
or artifacts. Explicit `databricks_prompt_management` imports remain preferable for libraries.

## Local development

```bash
uv sync --extra dev
uv run databricks-prompt-management serve
uv run pytest
```

Local development defaults to `sqlite:///./prompt_management.db` and treats the local user as an
administrator. Override with `DPM_DATABASE_URL` and local identity headers when needed.

## Databricks deployment

Prerequisites:

1. A selected Lakebase project, branch, and database. Do not silently use `production`; choose the
   target deliberately.
2. A SQL warehouse.
3. A Unity Catalog catalog where the installer can create a schema and Delta tables.
4. Databricks CLI authentication using an explicitly selected profile.

Create the UC mirror tables first:

```bash
uv run databricks-prompt-management bootstrap-uc \
  --profile <profile> \
  --warehouse-id <warehouse-id> \
  --catalog <catalog> \
  --schema prompt_management
```

Set bundle variables in `.databricks/bundle/dev/variable-overrides.json` (uncommitted):

```json
{
  "app_name": "pm-yourname",
  "lakebase_branch": "projects/<project>/branches/<branch>",
  "lakebase_database": "projects/<project>/branches/<branch>/databases/<database>",
  "warehouse_id": "<warehouse-id>",
  "uc_catalog": "<catalog>",
  "uc_schema": "prompt_management"
}
```

Validate, then deploy and start with the Apps workflow:

```bash
databricks bundle validate --strict --target dev --profile <profile>
databricks apps deploy --target dev --profile <profile>
```

The deployment binds the Lakebase database, warehouse, and the two pre-created UC tables. The App
service principal creates and owns its `prompt_management` Lakebase schema on first startup.

On a new deployment, the first authenticated user becomes the bootstrap administrator. Restrict
the App's initial `CAN_USE` ACL to the installer, open **Access**, and assign `editor`, `approver`,
and `admin` roles before widening the App ACL. Later unassigned users are viewers. In deployed mode,
the application trusts only the Databricks proxy's `x-forwarded-email`; local role headers are
ignored. Environment allowlists (`DPM_EDITORS`, `DPM_APPROVERS`, and `DPM_ADMINS`) remain available
for automation identities. `DPM_PROTECTED_ALIASES` defaults to `production`.

## Governance boundary

Lakebase is the transaction boundary for versions, reviews, aliases, and the local audit outbox.
The UC mirror is intentionally asynchronous: failed exports remain unmarked in Lakebase and retry.
Every production alias move exports both the immutable approved payload and its audit event. Direct
database administrators remain privileged operators; ordinary users interact only through the App.

## Current scope

This test version implements the documented core Prompt Registry behavior. It does not replace the
managed MLflow UI, automatically run an LLM in the playground, or implement prompt optimization.
MLflow evaluation and optimization continue to run through MLflow; their results can be attached as
promotion evidence.

