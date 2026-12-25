-- Schema v36: immutable, source-traceable project facts and review lifecycle.
CREATE TABLE IF NOT EXISTS ar_project_facts (
    id BIGSERIAL PRIMARY KEY,
    fact_id TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL REFERENCES ar_projects(project_id) ON DELETE CASCADE,
    fact_key TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    field_code TEXT NOT NULL,
    subject_key TEXT,
    period_key TEXT,
    value_json TEXT NOT NULL,
    unit TEXT,
    currency TEXT,
    source_document_id TEXT NOT NULL REFERENCES ar_documents(document_id) ON DELETE RESTRICT,
    source_location_json TEXT NOT NULL DEFAULT '{}',
    extraction_method TEXT NOT NULL DEFAULT 'manual',
    confidence DOUBLE PRECISION,
    review_status TEXT NOT NULL DEFAULT 'pending',
    review_note TEXT,
    reviewed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at INTEGER,
    notes TEXT,
    supersedes_fact_id TEXT REFERENCES ar_project_facts(fact_id) ON DELETE RESTRICT,
    is_current BOOLEAN NOT NULL DEFAULT TRUE,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(project_id, fact_key, version_no),
    CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    CHECK (review_status IN ('pending', 'confirmed', 'rejected'))
);
CREATE INDEX IF NOT EXISTS idx_ar_project_facts_current
    ON ar_project_facts(project_id, is_current, review_status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_ar_project_facts_field
    ON ar_project_facts(project_id, field_code, is_current);
CREATE INDEX IF NOT EXISTS idx_ar_project_facts_source
    ON ar_project_facts(source_document_id);
UPDATE _schema_version SET version = 36;
