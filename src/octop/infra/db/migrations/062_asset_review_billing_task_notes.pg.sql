-- Composite uniqueness allows the database to enforce same-task relationships.
CREATE UNIQUE INDEX uq_asset_review_billing_task_evidence_scope
  ON asset_review_billing_review_task_evidence(project_id, task_id, evidence_id);
-- Append-only review notes and evidence associations for billing review tasks.
CREATE TABLE asset_review_billing_review_task_notes (
  note_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  task_id TEXT NOT NULL REFERENCES asset_review_billing_review_tasks(task_id) ON DELETE CASCADE,
  parent_note_id TEXT,
  note_type TEXT NOT NULL CHECK (note_type IN ('review', 'reply', 'decision')),
  content TEXT NOT NULL CHECK (length(trim(content)) > 0),
  created_by BIGINT NOT NULL,
  created_at BIGINT NOT NULL,
  UNIQUE (project_id, task_id, note_id),
  FOREIGN KEY (parent_note_id, project_id, task_id)
    REFERENCES asset_review_billing_review_task_notes(note_id, project_id, task_id)
    ON DELETE RESTRICT
);
CREATE INDEX idx_asset_review_billing_task_notes
  ON asset_review_billing_review_task_notes(project_id, task_id, created_at DESC, note_id DESC);
CREATE TABLE asset_review_billing_review_task_note_evidence (
  note_id TEXT NOT NULL,
  evidence_id TEXT NOT NULL,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  task_id TEXT NOT NULL REFERENCES asset_review_billing_review_tasks(task_id) ON DELETE CASCADE,
  created_at BIGINT NOT NULL,
  PRIMARY KEY (note_id, evidence_id),
  FOREIGN KEY (note_id, project_id, task_id)
    REFERENCES asset_review_billing_review_task_notes(note_id, project_id, task_id)
    ON DELETE RESTRICT,
  FOREIGN KEY (project_id, task_id, evidence_id)
    REFERENCES asset_review_billing_review_task_evidence(project_id, task_id, evidence_id)
    ON DELETE RESTRICT
);
CREATE INDEX idx_asset_review_billing_note_evidence
  ON asset_review_billing_review_task_note_evidence(project_id, task_id, note_id);
CREATE FUNCTION octop_reject_billing_review_task_note_mutation() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RAISE EXCEPTION ''billing review task notes are immutable''; END';
CREATE TRIGGER trg_asset_review_billing_task_notes_no_update BEFORE UPDATE OR DELETE ON asset_review_billing_review_task_notes FOR EACH ROW EXECUTE FUNCTION octop_reject_billing_review_task_note_mutation();
CREATE FUNCTION octop_reject_billing_review_note_evidence_mutation() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RAISE EXCEPTION ''billing review note evidence links are immutable''; END';
CREATE TRIGGER trg_asset_review_billing_note_evidence_no_update BEFORE UPDATE OR DELETE ON asset_review_billing_review_task_note_evidence FOR EACH ROW EXECUTE FUNCTION octop_reject_billing_review_note_evidence_mutation();
UPDATE _schema_version SET version = 62;
