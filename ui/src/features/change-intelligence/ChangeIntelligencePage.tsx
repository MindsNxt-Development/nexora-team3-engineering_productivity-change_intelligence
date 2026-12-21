import { useEffect, useMemo, type MouseEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";

import { LoadingButtonContent, RefreshIndicator, Spinner } from "@/components/common/Loading";
import {
  ALL,
  PAGE_SIZE,
  analysisStateOf,
  filterPullRequests,
  hierarchyOptions,
  LIST_PATH,
  listPath,
  listStateFromParams,
  listStateToParams,
  pageCount,
  pageItems,
  readinessPercent,
  reportPath,
  sanitizeSelection,
  summarizeReadiness,
  type HierarchySelection,
  type ListState,
  type ReportLocationState,
} from "@/features/change-intelligence/changeIntelligenceDashboard";
import { fileCount, formatScore } from "@/features/change-intelligence/reportText";
import { AnalysisStateBadge, StatusBadge } from "@/features/change-intelligence/reportUi";
import { useChangeIntelligenceDashboard } from "@/features/change-intelligence/useChangeIntelligenceDashboard";
import type { ChangeIntelligenceDataMode } from "@/services/changeIntelligenceApi";
import type { PocPullRequest } from "@/types/changeIntelligence";

const KPI_CARDS = [
  { key: "total", label: "Total PRs", tone: "total" },
  { key: "ready", label: "Ready", tone: "ready" },
  { key: "conditionally_ready", label: "Conditionally Ready", tone: "conditional" },
  { key: "not_ready", label: "Not Ready", tone: "blocked" },
  { key: "insufficient_evidence", label: "Insufficient Evidence", tone: "evidence" },
  { key: "not_analysed", label: "Not Analysed", tone: "pending" },
] as const;

function parseDataMode(raw: string | null): ChangeIntelligenceDataMode | null {
  return raw === "mock" || raw === "hybrid" ? raw : null;
}

function matchRepository(
  requested: string | null | undefined,
  options: string[],
): string | null {
  const candidate = (requested ?? "").trim();
  if (!candidate) {
    return null;
  }
  return (
    options.find((name) => name.toLowerCase() === candidate.toLowerCase()) ?? candidate
  );
}

function preserveDashboardParams(
  params: URLSearchParams,
  current: URLSearchParams,
): URLSearchParams {
  const mode = parseDataMode(current.get("mode"));
  if (mode) {
    params.set("mode", mode);
  }
  const repository = current.get("repository");
  if (repository) {
    params.set("repository", repository);
  }
  return params;
}

export function ChangeIntelligencePage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const listState = useMemo(() => listStateFromParams(searchParams), [searchParams]);
  const { selection, query, page } = listState;
  const repositoryFilter = searchParams.get("repository");
  // UI always selects an explicit mode so list/report share one cache key and
  // the API override is used (process CI_DATA_MODE stays the omit-fallback).
  const activeDataMode: ChangeIntelligenceDataMode =
    parseDataMode(searchParams.get("mode")) ?? "hybrid";
  const { dashboard, loading, refreshing, error, load } = useChangeIntelligenceDashboard({
    repository: repositoryFilter,
    pullRequest: null,
    dataMode: activeDataMode,
  });
  const repositoryOptions = dashboard?.selection
    ? dashboard.selection.available_repositories.length
      ? dashboard.selection.available_repositories
      : ([dashboard.selection.repository].filter(Boolean) as string[])
    : [];
  const selectedRepository =
    matchRepository(repositoryFilter, repositoryOptions) ??
    matchRepository(dashboard?.selection?.repository, repositoryOptions) ??
    repositoryFilter ??
    dashboard?.selection?.repository ??
    null;

  useEffect(() => {
    if (!searchParams.has("pull_request")) {
      return;
    }
    const next = new URLSearchParams(searchParams);
    next.delete("pull_request");
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams]);

  const items = dashboard?.pull_requests ?? [];
  const activeSelection = useMemo(() => sanitizeSelection(items, selection), [items, selection]);
  const options = useMemo(
    () => hierarchyOptions(items, activeSelection),
    [items, activeSelection],
  );
  const visible = useMemo(
    () => filterPullRequests(items, activeSelection, query),
    [items, activeSelection, query],
  );
  const counts = useMemo(() => summarizeReadiness(visible), [visible]);
  const unassigned = useMemo(() => items.filter((item) => !item.team_id).length, [items]);
  const pages = pageCount(visible.length);
  const safePage = Math.min(page, pages);
  const rows = pageItems(visible, safePage);

  function updateList(next: Partial<ListState>) {
    setSearchParams(
      preserveDashboardParams(listStateToParams({ ...listState, ...next }), searchParams),
      { replace: true },
    );
  }

  function updateSelection(next: HierarchySelection) {
    updateList({ selection: sanitizeSelection(items, next), page: 1 });
  }

  function setDataMode(mode: ChangeIntelligenceDataMode) {
    const next = new URLSearchParams(searchParams);
    next.set("mode", mode);
    // Repository catalogues differ by mode — reset selection filters.
    next.delete("repository");
    next.delete("pull_request");
    next.delete("page");
    setSearchParams(next, { replace: true });
  }

  function reportLocation(pullRequestNumber: number) {
    return reportPath(pullRequestNumber, {
      mode: activeDataMode,
      repository: selectedRepository,
    });
  }

  function openReport(row: PocPullRequest) {
    const returnPath = listPath({
      mode: activeDataMode,
      repository: selectedRepository,
      search: location.search,
    });
    const state: ReportLocationState = {
      fromList: returnPath.startsWith(LIST_PATH) ? returnPath.slice(LIST_PATH.length) : "",
    };
    navigate(reportLocation(row.pull_request_number), { state });
  }

  return (
    <section className="ci-mapping-page cid-page" data-testid="change-intelligence-page">
      <header className="cid-dashboard-header" data-testid="ci-dashboard-header">
        <div className="cid-dashboard-header-copy">
          <p className="eyebrow" data-testid="ci-breadcrumb">
            <Link to="/engineering-metrics">Engineering Productivity</Link>
            <span aria-hidden="true"> / </span>
            Change Intelligence
          </p>
          <h1>Change Intelligence</h1>
          <p className="muted">AI-assisted change analysis for pull requests.</p>
        </div>
        <div className="ci-header-actions">
          <RefreshIndicator active={refreshing} />
          <button
            type="button"
            className="button"
            data-testid="ci-refresh"
            disabled={loading || refreshing}
            onClick={() => void load({ refresh: true })}
          >
            <LoadingButtonContent loading={refreshing} loadingLabel="Refreshing">
              Refresh
            </LoadingButtonContent>
          </button>
        </div>
      </header>

      <div className="cid-repo-filters" data-testid="repository-pr-filters">
        <label className="field cid-repo-filter">
          <span>Data mode</span>
          <select
            data-testid="filter-data-mode"
            aria-label="Data mode"
            value={activeDataMode}
            onChange={(event) => setDataMode(event.target.value as ChangeIntelligenceDataMode)}
          >
            <option value="mock">Mock POC</option>
            <option value="hybrid">Hybrid (Live GitHub)</option>
          </select>
        </label>
        {dashboard?.selection ? (
          <>
            <label className="field cid-repo-filter">
              <span>Repository</span>
              <select
                data-testid="filter-repository"
                aria-label="Repository"
                value={selectedRepository ?? ""}
                onChange={(event) => {
                  const next = new URLSearchParams(searchParams);
                  const value = event.target.value;
                  if (value) next.set("repository", value);
                  else next.delete("repository");
                  next.delete("pull_request");
                  next.delete("page");
                  if (activeDataMode) next.set("mode", activeDataMode);
                  setSearchParams(next, { replace: true });
                }}
              >
                {repositoryOptions.map((name) => (
                  <option key={name} value={name} title={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
          </>
        ) : (
          <div className="cid-repo-filter cid-repo-filter-placeholder" aria-hidden="true" />
        )}
      </div>
      <p className="cid-mode-active" data-testid="active-data-mode">
        Active mode:{" "}
        <strong>{activeDataMode === "hybrid" ? "Hybrid (Live GitHub)" : "Mock POC"}</strong>
      </p>

      <div className="insights-filters ci-filters" data-testid="hierarchy-filters">
        <Filter
          testId="filter-organization"
          label="Organisation"
          allLabel="All Organisations"
          value={activeSelection.organization}
          options={options.organizations}
          onChange={(organization) => updateSelection({ ...activeSelection, organization })}
        />
        <Filter
          testId="filter-team"
          label="Team"
          allLabel="All Teams"
          value={activeSelection.team}
          options={options.teams}
          onChange={(team) => updateSelection({ ...activeSelection, team })}
        />
        <Filter
          testId="filter-project"
          label="Project"
          allLabel="All Projects"
          value={activeSelection.project}
          options={options.projects}
          onChange={(project) => updateSelection({ ...activeSelection, project })}
        />
        <Filter
          testId="filter-employee"
          label="Employee"
          allLabel="All Employees"
          value={activeSelection.employee}
          options={options.employees}
          onChange={(employee) => updateSelection({ ...activeSelection, employee })}
        />
      </div>
      {unassigned > 0 ? (
        <p className="cid-note" data-testid="team-limitation">
          {unassigned === 1
            ? "1 pull request has no organisation, team, project, or employee because no task is linked to it."
            : `${unassigned} pull requests have no organisation, team, project, or employee because no task is linked to them.`}{" "}
          {unassigned === 1 ? "It appears" : "They appear"} only when the filters are set to All.
        </p>
      ) : null}

      {error ? (
        <div className="ci-error-banner" data-testid="ci-error">
          <p className="error-text">{error}</p>
          <button type="button" className="button" onClick={() => void load()}>
            Try again
          </button>
        </div>
      ) : null}

      <div className="cid-kpis" data-testid="kpi-cards">
        {KPI_CARDS.map((card) => {
          const value = counts[card.key];
          const percent = card.key === "total" ? null : readinessPercent(value, counts.total);
          return (
            <article key={card.key} className={`cid-kpi cid-kpi-${card.tone}`} data-testid={`kpi-${card.key}`}>
              <span>{card.label}</span>
              <strong>{loading && !dashboard ? "—" : value}</strong>
              <small>
                {card.key === "total" || loading && !dashboard
                  ? "In the current scope"
                  : `${percent}% of ${counts.total}`}
              </small>
            </article>
          );
        })}
      </div>

      {loading && !dashboard ? (
        <div className="cid-loading" data-testid="ci-loading">
          <Spinner />
          <p>Loading pull requests for the selected repository.</p>
        </div>
      ) : (
        <section className="cid-list" aria-label="Pull requests" data-testid="pr-list">
          <header className="cid-list-head">
            <h2>Pull Requests ({visible.length})</h2>
            <input
              data-testid="pr-search"
              aria-label="Search pull requests"
              placeholder="Search title, number, author, or task"
              value={query}
              onChange={(event) => updateList({ query: event.target.value, page: 1 })}
            />
          </header>
          {visible.length === 0 ? (
            <p className="cid-empty" data-testid="empty-results">
              {items.length === 0
                ? "No open or merged pull requests are available for this repository. Closed, unmerged pull requests are excluded."
                : "No pull requests match the current organisation, team, project, employee, and search filters."}
            </p>
          ) : (
            <div className="table-wrap">
              <table className="analytics-table cid-table">
                <thead>
                  <tr>
                    <th>PR</th>
                    <th>Title</th>
                    <th>Branch</th>
                    <th>Organisation</th>
                    <th>Team</th>
                    <th>Project</th>
                    <th>Employee</th>
                    <th>Changes</th>
                    <th>Analysis</th>
                    <th>Risk</th>
                    <th>Readiness</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <PullRequestRow
                      key={row.id}
                      row={row}
                      reportHref={reportLocation(row.pull_request_number)}
                      onOpen={() => openReport(row)}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {visible.length > PAGE_SIZE ? (
            <div className="cid-pager">
              <button
                type="button"
                className="button secondary"
                disabled={safePage <= 1}
                onClick={() => updateList({ page: safePage - 1 })}
              >
                Previous
              </button>
              <span>
                Page {safePage} of {pages}
              </span>
              <button
                type="button"
                className="button secondary"
                disabled={safePage >= pages}
                onClick={() => updateList({ page: safePage + 1 })}
              >
                Next
              </button>
            </div>
          ) : null}
        </section>
      )}
    </section>
  );
}

function Filter({
  testId,
  label,
  allLabel,
  value,
  options,
  onChange,
}: {
  testId: string;
  label: string;
  allLabel: string;
  value: string;
  options: { id: string; name: string }[];
  onChange: (value: string) => void;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <select
        data-testid={testId}
        aria-label={label}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value={ALL}>{allLabel}</option>
        {options.map((option) => (
          <option key={option.id} value={option.id}>
            {option.name}
          </option>
        ))}
      </select>
    </label>
  );
}

function PullRequestRow({
  row,
  onOpen,
  reportHref,
}: {
  row: PocPullRequest;
  onOpen: () => void;
  reportHref: string;
}) {
  function openFromLink(event: MouseEvent<HTMLAnchorElement>) {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) {
      event.stopPropagation();
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    onOpen();
  }

  const analysisState = analysisStateOf(row);
  // Failed reanalyses keep the last good result, so a failed row may still carry readiness.
  const hasResult =
    analysisState === "analysed" ||
    analysisState === "merged" ||
    (analysisState === "failed" && row.readiness_status !== null);

  return (
    <tr data-testid={`pr-row-${row.pull_request_number}`} onClick={onOpen}>
      <td>
        <Link
          to={reportHref}
          className="cid-pr-link"
          aria-label={`Open the report for pull request #${row.pull_request_number}`}
          onClick={openFromLink}
        >
          #{row.pull_request_number}
        </Link>
      </td>
      <td>
        <span className="cid-row-title">{row.title}</span>
        <small className="cid-row-sub">
          {row.repository_name} · {row.author ?? "Unknown author"}
        </small>
      </td>
      <td className="cid-row-branch" data-testid="pr-row-branch">
        {row.source_branch ? (
          <code title={row.source_branch}>{row.source_branch}</code>
        ) : (
          <span>Not supplied</span>
        )}
        <small className="cid-row-sub">
          {row.head_revision ? (
            <code title={row.head_revision}>{row.head_revision.slice(0, 12)}</code>
          ) : (
            "Head commit not supplied"
          )}
        </small>
      </td>
      <td>{row.organization_name ?? "Not supplied"}</td>
      <td>{row.team_name ?? "Not supplied"}</td>
      <td>{row.project_name ?? "Not supplied"}</td>
      <td>{row.employee_name ?? "Not supplied"}</td>
      <td className="cid-lines">
        {fileCount(row.files_changed)}{" "}
        <span className="cid-add">+{row.lines_added}</span>{" "}
        <span className="cid-del">−{row.lines_deleted}</span>
      </td>
      <td data-testid="pr-row-analysis">
        <AnalysisStateBadge state={analysisState} />
      </td>
      {hasResult ? (
        <>
          <td>
            <StatusBadge kind="risk" value={row.risk_level} />
            {row.risk_score === null ? null : <small className="cid-row-sub">{formatScore(row.risk_score)}</small>}
          </td>
          <td>
            <StatusBadge kind="readiness" value={row.readiness_status} />
          </td>
        </>
      ) : (
        <>
          <td className="muted">—</td>
          <td className="muted" data-testid="pr-row-readiness-pending">
            —
          </td>
        </>
      )}
    </tr>
  );
}
