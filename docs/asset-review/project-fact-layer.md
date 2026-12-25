# Project Fact Layer — Slice 6

## Purpose
The Project Fact Layer is the governed data boundary between uploaded source documents and report-writing/review agents. It stores normalized project facts separately from OCTOP agent runtime state.

## Fact identity and versioning
- `fact_key` is a project-scoped stable identity supplied by the caller. It can encode the business subject and metric dimension without hardcoding an asset category.
- `field_code` must already exist in the project's versioned data dictionary.
- A new fact for an existing key creates a new immutable version and marks the former version as non-current.
- Every fact references a source document belonging to the same project and stores a structured source locator (page, sheet, cell, paragraph, table, etc.).

## Review lifecycle
New facts start as `pending`. An authorized project owner/editor can set the current version to `confirmed`, `rejected`, or back to `pending`. Confirmation is explicit; extraction confidence is metadata and never substitutes for professional confirmation.

## API
- `GET /api/asset-review/v1/projects/{project_id}/facts` — current facts, optional status and field-code filters.
- `POST /api/asset-review/v1/projects/{project_id}/facts` — create a fact version.
- `PATCH /api/asset-review/v1/projects/{project_id}/facts/{fact_id}/review` — review the current fact.

## Safety and data integrity
- Project membership and editor/owner write access are enforced by the repository.
- Field codes and source document IDs are validated within the same project.
- Fact history is retained; only the current pointer changes.
- No LLM-generated value is auto-confirmed. No valuation calculation, impairment conclusion, discount rate or forecast is inferred by this layer.
