-- Configurable project model-cost budgets; amounts are currency-specific.
CREATE TABLE IF NOT EXISTS asset_review_model_budgets (
  budget_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  currency TEXT NOT NULL CHECK (length(currency) = 3 AND currency = upper(currency)),
  budget_amount TEXT NOT NULL,
  period_start BIGINT NOT NULL,
  period_end BIGINT NOT NULL,
  alert_thresholds_json TEXT NOT NULL,
  enabled BOOLEAN NOT NULL DEFAULT TRUE,
  created_by BIGINT NOT NULL,
  created_at BIGINT NOT NULL,
  updated_at BIGINT NOT NULL,
  CHECK (period_start < period_end)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_model_budgets_project_period
  ON asset_review_model_budgets(project_id, currency, period_start, period_end);
UPDATE _schema_version SET version = 51;
