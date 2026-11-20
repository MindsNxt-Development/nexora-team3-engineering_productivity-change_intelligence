import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import {
  InsightsPageSkeleton,
  KpiGridSkeleton,
  LoadingButtonContent,
  RefreshIndicator,
  TableSkeleton,
  PanelSkeleton,
} from "@/components/common/Loading";
import { StateMessage } from "@/components/common/StateMessage";
import {
  defaultDashboardDateRange,
  toExclusiveApiEndDate,
} from "@/lib/dashboardDateRange";
import { getUnifiedPrWorkflowAnalytics } from "@/services/analyticsApi";
import { ApiError, isAbortError } from "@/services/apiClient";
import { getGitHubStatus } from "@/services/githubIntegrationApi";
import { getRepositoryCatalogue } from "@/services/repositoryApi";
import type {
  AgeBucket,
  SupportingPullRequest,
  UnifiedPrWorkflowAnalyticsResponse,
} from "@/types/analytics";
import type {
  CatalogueRepository,
  GitHubStatus,
} from "@/types/github";

/** Format a duration stored in hours without collapsing short values to "0.0 h". */
export function formatDurationHours(value: number | null | undefined): string {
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

function formatNumber(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "Unavailable";
  }
  return value.toFixed(digits);
}

export type ThroughputGranularity = "daily" | "weekly";

export interface ThroughputTrendPoint {
  key: string;
  label: string;
  count: number;
  detailLabel: string;
}

function utcDayKey(value: Date): string {
  return value.toISOString().slice(0, 10);
}

function parseUtcBound(raw: string): Date | null {
  const text = raw.trim();
  if (!text) {
    return null;
  }
  const stamp = new Date(text.length === 10 ? `${text}T00:00:00.000Z` : text);
  if (Number.isNaN(stamp.getTime())) {
    return null;
  }
  return new Date(Date.UTC(stamp.getUTCFullYear(), stamp.getUTCMonth(), stamp.getUTCDate()));
}

function eachUtcDay(rangeFrom: string, rangeTo: string): string[] {
  const start = parseUtcBound(rangeFrom);
  const end = parseUtcBound(rangeTo);
  if (!start || !end || start.getTime() >= end.getTime()) {
    return [];
  }
  const days: string[] = [];
  const cursor = new Date(start);
  while (cursor.getTime() < end.getTime()) {
    days.push(utcDayKey(cursor));
    cursor.setUTCDate(cursor.getUTCDate() + 1);
  }
  return days;
}

function startOfUtcIsoWeek(dayIso: string): string {
  const day = parseUtcBound(dayIso);
  if (!day) {
    return dayIso;
  }
  const dow = day.getUTCDay();
  const offset = dow === 0 ? -6 : 1 - dow;
  day.setUTCDate(day.getUTCDate() + offset);
  return utcDayKey(day);
}

