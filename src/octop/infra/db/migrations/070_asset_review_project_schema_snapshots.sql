-- Pin the exact schema contract used by each project configuration binding.
ALTER TABLE asset_review_project_config_bindings
  ADD COLUMN schema_revision_id TEXT
  REFERENCES asset_review_configuration_revisions(revision_id);
ALTER TABLE asset_review_project_config_bindings
  ADD COLUMN schema_snapshot_json TEXT;
ALTER TABLE asset_review_project_config_bindings
  ADD COLUMN schema_sha256 TEXT;
ALTER TABLE asset_review_project_config_bindings
  ADD COLUMN validation_run_id TEXT
  REFERENCES asset_review_configuration_validation_runs(validation_id);
CREATE INDEX IF NOT EXISTS idx_asset_review_project_config_schema_revision
  ON asset_review_project_config_bindings(schema_revision_id);
CREATE INDEX IF NOT EXISTS idx_asset_review_project_config_validation_run
  ON asset_review_project_config_bindings(validation_run_id);
UPDATE _schema_version SET version = 70;
