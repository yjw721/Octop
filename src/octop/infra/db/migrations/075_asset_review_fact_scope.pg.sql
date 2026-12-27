-- Add explicit currency, consolidation basis and source-priority dimensions.
ALTER TABLE asset_review_fact_versions
  ADD COLUMN IF NOT EXISTS currency TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_fact_versions
  ADD COLUMN IF NOT EXISTS consolidation_scope TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_fact_versions
  ADD COLUMN IF NOT EXISTS source_priority INTEGER NOT NULL DEFAULT 0;
ALTER TABLE asset_review_fact_versions
  ADD COLUMN IF NOT EXISTS scope_metadata_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE asset_review_fact_proposals
  ADD COLUMN IF NOT EXISTS currency TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_fact_proposals
  ADD COLUMN IF NOT EXISTS consolidation_scope TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_fact_proposals
  ADD COLUMN IF NOT EXISTS source_priority INTEGER NOT NULL DEFAULT 0;
ALTER TABLE asset_review_fact_proposals
  ADD COLUMN IF NOT EXISTS scope_metadata_json TEXT NOT NULL DEFAULT '{}';
UPDATE _schema_version SET version = 75;
