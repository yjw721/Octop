# Slice 8–12 implementation notes

## Slice 8 — Native fact workbench foundation

Implemented:
- OCTOP Dashboard first-level sidebar entry and `/asset-review/*` route.
- Project list/create UI.
- Manual project fact entry, current-fact listing and professional confirm/reject controls.
- SQLite/PostgreSQL migrations `033_asset_review_core` and `034_asset_review_documents`.
- Owner/admin-scoped project API and append-only fact review history.

Not implemented:
- Project member collaboration and role-based access.
- Dictionary-backed field-code validation, fact edit UI, conflict resolution UI and comprehensive audit browsing.

## Slice 9 — Project document upload and extraction

Implemented:
- Project-scoped upload, list, download, parse, extracted-text preview and delete endpoints/UI.
- Private local storage with owner-only filesystem permissions and SHA-256 verification on download.
- Configurable storage root through `OCTOP_ASSET_REVIEW_STORAGE_DIR`; Docker Compose defaults to the persistent `/data/.octop/asset-review/documents` directory.
- Extraction from PDF, DOCX, XLSX/XLSM, CSV, TXT and Markdown. Blocks retain page, paragraph, table row, sheet/row/cell or line locators.

Not implemented:
- OCR for image-only documents, background workers, retry scheduling, parse concurrency control and shared object storage for multi-instance deployments.

## Slice 10 — Conflict detection core

`detect_fact_conflicts` groups current facts by field code, subject and period. Numeric values are normalized before comparison. Divergent values are returned for professional resolution; the system does not choose a source or value automatically.

Not yet connected to a conflict API or a dedicated conflict-resolution workbench.

## Slice 11 — Chapter assembly core

`assemble_report_context` accepts chapter definitions and field-code lists as configuration. Only confirmed current facts are included by default. Missing field codes and excluded unconfirmed fact counts are explicit.

Not yet connected to a template-version repository or chapter-configuration UI.

## Slice 12 — DOCX rendering core

`build_render_values` filters to confirmed current facts. `render_docx_template` uses an explicit placeholder-to-field-code mapping to fill DOCX body paragraphs, tables, headers and footers. Unknown or unmapped placeholders remain visible for validation.

Not yet connected to report-version persistence, generated-file storage/download or the end-to-end report lifecycle.

## Professional-data safeguards

- Extraction confidence is metadata and never substitutes for appraisal professional confirmation.
- Pending and rejected facts are excluded from report values.
- Template placeholders, aliases, chapter structures and field mappings remain configuration-driven.
- No valuation conclusion, impairment conclusion, discount rate, forecast or other professional judgement is calculated or invented.
