-- Append-only lifecycle history for provider billing mapping profiles.
CREATE TABLE asset_review_billing_mapping_events (
  event_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  mapping_id TEXT NOT NULL REFERENCES asset_review_billing_mapping_profiles(mapping_id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL CHECK (event_type IN ('created', 'enabled', 'disabled')),
  from_enabled BOOLEAN,
  to_enabled BOOLEAN NOT NULL,
  actor_user_id BIGINT NOT NULL,
  created_at BIGINT NOT NULL
);
-- Preserve a baseline lifecycle event for profiles created before this migration.
INSERT INTO asset_review_billing_mapping_events
  (event_id, project_id, mapping_id, event_type, from_enabled, to_enabled,
   actor_user_id, created_at)
SELECT 'legacy-' || mapping_id, project_id, mapping_id, 'created', NULL, enabled,
       created_by, created_at
FROM asset_review_billing_mapping_profiles;
CREATE INDEX idx_asset_review_billing_mapping_events_profile
  ON asset_review_billing_mapping_events(project_id, mapping_id, created_at DESC);
UPDATE _schema_version SET version = 57;

CREATE FUNCTION asset_review_reject_billing_mapping_event_mutation()
RETURNS TRIGGER AS $$
BEGIN
  RAISE EXCEPTION 'billing mapping audit events are immutable';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_asset_review_billing_mapping_events_immutable
BEFORE UPDATE OR DELETE ON asset_review_billing_mapping_events
FOR EACH ROW EXECUTE FUNCTION asset_review_reject_billing_mapping_event_mutation();
