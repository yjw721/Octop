import { beforeEach, describe, expect, it, vi } from "vitest";

import { request } from "../request";
import { assetReviewApi } from "./assetReview";

vi.mock("../request", () => ({
  request: vi.fn(),
  requestBlob: vi.fn(),
}));

describe("assetReviewApi model budgets", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("lists budgets with their currency-specific usage summaries", async () => {
    vi.mocked(request).mockResolvedValue({
      items: [{
        budget_id: "budget-one",
        project_id: "project-one",
        currency: "USD",
        budget_amount: "100.00",
        period_start: 100,
        period_end: 200,
        alert_thresholds: [50, 80, 100],
        enabled: true,
        created_by: 7,
        created_at: 100,
        updated_at: 100,
        summary: {
          budget_id: "budget-one",
          project_id: "project-one",
          currency: "USD",
          budget_amount: "100.00",
          consumed_amount: "60.00000000",
          remaining_amount: "40.00000000",
          consumption_percent: 60,
          alert_thresholds: [50, 80, 100],
          reached_thresholds: [50],
          estimated_invocation_count: 3,
          period_start: 100,
          period_end: 200,
          enabled: true,
          over_budget: false,
        },
      }],
    });

    const result = await assetReviewApi.listModelBudgets("project/one");

    expect(request).toHaveBeenCalledWith("/asset-review/projects/project%2Fone/model-budgets");
    expect(result.items[0].summary.reached_thresholds).toEqual([50]);
  });

  it("loads immutable budget revision history with pagination", async () => {
    vi.mocked(request).mockResolvedValue({
      items: [{
        revision_id: "revision-one",
        budget_id: "budget-one",
        project_id: "project-one",
        actor_user_id: 7,
        action: "created",
        snapshot: {
          currency: "USD",
          budget_amount: "100.00",
          period_start: 100,
          period_end: 200,
          alert_thresholds: [50, 80],
          enabled: true,
        },
        created_at: 150,
      }],
      limit: 10,
      offset: 20,
    });

    const result = await assetReviewApi.listModelBudgetRevisions("project-one", "budget-one", 10, 20);

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/model-budgets/budget-one/revisions?limit=10&offset=20",
    );
    expect(result.items[0].snapshot.budget_amount).toBe("100.00");
  });

  it("creates a budget with configurable period and alert thresholds", async () => {
    vi.mocked(request).mockResolvedValue({ budget: {}, summary: {} });

    await assetReviewApi.createModelBudget("project-one", {
      currency: "USD",
      budget_amount: "250.00",
      period_start: 100,
      period_end: 200,
      alert_thresholds: [60, 90],
      enabled: true,
    });

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/model-budgets",
      {
        method: "POST",
        body: JSON.stringify({
          currency: "USD",
          budget_amount: "250.00",
          period_start: 100,
          period_end: 200,
          alert_thresholds: [60, 90],
          enabled: true,
        }),
      },
    );
  });
});
