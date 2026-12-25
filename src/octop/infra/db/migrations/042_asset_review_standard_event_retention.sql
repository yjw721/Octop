-- Preserve item-level review history even if a standard item is targeted for deletion.
BEGIN IMMEDIATE;
CREATE TABLE asset_review_standard_events_retained (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  item_id TEXT NOT NULL REFERENCES asset_review_standard_items(item_id) ON DELETE RESTRICT,
  from_state TEXT NOT NULL,
  to_state TEXT NOT NULL,
  comment TEXT NOT NULL DEFAULT '',
  actor_user_id INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL
);

INSERT INTO asset_review_standard_events_retained
  (id, event_id, item_id, from_state, to_state, comment, actor_user_id, created_at)
SELECT id, event_id, item_id, from_state, to_state, comment, actor_user_id, created_at
FROM asset_review_standard_events;

DROP TABLE asset_review_standard_events;
ALTER TABLE asset_review_standard_events_retained RENAME TO asset_review_standard_events;
CREATE INDEX idx_asset_review_standard_events_item
  ON asset_review_standard_events(item_id, created_at, id);

UPDATE _schema_version SET version = 42;
COMMIT;
