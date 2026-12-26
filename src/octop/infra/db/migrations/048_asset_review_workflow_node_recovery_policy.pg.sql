-- Persist node side-effect and idempotency declarations for safe recovery review.
ALTER TABLE asset_review_workflow_nodes
  ADD COLUMN IF NOT EXISTS recovery_policy_json TEXT NOT NULL DEFAULT '{}';
UPDATE _schema_version SET version = 48;
