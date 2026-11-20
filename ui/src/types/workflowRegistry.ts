/** DORA Discovery — workflow discovery status contracts used by Engineering Metrics. */

/** Phase 5 catalogue-wide discovery completeness. */
export type DiscoveryStatus = "complete" | "partial" | "incomplete" | "failed";

export interface WorkflowRegistryListResponse {
  discovery_ran: boolean;
  discovery_complete: boolean;
  discovery_truncated: boolean;
  discovery_rate_limited: boolean;
  discovery_status?: DiscoveryStatus | null;
  catalogue_total?: number;
  repositories_inspected?: number;
  repositories_skipped?: number;
  repositories_failed?: number;
  workflows_discovered?: number;
  yaml_files_inspected?: number;
  skip_reasons?: string[];
  failure_reasons?: string[];
  stale_reconciliation_performed?: boolean;
  dora_uses_registry: boolean;
  warnings: string[];
}

/** Discovery summary extracted from a refresh / list response. */
export type DiscoveryRunSummary = {
  discovery_ran: boolean;
  discovery_complete: boolean;
  discovery_truncated: boolean;
  discovery_rate_limited: boolean;
  discovery_status: DiscoveryStatus | null;
  catalogue_total: number;
  repositories_inspected: number;
  repositories_skipped: number;
  repositories_failed: number;
  workflows_discovered: number;
  yaml_files_inspected: number;
  skip_reasons: string[];
  failure_reasons: string[];
  stale_reconciliation_performed: boolean;
  warnings: string[];
};

export function extractDiscoverySummary(
  response: WorkflowRegistryListResponse,
): DiscoveryRunSummary {
  return {
    discovery_ran: response.discovery_ran,
    discovery_complete: response.discovery_complete,
    discovery_truncated: response.discovery_truncated,
    discovery_rate_limited: response.discovery_rate_limited,
    discovery_status: response.discovery_status ?? null,
    catalogue_total: response.catalogue_total ?? 0,
    repositories_inspected: response.repositories_inspected ?? 0,
    repositories_skipped: response.repositories_skipped ?? 0,
    repositories_failed: response.repositories_failed ?? 0,
    workflows_discovered: response.workflows_discovered ?? 0,
    yaml_files_inspected: response.yaml_files_inspected ?? 0,
    skip_reasons: response.skip_reasons ?? [],
    failure_reasons: response.failure_reasons ?? [],
    stale_reconciliation_performed: response.stale_reconciliation_performed ?? false,
    warnings: response.warnings ?? [],
  };
}

function discoveryCountPhrase(summary: DiscoveryRunSummary): string {
  const skipped = summary.repositories_skipped;
  const failed = summary.repositories_failed;
  const inspected = summary.repositories_inspected;
  const total = summary.catalogue_total;
  const countBits: string[] = [];
  if (total > 0) {
    countBits.push(`${inspected} of ${total} repositories inspected`);
  }
  if (skipped > 0) {
    countBits.push(`${skipped} skipped`);
  }
  if (failed > 0) {
    countBits.push(`${failed} could not be inspected`);
  }
  return countBits.length > 0 ? ` (${countBits.join("; ")}).` : ".";
}

/**
 * Concise dashboard status for the latest discovery run.
 * Returns null when discovery has not been run in this session.
 */
export function formatWorkflowDiscoveryWarning(
  summary: DiscoveryRunSummary,
): string | null {
  const status = summary.discovery_status;
  if (!summary.discovery_ran || !status) {
    return null;
  }

  const counts = discoveryCountPhrase(summary);
  const exclusion =
    " Uncertain and low-confidence workflows are excluded from DORA; metrics may be incomplete.";

  if (status === "complete") {
    return `Workflow discovery completed${counts} Only high-confidence verified workflows are included in DORA.${exclusion}`;
  }
  if (status === "failed") {
    return `Workflow discovery failed.${exclusion}`;
  }
  if (status === "incomplete") {
    return `Workflow detection is incomplete — no repositories could be inspected${counts}${exclusion}`;
  }
  return `Workflow detection is uncertain or incomplete${counts}${exclusion}`;
}

export function isWorkflowDiscoveryWarningStatus(
  status: DiscoveryStatus | null | undefined,
): boolean {
  return status === "partial" || status === "incomplete" || status === "failed";
}
