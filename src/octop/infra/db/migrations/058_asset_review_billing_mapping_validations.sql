CREATE TABLE asset_review_billing_mapping_validations (
  validation_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  mapping_id TEXT NOT NULL REFERENCES asset_review_billing_mapping_profiles(mapping_id) ON DELETE RESTRICT,
  source_filename TEXT NOT NULL,
  source_sha256 TEXT NOT NULL,
  validation_status TEXT NOT NULL CHECK (validation_status IN ('passed', 'failed')),
  record_count INTEGER NOT NULL,
  valid_count INTEGER NOT NULL,
  invalid_count INTEGER NOT NULL,
  result_json TEXT NOT NULL,
  actor_user_id INTEGER NOT NULL,
  created_at BIGINT NOT NULL
);
CREATE INDEX idx_asset_review_billing_mapping_validations_latest
  ON asset_review_billing_mapping_validations(project_id, mapping_id, created_at DESC);
CREATE TRIGGER trg_asset_review_billing_mapping_validations_no_update
BEFORE UPDATE ON asset_review_billing_mapping_validations
BEGIN
  SELECT RAISE(ABORT, 'billing mapping validations are immutable');
END;
CREATE TRIGGER trg_asset_review_billing_mapping_validations_no_delete
BEFORE DELETE ON asset_review_billing_mapping_validations
BEGIN
  SELECT RAISE(ABORT, 'billing mapping validations are immutable');
END;
UPDATE _schema_version SET version = 58;
