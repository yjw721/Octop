-- Generic, versioned configuration registry for asset-review business metadata.
CREATE TABLE IF NOT EXISTS asset_review_configuration_revisions (
  revision_id TEXT PRIMARY KEY,
  owner_user_id BIGINT NOT NULL,
  config_type TEXT NOT NULL CHECK (length(trim(config_type)) > 0),
  config_key TEXT NOT NULL CHECK (length(trim(config_key)) > 0),
  version INTEGER NOT NULL CHECK (version > 0),
  status TEXT NOT NULL CHECK (status IN ('draft', 'testing', 'pending_approval', 'published', 'retired')),
  schema_version INTEGER NOT NULL CHECK (schema_version > 0),
  configuration_json JSONB NOT NULL,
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
  payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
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
  configuration_snapshot_json JSONB NOT NULL,
  configuration_sha256 TEXT NOT NULL CHECK (length(configuration_sha256) = 64),
  bound_by BIGINT NOT NULL,
  bound_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_project_config_bindings
  ON asset_review_project_config_bindings(project_id, config_type, config_key, bound_at DESC);

CREATE OR REPLACE FUNCTION asset_review_reject_configuration_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$ BEGIN
  RAISE EXCEPTION 'configuration audit records are immutable';
END; $$;
DROP TRIGGER IF EXISTS trg_asset_review_configuration_events_immutable
  ON asset_review_configuration_events;
CREATE TRIGGER trg_asset_review_configuration_events_immutable
BEFORE UPDATE OR DELETE ON asset_review_configuration_events
FOR EACH ROW EXECUTE FUNCTION asset_review_reject_configuration_mutation();
DROP TRIGGER IF EXISTS trg_asset_review_project_config_bindings_immutable
  ON asset_review_project_config_bindings;
CREATE TRIGGER trg_asset_review_project_config_bindings_immutable
BEFORE UPDATE OR DELETE ON asset_review_project_config_bindings
FOR EACH ROW EXECUTE FUNCTION asset_review_reject_configuration_mutation();

CREATE OR REPLACE FUNCTION asset_review_reject_configuration_revision_mutation()
RETURNS TRIGGER LANGUAGE plpgsql AS $$ BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'configuration revision content is immutable';
  END IF;
  IF NEW.owner_user_id IS DISTINCT FROM OLD.owner_user_id
    OR NEW.config_type IS DISTINCT FROM OLD.config_type
    OR NEW.config_key IS DISTINCT FROM OLD.config_key
    OR NEW.version IS DISTINCT FROM OLD.version
    OR NEW.schema_version IS DISTINCT FROM OLD.schema_version
    OR NEW.configuration_json IS DISTINCT FROM OLD.configuration_json
    OR NEW.configuration_sha256 IS DISTINCT FROM OLD.configuration_sha256
    OR NEW.created_by IS DISTINCT FROM OLD.created_by
    OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
    RAISE EXCEPTION 'configuration revision content is immutable';
  END IF;
  RETURN NEW;
END; $$;
DROP TRIGGER IF EXISTS trg_asset_review_configuration_revisions_immutable
  ON asset_review_configuration_revisions;
CREATE TRIGGER trg_asset_review_configuration_revisions_immutable
BEFORE UPDATE OR DELETE ON asset_review_configuration_revisions
FOR EACH ROW EXECUTE FUNCTION asset_review_reject_configuration_revision_mutation();
