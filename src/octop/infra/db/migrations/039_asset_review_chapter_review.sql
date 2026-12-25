-- Append-only audit events for chapter generation, human revision and review decisions.
CREATE TABLE IF NOT EXISTS asset_review_chapter_draft_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  draft_id TEXT NOT NULL REFERENCES asset_review_chapter_drafts(draft_id) ON DELETE CASCADE,
  event_type TEXT NOT NULL CHECK(event_type IN ('generated', 'revised', 'accepted', 'rejected')),
  previous_status TEXT,
  new_status TEXT NOT NULL,
  comment TEXT NOT NULL DEFAULT '',
  actor_user_id INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_chapter_draft_events_draft
  ON asset_review_chapter_draft_events(draft_id, created_at);
UPDATE _schema_version SET version = 39;
