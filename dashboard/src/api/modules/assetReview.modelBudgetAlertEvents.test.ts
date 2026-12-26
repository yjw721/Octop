import { beforeEach, describe, expect, it, vi } from "vitest";

import { request } from "../request";
import { assetReviewApi } from "./assetReview";

vi.mock("../request", () => ({
  request: vi.fn(),
  requestBlob: vi.fn(),
}));

describe("assetReviewApi model budget alert events", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("evaluates configured budgets and returns newly created idempotent events", async () => {
    vi.mocked(request).mockResolvedValue({
      created_count: 1,
      items: [{
        event_id: "event-one",
        project_id: "project-one",
        budget_id: "budget-one",
        event_key: "budget-one:100:200:threshold:80",
        event_type: "threshold_reached",
        threshold_percent: 80,
        currency: "USD",
        budget_amount: "100.00",
        consumed_amount: "85.00",
        consumption_percent: 85,
        period_start: 100,
        period_end: 200,
        status: "open",
        observed_at: 180,
        updated_at: 180,
        updated_by: 7,
      }],
    });

    const result = await assetReviewApi.evaluateModelBudgetAlertEvents("project-one");

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/model-budget-alert-events/evaluate",
      { method: "POST" },
    );
    expect(result.created_count).toBe(1);
    expect(result.items[0].event_type).toBe("threshold_reached");
  });

  it("filters event lists and encodes pagination", async () => {
    vi.mocked(request).mockResolvedValue({
      items: [],
      total: 0,
      limit: 20,
      offset: 40,
    });

    await assetReviewApi.listModelBudgetAlertEvents("project/one", {
      status: "acknowledged",
      limit: 20,
      offset: 40,
    });

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project%2Fone/model-budget-alert-events?status=acknowledged&limit=20&offset=40",
    );
  });

  it("updates event status with an audit comment", async () => {
    vi.mocked(request).mockResolvedValue({ event: { event_id: "event-one", status: "closed" } });

    await assetReviewApi.updateModelBudgetAlertEventStatus(
      "project-one",
      "event/one",
      "closed",
      "Follow-up completed",
    );

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/model-budget-alert-events/event%2Fone/status",
      {
        method: "POST",
        body: JSON.stringify({ status: "closed", comment: "Follow-up completed" }),
      },
    );
  });
});
