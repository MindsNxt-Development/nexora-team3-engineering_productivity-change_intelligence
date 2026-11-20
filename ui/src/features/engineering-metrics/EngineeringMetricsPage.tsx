import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import {
  HistoryLoadingSkeleton,
  LoadingButtonContent,
  MetricsDashboardSkeleton,
  PageHeaderSkeleton,
  FilterBarSkeleton,
  RefreshIndicator,
} from "@/components/common/Loading";
import { StateMessage } from "@/components/common/StateMessage";
import {
  getDeploymentHistory,
  getOrganisationDeploymentHistory,
  getUnifiedEngineeringMetrics,
} from "@/services/analyticsApi";
import type { OrganisationDeploymentHistoryResponse } from "@/types/organisationMetrics";
import { ApiError, isAbortError } from "@/services/apiClient";
import {
  DASHBOARD_DEFAULT_TO,
  defaultDashboardDateRange,
  toExclusiveApiEndDate,
} from "@/lib/dashboardDateRange";
import { CodeChurnDiffExplorer } from "@/features/engineering-metrics/CodeChurnDiffExplorer";
import {
  CodeChurnCard,
  DoraKpiCard,
  FileRevisitCard,
  RepositoryMetricsTable,
  WeeklyTrendCard,
  type WeeklySeries,
} from "@/features/engineering-metrics/MetricsOverviewParts";
import {
  DATE_PRESET_OPTIONS,
  buildRepositoryRows,
  doraBandDeploymentFrequency,
  doraBandLeadTime,
  formatCalendarDate,
  formatRevisitValue,
  formatTimeAgo,
  presetDateRange,
  productionDeploymentsFromRepositories,
  repositoryRowsToCsv,
  revisitHasNoFiles,
  weeklyChurnSeries,
  weeklyDeploymentSeries,
  weeklyFailureRateSeries,
  weeklyLeadTimeSeries,
  weeklyRestoreSeries,
  type DatePreset,
} from "@/features/engineering-metrics/metricsDashboardUtils";
import { getGitHubStatus } from "@/services/githubIntegrationApi";
import { getRepositoryCatalogue } from "@/services/repositoryApi";
import { refreshDeploymentWorkflows } from "@/services/workflowRegistryApi";
import type {
  DeploymentHistoryResponse,
  NormalizedDeploymentEvent,
} from "@/types/deployments";
import type {
  CodeChurnMetric,
  EngineeringMetricsResponse,
  FileRevisitRateMetric,
} from "@/types/engineeringMetrics";
import type { CatalogueRepository, GitHubStatus } from "@/types/github";
import type {
  UnifiedEngineeringMetricsResponse,
  UnifiedRepositoryMetricResult,
} from "@/types/unifiedEngineeringMetrics";
import {
  extractDiscoverySummary,
  formatWorkflowDiscoveryWarning,
  isWorkflowDiscoveryWarningStatus,
  type DiscoveryRunSummary,
} from "@/types/workflowRegistry";

/** Show a progress hint when metrics take longer than this (request still continues). */
const METRICS_SLOW_HINT_MS = 15_000;
const HISTORY_PREVIEW_LIMIT = 8;
const HISTORY_PER_PAGE = 30;

/** @deprecated Kept for test/type compatibility; page uses catalogue filters. */
export type MetricsScope = "organisation" | "repository";

/**
 * Deployment history cannot reuse engineering-metrics.production_deployments:
 * that field is production-success-only for DF support and omits development runs,
 * failures, and history environment/component/pagination filters.
 */

function shortSha(sha: string | null | undefined): string {
  if (!sha) {
    return "—";
  }
  return sha.slice(0, 7);
}

function formatTimestamp(value: string | null | undefined): string {
  if (!value) {
    return "Unavailable";
  }
  try {
    return new Date(value).toISOString().replace("T", " ").replace(/\.\d+Z$/, " UTC");
  } catch {
    return value;
  }
}

/** Format a duration stored in hours without collapsing short values to "0.0 h". */
export function formatLeadTimeHours(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "Unavailable";
  }
  const absHours = Math.abs(value);
  if (absHours < 1) {
    const minutes = value * 60;
    return `${minutes.toFixed(Math.abs(minutes) < 10 ? 1 : 0)} m`;
  }
  if (absHours < 24) {
    return `${value.toFixed(2)} h`;
  }
  return `${(value / 24).toFixed(1)} d (${value.toFixed(1)} h)`;
}

/** Compact duration for chart axes and the repository table. */
function formatHoursCompact(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  const absHours = Math.abs(value);
  if (absHours < 1) {
    return `${Math.round(value * 60)} m`;
  }
  if (absHours < 48) {
    return `${value.toFixed(1)} h`;
  }
  return `${(value / 24).toFixed(1)} d`;
}

function EnvironmentBadge({ environment }: { environment: string }) {
  return (
    <span className={`nx-badge nx-badge-${environment}`} data-testid="environment-badge">
      {environment === "production" ? "Production" : "Development"}
    </span>
  );
}

function ComponentBadge({ component }: { component: string }) {
  return (
    <span className={`nx-badge nx-badge-${component}`} data-testid="component-badge">
      {component === "frontend" ? "Frontend" : "Backend"}
    </span>
  );
}

function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`nx-badge nx-badge-status-${status}`} data-testid="status-badge">
      {status}
    </span>
  );
}

function MetricWarnings({
  testId,
  warnings,
}: {
  testId: string;
  warnings: string[] | undefined;
}) {
  if (!warnings || warnings.length === 0) {
    return null;
  }
  return (
    <ul className="warning-list metric-card-warnings" data-testid={testId}>
      {warnings.map((warning) => (
        <li key={warning}>{warning}</li>
      ))}
    </ul>
  );
}

function DeploymentRow({
  event,
  showRepository = false,
}: {
  event: NormalizedDeploymentEvent;
  showRepository?: boolean;
}) {
  return (
    <tr data-testid="deployment-row">
      {showRepository ? (
        <td className="mono" data-testid="deployment-repository">
          {event.repository_full_name}
        </td>
      ) : null}
      <td>
        <EnvironmentBadge environment={event.environment} />
      </td>
      <td>
        <ComponentBadge component={event.component} />
      </td>
      <td>
        <StatusBadge status={event.status} />
      </td>
      <td className="mono">{event.head_branch || "—"}</td>
      <td>{formatTimestamp(event.completed_at || event.updated_at || event.created_at)}</td>
    </tr>
  );
}

function availabilityLabel(available: boolean | undefined): string {
  if (available === true) {
    return "Available";
  }
  if (available === false) {
    return "Unavailable";
  }
  return "—";
}

function uniqueWarnings(...groups: Array<string[] | undefined>): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const group of groups) {
    for (const warning of group ?? []) {
      if (!seen.has(warning)) {
        seen.add(warning);
        out.push(warning);
      }
    }
  }
  return out;
}

/** Drill-down views reachable from the Engineering Metrics dashboard. */
export type MetricsDetailView =
  | null
  | { kind: "deployment-frequency" }
  | { kind: "failure-rate" }
  | { kind: "code-churn" }
  | { kind: "file-revisit" }
  | { kind: "lead-time" }
  | { kind: "recovery" }
  | { kind: "repository"; fullName: string };

function churnValueText(churn: CodeChurnMetric | undefined, isOrganisationScope: boolean): string {
  if (churn?.available && churn.total_churn !== null && churn.total_churn !== undefined) {
    return String(churn.total_churn);
  }
  if (
    !isOrganisationScope &&
    !churn?.available &&
    churn?.total_churn !== null &&
    churn?.total_churn !== undefined
  ) {
    return String(churn.total_churn);
  }
  return "Unavailable";
}

function revisitValueText(revisit: FileRevisitRateMetric | undefined): string {
  return formatRevisitValue(revisit);
}

function ChurnFigures({ churn }: { churn: CodeChurnMetric | undefined }) {
  return (
    <>
      <p className="metrics-card-detail" data-testid="code-churn-averages">
        Avg / PR:{" "}
        {churn?.average_churn_per_pr !== null && churn?.average_churn_per_pr !== undefined
          ? churn.average_churn_per_pr.toFixed(1)
          : "—"}{" "}
        · Median / PR:{" "}
        {churn?.median_churn_per_pr !== null && churn?.median_churn_per_pr !== undefined
          ? churn.median_churn_per_pr.toFixed(1)
          : "—"}
      </p>
      <p className="metrics-card-detail" data-testid="code-churn-counts">
        Eligible PRs: {churn?.eligible_pr_count ?? 0} · Measured: {churn?.measured_pr_count ?? 0}
        {(churn?.missing_size_pr_count ?? 0) > 0
          ? ` · Missing size: ${churn?.missing_size_pr_count}`
          : ""}
      </p>
      {!churn?.available && churn?.reason ? (
        <p className="metrics-card-detail" data-testid="code-churn-reason">
          {churn.reason}
        </p>
      ) : null}
      <p className="metrics-card-detail" data-testid="code-churn-basis" hidden>
        Unit: {churn?.unit ?? "—"} · Basis: {churn?.basis ?? "—"}
      </p>
      <p className="metrics-card-detail" data-testid="code-churn-completeness" hidden>
        Sample complete: {churn?.sample_complete ? "yes" : "no"}
      </p>
      {churn?.available && !churn.sample_complete ? (
        <p className="partial-data-indicator" data-testid="code-churn-incomplete">
          Partial data
        </p>
      ) : null}
    </>
  );
}

