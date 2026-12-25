import { request } from "../request";

export interface AssetReviewProject {
  project_id: string;
  owner_user_id: number;
  name: string;
  project_type: string;
  valuation_subject: string;
  status: string;
  metadata: Record<string, unknown>;
  created_at: number;
  updated_at: number;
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
  source_locator: Record<string, unknown>;
  status: "pending" | "confirmed" | "rejected";
  review_comment?: string | null;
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
    },
  ) =>
    request<{ fact: AssetReviewFact }>(
      `/asset-review/projects/${encodeURIComponent(projectId)}/facts`,
      { method: "POST", body: JSON.stringify(body) },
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
