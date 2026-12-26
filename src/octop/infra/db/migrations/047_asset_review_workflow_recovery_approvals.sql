-- Operator review requests and append-only decisions for DAG recovery analysis.
CREATE TABLE IF NOT EXISTS asset_review_workflow_recovery_approvals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  approval_id TEXT NOT NULL UNIQUE,
  run_id TEXT NOT NULL REFERENCES asset_review_workflow_runs(run_id) ON DELETE RESTRICT,
  requested_by INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
  requested_at INTEGER NOT NULL,
  rationale TEXT NOT NULL,
  analysis_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'approved', 'rejected')),
  decided_by INTEGER REFERENCES users(id) ON DELETE RESTRICT,
  decided_at INTEGER,
  decision_comment TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL,
  CHECK (
    (status = 'pending' AND decided_by IS NULL AND decided_at IS NULL)
    OR (status IN ('approved', 'rejected') AND decided_by IS NOT NULL AND decided_at IS NOT NULL)
  )
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_asset_review_recovery_approval_pending
  ON asset_review_workflow_recovery_approvals(run_id) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_asset_review_recovery_approval_project
  ON asset_review_workflow_recovery_approvals(run_id, requested_at DESC);
CREATE TABLE IF NOT EXISTS asset_review_workflow_recovery_approval_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  approval_id TEXT NOT NULL REFERENCES asset_review_workflow_recovery_approvals(approval_id) ON DELETE RESTRICT,
  run_id TEXT NOT NULL REFERENCES asset_review_workflow_runs(run_id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL CHECK (event_type IN ('requested', 'approved', 'rejected')),
  actor_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
  comment TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_recovery_approval_events
  ON asset_review_workflow_recovery_approval_events(approval_id, id);
UPDATE _schema_version SET version = 47;
