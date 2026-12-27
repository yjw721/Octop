-- Durable, idempotent extraction proposals with append-only review events.
CREATE TABLE IF NOT EXISTS asset_review_fact_proposals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  proposal_id TEXT NOT NULL UNIQUE,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  source_document_id TEXT NOT NULL REFERENCES asset_review_documents(document_id) ON DELETE RESTRICT,
  standard_binding_id TEXT NOT NULL REFERENCES asset_review_project_standard_bindings(binding_id) ON DELETE RESTRICT,
  proposal_fingerprint TEXT NOT NULL,
  field_code TEXT NOT NULL,
  candidate_value_json TEXT NOT NULL,
  subject_key TEXT NOT NULL DEFAULT '',
  period_key TEXT NOT NULL DEFAULT '',
  unit TEXT NOT NULL DEFAULT '',
  matched_alias TEXT NOT NULL,
  confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
  source_locator_json TEXT NOT NULL,
  source_text TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK(status IN ('pending', 'confirmed', 'rejected')),
  fact_version_id TEXT REFERENCES asset_review_fact_versions(fact_version_id) ON DELETE RESTRICT,
  created_by INTEGER NOT NULL REFERENCES users(id),
  reviewed_by INTEGER REFERENCES users(id),
  review_comment TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  reviewed_at INTEGER,
  UNIQUE(project_id, proposal_fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_fact_proposals_project
  ON asset_review_fact_proposals(project_id, status, created_at DESC);
CREATE TABLE IF NOT EXISTS asset_review_fact_proposal_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  proposal_id TEXT NOT NULL REFERENCES asset_review_fact_proposals(proposal_id) ON DELETE CASCADE,
  event_type TEXT NOT NULL CHECK(event_type IN ('created', 'confirmed', 'rejected')),
  from_status TEXT NOT NULL DEFAULT '',
  to_status TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  actor_user_id INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_fact_proposal_events
  ON asset_review_fact_proposal_events(proposal_id, id DESC);
CREATE TRIGGER IF NOT EXISTS trg_asset_review_fact_proposal_events_no_update
BEFORE UPDATE ON asset_review_fact_proposal_events
BEGIN
  SELECT RAISE(ABORT, 'fact proposal events are append-only');
END;
CREATE TRIGGER IF NOT EXISTS trg_asset_review_fact_proposal_events_no_delete
BEFORE DELETE ON asset_review_fact_proposal_events
BEGIN
  SELECT RAISE(ABORT, 'fact proposal events are append-only');
END;
UPDATE _schema_version SET version = 74;
