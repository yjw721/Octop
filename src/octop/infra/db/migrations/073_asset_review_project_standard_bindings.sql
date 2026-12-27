CREATE TABLE IF NOT EXISTS asset_review_project_standard_bindings (
    binding_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE RESTRICT,
    binding_sequence INTEGER NOT NULL CHECK (binding_sequence > 0),
    package_id TEXT NOT NULL REFERENCES asset_review_standard_packages(package_id) ON DELETE RESTRICT,
    package_version_number INTEGER NOT NULL CHECK (package_version_number > 0),
    source_sha256 TEXT NOT NULL,
    profile_sha256 TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    snapshot_sha256 TEXT NOT NULL,
    binding_action TEXT NOT NULL CHECK (binding_action IN ('bind', 'rollback')),
    rollback_target_binding_id TEXT REFERENCES asset_review_project_standard_bindings(binding_id)
        ON DELETE RESTRICT,
    bound_by INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    bound_at INTEGER NOT NULL,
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

CREATE TRIGGER IF NOT EXISTS trg_asset_review_project_standard_bindings_no_update
BEFORE UPDATE ON asset_review_project_standard_bindings
BEGIN
    SELECT RAISE(ABORT, 'project standard package bindings are append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_asset_review_project_standard_bindings_no_delete
BEFORE DELETE ON asset_review_project_standard_bindings
BEGIN
    SELECT RAISE(ABORT, 'project standard package bindings are append-only');
END;

UPDATE _schema_version SET version = 73;
