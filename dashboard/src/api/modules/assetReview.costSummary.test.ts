import { beforeEach, describe, expect, it, vi } from "vitest";

import { request } from "../request";
import { assetReviewApi } from "./assetReview";

vi.mock("../request", () => ({
  request: vi.fn(),
  requestBlob: vi.fn(),
}));

describe("assetReviewApi.getModelInvocationCostSummary", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("loads project cost totals without combining currencies", async () => {
    vi.mocked(request).mockResolvedValue({
      summary: {
        estimated_by_currency: [
          { currency: "USD", invocation_count: 2, total_cost: "0.01250000" },
          { currency: "CNY", invocation_count: 1, total_cost: "0.03000000" },
        ],
        estimated_by_model_and_pricing_version: [],
        estimated_by_workflow_run_and_operation: [],
        estimated_by_agent_node: [{
          currency: "USD",
          workflow_run_id: "run-one",
          node_execution_id: "node-execution-one",
          node_id: "chapter",
          agent_type: "asset_review.chapter_generation",
          model_ref: "local/model",
          pricing_version: "pricing-v1",
          operation: "chapter_generation",
          invocation_count: 2,
          total_cost: "0.01250000",
        }],
        estimated_by_operation: [],
        pricing_status_counts: {
          estimated: 3,
          usage_incomplete: 1,
          pricing_unavailable: 2,
          not_estimated: 4,
        },
        filters: {},
        billing_notice: "Application estimates only.",
      },
    });

    const result = await assetReviewApi.getModelInvocationCostSummary("project/one");

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project%2Fone/model-invocation-cost-summary",
    );
    expect(result.summary.estimated_by_currency).toHaveLength(2);
    expect(result.summary.pricing_status_counts.usage_incomplete).toBe(1);
    expect(result.summary.estimated_by_agent_node[0].agent_type).toBe(
      "asset_review.chapter_generation",
    );
  });

  it("encodes optional report and time-window filters", async () => {
    vi.mocked(request).mockResolvedValue({
      summary: {
        estimated_by_currency: [],
        estimated_by_model_and_pricing_version: [],
        estimated_by_workflow_run_and_operation: [],
        estimated_by_agent_node: [],
        estimated_by_operation: [],
        pricing_status_counts: {},
        filters: {},
        billing_notice: "Application estimates only.",
      },
    });

    await assetReviewApi.getModelInvocationCostSummary("project-one", {
      reportId: "report/one",
      createdAfter: 100,
      createdBefore: 200,
    });

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/model-invocation-cost-summary?report_id=report%2Fone&created_after=100&created_before=200",
    );
  });
});
