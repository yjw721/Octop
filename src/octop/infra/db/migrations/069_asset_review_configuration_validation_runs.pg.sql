-- Preserve immutable configuration validation evidence for gated publication.
CREATE TABLE IF NOT EXISTS asset_review_configuration_validation_runs (
  validation_id TEXT PRIMARY KEY,
  revision_id TEXT NOT NULL REFERENCES asset_review_configuration_revisions(revision_id),
  configuration_sha256 TEXT NOT NULL CHECK (length(configuration_sha256) = 64),
  validator_version TEXT NOT NULL CHECK (length(trim(validator_version)) > 0),
  status TEXT NOT NULL CHECK (status IN ('passed', 'failed')),
  diagnostics_json JSONB NOT NULL DEFAULT '[]'::jsonb,
  executed_by BIGINT NOT NULL,
  executed_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_configuration_validation_revision
  ON asset_review_configuration_validation_runs(revision_id, executed_at DESC, validation_id DESC);

DROP TRIGGER IF EXISTS trg_asset_review_configuration_validation_runs_immutable
  ON asset_review_configuration_validation_runs;
CREATE TRIGGER trg_asset_review_configuration_validation_runs_immutable
BEFORE UPDATE OR DELETE ON asset_review_configuration_validation_runs
FOR EACH ROW EXECUTE FUNCTION asset_review_reject_configuration_mutation();
