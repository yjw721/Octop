-- Add fenced parse claims without expanding the constrained parse_status enum.
ALTER TABLE asset_review_documents ADD COLUMN IF NOT EXISTS parse_claim_token TEXT;
ALTER TABLE asset_review_documents ADD COLUMN IF NOT EXISTS parse_claimed_at BIGINT;
UPDATE _schema_version SET version = 79;
