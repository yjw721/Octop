-- Durable workflow runs, node executions, leases and append-only execution events.
CREATE TABLE IF NOT EXISTS asset_review_workflow_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL UNIQUE,
  workflow_id TEXT NOT NULL,
  project_id TEXT REFERENCES asset_review_projects(project_id) ON DELETE RESTRICT,
  report_id TEXT REFERENCES asset_review_reports(report_id) ON DELETE RESTRICT,
  created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
  idempotency_key TEXT,
  config_json TEXT NOT NULL,
  input_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
  created_at INTEGER NOT NULL,
  started_at INTEGER,
  finished_at INTEGER,
  updated_at INTEGER NOT NULL,
  UNIQUE(created_by, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_workflow_runs_project
  ON asset_review_workflow_runs(project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_asset_review_workflow_runs_status
  ON asset_review_workflow_runs(status, updated_at);
CREATE TABLE IF NOT EXISTS asset_review_workflow_nodes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  node_execution_id TEXT NOT NULL UNIQUE,
  run_id TEXT NOT NULL REFERENCES asset_review_workflow_runs(run_id) ON DELETE RESTRICT,
  node_id TEXT NOT NULL,
  agent_type TEXT NOT NULL,
  depends_on_json TEXT NOT NULL DEFAULT '[]',
  input_mapping_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'running', 'retry_wait', 'succeeded', 'failed', 'skipped', 'cancelled')),
  attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  max_attempts INTEGER NOT NULL DEFAULT 1 CHECK (max_attempts >= 1),
  retry_delay_seconds INTEGER NOT NULL DEFAULT 0 CHECK (retry_delay_seconds >= 0),
  timeout_seconds REAL NOT NULL,
  available_at INTEGER NOT NULL,
  lease_owner TEXT,
  lease_token TEXT,
  lease_expires_at INTEGER,
  heartbeat_at INTEGER,
  output_json TEXT NOT NULL DEFAULT '{}',
  error_text TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  started_at INTEGER,
  finished_at INTEGER,
  updated_at INTEGER NOT NULL,
  UNIQUE(run_id, node_id)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_workflow_nodes_claim
  ON asset_review_workflow_nodes(status, available_at, lease_expires_at);
CREATE INDEX IF NOT EXISTS idx_asset_review_workflow_nodes_run
  ON asset_review_workflow_nodes(run_id, id);
CREATE TABLE IF NOT EXISTS asset_review_workflow_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  run_id TEXT NOT NULL REFERENCES asset_review_workflow_runs(run_id) ON DELETE RESTRICT,
  node_execution_id TEXT REFERENCES asset_review_workflow_nodes(node_execution_id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  actor TEXT NOT NULL DEFAULT 'system',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_workflow_events_run
  ON asset_review_workflow_events(run_id, id DESC);
UPDATE _schema_version SET version = 45;
