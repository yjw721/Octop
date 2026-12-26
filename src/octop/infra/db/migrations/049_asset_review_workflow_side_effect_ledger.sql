-- Durable ledger for external side effects initiated by workflow nodes.
CREATE TABLE IF NOT EXISTS asset_review_workflow_side_effects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  effect_id TEXT NOT NULL UNIQUE,
  run_id TEXT NOT NULL REFERENCES asset_review_workflow_runs(run_id) ON DELETE RESTRICT,
  node_execution_id TEXT NOT NULL REFERENCES asset_review_workflow_nodes(node_execution_id) ON DELETE RESTRICT,
  effect_key TEXT NOT NULL,
  effect_type TEXT NOT NULL,
  provider_ref TEXT NOT NULL,
  provider_idempotency_key TEXT NOT NULL,
  request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
  status TEXT NOT NULL DEFAULT 'prepared'
    CHECK (status IN ('prepared', 'submitted', 'succeeded', 'failed', 'unknown')),
  external_reference TEXT NOT NULL DEFAULT '',
  response_sha256 TEXT NOT NULL DEFAULT '',
  error_category TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(node_execution_id, effect_key),
  UNIQUE(provider_ref, provider_idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_workflow_side_effects_run
  ON asset_review_workflow_side_effects(run_id, created_at);
CREATE INDEX IF NOT EXISTS idx_asset_review_workflow_side_effects_status
  ON asset_review_workflow_side_effects(status, updated_at);
CREATE TABLE IF NOT EXISTS asset_review_workflow_side_effect_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  effect_id TEXT NOT NULL REFERENCES asset_review_workflow_side_effects(effect_id) ON DELETE RESTRICT,
  run_id TEXT NOT NULL REFERENCES asset_review_workflow_runs(run_id) ON DELETE RESTRICT,
  node_execution_id TEXT NOT NULL REFERENCES asset_review_workflow_nodes(node_execution_id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL
    CHECK (event_type IN ('prepared', 'submitted', 'succeeded', 'failed', 'unknown')),
  actor TEXT NOT NULL DEFAULT 'system',
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_workflow_side_effect_events_effect
  ON asset_review_workflow_side_effect_events(effect_id, id);
UPDATE _schema_version SET version = 49;
