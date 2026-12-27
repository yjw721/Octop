-- Add explicit currency, consolidation basis and source-priority dimensions.
ALTER TABLE asset_review_fact_versions
  ADD COLUMN currency TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_fact_versions
  ADD COLUMN consolidation_scope TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_fact_versions
  ADD COLUMN source_priority INTEGER NOT NULL DEFAULT 0;
ALTER TABLE asset_review_fact_versions
  ADD COLUMN scope_metadata_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE asset_review_fact_proposals
  ADD COLUMN currency TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_fact_proposals
  ADD COLUMN consolidation_scope TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_fact_proposals
  ADD COLUMN source_priority INTEGER NOT NULL DEFAULT 0;
ALTER TABLE asset_review_fact_proposals
  ADD COLUMN scope_metadata_json TEXT NOT NULL DEFAULT '{}';
UPDATE _schema_version SET version = 75;
