import { apiRequest } from "@/services/apiClient";
import type {
  GitHubConnectRequest,
  GitHubConnectionsResponse,
  GitHubStatus,
  GitHubValidateRequest,
  GitHubValidationResponse,
} from "@/types/github";

const BASE = "/api/v1/integrations/github";

export function getGitHubStatus(): Promise<GitHubStatus> {
  return apiRequest<GitHubStatus>(`${BASE}/status`);
}

export function listGitHubConnections(): Promise<GitHubConnectionsResponse> {
  return apiRequest<GitHubConnectionsResponse>(`${BASE}/connections`);
}

export function connectGitHub(payload: GitHubConnectRequest): Promise<GitHubStatus> {
  return apiRequest<GitHubStatus>(`${BASE}/connect`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function validateGitHub(
  payload?: GitHubValidateRequest,
): Promise<GitHubValidationResponse> {
  return apiRequest<GitHubValidationResponse>(`${BASE}/validate`, {
    method: "POST",
    body: JSON.stringify(payload ?? {}),
  });
}

export function validateGitHubConnection(
  connectionId: string,
): Promise<GitHubValidationResponse> {
  return apiRequest<GitHubValidationResponse>(
    `${BASE}/connections/${encodeURIComponent(connectionId)}/validate`,
    { method: "POST" },
  );
}

export function disconnectGitHubConnection(connectionId: string): Promise<GitHubStatus> {
  return apiRequest<GitHubStatus>(
    `${BASE}/connections/${encodeURIComponent(connectionId)}`,
    { method: "DELETE" },
  );
}

/** Legacy disconnect-all. Prefer disconnectGitHubConnection for individual PATs. */
export function disconnectGitHub(): Promise<GitHubStatus> {
  return apiRequest<GitHubStatus>(`${BASE}/disconnect`, {
    method: "DELETE",
  });
}
