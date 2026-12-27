import { request, requestBlob } from "../request";

export interface AssetReviewProject {
  project_id: string;
  owner_user_id: number;
  member_role?: AssetReviewProjectRole | "admin" | null;
  name: string;
  project_type: string;
  valuation_subject: string;
  status: string;
  metadata: Record<string, unknown>;
  created_at: number;
  updated_at: number;
}

export type AssetReviewProjectRole =
  | "project_owner"
  | "preparer"
  | "professional_reviewer"
  | "independent_reviewer"
  | "viewer";

export interface AssetReviewWorkflowNode {
  node_execution_id: string;
  node_id: string;
  agent_type: string;
  status: "pending" | "running" | "retry_wait" | "succeeded" | "failed" | "skipped" | "cancelled";
  attempts: number;
  max_attempts: number;
  timeout_seconds: number;
  retry_delay_seconds: number;
  error_text: string;
  output: Record<string, unknown>;
  depends_on: string[];
}

export interface AssetReviewWorkflowRunSummary {
  run_id: string;
  workflow_id: string;
  project_id: string;
  report_id?: string | null;
  created_by: number;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  created_at: number;
  updated_at: number;
  started_at?: number | null;
  finished_at?: number | null;
  node_count: number;
  succeeded_nodes: number;
  failed_nodes: number;
  running_nodes: number;
  pending_nodes: number;
  latest_event_at?: number | null;
}

export interface AssetReviewWorkflowRecoveryAnalysis {
  run_id: string;
  run_status: string;
  failed_node_ids: string[];
  affected_node_ids: string[];
  candidate_pending_node_ids: string[];
  blocked_downstream_nodes: Array<{
    node_id: string;
    status: string;
    reason: string;
  }>;
  node_recovery_policies: Array<{
    node_id: string;
    side_effect_class: "read_only" | "idempotent_write" | "non_idempotent_write" | "unknown";
    replay_assessment: string;
  }>;
  policy_blocked_node_ids: string[];
  unaffected_node_ids: string[];
  requires_operator_review: boolean;
  requires_operator_approval: true;
  automatic_replay_permitted: false;
  automatic_replay_reason: string;
}

export interface AssetReviewWorkflowRecoveryApproval {
  approval_id: string;
  run_id: string;
  requested_by: number;
  requested_at: number;
  rationale: string;
  analysis: AssetReviewWorkflowRecoveryAnalysis;
  status: "pending" | "approved" | "rejected";
  decided_by?: number | null;
  decided_at?: number | null;
  decision_comment: string;
  can_decide?: boolean;
  events: Array<{
    event_id: string;
    event_type: "requested" | "approved" | "rejected";
    actor_user_id: number;
    comment: string;
    created_at: number;
  }>;
}

export interface AssetReviewWorkflowRun {
  run_id: string;
  workflow_id: string;
  project_id?: string | null;
  report_id?: string | null;
  created_by: number;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  created_at: number;
  started_at?: number | null;
  finished_at?: number | null;
  input: Record<string, unknown>;
  config: Record<string, unknown>;
  nodes: AssetReviewWorkflowNode[];
  events: Array<Record<string, unknown>>;
}

export interface AssetReviewModelInvocation {
  invocation_id: string;
  project_id?: string | null;
  report_id?: string | null;
  workflow_run_id?: string | null;
  node_execution_id?: string | null;
  actor_user_id?: number | null;
  model_ref: string;
  operation: string;
  prompt_version: string;
  prompt_sha256: string;
  response_sha256: string;
  provider_request_id?: string | null;
  status: "succeeded" | "failed" | "timed_out";
  latency_ms: number;
  input_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
  cached_input_tokens?: number | null;
  pricing_version: string;
  pricing_currency: string;
  pricing_snapshot: Record<string, unknown>;
  pricing_effective_at?: number | null;
  input_cost?: string | null;
  output_cost?: string | null;
  cached_input_cost?: string | null;
  total_cost?: string | null;
  pricing_status: "estimated" | "usage_incomplete" | "pricing_unavailable" | "not_estimated";
  error_category: string;
  created_at: number;
  finished_at: number;
}

export interface AssetReviewModelCostSummary {
  estimated_by_currency: Array<{
    currency: string;
    invocation_count: number;
    total_cost: string;
  }>;
  estimated_by_model_and_pricing_version: Array<{
    currency: string;
    model_ref: string;
    pricing_version: string;
    invocation_count: number;
    total_cost: string;
  }>;
  estimated_by_workflow_run_and_operation: Array<{
    currency: string;
    workflow_run_id: string | null;
    operation: string;
    invocation_count: number;
    total_cost: string;
  }>;
  estimated_by_agent_node: Array<{
    currency: string;
    workflow_run_id: string | null;
    node_execution_id: string | null;
    node_id: string | null;
    agent_type: string | null;
    model_ref: string;
    pricing_version: string;
    operation: string;
    invocation_count: number;
    total_cost: string;
  }>;
  estimated_by_operation: Array<{
    currency: string;
    operation: string;
    invocation_count: number;
    total_cost: string;
  }>;
  pricing_status_counts: Record<string, number>;
  filters: {
    report_id?: string | null;
    created_after?: number | null;
    created_before?: number | null;
  };
  billing_notice: string;
}

export interface AssetReviewBillingMapping {
  mapping_id: string;
  project_id: string;
  provider_key: string;
  model_provider_name?: string;
  mapping_version: string;
  mapping: { field_map: Record<string, string>; model_provider_name?: string };
  enabled: boolean;
  created_by: number;
  created_at: number;
  updated_at: number;
}

export interface AssetReviewBillingMappingEvent {
  event_id: string;
  project_id: string;
  mapping_id: string;
  event_type: "created" | "enabled" | "disabled";
  from_enabled?: boolean | null;
  to_enabled: boolean;
  actor_user_id: number;
  created_at: number;
}

export interface AssetReviewBillingMappingValidation {
  validation_id: string;
  project_id: string;
  mapping_id: string;
  source_filename: string;
  source_sha256: string;
  validation_status: "passed" | "failed";
  record_count: number;
  valid_count: number;
  invalid_count: number;
  result: {
    missing_mapping_fields: string[];
    issues: Array<{ record_index: number; errors: string[] }>;
    issues_truncated: boolean;
    issue_limit: number;
  };
  actor_user_id: number;
  created_at: number;
}

export interface AssetReviewBillingImport {
  import_id: string;
  project_id: string;
  mapping_id: string;
  provider_key: string;
  mapping_version: string;
  source_filename: string;
  source_sha256: string;
  source_sheet_name?: string;
  status: "staged" | "reconciled" | "accepted" | "rejected";
  record_count: number;
  valid_count: number;
  invalid_count: number;
  imported_by: number;
  created_at: number;
  updated_at: number;
}

export interface AssetReviewBillingImportBatchItem {
  batch_item_id: string;
  batch_id: string;
  project_id: string;
  item_index: number;
  source_filename: string;
  source_sheet_name: string;
  status: "pending" | "processing" | "succeeded" | "failed";
  source_sha256?: string | null;
  import_id?: string | null;
  parsed_record_count?: number | null;
  error_message: string;
  attempt_count: number;
  created_at: number;
  updated_at: number;
}

export interface AssetReviewBillingImportBatch {
  batch_id: string;
  project_id: string;
  mapping_id: string;
  status: "pending" | "processing" | "completed" | "partial" | "failed";
  total_files: number;
  succeeded_files: number;
  failed_files: number;
  created_by: number;
  created_at: number;
  updated_at: number;
  items: AssetReviewBillingImportBatchItem[];
}

export interface AssetReviewBillingCandidateInvocation {
  invocation_id: string;
  provider_request_id?: string | null;
  model_ref: string;
  operation: string;
  status: string;
  created_at: number;
  finished_at: number;
  input_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
  pricing_status?: string;
  pricing_currency?: string;
  total_cost?: string | null;
}

export interface AssetReviewBillingImportLine {
  line_id: string;
  import_id: string;
  project_id: string;
  record_index: number;
  external_record_key: string;
  provider_request_id?: string | null;
  model_ref?: string | null;
  operation?: string | null;
  occurred_at?: number | null;
  currency?: string | null;
  amount?: string | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  matched_invocation_id?: string | null;
  match_status: "pending" | "matched" | "ambiguous" | "unmatched" | "mismatch" | "ignored";
  validation_errors: string[];
  raw_record: Record<string, unknown>;
  normalized_record: Record<string, unknown>;
  discrepancy: Record<string, unknown>;
  candidate_invocations: AssetReviewBillingCandidateInvocation[];
}

export interface AssetReviewModelBudget {
  budget_id: string;
  project_id: string;
  currency: string;
  budget_amount: string;
  period_start: number;
  period_end: number;
  alert_thresholds: number[];
  enabled: boolean;
  created_by: number;
  created_at: number;
  updated_at: number;
}

export interface AssetReviewModelBudgetRevision {
  revision_id: string;
  budget_id: string;
  project_id: string;
  actor_user_id: number;
  action: "created" | "updated" | "enabled" | "disabled";
  snapshot: {
    currency: string;
    budget_amount: string;
    period_start: number;
    period_end: number;
    alert_thresholds: number[];
    enabled: boolean;
  };
  created_at: number;
}

export interface AssetReviewModelBudgetAlertEvent {
  event_id: string;
  project_id: string;
  budget_id: string;
  event_key: string;
  event_type: "threshold_reached" | "over_budget";
  threshold_percent?: number | null;
  currency: string;
  budget_amount: string;
  consumed_amount: string;
  consumption_percent: number;
  period_start: number;
  period_end: number;
  status: "open" | "acknowledged" | "closed";
  observed_at: number;
  updated_at: number;
  updated_by?: number | null;
}

export interface AssetReviewModelBudgetAlertEventHistory {
  history_id: string;
  event_id: string;
  project_id: string;
  actor_user_id: number;
  action: "acknowledged" | "closed" | "reopened";
  comment: string;
  created_at: number;
}

export interface AssetReviewModelBudgetSummary {
  budget_id: string;
  project_id: string;
  currency: string;
  budget_amount: string;
  consumed_amount: string;
  remaining_amount: string;
  consumption_percent: number;
  alert_thresholds: number[];
  reached_thresholds: number[];
  estimated_invocation_count: number;
  period_start: number;
  period_end: number;
  enabled: boolean;
  over_budget: boolean;
}

