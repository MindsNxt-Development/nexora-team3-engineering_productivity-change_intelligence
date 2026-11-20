import { apiRequest } from "@/services/apiClient";
import type {
  PrWorkflowAnalyticsResponse,
  UnifiedPrWorkflowAnalyticsResponse,
} from "@/types/analytics";
import type {
  DeploymentHistoryQuery,
  DeploymentHistoryResponse,
} from "@/types/deployments";
import type { EngineeringMetricsResponse } from "@/types/engineeringMetrics";
import type {
  OrganisationDeploymentHistoryResponse,
  OrganisationEngineeringMetricsResponse,
} from "@/types/organisationMetrics";
import type { UnifiedEngineeringMetricsResponse } from "@/types/unifiedEngineeringMetrics";

const BASE = "/api/v1/analytics/repositories";
const ORG_BASE = "/api/v1/analytics/organisation";
const UNIFIED_BASE = "/api/v1/analytics/unified";

export function getPrWorkflowAnalytics(
  owner: string,
  repo: string,
  from?: string,
  to?: string,
  signal?: AbortSignal,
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
    signal ? { signal } : {},
  );
}

export function getUnifiedPrWorkflowAnalytics(
  query: {
    from?: string;
    to?: string;
    organisation?: string;
    repository?: string;
  } = {},
  signal?: AbortSignal,
): Promise<UnifiedPrWorkflowAnalyticsResponse> {
  const params = new URLSearchParams();
  if (query.from) {
    params.set("from", query.from);
  }
  if (query.to) {
    params.set("to", query.to);
  }
  if (query.organisation) {
    params.set("organisation", query.organisation);
  }
  if (query.repository) {
    params.set("repository", query.repository);
  }
  const qs = params.toString();
  return apiRequest(
    `${UNIFIED_BASE}/pr-workflow${qs ? `?${qs}` : ""}`,
    signal ? { signal } : {},
  );
}

export function getDeploymentHistory(
  owner: string,
  repo: string,
  query: DeploymentHistoryQuery = {},
  signal?: AbortSignal,
): Promise<DeploymentHistoryResponse> {
  const params = new URLSearchParams();
  if (query.from) {
    params.set("from", query.from);
  }
  if (query.to) {
    params.set("to", query.to);
  }
  if (query.environment) {
    params.set("environment", query.environment);
  }
  if (query.component) {
    params.set("component", query.component);
  }
  if (query.status) {
    params.set("status", query.status);
  }
  if (query.page) {
    params.set("page", String(query.page));
  }
  if (query.per_page) {
    params.set("per_page", String(query.per_page));
  }
  const qs = params.toString();
  return apiRequest(
    `${BASE}/${owner}/${repo}/deployments${qs ? `?${qs}` : ""}`,
    signal ? { signal } : {},
  );
}

export function getEngineeringMetrics(
  owner: string,
  repo: string,
  from?: string,
  to?: string,
  signal?: AbortSignal,
): Promise<EngineeringMetricsResponse> {
  const params = new URLSearchParams();
  if (from) {
    params.set("from", from);
  }
  if (to) {
    params.set("to", to);
  }
  const qs = params.toString();
  return apiRequest(
    `${BASE}/${owner}/${repo}/engineering-metrics${qs ? `?${qs}` : ""}`,
    signal ? { signal } : {},
  );
}

export function getOrganisationEngineeringMetrics(
  from?: string,
  to?: string,
  signal?: AbortSignal,
): Promise<OrganisationEngineeringMetricsResponse> {
  const params = new URLSearchParams();
  if (from) {
    params.set("from", from);
  }
  if (to) {
    params.set("to", to);
  }
  const qs = params.toString();
  return apiRequest(
    `${ORG_BASE}/engineering-metrics${qs ? `?${qs}` : ""}`,
    signal ? { signal } : {},
  );
}

export function getUnifiedEngineeringMetrics(
  query: {
    from?: string;
    to?: string;
    organisation?: string;
    repository?: string;
  } = {},
  signal?: AbortSignal,
): Promise<UnifiedEngineeringMetricsResponse> {
  const params = new URLSearchParams();
  if (query.from) {
    params.set("from", query.from);
  }
  if (query.to) {
    params.set("to", query.to);
  }
  if (query.organisation) {
    params.set("organisation", query.organisation);
  }
  if (query.repository) {
    params.set("repository", query.repository);
  }
  const qs = params.toString();
  return apiRequest(
    `${UNIFIED_BASE}/engineering-metrics${qs ? `?${qs}` : ""}`,
    signal ? { signal } : {},
  );
}

export function getOrganisationDeploymentHistory(
  query: DeploymentHistoryQuery = {},
  signal?: AbortSignal,
): Promise<OrganisationDeploymentHistoryResponse> {
  const params = new URLSearchParams();
  if (query.from) {
    params.set("from", query.from);
  }
  if (query.to) {
    params.set("to", query.to);
  }
  if (query.environment) {
    params.set("environment", query.environment);
  }
  if (query.component) {
    params.set("component", query.component);
  }
  if (query.status) {
    params.set("status", query.status);
  }
  if (query.page) {
    params.set("page", String(query.page));
  }
  if (query.per_page) {
    params.set("per_page", String(query.per_page));
  }
  const qs = params.toString();
  return apiRequest(
    `${ORG_BASE}/deployments${qs ? `?${qs}` : ""}`,
    signal ? { signal } : {},
  );
}
