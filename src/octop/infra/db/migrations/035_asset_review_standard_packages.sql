-- Versioned institution workbook imports; all rows start in a reviewable draft state.
CREATE TABLE IF NOT EXISTS asset_review_standard_packages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  package_id TEXT NOT NULL UNIQUE,
  owner_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  source_filename TEXT NOT NULL,
  source_sha256 TEXT NOT NULL,
  source_storage_key TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft', 'active', 'archived')),
  summary_json TEXT NOT NULL DEFAULT '{}',
  created_by INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL,
  activated_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_asset_review_standard_packages_owner
  ON asset_review_standard_packages(owner_user_id, created_at DESC);
CREATE TABLE IF NOT EXISTS asset_review_standard_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_id TEXT NOT NULL UNIQUE,
  package_id TEXT NOT NULL REFERENCES asset_review_standard_packages(package_id) ON DELETE CASCADE,
  sheet_name TEXT NOT NULL,
  row_number INTEGER NOT NULL,
  item_key TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  responsibility_json TEXT NOT NULL DEFAULT '[]',
  source_status TEXT NOT NULL DEFAULT '',
  review_state TEXT NOT NULL DEFAULT 'pending' CHECK(review_state IN ('pending', 'confirmed', 'rejected')),
  review_comment TEXT NOT NULL DEFAULT '',
  reviewed_by INTEGER REFERENCES users(id),
  reviewed_at INTEGER,
  created_at INTEGER NOT NULL,
  UNIQUE(package_id, sheet_name, row_number)
);
CREATE INDEX IF NOT EXISTS idx_asset_review_standard_items_package
  ON asset_review_standard_items(package_id, sheet_name, row_number);
CREATE INDEX IF NOT EXISTS idx_asset_review_standard_items_review
  ON asset_review_standard_items(package_id, review_state, sheet_name);
CREATE TABLE IF NOT EXISTS asset_review_standard_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  item_id TEXT NOT NULL REFERENCES asset_review_standard_items(item_id) ON DELETE CASCADE,
  from_state TEXT NOT NULL,
  to_state TEXT NOT NULL,
  comment TEXT NOT NULL DEFAULT '',
  actor_user_id INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_standard_events_item
  ON asset_review_standard_events(item_id, id DESC);
UPDATE _schema_version SET version = 35;
