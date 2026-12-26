# Project Fact Layer — current implementation contract

## Purpose

The Project Fact Layer is the governed data boundary between project source documents and report-writing/review workflows. It stores project-scoped appraisal facts separately from OCTOP agent runtime state.

## Current persistence model

- `asset_review_projects` stores project identity, owner, project type, valuation subject and configurable metadata.
- `asset_review_fact_versions` stores immutable versions. A stable `fact_key` identifies one logical fact within a project; each new version increments the version number.
- The current version is derived from the greatest version number for the same `project_id + fact_key`. The implementation does not maintain a separate mutable current-pointer column.
- A revision must retain the same `field_code`, `subject_key` and `period_key` as its prior version. A change to those dimensions requires a new fact key.
- `asset_review_fact_reviews` is append-only. A fact version starts as `pending`; the latest review decision determines its current review state. Supported decisions are `confirmed` and `rejected`.

## Source provenance

- `source_document_id` is optional at this stage. When supplied, the source document must belong to the same project.
- `source_locator_json` stores structured coordinates such as page, sheet, row, cell, paragraph or table.
- A source document referenced by a fact cannot be deleted.
- Project field-dictionary validation is not yet connected. The API currently validates the field-code shape, not membership in an institution-approved dictionary.

## Current authorization

Project reads and writes are limited to the project owner and OCTOP administrators. Project member invitations and owner/editor/reviewer/viewer roles are not implemented yet.

## Current API

- `GET /api/asset-review/projects` — list projects visible to the caller.
- `POST /api/asset-review/projects` — create a project.
- `GET /api/asset-review/projects/{project_id}` — read a project.
- `GET /api/asset-review/projects/{project_id}/facts` — list current fact versions.
- `POST /api/asset-review/projects/{project_id}/facts` — create a fact or append a revision when an existing `fact_key` is supplied.
- `POST /api/asset-review/facts/{fact_version_id}/review` — append a professional review decision.

## Safety boundaries

- Extraction proposals remain pending; they are not automatically confirmed.
- Only confirmed current facts are eligible for report rendering.
- This layer does not calculate or invent valuation conclusions, impairment conclusions, discount rates, cash-flow forecasts or other professional judgements.
