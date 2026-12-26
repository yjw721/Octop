import { beforeEach, describe, expect, it, vi } from "vitest";

import { request, requestBlob } from "../request";
import { assetReviewApi } from "./assetReview";

vi.mock("../request", () => ({
  request: vi.fn(),
  requestBlob: vi.fn(),
}));

describe("assetReviewApi billing import contracts", () => {
  beforeEach(() => vi.clearAllMocks());

  it("creates a versioned provider mapping without provider-specific assumptions", async () => {
    vi.mocked(request).mockResolvedValue({
      mapping: {
        mapping_id: "mapping-one",
        project_id: "project-one",
        provider_key: "provider.custom",
        mapping_version: "schema-v2",
        mapping: { field_map: { model_ref: "payload.model" } },
        enabled: false,
        created_by: 7,
        created_at: 100,
        updated_at: 100,
      },
    });

    const result = await assetReviewApi.saveBillingMappingProfile("project-one", {
      provider_key: "provider.custom",
      mapping_version: "schema-v2",
      field_map: { model_ref: "payload.model" },
      enabled: false,
    });

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-mapping-profiles",
      {
        method: "POST",
        body: JSON.stringify({
          provider_key: "provider.custom",
          mapping_version: "schema-v2",
          field_map: { model_ref: "payload.model" },
          enabled: false,
        }),
      },
    );
    expect(result.mapping.mapping_version).toBe("schema-v2");
  });

  it("stages records and retrieves paginated import lines", async () => {
    vi.mocked(request)
      .mockResolvedValueOnce({
        import: {
          import_id: "import-one",
          project_id: "project-one",
          mapping_id: "mapping-one",
          provider_key: "provider.custom",
          mapping_version: "v1",
          source_filename: "usage.json",
          source_sha256: "digest",
          status: "staged",
          record_count: 1,
          valid_count: 1,
          invalid_count: 0,
          imported_by: 7,
          created_at: 100,
          updated_at: 100,
        },
      })
      .mockResolvedValueOnce({
        items: [],
        total: 0,
        limit: 10,
        offset: 10,
      });

    const created = await assetReviewApi.createBillingImport("project-one", {
      mapping_id: "mapping-one",
      source_filename: "usage.json",
      records: [{ id: "line-1" }],
    });
    const lines = await assetReviewApi.listBillingImportLines(
      "project-one",
      created.import.import_id,
      { matchStatus: "pending", limit: 10, offset: 10 },
    );

    expect(request).toHaveBeenNthCalledWith(
      1,
      "/asset-review/projects/project-one/billing-imports",
      {
        method: "POST",
        body: JSON.stringify({
          mapping_id: "mapping-one",
          source_filename: "usage.json",
          records: [{ id: "line-1" }],
        }),
      },
    );
    expect(request).toHaveBeenNthCalledWith(
      2,
      "/asset-review/projects/project-one/billing-imports/import-one/lines?match_status=pending&limit=10&offset=10",
    );
    expect(lines.offset).toBe(10);
  });

  it("inspects XLSX worksheet names without creating an import", async () => {
    const file = new File(["workbook"], "usage.xlsx");
    vi.mocked(request).mockResolvedValue({
      worksheets: [{ name: "Usage", state: "visible" }, { name: "Credits", state: "visible" }],
      requires_selection: true,
      worksheet_count: 2,
    });
    const result = await assetReviewApi.inspectBillingWorkbookWorksheets("project-one", file);
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-imports/file/worksheets?filename=usage.xlsx",
      { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file },
    );
    expect(result.requires_selection).toBe(true);
    expect(result.worksheets.map((sheet) => sheet.name)).toEqual(["Usage", "Credits"]);
  });

  it("submits a manual billing decision with a required rationale", async () => {
    vi.mocked(request).mockResolvedValue({ line_id: "line-one", match_status: "matched" });
    await assetReviewApi.reviewBillingImportLine("project-one", "import-one", "line-one", {
      decision: "confirm",
      invocation_id: "invocation-one",
      rationale: "matched against provider trace",
    });
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-imports/import-one/lines/line-one/review",
      {
        method: "POST",
        body: JSON.stringify({
          decision: "confirm",
          invocation_id: "invocation-one",
          rationale: "matched against provider trace",
        }),
      },
    );
  });

  it("calls the strict billing reconciliation endpoint", async () => {
    vi.mocked(request).mockResolvedValue({
      import: { import_id: "import-one", status: "reconciled" },
      counts: { matched: 2, ambiguous: 1, unmatched: 3, mismatch: 1 },
    });
    const result = await assetReviewApi.reconcileBillingImport("project-one", "import-one");
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-imports/import-one/reconcile",
      { method: "POST" },
    );
    expect(result.counts.ambiguous).toBe(1);
  });


  it("validates a mapping against the complete file and publishes only by mapping id", async () => {
    const file = new File(["id,model,operation,timestamp,currency,amount"], "usage.csv", {
      type: "text/csv",
    });
    vi.mocked(request)
      .mockResolvedValueOnce({
        validation: {
          validation_id: "validation-one",
          validation_status: "passed",
          record_count: 1,
          valid_count: 1,
          invalid_count: 0,
          result: { missing_mapping_fields: [], issues: [], issues_truncated: false, issue_limit: 100 },
        },
      })
      .mockResolvedValueOnce({ mapping: { mapping_id: "mapping-one", enabled: true } });
    const validation = await assetReviewApi.validateBillingMappingProfile(
      "project-one", "mapping-one", file,
    );
    await assetReviewApi.publishBillingMappingProfile("project-one", "mapping-one");

    expect(request).toHaveBeenNthCalledWith(
      1,
      "/asset-review/projects/project-one/billing-mapping-profiles/mapping-one/validate?filename=usage.csv",
      {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      },
    );
    expect(request).toHaveBeenNthCalledWith(
      2,
      "/asset-review/projects/project-one/billing-mapping-profiles/mapping-one/publish",
      { method: "POST" },
    );
    expect(validation.validation.validation_status).toBe("passed");
  });

  it("disables a published mapping through the audited lifecycle endpoint", async () => {
    vi.mocked(request).mockResolvedValue({ mapping: { mapping_id: "mapping-one", enabled: false } });
    const result = await assetReviewApi.disableBillingMappingProfile("project-one", "mapping-one");
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-mapping-profiles/mapping-one/disable",
      { method: "POST" },
    );
    expect(result.mapping.enabled).toBe(false);
  });
  it("creates a persistent batch and associates file imports with batch items", async () => {
    const file = new File(["a,b"], "usage.csv", { type: "text/csv" });
    vi.mocked(request)
      .mockResolvedValueOnce({
        batch: {
          batch_id: "batch-one",
          mapping_id: "mapping-one",
          items: [{ batch_item_id: "item-one", source_filename: "usage.csv" }],
        },
      })
      .mockResolvedValueOnce({ import: { import_id: "import-one" }, parsed_record_count: 1 })
      .mockResolvedValueOnce({ batch: { batch_id: "batch-one", status: "completed", items: [] } });
    const created = await assetReviewApi.createBillingImportBatch("project-one", "mapping-one", [
      { source_filename: file.name, source_sheet_name: "Usage" },
    ]);
    const imported = await assetReviewApi.createBillingFileImport(
      "project-one", "mapping-one", file, "Usage", created.batch.batch_id,
      created.batch.items[0].batch_item_id,
    );
    await assetReviewApi.getBillingImportBatch("project-one", created.batch.batch_id);
    expect(request).toHaveBeenNthCalledWith(
      1,
      "/asset-review/projects/project-one/billing-import-batches",
      {
        method: "POST",
        body: JSON.stringify({
          mapping_id: "mapping-one",
          items: [{ source_filename: "usage.csv", source_sheet_name: "Usage" }],
        }),
      },
    );
    expect(String(vi.mocked(request).mock.calls[1][0])).toContain("batch_id=batch-one");
    expect(String(vi.mocked(request).mock.calls[1][0])).toContain("batch_item_id=item-one");
    expect(imported.import.import_id).toBe("import-one");
  });

  it("retries failed items and recovers stale processing items", async () => {
    vi.mocked(request)
      .mockResolvedValueOnce({ batch: { batch_id: "batch-one", status: "pending" } })
      .mockResolvedValueOnce({
        recovered_count: 1,
        items: [{ batch_id: "batch-one", batch_item_id: "item-one" }],
      });
    const retried = await assetReviewApi.retryBillingImportBatchItem(
      "project-one", "batch-one", "item-one",
    );
    const recovered = await assetReviewApi.recoverStaleBillingImportBatchItems(
      "project-one", { staleAfterSeconds: 1200, batchId: "batch-one" },
    );
    expect(request).toHaveBeenNthCalledWith(
      1,
      "/asset-review/projects/project-one/billing-import-batches/batch-one/items/item-one/retry",
      { method: "POST" },
    );
    expect(String(vi.mocked(request).mock.calls[1][0])).toContain("stale_after_seconds=1200");
    expect(String(vi.mocked(request).mock.calls[1][0])).toContain("batch_id=batch-one");
    expect(retried.batch.batch_id).toBe("batch-one");
    expect(recovered.recovered_count).toBe(1);
  });


  it("requests project billing analytics with encoded filters", async () => {
    vi.mocked(request).mockResolvedValue({
      project_id: "project-one",
      total_lines: 2,
      match_status_counts: { pending: 1, matched: 1 },
      by_provider_model_currency: [],
      by_currency: [{ currency: "USD", billed_amount: "10.00" }],
      discrepancy_reason_counts: {},
      billing_only_line_count: 0,
      platform_only_invocation_count: 1,
      comparison_policy: { currency_isolation: true, missing_cost_is_not_zero: true },
    });
    const result = await assetReviewApi.getBillingAnalytics("project one", {
      providerKey: "provider.custom",
      mappingId: "mapping/one",
      modelRef: "local/model-a",
      currency: "USD",
      createdAfter: 100,
      createdBefore: 200,
    });
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project%20one/billing-analytics?provider_key=provider.custom&mapping_id=mapping%2Fone&model_ref=local%2Fmodel-a&currency=USD&created_after=100&created_before=200",
    );
    expect(result.by_currency[0].billed_amount).toBe("10.00");
    expect(result.comparison_policy.missing_cost_is_not_zero).toBe(true);
  });


  it("downloads raw, normalized, and reconciliation CSV exports", async () => {
    const blob = new Blob(["csv"]);
    vi.mocked(requestBlob).mockResolvedValue(blob);
    const result = await assetReviewApi.exportBillingImport(
      "project one", "import/one", "normalized",
    );
    expect(requestBlob).toHaveBeenCalledWith(
      "/asset-review/projects/project%20one/billing-imports/import%2Fone/export?export_type=normalized",
    );
    expect(result).toBe(blob);
  });


  it("lists project unlinked model invocations with filters and pagination", async () => {
    vi.mocked(request).mockResolvedValue({ items: [], total: 0, limit: 25, offset: 25 });
    const result = await assetReviewApi.listUnbilledModelInvocations("project one", {
      modelRef: "provider/model-a", pricingStatus: "estimated",
      createdAfter: 100, createdBefore: 200, limit: 25, offset: 25,
    });
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project%20one/unmatched-model-invocations?model_ref=provider%2Fmodel-a&pricing_status=estimated&created_after=100&created_before=200&limit=25&offset=25",
    );
    expect(result.total).toBe(0);
  });


  it("generates and lists project billing review tasks with filters", async () => {
    vi.mocked(request).mockResolvedValueOnce({ created: 3, total: 8 });
    const generated = await assetReviewApi.generateBillingReviewTasks("project one", "import/one");
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks/generate",
      { method: "POST", body: JSON.stringify({ import_id: "import/one" }) },
    );
    expect(generated.created).toBe(3);
    vi.mocked(request).mockResolvedValueOnce({ items: [], total: 0, limit: 20, offset: 20 });
    await assetReviewApi.listBillingReviewTasks("project one", {
      status: "in_progress", assignedTo: 42, importId: "import/one", limit: 20, offset: 20,
    });
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks?status=in_progress&assigned_to=42&import_id=import%2Fone&limit=20&offset=20",
    );
  });

  it("bulk assigns billing review tasks", async () => {
    vi.mocked(request).mockResolvedValueOnce({ updated: 2, unchanged: 1, total: 3 });
    const result = await assetReviewApi.bulkAssignBillingReviewTasks(
      "project one", ["task-1", "task-2", "task-3"], 42, "批量分配",
    );
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks/bulk-assign",
      {
        method: "POST",
        body: JSON.stringify({
          task_ids: ["task-1", "task-2", "task-3"],
          assigned_to: 42,
          comment: "批量分配",
        }),
      },
    );
    expect(result.updated).toBe(2);
  });

  it("retrieves detailed billing task evidence", async () => {
    vi.mocked(request).mockResolvedValueOnce({
      task_id: "task-1", billing_line: {
        raw_record: { id: "row-1" }, normalized_record: { provider_request_id: "request-1" },
        validation_errors: [], discrepancy: {}, candidate_invocations: [],
      },
    });
    const result = await assetReviewApi.getBillingReviewTaskDetail("project one", "task/1");
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks/task%2F1",
    );
    expect(result.billing_line.raw_record).toEqual({ id: "row-1" });
  });

  it("updates a billing review task and retrieves its append-only event history", async () => {
    vi.mocked(request).mockResolvedValueOnce({ task_id: "task-1", status: "assigned" });
    await assetReviewApi.updateBillingReviewTask("project one", "task/1", {
      assigned_to: 42, comment: "分配复核",
    });
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks/task%2F1",
      { method: "PATCH", body: JSON.stringify({ assigned_to: 42, comment: "分配复核" }) },
    );
    vi.mocked(request).mockResolvedValueOnce({ items: [], total: 0, limit: 50, offset: 0 });
    await assetReviewApi.listBillingReviewTaskEvents("project one", "task/1");
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks/task%2F1/events?limit=50&offset=0",
    );
  });

  it("creates and lists append-only billing review notes with evidence references", async () => {
    vi.mocked(request).mockResolvedValueOnce({
      items: [{
        note_id: "note-1", project_id: "project-one", task_id: "task-1",
        parent_note_id: null, note_type: "review", content: "请核对账单差异",
        created_by: 7, created_at: 100,
        evidence: [{ evidence_id: "evidence-1", filename: "invoice.pdf", sha256: "a".repeat(64), byte_size: 8 }],
      }], total: 1, limit: 50, offset: 0,
    });
    const listed = await assetReviewApi.listBillingReviewTaskNotes("project one", "task/1");
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks/task%2F1/notes?limit=50&offset=0",
    );
    expect(listed.items[0].evidence[0].evidence_id).toBe("evidence-1");

    vi.mocked(request).mockResolvedValueOnce({ note: listed.items[0] });
    await assetReviewApi.createBillingReviewTaskNote("project one", "task/1", {
      note_type: "reply", content: "已核对", parent_note_id: "note-1",
      evidence_ids: ["evidence-1"],
    });
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks/task%2F1/notes",
      {
        method: "POST",
        body: JSON.stringify({
          note_type: "reply", content: "已核对", parent_note_id: "note-1",
          evidence_ids: ["evidence-1"],
        }),
      },
    );
  });

  it("lists, uploads and downloads immutable billing review task evidence", async () => {
    vi.mocked(request).mockResolvedValueOnce({
      items: [{
        evidence_id: "evidence-1", project_id: "project-one", task_id: "task-1",
        uploaded_by: 7, filename: "invoice.pdf", media_type: "application/pdf",
        byte_size: 8, sha256: "a".repeat(64), description: "原始账单", created_at: 100,
      }], total: 1, limit: 50, offset: 0,
    });
    const listed = await assetReviewApi.listBillingReviewTaskEvidence("project one", "task/1");
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks/task%2F1/evidence?limit=50&offset=0",
    );
    expect(listed.items).toHaveLength(1);

    const file = new File(["evidence"], "invoice.pdf", { type: "application/pdf" });
    vi.mocked(request).mockResolvedValueOnce({ evidence: listed.items[0] });
    await assetReviewApi.uploadBillingReviewTaskEvidence("project one", "task/1", file, "原始账单");
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks/task%2F1/evidence",
      {
        method: "POST",
        body: file,
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Asset-Review-Filename": "invoice.pdf",
          "X-Asset-Review-Evidence-Description": encodeURIComponent("原始账单"),
        },
      },
    );

    vi.mocked(requestBlob).mockResolvedValueOnce(new Blob(["evidence"]));
    const blob = await assetReviewApi.downloadBillingReviewTaskEvidence("project one", "task/1", "evidence/1");
    expect(requestBlob).toHaveBeenLastCalledWith(
      "/asset-review/projects/project%20one/billing-review-tasks/task%2F1/evidence/evidence%2F1/download",
    );
    expect(blob).toBeInstanceOf(Blob);
  });

});

