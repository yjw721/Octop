-- Versioned project report templates and explicit variable mapping decisions.
CREATE TABLE IF NOT EXISTS asset_review_report_templates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  template_id TEXT NOT NULL UNIQUE,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  source_document_id TEXT NOT NULL REFERENCES asset_review_documents(document_id) ON DELETE RESTRICT,
  standard_package_id TEXT REFERENCES asset_review_standard_packages(package_id) ON DELETE RESTRICT,
  template_code TEXT NOT NULL,
  name TEXT NOT NULL,
  business_type TEXT NOT NULL,
  report_type TEXT NOT NULL,
  version INTEGER NOT NULL,
  source_sha256 TEXT NOT NULL,
  structure_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft', 'published', 'retired')),
  created_by INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL,
  published_by INTEGER REFERENCES users(id),
  published_at INTEGER,
  UNIQUE(project_id, template_code, version)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_templates_project
  ON asset_review_report_templates(project_id, template_code, version DESC);
CREATE TABLE IF NOT EXISTS asset_review_template_variables (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  variable_id TEXT NOT NULL UNIQUE,
  template_id TEXT NOT NULL REFERENCES asset_review_report_templates(template_id) ON DELETE CASCADE,
  variable_name TEXT NOT NULL,
  occurrence_count INTEGER NOT NULL DEFAULT 1,
  locations_json TEXT NOT NULL DEFAULT '[]',
  mapping_status TEXT NOT NULL DEFAULT 'pending' CHECK(mapping_status IN ('pending', 'mapped', 'ignored')),
  field_code TEXT,
  mapping_comment TEXT NOT NULL DEFAULT '',
  reviewed_by INTEGER REFERENCES users(id),
  reviewed_at INTEGER,
  UNIQUE(template_id, variable_name)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_template_variables_template
  ON asset_review_template_variables(template_id, mapping_status, variable_name);
CREATE TABLE IF NOT EXISTS asset_review_template_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  template_id TEXT NOT NULL REFERENCES asset_review_report_templates(template_id) ON DELETE CASCADE,
  variable_id TEXT REFERENCES asset_review_template_variables(variable_id) ON DELETE SET NULL,
  event_type TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  actor_user_id INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_template_events_template
  ON asset_review_template_events(template_id, id DESC);
UPDATE _schema_version SET version = 36;