export interface AssetReviewProjectMember {
  project_id: string;
  user_id: number;
  role: AssetReviewProjectRole;
  added_by?: number | null;
  created_at: number;
  username?: string;
  display_name?: string | null;
  email?: string | null;
  disabled?: number;
}

export interface AssetReviewProjectMemberEvent {
  event_id: string;
  project_id: string;
  user_id: number;
  action: "added" | "role_changed" | "removed";
  from_role: string;
  to_role: string;
  actor_user_id: number;
  created_at: number;
}

export interface AssetReviewFactProposal {
  proposal_id: string;
  project_id: string;
  source_document_id: string;
  standard_binding_id: string;
  field_code: string;
  candidate_value: unknown;
  subject_key: string;
  period_key: string;
  unit: string;
  currency?: string;
  consolidation_scope?: string;
  source_priority?: number;
  scope_metadata?: Record<string, unknown>;
  matched_alias: string;
  confidence: number;
  source_locator: Record<string, unknown>;
  source_text: string;
  status: "pending" | "confirmed" | "rejected";
  revision_number?: number;
  revision_rationale?: string;
  fact_version_id?: string | null;
  review_comment: string;
  created_at: number;
  reviewed_at?: number | null;
}

export interface AssetReviewFact {
  fact_version_id: string;
  fact_key: string;
  project_id: string;
  version: number;
  field_code: string;
  subject_key: string;
  period_key: string;
  value: unknown;
  unit: string;
  currency?: string;
  consolidation_scope?: string;
  source_priority?: number;
  scope_metadata?: Record<string, unknown>;
  source_locator: Record<string, unknown>;
  status: "pending" | "confirmed" | "rejected";
  review_comment?: string | null;
}

export interface AssetReviewTemplateVariable {
  variable_id: string;
  template_id: string;
  variable_name: string;
  occurrence_count: number;
  locations: Array<Record<string, unknown>>;
  mapping_status: "pending" | "mapped" | "ignored";
  field_code?: string | null;
  mapping_comment: string;
}

export interface AssetReviewTemplateEvent {
  event_id: string;
  template_id: string;
  variable_id?: string | null;
  event_type: string;
  payload: Record<string, unknown>;
  actor_user_id: number;
  created_at: number;
}

export interface AssetReviewReportTemplate {
  template_id: string;
  project_id: string;
  source_document_id: string;
  template_code: string;
  name: string;
  business_type: string;
  report_type: string;
  version: number;
  source_sha256: string;
  standard_package_id?: string | null;
  status: "draft" | "published" | "retired";
  structure: {
    headings?: Array<{ text: string; style?: string; locator?: Record<string, unknown> }>;
    table_count?: number;
    paragraph_count?: number;
    section_count?: number;
  };
  variable_count: number;
  pending_count: number;
  variables?: AssetReviewTemplateVariable[];
  created_at: number;
  published_at?: number | null;
}

export interface AssetReviewBillingAnalytics {
  project_id: string;
  total_lines: number;
  match_status_counts: Record<string, number>;
  by_provider_model_currency: Array<{
    provider_key: string; model_ref: string; currency: string; line_count: number;
    match_status_counts: Record<string, number>; billed_amount: string;
    billed_amount_count: number; comparable_estimated_cost: string;
    comparable_cost_count: number; amount_delta: string; amount_comparison_count: number;
    cost_unavailable_count: number; currency_mismatch_count: number;
    input_token_delta: number; input_token_comparison_count: number;
    output_token_delta: number; output_token_comparison_count: number;
    token_unavailable_count: number;
  }>;
  by_currency: Array<{
    currency: string; billed_amount: string; billed_line_count: number;
    comparable_estimated_cost: string; comparable_cost_count: number;
    amount_delta: string; amount_comparison_count: number;
  }>;
  discrepancy_reason_counts: Record<string, number>;
  billing_only_line_count: number;
  platform_only_invocation_count: number;
  comparison_policy: Record<string, boolean>;
}

export interface AssetReviewUnbilledInvocation {
  invocation_id: string;
  report_id?: string | null;
  workflow_run_id?: string | null;
  node_execution_id?: string | null;
  provider_request_id?: string | null;
  model_ref: string;
  operation: string;
  status: string;
  latency_ms: number;
  input_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
  pricing_status: "estimated" | "usage_incomplete" | "pricing_unavailable" | "not_estimated";
  pricing_currency?: string;
  total_cost?: string | null;
  created_at: number;
  finished_at: number;
}

export interface AssetReviewBillingReviewTask {
  task_id: string;
  project_id: string;
  import_id: string;
  line_id: string;
  status: "open" | "assigned" | "in_progress" | "completed" | "cancelled";
  assigned_to?: number | null;
  assignee_username?: string | null;
  created_by: number;
  created_at: number;
  updated_at: number;
  completed_at?: number | null;
  task_type?: string | null;
  sla_policy_id?: string | null;
  due_at?: number | null;
  record_index: number;
  external_record_key: string;
  provider_request_id?: string | null;
  model_ref?: string | null;
  operation?: string | null;
  occurred_at?: number | null;
  currency?: string | null;
  amount?: string | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  match_status: "pending" | "matched" | "ambiguous" | "unmatched" | "mismatch" | "ignored";
  discrepancy: Record<string, unknown>;
  provider_key: string;
  source_filename: string;
}


export interface AssetReviewBillingSlaPolicy {
  policy_id: string;
  project_id: string;
  task_type: string;
  duration_seconds: number;
  enabled: boolean;
  created_by: number;
  created_at: number;
  updated_at: number;
}

export interface AssetReviewBillingSlaNotificationRule {
  rule_id: string;
  project_id: string;
  task_type: string;
  trigger_type: "before_due" | "after_due";
  threshold_seconds: number;
  escalation_level: number;
  recipient_strategy: "assignee" | "project_owner" | "project_role" | "explicit_user";
  recipient_role?: string | null;
  recipient_user_id?: number | null;
  channel_key: string;
  enabled: boolean;
  config: Record<string, unknown>;
  created_by: number;
  created_at: number;
  updated_at: number;
}

export interface AssetReviewBillingSlaNotificationRuleRevision {
  revision_id: string;
  project_id: string;
  rule_id: string;
  revision_number: number;
  snapshot: Record<string, unknown>;
  action: "created" | "updated" | "enabled" | "disabled";
  actor_user_id: number;
  created_at: number;
}

export interface AssetReviewBillingNotification {
  notification_id: string;
  project_id: string;
  task_id: string;
  rule_id: string;
  recipient_user_id?: number | null;
  channel_key: string;
  dedupe_key: string;
  payload: Record<string, unknown>;
  status: "pending" | "processing" | "sent" | "failed" | "dead" | "cancelled";
  attempt_count: number;
  available_at: number;
  lease_owner?: string | null;
  lease_expires_at?: number | null;
  last_error?: string | null;
  created_at: number;
  updated_at: number;
  sent_at?: number | null;
}

export interface AssetReviewBillingNotificationEvent {
  event_id: string;
  project_id: string;
  notification_id: string;
  event_type: "queued" | "claimed" | "delivered" | "failed" | "retried" | "dead_lettered" | "cancelled";
  attempt_number: number;
  worker_id?: string | null;
  detail: Record<string, unknown>;
  created_at: number;
}

export interface AssetReviewBillingNotificationDeliverySummary {
  total_notifications: number;
  pending: number;
  processing: number;
  sent: number;
  failed: number;
  dead: number;
  cancelled: number;
  average_delivery_seconds?: number | null;
  average_attempts_for_delivery?: number | null;
  delivery_success_rate?: number | null;
  delivery_failure_rate?: number | null;
  terminal_delivery_count: number;
  by_channel: Array<{
    channel_key: string;
    total_notifications: number;
    sent: number;
    failed: number;
    dead: number;
    cancelled: number;
  }>;
  by_task_type: Array<{
    task_type: string;
    total_notifications: number;
    sent: number;
    failed: number;
    dead: number;
    cancelled: number;
  }>;
  filters: {
    channel_key?: string | null;
    task_type?: string | null;
    created_after?: number | null;
    created_before?: number | null;
  };
}

export interface AssetReviewBillingSlaPolicyRevision {
  revision_id: string;
  project_id: string;
  policy_id: string;
  task_type: string;
  duration_seconds: number;
  enabled: boolean;
  action: "created" | "updated" | "enabled" | "disabled";
  actor_user_id: number;
  created_at: number;
}

export interface AssetReviewBillingTaskExtensionRequest {
  request_id: string;
  project_id: string;
  task_id: string;
  requested_by: number;
  current_due_at?: number | null;
  requested_due_at: number;
  rationale: string;
  status: "pending" | "approved" | "rejected";
  decided_by?: number | null;
  decision_comment: string;
  created_at: number;
  decided_at?: number | null;
}

export interface AssetReviewBillingSlaMetrics {
  total_tasks: number;
  sla_tasks: number;
  completed_tasks: number;
  cancelled_tasks: number;
  completed_on_time: number;
  completed_late: number;
  active_overdue: number;
  completion_rate: number | null;
  on_time_rate: number | null;
  average_processing_seconds: number | null;
  average_lateness_seconds: number | null;
  average_active_overdue_seconds: number | null;
}

export interface AssetReviewBillingSlaSummary {
  project_id: string;
  as_of: number;
  filters: {
    assigned_to: number | null;
    task_type: string | null;
    created_after: number | null;
    created_before: number | null;
  };
  overall: AssetReviewBillingSlaMetrics;
  by_task_type: Array<AssetReviewBillingSlaMetrics & { key: string }>;
  by_assignee: Array<AssetReviewBillingSlaMetrics & { key: string; label: string }>;
}

export interface AssetReviewBillingOverdueTask extends Pick<
  AssetReviewBillingReviewTask,
  "task_id" | "project_id" | "task_type" | "sla_policy_id" | "due_at" | "status" | "assigned_to" | "created_at" | "updated_at"
> {
  overdue_seconds: number;
  sla_state: "overdue";
  assignee_username?: string | null;
  line_id: string;
  import_id: string;
  match_status: AssetReviewBillingReviewTask["match_status"];
}

