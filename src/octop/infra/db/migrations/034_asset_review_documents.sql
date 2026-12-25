-- Schema v34: document extraction lifecycle and diagnostics.
ALTER TABLE ar_documents ADD COLUMN parsed_at INTEGER;
ALTER TABLE ar_documents ADD COLUMN page_count INTEGER;
ALTER TABLE ar_documents ADD COLUMN extracted_char_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE ar_documents ADD COLUMN parse_error TEXT;
CREATE INDEX IF NOT EXISTS idx_ar_documents_parse_status
    ON ar_documents(parse_status, created_at);
UPDATE _schema_version SET version = 34;
