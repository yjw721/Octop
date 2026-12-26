ALTER TABLE asset_review_billing_imports ADD COLUMN source_sheet_name TEXT NOT NULL DEFAULT '';
CREATE INDEX idx_asset_review_billing_imports_source_sheet
  ON asset_review_billing_imports(project_id, provider_key, source_sha256, mapping_version, source_sheet_name);
CREATE TABLE asset_review_billing_import_batches (
  batch_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  mapping_id TEXT NOT NULL REFERENCES asset_review_billing_mapping_profiles(mapping_id) ON DELETE RESTRICT,
  status TEXT NOT NULL CHECK (status IN ('pending', 'processing', 'completed', 'partial', 'failed')),
  total_files INTEGER NOT NULL CHECK (total_files > 0),
  succeeded_files INTEGER NOT NULL DEFAULT 0 CHECK (succeeded_files >= 0),
  failed_files INTEGER NOT NULL DEFAULT 0 CHECK (failed_files >= 0),
  created_by INTEGER NOT NULL,
  created_at BIGINT NOT NULL,
  updated_at BIGINT NOT NULL
);
CREATE INDEX idx_asset_review_billing_import_batches_project
  ON asset_review_billing_import_batches(project_id, created_at DESC);
CREATE TABLE asset_review_billing_import_batch_items (
  batch_item_id TEXT PRIMARY KEY,
  batch_id TEXT NOT NULL REFERENCES asset_review_billing_import_batches(batch_id) ON DELETE CASCADE,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  item_index INTEGER NOT NULL CHECK (item_index >= 0),
  source_filename TEXT NOT NULL,
  source_sheet_name TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK (status IN ('pending', 'processing', 'succeeded', 'failed')),
  source_sha256 TEXT,
  import_id TEXT REFERENCES asset_review_billing_imports(import_id) ON DELETE SET NULL,
  parsed_record_count INTEGER,
  error_message TEXT NOT NULL DEFAULT '',
  attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
  created_at BIGINT NOT NULL,
  updated_at BIGINT NOT NULL,
  UNIQUE(batch_id, item_index)
);
CREATE INDEX idx_asset_review_billing_import_batch_items_status
  ON asset_review_billing_import_batch_items(batch_id, status, item_index);
UPDATE _schema_version SET version = 59;
