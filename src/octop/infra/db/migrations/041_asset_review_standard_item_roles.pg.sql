-- Persist semantic worksheet roles and canonical field codes for config-driven downstream use.
ALTER TABLE asset_review_standard_items ADD COLUMN IF NOT EXISTS IF NOT EXISTS sheet_role TEXT NOT NULL DEFAULT '';
ALTER TABLE asset_review_standard_items ADD COLUMN IF NOT EXISTS IF NOT EXISTS canonical_field_code TEXT NOT NULL DEFAULT '';

UPDATE asset_review_standard_items
SET sheet_role = 'dictionary'
WHERE sheet_name = '02_数据字典' AND sheet_role = '';

UPDATE asset_review_standard_items
SET sheet_role = 'field_mapping'
WHERE sheet_name = '03_字段映射' AND sheet_role = '';

UPDATE asset_review_standard_items
SET sheet_role = 'report_section_mapping'
WHERE sheet_name = '09_报告章节映射' AND sheet_role = '';

UPDATE asset_review_standard_items
SET canonical_field_code = COALESCE(
  NULLIF(payload_json::jsonb ->> '标准字段编码（Field Code）', ''),
  NULLIF(payload_json::jsonb ->> '标准字段编码', ''),
  NULLIF(payload_json::jsonb ->> '字段编码', ''),
  NULLIF(payload_json::jsonb ->> 'Field Code', ''),
  ''
)
WHERE sheet_role = 'dictionary' AND canonical_field_code = '';

CREATE INDEX IF NOT EXISTS idx_asset_review_standard_items_role
  ON asset_review_standard_items(package_id, sheet_role, review_state, row_number);

UPDATE _schema_version SET version = 41;
