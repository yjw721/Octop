-- Configurable billing review SLA policies and auditable deadline extensions.
ALTER TABLE asset_review_billing_review_tasks ADD COLUMN task_type TEXT;
ALTER TABLE asset_review_billing_review_tasks ADD COLUMN sla_policy_id TEXT;
ALTER TABLE asset_review_billing_review_tasks ADD COLUMN due_at BIGINT;
CREATE UNIQUE INDEX uq_asset_review_billing_review_tasks_project_task
  ON asset_review_billing_review_tasks(project_id, task_id);
CREATE INDEX idx_asset_review_billing_review_tasks_due
  ON asset_review_billing_review_tasks(project_id, due_at, status);

CREATE TABLE asset_review_billing_sla_policies (
  policy_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  task_type TEXT NOT NULL CHECK (length(trim(task_type)) > 0),
  duration_seconds BIGINT NOT NULL CHECK (duration_seconds > 0),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  created_by BIGINT NOT NULL REFERENCES users(id),
  created_at BIGINT NOT NULL,
  updated_at BIGINT NOT NULL,
  UNIQUE(project_id, policy_id),
  UNIQUE(project_id, task_type)
);
CREATE INDEX idx_asset_review_billing_sla_policies_project
  ON asset_review_billing_sla_policies(project_id, enabled, task_type);

CREATE TABLE asset_review_billing_task_extension_requests (
  request_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  task_id TEXT NOT NULL,
  requested_by BIGINT NOT NULL REFERENCES users(id),
  current_due_at BIGINT,
  requested_due_at BIGINT NOT NULL,
  rationale TEXT NOT NULL CHECK (length(trim(rationale)) > 0),
  status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
  decided_by BIGINT REFERENCES users(id),
  decision_comment TEXT NOT NULL DEFAULT '',
  created_at BIGINT NOT NULL,
  decided_at BIGINT,
  UNIQUE(project_id, task_id, request_id),
  FOREIGN KEY(project_id, task_id)
    REFERENCES asset_review_billing_review_tasks(project_id, task_id) ON DELETE CASCADE,
  CHECK (requested_due_at > COALESCE(current_due_at, 0)),
  CHECK (
    (status = 'pending' AND decided_by IS NULL AND decided_at IS NULL)
    OR (status IN ('approved', 'rejected') AND decided_by IS NOT NULL AND decided_at IS NOT NULL)
  )
);
CREATE UNIQUE INDEX uq_asset_review_billing_task_pending_extension
  ON asset_review_billing_task_extension_requests(project_id, task_id)
  WHERE status = 'pending';
CREATE INDEX idx_asset_review_billing_task_extensions
  ON asset_review_billing_task_extension_requests(project_id, task_id, created_at DESC);

CREATE TABLE asset_review_billing_task_extension_events (
  event_id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  task_id TEXT NOT NULL,
  actor_user_id BIGINT NOT NULL REFERENCES users(id),
  event_type TEXT NOT NULL CHECK (event_type IN ('requested', 'approved', 'rejected')),
  from_due_at BIGINT,
  to_due_at BIGINT NOT NULL,
  comment TEXT NOT NULL DEFAULT '',
  created_at BIGINT NOT NULL,
  FOREIGN KEY(project_id, task_id)
    REFERENCES asset_review_billing_review_tasks(project_id, task_id) ON DELETE CASCADE,
  FOREIGN KEY(project_id, task_id, request_id)
    REFERENCES asset_review_billing_task_extension_requests(project_id, task_id, request_id) ON DELETE RESTRICT
);
CREATE INDEX idx_asset_review_billing_task_extension_events
  ON asset_review_billing_task_extension_events(project_id, task_id, created_at DESC);
CREATE TRIGGER trg_asset_review_billing_task_extension_events_no_update
  BEFORE UPDATE ON asset_review_billing_task_extension_events
  BEGIN SELECT RAISE(ABORT, 'billing task extension events are immutable'); END;
CREATE TRIGGER trg_asset_review_billing_task_extension_events_no_delete
  BEFORE DELETE ON asset_review_billing_task_extension_events
  BEGIN SELECT RAISE(ABORT, 'billing task extension events are immutable'); END;
UPDATE _schema_version SET version = 63;
