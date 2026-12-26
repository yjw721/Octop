# Asset Review Model Invocation Audit

## Purpose

Migration 046 adds privacy-preserving audit records for model calls made by the Asset Review platform. The first integrated operation is AI report chapter generation.

## Data captured

Each invocation records:
- Project/report scope and invoking user.
- Optional workflow run and node execution identifiers for future worker integration.
- Configured provider/model reference and operation name.
- Prompt profile/version and SHA-256 digest of the exact system/user prompt pair.
- SHA-256 digest of the model response text.
- Provider-issued request identifier when exposed through the provider-neutral response contract; vendor-specific metadata is not guessed.
- Outcome: succeeded, failed or timed out.
- End-to-end model latency in milliseconds.
- Input, output and total token counts when supplied by the provider.
- Normalized error category and timestamps.

## Data deliberately not captured

The audit table does not store:
- Prompt text or report facts.
- Model response content.
- API keys, authorization headers or provider credentials.
- Source documents or attachments.

This allows invocation provenance and usage reporting without duplicating confidential appraisal content in a secondary audit table. Existing chapter draft provenance remains the authoritative location for the evidence manifest and prompt profile snapshot, subject to the project's access controls.

## API

`GET /asset-review/projects/{project_id}/model-invocations`

Optional query parameters:
- `report_id`: restrict records to a report belonging to the same project.
- `limit`: maximum records returned; repository clamps the value to 1–500.

Only project members can read the records. A report ID outside the project returns 404.

## Frontend

The project workspace contains a Model Usage Audit panel showing:
- Invocation time and model reference.
- Operation and outcome.
- Latency.
- Input/output/total tokens when available.
- Error category for failed/timed-out calls.

## Accounting and limitations

Token usage is provider-dependent. If the model integration does not expose usage metadata, token columns remain null; the system must not estimate or fabricate token counts. Cost calculation is intentionally not included until a configurable provider/model pricing catalogue with effective dates and currency is available.

The current integration instruments synchronous chapter-generation API calls. Durable Worker model handlers should pass workflow run/node identifiers into the same repository method when they are connected. The schema already supports those identifiers.

## Migration and tests

- SQLite and PostgreSQL migration 046 create the audit table and project/report/model indexes.
- Foreign keys retain audit provenance and prevent referenced project/report/workflow records from being deleted.
- Tests cover metadata persistence, absence of prompt/response fields, validation, project access isolation and PostgreSQL migration replay.
- Tests have been committed but require execution in CI and the supported PostgreSQL environment.

## Provider request identifiers

Migration 055 adds an optional `provider_request_id` column and a project-scoped lookup index. The invocation service reads only the provider-neutral response `id` attribute or the generic `response_metadata.id` / `response_metadata.request_id` keys. Missing or non-string identifiers remain null. The value is metadata only; it is not treated as globally unique and does not by itself authorize automatic billing reconciliation. Provider scope, model identity, operation, usage and amount must be considered by a later reconciliation policy.
