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
  actor_user_id BIGINT NOT NULL,
  created_at BIGINT NOT NULL
);
CREATE INDEX idx_asset_review_billing_mapping_validations_latest
  ON asset_review_billing_mapping_validations(project_id, mapping_id, created_at DESC);
CREATE FUNCTION asset_review_reject_billing_mapping_validation_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'billing mapping validations are immutable'; END; $$;
CREATE TRIGGER trg_asset_review_billing_mapping_validations_immutable
BEFORE UPDATE OR DELETE ON asset_review_billing_mapping_validations
FOR EACH ROW EXECUTE FUNCTION asset_review_reject_billing_mapping_validation_mutation();
UPDATE _schema_version SET version = 58;
