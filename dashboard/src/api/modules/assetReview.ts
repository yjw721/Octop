import { request, requestBlob } from "../request";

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

export interface AssetReviewDocument {
  document_id: string;
  project_id: string;
  document_name: string;
  document_type: string;
  mime_type?: string | null;
  file_size: number;
  checksum_sha256?: string | null;
  parse_status: "pending" | "processing" | "completed" | "failed";
  metadata_json?: string;
  uploaded_by_user_id: number;
  created_at: number;
  parsed_at?: number | null;
  page_count?: number | null;
  extracted_char_count?: number;
  parse_error?: string | null;
}

export const assetReviewDocumentApi = {
  list: (projectId: string) =>
    request<AssetReviewDocument[]>("/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/documents"),
  upload: (projectId: string, file: File, documentType = "source") =>
    request<AssetReviewDocument>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/documents?document_type=" + encodeURIComponent(documentType),
      {
        method: "POST",
        body: file,
        headers: {
          "Content-Type": file.type || "application/octet-stream",
          "X-File-Name": encodeURIComponent(file.name),
        },
      },
    ),
  parse: (projectId: string, documentId: string, ocr = false) =>
    request<{
      document_id: string;
      parse_status: string;
      page_count: number | null;
      extracted_char_count: number;
      parser: string;
      ocr_used: boolean;
      text_preview: string;
    }>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/documents/" + encodeURIComponent(documentId) + "/parse",
      { method: "POST", body: JSON.stringify({ ocr }) },
    ),
  delete: (projectId: string, documentId: string) =>
    request<void>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/documents/" + encodeURIComponent(documentId),
      { method: "DELETE" },
    ),
  download: (projectId: string, documentId: string) =>
    requestBlob("/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/documents/" + encodeURIComponent(documentId) + "/download"),
  readText: (projectId: string, documentId: string) =>
    request<{ document_id: string; text: string }>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/documents/" + encodeURIComponent(documentId) + "/text",
    ),
};


export interface AssetReviewReportTemplate {
  template_id: string;
  project_id: string;
  template_name: string;
  asset_category: string;
  description?: string | null;
  status: "draft" | "published" | "archived";
  template_version_id?: string | null;
  version_no?: number | null;
  structure: {
    template_code?: string;
    business_type?: string;
    structure?: { sections?: Array<{ section_code: string; title: string }> };
    placeholders?: Array<{ placeholder_key: string; occurrence_count: number }>;
    missing_dictionary_fields?: Array<{ placeholder_key: string; suggested_field_code: string }>;
    chapter_mappings?: Array<{
      chapter_code: string; chapter_name: string; chapter_attribute?: string;
      required_field_codes?: string[]; evidence_source?: string; generation_mode?: string;
    }>;
    chapter_mapping_status?: string;
  };
  field_mapping: {
    mappings?: Array<{ placeholder_key: string; field_code: string; mapping_status: string; confirmation_status: string }>;
    mapping_count?: number;
    mapped_count?: number;
    unmapped_count?: number;
  };
}

export interface AssetReviewDictionaryField {
  field_record_id: string;
  project_id: string;
  field_code: string;
  version_no: number;
  field_name: string;
  system_name?: string | null;
  business_definition?: string | null;
  data_domain?: string | null;
  data_type: string;
  unit?: string | null;
  currency?: string | null;
  precision_scale?: number | null;
  nullable: boolean;
  sensitivity_level?: string | null;
  normalization?: Record<string, unknown>;
  applicable_business_types?: string[];
  source_priority?: string | null;
  related_rule_ids?: string[];
  confirmation_status: "pending" | "confirmed";
  source_document_id?: string | null;
  source_sheet?: string | null;
  source_row?: number | null;
}

export const assetReviewTemplateApi = {
  list: (projectId: string) =>
    request<AssetReviewReportTemplate[]>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/templates",
    ),
  get: (projectId: string, templateId: string) =>
    request<AssetReviewReportTemplate>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/templates/" + encodeURIComponent(templateId),
    ),
  import: (projectId: string, body: {
    template_document_id: string;
    dictionary_document_id: string;
    template_name: string;
    template_code: string;
    business_type: string;
  }) =>
    request<AssetReviewReportTemplate>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/templates/import",
      { method: "POST", body: JSON.stringify(body) },
    ),
  listDictionaryFields: (projectId: string) =>
    request<AssetReviewDictionaryField[]>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/dictionary-fields",
    ),
  createDictionaryField: (projectId: string, body: Partial<AssetReviewDictionaryField> & {
    field_code: string; field_name: string;
  }) =>
    request<AssetReviewDictionaryField>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/dictionary-fields",
      { method: "POST", body: JSON.stringify(body) },
    ),
  updateMapping: (projectId: string, templateId: string, placeholderKey: string, body: {
    field_code: string; confirmation_status: "pending" | "confirmed";
  }) =>
    request<{ template_id: string; placeholder_key: string; field_code: string; confirmation_status: string }>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/templates/" +
      encodeURIComponent(templateId) + "/mappings/" + encodeURIComponent(placeholderKey),
      { method: "PATCH", body: JSON.stringify(body) },
    ),
  updateChapters: (projectId: string, templateId: string, chapterMappings: Array<{
    chapter_code: string; chapter_name: string; chapter_attribute?: string;
    required_field_codes: string[]; evidence_source?: string; generation_mode?: string;
  }>) =>
    request<{ template_id: string; chapter_mappings: Array<{ chapter_code: string; chapter_name: string }>; chapter_mapping_status: string }>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/templates/" +
      encodeURIComponent(templateId) + "/chapters",
      { method: "PUT", body: JSON.stringify({ chapter_mappings: chapterMappings }) },
    ),
  validate: (projectId: string, templateId: string) =>
    request<{
      template_id: string; status: string; valid: boolean; publishable: boolean;
      error_count: number; warning_count: number;
      errors: Array<{ code: string; message: string }>;
      warnings: Array<{ code: string; message: string }>;
    }>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/templates/" +
      encodeURIComponent(templateId) + "/validation",
    ),
  publish: (projectId: string, templateId: string) =>
    request<{ template_id: string; status: string; published_at: number }>(
      "/asset-review/v1/projects/" + encodeURIComponent(projectId) + "/templates/" +
      encodeURIComponent(templateId) + "/publish",
      { method: "POST" },
    ),
};
