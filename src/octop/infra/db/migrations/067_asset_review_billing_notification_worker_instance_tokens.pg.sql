-- Distinguish a logical worker ID from one concrete process incarnation.
ALTER TABLE asset_review_billing_notification_workers
  ADD COLUMN IF NOT EXISTS instance_token TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_asset_review_billing_notification_workers_instance
  ON asset_review_billing_notification_workers(worker_id, instance_token);
