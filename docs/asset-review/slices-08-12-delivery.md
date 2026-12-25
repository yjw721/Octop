# Slice 8–12 implementation notes

## Slice 8 — Fact workbench contract
The existing project-fact API is the canonical backend contract for listing current facts, creating immutable versions and recording professional review. A dashboard workbench must call these APIs and keep project membership and write permissions server-enforced. No browser-local copy is authoritative.

## Slice 9 — Document extraction core
`extract_source_blocks(filename, content)` extracts source blocks from PDF, DOCX, XLSX/XLSM, CSV and text-like files. Every block carries a page, paragraph, table-row, sheet/row/cell or line locator. `propose_field_matches` uses configured dictionary aliases; suggestions remain pending and are never silently persisted as confirmed facts.

## Slice 10 — Conflict detection core
`detect_fact_conflicts` groups current facts by field code, subject and period. Numeric values are normalized before comparison. Divergent values are returned for professional resolution; the system does not choose a source or value automatically.

## Slice 11 — Chapter assembly core
`assemble_report_context` accepts chapter definitions and field-code lists as configuration. Only confirmed current facts are included by default. Missing field codes and excluded unconfirmed fact counts are explicit.

## Slice 12 — DOCX rendering core
`build_render_values` filters to confirmed current facts. `render_docx_template` uses a configured placeholder-to-field-code mapping to fill DOCX body paragraphs, tables, headers and footers. Unknown or unmapped placeholders remain unchanged and therefore visible for subsequent validation.

## Safety boundaries
- No valuation conclusion, impairment conclusion, discount rate, forecast or other professional judgement is calculated or invented.
- Extraction confidence is metadata and never substitutes for appraisal professional confirmation.
- Pending and rejected facts are excluded from report values.
- Template placeholders, aliases, chapter structures and field mappings remain configuration-driven.

## Integration status
The extraction, conflict, chapter assembly and DOCX rendering functions are implemented as a reusable service module with unit tests authored. They are not yet connected to a persistent project-fact repository or user-facing endpoints. The earlier experimental fact repository/API/migration files were removed because the corresponding project/document schema and repository modules were not present in the verified branch tree; retaining those unintegrated files would create an unsafe migration/runtime dependency. Python tests, dependency checks and frontend build have not been executed.
