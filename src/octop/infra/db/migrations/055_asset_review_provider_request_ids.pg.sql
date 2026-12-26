-- Persist provider-issued request identifiers for auditable billing reconciliation.
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS provider_request_id TEXT;
CREATE INDEX IF NOT EXISTS idx_asset_review_model_invocations_provider_request
  ON asset_review_model_invocations(project_id, provider_request_id, created_at DESC);
UPDATE _schema_version SET version = 55;
