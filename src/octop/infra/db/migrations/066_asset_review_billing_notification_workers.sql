-- Durable process-level liveness and operational snapshots for notification workers.
CREATE TABLE IF NOT EXISTS asset_review_billing_notification_workers (
  worker_id TEXT PRIMARY KEY CHECK (length(trim(worker_id)) > 0),
  status TEXT NOT NULL CHECK (status IN ('running', 'stopped', 'failed')),
  host_name TEXT,
  process_id BIGINT,
  started_at BIGINT NOT NULL,
  heartbeat_at BIGINT NOT NULL,
  stopped_at BIGINT,
  metrics_json TEXT NOT NULL DEFAULT '{}',
  error_category TEXT,
  updated_at BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asset_review_billing_notification_workers_heartbeat
  ON asset_review_billing_notification_workers(status, heartbeat_at DESC);

UPDATE _schema_version SET version = 66;
