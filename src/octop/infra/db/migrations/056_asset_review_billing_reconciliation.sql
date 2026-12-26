-- Auditable, project-scoped provider billing reconciliation decisions.
CREATE TABLE asset_review_billing_reconciliation_events (
  event_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  import_id TEXT NOT NULL REFERENCES asset_review_billing_imports(import_id) ON DELETE CASCADE,
  line_id TEXT NOT NULL REFERENCES asset_review_billing_import_lines(line_id) ON DELETE CASCADE,
  event_type TEXT NOT NULL,
  from_status TEXT NOT NULL,
  to_status TEXT NOT NULL,
  invocation_id TEXT REFERENCES asset_review_model_invocations(invocation_id) ON DELETE SET NULL,
  details_json TEXT NOT NULL DEFAULT '{}',
  actor_user_id INTEGER,
  created_at BIGINT NOT NULL
);
CREATE INDEX idx_asset_review_billing_reconciliation_events_import
  ON asset_review_billing_reconciliation_events(project_id, import_id, created_at DESC);
UPDATE _schema_version SET version = 56;
