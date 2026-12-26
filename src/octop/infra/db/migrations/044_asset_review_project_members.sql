-- Add project-scoped collaboration roles and an auditable membership history.
CREATE TABLE IF NOT EXISTS asset_review_project_members (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('project_owner', 'preparer', 'professional_reviewer', 'independent_reviewer', 'viewer')),
  added_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at INTEGER NOT NULL,
  UNIQUE(project_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_project_members_user
  ON asset_review_project_members(user_id, project_id);
CREATE INDEX IF NOT EXISTS idx_asset_review_project_members_role
  ON asset_review_project_members(project_id, role);
CREATE TABLE IF NOT EXISTS asset_review_project_member_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE RESTRICT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
  action TEXT NOT NULL CHECK (action IN ('added', 'role_changed', 'removed')),
  from_role TEXT NOT NULL DEFAULT '',
  to_role TEXT NOT NULL DEFAULT '',
  actor_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_project_member_events_project
  ON asset_review_project_member_events(project_id, id DESC);
INSERT INTO asset_review_project_members (project_id, user_id, role, added_by, created_at)
SELECT project_id, owner_user_id, 'project_owner', owner_user_id, created_at
FROM asset_review_projects
WHERE NOT EXISTS (
  SELECT 1 FROM asset_review_project_members m
  WHERE m.project_id = asset_review_projects.project_id
    AND m.user_id = asset_review_projects.owner_user_id
);
INSERT INTO asset_review_project_members (
  project_id, user_id, role, added_by, created_at
)
SELECT r.project_id, r.reviewer_user_id, 'independent_reviewer',
       COALESCE(r.submitted_by, p.owner_user_id), COALESCE(r.submitted_at, r.created_at)
FROM asset_review_reports r
JOIN asset_review_projects p ON p.project_id = r.project_id
WHERE r.reviewer_user_id IS NOT NULL
  AND r.reviewer_user_id <> p.owner_user_id
  AND r.reviewer_user_id <> r.created_by
  AND NOT EXISTS (
    SELECT 1 FROM asset_review_project_members m
    WHERE m.project_id = r.project_id AND m.user_id = r.reviewer_user_id
  );
UPDATE _schema_version SET version = 44;
