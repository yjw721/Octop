import { request, requestBlob } from "../request";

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
    request<{ document_id: string; parse_status: string; block_count: number }>(
      `/asset-review/documents/${encodeURIComponent(documentId)}/parse`,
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

