import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { StateMessage } from "@/components/common/StateMessage";
import { getPrWorkflowAnalytics } from "@/services/analyticsApi";
import { ApiError } from "@/services/apiClient";
import { getGitHubStatus } from "@/services/githubIntegrationApi";
import { listRepositories } from "@/services/repositoryApi";
import type { PrWorkflowAnalyticsResponse } from "@/types/analytics";
import type { GitHubStatus, RepositorySummary } from "@/types/github";

function toDateInputValue(date: Date): string {
  return date.toISOString().slice(0, 10);
}

function defaultRange(): { from: string; to: string } {
  const to = new Date();
  const from = new Date(to.getTime() - 30 * 24 * 60 * 60 * 1000);
  return { from: toDateInputValue(from), to: toDateInputValue(to) };
}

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

function formatBasisDistribution(
  primaryCount: number | null | undefined,
  fallbackCount: number | null | undefined,
): string {
  const primary = primaryCount ?? 0;
  const fallback = fallbackCount ?? 0;
  return `Ready for review: ${primary} · Created at fallback: ${fallback}`;
}

function formatRowBasis(basis: string | null | undefined, fallback: boolean | null | undefined): string {
  if (!basis) {
    return "";
  }
  if (basis === "ready_for_review") {
    return "ready for review";
  }
  return fallback ? "created at (fallback)" : "created at";
}

function MetricCard({
  title,
  value,
  detail,
  available,
  reason,
}: {
  title: string;
  value: string;
  detail: string;
  available: boolean;
  reason?: string | null;
}) {
  return (
    <article className={`metric-card ${available ? "" : "metric-card-unavailable"}`}>
      <h3>{title}</h3>
      <p className="metric-value">{available ? value : "Unavailable"}</p>
      <p className="muted">{available ? detail : reason || "Insufficient data for this metric."}</p>
    </article>
  );
}

