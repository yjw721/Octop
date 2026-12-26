import { beforeEach, describe, expect, it, vi } from "vitest";

import { request } from "../request";
import { assetReviewApi } from "./assetReview";

vi.mock("../request", () => ({
  request: vi.fn(),
  requestBlob: vi.fn(),
}));

describe("assetReviewApi.listWorkflowRuns", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("requests a bounded page and carries the status filter", async () => {
    vi.mocked(request).mockResolvedValue({
      items: [],
      has_more: true,
      limit: 10,
      offset: 20,
    });

    await assetReviewApi.listWorkflowRuns("project/one", "running", 10, 20);

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project%2Fone/workflow-runs?status=running&limit=10&offset=20",
    );
  });

  it("requests the first page when no status filter is selected", async () => {
    vi.mocked(request).mockResolvedValue({
      items: [],
      has_more: false,
      limit: 50,
      offset: 0,
    });

    await assetReviewApi.listWorkflowRuns("project-one");

    expect(request).toHaveBeenCalledWith(
      "/asset-review/projects/project-one/workflow-runs?limit=50&offset=0",
    );
  });
});


describe("assetReviewApi.retryWorkflowRun", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("posts to the encoded run retry endpoint without client-controlled retry data", async () => {
    vi.mocked(request).mockResolvedValue({ run: { run_id: "run/one", status: "queued" } });

    await assetReviewApi.retryWorkflowRun("run/one");

    expect(request).toHaveBeenCalledWith(
      "/asset-review/workflow-runs/run%2Fone/retry",
      { method: "POST" },
    );
  });
});


describe("assetReviewApi.analyzeWorkflowRunRecovery", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("requests the read-only recovery analysis endpoint for an encoded run id", async () => {
    vi.mocked(request).mockResolvedValue({
      analysis: {
        run_id: "run/one",
        run_status: "failed",
        failed_node_ids: ["writer"],
        affected_node_ids: ["writer", "assemble"],
        candidate_pending_node_ids: ["assemble"],
        blocked_downstream_nodes: [],
        node_recovery_policies: [],
        policy_blocked_node_ids: [],
        unaffected_node_ids: ["source"],
        requires_operator_review: false,
        requires_operator_approval: true,
        automatic_replay_permitted: false,
        automatic_replay_reason: "operator approval required",
      },
    });

    await assetReviewApi.analyzeWorkflowRunRecovery("run/one");

    expect(request).toHaveBeenCalledWith(
      "/asset-review/workflow-runs/run%2Fone/recovery-analysis",
    );
  });
});


describe("assetReviewApi workflow recovery approvals", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("creates a human review request without sending a replay command", async () => {
    vi.mocked(request).mockResolvedValue({
      approval: { approval_id: "approval-1", status: "pending" },
      replay_enqueued: false,
    });

    await assetReviewApi.requestWorkflowRecoveryApproval("run/one", "核查下游副作用");

    expect(request).toHaveBeenCalledWith(
      "/asset-review/workflow-runs/run%2Fone/recovery-approvals",
      {
        method: "POST",
        body: JSON.stringify({ rationale: "核查下游副作用" }),
      },
    );
  });

  it("records an independent decision with its comment", async () => {
    vi.mocked(request).mockResolvedValue({
      approval: { approval_id: "approval-1", status: "approved" },
      replay_enqueued: false,
    });

    await assetReviewApi.decideWorkflowRecoveryApproval(
      "approval/one",
      "approved",
      "人工核查已完成",
    );

    expect(request).toHaveBeenCalledWith(
      "/asset-review/recovery-approvals/approval%2Fone/decision",
      {
        method: "POST",
        body: JSON.stringify({
          decision: "approved",
          comment: "人工核查已完成",
        }),
      },
    );
  });
});


describe("assetReviewApi.listWorkflowRecoveryApprovals", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("loads approval history and server-calculated action permissions", async () => {
    vi.mocked(request).mockResolvedValue({
      items: [{ approval_id: "approval-1", status: "pending", can_decide: true }],
      can_request: false,
    });

    await assetReviewApi.listWorkflowRecoveryApprovals("run/one");

    expect(request).toHaveBeenCalledWith(
      "/asset-review/workflow-runs/run%2Fone/recovery-approvals",
    );
  });
});
