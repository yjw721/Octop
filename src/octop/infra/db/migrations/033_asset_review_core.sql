-- Asset review project and append-only fact history.
CREATE TABLE IF NOT EXISTS asset_review_projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL UNIQUE,
  owner_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  project_type TEXT NOT NULL,
  valuation_subject TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_projects_owner
  ON asset_review_projects(owner_user_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS asset_review_fact_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  fact_version_id TEXT NOT NULL UNIQUE,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  fact_key TEXT NOT NULL,
  version INTEGER NOT NULL,
  field_code TEXT NOT NULL,
  subject_key TEXT NOT NULL DEFAULT '',
  period_key TEXT NOT NULL DEFAULT '',
  value_json TEXT NOT NULL,
  unit TEXT NOT NULL DEFAULT '',
  source_document_id TEXT,
  source_locator_json TEXT NOT NULL DEFAULT '{}',
  created_by INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL,
  UNIQUE(project_id, fact_key, version)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_facts_project
  ON asset_review_fact_versions(project_id, field_code, subject_key, period_key);
CREATE TABLE IF NOT EXISTS asset_review_fact_reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  review_id TEXT NOT NULL UNIQUE,
  fact_version_id TEXT NOT NULL REFERENCES asset_review_fact_versions(fact_version_id) ON DELETE CASCADE,
  decision TEXT NOT NULL CHECK(decision IN ('confirmed', 'rejected')),
  comment TEXT NOT NULL DEFAULT '',
  reviewed_by INTEGER NOT NULL REFERENCES users(id),
  reviewed_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_fact_reviews_version
  ON asset_review_fact_reviews(fact_version_id, id DESC);
UPDATE _schema_version SET version = 33;
