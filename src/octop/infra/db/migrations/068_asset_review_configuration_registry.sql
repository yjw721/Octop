-- Generic, versioned configuration registry for asset-review business metadata.
CREATE TABLE IF NOT EXISTS asset_review_configuration_revisions (
  revision_id TEXT PRIMARY KEY,
  owner_user_id BIGINT NOT NULL,
  config_type TEXT NOT NULL CHECK (length(trim(config_type)) > 0),
  config_key TEXT NOT NULL CHECK (length(trim(config_key)) > 0),
  version INTEGER NOT NULL CHECK (version > 0),
  status TEXT NOT NULL CHECK (status IN ('draft', 'testing', 'pending_approval', 'published', 'retired')),
  schema_version INTEGER NOT NULL CHECK (schema_version > 0),
  configuration_json TEXT NOT NULL,
  configuration_sha256 TEXT NOT NULL CHECK (length(configuration_sha256) = 64),
  created_by BIGINT NOT NULL,
  created_at BIGINT NOT NULL,
  published_by BIGINT,
  published_at BIGINT,
  retired_at BIGINT,
  UNIQUE(owner_user_id, config_type, config_key, version)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_configuration_lookup
  ON asset_review_configuration_revisions(owner_user_id, config_type, config_key, version DESC);
CREATE INDEX IF NOT EXISTS idx_asset_review_configuration_status
  ON asset_review_configuration_revisions(owner_user_id, status, config_type);
CREATE TABLE IF NOT EXISTS asset_review_configuration_events (
  event_id TEXT PRIMARY KEY,
  revision_id TEXT NOT NULL REFERENCES asset_review_configuration_revisions(revision_id),
  event_type TEXT NOT NULL,
  from_status TEXT NOT NULL DEFAULT '',
  to_status TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  actor_user_id BIGINT NOT NULL,
  created_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_configuration_events_revision
  ON asset_review_configuration_events(revision_id, created_at DESC);
CREATE TABLE IF NOT EXISTS asset_review_project_config_bindings (
  binding_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id),
  revision_id TEXT NOT NULL REFERENCES asset_review_configuration_revisions(revision_id),
  config_type TEXT NOT NULL,
  config_key TEXT NOT NULL,
  schema_version INTEGER NOT NULL,
  configuration_snapshot_json TEXT NOT NULL,
  configuration_sha256 TEXT NOT NULL CHECK (length(configuration_sha256) = 64),
  bound_by BIGINT NOT NULL,
  bound_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_project_config_bindings
  ON asset_review_project_config_bindings(project_id, config_type, config_key, bound_at DESC);

CREATE TRIGGER IF NOT EXISTS trg_asset_review_configuration_events_no_update
BEFORE UPDATE ON asset_review_configuration_events
BEGIN SELECT RAISE(ABORT, 'configuration audit records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_asset_review_configuration_events_no_delete
BEFORE DELETE ON asset_review_configuration_events
BEGIN SELECT RAISE(ABORT, 'configuration audit records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_asset_review_project_config_bindings_no_update
BEFORE UPDATE ON asset_review_project_config_bindings
BEGIN SELECT RAISE(ABORT, 'configuration audit records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_asset_review_project_config_bindings_no_delete
BEFORE DELETE ON asset_review_project_config_bindings
BEGIN SELECT RAISE(ABORT, 'configuration audit records are immutable'); END;

CREATE TRIGGER IF NOT EXISTS trg_asset_review_configuration_revisions_no_content_update
BEFORE UPDATE OF owner_user_id, config_type, config_key, version, schema_version,
  configuration_json, configuration_sha256, created_by, created_at
ON asset_review_configuration_revisions
BEGIN SELECT RAISE(ABORT, 'configuration revision content is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_asset_review_configuration_revisions_no_delete
BEFORE DELETE ON asset_review_configuration_revisions
BEGIN SELECT RAISE(ABORT, 'configuration revision content is immutable'); END;

UPDATE _schema_version SET version = 68;