export function AnalyticsPage() {
  const initialRange = useMemo(() => defaultRange(), []);
  const [connection, setConnection] = useState<GitHubStatus | null>(null);
  const [connectionLoading, setConnectionLoading] = useState(true);
  const [connectionError, setConnectionError] = useState<string | null>(null);

  const [repositories, setRepositories] = useState<RepositorySummary[]>([]);
  const [reposLoading, setReposLoading] = useState(false);
  const [reposError, setReposError] = useState<string | null>(null);
  const [selectedFullName, setSelectedFullName] = useState("");

  const [fromDate, setFromDate] = useState(initialRange.from);
  const [toDate, setToDate] = useState(initialRange.to);

  const [analytics, setAnalytics] = useState<PrWorkflowAnalyticsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const selectedRepo = repositories.find((repo) => repo.full_name === selectedFullName) ?? null;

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
      const response = await listRepositories(1, 100);
      setRepositories(response.items);
      setSelectedFullName((current) => current || response.items[0]?.full_name || "");
      if (response.has_next) {
        setReposError(
          "Repository list is truncated to the first page (100). Select from the loaded set.",
        );
      }
    } catch (err) {
      setRepositories([]);
      setReposError(err instanceof ApiError ? err.message : "Unable to load repositories.");
    } finally {
      setReposLoading(false);
    }
  }, []);

  const loadAnalytics = useCallback(async () => {
    if (!selectedRepo) {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const response = await getPrWorkflowAnalytics(
        selectedRepo.owner_login,
        selectedRepo.name,
        fromDate,
        toDate,
      );
      setAnalytics(response);
    } catch (err) {
      setAnalytics(null);
      setError(err instanceof ApiError ? err.message : "Unable to load PR workflow analytics.");
    } finally {
      setLoading(false);
    }
  }, [fromDate, selectedRepo, toDate]);

  useEffect(() => {
    void loadConnection();
  }, [loadConnection]);

  useEffect(() => {
    if (connection?.connected) {
      void loadRepositories();
    }
  }, [connection?.connected, loadRepositories]);

  useEffect(() => {
    if (selectedRepo) {
      void loadAnalytics();
    }
  }, [loadAnalytics, selectedRepo]);

  if (connectionLoading) {
    return <StateMessage title="Analytics" description="Checking GitHub connection…" />;
  }

  if (connectionError) {
    return (
      <section className="panel">
        <StateMessage title="Analytics" description={connectionError} tone="error" />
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
        <h1>Analytics</h1>
        <p className="muted">Connect a GitHub organisation before viewing PR workflow analytics.</p>
        <div className="actions" style={{ marginTop: "1rem" }}>
          <Link className="button primary" to="/">
            Go to connection
          </Link>
        </div>
      </section>
    );
  }

  return (
    <section className="panel analytics-panel" data-testid="analytics-page">
      <div className="repo-header">
        <div>
          <h1>PR workflow analytics</h1>
          <p className="muted">
            Live Module 2 Phase 1 metrics for one repository. Cycle time and first-review use a{" "}
            <strong>created_at</strong> basis (not ready-for-review).
          </p>
        </div>
        <button
          type="button"
          className="button ghost"
          disabled={loading || !selectedRepo}
          onClick={() => void loadAnalytics()}
        >
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      <div className="analytics-filters">
        <label className="field">
          <span>Repository</span>
          <select
            value={selectedFullName}
            disabled={reposLoading || repositories.length === 0}
            onChange={(event) => setSelectedFullName(event.target.value)}
            data-testid="analytics-repo-select"
          >
            {repositories.length === 0 ? <option value="">No repositories</option> : null}
            {repositories.map((repo) => (
              <option key={repo.id} value={repo.full_name}>
                {repo.full_name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>From (UTC date)</span>
          <input
            type="date"
            value={fromDate}
            onChange={(event) => setFromDate(event.target.value)}
            data-testid="analytics-from"
          />
        </label>
        <label className="field">
          <span>To (UTC date, exclusive)</span>
          <input
            type="date"
            value={toDate}
            onChange={(event) => setToDate(event.target.value)}
            data-testid="analytics-to"
          />
        </label>
      </div>

      {reposError ? (
        <p className="muted" role="status">
          {reposError}
        </p>
      ) : null}

      {loading && !analytics ? (
        <StateMessage
          title="Loading analytics"
          description="Fetching bounded pull requests, details and reviews from GitHub…"
        />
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

      {!loading && !error && analytics && analytics.pull_requests.length === 0 ? (
        <StateMessage
          title="No pull request activity in scope"
          description="No open or in-window merged pull requests were returned for this repository and date range."
        />
      ) : null}

      {analytics ? (
        <>
          <div className="metric-grid" data-testid="analytics-overview">
            <MetricCard
              title="Median cycle time"
              value={formatDurationHours(analytics.cycle_time.median_hours)}
              detail={`${formatBasisDistribution(analytics.cycle_time.primary_count, analytics.cycle_time.fallback_count)} · n=${analytics.cycle_time.meta.sample_size}${analytics.cycle_time.meta.sample_complete ? "" : " · incomplete sample"}`}
              available={analytics.cycle_time.meta.available}
              reason={analytics.cycle_time.meta.unavailable_reason}
            />
            <MetricCard
              title="Median time to first review"
              value={formatDurationHours(analytics.time_to_first_review.median_hours)}
              detail={`${formatBasisDistribution(analytics.time_to_first_review.primary_count, analytics.time_to_first_review.fallback_count)} · n=${analytics.time_to_first_review.meta.sample_size}${analytics.time_to_first_review.meta.sample_complete ? "" : " · incomplete sample"}`}
              available={analytics.time_to_first_review.meta.available}
              reason={analytics.time_to_first_review.meta.unavailable_reason}
            />
            <MetricCard
              title="Open PRs"
              value={String(analytics.open_pr_age.open_count)}
              detail={`Draft ${analytics.open_pr_age.draft_count} · Ready ${analytics.open_pr_age.ready_count}${analytics.open_pr_age.meta.sample_complete ? "" : " · incomplete sample"}`}
              available
            />
            <MetricCard
              title="Median open PR age"
              value={formatDurationHours(analytics.open_pr_age.median_age_hours)}
              detail={`Basis ${analytics.open_pr_age.meta.basis} · n=${analytics.open_pr_age.meta.sample_size}${analytics.open_pr_age.meta.sample_complete ? "" : " · incomplete sample"}`}
              available={analytics.open_pr_age.meta.available}
              reason={analytics.open_pr_age.meta.unavailable_reason}
            />
            <MetricCard
              title="Merged throughput"
              value={
                analytics.throughput.count === null ? "Unavailable" : String(analytics.throughput.count)
              }
              detail={`merged_at in [from, to) · n=${analytics.throughput.meta.sample_size}${analytics.throughput.meta.sample_complete ? "" : " · incomplete sample"}`}
              available={analytics.throughput.meta.available}
              reason={analytics.throughput.meta.unavailable_reason}
            />
            <MetricCard
              title="Average PR size"
              value={formatNumber(analytics.pr_size.average_lines_touched, 0)}
              detail={`Lines touched · files avg ${formatNumber(analytics.pr_size.average_changed_files, 1)}`}
              available={analytics.pr_size.meta.available}
              reason={analytics.pr_size.meta.unavailable_reason}
            />
          </div>

          <section className="detail-panel" data-testid="open-age-section">
            <h2>Open PR ageing</h2>
            <ul className="bucket-list">
              {analytics.open_pr_age.buckets.map((bucket) => (
                <li key={bucket.label}>
                  <strong>{bucket.label}</strong>
                  <span>
                    {bucket.count} total · {bucket.ready_count} ready · {bucket.draft_count} draft
                  </span>
                </li>
              ))}
            </ul>
          </section>

          <section className="detail-panel" data-testid="review-activity-section">
            <h2>Review activity</h2>
            {analytics.review_activity.meta.available ? (
              <dl className="repo-meta">
                <div>
                  <dt>Submitted reviews</dt>
                  <dd>{analytics.review_activity.submitted_review_count}</dd>
                </div>
                <div>
                  <dt>Approved</dt>
                  <dd>{analytics.review_activity.approved_review_count}</dd>
                </div>
                <div>
                  <dt>Changes requested</dt>
                  <dd>{analytics.review_activity.changes_requested_count}</dd>
                </div>
                <div>
                  <dt>Unique reviewers</dt>
                  <dd>{analytics.review_activity.unique_reviewer_count}</dd>
                </div>
              </dl>
            ) : (
              <p className="muted">{analytics.review_activity.meta.unavailable_reason}</p>
            )}
          </section>

          {analytics.review_request_wait ? (
            <section className="detail-panel" data-testid="review-request-wait-section">
              <h2>Review request waiting time</h2>
              <p className="muted">
                Matched individual reviewer requests only — not total PR wait for all reviewers.
              </p>
              {analytics.review_request_wait.meta.available ? (
                <dl className="repo-meta">
                  <div>
                    <dt>Median wait</dt>
                    <dd>{formatDurationHours(analytics.review_request_wait.median_hours)}</dd>
                  </div>
                  <div>
                    <dt>Mean wait</dt>
                    <dd>{formatDurationHours(analytics.review_request_wait.mean_hours)}</dd>
                  </div>
                  <div>
                    <dt>Matched requests</dt>
                    <dd>{analytics.review_request_wait.matched_request_count}</dd>
                  </div>
                  <div>
                    <dt>Sample</dt>
                    <dd>
                      n={analytics.review_request_wait.meta.sample_size}
                      {analytics.review_request_wait.meta.sample_complete
                        ? " · complete"
                        : " · incomplete"}
                      {analytics.review_request_wait.unmatched_review_count > 0
                        ? ` · ${analytics.review_request_wait.unmatched_review_count} unmatched`
                        : ""}
                    </dd>
                  </div>
                </dl>
              ) : (
                <p className="muted">
                  {analytics.review_request_wait.meta.unavailable_reason ||
                    "No reliable review-request matches were found."}
                </p>
              )}
            </section>
          ) : null}

          {analytics.reopen_summary ? (
            <section className="detail-panel" data-testid="reopen-summary-section">
              <h2>PR reopening</h2>
              {analytics.reopen_summary.available ? (
                <dl className="repo-meta">
                  <div>
                    <dt>PRs reopened</dt>
                    <dd>{analytics.reopen_summary.prs_reopened}</dd>
                  </div>
                  <div>
                    <dt>Total reopen events</dt>
                    <dd>{analytics.reopen_summary.total_reopen_events}</dd>
                  </div>
                  <div>
                    <dt>Sample</dt>
                    <dd>
                      n={analytics.reopen_summary.sample_size}
                      {analytics.reopen_summary.sample_complete
                        ? " · complete"
                        : " · incomplete"}
                      {analytics.reopen_summary.excluded_unavailable > 0
                        ? ` · ${analytics.reopen_summary.excluded_unavailable} unavailable`
                        : ""}
                    </dd>
                  </div>
                </dl>
              ) : (
                <p className="muted">
                  {analytics.reopen_summary.unavailable_reason ||
                    "Reopening data is unavailable."}
                </p>
              )}
            </section>
          ) : null}

          <section className="detail-panel" data-testid="supporting-pr-table">
            <h2>Supporting pull requests</h2>
            {analytics.pull_requests.length === 0 ? (
              <p className="muted">No supporting PR rows in the bounded sample.</p>
            ) : (
              <div className="table-wrap">
                <table className="analytics-table">
                  <thead>
                    <tr>
                      <th>PR</th>
                      <th>State</th>
                      <th>Open age</th>
                      <th>Cycle time</th>
                      <th>First review</th>
                      <th>Req wait</th>
                      <th>Reopens</th>
                      <th>Size</th>
                      <th>Metrics</th>
                    </tr>
                  </thead>
                  <tbody>
                    {analytics.pull_requests.map((pr) => (
                      <tr key={pr.number}>
                        <td>
                          {pr.html_url ? (
                            <a href={pr.html_url} target="_blank" rel="noreferrer">
                              #{pr.number} {pr.title}
                            </a>
                          ) : (
                            `#${pr.number} ${pr.title}`
                          )}
                          <div className="muted">{pr.user_login || "Unknown author"}</div>
                        </td>
                        <td>
                          {pr.draft ? "draft" : pr.state}
                          {pr.merged_at ? " · merged" : ""}
                        </td>
                        <td>{formatDurationHours(pr.open_age_hours)}</td>
                        <td>
                          {formatDurationHours(pr.cycle_time_hours)}
                          {pr.cycle_time_basis ? (
                            <div className="muted">{formatRowBasis(pr.cycle_time_basis, pr.cycle_time_fallback)}</div>
                          ) : null}
                        </td>
                        <td>
                          {formatDurationHours(pr.time_to_first_review_hours)}
                          {pr.time_to_first_review_basis ? (
                            <div className="muted">
                              {formatRowBasis(
                                pr.time_to_first_review_basis,
                                pr.time_to_first_review_fallback,
                              )}
                            </div>
                          ) : null}
                        </td>
                        <td>
                          {pr.review_request_data_available
                            ? formatDurationHours(pr.review_request_wait_median_hours)
                            : "Unavailable"}
                          {pr.review_request_data_available &&
                          (pr.matched_review_request_count ?? 0) > 0 ? (
                            <div className="muted">
                              matched {pr.matched_review_request_count}
                            </div>
                          ) : null}
                        </td>
                        <td>
                          {pr.reopening_data_available
                            ? String(pr.reopen_count ?? 0)
                            : "Unavailable"}
                        </td>
                        <td>
                          {pr.lines_touched === null
                            ? "Unavailable"
                            : `${pr.lines_touched} lines / ${pr.changed_files ?? "—"} files`}
                        </td>
                        <td className="muted">{pr.included_in.join(", ") || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="detail-panel" data-testid="analytics-meta">
            <h2>Data quality</h2>
            <dl className="repo-meta">
              <div>
                <dt>Freshness</dt>
                <dd>{analytics.data_freshness}</dd>
              </div>
              <div>
                <dt>As of (UTC)</dt>
                <dd>{new Date(analytics.as_of).toISOString()}</dd>
              </div>
              <div>
                <dt>Range</dt>
                <dd>
                  [{new Date(analytics.range_from).toISOString()},{" "}
                  {new Date(analytics.range_to).toISOString()})
                </dd>
              </div>
              <div>
                <dt>GitHub requests used</dt>
                <dd>{analytics.limits.github_requests_used}</dd>
              </div>
              <div>
                <dt>Truncated</dt>
                <dd>{analytics.limits.truncated ? "Yes" : "No"}</dd>
              </div>
              {analytics.timeline_enrichment ? (
                <>
                  <div data-testid="timeline-enrichment-status">
                    <dt>Timeline PRs enriched</dt>
                    <dd>
                      {analytics.timeline_enrichment.prs_succeeded}/
                      {analytics.timeline_enrichment.prs_attempted}
                      {analytics.timeline_enrichment.complete ? "" : " (incomplete)"}
                    </dd>
                  </div>
                  <div>
                    <dt>Timeline failures</dt>
                    <dd>{analytics.timeline_enrichment.prs_failed}</dd>
                  </div>
                  <div>
                    <dt>Timeline pages capped</dt>
                    <dd>
                      {analytics.timeline_enrichment.pages_capped > 0
                        ? `Yes (${analytics.timeline_enrichment.pages_capped})`
                        : "No"}
                    </dd>
                  </div>
                </>
              ) : null}
            </dl>
            {analytics.warnings.length > 0 ? (
              <ul className="warning-list">
                {analytics.warnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            ) : null}
          </section>
        </>
      ) : null}
    </section>
  );
}
