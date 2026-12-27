-- Immutable, versioned professional corrections to extraction proposals.
CREATE TABLE IF NOT EXISTS asset_review_fact_proposal_revisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  revision_id TEXT NOT NULL UNIQUE,
  proposal_id TEXT NOT NULL REFERENCES asset_review_fact_proposals(proposal_id) ON DELETE CASCADE,
  revision_number INTEGER NOT NULL CHECK(revision_number > 0),
  candidate_value_json TEXT NOT NULL,
  subject_key TEXT NOT NULL DEFAULT '',
  period_key TEXT NOT NULL DEFAULT '',
  unit TEXT NOT NULL DEFAULT '',
  currency TEXT NOT NULL DEFAULT '',
  consolidation_scope TEXT NOT NULL DEFAULT '',
  source_priority INTEGER NOT NULL DEFAULT 0,
  scope_metadata_json TEXT NOT NULL DEFAULT '{}',
  rationale TEXT NOT NULL,
  actor_user_id INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL,
  UNIQUE(proposal_id, revision_number)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_fact_proposal_revisions
  ON asset_review_fact_proposal_revisions(proposal_id, revision_number DESC);
CREATE TRIGGER IF NOT EXISTS trg_asset_review_fact_proposal_revisions_no_update
BEFORE UPDATE ON asset_review_fact_proposal_revisions
BEGIN
  SELECT RAISE(ABORT, 'fact proposal revisions are append-only');
END;
CREATE TRIGGER IF NOT EXISTS trg_asset_review_fact_proposal_revisions_no_delete
BEFORE DELETE ON asset_review_fact_proposal_revisions
BEGIN
  SELECT RAISE(ABORT, 'fact proposal revisions are append-only');
END;
UPDATE _schema_version SET version = 77;
