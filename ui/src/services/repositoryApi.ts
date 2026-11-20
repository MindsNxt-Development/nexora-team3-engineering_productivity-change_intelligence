import { apiRequest } from "@/services/apiClient";
import type {
  BranchSummary,
  ChangedFileSummary,
  CommitSummary,
  PaginatedResponse,
  PullRequestDetail,
  PullRequestSummary,
  RepositoryDetail,
  RepositorySummary,
  ReviewSummary,
  UnifiedRepositoryCatalogue,
} from "@/types/github";

const BASE = "/api/v1/repositories";

export function listRepositories(page = 1, perPage = 30): Promise<PaginatedResponse<RepositorySummary>> {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  return apiRequest(`${BASE}?${params.toString()}`);
}

export function getRepositoryCatalogue(): Promise<UnifiedRepositoryCatalogue> {
  return apiRequest<UnifiedRepositoryCatalogue>(`${BASE}/catalogue`);
}

export function refreshRepositoryCatalogue(): Promise<UnifiedRepositoryCatalogue> {
  return apiRequest<UnifiedRepositoryCatalogue>(`${BASE}/catalogue/refresh`, {
    method: "POST",
  });
}

export function getRepository(owner: string, repo: string): Promise<RepositoryDetail> {
  return apiRequest(`${BASE}/${owner}/${repo}`);
}

export function listBranches(
  owner: string,
  repo: string,
  page = 1,
  perPage = 30,
): Promise<PaginatedResponse<BranchSummary>> {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  return apiRequest(`${BASE}/${owner}/${repo}/branches?${params.toString()}`);
}

export function listCommits(
  owner: string,
  repo: string,
  page = 1,
  perPage = 30,
  sha?: string,
): Promise<PaginatedResponse<CommitSummary>> {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  if (sha) {
    params.set("sha", sha);
  }
  return apiRequest(`${BASE}/${owner}/${repo}/commits?${params.toString()}`);
}

export function listPullRequests(
  owner: string,
  repo: string,
  page = 1,
  perPage = 30,
  state: "open" | "closed" | "all" = "open",
): Promise<PaginatedResponse<PullRequestSummary>> {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
    state,
  });
  return apiRequest(`${BASE}/${owner}/${repo}/pull-requests?${params.toString()}`);
}

export function getPullRequest(
  owner: string,
  repo: string,
  number: number,
): Promise<PullRequestDetail> {
  return apiRequest(`${BASE}/${owner}/${repo}/pull-requests/${number}`);
}

export function listPullRequestFiles(
  owner: string,
  repo: string,
  number: number,
  page = 1,
  perPage = 30,
): Promise<PaginatedResponse<ChangedFileSummary>> {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  return apiRequest(
    `${BASE}/${owner}/${repo}/pull-requests/${number}/files?${params.toString()}`,
  );
}

export function listReviews(
  owner: string,
  repo: string,
  number: number,
  page = 1,
  perPage = 30,
): Promise<PaginatedResponse<ReviewSummary>> {
  const params = new URLSearchParams({
    page: String(page),
    per_page: String(perPage),
  });
  return apiRequest(
    `${BASE}/${owner}/${repo}/pull-requests/${number}/reviews?${params.toString()}`,
  );
}
