import { apiRequest } from "@/services/apiClient";
import type {
  ConfirmMappingRequest,
  CorrectMappingRequest,
  ListMappingReviewsParams,
  MappingDecisionHistoryResponse,
  MappingReviewDetailResponse,
  MappingReviewListResponse,
  PocDashboardResponse,
  RejectMappingRequest,
  ReopenMappingRequest,
} from "@/types/changeIntelligence";

const BASE = "/api/v1/change-intelligence";

export function listMappingReviews(
  params: ListMappingReviewsParams = {},
): Promise<MappingReviewListResponse> {
  const search = new URLSearchParams();
  if (params.status) {
    search.set("status", params.status);
  }
  if (params.relationship_type) {
    search.set("relationship_type", params.relationship_type);
  }
  if (params.include_automatic) {
    search.set("include_automatic", "true");
  }
  const query = search.toString();
  return apiRequest(`${BASE}/mapping-reviews${query ? `?${query}` : ""}`);
}

export function getMappingReview(mappingId: string): Promise<MappingReviewDetailResponse> {
  return apiRequest(`${BASE}/mapping-reviews/${encodeURIComponent(mappingId)}`);
}

export function getMappingReviewHistory(
  mappingId: string,
): Promise<MappingDecisionHistoryResponse> {
  return apiRequest(`${BASE}/mapping-reviews/${encodeURIComponent(mappingId)}/history`);
}

export function confirmMappingReview(
  mappingId: string,
  body: ConfirmMappingRequest,
): Promise<MappingReviewDetailResponse> {
  return apiRequest(`${BASE}/mapping-reviews/${encodeURIComponent(mappingId)}/confirm`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function rejectMappingReview(
  mappingId: string,
  body: RejectMappingRequest,
): Promise<MappingReviewDetailResponse> {
  return apiRequest(`${BASE}/mapping-reviews/${encodeURIComponent(mappingId)}/reject`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function correctMappingReview(
  mappingId: string,
  body: CorrectMappingRequest,
): Promise<MappingReviewDetailResponse> {
  return apiRequest(`${BASE}/mapping-reviews/${encodeURIComponent(mappingId)}/correct`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export type ChangeIntelligenceDataMode = "mock" | "hybrid";

export interface GetDashboardParams {
  refresh?: boolean;
  /** Run analysis for the selected pull request; requires `pullRequest`. */
  analyse?: boolean;
  repository?: string | null;
  pullRequest?: number | null;
  taskId?: string | null;
  /** Per-request override; when omitted the API uses process CI_DATA_MODE. */
  dataMode?: ChangeIntelligenceDataMode | null;
}

export function getChangeIntelligenceDashboard(
  refreshOrParams: boolean | GetDashboardParams = false,
): Promise<PocDashboardResponse> {
  const params: GetDashboardParams =
    typeof refreshOrParams === "boolean"
      ? { refresh: refreshOrParams }
      : refreshOrParams;
  const search = new URLSearchParams();
  if (params.refresh) {
    search.set("refresh", "true");
  }
  if (params.analyse) {
    search.set("analyse", "true");
  }
  if (params.repository) {
    search.set("repository", params.repository);
  }
  if (params.pullRequest != null) {
    search.set("pull_request", String(params.pullRequest));
  }
  if (params.taskId) {
    search.set("task_id", params.taskId);
  }
  if (params.dataMode === "mock" || params.dataMode === "hybrid") {
    search.set("data_mode", params.dataMode);
  }
  const query = search.toString();
  return apiRequest(`${BASE}/poc/dashboard${query ? `?${query}` : ""}`);
}

export function reopenMappingReview(
  mappingId: string,
  body: ReopenMappingRequest,
): Promise<MappingReviewDetailResponse> {
  return apiRequest(`${BASE}/mapping-reviews/${encodeURIComponent(mappingId)}/reopen`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}
