-- Add a versioned report-level review workflow and retained issue history.
ALTER TABLE asset_review_reports
  ADD COLUMN workflow_status TEXT NOT NULL DEFAULT 'drafting'
  CHECK (workflow_status IN ('drafting', 'submitted', 'in_review', 'rectification', 'approved', 'finalized'));
ALTER TABLE asset_review_reports ADD COLUMN reviewer_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE asset_review_reports ADD COLUMN submitted_by INTEGER REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE asset_review_reports ADD COLUMN submitted_at INTEGER;
ALTER TABLE asset_review_reports ADD COLUMN finalized_by INTEGER REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE asset_review_reports ADD COLUMN finalized_at INTEGER;

CREATE INDEX idx_asset_review_reports_workflow
  ON asset_review_reports(workflow_status, reviewer_user_id, created_at DESC);

CREATE TABLE asset_review_report_workflow_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  report_id TEXT NOT NULL REFERENCES asset_review_reports(report_id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL,
  from_status TEXT NOT NULL,
  to_status TEXT NOT NULL,
  comment TEXT NOT NULL DEFAULT '',
  actor_user_id INTEGER NOT NULL REFERENCES users(id),
  reviewer_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  created_at INTEGER NOT NULL
);
CREATE INDEX idx_asset_review_report_workflow_events_report
  ON asset_review_report_workflow_events(report_id, id DESC);

CREATE TABLE asset_review_report_issues (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  issue_id TEXT NOT NULL UNIQUE,
  report_id TEXT NOT NULL REFERENCES asset_review_reports(report_id) ON DELETE RESTRICT,
  section_code TEXT,
  title TEXT NOT NULL,
  description TEXT NOT NULL,
  severity TEXT NOT NULL DEFAULT 'major' CHECK (severity IN ('low', 'major', 'critical')),
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'responded', 'resolved', 'closed')),
  response_text TEXT NOT NULL DEFAULT '',
  created_by INTEGER NOT NULL REFERENCES users(id),
  assigned_to INTEGER REFERENCES users(id) ON DELETE SET NULL,
  resolved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  resolved_at INTEGER
);
CREATE INDEX idx_asset_review_report_issues_report
  ON asset_review_report_issues(report_id, status, created_at DESC);

CREATE TABLE asset_review_report_issue_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  issue_id TEXT NOT NULL REFERENCES asset_review_report_issues(issue_id) ON DELETE RESTRICT,
  event_type TEXT NOT NULL,
  from_status TEXT NOT NULL,
  to_status TEXT NOT NULL,
  comment TEXT NOT NULL DEFAULT '',
  actor_user_id INTEGER NOT NULL REFERENCES users(id),
  created_at INTEGER NOT NULL
);
CREATE INDEX idx_asset_review_report_issue_events_issue
  ON asset_review_report_issue_events(issue_id, id DESC);

UPDATE _schema_version SET version = 43;