function RevisitFigures({ revisit }: { revisit: FileRevisitRateMetric | undefined }) {
  return (
    <>
      <p className="metrics-card-detail" data-testid="file-revisit-counts">
        Touched: {revisit?.unique_files_touched ?? 0} · Revisited:{" "}
        {revisit?.unique_files_revisited ?? 0}
      </p>
      <p className="metrics-card-detail" data-testid="file-revisit-window">
        Revisit window: {revisit?.revisit_window_days ?? 30} days · Eligible PRs:{" "}
        {revisit?.eligible_pr_count ?? 0} · Lookback PRs: {revisit?.lookback_pr_count ?? 0}
      </p>
      <p className="metrics-card-detail metrics-card-disclaimer" data-testid="file-revisit-disclaimer">
        {revisit?.disclaimer || "File revisits are not automatically bug fixes or confirmed rework."}
      </p>
      {!revisit?.available && revisit?.reason ? (
        <p className="metrics-card-detail" data-testid="file-revisit-reason">
          {revisit.reason}
        </p>
      ) : null}
      <p className="metrics-card-detail" data-testid="file-revisit-basis" hidden>
        Unit: {revisit?.unit ?? "—"} · Basis: {revisit?.basis ?? "—"}
      </p>
      <p className="metrics-card-detail" data-testid="file-revisit-completeness" hidden>
        Sample complete: {revisit?.sample_complete ? "yes" : "no"}
      </p>
      {revisit?.available && !revisit.sample_complete ? (
        <p className="partial-data-indicator" data-testid="file-revisit-incomplete">
          Partial data
        </p>
      ) : null}
    </>
  );
}

function repoAvailability(row: UnifiedRepositoryMetricResult): {
  doraAvailable: boolean;
  doraLabel: string;
  churnLabel: string;
  revisitLabel: string;
} {
  const doraAvailable =
    !!row.configured &&
    row.metrics?.deployment_frequency?.available === true &&
    (row.status === "success" || row.status === "partial");
  const doraLabel = !row.configured
    ? "Not configured"
    : row.dora_unavailable_reason && !doraAvailable
      ? row.dora_unavailable_reason.toLowerCase().includes("actions")
        ? "Actions unavailable"
        : "Unavailable"
      : row.metrics == null
        ? "Unavailable"
        : availabilityLabel(doraAvailable);
  const churnLabel =
    row.metrics == null ? "Unavailable" : availabilityLabel(row.metrics.code_churn.available === true);
  const revisitLabel =
    row.metrics == null
      ? "Unavailable"
      : revisitHasNoFiles(row.metrics.file_revisit_rate)
        ? "No data"
        : availabilityLabel(row.metrics.file_revisit_rate.available === true);
  return { doraAvailable, doraLabel, churnLabel, revisitLabel };
}

function MetricsDetailShell({
  testId,
  title,
  subtitle,
  onBack,
  actions,
  children,
}: {
  testId: string;
  title: string;
  subtitle?: string;
  onBack: () => void;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="insight-panel metrics-detail" data-testid={testId}>
      <div className="metrics-detail-header">
        <button
          type="button"
          className="button secondary"
          data-testid="metrics-detail-back"
          onClick={onBack}
        >
          ← Back to dashboard
        </button>
        {actions ? <div className="metrics-detail-actions">{actions}</div> : null}
      </div>
      <div className="metrics-detail-title">
        <h2 data-testid="metrics-detail-title">{title}</h2>
        {subtitle ? <p className="muted">{subtitle}</p> : null}
      </div>
      {children}
    </section>
  );
}

function RepoMiniMetric({
  label,
  value,
  detail,
  accent,
  testId,
}: {
  label: string;
  value: string;
  detail?: string | null;
  accent: "lavender" | "blue" | "mint" | "peach" | "violet";
  testId: string;
}) {
  return (
    <article className={`insight-kpi insight-kpi-${accent} metrics-kpi`} data-testid={testId}>
      <h3>{label}</h3>
      <p className="insight-kpi-value">{value}</p>
      {detail ? <p className="metrics-card-detail">{detail}</p> : null}
    </article>
  );
}

