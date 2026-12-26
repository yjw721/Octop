-- Persist immutable model pricing snapshots and estimated invocation costs.
ALTER TABLE asset_review_model_invocations ADD COLUMN cached_input_tokens INTEGER;
ALTER TABLE asset_review_model_invocations ADD COLUMN pricing_version TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_model_invocations ADD COLUMN pricing_currency TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_model_invocations ADD COLUMN pricing_snapshot_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE asset_review_model_invocations ADD COLUMN pricing_effective_at INTEGER;
ALTER TABLE asset_review_model_invocations ADD COLUMN input_cost TEXT;
ALTER TABLE asset_review_model_invocations ADD COLUMN output_cost TEXT;
ALTER TABLE asset_review_model_invocations ADD COLUMN cached_input_cost TEXT;
ALTER TABLE asset_review_model_invocations ADD COLUMN total_cost TEXT;
ALTER TABLE asset_review_model_invocations ADD COLUMN pricing_status TEXT NOT NULL DEFAULT 'not_estimated'
  CHECK (pricing_status IN ('estimated', 'usage_incomplete', 'pricing_unavailable', 'not_estimated'));
CREATE INDEX IF NOT EXISTS idx_asset_review_model_invocations_cost
  ON asset_review_model_invocations(project_id, pricing_currency, pricing_version, created_at DESC);
UPDATE _schema_version SET version = 50;
