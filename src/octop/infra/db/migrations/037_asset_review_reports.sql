-- Immutable generated report drafts and chapter-level completion context.
CREATE TABLE IF NOT EXISTS asset_review_reports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  report_id TEXT NOT NULL UNIQUE,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  template_id TEXT NOT NULL REFERENCES asset_review_report_templates(template_id) ON DELETE RESTRICT,
  template_version INTEGER NOT NULL,
  standard_package_id TEXT REFERENCES asset_review_standard_packages(package_id) ON DELETE RESTRICT,
  version INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft', 'finalized', 'archived')),
  subject_key TEXT,
  period_key TEXT,
  file_storage_key TEXT NOT NULL,
  file_sha256 TEXT NOT NULL,
  byte_size INTEGER NOT NULL,
  facts_snapshot_json TEXT NOT NULL DEFAULT '[]',
  generation_summary_json TEXT NOT NULL DEFAULT '{}',
  created_by INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL,
  UNIQUE(project_id, template_id, version)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_reports_project ON asset_review_reports(project_id, created_at DESC);
CREATE TABLE IF NOT EXISTS asset_review_report_sections (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  section_id TEXT NOT NULL UNIQUE,
  report_id TEXT NOT NULL REFERENCES asset_review_reports(report_id) ON DELETE CASCADE,
  section_code TEXT NOT NULL,
  section_name TEXT NOT NULL,
  ordinal INTEGER NOT NULL,
  generation_mode TEXT NOT NULL DEFAULT 'manual',
  required_field_codes_json TEXT NOT NULL DEFAULT '[]',
  available_field_codes_json TEXT NOT NULL DEFAULT '[]',
  missing_field_codes_json TEXT NOT NULL DEFAULT '[]',
  content_text TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending_content' CHECK(status IN ('pending_content', 'drafted', 'reviewed')),
  UNIQUE(report_id, section_code)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_report_sections_report ON asset_review_report_sections(report_id, ordinal);
UPDATE _schema_version SET version = 37;
