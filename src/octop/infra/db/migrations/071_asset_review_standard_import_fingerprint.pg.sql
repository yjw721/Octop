-- Idempotency key for institution workbook imports (source bytes + parser profile snapshot).
ALTER TABLE asset_review_standard_packages
  ADD COLUMN IF NOT EXISTS import_fingerprint TEXT NOT NULL DEFAULT '';

CREATE UNIQUE INDEX IF NOT EXISTS idx_asset_review_standard_packages_import_fingerprint
  ON asset_review_standard_packages(owner_user_id, import_fingerprint)
  WHERE import_fingerprint <> '';

UPDATE _schema_version SET version = 71;