export interface AssetReviewBillingReviewTaskDetail extends AssetReviewBillingReviewTask {
  billing_line: {
    line_id: string;
    record_index: number;
    external_record_key: string;
    provider_request_id?: string | null;
    model_ref?: string | null;
    operation?: string | null;
    occurred_at?: number | null;
    currency?: string | null;
    amount?: string | null;
    input_tokens?: number | null;
    output_tokens?: number | null;
    match_status: AssetReviewBillingReviewTask["match_status"];
    matched_invocation_id?: string | null;
    raw_record: Record<string, unknown>;
    normalized_record: Record<string, unknown>;
    validation_errors: unknown[];
    discrepancy: Record<string, unknown>;
    candidate_invocations: Array<{
      invocation_id: string;
      provider_request_id?: string | null;
      model_ref?: string | null;
      operation?: string | null;
      status: string;
      created_at: number;
      finished_at?: number | null;
      input_tokens?: number | null;
      output_tokens?: number | null;
      total_tokens?: number | null;
      pricing_status?: string | null;
      pricing_currency?: string | null;
      total_cost?: string | null;
    }>;
  };
}

export interface AssetReviewBillingReviewTaskState {
  task_id: string;
  project_id: string;
  import_id: string;
  line_id: string;
  status: AssetReviewBillingReviewTask["status"];
  assigned_to?: number | null;
  created_by: number;
  created_at: number;
  updated_at: number;
  completed_at?: number | null;
}

export interface AssetReviewBillingReviewTaskNote {
  note_id: string;
  project_id: string;
  task_id: string;
  parent_note_id?: string | null;
  note_type: "review" | "reply" | "decision";
  content: string;
  created_by: number;
  created_at: number;
  evidence: Array<{
    evidence_id: string;
    filename: string;
    sha256: string;
    byte_size: number;
  }>;
}

export interface AssetReviewBillingReviewTaskEvidence {
  evidence_id: string;
  project_id: string;
  task_id: string;
  uploaded_by: number;
  filename: string;
  media_type: string;
  byte_size: number;
  sha256: string;
  description: string;
  created_at: number;
}

export interface AssetReviewBillingReviewTaskEvent {
  event_id: string;
  task_id: string;
  project_id: string;
  actor_user_id: number;
  event_type: "created" | "assigned" | "unassigned" | "status_changed";
  from_status?: string | null;
  to_status?: string | null;
  from_assignee?: number | null;
  to_assignee?: number | null;
  comment: string;
  created_at: number;
}

export type AssetReviewConfigurationStatus =
  | "draft"
  | "testing"
  | "pending_approval"
  | "published"
  | "retired";

export interface AssetReviewConfigurationRevision {
  revision_id: string;
  owner_user_id: number;
  config_type: string;
  config_key: string;
  version: number;
  schema_version: number;
  configuration: Record<string, unknown>;
  configuration_sha256: string;
  status: AssetReviewConfigurationStatus;
  created_by: number;
  created_at: number;
  published_by?: number | null;
  published_at?: number | null;
  retired_at?: number | null;
}

export interface AssetReviewConfigurationEvent {
  event_id: string;
  revision_id: string;
  event_type: string;
  previous_status: string;
  new_status: string;
  comment: string;
  payload: Record<string, unknown>;
  actor_user_id: number;
  created_at: number;
}

export interface AssetReviewConfigurationValidationRun {
  validation_id: string;
  revision_id: string;
  validator_version: string;
  configuration_sha256: string;
  status: "passed" | "failed";
  diagnostics: Array<Record<string, unknown>>;
  executed_by: number;
  executed_at: number;
}

export interface AssetReviewProjectStandardPackageBinding {
  binding_id: string;
  project_id: string;
  binding_sequence: number;
  package_id: string;
  package_version_number: number;
  source_sha256: string;
  profile_sha256: string;
  snapshot_sha256: string;
  snapshot_schema_version: number;
  binding_action: "bind" | "rollback";
  rollback_target_binding_id: string | null;
  bound_by: number;
  bound_at: number;
  package_name: string;
  package_status: "draft" | "active" | "archived";
  package_owner_user_id: number;
  package_snapshot: Record<string, unknown>;
}

export interface AssetReviewProjectConfigurationBinding {
  binding_id: string;
  project_id: string;
  revision_id: string;
  config_type: string;
  config_key: string;
  schema_version: number;
  configuration_snapshot: Record<string, unknown>;
  configuration_sha256: string;
  schema_revision_id?: string | null;
  schema_snapshot?: Record<string, unknown> | null;
  schema_sha256?: string | null;
  validation_run_id?: string | null;
  bound_by: number;
  bound_at: number;
}

