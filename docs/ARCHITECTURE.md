# Architecture

## Runtime path

```text
agent code
  ├─ MLflow tracking, tracing and evaluation ──> managed MLflow
  └─ MLflow-shaped prompt SDK
       ├─ uc-app backend ──────────────────────> Databricks App
       │                                           └─ UC managed Delta tables
       └─ mlflow backend ─────────────────────> native Prompt Registry
```

The Python SDK returns MLflow's public `PromptVersion` entity and preserves the documented prompt
URI, formatting, alias, tag, model-config, search, and caching behavior. The optional compatibility
adapter redirects only prompt-related `mlflow.genai` and `MlflowClient` methods; tracing,
evaluation, models, runs, and artifacts keep their configured MLflow backend.

The storage adapter is intentionally hidden behind the SDK. A future migration changes
`DATABRICKS_PROMPT_BACKEND` from `uc-app` to `mlflow`; agent call sites remain unchanged.

## Unity Catalog system of record

The App uses a SQL warehouse to access two UC managed tables:

### `prompt_versions`

Immutable prompt payloads with per-prompt integer versions, templates, commit messages, initial
tags, response schemas, model configuration, content hashes, creators, and creation timestamps.

### `governance_events`

An append-only event log containing:

- **Aliases:** which version names such as `staging` or `production` currently select, including
  movements, removals, and rollbacks.
- **Tags:** descriptive key/value labels added to a prompt or a specific version.
- **Model settings:** changes to model parameters associated with a prompt version.
- **Reviews:** promotion requests, supporting evidence, approvals, rejections, and final promotion.
- **Archived versions:** versions retired from normal use while their immutable content remains
  available for audit. The internal event name is `prompt.version.deleted`; no UC row is physically
  deleted.
- **Roles:** assignments of editor, approver, and administrator permissions.
- **Audit details:** the authenticated actor, reason, previous and new values, and event timestamp.

Current aliases, reviews, tags, roles, and audit timelines are projections over this log. A workflow
change therefore requires one durable append instead of coordinating Lakebase and UC or assuming a
cross-table transaction.

## Control plane and UX

The Databricks App remains the policy and user-experience layer. It provides the Langfuse-style
prompt browser/editor, version history, comparison, variable preview, labels, and no-redeploy
promotion flow. It adds enterprise governance controls: protected aliases, editor/approver/admin
roles, evidence-bearing reviews, separation of duties, and attributable audit history.

The first authenticated user in a fresh deployment becomes bootstrap administrator. The initial
Databricks App ACL should therefore be restricted to the installer until roles are assigned.

## Identity and authorization

Deployed mode trusts the Databricks Apps `x-forwarded-email` header. Client-supplied local identity
headers are ignored when `DATABRICKS_APP_NAME` is set. The App accesses the warehouse and UC tables
as its service principal, enforces workflow permissions, and records the authenticated end user in
each governance event.

## Consistency and performance

- Immutable version rows are never updated or physically deleted. Retiring a version appends an
  archive event that hides it from normal listing, loading, and alias resolution.
- Alias and governance state changes are single append-only writes.
- Integer versions use `MAX(version) + 1`, Delta `MERGE`, verification, and bounded retry.
- The implementation targets human-scale authoring, not a high-throughput OLTP workload.
- Alias reads use MLflow's 60-second default cache convention.
- Numeric versions cache indefinitely unless callers override the TTL.
- If measured warehouse latency or write contention becomes unacceptable, Lakebase can be added as
  a later optimization without changing the SDK contract.

## Installation boundary

The deployable component requires:

- One Databricks App.
- One SQL warehouse resource binding.
- One UC schema containing `prompt_versions` and `governance_events`.
- An optional MLflow experiment or evaluation workflow referenced as promotion evidence.

It does not require Lakebase, Postgres credentials, a connection pool, an asynchronous mirror, or a
dual-store reconciliation process.
