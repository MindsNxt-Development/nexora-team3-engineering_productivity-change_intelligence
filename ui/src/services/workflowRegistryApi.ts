import { apiRequest } from "@/services/apiClient";
import type { WorkflowRegistryListResponse } from "@/types/workflowRegistry";

const BASE = "/api/v1/deployment-workflows";

/** Trigger catalogue workflow discovery for the current filter scope. */
export function refreshDeploymentWorkflows(params: {
  organisation?: string;
  repository?: string;
  signal?: AbortSignal;
} = {}): Promise<WorkflowRegistryListResponse> {
  const search = new URLSearchParams();
  if (params.organisation?.trim()) {
    search.set("organisation", params.organisation.trim());
  }
  if (params.repository?.trim()) {
    search.set("repository", params.repository.trim());
  }
  const qs = search.toString();
  return apiRequest<WorkflowRegistryListResponse>(
    `${BASE}/refresh${qs ? `?${qs}` : ""}`,
    { method: "POST", signal: params.signal },
  );
}
