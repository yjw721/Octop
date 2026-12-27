-- Track report snapshots invalidated by later fact changes.
ALTER TABLE asset_review_reports
  ADD COLUMN is_stale INTEGER NOT NULL DEFAULT 0;
ALTER TABLE asset_review_reports
  ADD COLUMN stale_reason TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_reports
  ADD COLUMN stale_at INTEGER;
UPDATE _schema_version SET version = 78;