export const assetReviewApi = {
  listProjects: () =>
    request<{ items: AssetReviewProject[] }>("/asset-review/projects"),
  createProject: (body: {
    name: string;
    project_type: string;
    valuation_subject: string;
  }) =>
    request<{ project: AssetReviewProject }>("/asset-review/projects", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  listProjectMembers: (projectId: string) =>
    request<{ items: AssetReviewProjectMember[] }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/members`,
    ),
  searchProjectUserDirectory: (projectId: string, query: string) =>
    request<{ items: Array<{ user_id: number; username: string; display_name?: string | null; email?: string | null }> }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/user-directory?q=${encodeURIComponent(query)}`,
    ),
  listProjectMemberEvents: (projectId: string) =>
    request<{ items: AssetReviewProjectMemberEvent[] }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/member-events`,
    ),
  addProjectMember: (
    projectId: string,
    body: { user_id: number; role: Exclude<AssetReviewProjectRole, "project_owner"> },
  ) =>
    request<{ member: AssetReviewProjectMember }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/members`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  updateProjectMemberRole: (
    projectId: string,
    userId: number,
    role: Exclude<AssetReviewProjectRole, "project_owner">,
  ) =>
    request<{ member: AssetReviewProjectMember }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/members/${userId}`,
      { method: "PATCH", body: JSON.stringify({ role }) },
    ),
  removeProjectMember: (projectId: string, userId: number) =>
    request<void>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/members/${userId}`,
      { method: "DELETE" },
    ),
  listFactProposals: (
    projectId: string,
    status?: "pending" | "confirmed" | "rejected",
  ) => {
    const query = status ? `?status=${encodeURIComponent(status)}` : "";
    return request<{ items: AssetReviewFactProposal[] }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/fact-proposals${query}`,
    );
  },
  generateFactProposals: (
    projectId: string,
    documentId: string,
    scope: {
      subject_key?: string;
      period_key?: string;
      currency?: string;
      consolidation_scope?: string;
      source_priority?: number;
      scope_metadata?: Record<string, unknown>;
    } = {},
  ) =>
    request<{
      document_id: string;
      standard_binding_id: string;
      dictionary_count: number;
      proposal_count: number;
      unmatched_required_mappings: Array<{
        mapping_code?: string;
        field_code: string;
        source_file_type?: string;
        source_sheet_or_section?: string;
        source_location?: string;
        sample_file_id?: string;
        applicable_conditions?: string;
        source_type_match?: boolean;
      }>;
      scope_suggestions: {
        client_name_candidates: Array<{
          value: string;
          matched_label: string;
          source_text: string;
          source_locator: Record<string, unknown>;
        }>;
        subject_name_candidates: Array<{
          value: string;
          matched_label: string;
          source_text: string;
          source_locator: Record<string, unknown>;
        }>;
        period_candidates: Array<{
          value: string;
          matched_label: string;
          source_text: string;
          source_locator: Record<string, unknown>;
        }>;
        valuation_date_candidates: Array<{
          value: string;
          matched_label: string;
          source_text: string;
          source_locator: Record<string, unknown>;
        }>;
        currency_candidates: Array<{
          value: string;
          matched_label: string;
          source_text: string;
          source_locator: Record<string, unknown>;
        }>;
        consolidation_scope_candidates: Array<{
          value: string;
          matched_label: string;
          source_text: string;
          source_locator: Record<string, unknown>;
        }>;
        requires_professional_confirmation: boolean;
      };
      items: AssetReviewFactProposal[];
      confirmation_policy: string;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/documents/${encodeURIComponent(documentId)}/fact-proposals`,
      { method: "POST", body: JSON.stringify(scope) },
    ),
  reviseFactProposal: (
    proposalId: string,
    body: {
      candidate_value: unknown;
      subject_key: string;
      period_key: string;
      unit: string;
      currency: string;
      consolidation_scope: string;
      source_priority: number;
      scope_metadata?: Record<string, unknown>;
      rationale: string;
    },
  ) =>
    request<{
      proposal: AssetReviewFactProposal;
      revisions: Array<Record<string, unknown>>;
    }>(
      `/asset-review/fact-proposals/${encodeURIComponent(proposalId)}/revise`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  reviewFactProposal: (
    proposalId: string,
    decision: "confirmed" | "rejected",
    comment = "",
  ) =>
    request<{
      proposal: AssetReviewFactProposal;
      events: Array<Record<string, unknown>>;
      fact: AssetReviewFact | null;
    }>(
      `/asset-review/fact-proposals/${encodeURIComponent(proposalId)}/review`,
      { method: "POST", body: JSON.stringify({ decision, comment }) },
    ),
  listFacts: (projectId: string) =>
    request<{ items: AssetReviewFact[] }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/facts`,
    ),
  createFact: (
    projectId: string,
    body: {
      field_code: string;
      subject_key: string;
      period_key: string;
      value: unknown;
      unit: string;
      currency?: string;
      consolidation_scope?: string;
      source_priority?: number;
      scope_metadata?: Record<string, unknown>;
      source_document_id?: string;
      source_locator?: Record<string, unknown>;
    },
  ) =>
    request<{ fact: AssetReviewFact }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/facts`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  listDocuments: (projectId: string) =>
    request<{ items: AssetReviewDocument[] }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/documents`,
    ),
  uploadDocument: (projectId: string, file: File) =>
    request<{ document: AssetReviewDocument }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/documents`,
      {
        method: "POST",
        body: file,
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Asset-Review-Filename": encodeURIComponent(file.name),
        },
      },
    ),
  parseDocument: (documentId: string) =>
    request<{
      document_id: string;
      parse_status: string;
      block_count: number;
      reused?: boolean;
    }>(
      `/asset-review/documents/${encodeURIComponent(documentId)}/parse`,
      { method: "POST" },
    ),
  enqueueDocumentParse: (documentId: string) =>
    request<{ run: AssetReviewWorkflowRun; queued: boolean }>(
      `/asset-review/documents/${encodeURIComponent(documentId)}/parse-async`,
      { method: "POST" },
    ),
  getDocumentText: (documentId: string) =>
    request<{ document_id: string; items: AssetReviewSourceBlock[] }>(
      `/asset-review/documents/${encodeURIComponent(documentId)}/text`,
    ),
  downloadDocument: (documentId: string) =>
    requestBlob(`/asset-review/documents/${encodeURIComponent(documentId)}/download`),
  deleteDocument: (documentId: string) =>
    request<void>(`/asset-review/documents/${encodeURIComponent(documentId)}`, {
      method: "DELETE",
    }),
  previewStandardWorkbook: (file: File) =>
    request<{
      filename: string;
      source_sha256: string;
      profile_sha256: string;
      summary: Record<string, unknown>;
      item_count: number;
      preview_items: AssetReviewStandardWorkbookPreviewItem[];
    }>("/asset-review/standards/packages/preview", {
      method: "POST",
      body: file,
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Asset-Review-Filename": encodeURIComponent(file.name),
      },
    }),
  downloadStandardWorkbook: (packageId: string) =>
    requestBlob(
      `/asset-review/standards/packages/${encodeURIComponent(packageId)}/source`,
    ),
  importStandardWorkbook: (file: File, expectedProfileSha256?: string) =>
    request<{ package: AssetReviewStandardPackage; duplicate: boolean }>(
      "/asset-review/standards/packages/import",
      {
        method: "POST",
        body: file,
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Asset-Review-Filename": encodeURIComponent(file.name),
          ...(expectedProfileSha256
            ? { "X-Asset-Review-Profile-SHA256": expectedProfileSha256 }
            : {}),
        },
      },
    ),
  listStandardPackages: (limit = 100, offset = 0) => {
    const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    return request<{
      items: AssetReviewStandardPackage[];
      total: number;
      has_more: boolean;
      limit: number;
      offset: number;
    }>(`/asset-review/standards/packages?${query.toString()}`);
  },
  getStandardPackage: (
    packageId: string,
    limit = 100,
    offset = 0,
    sheetRole?: string,
  ) => {
    const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (sheetRole) query.set("sheet_role", sheetRole);
    return request<{
      package: AssetReviewStandardPackage;
      items: AssetReviewStandardItem[];
      total: number;
      has_more: boolean;
      limit: number;
      offset: number;
    }>(
      `/asset-review/standards/packages/${encodeURIComponent(packageId)}?${query.toString()}`,
    );
  },
  compareStandardPackages: (packageId: string, againstPackageId: string) =>
    request<{
      base_package_id: string;
      target_package_id: string;
      base_item_count: number;
      target_item_count: number;
      added_count: number;
      removed_count: number;
      changed_count: number;
      unchanged_count: number;
      added: Array<Record<string, unknown>>;
      removed: Array<Record<string, unknown>>;
      changed: Array<{ before: Record<string, unknown>; after: Record<string, unknown> }>;
      truncated: boolean;
    }>(
      `/asset-review/standards/packages/${encodeURIComponent(packageId)}/compare?against_package_id=${encodeURIComponent(againstPackageId)}`,
    ),
  listStandardPackageEvents: (packageId: string) =>
    request<{ items: AssetReviewStandardPackageEvent[] }>(
      `/asset-review/standards/packages/${encodeURIComponent(packageId)}/events`,
    ),
  listStandardItemEvents: (itemId: string) =>
    request<{ items: AssetReviewStandardItemEvent[] }>(
      `/asset-review/standards/items/${encodeURIComponent(itemId)}/events`,
    ),
  reviewStandardItem: (
    itemId: string,
    decision: "confirmed" | "rejected",
    comment = "",
  ) =>
    request<{ item: AssetReviewStandardItem }>(
      `/asset-review/standards/items/${encodeURIComponent(itemId)}/review`,
      { method: "POST", body: JSON.stringify({ decision, comment }) },
    ),
  reviewStandardItems: (
    packageId: string,
    itemIds: string[],
    decision: "confirmed" | "rejected",
    comment = "",
  ) =>
    request<{ items: AssetReviewStandardItem[]; reviewed_count: number }>(
      `/asset-review/standards/packages/${encodeURIComponent(packageId)}/review`,
      { method: "POST", body: JSON.stringify({ item_ids: itemIds, decision, comment }) },
    ),
  activateStandardPackage: (packageId: string) =>
    request<{ package: AssetReviewStandardPackage }>(
      `/asset-review/standards/packages/${encodeURIComponent(packageId)}/activate`,
      { method: "POST" },
    ),
  listWorkflowRuns: (projectId: string, status?: string, limit = 50, offset = 0) => {
    const query = new URLSearchParams();
    if (status) query.set("status", status);
    query.set("limit", String(limit));
    query.set("offset", String(offset));
    return request<{
      items: AssetReviewWorkflowRunSummary[];
      has_more: boolean;
      limit: number;
      offset: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/workflow-runs?${query.toString()}`,
    );
  },
  getWorkflowRun: (runId: string) =>
    request<{ run: AssetReviewWorkflowRun }>(
      `/asset-review/workflow-runs/${encodeURIComponent(runId)}`,
    ),
  analyzeWorkflowRunRecovery: (runId: string) =>
    request<{ analysis: AssetReviewWorkflowRecoveryAnalysis }>(
      `/asset-review/workflow-runs/${encodeURIComponent(runId)}/recovery-analysis`,
    ),
  listWorkflowRecoveryApprovals: (runId: string) =>
    request<{ items: AssetReviewWorkflowRecoveryApproval[]; can_request: boolean }>(
      `/asset-review/workflow-runs/${encodeURIComponent(runId)}/recovery-approvals`,
    ),
  requestWorkflowRecoveryApproval: (runId: string, rationale: string) =>
    request<{ approval: AssetReviewWorkflowRecoveryApproval; replay_enqueued: false }>(
      `/asset-review/workflow-runs/${encodeURIComponent(runId)}/recovery-approvals`,
      { method: "POST", body: JSON.stringify({ rationale }) },
    ),
  decideWorkflowRecoveryApproval: (
    approvalId: string,
    decision: "approved" | "rejected",
    comment: string,
  ) =>
    request<{ approval: AssetReviewWorkflowRecoveryApproval; replay_enqueued: false }>(
      `/asset-review/recovery-approvals/${encodeURIComponent(approvalId)}/decision`,
      { method: "POST", body: JSON.stringify({ decision, comment }) },
    ),
  retryWorkflowRun: (runId: string) =>
    request<{ run: AssetReviewWorkflowRun }>(
      `/asset-review/workflow-runs/${encodeURIComponent(runId)}/retry`,
      { method: "POST" },
    ),
  cancelWorkflowRun: (runId: string) =>
    request<{ run: AssetReviewWorkflowRun }>(
      `/asset-review/workflow-runs/${encodeURIComponent(runId)}/cancel`,
      { method: "POST" },
    ),
  listModelBudgetRevisions: (projectId: string, budgetId: string, limit = 50, offset = 0) =>
    request<{ items: AssetReviewModelBudgetRevision[]; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/model-budgets/${encodeURIComponent(budgetId)}/revisions?limit=${limit}&offset=${offset}`,
    ),
  evaluateModelBudgetAlertEvents: (projectId: string) =>
    request<{ created_count: number; items: AssetReviewModelBudgetAlertEvent[] }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/model-budget-alert-events/evaluate`,
      { method: "POST" },
    ),
  listModelBudgetAlertEvents: (
    projectId: string,
    filters?: { status?: AssetReviewModelBudgetAlertEvent["status"]; limit?: number; offset?: number },
  ) => {
    const params = new URLSearchParams();
    if (filters?.status) params.set("status", filters.status);
    params.set("limit", String(filters?.limit ?? 50));
    params.set("offset", String(filters?.offset ?? 0));
    return request<{
      items: AssetReviewModelBudgetAlertEvent[];
      total: number;
      limit: number;
      offset: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/model-budget-alert-events?${params.toString()}`,
    );
  },
  updateModelBudgetAlertEventStatus: (
    projectId: string,
    eventId: string,
    status: AssetReviewModelBudgetAlertEvent["status"],
    comment = "",
  ) =>
    request<{ event: AssetReviewModelBudgetAlertEvent }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/model-budget-alert-events/${encodeURIComponent(eventId)}/status`,
      { method: "POST", body: JSON.stringify({ status, comment }) },
    ),
  listModelBudgetAlertEventHistory: (
    projectId: string,
    eventId: string,
    limit = 50,
    offset = 0,
  ) =>
    request<{
      items: AssetReviewModelBudgetAlertEventHistory[];
      limit: number;
      offset: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/model-budget-alert-events/${encodeURIComponent(eventId)}/history?limit=${limit}&offset=${offset}`,
    ),
  listBillingMappingProfiles: (projectId: string, includeDisabled = false) =>
    request<{ items: AssetReviewBillingMapping[] }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-mapping-profiles?include_disabled=${includeDisabled}`,
    ),
  validateBillingMappingProfile: (
    projectId: string, mappingId: string, file: File, sheetName?: string,
  ) => {
    const params = new URLSearchParams({ filename: file.name });
    if (sheetName) params.set("sheet_name", sheetName);
    return request<{ validation: AssetReviewBillingMappingValidation }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-mapping-profiles/${encodeURIComponent(mappingId)}/validate?${params.toString()}`,
      { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file },
    );
  },
  listBillingMappingValidations: (
    projectId: string, mappingId: string, limit = 20, offset = 0,
  ) => request<{
    items: AssetReviewBillingMappingValidation[];
    total: number;
    limit: number;
    offset: number;
  }>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-mapping-profiles/${encodeURIComponent(mappingId)}/validations?limit=${limit}&offset=${offset}`,
  ),
  disableBillingMappingProfile: (projectId: string, mappingId: string) =>
    request<{ mapping: AssetReviewBillingMapping }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-mapping-profiles/${encodeURIComponent(mappingId)}/disable`,
      { method: "POST" },
    ),
  publishBillingMappingProfile: (projectId: string, mappingId: string) =>
    request<{ mapping: AssetReviewBillingMapping }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-mapping-profiles/${encodeURIComponent(mappingId)}/publish`,
      { method: "POST" },
    ),
  listBillingMappingProfileEvents: (
    projectId: string,
    mappingId: string,
    limit = 50,
    offset = 0,
  ) =>
    request<{
      items: AssetReviewBillingMappingEvent[];
      total: number;
      limit: number;
      offset: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-mapping-profiles/${encodeURIComponent(mappingId)}/events?limit=${limit}&offset=${offset}`,
    ),
  saveBillingMappingProfile: (
    projectId: string,
    body: {
      provider_key: string;
      model_provider_name?: string;
      mapping_version: string;
      field_map: Record<string, string>;
      enabled?: boolean;
    },
  ) =>
    request<{ mapping: AssetReviewBillingMapping }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-mapping-profiles`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  listBillingImports: (projectId: string, limit = 50, offset = 0) =>
    request<{ items: AssetReviewBillingImport[]; total: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-imports?limit=${limit}&offset=${offset}`,
    ),
  createBillingImport: (
    projectId: string,
    body: {
      mapping_id: string;
      source_filename: string;
      records: Array<Record<string, unknown>>;
    },
  ) =>
    request<{ import: AssetReviewBillingImport }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-imports`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  inspectBillingWorkbookWorksheets: (projectId: string, file: File) =>
    request<{
      worksheets: Array<{ name: string; state: string }>;
      requires_selection: boolean;
      worksheet_count: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-imports/file/worksheets?filename=${encodeURIComponent(file.name)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      },
    ),
  previewBillingFileMapping: (
    projectId: string,
    mappingId: string,
    file: File,
    sheetName?: string,
  ) => {
    const params = new URLSearchParams({
      mapping_id: mappingId,
      filename: file.name,
      sample_limit: "10",
    });
    if (sheetName) params.set("sheet_name", sheetName);
    return request<{
      mapping_id: string;
      mapping_version: string;
      provider_key: string;
      total_record_count: number;
      sample_count: number;
      missing_mapping_fields: string[];
      samples: Array<{
        record_index: number;
        normalized: Record<string, unknown>;
        missing_values: string[];
      }>;
      persisted: false;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-imports/file/preview?${params.toString()}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      },
    );
  },
  createBillingImportBatch: (
    projectId: string,
    mappingId: string,
    items: Array<{ source_filename: string; source_sheet_name?: string }>,
  ) => request<{ batch: AssetReviewBillingImportBatch }>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-import-batches`,
    {
      method: "POST",
      body: JSON.stringify({
        mapping_id: mappingId,
        items: items.map((item) => ({
          source_filename: item.source_filename,
          source_sheet_name: item.source_sheet_name ?? "",
        })),
      }),
    },
  ),
  listBillingImportBatches: (projectId: string, limit = 50, offset = 0) =>
    request<{ items: AssetReviewBillingImportBatch[]; total: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-import-batches?limit=${limit}&offset=${offset}`,
    ),
  getBillingImportBatch: (projectId: string, batchId: string) =>
    request<{ batch: AssetReviewBillingImportBatch }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-import-batches/${encodeURIComponent(batchId)}`,
    ),
  retryBillingImportBatchItem: (projectId: string, batchId: string, batchItemId: string) =>
    request<{ batch: AssetReviewBillingImportBatch }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-import-batches/${encodeURIComponent(batchId)}/items/${encodeURIComponent(batchItemId)}/retry`,
      { method: "POST" },
    ),
  recoverStaleBillingImportBatchItems: (
    projectId: string,
    options: { staleAfterSeconds?: number; batchId?: string } = {},
  ) => {
    const params = new URLSearchParams({
      stale_after_seconds: String(options.staleAfterSeconds ?? 900),
    });
    if (options.batchId) params.set("batch_id", options.batchId);
    return request<{ recovered_count: number; items: Array<{ batch_id: string; batch_item_id: string }> }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-import-batches/recover-stale?${params.toString()}`,
      { method: "POST" },
    );
  },
  createBillingFileImport: (
    projectId: string,
    mappingId: string,
    file: File,
    sheetName?: string,
    batchId?: string,
    batchItemId?: string,
  ) => {
    const params = new URLSearchParams({
      mapping_id: mappingId,
      filename: file.name,
    });
    if (sheetName) params.set("sheet_name", sheetName);
    if (batchId) params.set("batch_id", batchId);
    if (batchItemId) params.set("batch_item_id", batchItemId);
    return request<{
      import: AssetReviewBillingImport;
      parsed_record_count: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-imports/file?${params.toString()}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      },
    );
  },
  reconcileBillingImport: (projectId: string, importId: string) =>
    request<{
      import: AssetReviewBillingImport;
      counts: Record<"matched" | "ambiguous" | "unmatched" | "mismatch", number>;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-imports/${encodeURIComponent(importId)}/reconcile`,
      { method: "POST" },
    ),
  reviewBillingImportLine: (
    projectId: string, importId: string, lineId: string,
    body: { decision: "confirm" | "reject"; rationale: string; invocation_id?: string },
  ) => request<AssetReviewBillingImportLine>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-imports/${encodeURIComponent(importId)}/lines/${encodeURIComponent(lineId)}/review`,
    { method: "POST", body: JSON.stringify(body) },
  ),
  listBillingReconciliationEvents: (
    projectId: string, importId: string, filters?: { lineId?: string; limit?: number; offset?: number },
  ) => {
    const params = new URLSearchParams();
    if (filters?.lineId) params.set("line_id", filters.lineId);
    params.set("limit", String(filters?.limit ?? 50));
    params.set("offset", String(filters?.offset ?? 0));
    return request<{ items: Array<Record<string, unknown>>; total: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-imports/${encodeURIComponent(importId)}/reconciliation-events?${params.toString()}`,
    );
  },
  listBillingImportLines: (
    projectId: string,
    importId: string,
    filters?: { matchStatus?: AssetReviewBillingImportLine["match_status"]; limit?: number; offset?: number },
  ) => {
    const params = new URLSearchParams();
    if (filters?.matchStatus) params.set("match_status", filters.matchStatus);
    params.set("limit", String(filters?.limit ?? 50));
    params.set("offset", String(filters?.offset ?? 0));
    return request<{
      items: AssetReviewBillingImportLine[];
      total: number;
      limit: number;
      offset: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-imports/${encodeURIComponent(importId)}/lines?${params.toString()}`,
    );
  },
  listModelBudgets: (projectId: string) =>
    request<{ items: Array<AssetReviewModelBudget & { summary: AssetReviewModelBudgetSummary }> }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/model-budgets`,
    ),
  createModelBudget: (
    projectId: string,
    body: {
      currency: string;
      budget_amount: string;
      period_start: number;
      period_end: number;
      alert_thresholds: number[];
      enabled?: boolean;
    },
  ) =>
    request<{ budget: AssetReviewModelBudget; summary: AssetReviewModelBudgetSummary }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/model-budgets`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  getModelInvocationCostSummary: (projectId: string, filters?: {
    reportId?: string;
    createdAfter?: number;
    createdBefore?: number;
  }) => {
    const params = new URLSearchParams();
    if (filters?.reportId) params.set("report_id", filters.reportId);
    if (filters?.createdAfter !== undefined) params.set("created_after", String(filters.createdAfter));
    if (filters?.createdBefore !== undefined) params.set("created_before", String(filters.createdBefore));
    const query = params.toString();
    return request<{ summary: AssetReviewModelCostSummary }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/model-invocation-cost-summary${query ? `?${query}` : ""}`,
    );
  },
  listModelInvocations: (
    projectId: string,
    filters?: {
      reportId?: string;
      workflowRunId?: string;
      nodeExecutionId?: string;
      status?: AssetReviewModelInvocation["status"];
      pricingStatus?: AssetReviewModelInvocation["pricing_status"];
      modelRef?: string;
      createdAfter?: number;
      createdBefore?: number;
      limit?: number;
      offset?: number;
    },
  ) => {
    const params = new URLSearchParams();
    if (filters?.reportId) params.set("report_id", filters.reportId);
    if (filters?.workflowRunId) params.set("workflow_run_id", filters.workflowRunId);
    if (filters?.nodeExecutionId) params.set("node_execution_id", filters.nodeExecutionId);
    if (filters?.status) params.set("status", filters.status);
    if (filters?.pricingStatus) params.set("pricing_status", filters.pricingStatus);
    if (filters?.modelRef) params.set("model_ref", filters.modelRef);
    if (filters?.createdAfter !== undefined) params.set("created_after", String(filters.createdAfter));
    if (filters?.createdBefore !== undefined) params.set("created_before", String(filters.createdBefore));
    params.set("limit", String(filters?.limit ?? 50));
    params.set("offset", String(filters?.offset ?? 0));
    return request<{
      items: AssetReviewModelInvocation[];
      total: number;
      limit: number;
      offset: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/model-invocations?${params.toString()}`,
    );
  },
  listReports: (projectId: string) =>
    request<{ items: AssetReviewReport[] }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/reports`,
    ),
  generateReportDraft: (
    projectId: string,
    body: {
      template_id: string;
      subject_key?: string;
      period_key?: string;
      currency?: string;
      consolidation_scope?: string;
    },
  ) =>
    request<{ report: AssetReviewReport }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/reports/generate`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  generateChapterDraft: (reportId: string, sectionCode: string) =>
    request<{ draft: AssetReviewChapterDraft }>(
      `/asset-review/reports/${encodeURIComponent(reportId)}/sections/${encodeURIComponent(sectionCode)}/generate`,
      { method: "POST", body: JSON.stringify({}) },
    ),
  enqueueChapterGeneration: (
    reportId: string,
    sectionCode: string,
    idempotencyKey: string,
    body: { model_ref?: string; allow_remote_model?: boolean } = {},
  ) =>
    request<{ run: AssetReviewWorkflowRun; queued: boolean }>(
      `/asset-review/reports/${encodeURIComponent(reportId)}/sections/${encodeURIComponent(sectionCode)}/generate-async`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(body),
      },
    ),
  listChapterDrafts: (reportId: string, sectionCode: string) =>
    request<{ items: AssetReviewChapterDraft[] }>(
      `/asset-review/reports/${encodeURIComponent(reportId)}/sections/${encodeURIComponent(sectionCode)}/drafts`,
    ),
  reviseChapterDraft: (draftId: string, body: { content_markdown: string; reason?: string }) =>
    request<{ draft: AssetReviewChapterDraft }>(
      `/asset-review/chapter-drafts/${encodeURIComponent(draftId)}/revise`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  reviewChapterDraft: (
    draftId: string,
    decision: "accepted" | "rejected",
    comment = "",
  ) =>
    request<{ draft: AssetReviewChapterDraft; events: Array<Record<string, unknown>> }>(
      `/asset-review/chapter-drafts/${encodeURIComponent(draftId)}/review`,
      { method: "POST", body: JSON.stringify({ decision, comment }) },
    ),
  listChapterDraftEvents: (draftId: string) =>
    request<{ items: Array<Record<string, unknown>> }>(
      `/asset-review/chapter-drafts/${encodeURIComponent(draftId)}/events`,
    ),
  getChapterDraftProvenance: (draftId: string) =>
    request<{ provenance: AssetReviewChapterProvenance }>(
      `/asset-review/chapter-drafts/${encodeURIComponent(draftId)}/provenance`,
    ),
  listAssignedReportReviewInbox: () =>
    request<{ items: AssetReviewReport[] }>("/asset-review/review-inbox"),
  submitReportForReview: (reportId: string, reviewerUserId: number, comment = "") =>
    request<{ report: AssetReviewReport; events: AssetReviewReportWorkflowEvent[] }>(
      `/asset-review/reports/${encodeURIComponent(reportId)}/submit`,
      { method: "POST", body: JSON.stringify({ reviewer_user_id: reviewerUserId, comment }) },
    ),
  reassignReportIndependentReviewer: (
    reportId: string,
    reviewerUserId: number,
    comment: string,
  ) =>
    request<{ report: AssetReviewReport; events: AssetReviewReportWorkflowEvent[] }>(
      `/asset-review/reports/${encodeURIComponent(reportId)}/reassign-reviewer`,
      {
        method: "POST",
        body: JSON.stringify({
          reviewer_user_id: reviewerUserId,
          comment,
        }),
      },
    ),
  reviewReportSubmission: (
    reportId: string,
    decision: "approve" | "request_changes",
    comment = "",
  ) =>
    request<{ report: AssetReviewReport; events: AssetReviewReportWorkflowEvent[] }>(
      `/asset-review/reports/${encodeURIComponent(reportId)}/review`,
      { method: "POST", body: JSON.stringify({ decision, comment }) },
    ),
  finalizeReport: (reportId: string, comment = "") =>
    request<{ report: AssetReviewReport; events: AssetReviewReportWorkflowEvent[] }>(
      `/asset-review/reports/${encodeURIComponent(reportId)}/finalize`,
      { method: "POST", body: JSON.stringify({ comment }) },
    ),
  listReportWorkflowEvents: (reportId: string) =>
    request<{ items: AssetReviewReportWorkflowEvent[] }>(
      `/asset-review/reports/${encodeURIComponent(reportId)}/workflow-events`,
    ),
  listReportIssues: (reportId: string) =>
    request<{ items: AssetReviewReportIssue[] }>(
      `/asset-review/reports/${encodeURIComponent(reportId)}/issues`,
    ),
  createReportIssue: (
    reportId: string,
    body: {
      title: string;
      description: string;
      severity: "low" | "major" | "critical";
      section_code?: string;
      assigned_to?: number;
    },
  ) =>
    request<{ issue: AssetReviewReportIssue }>(
      `/asset-review/reports/${encodeURIComponent(reportId)}/issues`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  updateReportIssue: (
    issueId: string,
    body: { decision: "respond" | "resolve"; response_text?: string; comment?: string },
  ) =>
    request<{ issue: AssetReviewReportIssue }>(
      `/asset-review/report-issues/${encodeURIComponent(issueId)}/update`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  downloadReport: (reportId: string) =>
    requestBlob(`/asset-review/reports/${encodeURIComponent(reportId)}/download`),
  getReport: (reportId: string) =>
    request<{ report: AssetReviewReport }>(`/asset-review/reports/${encodeURIComponent(reportId)}`),
  listReportTemplates: (projectId: string) =>
    request<{ items: AssetReviewReportTemplate[] }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/templates`,
    ),
  registerReportTemplate: (projectId: string, body: {
    source_document_id: string;
    template_code: string;
    name: string;
    business_type: string;
    report_type: string;
  }) =>
    request<{ template: AssetReviewReportTemplate }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/templates`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  getReportTemplate: (templateId: string) =>
    request<{
      template: AssetReviewReportTemplate;
      mapping_suggestions: Record<string, string[]>;
    }>(`/asset-review/templates/${encodeURIComponent(templateId)}`),
  listReportTemplateEvents: (templateId: string) =>
    request<{ items: AssetReviewTemplateEvent[] }>(
      `/asset-review/templates/${encodeURIComponent(templateId)}/events`,
    ),
  mapReportTemplateVariable: (
    templateId: string,
    variableName: string,
    body: { mapping_status: "mapped" | "ignored"; field_code?: string; comment: string },
  ) =>
    request<{ variable: AssetReviewTemplateVariable }>(
      `/asset-review/templates/${encodeURIComponent(templateId)}/variables/${encodeURIComponent(variableName)}/mapping`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  publishReportTemplate: (templateId: string) =>
    request<{ template: AssetReviewReportTemplate }>(
      `/asset-review/templates/${encodeURIComponent(templateId)}/publish`,
      { method: "POST" },
    ),
  testReportTemplate: (templateId: string, fieldValues: Record<string, unknown>) =>
    request<{
      test_passed: boolean;
      unresolved_variables: string[];
      rendered_size?: number;
      rendered_sha256?: string;
      message: string;
    }>(`/asset-review/templates/${encodeURIComponent(templateId)}/test`, {
      method: "POST",
      body: JSON.stringify({ field_values: fieldValues }),
    }),
  downloadReportTemplatePreview: (templateId: string, fieldValues: Record<string, unknown>) =>
    requestBlob(`/asset-review/templates/${encodeURIComponent(templateId)}/test/preview`, {
      method: "POST",
      body: JSON.stringify({ field_values: fieldValues }),
    }),
  downloadReportTemplate: (templateId: string) =>
    requestBlob(`/asset-review/templates/${encodeURIComponent(templateId)}/source`),
  listUnbilledModelInvocations: (
    projectId: string,
    filters: {
      modelRef?: string; pricingStatus?: string;
      createdAfter?: number; createdBefore?: number;
      limit?: number; offset?: number;
    } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.modelRef) params.set("model_ref", filters.modelRef);
    if (filters.pricingStatus) params.set("pricing_status", filters.pricingStatus);
    if (filters.createdAfter !== undefined) params.set("created_after", String(filters.createdAfter));
    if (filters.createdBefore !== undefined) params.set("created_before", String(filters.createdBefore));
    if (filters.limit !== undefined) params.set("limit", String(filters.limit));
    if (filters.offset !== undefined) params.set("offset", String(filters.offset));
    const query = params.toString();
    return request<{
      items: AssetReviewUnbilledInvocation[]; total: number;
      limit: number; offset: number; scope: string; definition: string;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/unmatched-model-invocations${query ? `?${query}` : ""}`,
    );
  },
  generateBillingReviewTasks: (projectId: string, importId?: string, taskType?: string) =>
    request<{ created: number; total: number; sla_assigned?: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/generate`,
      { method: "POST", body: JSON.stringify({
        ...(importId ? { import_id: importId } : {}),
        ...(taskType ? { task_type: taskType } : {}),
      }) },
    ),
  listBillingSlaPolicies: (projectId: string, enabled?: boolean) => {
    const query = enabled === undefined ? "" : `?enabled=${enabled}`;
    return request<{ items: AssetReviewBillingSlaPolicy[] }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-sla-policies${query}`,
    );
  },
  saveBillingSlaPolicy: (
    projectId: string,
    body: { task_type: string; duration_seconds: number; enabled?: boolean; policy_id?: string },
  ) => request<AssetReviewBillingSlaPolicy>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-sla-policies`,
    { method: "POST", body: JSON.stringify(body) },
  ),
  listBillingSlaPolicyRevisions: (projectId: string, policyId: string, limit = 50, offset = 0) =>
    request<{ items: AssetReviewBillingSlaPolicyRevision[]; total: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-sla-policies/${encodeURIComponent(policyId)}/revisions?limit=${limit}&offset=${offset}`,
    ),
  listBillingSlaNotificationRules: (
    projectId: string, filters: { taskType?: string; enabled?: boolean; limit?: number; offset?: number } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.taskType) params.set("task_type", filters.taskType);
    if (filters.enabled !== undefined) params.set("enabled", String(filters.enabled));
    if (filters.limit !== undefined) params.set("limit", String(filters.limit));
    if (filters.offset !== undefined) params.set("offset", String(filters.offset));
    const query = params.toString();
    return request<{ items: AssetReviewBillingSlaNotificationRule[]; total: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-sla-notification-rules${query ? `?${query}` : ""}`,
    );
  },
  saveBillingSlaNotificationRule: (
    projectId: string,
    body: {
      task_type: string; trigger_type: "before_due" | "after_due"; threshold_seconds: number;
      escalation_level?: number;
      recipient_strategy: "assignee" | "project_owner" | "project_role" | "explicit_user";
      recipient_role?: string; recipient_user_id?: number; channel_key: string;
      config?: Record<string, unknown>; enabled?: boolean; rule_id?: string;
    },
  ) => request<AssetReviewBillingSlaNotificationRule>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-sla-notification-rules`,
    { method: "POST", body: JSON.stringify(body) },
  ),
  listBillingSlaNotificationRuleRevisions: (
    projectId: string, ruleId: string, limit = 100, offset = 0,
  ) => request<{
    items: AssetReviewBillingSlaNotificationRuleRevision[]; total: number; limit: number; offset: number;
  }>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-sla-notification-rules/${encodeURIComponent(ruleId)}/revisions?limit=${limit}&offset=${offset}`,
  ),
  evaluateBillingSlaNotifications: (projectId: string, asOf?: number, limit = 500) => {
    const params = new URLSearchParams();
    if (asOf !== undefined) params.set("as_of", String(asOf));
    params.set("limit", String(limit));
    return request<{ created: number; skipped_unassigned: number; evaluated_at: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-sla-notifications/evaluate?${params.toString()}`,
      { method: "POST" },
    );
  },
  listBillingNotifications: (
    projectId: string,
    filters: { taskId?: string; status?: AssetReviewBillingNotification["status"]; limit?: number; offset?: number } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.taskId) params.set("task_id", filters.taskId);
    if (filters.status) params.set("status", filters.status);
    if (filters.limit !== undefined) params.set("limit", String(filters.limit));
    if (filters.offset !== undefined) params.set("offset", String(filters.offset));
    const query = params.toString();
    return request<{ items: AssetReviewBillingNotification[]; total: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-notifications${query ? `?${query}` : ""}`,
    );
  },
  replayDeadBillingNotification: (projectId: string, notificationId: string, rationale: string) =>
    request<AssetReviewBillingNotification>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-notifications/${encodeURIComponent(notificationId)}/replay`,
      { method: "POST", body: JSON.stringify({ rationale }) },
    ),
  listBillingNotificationEvents: (projectId: string, notificationId: string, limit = 100, offset = 0) =>
    request<{ items: AssetReviewBillingNotificationEvent[]; total: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-notifications/${encodeURIComponent(notificationId)}/events?limit=${limit}&offset=${offset}`,
    ),
  getBillingNotificationDeliverySummary: (
    projectId: string,
    filters: { channelKey?: string; taskType?: string; createdAfter?: number; createdBefore?: number } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.channelKey) params.set("channel_key", filters.channelKey);
    if (filters.taskType) params.set("task_type", filters.taskType);
    if (filters.createdAfter !== undefined) params.set("created_after", String(filters.createdAfter));
    if (filters.createdBefore !== undefined) params.set("created_before", String(filters.createdBefore));
    const query = params.toString();
    return request<AssetReviewBillingNotificationDeliverySummary>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-notification-delivery-summary${query ? `?${query}` : ""}`,
    );
  },
  getBillingReviewSlaSummary: (
    projectId: string,
    filters: { assignedTo?: number; taskType?: string; createdAfter?: number; createdBefore?: number; asOf?: number } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.assignedTo !== undefined) params.set("assigned_to", String(filters.assignedTo));
    if (filters.taskType) params.set("task_type", filters.taskType);
    if (filters.createdAfter !== undefined) params.set("created_after", String(filters.createdAfter));
    if (filters.createdBefore !== undefined) params.set("created_before", String(filters.createdBefore));
    if (filters.asOf !== undefined) params.set("as_of", String(filters.asOf));
    const query = params.toString();
    return request<AssetReviewBillingSlaSummary>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/sla-summary${query ? `?${query}` : ""}`,
    );
  },
  listOverdueBillingReviewTasks: (
    projectId: string, filters: { assignedTo?: number; asOf?: number; limit?: number; offset?: number } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.assignedTo !== undefined) params.set("assigned_to", String(filters.assignedTo));
    if (filters.asOf !== undefined) params.set("as_of", String(filters.asOf));
    if (filters.limit !== undefined) params.set("limit", String(filters.limit));
    if (filters.offset !== undefined) params.set("offset", String(filters.offset));
    const query = params.toString();
    return request<{ items: AssetReviewBillingOverdueTask[]; total: number; as_of: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/overdue${query ? `?${query}` : ""}`,
    );
  },
  createBillingTaskExtensionRequest: (
    projectId: string, taskId: string, body: { requested_due_at: number; rationale: string },
  ) => request<AssetReviewBillingTaskExtensionRequest>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/${encodeURIComponent(taskId)}/extension-requests`,
    { method: "POST", body: JSON.stringify(body) },
  ),
  listBillingTaskExtensionRequests: (
    projectId: string, filters: { taskId?: string; status?: "pending" | "approved" | "rejected"; limit?: number; offset?: number } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.taskId) params.set("task_id", filters.taskId);
    if (filters.status) params.set("status", filters.status);
    if (filters.limit !== undefined) params.set("limit", String(filters.limit));
    if (filters.offset !== undefined) params.set("offset", String(filters.offset));
    const query = params.toString();
    return request<{ items: AssetReviewBillingTaskExtensionRequest[]; total: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-task-extension-requests${query ? `?${query}` : ""}`,
    );
  },
  decideBillingTaskExtensionRequest: (
    projectId: string, requestId: string, body: { decision: "approved" | "rejected"; comment?: string },
  ) => request<AssetReviewBillingTaskExtensionRequest>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-task-extension-requests/${encodeURIComponent(requestId)}/decision`,
    { method: "POST", body: JSON.stringify(body) },
  ),
  listBillingTaskExtensionEvents: (projectId: string, taskId: string, limit = 50, offset = 0) =>
    request<{ items: Array<Record<string, unknown>>; total: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/${encodeURIComponent(taskId)}/extension-events?limit=${limit}&offset=${offset}`,
    ),
  listBillingReviewTasks: (
    projectId: string,
    filters: { status?: string; assignedTo?: number; importId?: string; limit?: number; offset?: number } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.status) params.set("status", filters.status);
    if (filters.assignedTo !== undefined) params.set("assigned_to", String(filters.assignedTo));
    if (filters.importId) params.set("import_id", filters.importId);
    if (filters.limit !== undefined) params.set("limit", String(filters.limit));
    if (filters.offset !== undefined) params.set("offset", String(filters.offset));
    const query = params.toString();
    return request<{ items: AssetReviewBillingReviewTask[]; total: number; limit: number; offset: number }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks${query ? `?${query}` : ""}`,
    );
  },
  bulkAssignBillingReviewTasks: (
    projectId: string, taskIds: string[], assignedTo: number, comment = "",
  ) => request<{ updated: number; unchanged: number; total: number }>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/bulk-assign`,
    {
      method: "POST",
      body: JSON.stringify({ task_ids: taskIds, assigned_to: assignedTo, comment }),
    },
  ),
  getBillingReviewTaskDetail: (projectId: string, taskId: string) =>
    request<AssetReviewBillingReviewTaskDetail>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/${encodeURIComponent(taskId)}`,
    ),
  updateBillingReviewTask: (
    projectId: string, taskId: string,
    body: { assigned_to?: number | null; status?: AssetReviewBillingReviewTask["status"]; comment?: string },
  ) => request<AssetReviewBillingReviewTaskState>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/${encodeURIComponent(taskId)}`,
    { method: "PATCH", body: JSON.stringify(body) },
  ),
  listBillingReviewTaskEvents: (
    projectId: string, taskId: string, limit = 50, offset = 0,
  ) => request<{ items: AssetReviewBillingReviewTaskEvent[]; total: number; limit: number; offset: number }>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/${encodeURIComponent(taskId)}/events?limit=${limit}&offset=${offset}`,
  ),
  listBillingReviewTaskNotes: (
    projectId: string, taskId: string, limit = 50, offset = 0,
  ) => request<{
    items: AssetReviewBillingReviewTaskNote[];
    total: number;
    limit: number;
    offset: number;
  }>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/${encodeURIComponent(taskId)}/notes?limit=${limit}&offset=${offset}`,
  ),
  createBillingReviewTaskNote: (
    projectId: string,
    taskId: string,
    body: {
      note_type: AssetReviewBillingReviewTaskNote["note_type"];
      content: string;
      parent_note_id?: string;
      evidence_ids?: string[];
    },
  ) => request<{ note: AssetReviewBillingReviewTaskNote }>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/${encodeURIComponent(taskId)}/notes`,
    { method: "POST", body: JSON.stringify(body) },
  ),
  listBillingReviewTaskEvidence: (
    projectId: string, taskId: string, limit = 50, offset = 0,
  ) => request<{
    items: AssetReviewBillingReviewTaskEvidence[];
    total: number;
    limit: number;
    offset: number;
  }>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/${encodeURIComponent(taskId)}/evidence?limit=${limit}&offset=${offset}`,
  ),
  uploadBillingReviewTaskEvidence: (
    projectId: string, taskId: string, file: File, description = "",
  ) => request<{ evidence: AssetReviewBillingReviewTaskEvidence }>(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/${encodeURIComponent(taskId)}/evidence`,
    {
      method: "POST",
      body: file,
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Asset-Review-Filename": encodeURIComponent(file.name),
        "X-Asset-Review-Evidence-Description": encodeURIComponent(description),
      },
    },
  ),
  downloadBillingReviewTaskEvidence: (projectId: string, taskId: string, evidenceId: string) =>
    requestBlob(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-review-tasks/${encodeURIComponent(taskId)}/evidence/${encodeURIComponent(evidenceId)}/download`,
    ),
  exportBillingImport: (
    projectId: string,
    importId: string,
    exportType: "raw" | "normalized" | "reconciliation" = "reconciliation",
  ) => requestBlob(
    `/asset-review/projects/${encodeURIComponent(projectId)}/billing-imports/${encodeURIComponent(importId)}/export?export_type=${encodeURIComponent(exportType)}`,
  ),
  getBillingAnalytics: (
    projectId: string,
    filters: {
      providerKey?: string; mappingId?: string; importId?: string;
      modelRef?: string; currency?: string; matchStatus?: string;
      createdAfter?: number; createdBefore?: number;
    } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.providerKey) params.set("provider_key", filters.providerKey);
    if (filters.mappingId) params.set("mapping_id", filters.mappingId);
    if (filters.importId) params.set("import_id", filters.importId);
    if (filters.modelRef) params.set("model_ref", filters.modelRef);
    if (filters.currency) params.set("currency", filters.currency);
    if (filters.matchStatus) params.set("match_status", filters.matchStatus);
    if (filters.createdAfter !== undefined) params.set("created_after", String(filters.createdAfter));
    if (filters.createdBefore !== undefined) params.set("created_before", String(filters.createdBefore));
    const query = params.toString();
    return request<AssetReviewBillingAnalytics>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/billing-analytics${query ? `?${query}` : ""}`,
    );
  },
  listConfigurationRevisions: (filters: {
    configType?: string;
    configKey?: string;
    ownerUserId?: number;
    limit?: number;
    offset?: number;
  } = {}) => {
    const params = new URLSearchParams();
    if (filters.configType) params.set("config_type", filters.configType);
    if (filters.configKey) params.set("config_key", filters.configKey);
    if (filters.ownerUserId !== undefined) params.set("owner_user_id", String(filters.ownerUserId));
    if (filters.limit !== undefined) params.set("limit", String(filters.limit));
    if (filters.offset !== undefined) params.set("offset", String(filters.offset));
    const query = params.toString();
    return request<{
      revisions: AssetReviewConfigurationRevision[];
      has_more: boolean;
      limit: number;
      offset: number;
    }>(
      `/asset-review/configurations${query ? `?${query}` : ""}`,
    );
  },
  createConfigurationRevision: (body: {
    owner_user_id?: number;
    config_type: string;
    config_key: string;
    schema_version: number;
    configuration: Record<string, unknown>;
  }) =>
    request<{ revision: AssetReviewConfigurationRevision }>(
      "/asset-review/configurations",
      { method: "POST", body: JSON.stringify(body) },
    ),
  getConfigurationRevision: (revisionId: string) =>
    request<{
      revision: AssetReviewConfigurationRevision;
      events: AssetReviewConfigurationEvent[];
      validation_runs: AssetReviewConfigurationValidationRun[];
    }>(
      `/asset-review/configurations/${encodeURIComponent(revisionId)}`,
    ),
  startConfigurationTesting: (revisionId: string) =>
    request<{ revision: AssetReviewConfigurationRevision }>(
      `/asset-review/configurations/${encodeURIComponent(revisionId)}/testing`,
      { method: "POST" },
    ),
  validateConfigurationRevision: (revisionId: string) =>
    request<{ validation_run: AssetReviewConfigurationValidationRun }>(
      `/asset-review/configurations/${encodeURIComponent(revisionId)}/validate`,
      { method: "POST" },
    ),
  submitConfigurationForApproval: (revisionId: string, comment = "") =>
    request<{ revision: AssetReviewConfigurationRevision }>(
      `/asset-review/configurations/${encodeURIComponent(revisionId)}/submit`,
      { method: "POST", body: JSON.stringify({ comment }) },
    ),
  publishConfigurationRevision: (revisionId: string, comment = "") =>
    request<{ revision: AssetReviewConfigurationRevision }>(
      `/asset-review/configurations/${encodeURIComponent(revisionId)}/publish`,
      { method: "POST", body: JSON.stringify({ comment }) },
    ),
  rollbackConfigurationRevision: (revisionId: string) =>
    request<{ revision: AssetReviewConfigurationRevision }>(
      `/asset-review/configurations/${encodeURIComponent(revisionId)}/rollback`,
      { method: "POST" },
    ),
  retireConfigurationRevision: (revisionId: string, comment = "") =>
    request<{ revision: AssetReviewConfigurationRevision }>(
      `/asset-review/configurations/${encodeURIComponent(revisionId)}/retire`,
      { method: "POST", body: JSON.stringify({ comment }) },
    ),
  listProjectConfigurationBindings: (projectId: string, filters: {
    limit?: number;
    offset?: number;
  } = {}) => {
    const params = new URLSearchParams();
    if (filters.limit !== undefined) params.set("limit", String(filters.limit));
    if (filters.offset !== undefined) params.set("offset", String(filters.offset));
    const query = params.toString();
    return request<{
      bindings: AssetReviewProjectConfigurationBinding[];
      has_more: boolean;
      limit: number;
      offset: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/configurations${query ? `?${query}` : ""}`,
    );
  },
  listProjectAvailableConfigurationRevisions: (projectId: string, filters: {
    limit?: number;
    offset?: number;
  } = {}) => {
    const params = new URLSearchParams();
    if (filters.limit !== undefined) params.set("limit", String(filters.limit));
    if (filters.offset !== undefined) params.set("offset", String(filters.offset));
    const query = params.toString();
    return request<{
      revisions: AssetReviewConfigurationRevision[];
      has_more: boolean;
      limit: number;
      offset: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/configurations/available${query ? `?${query}` : ""}`,
    );
  },
  listProjectAvailableStandardPackages: (
    projectId: string,
    filters: { limit: number; offset: number },
  ) =>
    request<{
      items: AssetReviewStandardPackage[];
      total: number;
      has_more: boolean;
      limit: number;
      offset: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/available-standard-packages?${new URLSearchParams({
        limit: String(filters.limit),
        offset: String(filters.offset),
      })}`,
    ),
  getCurrentProjectStandardPackageBinding: (projectId: string) =>
    request<{ binding: AssetReviewProjectStandardPackageBinding | null }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/standard-package-binding`,
    ),
  listProjectStandardPackageBindings: (
    projectId: string,
    filters: { limit: number; offset: number },
  ) =>
    request<{
      bindings: AssetReviewProjectStandardPackageBinding[];
      total: number;
      has_more: boolean;
      limit: number;
      offset: number;
    }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/standard-package-bindings?${new URLSearchParams({
        limit: String(filters.limit),
        offset: String(filters.offset),
      })}`,
    ),
  bindStandardPackageToProject: (projectId: string, packageId: string) =>
    request<{ binding: AssetReviewProjectStandardPackageBinding }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/standard-package-binding`,
      { method: "POST", body: { package_id: packageId } },
    ),
  rollbackProjectStandardPackageBinding: (projectId: string, bindingId: string) =>
    request<{ binding: AssetReviewProjectStandardPackageBinding }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/standard-package-binding/rollback`,
      { method: "POST", body: { binding_id: bindingId } },
    ),
  bindConfigurationToProject: (projectId: string, revisionId: string) =>
    request<{ binding: AssetReviewProjectConfigurationBinding }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/configurations/${encodeURIComponent(revisionId)}/bind`,
      { method: "POST" },
    ),
  reviewFact: (
    factVersionId: string,
    decision: "confirmed" | "rejected",
    comment = "",
  ) =>
    request<{ fact: AssetReviewFact }>(
      `/asset-review/facts/${encodeURIComponent(factVersionId)}/review`,
      { method: "POST", body: JSON.stringify({ decision, comment }) },
    ),
};

