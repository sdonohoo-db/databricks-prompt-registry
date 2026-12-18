# Governed Prompt Management Demo

This walkthrough demonstrates a customer-installed prompt registry built entirely on supported
Databricks features: a Databricks App, a SQL warehouse, and Unity Catalog managed Delta tables. It
keeps the prompt programming model close to the Databricks Prompt Registry beta and OSS MLflow
Prompt Registry while adding an explicit review and approval workflow.

The deployed demo is available at:

<https://prompt-management-7474653063456586.aws.databricksapps.com>

## What the demo proves

| Capability | Demonstration |
| --- | --- |
| Familiar authoring UX | Create text or chat prompts, edit from an existing version, compare versions, and render variables in the App. |
| Immutable versioning | Every save creates a new integer version with author, commit message, tags, model configuration, response schema, timestamp, and content hash. |
| Runtime aliases | Agent code loads `prompts:/name@production`, while a promotion moves the alias without changing application code. |
| MLflow compatibility | The SDK returns MLflow `PromptVersion` objects and follows the OSS `register_prompt`, `load_prompt`, alias, tag, model-config, and search patterns. |
| Governed promotion | Editors submit evidence-bearing change requests; approvers approve or reject; protected aliases require an approver or administrator. |
| Separation of duties | A non-admin requester cannot approve their own promotion request. |
| Auditability | Authoring, role, review, decision, alias, tag, model-config, and deletion events record the authenticated actor and reason. |
| Unity Catalog persistence | Immutable prompt payloads and append-only governance events are stored in governed Delta tables. |
| Migration path | Changing `configure(backend="uc-app")` to `configure(backend="mlflow")` selects the future native MLflow registry backend. |

## Architecture

```mermaid
flowchart LR
    User[Prompt author or approver] --> App[Databricks App\nLangfuse-style management UX]
    Agent[Agent or RAG application] --> SDK[MLflow-shaped Python SDK]
    SDK --> API[Prompt Management API]
    App --> API
    API --> WH[Databricks SQL warehouse]
    WH --> Versions[UC Delta table\nprompt_versions]
    WH --> Events[UC Delta table\ngovernance_events]
    Agent --> MLflow[MLflow tracing and evaluation]
    API -. version and content hash .-> MLflow
```

The App service principal has access only to the configured warehouse and registry tables. Prompt
content is immutable in `prompt_versions`. Mutable state—including aliases, tags, reviews,
approvals, roles, tombstones, and audit history—is represented by append-only events in
`governance_events`.

## Demo preparation

### Workspace resources

- Databricks CLI profile: `fevm-sdonohoo-demotest`
- App: `prompt-management`
- SQL warehouse: `a93249c300d3b181`
- Prompt versions: `sdonohoo_demotest_catalog.prompt_management.prompt_versions`
- Governance events: `sdonohoo_demotest_catalog.prompt_management.governance_events`

### Personas

The strongest governance demonstration uses two Databricks users:

1. **Author** with the `editor` role.
2. **Reviewer** with the `approver` role.

The first user to open a fresh deployment becomes the bootstrap administrator. From **Access**, the
administrator can assign the author and reviewer roles. An administrator may execute the complete
demo alone, but two users make the separation-of-duties control visible.

### Prompt name

Use a unique name when repeating the demo because versions are intentionally immutable and version
numbers are never reused:

```text
paradigm.demo.rag-answer
```

If the prompt already exists, continue from its next version or add a date suffix.

## Fifteen-minute live demo

### 1. Establish identity and governance roles

1. Open the App and point out the authenticated identity and role in the upper-right corner.
2. Open **Access**.
3. Assign one user `editor` and another user `approver`.
4. Explain that App access and UC access are separate boundaries: users author through the App,
   while the App service principal accesses the governed tables.

**Talking point:** Langfuse-like prompt management is retained, but promotion authority is an
explicit Databricks-governed role rather than a convention around a label.

### 2. Create version 1

As the author, select **Prompts** → **New prompt** and enter:

- **Name:** `paradigm.demo.rag-answer`
- **Prompt type:** Chat messages (JSON)
- **Template:**

```json
[
  {
    "role": "system",
    "content": "You are a helpful assistant. Answer only from the supplied context."
  },
  {
    "role": "user",
    "content": "Context:\n{{context}}\n\nQuestion: {{question}}"
  }
]
```

- **Commit message:** `Initial grounded RAG prompt`
- **Version tags:** `{"task":"rag","owner":"wts-paradigm"}`
- **Model configuration:** `{"model_name":"databricks-meta-llama-3-3-70b-instruct","temperature":0.2}`
- **Response format:** leave empty for the first version.

Save the version, then highlight:

- Version `1` is immutable.
- The author, timestamp, commit message, tags, configuration, and content hash are retained.
- The prompt has no production alias yet.

This follows the official MLflow pattern of registering a named prompt with a template, commit
message, and tags.

### 3. Preview variables

Open **Playground**, enter:

