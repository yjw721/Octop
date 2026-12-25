-- Schema v34: document extraction lifecycle and diagnostics.
ALTER TABLE ar_documents ADD COLUMN IF NOT EXISTS parsed_at BIGINT;
ALTER TABLE ar_documents ADD COLUMN IF NOT EXISTS page_count INTEGER;
ALTER TABLE ar_documents ADD COLUMN IF NOT EXISTS extracted_char_count BIGINT NOT NULL DEFAULT 0;
ALTER TABLE ar_documents ADD COLUMN IF NOT EXISTS parse_error TEXT;
CREATE INDEX IF NOT EXISTS idx_ar_documents_parse_status
    ON ar_documents(parse_status, created_at);
UPDATE _schema_version SET version = 34;