export interface AssetReviewDocument {
  document_id: string;
  project_id: string;
  filename: string;
  media_type: string;
  byte_size: number;
  sha256: string;
  parse_status: "pending" | "parsed" | "failed";
  parse_error: string;
  block_count: number;
  created_at: number;
}

export interface AssetReviewSourceBlock {
  text: string;
  locator: Record<string, unknown>;
  block_type: string;
}


export interface AssetReviewStandardPackage {
  package_id: string;
  owner_user_id: number;
  name: string;
  source_filename: string;
  source_sha256: string;
  source_storage_key: string;
  status: "draft" | "active" | "archived";
  summary: Record<string, unknown>;
  version_number: number;
  item_count: number;
  confirmed_count: number;
  confirmed_dictionary_count: number;
  pending_count: number;
  rejected_count: number;
  technical_pending_count: number;
  technical_failed_count: number;
  technical_passed_count: number;
  created_at: number;
  activated_at?: number | null;
}

export interface AssetReviewStandardPackageEvent {
  event_id: string;
  package_id: string;
  event_type: "imported" | "activated" | "archived";
  from_status: string;
  to_status: string;
  payload: Record<string, unknown>;
  actor_user_id: number;
  created_at: number;
}

export interface AssetReviewStandardWorkbookPreviewItem {
  sheet_name: string;
  sheet_role?: string;
  row_number: number;
  item_key: string;
  payload: Record<string, unknown>;
  responsibility?: string[];
  source_status?: string;
}

