import { beforeEach, describe, expect, it, vi } from "vitest";

import { request } from "../request";
import { assetReviewApi } from "./assetReview";

vi.mock("../request", () => ({
  request: vi.fn(),
  requestBlob: vi.fn(),
}));

describe("assetReviewApi model invocation details", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("applies workflow, node, status, pricing, model, time and pagination filters", async () => {
    vi.mocked(request).mockResolvedValue({
      items: [{
        invocation_id: "invocation-one",
        project_id: "project-one",
        report_id: null,
        workflow_run_id: "workflow-one",
        node_execution_id: "node-one",
        model_ref: "local/model",
        operation: "chapter_generation",
        prompt_version: "",
        prompt_sha256: "",
        response_sha256: "",
        status: "succeeded",
        latency_ms: 120,
        input_tokens: 20,
        output_tokens: 10,
        total_tokens: 30,
        cached_input_tokens: 0,
        pricing_version: "price-v1",
        pricing_currency: "USD",
        pricing_snapshot: { version: "price-v1" },
        input_cost: "0.01",
        output_cost: "0.02",
        cached_input_cost: "0",
        total_cost: "0.03",
        pricing_status: "estimated",
        error_category: "",
        created_at: 100,
        finished_at: 101,
      }],
      total: 1,
      limit: 25,
      offset: 25,
    });

    const result = await assetReviewApi.listModelInvocations("project/one", {
      reportId: "report-one",
      workflowRunId: "workflow-one",
      nodeExecutionId: "node-one",
      status: "succeeded",
      pricingStatus: "estimated",
      modelRef: "local/model",
      createdAfter: 100,
      createdBefore: 200,
      limit: 25,
      offset: 25,
    });

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project%2Fone/model-invocations?report_id=report-one&workflow_run_id=workflow-one&node_execution_id=node-one&status=succeeded&pricing_status=estimated&model_ref=local%2Fmodel&created_after=100&created_before=200&limit=25&offset=25",
    );
    expect(result.total).toBe(1);
    expect(result.items[0].node_execution_id).toBe("node-one");
  });

  it("uses bounded default pagination when filters are omitted", async () => {
    vi.mocked(request).mockResolvedValue({
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });

    await assetReviewApi.listModelInvocations("project-one");

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/model-invocations?limit=50&offset=0",
    );
  });
});
