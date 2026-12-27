-- Track whether imported professional rules have been technically implemented and tested.
ALTER TABLE asset_review_standard_items
  ADD COLUMN IF NOT EXISTS technical_state TEXT NOT NULL DEFAULT 'not_applicable'
    CHECK (technical_state IN ('not_applicable', 'pending', 'passed', 'failed'));

UPDATE asset_review_standard_items
SET technical_state = 'pending'
WHERE sheet_role IN ('cel_rule', 'calculation_rule');

CREATE INDEX IF NOT EXISTS idx_asset_review_standard_items_technical_state
  ON asset_review_standard_items(package_id, technical_state, sheet_role);

UPDATE _schema_version SET version = 72;
