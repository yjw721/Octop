-- Project-scoped source document metadata and parse lifecycle.
CREATE TABLE IF NOT EXISTS asset_review_documents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  document_id TEXT NOT NULL UNIQUE,
  project_id TEXT NOT NULL REFERENCES asset_review_projects(project_id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  media_type TEXT NOT NULL DEFAULT 'application/octet-stream',
  byte_size INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  storage_key TEXT NOT NULL,
  parse_status TEXT NOT NULL DEFAULT 'pending'
    CHECK(parse_status IN ('pending', 'parsed', 'failed')),
  parse_error TEXT NOT NULL DEFAULT '',
  block_count INTEGER NOT NULL DEFAULT 0,
  extracted_key TEXT,
  created_by INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_documents_project
  ON asset_review_documents(project_id, created_at DESC);
UPDATE _schema_version SET version = 34;
