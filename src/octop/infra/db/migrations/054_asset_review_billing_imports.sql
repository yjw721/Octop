-- Configurable provider billing mappings and project-scoped import staging.
CREATE TABLE asset_review_billing_mapping_profiles (
  mapping_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  provider_key TEXT NOT NULL,
  mapping_version TEXT NOT NULL,
  mapping_json TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  created_by INTEGER NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE (project_id, provider_key, mapping_version)
);
CREATE INDEX idx_asset_review_billing_mappings_project
  ON asset_review_billing_mapping_profiles(project_id, provider_key, enabled);
CREATE TABLE asset_review_billing_imports (
  import_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  mapping_id TEXT NOT NULL REFERENCES asset_review_billing_mapping_profiles(mapping_id),
  provider_key TEXT NOT NULL,
  mapping_version TEXT NOT NULL,
  source_filename TEXT NOT NULL,
  source_sha256 TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('staged', 'reconciled', 'accepted', 'rejected')),
  record_count INTEGER NOT NULL,
  valid_count INTEGER NOT NULL,
  invalid_count INTEGER NOT NULL,
  imported_by INTEGER NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE (project_id, provider_key, source_sha256, mapping_version)
);
CREATE INDEX idx_asset_review_billing_imports_project
  ON asset_review_billing_imports(project_id, created_at DESC, import_id);
CREATE TABLE asset_review_billing_import_lines (
  line_id TEXT PRIMARY KEY,
  import_id TEXT NOT NULL REFERENCES asset_review_billing_imports(import_id) ON DELETE CASCADE,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  record_index INTEGER NOT NULL,
  external_record_key TEXT NOT NULL,
  provider_request_id TEXT,
  model_ref TEXT,
  operation TEXT,
  occurred_at INTEGER,
  currency TEXT,
  amount TEXT,
  input_tokens INTEGER,
  output_tokens INTEGER,
  raw_record_json TEXT NOT NULL,
  normalized_record_json TEXT NOT NULL,
  validation_errors_json TEXT NOT NULL DEFAULT '[]',
  match_status TEXT NOT NULL DEFAULT 'pending' CHECK (match_status IN ('pending', 'matched', 'ambiguous', 'unmatched', 'mismatch', 'ignored')),
  matched_invocation_id TEXT REFERENCES asset_review_model_invocations(invocation_id) ON DELETE SET NULL,
  discrepancy_json TEXT NOT NULL DEFAULT '{}',
  created_at INTEGER NOT NULL,
  UNIQUE (import_id, record_index),
  UNIQUE (import_id, external_record_key)
);
CREATE INDEX idx_asset_review_billing_lines_import
  ON asset_review_billing_import_lines(project_id, import_id, record_index);
CREATE INDEX idx_asset_review_billing_lines_match
  ON asset_review_billing_import_lines(project_id, match_status, occurred_at);
UPDATE _schema_version SET version = 54;
