-- Schema v33: first-class asset appraisal business data, isolated from agent runtime tables.
CREATE TABLE IF NOT EXISTS ar_projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL UNIQUE,
    project_code TEXT,
    name TEXT NOT NULL,
    valuation_purpose TEXT,
    valuation_type TEXT,
    client_name TEXT,
    appraised_entity_name TEXT,
    benchmark_date TEXT,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'in_progress', 'completed', 'archived')),
    description TEXT,
    owner_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ar_projects_code
    ON ar_projects(project_code) WHERE project_code IS NOT NULL AND project_code <> '';
CREATE INDEX IF NOT EXISTS idx_ar_projects_owner_updated
    ON ar_projects(owner_user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS ar_project_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES ar_projects(project_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    member_role TEXT NOT NULL DEFAULT 'editor'
        CHECK (member_role IN ('owner', 'editor', 'reviewer', 'viewer')),
    added_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL,
    UNIQUE(project_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_ar_project_members_user
    ON ar_project_members(user_id, project_id);

CREATE TABLE IF NOT EXISTS ar_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL REFERENCES ar_projects(project_id) ON DELETE CASCADE,
    document_name TEXT NOT NULL,
    document_type TEXT NOT NULL DEFAULT 'source',
    storage_key TEXT NOT NULL,
    mime_type TEXT,
    file_size INTEGER NOT NULL DEFAULT 0,
    checksum_sha256 TEXT,
    parse_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (parse_status IN ('pending', 'processing', 'completed', 'failed')),
    extracted_text_key TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    uploaded_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ar_documents_project_created
    ON ar_documents(project_id, created_at DESC);

CREATE TABLE IF NOT EXISTS ar_report_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id TEXT NOT NULL UNIQUE,
    template_name TEXT NOT NULL,
    asset_category TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'published', 'archived')),
    created_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ar_templates_category_status
    ON ar_report_templates(asset_category, status);

CREATE TABLE IF NOT EXISTS ar_report_template_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_version_id TEXT NOT NULL UNIQUE,
    template_id TEXT NOT NULL REFERENCES ar_report_templates(template_id) ON DELETE CASCADE,
    version_no INTEGER NOT NULL,
    structure_json TEXT NOT NULL DEFAULT '{}',
    field_mapping_json TEXT NOT NULL DEFAULT '{}',
    validation_rules_json TEXT NOT NULL DEFAULT '[]',
    change_log TEXT,
    published_at INTEGER,
    created_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at INTEGER NOT NULL,
    UNIQUE(template_id, version_no)
);
CREATE INDEX IF NOT EXISTS idx_ar_template_versions_template
    ON ar_report_template_versions(template_id, version_no DESC);

CREATE TABLE IF NOT EXISTS ar_report_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_version_id TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL REFERENCES ar_projects(project_id) ON DELETE CASCADE,
    template_version_id TEXT REFERENCES ar_report_template_versions(template_version_id) ON DELETE SET NULL,
    version_no INTEGER NOT NULL,
    report_status TEXT NOT NULL DEFAULT 'draft'
        CHECK (report_status IN ('draft', 'submitted', 'reviewing', 'rectifying', 'approved', 'issued', 'superseded')),
    content_json TEXT NOT NULL DEFAULT '{}',
    document_storage_key TEXT,
    created_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at INTEGER NOT NULL,
    UNIQUE(project_id, version_no)
);
CREATE INDEX IF NOT EXISTS idx_ar_report_versions_project
    ON ar_report_versions(project_id, version_no DESC);

CREATE TABLE IF NOT EXISTS ar_review_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_task_id TEXT NOT NULL UNIQUE,
    project_id TEXT NOT NULL REFERENCES ar_projects(project_id) ON DELETE CASCADE,
    report_version_id TEXT NOT NULL REFERENCES ar_report_versions(report_version_id) ON DELETE CASCADE,
    review_round INTEGER NOT NULL DEFAULT 1,
    assigned_to_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    task_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (task_status IN ('pending', 'in_progress', 'completed', 'cancelled')),
    review_summary TEXT,
    created_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ar_review_tasks_assignee_status
    ON ar_review_tasks(assigned_to_user_id, task_status, updated_at DESC);

CREATE TABLE IF NOT EXISTS ar_review_issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_id TEXT NOT NULL UNIQUE,
    review_task_id TEXT NOT NULL REFERENCES ar_review_tasks(review_task_id) ON DELETE CASCADE,
    issue_code TEXT,
    severity TEXT NOT NULL DEFAULT 'major'
        CHECK (severity IN ('critical', 'major', 'minor', 'suggestion')),
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    issue_status TEXT NOT NULL DEFAULT 'open'
        CHECK (issue_status IN ('open', 'rectifying', 'submitted', 'resolved', 'waived')),
    created_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ar_review_issues_task_status
    ON ar_review_issues(review_task_id, issue_status);

CREATE TABLE IF NOT EXISTS ar_rectifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rectification_id TEXT NOT NULL UNIQUE,
    issue_id TEXT NOT NULL REFERENCES ar_review_issues(issue_id) ON DELETE CASCADE,
    response_text TEXT NOT NULL,
    attachment_refs_json TEXT NOT NULL DEFAULT '[]',
    rectification_status TEXT NOT NULL DEFAULT 'submitted'
        CHECK (rectification_status IN ('submitted', 'accepted', 'rejected', 'resubmitted')),
    submitted_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    reviewed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    review_comment TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ar_rectifications_issue_created
    ON ar_rectifications(issue_id, created_at DESC);

CREATE TABLE IF NOT EXISTS ar_professional_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id TEXT NOT NULL UNIQUE,
    rule_code TEXT NOT NULL,
    rule_name TEXT NOT NULL,
    rule_category TEXT NOT NULL,
    asset_category TEXT,
    version_no INTEGER NOT NULL DEFAULT 1,
    rule_definition_json TEXT NOT NULL DEFAULT '{}',
    severity TEXT NOT NULL DEFAULT 'major'
        CHECK (severity IN ('critical', 'major', 'minor', 'suggestion')),
    rule_status TEXT NOT NULL DEFAULT 'draft'
        CHECK (rule_status IN ('draft', 'published', 'disabled')),
    created_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(rule_code, version_no)
);
CREATE INDEX IF NOT EXISTS idx_ar_rules_status_category
    ON ar_professional_rules(rule_status, rule_category, asset_category);

CREATE TABLE IF NOT EXISTS ar_audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    project_id TEXT REFERENCES ar_projects(project_id) ON DELETE SET NULL,
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ar_audit_project_created
    ON ar_audit_logs(project_id, created_at DESC);
UPDATE _schema_version SET version = 33;