- `context`: `Databricks uses Unity Catalog to govern data and AI assets.`
- `question`: `What governs the assets?`

Select **Render preview**. This demonstrates authoring-time variable discovery without invoking a
model or creating production traffic.

### 4. Create version 2

Select **New version** and change the system message to:

```text
You are a concise enterprise assistant. Answer only from the supplied context. If the context is
insufficient, say that you do not have enough information.
```

Use:

- **Commit message:** `Add abstention behavior and concise response policy`
- **Version tags:** `{"task":"rag","owner":"wts-paradigm","candidate":"true"}`
- **Response format:**

```json
{
  "type": "object",
  "properties": {
    "answer": {"type": "string"},
    "grounded": {"type": "boolean"}
  },
  "required": ["answer", "grounded"]
}
```

Save, then open **Compare** to show that versions 1 and 2 remain available side by side.

### 5. Attach evaluation evidence

Explain that evaluation remains standard MLflow. The prompt registry does not replace MLflow
tracing or `mlflow.genai.evaluate`; it records the resulting run, metric, dataset, or report as
promotion evidence.

For the demo, use evidence such as:

```json
{
  "mlflow_run_id": "demo-eval-run-001",
  "dataset": "catalog.schema.rag_eval_set",
  "groundedness": 0.96,
  "relevance": 0.94,
  "reviewed_samples": 50
}
```

The current UI automatically includes the immutable content hash. The Python governance API can
submit the richer evidence object shown later in this guide.

### 6. Request production promotion

With version 2 selected, choose **Request production** and enter:

```text
Groundedness and relevance thresholds passed on the approved evaluation set.
```

Open **Reviews** and show the pending request, requester, target version, target alias, rationale,
and evidence.

### 7. Demonstrate separation of duties

While still signed in as the non-admin author, attempt to approve the request if the author also
has approver rights. The service rejects self-approval with:

```text
Separation of duties prevents self-approval
```

Alternatively, explain that an editor cannot directly move the protected `production` alias because
that action requires `approver` or `admin`.

### 8. Approve and promote

As the reviewer:

1. Open **Reviews**.
2. Select **Approve**.
3. Enter `Metrics and sample outputs reviewed`.
4. Select **Promote production**.

Return to **Prompts**. The production badge now points to version 2. No application deployment was
required to change the runtime prompt.

### 9. Inspect the audit trail

Open **Audit** and identify events for:

- prompt version registration,
- change request creation,
- approval,
- production alias movement,
- role assignment,
- tags or model configuration changes.

Each event records the authenticated actor, resource, time, reason, and before/after state where
applicable.

### 10. Load the production prompt from agent code

The runtime call keeps the same URI and formatting style used by the Databricks beta and OSS MLflow
Prompt Registry examples:

```python
import mlflow
from databricks_prompt_management import configure, genai

configure(
    backend="uc-app",
    base_url="https://prompt-management-7474653063456586.aws.databricksapps.com",
    token="<databricks-oauth-token>",
)

with mlflow.start_span("answer-request"):
    prompt = genai.load_prompt("prompts:/paradigm.demo.rag-answer@production")
    messages = prompt.format(
        context="Databricks uses Unity Catalog to govern data and AI assets.",
        question="What governs the assets?",
    )

print(prompt.version)
print(prompt.aliases)
print(prompt._dpm_content_hash)
print(messages)
```

The returned object is MLflow's `PromptVersion`. Loading it inside an active MLflow span links the
resolved prompt name and version to the trace.

## Runnable SDK walkthrough

Acquire a short-lived workspace token without printing it:

```bash
export DATABRICKS_TOKEN="$(
  databricks auth token fevm-sdonohoo-demotest -o json | jq -r .access_token
)"
export DATABRICKS_PROMPT_MANAGEMENT_URL="https://prompt-management-7474653063456586.aws.databricksapps.com"
```

Then run the same operations used in the official registry examples:

```python
import os

from databricks_prompt_management import configure, genai, governance

configure(
    backend="uc-app",
    base_url=os.environ["DATABRICKS_PROMPT_MANAGEMENT_URL"],
    token=os.environ["DATABRICKS_TOKEN"],
)

name = "paradigm.demo.rag-answer"

v1 = genai.register_prompt(
    name=name,
    template="Answer the question using only this context:\n{{context}}\n\n{{question}}",
    commit_message="Initial grounded prompt",
    tags={"task": "rag", "owner": "wts-paradigm"},
)

v2 = genai.register_prompt(
    name=name,
    template=(
        "Answer concisely using only this context. If context is insufficient, say so.\n"
        "Context: {{context}}\nQuestion: {{question}}"
    ),
    commit_message="Add abstention behavior",
    tags={"task": "rag", "candidate": "true"},
    model_config={"model_name": "databricks-meta-llama-3-3-70b-instruct", "temperature": 0.2},
)

# Non-protected aliases retain the familiar OSS MLflow operation.
genai.set_prompt_alias(name=name, alias="staging", version=v2.version)
candidate = genai.load_prompt(f"prompts:/{name}@staging")
print(candidate.format(context="UC governs assets.", question="What governs assets?"))

# Governance is deliberately separate from the MLflow-compatible prompt surface.
review = governance.submit_for_review(
    name,
    v2.version,
    alias="production",
    reason="Evaluation thresholds passed",
    evidence={
        "mlflow_run_id": "demo-eval-run-001",
        "groundedness": 0.96,
        "relevance": 0.94,
    },
)
print(review)

# Approval should be performed by a different approver identity or through the App.
```

