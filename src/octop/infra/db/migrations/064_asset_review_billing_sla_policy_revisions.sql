-- Append-only version history for project-configured billing review SLA policies.
CREATE TABLE asset_review_billing_sla_policy_revisions (
  revision_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  policy_id TEXT NOT NULL,
  task_type TEXT NOT NULL,
  duration_seconds BIGINT NOT NULL,
  enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
  action TEXT NOT NULL CHECK (action IN ('created', 'updated', 'enabled', 'disabled')),
  actor_user_id BIGINT NOT NULL REFERENCES users(id),
  created_at BIGINT NOT NULL,
  FOREIGN KEY(project_id, policy_id)
    REFERENCES asset_review_billing_sla_policies(project_id, policy_id) ON DELETE RESTRICT
);
CREATE INDEX idx_asset_review_billing_sla_policy_revisions
  ON asset_review_billing_sla_policy_revisions(project_id, policy_id, created_at DESC);
CREATE TRIGGER trg_asset_review_billing_sla_policy_revisions_no_update
  BEFORE UPDATE ON asset_review_billing_sla_policy_revisions
  BEGIN SELECT RAISE(ABORT, 'billing SLA policy revisions are immutable'); END;
CREATE TRIGGER trg_asset_review_billing_sla_policy_revisions_no_delete
  BEFORE DELETE ON asset_review_billing_sla_policy_revisions
  BEGIN SELECT RAISE(ABORT, 'billing SLA policy revisions are immutable'); END;
UPDATE _schema_version SET version = 64;
