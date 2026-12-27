-- Pin report generation to explicit currency and consolidation context.
ALTER TABLE asset_review_reports
  ADD COLUMN currency TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_reports
  ADD COLUMN consolidation_scope TEXT NOT NULL DEFAULT '';
UPDATE _schema_version SET version = 76;