After approval and promotion:

```python
production = genai.load_prompt(f"prompts:/{name}@production")
latest = genai.load_prompt(f"prompts:/{name}@latest")
specific = genai.load_prompt(f"prompts:/{name}/{v1.version}")

print(production.version)
print(latest.version)
print(specific.version)

matches = genai.search_prompts(filter_string="task='rag'", max_results=50)
print([prompt.name for prompt in matches])
```

### Run official MLflow-shaped calls unchanged

For code copied directly from OSS MLflow or Databricks Prompt Registry examples, enable the optional
compatibility adapter at process startup:

```python
import os
import mlflow

from databricks_prompt_management import configure, enable_mlflow_compat

client = configure(
    backend="uc-app",
    base_url=os.environ["DATABRICKS_PROMPT_MANAGEMENT_URL"],
    token=os.environ["DATABRICKS_TOKEN"],
)
enable_mlflow_compat(client)

prompt = mlflow.genai.register_prompt(
    name="paradigm.demo.compat-example",
    template="Answer {{question}} using {{context}}",
    commit_message="Registered through mlflow.genai",
    tags={"task": "rag"},
)

mlflow.genai.set_prompt_alias(
    name="paradigm.demo.compat-example",
    alias="staging",
    version=prompt.version,
)

loaded = mlflow.genai.load_prompt(
    "prompts:/paradigm.demo.compat-example@staging"
)
print(loaded.format(question="Why governance?", context="To control promotion."))

registry = mlflow.MlflowClient()
print(registry.search_prompts(filter_string="task='rag'", max_results=50))
```

The adapter changes only prompt-related `mlflow.genai` and `MlflowClient` methods in the current
process. MLflow runs, tracing, evaluation, models, and artifacts continue to use their normal
Databricks configuration.

## Verify Unity Catalog persistence

Run the following in a Databricks SQL editor:

```sql
SELECT
  prompt_name,
  version,
  created_by,
  created_at,
  commit_message,
  content_hash
FROM sdonohoo_demotest_catalog.prompt_management.prompt_versions
WHERE prompt_name = 'paradigm.demo.rag-answer'
ORDER BY version;
```

```sql
SELECT
  event_type,
  aggregate_type,
  aggregate_id,
  actor,
  reason,
  occurred_at
FROM sdonohoo_demotest_catalog.prompt_management.governance_events
WHERE aggregate_id LIKE 'paradigm.demo.rag-answer%'
   OR payload_json LIKE '%paradigm.demo.rag-answer%'
ORDER BY occurred_at;
```

These queries show the boundary between immutable prompt payloads and append-only governance state.

## Migration to native Prompt Registry

Application code uses the package namespace rather than a private prompt representation:

```python
from databricks_prompt_management import configure, genai

configure(backend="uc-app", base_url="https://<app>")
prompt = genai.load_prompt("prompts:/paradigm.demo.rag-answer@production")
```

If native Prompt Registry becomes an approved dependency, switch the backend:

```python
configure(backend="mlflow")
prompt = genai.load_prompt("prompts:/paradigm.demo.rag-answer@production")
```

The governance workflow is intentionally outside the MLflow-compatible namespace, so adopting a
future native approval capability does not require changing prompt formatting or loading code.

## Scope and limitations

- This is a customer-installed reference implementation, not the Databricks Prompt Registry product.
- It uses only supported Databricks infrastructure, but the package itself is customer-owned code.
- Warehouse-backed reads are cached for runtime aliases; this is designed for prompt-management
  traffic, not a high-volume transactional write workload.
- Direct UC administrators are privileged operators and can bypass App policy at the storage layer.
- The current App provides prompt history, comparison, preview, reviews, roles, and audit. It does
  not yet reproduce every Langfuse feature such as notifications, comments, or experiment dashboards.
- The old Lakebase-backed deployment is not required. Lakebase can be reconsidered only if measured
  latency or concurrency justifies an additional operational component.

## Official examples adapted by this demo

- Databricks Prompt Registry beta: <https://learn.microsoft.com/en-us/azure/databricks/mlflow3/genai/prompt-version-mgmt/prompt-registry/>
- OSS MLflow Prompt Registry: <https://mlflow.org/docs/latest/genai/prompt-registry/>

The code examples reuse the official concepts and method shapes—prompt registration, immutable
versions, aliases, `prompts:/` URIs, formatting, tags, model configuration, search, tracing, and
evaluation—while routing persistence to the UC-backed App and adding a separate governed promotion
workflow.