function RepositoryDetail({
  row,
  fullName,
  onBack,
  onFilter,
}: {
  row: UnifiedRepositoryMetricResult | null;
  fullName: string;
  onBack: () => void;
  onFilter: (row: UnifiedRepositoryMetricResult) => void;
}) {
  if (!row) {
    return (
      <MetricsDetailShell
        testId="repository-detail"
        title={fullName}
        subtitle="Repository details"
        onBack={onBack}
      >
        <p className="muted" data-testid="repository-detail-missing">
          This repository is not part of the current results. Go back to the dashboard and
          refresh.
        </p>
      </MetricsDetailShell>
    );
  }

  const m = row.metrics;
  const availability = repoAvailability(row);
  const df = m?.deployment_frequency;
  const lt = m?.lead_time_for_changes;
  const fr = m?.production_deployment_failure_rate;
  const rt = m?.deployment_recovery_time;
  const churn = m?.code_churn;
  const revisit = m?.file_revisit_rate;
  const warnings = uniqueWarnings(row.warnings, m?.warnings);

  return (
    <MetricsDetailShell
      testId="repository-detail"
      title={row.full_name}
      subtitle={`Owner ${row.owner_login} · Status ${row.status}`}
      onBack={onBack}
      actions={
        <button
          type="button"
          className="button secondary"
          data-testid="repository-detail-filter"
          onClick={() => onFilter(row)}
        >
          Filter dashboard to this repository
        </button>
      }
    >
      <div className="metrics-repo-detail-status">
        <span className={`nx-badge nx-badge-status-${row.status}`} data-testid="repository-detail-status">
          {row.status}
        </span>
        <span className="muted">DORA: {availability.doraLabel}</span>
        <span className="muted">Churn: {availability.churnLabel}</span>
        <span className="muted">Revisit: {availability.revisitLabel}</span>
      </div>

      {row.error_message || row.error_code ? (
        <StateMessage
          title="Repository processing issue"
          description={row.error_message || row.error_code || ""}
          tone="error"
        />
      ) : null}

      {!m ? (
        <p className="muted" data-testid="repository-detail-no-metrics">
          No metrics were returned for this repository.
          {row.dora_unavailable_reason ? ` ${row.dora_unavailable_reason}` : ""}
        </p>
      ) : (
        <>
          {!m.configured ? (
            <p className="muted" data-testid="repository-detail-unconfigured">
              {m.configuration_message ||
                "This repository has no high-confidence verified deployment workflows."}
            </p>
          ) : null}
          <div className="metrics-dora-grid" data-testid="repository-detail-metrics">
            <RepoMiniMetric
              label="Deployment Frequency"
              accent="blue"
              testId="repo-detail-df"
              value={df?.available && df.value !== null ? String(df.value) : "Unavailable"}
              detail={
                df?.available
                  ? `Frontend ${df.by_component.frontend} · Backend ${df.by_component.backend}`
                  : df?.reason
              }
            />
            <RepoMiniMetric
              label="Lead Time for Changes"
              accent="mint"
              testId="repo-detail-lt"
              value={lt?.available ? formatLeadTimeHours(lt.median) : "Unavailable"}
              detail={lt?.available ? `Mean ${formatLeadTimeHours(lt.mean)}` : lt?.reason}
            />
            <RepoMiniMetric
              label="Deployment Failure Rate"
              accent="peach"
              testId="repo-detail-failure-rate"
              value={
                fr?.available && fr.value !== null && fr.value !== undefined
                  ? `${fr.value.toFixed(1)}%`
                  : "Unavailable"
              }
              detail={
                fr?.available
                  ? `Failed ${fr.failed_deployments} · Successful ${fr.successful_deployments}`
                  : fr?.reason
              }
            />
            <RepoMiniMetric
              label="Deployment Recovery Time"
              accent="lavender"
              testId="repo-detail-recovery"
              value={rt?.available ? formatLeadTimeHours(rt.median) : "Unavailable"}
              detail={
                rt?.available
                  ? `Matched ${rt.matched_failures} · Unmatched ${rt.unmatched_failures}`
                  : rt?.reason
              }
            />
            <RepoMiniMetric
              label="Code Churn"
              accent="violet"
              testId="repo-detail-churn"
              value={
                churn?.available && churn.total_churn !== null
                  ? String(churn.total_churn)
                  : "Unavailable"
              }
              detail={
                churn?.available
                  ? `Additions ${churn.total_additions ?? "—"} · Deletions ${churn.total_deletions ?? "—"} · PRs ${churn.measured_pr_count}/${churn.eligible_pr_count}`
                  : churn?.reason
              }
            />
            <RepoMiniMetric
              label="File Revisit Rate"
              accent="lavender"
              testId="repo-detail-revisit"
              value={revisitValueText(revisit)}
              detail={
                revisitHasNoFiles(revisit)
                  ? "No files were touched by merged PRs in this period."
                  : revisit?.available
                  ? `Touched ${revisit.unique_files_touched} · Revisited ${revisit.unique_files_revisited} · ${revisit.revisit_window_days}d window`
                  : revisit?.reason
              }
            />
          </div>
          {revisit?.disclaimer ? <p className="muted">{revisit.disclaimer}</p> : null}
        </>
      )}

      {warnings.length > 0 ? (
        <ul className="warning-list" data-testid="repository-detail-warnings">
          {warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      ) : null}
    </MetricsDetailShell>
  );
}

export function EngineeringMetricsPage() {
  const initialRange = useMemo(() => defaultDashboardDateRange(), []);
  const [connection, setConnection] = useState<GitHubStatus | null>(null);
  const [connectionLoading, setConnectionLoading] = useState(true);
  const [connectionError, setConnectionError] = useState<string | null>(null);

  const [repositories, setRepositories] = useState<CatalogueRepository[]>([]);
  const [reposLoading, setReposLoading] = useState(false);
  const [reposError, setReposError] = useState<string | null>(null);
  const [selectedOrganisation, setSelectedOrganisation] = useState("all");
  const [selectedFullName, setSelectedFullName] = useState("all");
  const [detailView, setDetailView] = useState<MetricsDetailView>(null);

  const [fromDate, setFromDate] = useState(initialRange.from);
  const [toDate, setToDate] = useState(initialRange.to);
  const [datePreset, setDatePreset] = useState<DatePreset>("custom");
  const [environment, setEnvironment] = useState<"" | "development" | "production">("");
  const [component, setComponent] = useState<"" | "frontend" | "backend">("");
  const [historyPage, setHistoryPage] = useState(1);

  const [history, setHistory] = useState<DeploymentHistoryResponse | null>(null);
  const [orgHistory, setOrgHistory] = useState<OrganisationDeploymentHistoryResponse | null>(
    null,
  );
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [historyPermissionError, setHistoryPermissionError] = useState(false);

  const [unifiedMetrics, setUnifiedMetrics] =
    useState<UnifiedEngineeringMetricsResponse | null>(null);
  const [metricsLoading, setMetricsLoading] = useState(false);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [metricsPermissionError, setMetricsPermissionError] = useState(false);
  const [metricsRateLimited, setMetricsRateLimited] = useState(false);
  const [metricsSlowHint, setMetricsSlowHint] = useState(false);
  const [workflowDiscovery, setWorkflowDiscovery] = useState<DiscoveryRunSummary | null>(
    null,
  );
  const [discoveryLoading, setDiscoveryLoading] = useState(false);
  const discoveryAbortRef = useRef<AbortController | null>(null);
  const discoveryInFlightRef = useRef(false);

  const historyAbortRef = useRef<AbortController | null>(null);
  const metricsAbortRef = useRef<AbortController | null>(null);
  const historyRequestKeyRef = useRef<string | null>(null);
  const metricsRequestKeyRef = useRef<string | null>(null);
  const historyDataKeyRef = useRef<string | null>(null);
  const metricsDataKeyRef = useRef<string | null>(null);

  const selectedRepo =
    selectedFullName !== "all"
      ? (repositories.find((repo) => repo.full_name === selectedFullName) ?? null)
      : null;
  const isSingleRepository = selectedFullName !== "all";
  const isOrganisationScope = !isSingleRepository;

  const organisations = useMemo(() => {
    const values = new Set<string>();
    for (const repo of repositories) {
      if (repo.owner_login) {
        values.add(repo.owner_login);
      }
      for (const org of repo.organisations ?? []) {
        if (org) {
          values.add(org);
        }
      }
    }
    return Array.from(values).sort((a, b) => a.localeCompare(b));
  }, [repositories]);

  const filteredRepositories = useMemo(() => {
    if (selectedOrganisation === "all") {
      return repositories;
    }
    const org = selectedOrganisation.toLowerCase();
    return repositories.filter(
      (repo) =>
        repo.owner_login.toLowerCase() === org ||
        (repo.organisations ?? []).some((item) => item.toLowerCase() === org),
    );
  }, [repositories, selectedOrganisation]);

  const historyRequestKey = isSingleRepository
    ? selectedRepo
      ? `${selectedRepo.full_name}|${fromDate}|${toDate}|${environment}|${component}|${historyPage}`
      : null
    : selectedOrganisation !== "all" &&
        connection?.organisation &&
        selectedOrganisation.toLowerCase() === connection.organisation.toLowerCase()
      ? `org|${selectedOrganisation}|${fromDate}|${toDate}|${environment}|${component}|${historyPage}`
      : null;
  const metricsRequestKey = `${selectedOrganisation}|${selectedFullName}|${fromDate}|${toDate}`;

  const loadConnection = useCallback(async () => {
    setConnectionLoading(true);
    setConnectionError(null);
    try {
      setConnection(await getGitHubStatus());
    } catch (err) {
      setConnection(null);
      setConnectionError(
        err instanceof ApiError ? err.message : "Unable to load GitHub connection status.",
      );
    } finally {
      setConnectionLoading(false);
    }
  }, []);

  const loadRepositories = useCallback(async () => {
    if (!connection?.connected) {
      setRepositories([]);
      return;
    }
    setReposLoading(true);
    setReposError(null);
    try {
      const catalogue = await getRepositoryCatalogue();
      setRepositories(catalogue.repositories);
      if (!catalogue.discovery_complete || catalogue.truncated) {
        setReposError(
          "Repository catalogue discovery is incomplete; engineering metrics may omit some repositories.",
        );
      }
      setSelectedFullName((current) => {
        if (current === "all") {
          return current;
        }
        if (catalogue.repositories.some((repo) => repo.full_name === current)) {
          return current;
        }
        return "all";
      });
    } catch (err) {
      setRepositories([]);
      setReposError(
        err instanceof ApiError
          ? err.message
          : "Unable to load the unified repository catalogue.",
      );
    } finally {
      setReposLoading(false);
    }
  }, [connection?.connected]);

  const loadHistory = useCallback(async () => {
    if (!historyRequestKey) {
      historyAbortRef.current?.abort();
      historyAbortRef.current = null;
      historyRequestKeyRef.current = null;
      setHistory(null);
      setOrgHistory(null);
      setHistoryLoading(false);
      setHistoryError(null);
      setHistoryPermissionError(false);
      return;
    }

    historyAbortRef.current?.abort();
    const controller = new AbortController();
    historyAbortRef.current = controller;
    historyRequestKeyRef.current = historyRequestKey;

    setHistoryLoading(true);
    setHistoryError(null);
    setHistoryPermissionError(false);
    if (historyDataKeyRef.current !== historyRequestKey) {
      setHistory(null);
      setOrgHistory(null);
    }

    const query = {
      from: fromDate,
      to: toExclusiveApiEndDate(toDate),
      environment: environment || undefined,
      component: component || undefined,
      page: historyPage,
      per_page: HISTORY_PER_PAGE,
    };

    try {
      if (isSingleRepository && selectedRepo) {
        const result = await getDeploymentHistory(
          selectedRepo.owner_login,
          selectedRepo.name,
          query,
          controller.signal,
        );
        if (controller.signal.aborted || historyRequestKeyRef.current !== historyRequestKey) {
          return;
        }
        setHistory(result);
        setOrgHistory(null);
        historyDataKeyRef.current = historyRequestKey;
      } else {
        const result = await getOrganisationDeploymentHistory(query, controller.signal);
        if (controller.signal.aborted || historyRequestKeyRef.current !== historyRequestKey) {
          return;
        }
        setOrgHistory(result);
        setHistory(null);
        historyDataKeyRef.current = historyRequestKey;
      }
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      if (historyRequestKeyRef.current !== historyRequestKey) {
        return;
      }
      setHistory(null);
      setOrgHistory(null);
      historyDataKeyRef.current = null;
      if (err instanceof ApiError && err.status === 403) {
        setHistoryPermissionError(true);
        setHistoryError(err.message);
      } else if (err instanceof ApiError && err.status === 429) {
        setHistoryError(err.message);
      } else {
        setHistoryError(
          err instanceof ApiError
            ? err.message
            : "Unable to load deployment history from GitHub Actions.",
        );
      }
    } finally {
      if (historyRequestKeyRef.current === historyRequestKey) {
        setHistoryLoading(false);
      }
    }
  }, [
    selectedRepo,
    historyRequestKey,
    isSingleRepository,
    fromDate,
    toDate,
    environment,
    component,
    historyPage,
  ]);

  const loadMetrics = useCallback(async () => {
    if (!metricsRequestKey || reposLoading) {
      return;
    }

    metricsAbortRef.current?.abort();
    const controller = new AbortController();
    metricsAbortRef.current = controller;
    metricsRequestKeyRef.current = metricsRequestKey;

    setMetricsLoading(true);
    setMetricsError(null);
    setMetricsPermissionError(false);
    setMetricsRateLimited(false);
    setMetricsSlowHint(false);
    if (metricsDataKeyRef.current !== metricsRequestKey) {
      setUnifiedMetrics(null);
    }

    try {
      const result = await getUnifiedEngineeringMetrics(
        {
          from: fromDate,
          to: toExclusiveApiEndDate(toDate),
          organisation:
            selectedOrganisation === "all" ? undefined : selectedOrganisation,
          repository: selectedFullName === "all" ? undefined : selectedFullName,
        },
        controller.signal,
      );
      if (controller.signal.aborted || metricsRequestKeyRef.current !== metricsRequestKey) {
        return;
      }
      setUnifiedMetrics(result);
      setMetricsRateLimited(Boolean(result.rate_limited));
      metricsDataKeyRef.current = metricsRequestKey;
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      if (metricsRequestKeyRef.current !== metricsRequestKey) {
        return;
      }
      setUnifiedMetrics(null);
      metricsDataKeyRef.current = null;
      if (err instanceof ApiError && err.status === 403) {
        setMetricsPermissionError(true);
        setMetricsError(err.message);
      } else if (err instanceof ApiError && err.status === 429) {
        setMetricsRateLimited(true);
        setMetricsError(err.message);
      } else {
        setMetricsError(
          err instanceof ApiError
            ? err.message
            : "Unable to load engineering metrics from GitHub Actions.",
        );
      }
    } finally {
      if (metricsRequestKeyRef.current === metricsRequestKey) {
        setMetricsLoading(false);
        setMetricsSlowHint(false);
      }
    }
  }, [
    metricsRequestKey,
    reposLoading,
    fromDate,
    toDate,
    selectedOrganisation,
    selectedFullName,
  ]);

  const loadWorkflowDiscovery = useCallback(async () => {
    if (!connection?.connected || reposLoading || discoveryInFlightRef.current) {
      return;
    }

    discoveryInFlightRef.current = true;
    setDiscoveryLoading(true);
    const controller = new AbortController();
    discoveryAbortRef.current = controller;

    try {
      const result = await refreshDeploymentWorkflows({
        organisation:
          selectedOrganisation === "all" ? undefined : selectedOrganisation,
        repository: selectedFullName === "all" ? undefined : selectedFullName,
        signal: controller.signal,
      });
      if (controller.signal.aborted) {
        return;
      }
      setWorkflowDiscovery(extractDiscoverySummary(result));
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      setWorkflowDiscovery({
        discovery_ran: true,
        discovery_complete: false,
        discovery_truncated: true,
        discovery_rate_limited: false,
        discovery_status: "failed",
        catalogue_total: 0,
        repositories_inspected: 0,
        repositories_skipped: 0,
        repositories_failed: 0,
        workflows_discovered: 0,
        yaml_files_inspected: 0,
        skip_reasons: [],
        failure_reasons: [
          err instanceof ApiError ? err.message : "Workflow discovery request failed.",
        ],
        stale_reconciliation_performed: false,
        warnings: [],
      });
    } finally {
      if (discoveryAbortRef.current === controller) {
        discoveryInFlightRef.current = false;
        setDiscoveryLoading(false);
      }
    }
  }, [
    connection?.connected,
    reposLoading,
    selectedOrganisation,
    selectedFullName,
  ]);

  const clearActiveResults = useCallback(() => {
    historyAbortRef.current?.abort();
    metricsAbortRef.current?.abort();
    historyDataKeyRef.current = null;
    metricsDataKeyRef.current = null;
    setHistory(null);
    setOrgHistory(null);
    setUnifiedMetrics(null);
    setHistoryError(null);
    setMetricsError(null);
    setHistoryPermissionError(false);
    setMetricsPermissionError(false);
    setMetricsRateLimited(false);
    setHistoryLoading(false);
    setMetricsLoading(false);
    setMetricsSlowHint(false);
  }, []);

  const switchToRepository = useCallback(
    (fullName: string, ownerLogin: string, name: string) => {
      setRepositories((prev) => {
        if (prev.some((repo) => repo.full_name === fullName)) {
          return prev;
        }
        const seed: CatalogueRepository = {
          id: -Math.abs(fullName.length),
          name,
          full_name: fullName,
          owner_login: ownerLogin,
          description: null,
          html_url: null,
          private: false,
          visibility: null,
          default_branch: null,
          language: null,
          created_at: null,
          updated_at: null,
          pushed_at: null,
          archived: false,
          disabled: false,
          fork: false,
          stargazers_count: null,
          forks_count: null,
          accessible_via: [],
          organisations: [ownerLogin],
        };
        return [...prev, seed];
      });
      clearActiveResults();
      setEnvironment("");
      setComponent("");
      setSelectedOrganisation(ownerLogin);
      setSelectedFullName(fullName);
      setHistoryPage(1);
    },
    [clearActiveResults],
  );

  useEffect(() => {
    void loadConnection();
  }, [loadConnection]);

  useEffect(() => {
    void loadRepositories();
  }, [loadRepositories]);

  useEffect(() => {
    void loadHistory();
    return () => {
      historyAbortRef.current?.abort();
    };
  }, [loadHistory]);

  useEffect(() => {
    if (!connection?.connected || reposLoading) {
      return;
    }
    void loadMetrics();
    return () => {
      metricsAbortRef.current?.abort();
    };
  }, [connection?.connected, reposLoading, loadMetrics]);

  useEffect(() => {
    if (!metricsLoading) {
      setMetricsSlowHint(false);
      return;
    }
    const timer = window.setTimeout(() => {
      setMetricsSlowHint(true);
    }, METRICS_SLOW_HINT_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [metricsLoading]);

  const activeHistoryItems = (isOrganisationScope ? orgHistory : history)?.items;

  const weeklySeries = useMemo(() => {
    const lt = unifiedMetrics?.lead_time_for_changes;
    const rt = unifiedMetrics?.deployment_recovery_time;
    const churn = unifiedMetrics?.code_churn;
    const historyEvents = activeHistoryItems ?? [];
    // Real samples only: repository production deployments merged with any loaded history
    // (deduplicated by deployment id inside weeklyDeploymentSeries).
    const deploymentEvents = [
      ...productionDeploymentsFromRepositories(unifiedMetrics?.repositories ?? []),
      ...historyEvents,
    ];
    return {
      deployments: weeklyDeploymentSeries(deploymentEvents),
      leadTime: weeklyLeadTimeSeries(lt?.supporting_commits ?? []),
      failureRate: weeklyFailureRateSeries(historyEvents),
      restore: weeklyRestoreSeries(rt?.matches ?? []),
      churn: weeklyChurnSeries(churn?.pull_requests ?? []),
    };
  }, [unifiedMetrics, activeHistoryItems]);

  const applyDatePreset = useCallback(
    (preset: DatePreset) => {
      setDatePreset(preset);
      if (preset === "custom") {
        return;
      }
      const range =
        presetDateRange(preset, toDate || DASHBOARD_DEFAULT_TO) ??
        presetDateRange(preset, DASHBOARD_DEFAULT_TO);
      if (range) {
        setHistoryPage(1);
        setFromDate(range.from);
        setToDate(range.to);
      }
    },
    [toDate],
  );

  const refreshAll = useCallback(() => {
    void loadHistory();
    void loadMetrics();
  }, [loadHistory, loadMetrics]);

  if (connectionLoading) {
    return (
      <section className="metrics-page" data-testid="engineering-metrics-connecting">
        <PageHeaderSkeleton titleWidth="16rem" leadWidth="30rem" />
        <FilterBarSkeleton fields={4} />
        <MetricsDashboardSkeleton orgMode />
      </section>
    );
  }

  if (connectionError) {
    return (
      <section className="panel">
        <StateMessage title="Engineering Intelligence" description={connectionError} tone="error" />
        <div className="actions" style={{ marginTop: "1rem" }}>
          <button type="button" className="button primary" onClick={() => void loadConnection()}>
            Retry
          </button>
        </div>
      </section>
    );
  }

  if (!connection?.connected) {
    return (
      <section className="panel">
        <h1>Engineering Intelligence</h1>
        <p className="muted">
          Connect an organisation on the <Link to="/">Connection</Link> page first.
        </p>
      </section>
    );
  }

  const activeMetricsLoaded = !!unifiedMetrics;
  const singleRepoMetrics: EngineeringMetricsResponse | null =
    isSingleRepository && (unifiedMetrics?.repositories?.length ?? 0) === 1
      ? (unifiedMetrics?.repositories?.[0]?.metrics ?? null)
      : null;
  const metrics = singleRepoMetrics;
  const df = unifiedMetrics?.deployment_frequency;
  const lt = unifiedMetrics?.lead_time_for_changes;
  const fr = unifiedMetrics?.production_deployment_failure_rate ?? null;
  const rt = unifiedMetrics?.deployment_recovery_time ?? null;
  const churn = unifiedMetrics?.code_churn;
  const revisit = unifiedMetrics?.file_revisit_rate;

  const sampleComplete = !!unifiedMetrics?.sample_complete;

  const activeHistory = isOrganisationScope ? orgHistory : history;
  const historyItems = activeHistory?.items ?? [];
  const historyPreview = historyItems.slice(0, HISTORY_PREVIEW_LIMIT);
  const historyHasMore = historyItems.length > HISTORY_PREVIEW_LIMIT;
  const historyHasNext = activeHistory?.has_next ?? false;
  const historyTotalMatched = activeHistory?.total_matched ?? historyItems.length;
  const refreshing = historyLoading || metricsLoading;
  const canRefresh = !reposLoading;
  const workflowDiscoveryStatus = workflowDiscovery
    ? formatWorkflowDiscoveryWarning(workflowDiscovery)
    : null;
  const workflowDiscoveryIsWarning = isWorkflowDiscoveryWarningStatus(
    workflowDiscovery?.discovery_status,
  );

  const closeDetail = () => setDetailView(null);

  const syncedLabel = formatTimeAgo(unifiedMetrics?.as_of);

  const trendSeries: WeeklySeries[] = [
    {
      id: "deployments",
      label: "Deployments",
      kind: "bar",
      points: weeklySeries.deployments,
      format: (value) => String(Math.round(value)),
    },
    {
      id: "lead-time",
      label: "Lead time",
      kind: "line",
      points: weeklySeries.leadTime,
      format: formatHoursCompact,
    },
    {
      id: "failure-rate",
      label: "Failure rate",
      kind: "line",
      points: weeklySeries.failureRate,
      format: (value) => `${Math.round(value)}%`,
    },
    {
      id: "restore",
      label: "Time to restore",
      kind: "line",
      points: weeklySeries.restore,
      format: formatHoursCompact,
    },
  ];

  const unifiedScope = unifiedMetrics?.scope;
  const orgRepoRows: UnifiedRepositoryMetricResult[] = unifiedMetrics?.repositories ?? [];
  const repositoryRows = buildRepositoryRows(orgRepoRows, formatHoursCompact);

  const openRepositoryFromRow = (row: { fullName: string; ownerLogin: string; name: string }) => {
    const match = orgRepoRows.find((item) => item.full_name === row.fullName);
    if (match?.metrics) {
      setDetailView({ kind: "repository", fullName: row.fullName });
      return;
    }
    switchToRepository(row.fullName, row.ownerLogin, row.name);
  };

  const exportRepositoryCsv = () => {
    if (repositoryRows.length === 0) {
      return;
    }
    const blob = new Blob([repositoryRowsToCsv(repositoryRows)], {
      type: "text/csv;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `repository-metrics-${fromDate}_${toDate}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  const doraCoverageCount = unifiedScope?.deployment_configured_count ?? 0;
  const noEligibleRepositories =
    !!unifiedMetrics && (unifiedScope?.selected_repository_count ?? 0) === 0;
  const noDoraConfiguredRepositories =
    !!unifiedMetrics &&
    (unifiedScope?.selected_repository_count ?? 0) > 0 &&
    doraCoverageCount === 0;
  const showOperationalEmptyState = noEligibleRepositories || noDoraConfiguredRepositories;

  const historyPanel = (
    <section className="metrics-history-compact" data-testid="deployment-history-panel">
      <div className="metrics-section-heading">
        <h3>Deployment History</h3>
        <p className="muted">
          Recent workflow runs. Only successful production runs contribute to DORA.
        </p>
      </div>

      {historyLoading && !activeHistory ? (
        <HistoryLoadingSkeleton columns={isOrganisationScope ? 6 : 5} />
      ) : null}

      {activeHistory?.warnings && activeHistory.warnings.length > 0 ? (
        <ul className="warning-list" data-testid="history-warnings" hidden>
          {activeHistory.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      ) : null}

      {!historyLoading &&
      ((isOrganisationScope && orgHistory && orgHistory.items.length === 0) ||
        (!isOrganisationScope && history?.configured && history.items.length === 0)) ? (
        <div data-testid="deployments-empty">
          <StateMessage
            title="No deployment records"
            description={
              isOrganisationScope
                ? "No GitHub Actions deployment workflow runs were found for configured organisation repositories and this filter range."
                : "No GitHub Actions deployment workflow runs were found for this repository and filter range."
            }
          />
        </div>
      ) : null}

      {!historyLoading && !activeHistory && !historyError && !historyRequestKey ? (
        <p className="muted" data-testid="deployments-not-loaded">
          Select a repository or the primary organisation to load deployment history.
        </p>
      ) : null}

      {historyItems.length > 0 ? (
        <>
          <div className="table-wrap">
            <table className="analytics-table" data-testid="deployments-table">
              <thead>
                <tr>
                  {isOrganisationScope ? <th>Repository</th> : null}
                  <th>Environment</th>
                  <th>Component</th>
                  <th>Status</th>
                  <th>Branch</th>
                  <th>Completed</th>
                </tr>
              </thead>
              <tbody>
                {historyPreview.map((event) => (
                  <DeploymentRow
                    key={event.deployment_id}
                    event={event}
                    showRepository={isOrganisationScope}
                  />
                ))}
              </tbody>
            </table>
          </div>
          <div className="metrics-history-pagination" data-testid="history-pagination">
            <p className="muted">
              Page {activeHistory?.page ?? historyPage} · Showing {historyItems.length} of{" "}
              {historyTotalMatched} matched
            </p>
            <div className="actions">
              <button
                type="button"
                className="button secondary"
                disabled={historyLoading || historyPage <= 1}
                onClick={() => setHistoryPage((page) => Math.max(1, page - 1))}
              >
                Previous
              </button>
              <button
                type="button"
                className="button secondary"
                disabled={historyLoading || !historyHasNext}
                onClick={() => setHistoryPage((page) => page + 1)}
              >
                Next
              </button>
            </div>
          </div>
          {historyHasMore ? (
            <details className="metrics-drilldown">
              <summary>
                <span>View full page</span>
                <span className="muted">{historyItems.length} runs</span>
              </summary>
              <div className="table-wrap">
                <table className="analytics-table">
                  <thead>
                    <tr>
                      {isOrganisationScope ? <th>Repository</th> : null}
                      <th>Environment</th>
                      <th>Component</th>
                      <th>Status</th>
                      <th>Branch</th>
                      <th>Commit</th>
                      <th>Completed</th>
                      <th>Workflow</th>
                    </tr>
                  </thead>
                  <tbody>
                    {historyItems.map((event) => (
                      <tr key={`full-${event.deployment_id}`}>
                        {isOrganisationScope ? (
                          <td className="mono">{event.repository_full_name}</td>
                        ) : null}
                        <td>
                          <EnvironmentBadge environment={event.environment} />
                        </td>
                        <td>
                          <ComponentBadge component={event.component} />
                        </td>
                        <td>
                          <StatusBadge status={event.status} />
                        </td>
                        <td className="mono">{event.head_branch || "—"}</td>
                        <td className="mono" title={event.head_sha || undefined}>
                          {shortSha(event.head_sha)}
                        </td>
                        <td>
                          {formatTimestamp(
                            event.completed_at || event.updated_at || event.created_at,
                          )}
                        </td>
                        <td>
                          {event.html_url ? (
                            <a href={event.html_url} target="_blank" rel="noreferrer">
                              Workflow run
                            </a>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          ) : null}
        </>
      ) : null}
    </section>
  );

  return (
    <section className="metrics-page" data-testid="engineering-metrics-page">
      <header className="eo-header" data-testid="metrics-header">
        <div className="eo-header-main">
          <div className="eo-header-icon" aria-hidden="true">
            <IconMetricsHeader />
          </div>
          <div className="eo-header-copy">
            <h1>Engineering Intelligence</h1>
            <p className="eo-header-lead">
              Track engineering performance, deployment reliability, and code health across
              repositories.
            </p>
            {syncedLabel ? (
              <p className="eo-synced" data-testid="metrics-synced">
                Synced {syncedLabel}
              </p>
            ) : null}
          </div>
        </div>
        <div className="eo-header-actions">
          <button
            type="button"
            className="button secondary eo-btn-outline"
            data-testid="refresh-workflow-discovery"
            disabled={discoveryLoading || !canRefresh}
            onClick={() => void loadWorkflowDiscovery()}
          >
            <LoadingButtonContent loading={discoveryLoading} loadingLabel="Discovering">
              Re-discover workflows
            </LoadingButtonContent>
          </button>
          <button
            type="button"
            className="button primary eo-btn-primary"
            data-testid="refresh-metrics"
            disabled={refreshing || !canRefresh}
            onClick={refreshAll}
          >
            <LoadingButtonContent loading={refreshing} loadingLabel="Refreshing">
              Refresh data
            </LoadingButtonContent>
          </button>
        </div>
      </header>

      <div className="eo-card eo-filters" data-testid="metrics-scope-selector">
        <div className="eo-filters-row">
          <label className="field eo-field" data-testid="organisation-context">
            <span>Organisation</span>
            <select
              value={selectedOrganisation}
              disabled={reposLoading || repositories.length === 0}
              onChange={(event) => {
                setHistoryPage(1);
                setSelectedOrganisation(event.target.value);
                setSelectedFullName("all");
                clearActiveResults();
              }}
              data-testid="metrics-org-select"
            >
              <option value="all">All Organisations</option>
              {organisations.map((org) => (
                <option key={org} value={org}>
                  {org}
                </option>
              ))}
            </select>
          </label>
          <label className="field eo-field" data-testid="repository-selector">
            <span>Repository</span>
            <select
              value={selectedFullName}
              disabled={reposLoading || filteredRepositories.length === 0}
              onChange={(event) => {
                setHistoryPage(1);
                clearActiveResults();
                setSelectedFullName(event.target.value);
              }}
              data-testid="metrics-repo-select"
            >
              <option value="all">All Repositories</option>
              {filteredRepositories.map((repo) => (
                <option key={repo.full_name} value={repo.full_name}>
                  {repo.full_name}
                </option>
              ))}
            </select>
          </label>
          <div className="eo-field eo-period">
            <span className="eo-field-label">Period</span>
            <div className="eo-toggle-group" role="group" aria-label="Date range preset">
              {DATE_PRESET_OPTIONS.map((option) => (
                <button
                  key={option.id}
                  type="button"
                  className={`eo-toggle ${datePreset === option.id ? "active" : ""}`}
                  aria-pressed={datePreset === option.id}
                  data-testid={`date-preset-${option.id}`}
                  onClick={() => applyDatePreset(option.id)}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>
          <p className="eo-date-range" data-testid="date-range-display">
            {formatCalendarDate(fromDate)} – {formatCalendarDate(toDate)}
            <span className="eo-date-range-tz"> UTC</span>
          </p>
        </div>
        {datePreset === "custom" ? (
          <div className="eo-filters-row eo-custom-dates" data-testid="custom-date-inputs">
            <label className="field eo-field">
              <span>From (UTC, inclusive)</span>
              <input
                type="date"
                value={fromDate}
                onChange={(e) => {
                  setHistoryPage(1);
                  setFromDate(e.target.value);
                }}
              />
            </label>
            <label className="field eo-field">
              <span>To (UTC, inclusive)</span>
              <input
                type="date"
                value={toDate}
                onChange={(e) => {
                  setHistoryPage(1);
                  setToDate(e.target.value);
                }}
              />
            </label>
          </div>
        ) : null}
        <details className="metrics-advanced-filters eo-advanced" data-testid="metrics-advanced-filters">
          <summary>Advanced Filters</summary>
          <div className="metrics-advanced-filters-body">
            <label className="field eo-field">
              <span>History environment</span>
              <select
                value={environment}
                onChange={(e) => {
                  setHistoryPage(1);
                  setEnvironment(e.target.value as "" | "development" | "production");
                }}
              >
                <option value="">All</option>
                <option value="development">Development</option>
                <option value="production">Production</option>
              </select>
            </label>
            <label className="field eo-field">
              <span>History component</span>
              <select
                value={component}
                onChange={(e) => {
                  setHistoryPage(1);
                  setComponent(e.target.value as "" | "frontend" | "backend");
                }}
              >
                <option value="">All</option>
                <option value="frontend">Frontend</option>
                <option value="backend">Backend</option>
              </select>
            </label>
          </div>
        </details>
      </div>

      {reposError ? (
        <StateMessage title="Code Repositories" description={reposError} tone="error" />
      ) : null}

      <div className="metrics-toolbar-status">
        <RefreshIndicator
          active={Boolean(refreshing && (activeMetricsLoaded || activeHistory))}
          label="Refreshing"
        />
        {metricsLoading && metricsSlowHint ? (
          <p className="muted" data-testid="metrics-slow-hint" style={{ margin: 0 }}>
            Still working — live GitHub enrichment can take a minute. Existing results stay visible
            when refreshing.
          </p>
        ) : null}
      </div>

      <p className="visually-hidden" data-testid="load-status">
        Scope:{" "}
        {isOrganisationScope
          ? selectedOrganisation === "all"
            ? "All Organisations"
            : selectedOrganisation
          : selectedFullName}{" "}
        · Deployment history:{" "}
        {historyLoading
          ? "Loading…"
          : activeHistory
            ? "Loaded"
            : historyError
              ? "Error"
              : historyRequestKey
                ? "Idle"
                : "Select a repository or primary organisation"}{" "}
        · Engineering metrics:{" "}
        {metricsLoading
          ? "Calculating deployment and code metrics…"
          : activeMetricsLoaded
            ? "Loaded"
            : metricsError
              ? "Error"
              : "Idle"}
      </p>

      {discoveryLoading ? (
        <p className="muted" data-testid="workflow-discovery-loading" role="status">
          Refreshing workflow discovery…
        </p>
      ) : null}

      {workflowDiscoveryStatus ? (
        <p
          className={
            workflowDiscoveryIsWarning ? "partial-data-indicator" : "muted"
          }
          data-testid={
            workflowDiscoveryIsWarning
              ? "workflow-discovery-warning"
              : "workflow-discovery-complete"
          }
          role="status"
        >
          {workflowDiscoveryStatus}
        </p>
      ) : null}

      {historyLoading && !activeHistory && !activeMetricsLoaded ? (
        <HistoryLoadingSkeleton columns={isOrganisationScope ? 6 : 5} />
      ) : null}

      {historyPermissionError ? (
        <div data-testid="history-permission-error">
          <StateMessage
            title="Actions permission required"
            description={
              historyError ||
              "The connected GitHub PAT needs repository-level Actions: Read to retrieve deployment workflow runs."
            }
            tone="error"
          />
          <div className="actions" style={{ marginTop: "0.75rem" }}>
            <button type="button" className="button primary" onClick={() => void loadHistory()}>
              Retry history
            </button>
          </div>
        </div>
      ) : null}

      {!historyPermissionError && historyError ? (
        <div className="actions" style={{ marginTop: "1rem" }} data-testid="history-error">
          <StateMessage title="Unable to load deployment history" description={historyError} tone="error" />
          <button type="button" className="button primary" onClick={() => void loadHistory()}>
            Retry history
          </button>
        </div>
      ) : null}

      {metricsLoading && !activeMetricsLoaded ? (
        <MetricsDashboardSkeleton
          orgMode={isOrganisationScope}
          includeHistorySlot={!activeHistory && !historyLoading}
        />
      ) : null}

      {metricsPermissionError ? (
        <div data-testid="actions-permission-error">
          <StateMessage
            title="Actions permission required"
            description={
              metricsError ||
              "The connected GitHub PAT needs repository-level Actions: Read to retrieve deployment workflow runs."
            }
            tone="error"
          />
          <div className="actions" style={{ marginTop: "0.75rem" }}>
            <button type="button" className="button primary" onClick={() => void loadMetrics()}>
              Retry metrics
            </button>
          </div>
        </div>
      ) : null}

      {!metricsPermissionError && metricsRateLimited && metricsError ? (
        <div className="actions" style={{ marginTop: "1rem" }} data-testid="metrics-rate-limit">
          <StateMessage title="GitHub rate limit" description={metricsError} tone="error" />
          <button type="button" className="button primary" onClick={() => void loadMetrics()}>
            Retry metrics
          </button>
        </div>
      ) : null}

      {!metricsPermissionError && !metricsRateLimited && metricsError ? (
        <div className="actions" style={{ marginTop: "1rem" }} data-testid="metrics-error">
          <StateMessage title="Unable to load metrics" description={metricsError} tone="error" />
          <button type="button" className="button primary" onClick={() => void loadMetrics()}>
            Retry metrics
          </button>
        </div>
      ) : null}

      {activeMetricsLoaded ? (
        <>
          <p className="muted" data-testid="event-source-note" hidden>
            Event source: GitHub Actions · Reporting range: {fromDate} → {toDate} (UTC) · Sample
            complete: {sampleComplete ? "yes" : "no / partial"}
          </p>
          <p className="visually-hidden" data-testid="proxy-disclaimer">
            Failure rate and recovery time are operational GitHub Actions proxies — not
            incident-based DORA Change Failure Rate or MTTR.
          </p>

          {detailView && detailView.kind === "code-churn" ? (
            <MetricsDetailShell
              testId="code-churn-detail"
              title="Code Churn"
              subtitle="Merged PR additions + deletions in the reporting period. Click Additions or Deletions to inspect contributing PRs and diffs."
              onBack={closeDetail}
            >
              <div className="metrics-detail-figures">
                <p className="insight-kpi-value" data-testid="code-churn-value">
                  {churnValueText(churn, isOrganisationScope)}
                </p>
                <CodeChurnDiffExplorer
                  churn={churn}
                  fallbackRepo={
                    selectedRepo
                      ? { owner: selectedRepo.owner_login, repo: selectedRepo.name }
                      : null
                  }
                />
                <ChurnFigures churn={churn} />
              </div>
              <MetricWarnings testId="code-churn-warnings" warnings={churn?.warnings} />
              {churn?.available &&
              churn.total_churn === 0 &&
              churn.sample_complete &&
              (churn.eligible_pr_count ?? 0) === 0 ? (
                <p className="muted" data-testid="code-churn-empty">
                  No eligible merged PRs in the reporting period (complete sample).
                </p>
              ) : null}
              {churn && churn.pull_requests.length > 0 ? (
                <div className="table-wrap">
                  <table className="analytics-table" data-testid="code-churn-pr-table">
                    <thead>
                      <tr>
                        <th>PR</th>
                        <th>Author</th>
                        <th>Merged</th>
                        <th>Additions</th>
                        <th>Deletions</th>
                        <th>Churn</th>
                        <th>Size</th>
                      </tr>
                    </thead>
                    <tbody>
                      {churn.pull_requests.map((pr) => (
                        <tr key={pr.number} data-testid="code-churn-pr-row">
                          <td className="mono">
                            {pr.html_url ? (
                              <a href={pr.html_url} target="_blank" rel="noreferrer">
                                #{pr.number}
                              </a>
                            ) : (
                              `#${pr.number}`
                            )}
                          </td>
                          <td>{pr.user_login || "—"}</td>
                          <td>{formatTimestamp(pr.merged_at)}</td>
                          <td>{pr.size_available ? (pr.additions ?? "—") : "—"}</td>
                          <td>{pr.size_available ? (pr.deletions ?? "—") : "—"}</td>
                          <td>{pr.size_available ? (pr.churn ?? "—") : "—"}</td>
                          <td>{pr.size_available ? "ok" : "missing"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="muted" data-testid="code-churn-pr-empty">
                  No pull request samples are available for this period.
                </p>
              )}
            </MetricsDetailShell>
          ) : null}

          {detailView && detailView.kind === "file-revisit" ? (
            <MetricsDetailShell
              testId="file-revisit-detail"
              title="File Revisit Rate"
              subtitle={`Unique paths modified again in a later merged PR within ${
                revisit?.revisit_window_days ?? 30
              } days — not a bug rate or definitive rework percentage.`}
              onBack={closeDetail}
            >
              <div className="metrics-detail-figures">
                <p className="insight-kpi-value" data-testid="file-revisit-value">
                  {revisitValueText(revisit)}
                </p>
                <RevisitFigures revisit={revisit} />
              </div>
              <MetricWarnings testId="file-revisit-warnings" warnings={revisit?.warnings} />
              {revisit && revisit.files.length > 0 ? (
                <div className="table-wrap">
                  <table className="analytics-table" data-testid="file-revisit-table">
                    <thead>
                      <tr>
                        <th>Path</th>
                        <th>Revisited</th>
                        <th>Touches</th>
                        <th>PRs</th>
                        <th>Days between</th>
                        <th>Aliases</th>
                      </tr>
                    </thead>
                    <tbody>
                      {revisit.files.slice(0, 30).map((file) => (
                        <tr key={file.canonical_path} data-testid="file-revisit-row">
                          <td className="mono">{file.path}</td>
                          <td>{file.revisited ? "yes" : "no"}</td>
                          <td>{file.touch_count}</td>
                          <td className="mono">
                            {file.pr_numbers.length
                              ? file.pr_numbers.map((n) => `#${n}`).join(", ")
                              : "—"}
                          </td>
                          <td>
                            {file.days_between !== null && file.days_between !== undefined
                              ? file.days_between.toFixed(1)
                              : "—"}
                          </td>
                          <td className="mono">
                            {file.rename_aliases.length ? file.rename_aliases.join(", ") : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {revisit.files.length > 30 ? (
                    <p className="muted">Showing 30 of {revisit.files.length} sampled files.</p>
                  ) : null}
                </div>
              ) : (
                <p className="muted" data-testid="file-revisit-empty">
                  No file samples are available for this period.
                </p>
              )}
            </MetricsDetailShell>
          ) : null}

          {detailView && detailView.kind === "lead-time" ? (
            <MetricsDetailShell
              testId="lead-time-detail"
              title="Lead Time for Changes"
              subtitle="Commit-to-production-deployment duration for verified production deployments."
              onBack={closeDetail}
            >
              <div className="metrics-detail-figures">
                <p className="insight-kpi-value" data-testid="lt-detail-median">
                  {lt?.available ? formatLeadTimeHours(lt.median) : "Unavailable"}
                </p>
                <p className="metrics-card-detail" data-testid="lt-mean">
                  Mean: {lt?.available ? formatLeadTimeHours(lt.mean) : "Unavailable"} · Sample:{" "}
                  {lt?.sample_count ?? 0} commits
                </p>
                <p className="metrics-card-detail" data-testid="lt-basis" hidden>
                  Unit: {lt?.unit ?? "—"} · Basis: {lt?.basis ?? "—"}
                </p>
                <p className="metrics-card-detail" data-testid="lt-completeness" hidden>
                  Sample complete: {lt?.sample_complete ? "yes" : "no"}
                </p>
                <p className="metrics-card-detail" data-testid="lt-detail-baseline">
                  Deployments evaluated: {lt?.deployments_evaluated ?? 0} · With baseline:{" "}
                  {lt?.deployments_with_baseline ?? 0} · Without baseline:{" "}
                  {lt?.deployments_without_baseline ?? 0}
                </p>
                {!lt?.available && lt?.reason ? (
                  <p className="metrics-card-detail" data-testid="lt-detail-reason">
                    {lt.reason}
                  </p>
                ) : null}
                {lt?.available && !lt.sample_complete ? (
                  <p className="partial-data-indicator" data-testid="lt-detail-incomplete">
                    Partial data
                  </p>
                ) : null}
              </div>
              <MetricWarnings testId="lt-warnings" warnings={lt?.warnings} />
              {lt && lt.supporting_commits.length > 0 ? (
                <div className="table-wrap">
                  <table className="analytics-table" data-testid="lt-commits-table">
                    <thead>
                      <tr>
                        <th>SHA</th>
                        <th>Lead time</th>
                        <th>Committed</th>
                        <th>Merge</th>
                        <th>PRs</th>
                        <th>Message</th>
                      </tr>
                    </thead>
                    <tbody>
                      {lt.supporting_commits.slice(0, 20).map((commit) => (
                        <tr key={`${commit.deployment_id}-${commit.sha}`}>
                          <td className="mono">{commit.short_sha}</td>
                          <td>
                            {commit.excluded
                              ? commit.exclusion_reason || "Excluded"
                              : formatLeadTimeHours(commit.lead_time_hours)}
                          </td>
                          <td>{formatTimestamp(commit.committed_at)}</td>
                          <td>{commit.is_merge_commit ? "yes" : "no"}</td>
                          <td>
                            {commit.associated_pr_numbers.length
                              ? commit.associated_pr_numbers.map((n) => `#${n}`).join(", ")
                              : "—"}
                          </td>
                          <td>{commit.message || "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {lt.supporting_commits.length > 20 ? (
                    <p className="muted">
                      Showing 20 of {lt.supporting_commits.length} supporting commits.
                    </p>
                  ) : null}
                </div>
              ) : (
                <p className="muted" data-testid="lt-commits-empty">
                  No supporting commit samples are available for this period.
                </p>
              )}
            </MetricsDetailShell>
          ) : null}

          {detailView && detailView.kind === "recovery" ? (
            <MetricsDetailShell
              testId="recovery-detail"
              title="Deployment Recovery Time"
              subtitle={
                rt?.dora_disclaimer ||
                "Operational GitHub Actions proxy — not incident-based DORA MTTR."
              }
              onBack={closeDetail}
            >
              <div className="metrics-detail-figures">
                <p className="insight-kpi-value" data-testid="recovery-detail-median">
                  {rt?.available ? formatLeadTimeHours(rt.median) : "Unavailable"}
                </p>
                <p className="metrics-card-detail" data-testid="recovery-mean">
                  Mean: {rt?.available ? formatLeadTimeHours(rt.mean) : "Unavailable"} · Matched:{" "}
                  {rt?.matched_failures ?? 0} · Unmatched: {rt?.unmatched_failures ?? 0}
                </p>
                {!rt?.available && rt?.reason ? (
                  <p className="metrics-card-detail" data-testid="recovery-reason">
                    {rt.reason}
                  </p>
                ) : null}
                <p className="metrics-card-detail" data-testid="recovery-basis" hidden>
                  Unit: {rt?.unit ?? "—"} · Basis: {rt?.basis ?? "—"}
                </p>
                <p className="metrics-card-detail" data-testid="recovery-completeness" hidden>
                  Sample complete: {rt?.sample_complete ? "yes" : "no"}
                </p>
                {rt?.available && !rt.sample_complete ? (
                  <p className="partial-data-indicator" data-testid="recovery-detail-incomplete">
                    Partial data
                  </p>
                ) : null}
              </div>
              <MetricWarnings testId="recovery-warnings" warnings={rt?.warnings} />
              {rt && rt.matches.length > 0 ? (
                <div className="table-wrap">
                  <table className="analytics-table" data-testid="recovery-matches-table">
                    <thead>
                      <tr>
                        <th>Component</th>
                        <th>Failure</th>
                        <th>Recovery</th>
                        <th>Hours</th>
                        <th>Status</th>
                        <th>Timestamp source</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rt.matches.map((match) => (
                        <tr
                          key={match.failure_deployment_id}
                          data-testid={
                            match.matched ? "recovery-match-row" : "unmatched-failure-row"
                          }
                        >
                          <td>
                            <ComponentBadge component={match.component} />
                          </td>
                          <td className="mono">{match.failure_deployment_id.split("/").pop()}</td>
                          <td className="mono">
                            {match.recovery_deployment_id
                              ? match.recovery_deployment_id.split("/").pop()
                              : "—"}
                          </td>
                          <td>
                            {match.matched
                              ? formatLeadTimeHours(match.recovery_hours)
                              : "Unmatched"}
                          </td>
                          <td>
                            {match.matched
                              ? match.shared_recovery_success
                                ? "Matched (shared success)"
                                : "Matched"
                              : match.unmatched_reason || "Unmatched"}
                          </td>
                          <td className="mono">
                            {match.failure_timestamp_source}
                            {match.recovery_timestamp_source
                              ? ` → ${match.recovery_timestamp_source}`
                              : ""}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="muted" data-testid="recovery-matches-empty">
                  No failure → recovery records were found for this period.
                </p>
              )}
            </MetricsDetailShell>
          ) : null}

          {detailView && detailView.kind === "repository" ? (
            <RepositoryDetail
              row={orgRepoRows.find((item) => item.full_name === detailView.fullName) ?? null}
              fullName={detailView.fullName}
              onBack={closeDetail}
              onFilter={(row) => {
                setDetailView(null);
                switchToRepository(row.full_name, row.owner_login, row.name);
              }}
            />
          ) : null}

          {detailView && detailView.kind === "deployment-frequency" ? (
            <MetricsDetailShell
              testId="deployment-frequency-detail"
              title="Deployment Frequency"
              subtitle="Successful production deployments from verified GitHub Actions workflows in the reporting period."
              onBack={closeDetail}
            >
              <div className="metrics-detail-figures">
                <p className="insight-kpi-value" data-testid="df-detail-value">
                  {df?.available && df.value !== null && df.value !== undefined
                    ? String(df.value)
                    : "Unavailable"}
                </p>
                <p className="metrics-card-detail" data-testid="df-detail-period">
                  Per day:{" "}
                  {df?.frequency_per_day === null || df?.frequency_per_day === undefined
                    ? "—"
                    : df.frequency_per_day.toFixed(3)}{" "}
                  · Period {df?.period_days?.toFixed(1) ?? "—"} days
                </p>
                <p className="metrics-card-detail" data-testid="df-component-breakdown">
                  Frontend: {df?.by_component.frontend ?? "—"} · Backend:{" "}
                  {df?.by_component.backend ?? "—"} · Total component events:{" "}
                  {df?.by_component.total ?? "—"}
                </p>
                <p className="metrics-card-detail" data-testid="df-basis" hidden>
                  Unit: {df?.unit ?? "—"} · Basis: {df?.basis ?? "—"}
                </p>
                <p className="metrics-card-detail" data-testid="df-completeness" hidden>
                  Sample complete: {df?.sample_complete ? "yes" : "no"}
                  {df?.available === false && df?.reason ? ` · ${df.reason}` : ""}
                </p>
                {!df?.available && df?.reason ? (
                  <p className="metrics-card-detail" data-testid="df-detail-reason">
                    {df.reason}
                  </p>
                ) : null}
                {df?.available && !df.sample_complete ? (
                  <p className="partial-data-indicator" data-testid="df-detail-incomplete">
                    Partial data
                  </p>
                ) : null}
              </div>
              <MetricWarnings testId="df-warnings" warnings={df?.warnings} />
              {historyPanel}
            </MetricsDetailShell>
          ) : null}

          {detailView && detailView.kind === "failure-rate" ? (
            <MetricsDetailShell
              testId="failure-rate-detail"
              title="Deployment Failure Rate"
              subtitle={
                fr?.dora_disclaimer ||
                "Operational GitHub Actions proxy — not incident-based DORA Change Failure Rate."
              }
              onBack={closeDetail}
            >
              <div className="metrics-detail-figures">
                <p className="insight-kpi-value" data-testid="failure-rate-detail-value">
                  {fr?.available && fr.value !== null && fr.value !== undefined
                    ? `${fr.value.toFixed(1)}%`
                    : "Unavailable"}
                </p>
                <p className="metrics-card-detail" data-testid="failure-rate-counts">
                  Failed: {fr?.failed_deployments ?? "—"} · Successful:{" "}
                  {fr?.successful_deployments ?? "—"} · Completed (success+failure):{" "}
                  {fr?.completed_deployments ?? "—"}
                </p>
                <p className="metrics-card-detail" data-testid="failure-rate-components">
                  Frontend:{" "}
                  {fr?.by_component?.frontend?.available
                    ? `${fr.by_component.frontend.value?.toFixed(1)}%`
                    : "Unavailable"}{" "}
                  · Backend:{" "}
                  {fr?.by_component?.backend?.available
                    ? `${fr.by_component.backend.value?.toFixed(1)}%`
                    : "Unavailable"}
                </p>
                <p
                  className="metrics-card-detail metrics-card-disclaimer-full"
                  data-testid="failure-rate-detail-disclaimer"
                >
                  Operational Actions proxy — not incident-based DORA Change Failure Rate.
                </p>
                {!fr?.available && fr?.reason ? (
                  <p className="metrics-card-detail" data-testid="failure-rate-reason">
                    {fr.reason}
                  </p>
                ) : null}
                <p className="metrics-card-detail" data-testid="failure-rate-basis" hidden>
                  Unit: {fr?.unit ?? "—"} · Basis: {fr?.basis ?? "—"}
                </p>
                <p className="metrics-card-detail" data-testid="failure-rate-completeness" hidden>
                  Sample complete: {fr?.sample_complete ? "yes" : "no"}
                </p>
                {fr?.available && !fr.sample_complete ? (
                  <p className="partial-data-indicator" data-testid="failure-rate-detail-incomplete">
                    Partial data
                  </p>
                ) : null}
              </div>
              <MetricWarnings testId="failure-rate-warnings" warnings={fr?.warnings} />
            </MetricsDetailShell>
          ) : null}

          {!detailView ? (
            <>
              {/* Quiet operational empty states only — no diagnostic warning panels on the main dashboard. */}
              <div data-testid="organisation-summary" hidden>
                {!unifiedScope?.catalogue_discovery_complete ||
                unifiedScope?.catalogue_truncated ? (
                  <span data-testid="org-discovery-incomplete" />
                ) : null}
                {unifiedMetrics?.rate_limited ? (
                  <span data-testid="org-rate-limited-flag" />
                ) : null}
                {orgHistory?.rate_limited ? (
                  <span data-testid="org-history-rate-limited-flag" />
                ) : null}
              </div>
              {showOperationalEmptyState ? (
                <>
                  {noEligibleRepositories ? (
                    <div data-testid="org-no-eligible-repos">
                      <StateMessage
                        title="No matching repositories"
                        description="No catalogue repositories match the current organisation and repository filters."
                      />
                    </div>
                  ) : null}
                  {noDoraConfiguredRepositories ? (
                    <div data-testid="org-no-dora-repos">
                      <StateMessage
                        title="No DORA-configured repositories"
                        description="Matching repositories were found, but none have high-confidence verified production deployment workflows. DORA metrics stay unavailable; Code Churn and File Revisit may still have samples."
                      />
                    </div>
                  ) : null}
                </>
              ) : null}

              {isSingleRepository && metrics && !metrics.configured ? (
                <StateMessage
                  title="Deployments not configured"
                  description={
                    metrics.configuration_message ||
                    "This repository has no high-confidence verified deployment workflows."
                  }
                />
              ) : null}
              {isSingleRepository &&
              metrics?.configured &&
              metrics.deployment_frequency.available === false &&
              (metrics.deployment_frequency.reason || "")
                .toLowerCase()
                .includes("actions") ? (
                <StateMessage
                  title="Actions permission unavailable"
                  description={
                    metrics.deployment_frequency.reason ||
                    "DORA metrics require Actions: Read. Code Churn and File Revisit may still be available."
                  }
                />
              ) : null}

              <section
                className="eo-section metrics-delivery-section"
                data-testid="delivery-performance-section"
              >
                <div className="eo-section-head">
                  <h2>Delivery performance</h2>
                  <p className="muted">
                    Production delivery metrics for the selected scope. Failure rate and
                    restore time are deployment-based proxies.
                  </p>
                </div>
                <div className="eo-dora-grid" data-testid="dora-metric-grid">
                  <DoraKpiCard
                    title="Deployment Frequency"
                    accent="blue"
                    value={
                      df?.available && df.value !== null && df.value !== undefined
                        ? String(df.value)
                        : "Unavailable"
                    }
                    available={!!df?.available}
                    band={doraBandDeploymentFrequency(df)}
                    complete={!!df?.sample_complete}
                    icon={<IconDeploy />}
                    testId="df-card"
                    valueTestId="df-value"
                    bandTestId="df-band"
                    completeTestId="df-complete"
                    incompleteTestId="df-incomplete"
                    onSelect={() => setDetailView({ kind: "deployment-frequency" })}
                  />
                  <DoraKpiCard
                    title="Lead Time for Changes"
                    accent="mint"
                    value={lt?.available ? formatLeadTimeHours(lt.median) : "Unavailable"}
                    available={!!lt?.available}
                    band={doraBandLeadTime(lt)}
                    complete={!!lt?.sample_complete}
                    icon={<IconLeadTime />}
                    testId="lt-card"
                    valueTestId="lt-median"
                    bandTestId="lt-band"
                    completeTestId="lt-complete"
                    incompleteTestId="lt-incomplete"
                    onSelect={() => setDetailView({ kind: "lead-time" })}
                  />
                  <DoraKpiCard
                    title="Change Failure Rate"
                    accent="peach"
                    value={
                      fr?.available && fr.value !== null && fr.value !== undefined
                        ? `${fr.value.toFixed(1)}%`
                        : "Unavailable"
                    }
                    available={!!fr?.available}
                    subtitle="Deployment failure rate proxy — based on failed production deployments, not incidents."
                    subtitleTestId="failure-rate-proxy-label"
                    band={null}
                    complete={!!fr?.sample_complete}
                    icon={<IconFailure />}
                    testId="failure-rate-card"
                    valueTestId="failure-rate-value"
                    bandTestId="failure-rate-band"
                    completeTestId="failure-rate-complete"
                    incompleteTestId="failure-rate-incomplete"
                    onSelect={() => setDetailView({ kind: "failure-rate" })}
                  />
                  <DoraKpiCard
                    title="Time to Restore"
                    accent="lavender"
                    value={rt?.available ? formatLeadTimeHours(rt.median) : "Unavailable"}
                    available={!!rt?.available}
                    subtitle="Deployment recovery time — from a failed deployment to the next successful deployment."
                    subtitleTestId="recovery-proxy-label"
                    band={null}
                    complete={!!rt?.sample_complete}
                    icon={<IconRecovery />}
                    testId="recovery-card"
                    valueTestId="recovery-median"
                    bandTestId="recovery-band"
                    completeTestId="recovery-complete"
                    incompleteTestId="recovery-incomplete"
                    onSelect={() => setDetailView({ kind: "recovery" })}
                  />
                </div>
              </section>

              <WeeklyTrendCard series={trendSeries} />

              <section
                className="eo-section metrics-code-health"
                data-testid="churn-revisit-section"
              >
                <div className="eo-section-head">
                  <h2>Code health</h2>
                  <p className="muted" data-testid="churn-revisit-intro">
                    Code change volume and file revisit patterns for the selected scope.
                  </p>
                </div>
                <div className="eo-health-grid" data-testid="churn-revisit-grid">
                  <CodeChurnCard
                    valueText={churnValueText(churn, isOrganisationScope)}
                    available={!!churn?.available}
                    complete={!!churn?.sample_complete}
                    weekly={weeklySeries.churn}
                    onOpen={() => setDetailView({ kind: "code-churn" })}
                  />
                  <FileRevisitCard
                    valueText={revisitValueText(revisit)}
                    percent={revisit?.available ? (revisit.value ?? null) : null}
                    available={!!revisit?.available}
                    noFiles={revisitHasNoFiles(revisit)}
                    complete={!!revisit?.sample_complete}
                    touched={revisit?.unique_files_touched ?? 0}
                    revisited={revisit?.unique_files_revisited ?? 0}
                    windowDays={revisit?.revisit_window_days ?? 30}
                    onOpen={() => setDetailView({ kind: "file-revisit" })}
                  />
                </div>
              </section>

              <RepositoryMetricsTable
                rows={repositoryRows}
                onSelect={openRepositoryFromRow}
                onExport={exportRepositoryCsv}
              />

              {churn?.available &&
              churn.total_churn === 0 &&
              churn.sample_complete &&
              (churn.eligible_pr_count ?? 0) === 0 ? (
                <p className="muted metrics-inline-note" data-testid="code-churn-empty">
                  No eligible merged PRs in the reporting period (complete sample).
                </p>
              ) : null}

              {df?.available && df.value === 0 ? (
                <p className="muted metrics-inline-note" data-testid="empty-reporting-period">
                  No successful production deployments in the reporting period (complete sample).
                </p>
              ) : null}
            </>
          ) : null}
        </>
      ) : null}

      {/* Keep deployment history reachable while metrics are still loading */}
      {!activeMetricsLoaded && historyItems.length > 0 ? (
        <section className="insight-panel">
          <div className="insight-panel-header">
            <h2>Deployment History</h2>
          </div>
          <div className="table-wrap">
            <table className="analytics-table" data-testid="deployments-table">
              <thead>
                <tr>
                  {isOrganisationScope ? <th>Repository</th> : null}
                  <th>Environment</th>
                  <th>Component</th>
                  <th>Status</th>
                  <th>Branch</th>
                  <th>Completed</th>
                </tr>
              </thead>
              <tbody>
                {historyItems.slice(0, HISTORY_PREVIEW_LIMIT).map((event) => (
                  <DeploymentRow
                    key={event.deployment_id}
                    event={event}
                    showRepository={isOrganisationScope}
                  />
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </section>
  );
}

function IconMetricsHeader() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path fill="currentColor" d="M3 5h18v2H3V5zm2 4h4v10H5V9zm6 0h4v10h-4V9zm6 0h4v10h-4V9z" />
    </svg>
  );
}

function IconDeploy() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path fill="currentColor" d="M12 2 4 7v10l8 5 8-5V7l-8-5zm0 2.2 5.8 3.3L12 11 6.2 7.5 12 4.2z" />
    </svg>
  );
}

function IconLeadTime() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M12 2a10 10 0 1 0 10 10A10 10 0 0 0 12 2zm1 11h5v-2h-4V6h-2v7z"
      />
    </svg>
  );
}

function IconFailure() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M12 2a10 10 0 1 0 10 10A10 10 0 0 0 12 2zm1 15h-2v-2h2v2zm0-4h-2V7h2v6z"
      />
    </svg>
  );
}

function IconRecovery() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M12 6V3L8 7l4 4V8a4 4 0 1 1-4 4H6a6 6 0 1 0 6-6z"
      />
    </svg>
  );
}

