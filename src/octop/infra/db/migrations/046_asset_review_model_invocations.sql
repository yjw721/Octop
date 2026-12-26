-- Auditable model invocation metadata; prompts and model responses are never stored.
CREATE TABLE IF NOT EXISTS asset_review_model_invocations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  invocation_id TEXT NOT NULL UNIQUE,
  project_id TEXT REFERENCES asset_review_projects(project_id) ON DELETE RESTRICT,
  report_id TEXT REFERENCES asset_review_reports(report_id) ON DELETE RESTRICT,
  workflow_run_id TEXT REFERENCES asset_review_workflow_runs(run_id) ON DELETE RESTRICT,
  node_execution_id TEXT REFERENCES asset_review_workflow_nodes(node_execution_id) ON DELETE RESTRICT,
  actor_user_id INTEGER REFERENCES users(id) ON DELETE RESTRICT,
  model_ref TEXT NOT NULL,
  operation TEXT NOT NULL,
  prompt_version TEXT NOT NULL DEFAULT '',
  prompt_sha256 TEXT NOT NULL DEFAULT '',
  response_sha256 TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK (status IN ('succeeded', 'failed', 'timed_out')),
  latency_ms INTEGER NOT NULL CHECK (latency_ms >= 0),
  input_tokens INTEGER,
  output_tokens INTEGER,
  total_tokens INTEGER,
  error_category TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  finished_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_model_invocations_project
  ON asset_review_model_invocations(project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_asset_review_model_invocations_report
  ON asset_review_model_invocations(report_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_asset_review_model_invocations_model
  ON asset_review_model_invocations(model_ref, created_at DESC);
UPDATE _schema_version SET version = 46;
