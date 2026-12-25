-- Schema v35: configurable, versioned appraisal data dictionary and report-template bindings.
ALTER TABLE ar_report_templates ADD COLUMN project_id TEXT REFERENCES ar_projects(project_id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_ar_templates_project_status
    ON ar_report_templates(project_id, status, updated_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ar_templates_project_code
    ON ar_report_templates(project_id, template_name);
CREATE TABLE IF NOT EXISTS ar_data_dictionary_fields (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    field_record_id TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL REFERENCES ar_projects(project_id) ON DELETE CASCADE,
    field_code TEXT NOT NULL,
    version_no INTEGER NOT NULL DEFAULT 1,
    field_name TEXT NOT NULL,
    system_name TEXT,
    business_definition TEXT,
    data_domain TEXT,
    data_type TEXT NOT NULL DEFAULT 'Text',
    unit TEXT,
    currency TEXT,
    precision_scale INTEGER,
    nullable INTEGER NOT NULL DEFAULT 1,
    normalization_json TEXT NOT NULL DEFAULT '{}',
    sensitivity_level TEXT,
    applicable_business_types_json TEXT NOT NULL DEFAULT '[]',
    source_priority TEXT,
    related_rule_ids_json TEXT NOT NULL DEFAULT '[]',
    confirmation_status TEXT NOT NULL DEFAULT 'pending',
    source_document_id TEXT,
    source_sheet TEXT,
    source_row INTEGER,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL,
    UNIQUE(project_id, field_code, version_no)
);
CREATE INDEX IF NOT EXISTS idx_ar_dictionary_code_version
    ON ar_data_dictionary_fields(project_id, field_code, version_no DESC);
CREATE INDEX IF NOT EXISTS idx_ar_dictionary_confirmation
    ON ar_data_dictionary_fields(confirmation_status, data_domain);

CREATE TABLE IF NOT EXISTS ar_template_field_mappings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mapping_record_id TEXT NOT NULL UNIQUE,
    template_version_id TEXT NOT NULL REFERENCES ar_report_template_versions(template_version_id) ON DELETE CASCADE,
    field_code TEXT NOT NULL,
    placeholder_key TEXT NOT NULL,
    source_document_id TEXT,
    source_location_json TEXT NOT NULL DEFAULT '{}',
    extraction_strategy TEXT NOT NULL DEFAULT 'manual_or_ai',
    transform_json TEXT NOT NULL DEFAULT '{}',
    required INTEGER NOT NULL DEFAULT 0,
    human_review_required INTEGER NOT NULL DEFAULT 1,
    confirmation_status TEXT NOT NULL DEFAULT 'pending',
    created_at INTEGER NOT NULL,
    UNIQUE(template_version_id, placeholder_key)
);
CREATE INDEX IF NOT EXISTS idx_ar_template_mapping_field
    ON ar_template_field_mappings(field_code);
CREATE INDEX IF NOT EXISTS idx_ar_template_mapping_status
    ON ar_template_field_mappings(template_version_id, confirmation_status);
UPDATE _schema_version SET version = 35;
