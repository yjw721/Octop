-- Configurable project model-cost budgets; amounts are currency-specific.
CREATE TABLE asset_review_model_budgets (
  budget_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  currency TEXT NOT NULL CHECK (length(currency) = 3 AND currency = upper(currency)),
  budget_amount TEXT NOT NULL,
  period_start INTEGER NOT NULL,
  period_end INTEGER NOT NULL,
  alert_thresholds_json TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  created_by INTEGER NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  CHECK (period_start < period_end)
);
CREATE INDEX idx_asset_review_model_budgets_project_period
  ON asset_review_model_budgets(project_id, currency, period_start, period_end);
UPDATE _schema_version SET version = 51;
