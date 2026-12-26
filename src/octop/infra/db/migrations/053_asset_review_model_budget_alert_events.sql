-- Idempotent, project-scoped model budget alert events and append-only status history.
CREATE TABLE asset_review_model_budget_alert_events (
  event_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  budget_id TEXT NOT NULL,
  event_key TEXT NOT NULL,
  event_type TEXT NOT NULL CHECK (event_type IN ('threshold_reached', 'over_budget')),
  threshold_percent REAL,
  currency TEXT NOT NULL,
  budget_amount TEXT NOT NULL,
  consumed_amount TEXT NOT NULL,
  consumption_percent REAL NOT NULL,
  period_start INTEGER NOT NULL,
  period_end INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'closed')),
  observed_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  updated_by INTEGER,
  UNIQUE (project_id, event_key)
);
CREATE INDEX idx_asset_review_budget_alert_events_project
  ON asset_review_model_budget_alert_events(project_id, observed_at DESC, event_id);
CREATE INDEX idx_asset_review_budget_alert_events_status
  ON asset_review_model_budget_alert_events(project_id, status, observed_at DESC);
CREATE TABLE asset_review_model_budget_alert_event_history (
  history_id TEXT PRIMARY KEY,
  event_id TEXT NOT NULL REFERENCES asset_review_model_budget_alert_events(event_id) ON DELETE CASCADE,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  actor_user_id INTEGER NOT NULL,
  action TEXT NOT NULL CHECK (action IN ('acknowledged', 'closed', 'reopened')),
  comment TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX idx_asset_review_budget_alert_event_history_event
  ON asset_review_model_budget_alert_event_history(project_id, event_id, created_at DESC);
UPDATE _schema_version SET version = 53;
