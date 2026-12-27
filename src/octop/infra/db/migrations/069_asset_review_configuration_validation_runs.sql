-- Preserve immutable configuration validation evidence for gated publication.
CREATE TABLE IF NOT EXISTS asset_review_configuration_validation_runs (
  validation_id TEXT PRIMARY KEY,
  revision_id TEXT NOT NULL REFERENCES asset_review_configuration_revisions(revision_id),
  configuration_sha256 TEXT NOT NULL CHECK (length(configuration_sha256) = 64),
  validator_version TEXT NOT NULL CHECK (length(trim(validator_version)) > 0),
  status TEXT NOT NULL CHECK (status IN ('passed', 'failed')),
  diagnostics_json TEXT NOT NULL DEFAULT '[]',
  executed_by BIGINT NOT NULL,
  executed_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_configuration_validation_revision
  ON asset_review_configuration_validation_runs(revision_id, executed_at DESC, validation_id DESC);

CREATE TRIGGER IF NOT EXISTS trg_asset_review_configuration_validation_runs_no_update
BEFORE UPDATE ON asset_review_configuration_validation_runs
BEGIN SELECT RAISE(ABORT, 'configuration audit records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_asset_review_configuration_validation_runs_no_delete
BEFORE DELETE ON asset_review_configuration_validation_runs
BEGIN SELECT RAISE(ABORT, 'configuration audit records are immutable'); END;

UPDATE _schema_version SET version = 69;