export interface AssetReviewStandardItemEvent {
  event_id: string;
  item_id: string;
  from_state: string;
  to_state: string;
  comment: string;
  actor_user_id: number;
  created_at: number;
}

export interface AssetReviewStandardItem {
  item_id: string;
  package_id: string;
  sheet_name: string;
  row_number: number;
  item_key: string;
  payload: Record<string, unknown>;
  responsibility: string[];
  source_status: string;
  review_state: "pending" | "confirmed" | "rejected";
  technical_state: "not_applicable" | "pending" | "passed" | "failed";
  review_comment: string;
}


export interface AssetReviewChapterProvenance {
  draft_id: string;
  report_id: string;
  section_code: string;
  version: number;
  model_ref: string;
  prompt_version: string;
  evidence_manifest_sha256?: string | null;
  evidence_count: number;
  traceable_citation_count: number;
  unresolved_citations: Array<Record<string, unknown>>;
  citations: Array<{
    citation: Record<string, unknown>;
    evidence: Record<string, unknown>;
  }>;
  prompt_sha256?: string | null;
  prompt_profile_sha256?: string | null;
}

export interface AssetReviewChapterDraft {
  draft_id: string;
  report_id: string;
  section_code: string;
  version: number;
  status: "draft" | "accepted" | "rejected";
  content_markdown: string;
  citations: Array<{ fact_version_id: string; field_code: string }>;
  missing_data: string[];
  warnings: string[];
  model_ref: string;
  prompt_version: string;
  created_at: number;
}

