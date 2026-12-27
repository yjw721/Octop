-- Track report snapshots invalidated by later fact changes.
ALTER TABLE asset_review_reports
  ADD COLUMN IF NOT EXISTS is_stale BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE asset_review_reports
  ADD COLUMN IF NOT EXISTS stale_reason TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_reports
  ADD COLUMN IF NOT EXISTS stale_at BIGINT;
UPDATE _schema_version SET version = 78;
