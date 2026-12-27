CREATE TABLE IF NOT EXISTS asset_review_project_standard_bindings (
    binding_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE RESTRICT,
    binding_sequence BIGINT NOT NULL CHECK (binding_sequence > 0),
    package_id TEXT NOT NULL REFERENCES asset_review_standard_packages(package_id) ON DELETE RESTRICT,
    package_version_number INTEGER NOT NULL CHECK (package_version_number > 0),
    source_sha256 TEXT NOT NULL,
    profile_sha256 TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    snapshot_sha256 TEXT NOT NULL,
    binding_action TEXT NOT NULL CHECK (binding_action IN ('bind', 'rollback')),
    rollback_target_binding_id TEXT REFERENCES asset_review_project_standard_bindings(binding_id)
        ON DELETE RESTRICT,
    bound_by BIGINT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    bound_at BIGINT NOT NULL,
    CHECK (
        (binding_action = 'bind' AND rollback_target_binding_id IS NULL)
        OR
        (binding_action = 'rollback' AND rollback_target_binding_id IS NOT NULL)
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_asset_review_project_standard_bindings_sequence
    ON asset_review_project_standard_bindings(project_id, binding_sequence);

CREATE INDEX IF NOT EXISTS idx_asset_review_project_standard_bindings_history
    ON asset_review_project_standard_bindings(project_id, binding_sequence DESC);

CREATE INDEX IF NOT EXISTS idx_asset_review_project_standard_bindings_package
    ON asset_review_project_standard_bindings(package_id, project_id);

CREATE OR REPLACE FUNCTION prevent_asset_review_project_standard_binding_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'project standard package bindings are append-only';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_asset_review_project_standard_bindings_no_update
    ON asset_review_project_standard_bindings;
CREATE TRIGGER trg_asset_review_project_standard_bindings_no_update
BEFORE UPDATE OR DELETE ON asset_review_project_standard_bindings
FOR EACH ROW EXECUTE FUNCTION prevent_asset_review_project_standard_binding_mutation();

UPDATE _schema_version SET version = 73;