function formatAxisDate(dayIso: string): string {
  const day = parseUtcBound(dayIso);
  if (!day) {
    return dayIso.slice(5);
  }
  return day.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

function formatWeekRangeLabel(weekStartIso: string): string {
  const start = parseUtcBound(weekStartIso);
  if (!start) {
    return weekStartIso;
  }
  const end = new Date(start);
  end.setUTCDate(end.getUTCDate() + 6);
  const startMonth = start.toLocaleDateString("en-US", { month: "short", timeZone: "UTC" });
  const endMonth = end.toLocaleDateString("en-US", { month: "short", timeZone: "UTC" });
  const startDay = start.getUTCDate();
  const endDay = end.getUTCDate();
  if (startMonth === endMonth) {
    return `${startMonth} ${startDay}–${endDay}`;
  }
  return `${startMonth} ${startDay}–${endMonth} ${endDay}`;
}

function formatWeekDetail(weekStartIso: string): string {
  return `${formatWeekRangeLabel(weekStartIso)} (UTC)`;
}

/** Build discrete merged-PR counts from live supporting PRs across the reporting window. */
export function buildThroughputTrend(
  prs: SupportingPullRequest[],
  rangeFrom: string,
  rangeTo: string,
  granularity: ThroughputGranularity = "daily",
): ThroughputTrendPoint[] {
  const windowDays = eachUtcDay(rangeFrom, rangeTo);
  const dayCounts = new Map<string, number>();

  if (windowDays.length > 0) {
    for (const day of windowDays) {
      dayCounts.set(day, 0);
    }
  }

  for (const pr of prs) {
    if (!pr.merged_at) {
      continue;
    }
    const stamp = new Date(pr.merged_at);
    if (Number.isNaN(stamp.getTime())) {
      continue;
    }
    const day = utcDayKey(stamp);
    if (windowDays.length > 0 && !dayCounts.has(day)) {
      continue;
    }
    dayCounts.set(day, (dayCounts.get(day) ?? 0) + 1);
  }

  const daily = [...dayCounts.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([day, count]) => ({
      key: day,
      label: formatAxisDate(day),
      count,
      detailLabel: day,
    }));

  if (granularity === "daily") {
    return daily;
  }

  const weekly = new Map<string, number>();
  for (const point of daily) {
    const weekKey = startOfUtcIsoWeek(point.key);
    weekly.set(weekKey, (weekly.get(weekKey) ?? 0) + point.count);
  }
  return [...weekly.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([weekStart, count]) => ({
      key: weekStart,
      label: formatWeekRangeLabel(weekStart),
      count,
      detailLabel: formatWeekDetail(weekStart),
    }));
}

/** Informational disclaimer only — never shown as a page banner. */
const UNIQUE_REVIEWER_CROSS_REPO_NOTE =
  "Unique reviewer counts are not combined across repositories to avoid incorrect totals when the same login appears in multiple organisations.";

function incompletenessSummary(analytics: UnifiedPrWorkflowAnalyticsResponse): string | null {
  const notes: string[] = [];
  if (analytics.partial || analytics.scope.failed_repository_count > 0) {
    notes.push(
      `Analysed ${analytics.scope.successful_repository_count} of ${analytics.scope.selected_repository_count} selected repositories (${analytics.scope.failed_repository_count} unavailable).`,
    );
  }
  if (analytics.limits.truncated) {
    notes.push(
      analytics.limits.truncation_notes[0] ||
        "Analytics results were truncated and may be incomplete.",
    );
  }
  if (analytics.timeline_enrichment && !analytics.timeline_enrichment.complete) {
    notes.push("Timeline enrichment did not complete for every pull request in the sample.");
  }
  const incompleteMetrics = [
    !analytics.cycle_time.meta.sample_complete ? "cycle time" : null,
    !analytics.time_to_first_review.meta.sample_complete ? "time to first review" : null,
    !analytics.throughput.meta.sample_complete ? "merged PRs" : null,
    !analytics.pr_size.meta.sample_complete ? "PR size" : null,
    !analytics.open_pr_age.meta.sample_complete ? "open PR ageing" : null,
  ].filter(Boolean);
  if (incompleteMetrics.length > 0) {
    notes.push(`Incomplete sample for ${incompleteMetrics.join(", ")}.`);
  }
  if (analytics.warnings.length > 0 && notes.length === 0) {
    const warning = analytics.warnings.find(
      (item) => item.replace(/\s+/g, " ").trim() !== UNIQUE_REVIEWER_CROSS_REPO_NOTE,
    );
    if (warning) {
      notes.push(warning);
    }
  }
  return notes.length > 0 ? notes[0] : null;
}

function KpiCard({
  title,
  value,
  unit,
  detail,
  available,
  reason,
  icon,
  complete,
  accent,
}: {
  title: string;
  value: string;
  unit?: string;
  detail: string;
  available: boolean;
  reason?: string | null;
  icon: ReactNode;
  complete?: boolean;
  accent: "lavender" | "blue" | "mint" | "peach" | "violet";
}) {
  const statusTitle = !available
    ? reason || "Insufficient data for this metric."
    : complete
      ? "Complete sample"
      : "Incomplete sample — treat this value as partial.";

  return (
    <article
      className={`insight-kpi insight-kpi-${accent} ${available ? "" : "insight-kpi-unavailable"}`}
      title={statusTitle}
      data-complete={available ? (complete ? "true" : "false") : undefined}
    >
      <div className="insight-kpi-top">
        <span className="insight-kpi-icon" aria-hidden="true">
          {icon}
        </span>
        <span
          className={`insight-kpi-status ${!available ? "warn" : complete ? "ok" : "partial"}`}
          aria-label={statusTitle}
        />
      </div>
      <h3>{title}</h3>
      <p className="insight-kpi-value">
        {available ? value : "Unavailable"}
        {available && unit ? <span className="insight-kpi-unit">{unit}</span> : null}
      </p>
      <p className="insight-kpi-detail">
        {available ? detail : reason || "Insufficient data for this metric."}
      </p>
    </article>
  );
}

function ThroughputGranularityToggle({
  granularity,
  onGranularityChange,
}: {
  granularity: ThroughputGranularity;
  onGranularityChange: (value: ThroughputGranularity) => void;
}) {
  return (
    <div className="throughput-granularity" role="group" aria-label="Throughput grouping">
      <button
        type="button"
        className={`button ghost ${granularity === "daily" ? "active-filter" : ""}`}
        aria-pressed={granularity === "daily"}
        onClick={() => onGranularityChange("daily")}
        data-testid="throughput-granularity-daily"
      >
        Daily
      </button>
      <button
        type="button"
        className={`button ghost ${granularity === "weekly" ? "active-filter" : ""}`}
        aria-pressed={granularity === "weekly"}
        onClick={() => onGranularityChange("weekly")}
        data-testid="throughput-granularity-weekly"
      >
        Weekly
      </button>
    </div>
  );
}

function ThroughputBarChart({
  points,
  granularity,
}: {
  points: ThroughputTrendPoint[];
  granularity: ThroughputGranularity;
}) {
  const [hoveredKey, setHoveredKey] = useState<string | null>(null);
  const frameRef = useRef<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState(720);
  const hovered = points.find((point) => point.key === hoveredKey) ?? null;

  useEffect(() => {
    const node = frameRef.current;
    if (!node || typeof ResizeObserver === "undefined") {
      return;
    }
    const observer = new ResizeObserver((entries) => {
      const next = entries[0]?.contentRect.width;
      if (next && Number.isFinite(next)) {
        setContainerWidth(Math.max(280, Math.floor(next)));
      }
    });
    observer.observe(node);
    setContainerWidth(Math.max(280, Math.floor(node.clientWidth) || 720));
    return () => observer.disconnect();
  }, []);

  if (points.length === 0) {
    return (
      <div className="throughput-chart-shell" data-testid="throughput-trend-empty">
        <p className="muted chart-empty chart-empty-compact">
          No merged pull requests with timestamps are available to plot throughput over time.
        </p>
      </div>
    );
  }

  const padLeft = 36;
  const padRight = 16;
  const padTop = 14;
  const padBottom = 40;
  const height = 260;
  const plotHeight = height - padTop - padBottom;
  // Fixed readable slot widths — chart keeps its content width and scrolls inside the card.
  const slotPx = granularity === "weekly" ? 96 : 40;
  const contentWidth = padLeft + padRight + points.length * slotPx;
  const width = contentWidth;
  const needsChartScroll = contentWidth > containerWidth + 1;

  const barWidth =
    granularity === "weekly"
      ? Math.min(44, Math.max(24, slotPx * 0.5))
      : Math.min(26, Math.max(14, slotPx * 0.58));
  const max = Math.max(...points.map((point) => point.count), 1);
  const yTickRatios = max === 1 ? [0, 1] : [0, 0.5, 1];
  const labelStep =
    granularity === "weekly"
      ? 1
      : Math.max(1, points.length > 90 ? 4 : points.length > 60 ? 3 : points.length > 40 ? 2 : 1);

  return (
    <div className="throughput-chart-shell" data-testid="throughput-trend-chart">
      <div className="throughput-chart-frame" ref={frameRef}>
        <div
          className={`throughput-chart-scroll${needsChartScroll ? " is-scrollable" : ""}`}
          data-testid="throughput-chart-scroll"
          aria-label="Scrollable throughput chart"
        >
          <div
            className="throughput-chart-canvas"
            style={{ width, minWidth: width }}
            data-testid="throughput-chart-canvas"
          >
            <svg
              className="throughput-bar-chart"
              width={width}
              height={height}
              viewBox={`0 0 ${width} ${height}`}
              role="img"
              aria-label={`Merged pull request throughput ${granularity} bar chart`}
            >
              {yTickRatios.map((ratio) => {
                const tick = Math.round(max * ratio);
                const y = padTop + plotHeight - ratio * plotHeight;
                return (
                  <g key={`ytick-${ratio}`}>
                    <line
                      x1={padLeft}
                      x2={width - padRight}
                      y1={y}
                      y2={y}
                      className="chart-grid"
                    />
                    <text x={8} y={y + 3} className="chart-axis-label throughput-y-label">
                      {tick}
                    </text>
                  </g>
                );
              })}

              {points.map((point, index) => {
                const barHeight = (point.count / max) * plotHeight;
                const x = padLeft + index * slotPx + (slotPx - barWidth) / 2;
                const y = padTop + plotHeight - barHeight;
                const active = hoveredKey === point.key;
                const showLabel = index % labelStep === 0 || index === points.length - 1;
                return (
                  <g key={point.key}>
                    <rect
                      x={x}
                      y={y}
                      width={barWidth}
                      height={Math.max(barHeight, point.count > 0 ? 2 : 0)}
                      rx={4}
                      ry={4}
                      className={`throughput-bar ${active ? "throughput-bar-active" : ""}`}
                      onMouseEnter={() => setHoveredKey(point.key)}
                      onMouseLeave={() => setHoveredKey(null)}
                      onFocus={() => setHoveredKey(point.key)}
                      onBlur={() => setHoveredKey(null)}
                      tabIndex={0}
                      data-testid={`throughput-bar-${point.key}`}
                    >
                      <title>
                        {point.detailLabel}: {point.count} merged
                      </title>
                    </rect>
                    {showLabel ? (
                      <text
                        x={x + barWidth / 2}
                        y={height - 12}
                        textAnchor="middle"
                        className="chart-axis-label throughput-x-label"
                      >
                        {point.label}
                      </text>
                    ) : null}
                  </g>
                );
              })}
            </svg>
          </div>
        </div>

        {hovered ? (
          <div className="throughput-tooltip" role="tooltip" data-testid="throughput-tooltip">
            <strong>{hovered.detailLabel}</strong>
            <span>
              {hovered.count} merged PR{hovered.count === 1 ? "" : "s"}
            </span>
          </div>
        ) : null}
      </div>
    </div>
  );
}

function AgeingBars({ buckets }: { buckets: AgeBucket[] }) {
  const max = Math.max(...buckets.map((bucket) => bucket.count), 0);
  if (max === 0) {
    return <p className="muted chart-empty-compact">No open pull requests currently.</p>;
  }

  return (
    <ul className="ageing-bars">
      {buckets.map((bucket) => (
        <li key={bucket.label}>
          <div className="ageing-label">
            <strong>{bucket.label}</strong>
            <span>{bucket.count}</span>
          </div>
          <div className="ageing-track" aria-hidden="true">
            <div
              className="ageing-fill"
              style={{ width: `${Math.max((bucket.count / max) * 100, bucket.count > 0 ? 4 : 0)}%` }}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}

export function AnalyticsPage() {
  const initialRange = useMemo(() => defaultDashboardDateRange(), []);
  const [connection, setConnection] = useState<GitHubStatus | null>(null);
  const [connectionLoading, setConnectionLoading] = useState(true);
  const [connectionError, setConnectionError] = useState<string | null>(null);

  const [repositories, setRepositories] = useState<CatalogueRepository[]>([]);
  const [reposLoading, setReposLoading] = useState(false);
  const [reposError, setReposError] = useState<string | null>(null);
  const [selectedOrganisation, setSelectedOrganisation] = useState("all");
  const [selectedFullName, setSelectedFullName] = useState("all");

  const [fromDate, setFromDate] = useState(initialRange.from);
  const [toDate, setToDate] = useState(initialRange.to);

  const [analytics, setAnalytics] = useState<UnifiedPrWorkflowAnalyticsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [throughputGranularity, setThroughputGranularity] =
    useState<ThroughputGranularity>("daily");
  const analyticsDataKeyRef = useRef<string | null>(null);
  const analyticsRequestKeyRef = useRef<string | null>(null);
  const analyticsAbortRef = useRef<AbortController | null>(null);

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
    setReposLoading(true);
    setReposError(null);
    try {
      const catalogue = await getRepositoryCatalogue();
      setRepositories(catalogue.repositories);
      if (!catalogue.discovery_complete || catalogue.truncated) {
        setReposError(
          "Repository catalogue discovery is incomplete; analytics may omit some repositories.",
        );
      }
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
  }, []);

  const loadAnalytics = useCallback(async () => {
    const dataKey = `${selectedOrganisation}|${selectedFullName}|${fromDate}|${toDate}`;

    analyticsAbortRef.current?.abort();
    const controller = new AbortController();
    analyticsAbortRef.current = controller;
    analyticsRequestKeyRef.current = dataKey;

    if (analyticsDataKeyRef.current !== dataKey) {
      setAnalytics(null);
    }
    setLoading(true);
    setError(null);
    try {
      const response = await getUnifiedPrWorkflowAnalytics(
        {
          from: fromDate,
          to: toExclusiveApiEndDate(toDate),
          organisation:
            selectedOrganisation === "all" ? undefined : selectedOrganisation,
          repository: selectedFullName === "all" ? undefined : selectedFullName,
        },
        controller.signal,
      );
      if (controller.signal.aborted || analyticsRequestKeyRef.current !== dataKey) {
        return;
      }
      analyticsDataKeyRef.current = dataKey;
      setAnalytics(response);
    } catch (err) {
      if (isAbortError(err) || controller.signal.aborted) {
        return;
      }
      if (analyticsRequestKeyRef.current !== dataKey) {
        return;
      }
      analyticsDataKeyRef.current = null;
      setAnalytics(null);
      setError(err instanceof ApiError ? err.message : "Unable to load PR workflow analytics.");
    } finally {
      if (analyticsRequestKeyRef.current === dataKey) {
        setLoading(false);
      }
    }
  }, [fromDate, selectedFullName, selectedOrganisation, toDate]);

  useEffect(() => {
    void loadConnection();
  }, [loadConnection]);

  useEffect(() => {
    if (connection?.connected) {
      void loadRepositories();
    }
  }, [connection?.connected, loadRepositories]);

  useEffect(() => {
    if (connection?.connected && !reposLoading) {
      void loadAnalytics();
    }
    return () => {
      analyticsAbortRef.current?.abort();
    };
  }, [connection?.connected, loadAnalytics, reposLoading]);

  const throughputTrend = useMemo(() => {
    if (!analytics) {
      return [];
    }
    return buildThroughputTrend(
      analytics.pull_requests,
      analytics.range_from,
      analytics.range_to,
      throughputGranularity,
    );
  }, [analytics, throughputGranularity]);

  if (connectionLoading) {
    return <InsightsPageSkeleton title="PR Analytics" />;
  }

  if (connectionError) {
    return (
      <section className="panel">
        <StateMessage title="PR Analytics" description={connectionError} tone="error" />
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
        <h1>PR Analytics</h1>
        <p className="muted">Connect a GitHub organisation before viewing PR workflow analytics.</p>
        <div className="actions" style={{ marginTop: "1rem" }}>
          <Link className="button primary" to="/">
            Go to connection
          </Link>
        </div>
      </section>
    );
  }

  const qualityBanner = analytics ? incompletenessSummary(analytics) : null;

  return (
    <section className="insights-page" data-testid="analytics-page">
      <header className="insights-header">
        <div className="insights-header-main">
          <div className="insights-header-icon" aria-hidden="true">
            <IconAnalytics />
          </div>
          <div>
            <h1>PR Analytics</h1>
            <p className="insights-lead">
              Understand pull request performance and review efficiency across repositories.
            </p>
          </div>
        </div>
      </header>

      <div className="insights-filters">
        <label className="field">
          <span>Organisation</span>
          <select
            value={selectedOrganisation}
            disabled={reposLoading || repositories.length === 0}
            onChange={(event) => {
              setSelectedOrganisation(event.target.value);
              setSelectedFullName("all");
            }}
            data-testid="analytics-org-select"
          >
            <option value="all">All Organisations</option>
            {organisations.map((org) => (
              <option key={org} value={org}>
                {org}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Repository</span>
          <select
            value={selectedFullName}
            disabled={reposLoading || filteredRepositories.length === 0}
            onChange={(event) => setSelectedFullName(event.target.value)}
            data-testid="analytics-repo-select"
          >
            <option value="all">All Repositories</option>
            {filteredRepositories.map((repo) => (
              <option key={repo.full_name} value={repo.full_name}>
                {repo.full_name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>From (UTC, inclusive)</span>
          <input
            type="date"
            value={fromDate}
            onChange={(event) => setFromDate(event.target.value)}
            data-testid="analytics-from"
          />
        </label>
        <label className="field">
          <span>To (UTC, inclusive)</span>
          <input
            type="date"
            value={toDate}
            onChange={(event) => setToDate(event.target.value)}
            data-testid="analytics-to"
          />
        </label>
        <div className="insights-filter-actions">
          <button
            type="button"
            className="button secondary"
            disabled={loading || reposLoading}
            onClick={() => void loadAnalytics()}
            data-testid="analytics-refresh"
          >
            <LoadingButtonContent loading={loading} loadingLabel="Refreshing">
              Refresh
            </LoadingButtonContent>
          </button>
        </div>
      </div>

      {loading && analytics ? (
        <div className="metrics-toolbar-status insights-refresh-status">
          <RefreshIndicator active />
        </div>
      ) : null}

      {reposError ? (
        <p className="muted" role="status">
          {reposError}
        </p>
      ) : null}

      {loading && !analytics ? (
        <div data-testid="analytics-loading" aria-busy="true">
          <KpiGridSkeleton count={4} />
          <PanelSkeleton titleWidth="12rem">
            <TableSkeleton columns={4} rows={5} />
          </PanelSkeleton>
        </div>
      ) : null}

      {error ? (
        <div className="repo-state">
          <p className="error-text" role="alert">
            {error}
          </p>
          <button type="button" className="button primary" onClick={() => void loadAnalytics()}>
            Retry
          </button>
        </div>
      ) : null}

      {!loading && !error && analytics && analytics.scope.selected_repository_count === 0 ? (
        <StateMessage
          title="No repositories in scope"
          description="No catalogue repositories match the current organisation and repository filters."
        />
      ) : null}

      {!loading &&
      !error &&
      analytics &&
      analytics.scope.selected_repository_count > 0 &&
      analytics.pull_requests.length === 0 ? (
        <StateMessage
          title="No pull request activity in scope"
          description="No open or in-window merged pull requests were returned for the selected repositories and date range."
        />
      ) : null}

      {analytics ? (
        <>
          <div className="insights-scope-summary" data-testid="analytics-scope-summary">
            <span className="insights-scope-chip" data-testid="analytics-scope-organisation">
              <span className="insights-scope-label">Organisation</span>
              <strong>
                {analytics.scope.organisation ||
                  (selectedOrganisation === "all"
                    ? "All Organisations"
                    : selectedOrganisation)}
              </strong>
            </span>
            <span className="insights-scope-chip" data-testid="analytics-scope-repository">
              <span className="insights-scope-label">Repository</span>
              <strong>
                {analytics.scope.repository ||
                  (selectedFullName === "all" ? "All Repositories" : selectedFullName)}
              </strong>
            </span>
            <span className="insights-scope-chip">
              <span className="insights-scope-label">Selected</span>
              <strong>{analytics.scope.selected_repository_count}</strong>
            </span>
            <span className="insights-scope-chip insights-scope-chip-success">
              <span className="insights-scope-label">Analysed</span>
              <strong>{analytics.scope.successful_repository_count}</strong>
            </span>
            {analytics.scope.failed_repository_count > 0 ? (
              <span className="insights-scope-chip insights-scope-chip-warning">
                <span className="insights-scope-label">Unavailable</span>
                <strong>{analytics.scope.failed_repository_count}</strong>
              </span>
            ) : null}
            <span
              className={`insights-scope-chip ${
                analytics.partial || !analytics.sample_complete
                  ? "insights-scope-chip-warning"
                  : "insights-scope-chip-success"
              }`}
            >
              <span className="insights-scope-label">Sample</span>
              <strong>
                {analytics.partial || !analytics.sample_complete ? "Partial" : "Complete"}
              </strong>
            </span>
          </div>

          {qualityBanner ? (
            <div className="insights-warning-banner" role="status" data-testid="analytics-warning-banner">
              <span className="insights-warning-dot" aria-hidden="true" />
              <p>{qualityBanner}</p>
            </div>
          ) : null}

          <div className="insight-kpi-grid" data-testid="analytics-overview">
            <KpiCard
              title="Merged PRs"
              value={
                analytics.throughput.count === null
                  ? "Unavailable"
                  : String(analytics.throughput.count)
              }
              detail="Total pull requests merged in the selected period"
              available={analytics.throughput.meta.available}
              reason={analytics.throughput.meta.unavailable_reason}
              complete={analytics.throughput.meta.sample_complete}
              accent="lavender"
              icon={<IconThroughput />}
            />
            <KpiCard
              title="Median Cycle Time"
              value={formatDurationHours(analytics.cycle_time.median_hours)}
              detail="Median time from PR creation to merge"
              available={analytics.cycle_time.meta.available}
              reason={analytics.cycle_time.meta.unavailable_reason}
              complete={analytics.cycle_time.meta.sample_complete}
              accent="blue"
              icon={<IconClock />}
            />
            <KpiCard
              title="Time to First Review"
              value={formatDurationHours(analytics.time_to_first_review.median_hours)}
              detail="Median time from PR creation to first review"
              available={analytics.time_to_first_review.meta.available}
              reason={analytics.time_to_first_review.meta.unavailable_reason}
              complete={analytics.time_to_first_review.meta.sample_complete}
              accent="mint"
              icon={<IconReview />}
            />
            <KpiCard
              title="Open PRs"
              value={String(analytics.open_pr_age.open_count)}
              detail="Current open pull requests"
              available
              complete={analytics.open_pr_age.meta.sample_complete}
              accent="peach"
              icon={<IconOpen />}
            />
            <KpiCard
              title="Average PR Size"
              value={formatNumber(analytics.pr_size.average_lines_touched, 0)}
              unit={analytics.pr_size.meta.available ? "lines" : undefined}
              detail="Average lines changed per merged PR"
              available={analytics.pr_size.meta.available}
              reason={analytics.pr_size.meta.unavailable_reason}
              complete={analytics.pr_size.meta.sample_complete}
              accent="violet"
              icon={<IconSize />}
            />
          </div>

          <div className="insights-visual-grid insights-visual-grid-simple">
            <section className="insight-panel insight-panel-wide" data-testid="throughput-trend-section">
              <div className="insight-panel-header throughput-panel-header">
                <div>
                  <h2>PR Throughput Trend</h2>
                  <p className="muted">Merged pull requests over the selected reporting period</p>
                </div>
                <ThroughputGranularityToggle
                  granularity={throughputGranularity}
                  onGranularityChange={setThroughputGranularity}
                />
              </div>
              <ThroughputBarChart points={throughputTrend} granularity={throughputGranularity} />
            </section>

            <section className="insight-panel" data-testid="review-activity-section">
              <div className="insight-panel-header">
                <h2>Review Performance</h2>
                <p className="muted">Review outcomes across the selected repositories</p>
              </div>
              {analytics.review_activity.meta.available ? (
                <div className="review-stats">
                  <ReviewStat
                    label="Submitted reviews"
                    value={analytics.review_activity.submitted_review_count}
                  />
                  <ReviewStat
                    label="Approved reviews"
                    value={analytics.review_activity.approved_review_count}
                  />
                  <ReviewStat
                    label="Changes requested"
                    value={analytics.review_activity.changes_requested_count}
                  />
                  {analytics.review_activity.unique_reviewer_count !== null ? (
                    <ReviewStat
                      label="Unique reviewers"
                      value={analytics.review_activity.unique_reviewer_count}
                    />
                  ) : null}
                </div>
              ) : (
                <p className="muted">
                  {analytics.review_activity.meta.unavailable_reason ||
                    "Review performance is unavailable for this sample."}
                </p>
              )}
            </section>

            <section className="insight-panel" data-testid="open-age-section">
              <div className="insight-panel-header">
                <h2>Open PR Ageing</h2>
                <p className="muted">Current open pull requests by age bucket</p>
              </div>
              {analytics.open_pr_age.open_count > 0 ? (
                <AgeingBars buckets={analytics.open_pr_age.buckets} />
              ) : (
                <p className="muted chart-empty-compact">No open pull requests currently.</p>
              )}
            </section>
          </div>

        </>
      ) : null}
    </section>
  );
}

function ReviewStat({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="review-stat">
      <span className="review-stat-label">{label}</span>
      <strong>{value ?? "—"}</strong>
    </div>
  );
}

function IconAnalytics() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path fill="currentColor" d="M4 19h16v2H4v-2zm2-2V9h2v8H6zm5 0V5h2v12h-2zm5 0v-5h2v5h-2z" />
    </svg>
  );
}

function IconClock() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M12 2a10 10 0 1 0 10 10A10 10 0 0 0 12 2zm1 11h5v-2h-4V6h-2v7z"
      />
    </svg>
  );
}

function IconReview() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path fill="currentColor" d="M4 4h16v12H7l-3 3V4zm4 5v2h8V9H8zm0 4v2h5v-2H8z" />
    </svg>
  );
}

function IconOpen() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path fill="currentColor" d="M7 7V5h10v2h3v12H4V7h3zm2 0h6V7H9v0zm-3 2v8h12V9H6z" />
    </svg>
  );
}

function IconThroughput() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M4 12h10.2L11 8.8 12.4 7.4 16 11l-3.6 3.6-1.4-1.4L14.2 13H4v-1zm16 7H8v-2h12v2z"
      />
    </svg>
  );
}

function IconSize() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M4 6h16v2H4V6zm2 4h12v2H6v-2zm-2 4h16v2H4v-2zm2 4h12v2H6v-2z"
      />
    </svg>
  );
}
