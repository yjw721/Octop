-- Immutable model budget revision history and audit trail.
CREATE TABLE IF NOT EXISTS asset_review_model_budget_revisions (
  revision_id TEXT PRIMARY KEY,
  budget_id TEXT NOT NULL,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  actor_user_id BIGINT NOT NULL,
  action TEXT NOT NULL CHECK (action IN ('created', 'updated', 'enabled', 'disabled')),
  snapshot_json TEXT NOT NULL,
  created_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_model_budget_revisions_budget
  ON asset_review_model_budget_revisions(project_id, budget_id, created_at DESC);
UPDATE _schema_version SET version = 52;