describe("assetReviewApi billing SLA contracts", () => {
  beforeEach(() => vi.clearAllMocks());

  it("saves configurable SLA policies and sends task type when generating tasks", async () => {
    vi.mocked(request).mockResolvedValueOnce({
      policy_id: "policy-one",
      project_id: "project-one",
      task_type: "custom-review",
      duration_seconds: 7200,
      enabled: true,
      created_by: 9,
      created_at: 100,
      updated_at: 100,
    });
    await assetReviewApi.saveBillingSlaPolicy("project-one", {
      task_type: "custom-review",
      duration_seconds: 7200,
      enabled: true,
    });
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-sla-policies",
      {
        method: "POST",
        body: JSON.stringify({
          task_type: "custom-review",
          duration_seconds: 7200,
          enabled: true,
        }),
      },
    );

    vi.mocked(request).mockResolvedValueOnce({ created: 2, total: 2, sla_assigned: 2 });
    const generated = await assetReviewApi.generateBillingReviewTasks(
      "project-one", undefined, "custom-review",
    );
    expect(generated.sla_assigned).toBe(2);
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project-one/billing-review-tasks/generate",
      {
        method: "POST",
        body: JSON.stringify({ task_type: "custom-review" }),
      },
    );
  });

  it("creates extension requests, filters the approval inbox, and reads immutable extension events", async () => {
    vi.mocked(request)
      .mockResolvedValueOnce({
        request_id: "extension-one",
        project_id: "project-one",
        task_id: "task-one",
        requested_by: 9,
        current_due_at: 2000,
        requested_due_at: 5000,
        rationale: "additional evidence review",
        status: "pending",
        decision_comment: "",
        created_at: 1000,
      });
    const created = await assetReviewApi.createBillingTaskExtensionRequest(
      "project-one",
      "task-one",
      { requested_due_at: 5000, rationale: "additional evidence review" },
    );
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-review-tasks/task-one/extension-requests",
      {
        method: "POST",
        body: JSON.stringify({
          requested_due_at: 5000,
          rationale: "additional evidence review",
        }),
      },
    );
    expect(created.status).toBe("pending");

    vi.mocked(request).mockResolvedValueOnce({
      items: [created],
      total: 1,
      limit: 20,
      offset: 0,
    });
    const pending = await assetReviewApi.listBillingTaskExtensionRequests("project-one", {
      status: "pending",
      limit: 20,
      offset: 0,
    });
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project-one/billing-task-extension-requests?status=pending&limit=20&offset=0",
    );
    expect(pending.items[0].request_id).toBe("extension-one");

    vi.mocked(request).mockResolvedValueOnce({
      items: [{
        event_id: "event-one",
        event_type: "approved",
        from_due_at: 2000,
        to_due_at: 5000,
        actor_user_id: 3,
        comment: "evidence review justified",
        created_at: 1100,
      }],
      total: 1,
      limit: 50,
      offset: 0,
    });
    const events = await assetReviewApi.listBillingTaskExtensionEvents(
      "project-one",
      "task-one",
    );
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project-one/billing-review-tasks/task-one/extension-events?limit=50&offset=0",
    );
    expect(events.items[0].event_type).toBe("approved");
  });

  it("queries SLA operational summaries with dynamic task, assignee, and date filters", async () => {
    vi.mocked(request).mockResolvedValueOnce({
      project_id: "project-one",
      as_of: 9000,
      filters: {
        assigned_to: 7,
        task_type: "custom-review",
        created_after: 1000,
        created_before: 8000,
      },
      overall: {
        total_tasks: 4,
        sla_tasks: 3,
        completed_tasks: 2,
        completed_on_time: 1,
        completed_late: 1,
        active_overdue: 1,
        completion_rate: 0.5,
        on_time_rate: 0.5,
        average_processing_seconds: 120,
        average_lateness_seconds: 30,
        average_active_overdue_seconds: 60,
      },
      by_task_type: [],
      by_assignee: [],
    });
    const summary = await assetReviewApi.getBillingReviewSlaSummary("project-one", {
      assignedTo: 7,
      taskType: "custom-review",
      createdAfter: 1000,
      createdBefore: 8000,
    });
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-review-tasks/sla-summary?assigned_to=7&task_type=custom-review&created_after=1000&created_before=8000",
    );
    expect(summary.overall.on_time_rate).toBe(0.5);
    expect(summary.overall.active_overdue).toBe(1);
  });

  it("queries overdue tasks and submits deadline extension decisions", async () => {
    vi.mocked(request).mockResolvedValueOnce({
      items: [{ task_id: "task-one", sla_state: "overdue", overdue_seconds: 60 }],
      total: 1,
      as_of: 1000,
      limit: 20,
      offset: 0,
    });
    const overdue = await assetReviewApi.listOverdueBillingReviewTasks(
      "project-one", { asOf: 1000, limit: 20 },
    );
    expect(overdue.total).toBe(1);
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-review-tasks/overdue?as_of=1000&limit=20",
    );

    vi.mocked(request).mockResolvedValueOnce({
      request_id: "extension-one",
      project_id: "project-one",
      task_id: "task-one",
      requested_by: 9,
      requested_due_at: 5000,
      rationale: "additional review",
      status: "approved",
      decision_comment: "approved",
      created_at: 1000,
      decided_at: 1100,
    });
    await assetReviewApi.decideBillingTaskExtensionRequest(
      "project-one", "extension-one", { decision: "approved", comment: "approved" },
    );
    expect(request).toHaveBeenLastCalledWith(
      "/asset-review/projects/project-one/billing-task-extension-requests/extension-one/decision",
      {
        method: "POST",
        body: JSON.stringify({ decision: "approved", comment: "approved" }),
      },
    );
  });

  it("queries SLA notification delivery metrics with configurable filters", async () => {
    vi.mocked(request).mockResolvedValueOnce({
      total_notifications: 8,
      pending: 1,
      processing: 0,
      sent: 5,
      failed: 1,
      dead: 1,
      cancelled: 0,
      average_delivery_seconds: 2.5,
      average_attempts_for_delivery: 1.2,
      delivery_success_rate: 5 / 6,
      delivery_failure_rate: 1 / 6,
      terminal_delivery_count: 6,
      by_channel: [{
        channel_key: "internal.inbox",
        total_notifications: 8,
        sent: 5,
        failed: 1,
        dead: 1,
        cancelled: 0,
      }],
      by_task_type: [{
        task_type: "custom-review",
        total_notifications: 8,
        sent: 5,
        failed: 1,
        dead: 1,
        cancelled: 0,
      }],
      filters: { channel_key: "internal.inbox", task_type: "custom-review" },
    });

    const summary = await assetReviewApi.getBillingNotificationDeliverySummary(
      "project-one",
      {
        channelKey: "internal.inbox",
        taskType: "custom-review",
        createdAfter: 100,
        createdBefore: 200,
      },
    );

    expect(summary.delivery_success_rate).toBe(5 / 6);
    expect(summary.by_task_type[0].task_type).toBe("custom-review");
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-notification-delivery-summary?channel_key=internal.inbox&task_type=custom-review&created_after=100&created_before=200",
    );
  });


  it("requeues a dead-letter notification with an explicit audit rationale", async () => {
    vi.mocked(request).mockResolvedValueOnce({
      notification_id: "notification-one",
      project_id: "project-one",
      task_id: "task-one",
      rule_id: "rule-one",
      channel_key: "internal.inbox",
      dedupe_key: "dedupe-one",
      payload: {},
      status: "pending",
      attempt_count: 0,
      available_at: 200,
      created_at: 100,
      updated_at: 200,
    });

    const result = await assetReviewApi.replayDeadBillingNotification(
      "project-one", "notification-one", "provider credentials repaired",
    );

    expect(result.status).toBe("pending");
    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/billing-notifications/notification-one/replay",
      {
        method: "POST",
        body: JSON.stringify({ rationale: "provider credentials repaired" }),
      },
    );
  });

});
