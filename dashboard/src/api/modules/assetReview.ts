import { request } from "../request";

export type AssetReviewProjectStatus = "draft" | "in_progress" | "completed" | "archived";

export interface AssetReviewProject {
  project_id: string;
  project_code?: string | null;
  name: string;
  valuation_purpose?: string | null;
  valuation_type?: string | null;
  client_name?: string | null;
  appraised_entity_name?: string | null;
  benchmark_date?: string | null;
  status: AssetReviewProjectStatus;
  description?: string | null;
  owner_user_id: number;
  member_role: "owner" | "editor" | "reviewer" | "viewer";
  created_at: number;
  updated_at: number;
}

export interface AssetReviewProjectWrite {
  name: string;
  project_code?: string | null;
  valuation_purpose?: string | null;
  valuation_type?: string | null;
  client_name?: string | null;
  appraised_entity_name?: string | null;
  benchmark_date?: string | null;
  description?: string | null;
}

export const assetReviewApi = {
  listProjects: (limit = 50, offset = 0) =>
    request<AssetReviewProject[]>(`/asset-review/v1/projects?limit=${limit}&offset=${offset}`),
  getProject: (projectId: string) =>
    request<AssetReviewProject>(`/asset-review/v1/projects/${encodeURIComponent(projectId)}`),
  createProject: (body: AssetReviewProjectWrite) =>
    request<AssetReviewProject>("/asset-review/v1/projects", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateProject: (projectId: string, body: Partial<AssetReviewProjectWrite> & { status?: AssetReviewProjectStatus }) =>
    request<AssetReviewProject>(`/asset-review/v1/projects/${encodeURIComponent(projectId)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
};
