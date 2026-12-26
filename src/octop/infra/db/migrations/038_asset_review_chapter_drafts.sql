-- Immutable, versioned AI-assisted chapter drafts with evidence and model provenance.
CREATE TABLE IF NOT EXISTS asset_review_chapter_drafts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  draft_id TEXT NOT NULL UNIQUE,
  report_id TEXT NOT NULL REFERENCES asset_review_reports(report_id) ON DELETE CASCADE,
  section_code TEXT NOT NULL,
  version INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft', 'accepted', 'rejected')),
  content_markdown TEXT NOT NULL,
  citations_json TEXT NOT NULL DEFAULT '[]',
  missing_data_json TEXT NOT NULL DEFAULT '[]',
  warnings_json TEXT NOT NULL DEFAULT '[]',
  model_ref TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  input_snapshot_json TEXT NOT NULL DEFAULT '{}',
  created_by INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL,
  UNIQUE(report_id, section_code, version)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_chapter_drafts_section
  ON asset_review_chapter_drafts(report_id, section_code, version DESC);
UPDATE _schema_version SET version = 38;
