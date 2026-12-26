-- Append-only lifecycle events for institution standard package imports and activation.
CREATE TABLE IF NOT EXISTS asset_review_standard_package_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  package_id TEXT NOT NULL REFERENCES asset_review_standard_packages(package_id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL,
  from_status TEXT NOT NULL DEFAULT '',
  to_status TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  actor_user_id INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_standard_package_events_package
  ON asset_review_standard_package_events(package_id, id DESC);
UPDATE _schema_version SET version = 40;
