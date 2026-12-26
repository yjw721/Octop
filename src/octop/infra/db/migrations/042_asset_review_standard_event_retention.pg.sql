-- Preserve item-level review history even if a standard item is targeted for deletion.
ALTER TABLE asset_review_standard_events
  DROP CONSTRAINT IF EXISTS asset_review_standard_events_item_id_fkey;
ALTER TABLE asset_review_standard_events
  ADD CONSTRAINT asset_review_standard_events_item_id_fkey
  FOREIGN KEY (item_id) REFERENCES asset_review_standard_items(item_id) ON DELETE RESTRICT;

DROP INDEX IF EXISTS idx_asset_review_standard_events_item;
CREATE INDEX idx_asset_review_standard_events_item
  ON asset_review_standard_events(item_id, created_at, id);

UPDATE _schema_version SET version = 42;
