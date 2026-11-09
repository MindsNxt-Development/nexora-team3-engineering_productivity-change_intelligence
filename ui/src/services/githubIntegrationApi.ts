import { apiRequest } from "@/services/apiClient";
import type {
  GitHubConnectRequest,
  GitHubStatus,
  GitHubValidationResponse,
} from "@/types/github";

const BASE = "/api/v1/integrations/github";

export function getGitHubStatus(): Promise<GitHubStatus> {
  return apiRequest<GitHubStatus>(`${BASE}/status`);
}

export function connectGitHub(payload: GitHubConnectRequest): Promise<GitHubStatus> {
  return apiRequest<GitHubStatus>(`${BASE}/connect`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function validateGitHub(
  payload?: Partial<GitHubConnectRequest>,
): Promise<GitHubValidationResponse> {
  return apiRequest<GitHubValidationResponse>(`${BASE}/validate`, {
    method: "POST",
    body: JSON.stringify(payload ?? {}),
  });
}

export function disconnectGitHub(): Promise<GitHubStatus> {
  return apiRequest<GitHubStatus>(`${BASE}/disconnect`, {
    method: "DELETE",
  });
}
