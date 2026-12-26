-- Project-scoped billing review task queue with append-only task history.
CREATE TABLE asset_review_billing_review_tasks (
  task_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  import_id TEXT NOT NULL REFERENCES asset_review_billing_imports(import_id) ON DELETE CASCADE,
  line_id TEXT NOT NULL REFERENCES asset_review_billing_import_lines(line_id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'assigned', 'in_progress', 'completed', 'cancelled')),
  assigned_to INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_by INTEGER NOT NULL,
  created_at BIGINT NOT NULL,
  updated_at BIGINT NOT NULL,
  completed_at BIGINT,
  UNIQUE(project_id, line_id)
);
CREATE INDEX idx_asset_review_billing_review_tasks_project
  ON asset_review_billing_review_tasks(project_id, status, updated_at DESC);
CREATE INDEX idx_asset_review_billing_review_tasks_assignee
  ON asset_review_billing_review_tasks(project_id, assigned_to, status, updated_at DESC);
CREATE TABLE asset_review_billing_review_task_events (
  event_id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES asset_review_billing_review_tasks(task_id) ON DELETE CASCADE,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  actor_user_id INTEGER NOT NULL,
  event_type TEXT NOT NULL CHECK (event_type IN ('created', 'assigned', 'unassigned', 'status_changed')),
  from_status TEXT,
  to_status TEXT,
  from_assignee INTEGER,
  to_assignee INTEGER,
  comment TEXT NOT NULL DEFAULT '',
  created_at BIGINT NOT NULL
);
CREATE INDEX idx_asset_review_billing_review_task_events
  ON asset_review_billing_review_task_events(project_id, task_id, created_at DESC);
CREATE TRIGGER trg_asset_review_billing_review_task_events_no_update BEFORE UPDATE ON asset_review_billing_review_task_events BEGIN SELECT RAISE(ABORT, 'billing review task events are immutable'); END;
CREATE TRIGGER trg_asset_review_billing_review_task_events_no_delete BEFORE DELETE ON asset_review_billing_review_task_events BEGIN SELECT RAISE(ABORT, 'billing review task events are immutable'); END;
UPDATE _schema_version SET version = 60;
