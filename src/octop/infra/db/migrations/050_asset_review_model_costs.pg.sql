-- Persist immutable model pricing snapshots and estimated invocation costs.
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS cached_input_tokens BIGINT;
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS pricing_version TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS pricing_currency TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS pricing_snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS pricing_effective_at BIGINT;
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS input_cost TEXT;
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS output_cost TEXT;
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS cached_input_cost TEXT;
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS total_cost TEXT;
ALTER TABLE asset_review_model_invocations ADD COLUMN IF NOT EXISTS pricing_status TEXT NOT NULL DEFAULT 'not_estimated'
  CHECK (pricing_status IN ('estimated', 'usage_incomplete', 'pricing_unavailable', 'not_estimated'));
CREATE INDEX IF NOT EXISTS idx_asset_review_model_invocations_cost
  ON asset_review_model_invocations(project_id, pricing_currency, pricing_version, created_at DESC);
UPDATE _schema_version SET version = 50;
