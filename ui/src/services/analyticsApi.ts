import { apiRequest } from "@/services/apiClient";
import type { PrWorkflowAnalyticsResponse } from "@/types/analytics";

const BASE = "/api/v1/analytics/repositories";

export function getPrWorkflowAnalytics(
  owner: string,
  repo: string,
  from?: string,
  to?: string,
): Promise<PrWorkflowAnalyticsResponse> {
  const params = new URLSearchParams();
  if (from) {
    params.set("from", from);
  }
  if (to) {
    params.set("to", to);
  }
  const query = params.toString();
  return apiRequest(
    `${BASE}/${owner}/${repo}/pr-workflow${query ? `?${query}` : ""}`,
  );
}
