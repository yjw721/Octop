-- Configurable SLA reminders/escalations and durable notification outbox.
CREATE TABLE asset_review_billing_sla_notification_rules (
  rule_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  task_type TEXT NOT NULL CHECK (length(trim(task_type)) > 0),
  trigger_type TEXT NOT NULL CHECK (trigger_type IN ('before_due', 'after_due')),
  threshold_seconds BIGINT NOT NULL CHECK ((trigger_type = 'before_due' AND threshold_seconds > 0) OR (trigger_type = 'after_due' AND threshold_seconds >= 0)),
  escalation_level INTEGER NOT NULL DEFAULT 0 CHECK (escalation_level >= 0),
  recipient_strategy TEXT NOT NULL CHECK (recipient_strategy IN ('assignee', 'project_owner', 'project_role', 'explicit_user')),
  recipient_role TEXT,
  recipient_user_id BIGINT REFERENCES users(id),
  channel_key TEXT NOT NULL CHECK (length(trim(channel_key)) > 0),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  config_json TEXT NOT NULL DEFAULT '{}',
  created_by BIGINT NOT NULL REFERENCES users(id),
  created_at BIGINT NOT NULL,
  updated_at BIGINT NOT NULL,
  UNIQUE(project_id, rule_id),
  CHECK ((recipient_strategy = 'project_role' AND recipient_role IS NOT NULL AND length(trim(recipient_role)) > 0)
      OR (recipient_strategy <> 'project_role' AND recipient_role IS NULL)),
  CHECK ((recipient_strategy = 'explicit_user' AND recipient_user_id IS NOT NULL)
      OR (recipient_strategy <> 'explicit_user' AND recipient_user_id IS NULL))
);
CREATE INDEX idx_asset_review_billing_sla_notification_rules
  ON asset_review_billing_sla_notification_rules(project_id, enabled, task_type, trigger_type, threshold_seconds);

CREATE TABLE asset_review_billing_sla_notification_rule_revisions (
  revision_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  rule_id TEXT NOT NULL,
  revision_number INTEGER NOT NULL CHECK (revision_number > 0),
  snapshot_json TEXT NOT NULL,
  action TEXT NOT NULL CHECK (action IN ('created', 'updated', 'enabled', 'disabled')),
  actor_user_id BIGINT NOT NULL REFERENCES users(id),
  created_at BIGINT NOT NULL,
  UNIQUE(project_id, rule_id, revision_number),
  FOREIGN KEY(project_id, rule_id)
    REFERENCES asset_review_billing_sla_notification_rules(project_id, rule_id) ON DELETE RESTRICT
);
CREATE INDEX idx_asset_review_billing_sla_notification_rule_revisions
  ON asset_review_billing_sla_notification_rule_revisions(project_id, rule_id, revision_number DESC);
CREATE TRIGGER trg_asset_review_billing_sla_notification_rule_revisions_no_update
  BEFORE UPDATE ON asset_review_billing_sla_notification_rule_revisions
  BEGIN SELECT RAISE(ABORT, 'billing SLA notification rule revisions are immutable'); END;
CREATE TRIGGER trg_asset_review_billing_sla_notification_rule_revisions_no_delete
  BEFORE DELETE ON asset_review_billing_sla_notification_rule_revisions
  BEGIN SELECT RAISE(ABORT, 'billing SLA notification rule revisions are immutable'); END;

CREATE TABLE asset_review_billing_notification_outbox (
  notification_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  task_id TEXT NOT NULL,
  rule_id TEXT NOT NULL,
  task_due_at BIGINT NOT NULL,
  recipient_user_id BIGINT REFERENCES users(id),
  channel_key TEXT NOT NULL CHECK (length(trim(channel_key)) > 0),
  dedupe_key TEXT NOT NULL UNIQUE,
  payload_json TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending', 'processing', 'sent', 'failed', 'dead', 'cancelled')),
  attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
  available_at BIGINT NOT NULL,
  lease_owner TEXT,
  lease_expires_at BIGINT,
  last_error TEXT,
  created_at BIGINT NOT NULL,
  updated_at BIGINT NOT NULL,
  sent_at BIGINT,
  UNIQUE(project_id, notification_id),
  FOREIGN KEY(project_id, task_id)
    REFERENCES asset_review_billing_review_tasks(project_id, task_id) ON DELETE CASCADE,
  FOREIGN KEY(project_id, rule_id)
    REFERENCES asset_review_billing_sla_notification_rules(project_id, rule_id) ON DELETE RESTRICT,
  CHECK ((status = 'processing' AND lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)
      OR (status <> 'processing' AND lease_owner IS NULL AND lease_expires_at IS NULL)),
  CHECK ((status = 'sent' AND sent_at IS NOT NULL) OR (status <> 'sent' AND sent_at IS NULL))
);
CREATE INDEX idx_asset_review_billing_notification_outbox_ready
  ON asset_review_billing_notification_outbox(status, available_at, lease_expires_at, created_at);
CREATE INDEX idx_asset_review_billing_notification_outbox_project
  ON asset_review_billing_notification_outbox(project_id, task_id, created_at DESC);

CREATE TABLE asset_review_billing_notification_events (
  event_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  notification_id TEXT NOT NULL,
  event_type TEXT NOT NULL CHECK (event_type IN ('queued', 'claimed', 'delivered', 'failed', 'retried', 'dead_lettered', 'cancelled')),
  attempt_number INTEGER NOT NULL CHECK (attempt_number >= 0),
  worker_id TEXT,
  detail_json TEXT NOT NULL DEFAULT '{}',
  created_at BIGINT NOT NULL,
  FOREIGN KEY(project_id, notification_id)
    REFERENCES asset_review_billing_notification_outbox(project_id, notification_id) ON DELETE RESTRICT
);
CREATE INDEX idx_asset_review_billing_notification_events
  ON asset_review_billing_notification_events(project_id, notification_id, created_at, event_id);
CREATE TRIGGER trg_asset_review_billing_notification_events_no_update
  BEFORE UPDATE ON asset_review_billing_notification_events
  BEGIN SELECT RAISE(ABORT, 'billing notification events are immutable'); END;
CREATE TRIGGER trg_asset_review_billing_notification_events_no_delete
  BEFORE DELETE ON asset_review_billing_notification_events
  BEGIN SELECT RAISE(ABORT, 'billing notification events are immutable'); END;
UPDATE _schema_version SET version = 65;
