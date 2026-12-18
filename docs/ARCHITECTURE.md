# Architecture

## Runtime path

```text
agent code
  ├─ mlflow tracking, tracing and evaluation ──> managed MLflow
  └─ prompt-management client ────────────────> Databricks App
                                                   ├─ Lakebase transaction store
                                                   └─ retryable UC Delta mirror
```

The Python client returns MLflow's public `PromptVersion` entity. It does not redefine template
formatting. The optional compatibility adapter redirects only prompt-related `mlflow.genai` and
`MlflowClient` methods; all other MLflow operations keep their configured backend.

## Control plane

- Lakebase stores prompt identities, immutable versions, aliases, change requests, role assignments,
  and the append-only audit outbox.
- `production` is protected by default. Editors submit changes; approvers or administrators move the
  alias. Non-admin users cannot approve their own request.
- The first authenticated user in a fresh deployment becomes bootstrap administrator. The initial
  Databricks App ACL should therefore be restricted to the installer.
- A background exporter writes idempotent audit events and approved production payloads to two UC
  Delta tables. Failed exports remain pending and retry.

## Identity and authorization

Deployed mode trusts the Databricks Apps `x-forwarded-email` header. Client-supplied local identity
headers are ignored when `DATABRICKS_APP_NAME` is set. Lakebase is accessed as the App service
principal; the application is the policy enforcement point and records the authenticated actor.

## Consistency

- Version creation and alias movement are Lakebase transactions.
- Version allocation uses a locked monotonic counter, so deleted version numbers are not reused.
- UC is a durable governance mirror, not the runtime lookup path. UC propagation is asynchronous.
- Runtime alias reads use MLflow's 60-second default cache convention. Numeric versions cache
  indefinitely unless callers override the TTL.