export interface AssetReviewReportSection {
  section_id: string;
  section_code: string;
  section_name: string;
  ordinal: number;
  generation_mode: string;
  required_field_codes: string[];
  available_field_codes: string[];
  ambiguous_field_codes?: string[];
  missing_field_codes: string[];
  status: "pending_content" | "drafted" | "reviewed";
}

export interface AssetReviewReportWorkflowEvent {
  event_id: string;
  report_id: string;
  event_type: string;
  from_status: string;
  to_status: string;
  comment: string;
  actor_user_id: number;
  reviewer_user_id?: number | null;
  payload: Record<string, unknown>;
  created_at: number;
}

export interface AssetReviewReportIssue {
  issue_id: string;
  report_id: string;
  section_code?: string | null;
  title: string;
  description: string;
  severity: "low" | "major" | "critical";
  status: "open" | "responded" | "resolved" | "closed";
  response_text: string;
  created_by: number;
  assigned_to?: number | null;
  resolved_by?: number | null;
  created_at: number;
  updated_at: number;
  resolved_at?: number | null;
}

export interface AssetReviewReport {
  report_id: string;
  project_id: string;
  project_name?: string;
  project_type?: string;
  template_id: string;
  template_name: string;
  template_code: string;
  template_version: number;
  standard_package_id?: string | null;
  version: number;
  status: "draft" | "finalized" | "archived";
  workflow_status: "drafting" | "submitted" | "in_review" | "rectification" | "approved" | "finalized";
  reviewer_user_id?: number | null;
  submitted_by?: number | null;
  submitted_at?: number | null;
  finalized_by?: number | null;
  finalized_at?: number | null;
  subject_key?: string | null;
  period_key?: string | null;
  currency?: string;
  consolidation_scope?: string;
  is_stale?: boolean;
  stale_reason?: string;
  stale_at?: number | null;
  file_sha256: string;
  byte_size: number;
  generation_summary: {
    variable_count: number;
    resolved_variable_count: number;
    unresolved_variables: string[];
    ambiguous_fields: Array<Record<string, unknown>>;
    section_count: number;
    sections_pending_content: number;
    confirmed_fact_count: number;
    excluded_unconfirmed_fact_count: number;
    professional_narrative_generated: boolean;
    report_state: string;
  };
  sections?: AssetReviewReportSection[];
  created_at: number;
};
