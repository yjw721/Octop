-- Idempotency key for institution workbook imports (source bytes + parser profile snapshot).
ALTER TABLE asset_review_standard_packages
  ADD COLUMN IF NOT EXISTS import_fingerprint TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_standard_packages
  ADD COLUMN IF NOT EXISTS version_number INTEGER NOT NULL DEFAULT 0;

WITH ranked_packages AS (
  SELECT package_id,
         ROW_NUMBER() OVER (
           PARTITION BY owner_user_id ORDER BY created_at, package_id
         ) AS next_version
  FROM asset_review_standard_packages
)
UPDATE asset_review_standard_packages
SET version_number = ranked_packages.next_version
FROM ranked_packages
WHERE ranked_packages.package_id = asset_review_standard_packages.package_id;

CREATE UNIQUE INDEX IF NOT EXISTS idx_asset_review_standard_packages_owner_version
  ON asset_review_standard_packages(owner_user_id, version_number);

CREATE UNIQUE INDEX IF NOT EXISTS idx_asset_review_standard_packages_import_fingerprint
  ON asset_review_standard_packages(owner_user_id, import_fingerprint)
  WHERE import_fingerprint <> '';

UPDATE _schema_version SET version = 71;
