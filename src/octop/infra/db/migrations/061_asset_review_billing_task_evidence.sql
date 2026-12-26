-- Immutable evidence attachments for project-scoped billing review tasks.
CREATE TABLE asset_review_billing_review_task_evidence (
  evidence_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  task_id TEXT NOT NULL REFERENCES asset_review_billing_review_tasks(task_id) ON DELETE CASCADE,
  uploaded_by BIGINT NOT NULL,
  filename TEXT NOT NULL,
  media_type TEXT NOT NULL,
  byte_size BIGINT NOT NULL CHECK (byte_size > 0),
  sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
  storage_key TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  created_at BIGINT NOT NULL
);
CREATE INDEX idx_asset_review_billing_task_evidence
  ON asset_review_billing_review_task_evidence(project_id, task_id, created_at DESC);
CREATE TRIGGER trg_asset_review_billing_task_evidence_no_update BEFORE UPDATE ON asset_review_billing_review_task_evidence BEGIN SELECT RAISE(ABORT, 'billing review task evidence is immutable'); END;
CREATE TRIGGER trg_asset_review_billing_task_evidence_no_delete BEFORE DELETE ON asset_review_billing_review_task_evidence BEGIN SELECT RAISE(ABORT, 'billing review task evidence is immutable'); END;
UPDATE _schema_version SET version = 61;
