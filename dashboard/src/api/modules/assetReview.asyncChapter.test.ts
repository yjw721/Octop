import { beforeEach, describe, expect, it, vi } from "vitest";

import { request } from "../request";
import { assetReviewApi } from "./assetReview";

vi.mock("../request", () => ({
  request: vi.fn(),
  requestBlob: vi.fn(),
}));

describe("assetReviewApi.enqueueChapterGeneration", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("posts to the section async endpoint with an idempotency header", async () => {
    vi.mocked(request).mockResolvedValue({
      queued: true,
      run: { run_id: "run-1", status: "queued" },
    });

    await assetReviewApi.enqueueChapterGeneration(
      "report/one",
      "section one",
      "request-key-1",
      { model_ref: "local/model", allow_remote_model: false },
    );

    expect(request).toHaveBeenCalledWith(
      "/asset-review/reports/report%2Fone/sections/section%20one/generate-async",
      {
        method: "POST",
        headers: { "Idempotency-Key": "request-key-1" },
        body: JSON.stringify({
          model_ref: "local/model",
          allow_remote_model: false,
        }),
      },
    );
  });
});
