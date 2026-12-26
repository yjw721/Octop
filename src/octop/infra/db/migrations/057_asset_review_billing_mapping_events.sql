-- Append-only lifecycle history for provider billing mapping profiles.
CREATE TABLE asset_review_billing_mapping_events (
  event_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  mapping_id TEXT NOT NULL REFERENCES asset_review_billing_mapping_profiles(mapping_id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL CHECK (event_type IN ('created', 'enabled', 'disabled')),
  from_enabled INTEGER,
  to_enabled INTEGER NOT NULL,
  actor_user_id INTEGER NOT NULL,
  created_at BIGINT NOT NULL
);
CREATE INDEX idx_asset_review_billing_mapping_events_profile
  ON asset_review_billing_mapping_events(project_id, mapping_id, created_at DESC);
UPDATE _schema_version SET version = 57;
