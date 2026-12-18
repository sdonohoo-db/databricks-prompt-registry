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
- Unity Catalog managed Delta tables as the sole durable registry and governance system of record.
- A replaceable SDK backend so agent code can later switch to native `mlflow.genai` prompt APIs.

## Documentation

- [Architecture and governance model](docs/ARCHITECTURE.md)
- [Customer demo: capability, versioning, and governed promotion](docs/DEMO.md)
- [Executable conformance matrix](docs/CONFORMANCE.md)

## Architecture at a glance

```mermaid
flowchart LR
    User[Prompt author or approver] --> App[Databricks App\nManagement UX]
    Agent[Agent or RAG application] --> SDK[MLflow-shaped SDK]
    SDK --> API[Prompt Management API]
    App --> API
    API --> WH[Databricks SQL warehouse]
    WH --> Versions[UC prompt_versions\nimmutable payloads]
    WH --> Events[UC governance_events\nappend-only state and audit]
    Agent --> MLflow[MLflow tracing and evaluation]
```

Unity Catalog is the sole durable system of record. The App provides the Langfuse-style authoring
and review experience; the SDK preserves MLflow prompt objects and `prompts:/` URIs; MLflow continues
to provide evaluation and tracing. See the [architecture guide](docs/ARCHITECTURE.md) for the trust
boundary and the [demo guide](docs/DEMO.md) for a complete walkthrough based on the official
Databricks Prompt Registry beta and OSS MLflow Prompt Registry examples.

## Agent integration

Only the prompt-registry import changes. Normal MLflow tracing and evaluation remain untouched.

```python
import mlflow
from databricks_prompt_management import configure, genai

configure(base_url="https://<prompt-management-app>")
prompt = genai.load_prompt("prompts:/rag-answer@production")

with mlflow.start_span("answer"):
    messages = prompt.format(context="...", question="...")
```

The returned object is `mlflow.entities.model_registry.PromptVersion`, not a private replacement.

The SDK has two backends:

```python
# Customer-installed Databricks App + Unity Catalog implementation.
configure(backend="uc-app", base_url="https://<prompt-management-app>")

# Future migration to the native MLflow/Databricks registry.
configure(backend="mlflow")
```

The same `genai.load_prompt()`, `register_prompt()`, alias, tag, model-config, and search calls are
used with either backend. Governance-specific operations remain separate:

```python
from databricks_prompt_management import governance

review = governance.submit_for_review(
    "rag-answer",
    prompt.version,
    evidence={"mlflow_run_id": run.info.run_id, "quality": 0.94},
)
```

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
administrator. SQLite implements the same immutable-version and append-only-event model used in
Unity Catalog.

## Databricks deployment

Prerequisites:

1. A SQL warehouse.
2. A Unity Catalog catalog where the installer can create a schema and two managed Delta tables.
3. Databricks CLI authentication using an explicitly selected profile.

Create the UC registry tables first:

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

The deployment binds the warehouse and the two pre-created UC tables. The App service principal
receives `CAN_USE` on the warehouse and `MODIFY` on the tables through App resource bindings.

On a new deployment, the first authenticated user becomes the bootstrap administrator. Restrict
the App's initial `CAN_USE` ACL to the installer, open **Access**, and assign `editor`, `approver`,
and `admin` roles before widening the App ACL. Later unassigned users are viewers. In deployed mode,
the application trusts only the Databricks proxy's `x-forwarded-email`; local role headers are
ignored. Environment allowlists (`DPM_EDITORS`, `DPM_APPROVERS`, and `DPM_ADMINS`) remain available
for automation identities. `DPM_PROTECTED_ALIASES` defaults to `production`.

## Governance boundary

`prompt_versions` contains immutable prompt payloads. `governance_events` is an append-only log for
aliases, tags, change requests, approvals, promotions, archived versions, role assignments, and
audit history. Archiving hides a version from normal use without physically deleting its immutable
payload, preserving evidence of what existed and who retired it.
Current state is derived from that log, so a workflow mutation is a single durable append rather
than a multi-table transaction. Direct UC administrators remain privileged operators; ordinary
users interact through the App, which enforces policy and records the authenticated actor.

Per-prompt integer versions are allocated by the App using `MAX(version) + 1`, a Delta `MERGE`, and
conflict verification/retry. This is designed for human-scale prompt authoring rather than an OLTP
write workload. Runtime alias lookups use MLflow-compatible caching to reduce warehouse traffic.

## Current scope

This test version implements the documented core Prompt Registry behavior and a Langfuse-style
management surface for prompt history, comparison, preview, labels, and promotion reviews. It does
not automatically run an LLM in the playground or implement prompt optimization. MLflow evaluation
and optimization continue through MLflow; their results can be attached as promotion evidence.

