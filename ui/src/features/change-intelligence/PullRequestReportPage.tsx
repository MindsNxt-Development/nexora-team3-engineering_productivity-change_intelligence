import { Fragment, useMemo, useState, type MouseEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { LoadingButtonContent, Spinner } from "@/components/common/Loading";
import {
  analysisStateOf,
  findPullRequest,
  listPath,
  type ReportLocationState,
} from "@/features/change-intelligence/changeIntelligenceDashboard";
import {
  formatAnalysisDateTime,
  formatDateTime,
} from "@/features/change-intelligence/mappingReviewUtils";
import {
  changeSummaryParts,
  directScopeEvidenceItems,
  evidenceLineRange,
  evidenceOriginLabel,
  evidenceSourceUrl,
  evidenceSymbolName,
  fileChangeNotes,
  fileCount,
  impactStatusLabel,
  impactSummary,
  analysisFailureReason,
  primaryScopeDecision,
  primaryScopeLabel,
  readableFor,
  formatScore,
  riskFactors,
  riskLabel,
  scopeAcceptanceCriteria,
  scopeAnswerBanner,
  scopeFulfilmentCounters,
  semanticFulfilmentLabel,
  symbolChangeSummary,
  summarizeRecommendation,
  type FileChangeNote,
  type Readable,
} from "@/features/change-intelligence/reportText";
import {
  AnalysisStateBadge,
  Callout,
  Chip,
  Facts,
  Stat,
  StatusBadge,
  executionTone,
  priorityTone,
  scopeTone,
  sentence,
  text,
} from "@/features/change-intelligence/reportUi";
import { useChangeIntelligenceDashboard } from "@/features/change-intelligence/useChangeIntelligenceDashboard";
import type {
  PocDashboardResponse,
  PocPullRequest,
  PocSemanticEvidenceItemView,
  PocSemanticRequirementView,
} from "@/types/changeIntelligence";

const MAX_READINESS_HIGHLIGHTS = 3;

const SECTIONS = [
  { id: "overview", label: "Overview" },
  { id: "task", label: "Task" },
  { id: "code", label: "Code" },
  { id: "scope", label: "Scope" },
  { id: "cross-task", label: "Other tasks" },
  { id: "impact", label: "Impact" },
  { id: "risk", label: "Risk" },
  { id: "tests", label: "Tests" },
  { id: "validation", label: "Validation" },
  { id: "readiness", label: "Readiness" },
] as const;

interface SectionProps {
  pullRequest: PocPullRequest;
  readable: Readable;
}

export function PullRequestReportPage() {
  const { prNumber } = useParams();
  const [searchParams] = useSearchParams();
  const urlMode = searchParams.get("mode");
  const dataMode = urlMode === "mock" ? "mock" : "hybrid";
  const routePullRequest = prNumber && /^\d+$/.test(prNumber) ? Number(prNumber) : null;
  // The report requests only the routed PR, so Analyse and Refresh never touch
  // any other pull request in the repository.
  const { dashboard, loading, refreshing, analysing, error, load } =
    useChangeIntelligenceDashboard({
      dataMode,
      repository: searchParams.get("repository"),
      pullRequest: routePullRequest,
      taskId: searchParams.get("task_id"),
    });
  const pullRequest = dashboard ? findPullRequest(dashboard.pull_requests, prNumber) : null;
  const busy = loading || refreshing || analysing;

  return (
    <section className="ci-mapping-page cid-page cid-report" data-testid="pr-report-page">
      <header className="cid-report-top">
        <BackToList />
        <p className="eyebrow" data-testid="ci-breadcrumb">
          <Link to="/engineering-metrics">Engineering Productivity</Link>
          <span aria-hidden="true"> / </span>
          <Link
            to={listPath({
              mode: dataMode,
              repository: searchParams.get("repository"),
            })}
          >
            Change Intelligence
          </Link>
          <span aria-hidden="true"> / </span>
          PR #{prNumber}
        </p>
      </header>

      {error ? (
        <div className="ci-error-banner" data-testid="ci-error">
          <p className="error-text">{error}</p>
          <button type="button" className="button" onClick={() => void load()}>
            Try again
          </button>
        </div>
      ) : null}

      {loading && !dashboard ? (
        <div className="cid-loading" data-testid="ci-loading">
          <Spinner />
          <p>Loading the change analysis for pull request #{prNumber}.</p>
        </div>
      ) : null}

      {dashboard && !pullRequest ? (
        <div className="cid-rsec" data-testid="pr-not-found">
          <h2>Pull request #{prNumber} was not found</h2>
          <p className="cid-note">
            It is not part of the current Change Intelligence analysis. Return to the pull request
            list to choose another one.
          </p>
        </div>
      ) : null}

      {pullRequest && hasAnalysisResult(pullRequest) ? (
        <AnalysisActions
          pullRequest={pullRequest}
          busy={busy}
          working={refreshing || analysing}
          onRefresh={() => void load({ refresh: true })}
        />
      ) : null}
      {pullRequest && hasAnalysisResult(pullRequest) ? (
        <Report
          pullRequest={pullRequest}
          dashboard={dashboard}
          onRetry={() => void load({ analyse: true })}
        />
      ) : null}
      {pullRequest && !hasAnalysisResult(pullRequest) ? (
        <PendingAnalysis
          pullRequest={pullRequest}
          busy={busy}
          working={refreshing || analysing}
          onAnalyse={() => void load({ analyse: true })}
        />
      ) : null}
    </section>
  );
}

/** Not-analysed and stale rows carry PR metadata only; there is no report to show. */
function hasAnalysisResult(pullRequest: PocPullRequest): boolean {
  const state = analysisStateOf(pullRequest);
  return state !== "not_analysed" && state !== "stale";
}

function shortSha(sha: string | null | undefined): string {
  return sha ? sha.slice(0, 12) : "unknown";
}

function AnalysisActions({
  pullRequest,
  busy,
  working,
  onRefresh,
}: {
  pullRequest: PocPullRequest;
  busy: boolean;
  working: boolean;
  onRefresh: () => void;
}) {
  const state = analysisStateOf(pullRequest);
  if (state === "merged") {
    return null;
  }
  return (
    <div className="cid-analysis-actions" data-testid="analysis-actions">
      <AnalysisStateBadge state={state} />
      <button
        type="button"
        className="button secondary"
        data-testid="reanalyse-pr"
        disabled={busy}
        onClick={onRefresh}
      >
        <LoadingButtonContent loading={working} loadingLabel="Analysing">
          Refresh analysis
        </LoadingButtonContent>
      </button>
    </div>
  );
}

function PendingAnalysis({
  pullRequest,
  busy,
  working,
  onAnalyse,
}: {
  pullRequest: PocPullRequest;
  busy: boolean;
  working: boolean;
  onAnalyse: () => void;
}) {
  const state = analysisStateOf(pullRequest);
  const stale = state === "stale";
  return (
    <article className="cid-report-body" data-testid="pr-pending-analysis">
      <section className="cid-rsec">
        <div className="cid-analysis-actions">
          <AnalysisStateBadge state={state} />
        </div>
        <div className="cid-overview-title">
          <p className="cid-kicker">
            {pullRequest.repository_name} · #{pullRequest.pull_request_number}
          </p>
          <h1 data-testid="pr-report-title">{pullRequest.title}</h1>
          <p className="cid-note">
            {text(pullRequest.author)} wants to merge <code>{text(pullRequest.source_branch)}</code>{" "}
            into <code>{text(pullRequest.target_branch)}</code> · {sentence(pullRequest.state)} ·
            opened {formatDateTime(pullRequest.created_at)}
          </p>
        </div>
        <div className="cid-stats">
          <Stat
            label="Files changed"
            value={
              <>
                {pullRequest.files_changed}{" "}
                <small>
                  +{pullRequest.lines_added} / −{pullRequest.lines_deleted}
                </small>
              </>
            }
          />
          <Stat label="Head commit" value={shortSha(pullRequest.head_revision)} />
        </div>
        {stale ? (
          <p className="cid-note" data-testid="pending-analysis-message">
            The pull request head moved from <code>{shortSha(pullRequest.analysed_head_revision)}</code>{" "}
            to <code>{shortSha(pullRequest.head_revision)}</code> after the last analysis (
            {formatAnalysisDateTime(pullRequest.last_run_at)}). That result no longer describes the
            current changes. Reanalyse to assess them.
          </p>
        ) : (
          <p className="cid-note" data-testid="pending-analysis-message">
            This pull request has not been analysed yet. Analysis runs only when you request it, and
            only for this pull request.
          </p>
        )}
        <button
          type="button"
          className="button"
          data-testid="pending-analyse"
          disabled={busy}
          onClick={onAnalyse}
        >
          <LoadingButtonContent loading={working} loadingLabel="Analysing">
            {stale ? "Reanalyse" : "Analyse"}
          </LoadingButtonContent>
        </button>
      </section>
    </article>
  );
}

function BackToList() {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const fromList = (location.state as ReportLocationState | null)?.fromList;
  const urlMode = searchParams.get("mode");
  const fallback = listPath({
    mode: urlMode === "mock" || urlMode === "hybrid" ? urlMode : null,
    repository: searchParams.get("repository"),
  });

  function onClick(event: MouseEvent<HTMLAnchorElement>) {
    if (fromList !== undefined) {
      event.preventDefault();
      navigate(-1);
    }
  }

  return (
    <Link
      to={fromList !== undefined ? listPath({ search: fromList }) : fallback}
      className="button secondary cid-back"
      data-testid="back-to-list"
      onClick={onClick}
    >
      ← Back to Pull Requests
    </Link>
  );
}

function Report({
  pullRequest,
  dashboard,
  onRetry,
}: {
  pullRequest: PocPullRequest;
  dashboard: PocDashboardResponse | null;
  onRetry: () => void;
}) {
  const readable = useMemo(() => readableFor(pullRequest), [pullRequest]);
  const props = { pullRequest, readable };
  const failureReason = analysisFailureReason(pullRequest.scope.semantic);
  const failed = primaryScopeDecision(pullRequest.scope.semantic) === "analysis_failed";
  return (
    <article className="cid-report-body" data-testid="pr-report">
      {dashboard?.latest_refresh_failed ? (
        <div className="ci-error-banner" data-testid="refresh-failed-banner">
          <p>
            Latest refresh failed
            {dashboard.latest_refresh_failure_reason
              ? ` — ${dashboard.latest_refresh_failure_reason}`
              : ""}
            . Showing the last successful result
            {pullRequest.last_run_at ? ` from ${formatAnalysisDateTime(pullRequest.last_run_at)}` : ""}.
          </p>
          <button type="button" className="button" data-testid="analysis-retry" onClick={onRetry}>
            Retry
          </button>
        </div>
      ) : null}
      {failed ? (
        <div className="ci-error-banner" data-testid="analysis-failed-banner">
          <p>{primaryScopeLabel("analysis_failed", failureReason)}</p>
          <button type="button" className="button" data-testid="analysis-retry" onClick={onRetry}>
            Retry
          </button>
        </div>
      ) : null}
      <Overview {...props} />
      <nav className="cid-jump" aria-label="Report sections">
        {SECTIONS.map((section) => (
          <button
            key={section.id}
            type="button"
            onClick={() => document.getElementById(`ci-${section.id}`)?.scrollIntoView?.({ behavior: "smooth" })}
          >
            {section.label}
          </button>
        ))}
      </nav>
      <TaskSection {...props} />
      <CodeSection {...props} />
      <ScopeSection {...props} />
      <CrossTaskSection {...props} />
      <ImpactSection {...props} />
      <RiskSection {...props} />
      <TestsSection {...props} />
      <ValidationSection {...props} />
      <ReadinessSection {...props} />
    </article>
  );
}

function ReportSection({
  id,
  title,
  status,
  children,
}: {
  id: (typeof SECTIONS)[number]["id"];
  title: string;
  status?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section
      id={`ci-${id}`}
      className="cid-rsec"
      data-testid={`report-section-${id}`}
      aria-labelledby={`ci-${id}-title`}
    >
      <header className="cid-rsec-head">
        <h2 id={`ci-${id}-title`}>{title}</h2>
        <div className="cid-rsec-status">
          {status}
        </div>
      </header>
      {children}
    </section>
  );
}

function Overview({ pullRequest }: SectionProps) {
  const checks = pullRequest.validation.checks;
  const passed = checks.filter((check) => check.observed_result === "passed").length;
  const failed = checks.filter((check) => check.observed_result === "failed").length;
  return (
    <ReportSection
      id="overview"
      title="PR Overview"
      status={
        <>
          <StatusBadge kind="readiness" value={pullRequest.readiness_status} />
          <StatusBadge kind="risk" value={pullRequest.risk_level} />
        </>
      }
    >
      <div className="cid-overview-title">
        <p className="cid-kicker">
          {pullRequest.repository_name} · #{pullRequest.pull_request_number}
        </p>
        <h1 data-testid="pr-report-title">{pullRequest.title}</h1>
        <p className="cid-note">
          {text(pullRequest.author)} wants to merge <code>{text(pullRequest.source_branch)}</code> into{" "}
          <code>{text(pullRequest.target_branch)}</code> · {sentence(pullRequest.state)} · opened{" "}
          {formatDateTime(pullRequest.created_at)}
        </p>
      </div>
      <div className="cid-stats">
        <Stat
          label="Files changed"
          value={
            <>
              {pullRequest.files_changed}{" "}
              <small>
                +{pullRequest.lines_added} / −{pullRequest.lines_deleted}
              </small>
            </>
          }
        />
        <Stat
          label="Risk score"
          value={pullRequest.risk_score === null ? "Not scored" : formatScore(pullRequest.risk_score)}
        />
        <Stat
          label="Scope"
          value={primaryScopeLabel(
            primaryScopeDecision(pullRequest.scope.semantic),
            analysisFailureReason(pullRequest.scope.semantic),
          )}
          tone={scopeTone(primaryScopeDecision(pullRequest.scope.semantic))}
        />
        <Stat label="Recommended tests" value={pullRequest.tests.length} />
        <Stat
          label="CI checks"
          value={checks.length === 0 ? "None" : `${passed}/${checks.length} passed`}
          tone={failed > 0 ? "bad" : undefined}
        />
        <Stat
          label="Blockers"
          value={pullRequest.readiness.blockers.length}
          tone={pullRequest.readiness.blockers.length > 0 ? "bad" : undefined}
        />
      </div>
      <Facts
        rows={[
          ["Organisation", pullRequest.organization_name],
          ["Team", pullRequest.team_name],
          ["Project", pullRequest.project_name],
          ["Employee", pullRequest.employee_name],
          ["Head commit", pullRequest.head_revision ? pullRequest.head_revision.slice(0, 12) : null],
          ["Last analyzed", formatAnalysisDateTime(pullRequest.last_run_at)],
          ["Report snapshot generated", formatAnalysisDateTime(pullRequest.report_generated_at)],
        ]}
      />
    </ReportSection>
  );
}

function TaskSection({ pullRequest, readable }: SectionProps) {
  const task = pullRequest.task;
  const linked = Boolean(task.title || task.task_id);
  return (
    <ReportSection
      id="task"
      title="Task Understanding"
      status={<Chip tone={linked ? "good" : "warn"}>{linked ? "Task linked" : "No task linked"}</Chip>}
    >
      {linked ? (
        <dl className="cid-task" data-testid="task-details">
          <div>
            <dt>Task</dt>
            <dd>{task.title ?? "Title not supplied"}</dd>
          </div>
          <div>
            <dt>Description</dt>
            <dd>{task.description ?? "No description was supplied."}</dd>
          </div>
        </dl>
      ) : (
        <Callout tone="warn" title="No task is linked to this pull request">
          <p>
            {readable(task.mapping_explanation) || "No task mapping was supplied."} Task
            understanding and scope validation need a linked task.
          </p>
        </Callout>
      )}
    </ReportSection>
  );
}

function CodeSection({ pullRequest, readable }: SectionProps) {
  const notes = fileChangeNotes(pullRequest);
  const symbolsByPath = new Map(
    pullRequest.scope.files.map((file) => [file.path, file.changed_symbols] as const),
  );
  const summary = changeSummaryParts(pullRequest.change_summary);
  return (
    <ReportSection
      id="code"
      title="Code Changes"
      status={<Chip>{fileCount(pullRequest.files.length)}</Chip>}
    >
      {summary ? (
        <div className="cid-chips" data-testid="change-summary">
          {summary.map((part) => (
            <Chip key={part}>{part}</Chip>
          ))}
        </div>
      ) : pullRequest.change_summary ? (
        <p className="cid-note" data-testid="change-summary">
          {readable(pullRequest.change_summary)}
        </p>
      ) : null}
      {pullRequest.files.length === 0 ? (
        <p className="cid-note">No changed files were supplied for this pull request.</p>
      ) : (
        <div className="table-wrap">
          <table className="analytics-table cid-compact-table">
            <thead>
              <tr>
                <th>File</th>
                <th>Change</th>
                <th>Lines</th>
                <th>What changed</th>
              </tr>
            </thead>
            <tbody>
              {pullRequest.files.map((file) => (
                <tr key={file.path} data-testid="changed-file">
                  <td>
                    <code>{file.path}</code>
                  </td>
                  <td>
                    <Chip tone={file.change_type === "deleted" ? "warn" : "neutral"}>
                      {sentence(file.change_type)}
                    </Chip>
                  </td>
                  <td className="cid-lines">
                    <span className="cid-add">+{file.additions}</span>{" "}
                    <span className="cid-del">−{file.deletions}</span>
                  </td>
                  <td>
                    <FileNote
                      note={notes.get(file.path)}
                      symbols={symbolsByPath.get(file.path) ?? []}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </ReportSection>
  );
}

function CodeList({ items }: { items: string[] }) {
  return (
    <>
      {items.map((item, index) => (
        <Fragment key={item}>
          {index > 0 ? ", " : null}
          <code>{item}</code>
        </Fragment>
      ))}
    </>
  );
}

function FileNote({
  note,
  symbols,
}: {
  note: FileChangeNote | undefined;
  symbols: Array<{ name: string; kind?: string; change: string }>;
}) {
  const summary = symbolChangeSummary(symbols);
  const fallbackNames = !summary && note && note.components.length > 0 ? note.components : [];
  const usedBy = note?.usedBy ?? [];
  if (!summary && fallbackNames.length === 0 && usedBy.length === 0) {
    return <span className="cid-note">No symbol-level detail</span>;
  }
  return (
    <span className="cid-file-note">
      {summary ? summary : null}
      {!summary && fallbackNames.length > 0 ? (
        <>
          Changed <CodeList items={fallbackNames} />
        </>
      ) : null}
      {(summary || fallbackNames.length > 0) && usedBy.length > 0 ? " · " : null}
      {usedBy.length > 0 ? (
        <>
          {summary || fallbackNames.length > 0 ? "used by " : "Used by "}
          <CodeList items={usedBy} />
        </>
      ) : null}
    </span>
  );
}

function ScopeSection({ pullRequest }: SectionProps) {
  const semantic = pullRequest.scope.semantic;
  const decision = primaryScopeDecision(semantic);
  const decisionLabel = primaryScopeLabel(
    decision,
    analysisFailureReason(semantic),
  );
  const counters = scopeFulfilmentCounters(semantic);
  const criteria = scopeAcceptanceCriteria(semantic);
  const banner = scopeAnswerBanner(semantic, counters, pullRequest.target_branch);
  const total = counters.total;
  const open = Math.max(0, total - counters.implemented_in_pr - counters.already_implemented - counters.partially);

  return (
    <section
      id="ci-scope"
      className="cid-rsec cid-scope-dashboard"
      data-testid="report-section-scope"
      aria-labelledby="ci-scope-title"
    >
      <header className="cid-scope-dashboard-head">
        <div className="cid-scope-dashboard-copy">
          <h2 id="ci-scope-title">
            <ScopeTargetIcon />
            Scope Validation
          </h2>
          <p className="cid-scope-dashboard-explanation" data-testid="scope-answer-banner">
            {banner.headline}
          </p>
        </div>
        <span
          className={`cid-scope-decision cid-scope-decision-${decision ?? "unknown"}`}
          data-testid="scope-decision-badge"
        >
          <ScopeDecisionIcon decision={decision} />
          {decisionLabel}
        </span>
      </header>

      <div className="cid-scope-validation" data-testid="semantic-scope">
        <div className="cid-scope-overall" data-testid="scope-overall">
          <p className="cid-scope-completion-line" data-testid="scope-completion-line">
            {banner.detail}
          </p>
          <div className="cid-scope-metrics" data-testid="scope-criterion-counts">
            <div className="cid-scope-metric cid-scope-metric-good">
              <span className="cid-scope-metric-icon" aria-hidden="true">
                <ScopeCheckIcon />
              </span>
              <strong>
                {counters.satisfied} / {counters.total}
              </strong>
              <span>Acceptance criteria satisfied</span>
            </div>
            <div className="cid-scope-metric cid-scope-metric-good">
              <span className="cid-scope-metric-icon" aria-hidden="true">
                <ScopeCodeIcon />
              </span>
              <strong>{counters.implemented_in_pr}</strong>
              <span>Implemented in PR</span>
            </div>
            <div className="cid-scope-metric cid-scope-metric-info">
              <span className="cid-scope-metric-icon" aria-hidden="true">
                <ScopeNeutralIcon />
              </span>
              <strong>{counters.partially}</strong>
              <span>Partially implemented</span>
            </div>
            <div className="cid-scope-metric cid-scope-metric-info">
              <span className="cid-scope-metric-icon" aria-hidden="true">
                <ScopeStackIcon />
              </span>
              <strong>{counters.already_implemented}</strong>
              <span>Already implemented</span>
            </div>
            <div className="cid-scope-metric cid-scope-metric-neutral">
              <span className="cid-scope-metric-icon" aria-hidden="true">
                <ScopeNeutralIcon />
              </span>
              <strong>{counters.not_completed}</strong>
              <span>Not completed</span>
            </div>
          </div>
          {total > 0 ? (
            <>
              <div
                className="cid-scope-progress"
                data-testid="scope-progress"
                role="img"
                aria-label={`Implemented in PR ${counters.implemented_in_pr}, partially implemented ${counters.partially}, already implemented ${counters.already_implemented}, not completed ${counters.not_completed}`}
              >
                {counters.implemented_in_pr > 0 ? (
                  <span
                    className="cid-scope-progress-pr"
                    style={{ width: `${(counters.implemented_in_pr / total) * 100}%` }}
                  />
                ) : null}
                {counters.partially > 0 ? (
                  <span
                    className="cid-scope-progress-partial"
                    style={{ width: `${(counters.partially / total) * 100}%` }}
                  />
                ) : null}
                {counters.already_implemented > 0 ? (
                  <span
                    className="cid-scope-progress-existing"
                    style={{ width: `${(counters.already_implemented / total) * 100}%` }}
                  />
                ) : null}
                {open > 0 ? (
                  <span
                    className="cid-scope-progress-open"
                    style={{ width: `${(open / total) * 100}%` }}
                  />
                ) : null}
              </div>
              <div className="cid-scope-progress-legend" data-testid="scope-progress-legend">
                {counters.implemented_in_pr > 0 ? (
                  <span>
                    <i className="cid-scope-legend-pr" aria-hidden="true" />
                    Implemented in PR ({counters.implemented_in_pr})
                  </span>
                ) : null}
                {counters.partially > 0 ? (
                  <span>
                    <i className="cid-scope-legend-partial" aria-hidden="true" />
                    Partially implemented ({counters.partially})
                  </span>
                ) : null}
                {counters.already_implemented > 0 ? (
                  <span>
                    <i className="cid-scope-legend-existing" aria-hidden="true" />
                    Already Implemented ({counters.already_implemented})
                  </span>
                ) : null}
                {counters.not_completed > 0 ? (
                  <span>
                    <i className="cid-scope-legend-open" aria-hidden="true" />
                    Not completed ({counters.not_completed})
                  </span>
                ) : null}
                {counters.unproven > 0 ? (
                  <span>
                    <i className="cid-scope-legend-open" aria-hidden="true" />
                    Unproven ({counters.unproven})
                  </span>
                ) : null}
                {(counters.needs_review ?? 0) > 0 ? (
                  <span>
                    <i className="cid-scope-legend-open" aria-hidden="true" />
                    Needs review ({counters.needs_review})
                  </span>
                ) : null}
              </div>
            </>
          ) : null}
        </div>

        <div className="cid-scope-criteria" data-testid="scope-criteria">
          <h3 className="cid-scope-review-title">
            <ScopeReviewIcon />
            Acceptance Criteria Review
          </h3>
          {criteria.length === 0 ? (
            <div data-testid="scope-criteria-empty">
              <p className="cid-note">
                No acceptance criteria or inferred requirements were available for
                semantic fulfilment assessment.
              </p>
            </div>
          ) : (
            <div className="cid-scope-table-wrap">
              <table className="cid-scope-table">
                <thead>
                  <tr>
                    <th scope="col">AC</th>
                    <th scope="col">Requirement (Acceptance Criteria)</th>
                    <th scope="col">Result</th>
                  </tr>
                </thead>
                <tbody>
                  {criteria.map((requirement, index) => (
                    <ScopeCriterionRow
                      key={`${requirement.statement}-${index}`}
                      requirement={requirement}
                      index={index}
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
        {(semantic?.scope_decision?.hunk_attributions ?? []).length > 0 ? (
          <div className="cid-scope-criteria" data-testid="scope-hunk-attributions">
            <h3 className="cid-scope-review-title">Hunk attribution</h3>
            <div className="cid-scope-table-wrap">
              <table className="cid-scope-table">
                <thead>
                  <tr>
                    <th scope="col">Hunk</th>
                    <th scope="col">Path</th>
                    <th scope="col">Role</th>
                    <th scope="col">Serves</th>
                  </tr>
                </thead>
                <tbody>
                  {(semantic?.scope_decision?.hunk_attributions ?? []).map((hunk) => (
                    <tr key={hunk.hunk_id} data-testid="scope-hunk-row">
                      <td>{hunk.hunk_id}</td>
                      <td>{hunk.path}</td>
                      <td>{hunk.role}</td>
                      <td>{(hunk.serves_criteria ?? []).join(", ") || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {(semantic?.scope_decision?.attribution_normalisations ?? []).length > 0 ? (
              <p className="cid-note" data-testid="scope-hunk-normalisations">
                {(semantic?.scope_decision?.attribution_normalisations ?? [])
                  .map(
                    (item) =>
                      `${item.hunk_id} normalised from ${item.from_role} to ${item.to_role}${
                        item.reason ? `: ${item.reason}` : ""
                      }`,
                  )
                  .join("; ")}
              </p>
            ) : null}
          </div>
        ) : null}
      </div>
    </section>
  );
}

function criterionIdentifier(
  requirement: PocSemanticRequirementView,
  index: number,
): string {
  const origin = (requirement.requirement_origin ?? "").trim().toLowerCase();
  const source = (requirement.source_kind ?? "").trim().toLowerCase();
  const number = Number.isFinite(index) && index >= 0 ? index + 1 : null;
  if (number == null) {
    return source === "inferred_from_task" || origin === "inferred_from_task" ? "R" : "AC";
  }
  if (source === "inferred_from_task" || origin === "inferred_from_task") {
    return `R ${number}`;
  }
  return `AC ${number}`;
}

function scopeResultClass(classification: string | null | undefined): string {
  switch (classification) {
    case "implements":
    case "modified":
      return "cid-scope-result-good";
    case "related_supporting":
      return "cid-scope-result-info";
    case "partially_implements":
    case "insufficient_evidence":
    case "ambiguous":
    case "needs_review":
      return "cid-scope-result-warn";
    case "not_implemented":
    case "unrelated":
    case "contradicts":
      return "cid-scope-result-bad";
    default:
      return "cid-scope-result-neutral";
  }
}

function ScopeTargetIcon() {
  return (
    <svg className="cid-scope-title-icon" viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="8.25" fill="none" stroke="currentColor" strokeWidth="1.8" />
      <circle cx="12" cy="12" r="4.4" fill="none" stroke="currentColor" strokeWidth="1.8" />
      <circle cx="12" cy="12" r="1.35" fill="currentColor" />
    </svg>
  );
}

function ScopeReviewIcon() {
  return (
    <svg className="cid-scope-title-icon" viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M8 7h11M8 12h11M8 17h11"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
      <circle cx="4.6" cy="7" r="1.15" fill="currentColor" />
      <circle cx="4.6" cy="12" r="1.15" fill="currentColor" />
      <circle cx="4.6" cy="17" r="1.15" fill="currentColor" />
    </svg>
  );
}

function ScopeCheckIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="1.8" />
      <path
        d="M8 12.2 10.6 14.8 16.2 9.2"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function ScopeCodeIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M8.4 8.2 4.8 12l3.6 3.8M15.6 8.2 19.2 12l-3.6 3.8M13.2 7.2l-2.4 9.6"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function ScopeStackIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M12 4.6 20 8.4 12 12.2 4 8.4 12 4.6Z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <path
        d="M4.4 12.1 12 15.8l7.6-3.7M4.4 15.6 12 19.3l7.6-3.7"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function ScopeNeutralIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="1.8" />
      <path d="M9 9.2 15 15M15 9.2 9 15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  );
}

function ScopeDecisionIcon({ decision }: { decision: string | null }) {
  if (decision === "out_of_scope") {
    return <ScopeNeutralIcon />;
  }
  return <ScopeCheckIcon />;
}

function ScopeFileIcon() {
  return (
    <svg className="cid-scope-file-icon" viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M7 3.8h6.4L17.8 8v12.2H7V3.8Z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <path d="M13.3 3.9V8H17.6" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
    </svg>
  );
}

function ScopeExternalIcon() {
  return (
    <svg className="cid-scope-external-icon" viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M10 6.5H6.8A1.8 1.8 0 0 0 5 8.3v8.9A1.8 1.8 0 0 0 6.8 19h8.9a1.8 1.8 0 0 0 1.8-1.8V14"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
      />
      <path
        d="M13.2 5h5.8v5.8M18.6 5.4 11.2 12.8"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function uniqueDirectEvidence(
  items: PocSemanticEvidenceItemView[],
): PocSemanticEvidenceItemView[] {
  const seen = new Set<string>();
  const unique: PocSemanticEvidenceItemView[] = [];
  for (const item of items) {
    const path = (item.path ?? "").trim();
    const symbol = evidenceSymbolName(item) ?? "";
    const key = `${path}|${symbol}|${(item.excerpt ?? "").trim().slice(0, 80)}`;
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    unique.push(item);
  }
  return unique;
}

function ScopeCriterionRow({
  requirement,
  index,
}: {
  requirement: PocSemanticRequirementView;
  index: number;
}) {
  return (
    <tr className="cid-scope-criterion" data-testid="scope-criterion">
      <td className="cid-scope-ac-cell" data-label="AC">
        <span className="cid-scope-ac-badge">{criterionIdentifier(requirement, index)}</span>
      </td>
      <td className="cid-scope-requirement-cell" data-label="Requirement (Acceptance Criteria)">
        <p className="cid-semantic-statement">{requirement.statement}</p>
        <ScopeDirectEvidence requirement={requirement} />
        <ScopeCriterionFindings requirement={requirement} />
      </td>
      <td className="cid-scope-result-cell" data-label="Result">
        <span className={`cid-scope-result ${scopeResultClass(requirement.classification)}`}>
          {requirement.classification === "implements" ||
          requirement.classification === "modified" ||
          requirement.classification === "related_supporting" ? (
            <ScopeCheckIcon />
          ) : null}
          {semanticFulfilmentLabel(requirement.classification)}
        </span>
      </td>
    </tr>
  );
}

function ScopeCriterionFindings({
  requirement,
}: {
  requirement: PocSemanticRequirementView;
}) {
  const normalisation = (requirement.label_normalisation ?? "").trim();
  const missing =
    requirement.classification === "partially_implements"
      ? (requirement.missing_behaviour ?? []).filter((item) => item.trim())
      : [];
  const notes = (requirement.notes ?? []).filter((item) => item.trim());
  if (!normalisation && missing.length === 0 && notes.length === 0) {
    return null;
  }
  return (
    <div className="cid-scope-findings" data-testid="scope-criterion-findings">
      {normalisation ? (
        <p className="cid-note" data-testid="scope-criterion-normalisation">
          {normalisation}
        </p>
      ) : null}
      {missing.length > 0 ? (
        <div data-testid="scope-criterion-missing">
          <p className="cid-note">Missing behaviour:</p>
          <ul>
            {missing.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {notes.length > 0 ? (
        <div data-testid="scope-criterion-notes">
          <p className="cid-note">Notes:</p>
          <ul>
            {notes.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

function ScopeDirectEvidence({
  requirement,
}: {
  requirement: PocSemanticRequirementView;
}) {
  const selected = uniqueDirectEvidence(directScopeEvidenceItems(requirement));
  const referenced = selected.filter(
    (item) => (item.path ?? "").trim() || evidenceSymbolName(item),
  );
  const items = referenced.length > 0 ? referenced : selected;
  if (items.length === 0) {
    if (
      requirement.classification === "not_implemented" ||
      requirement.classification === "unrelated"
    ) {
      const explanation = (
        requirement.decision_explanation ||
        requirement.explanation ||
        ""
      ).trim();
      return explanation ? (
        <p className="cid-note" data-testid="scope-criterion-explanation">
          {explanation}
        </p>
      ) : null;
    }
    return (
      <p className="cid-note" data-testid="scope-criterion-evidence-empty">
        No direct evidence was returned for this requirement.
      </p>
    );
  }

  return (
    <div className="cid-scope-evidence" data-testid="scope-criterion-evidence">
      <ul className="cid-scope-evidence-items">
        {items.map((item, index) => (
          <DirectEvidenceItem
            key={`${item.evidence_id ?? item.path ?? item.kind}-${index}`}
            item={item}
          />
        ))}
      </ul>
    </div>
  );
}

function DirectEvidenceItem({ item }: { item: PocSemanticEvidenceItemView }) {
  const kind = (item.kind ?? "").trim().toLowerCase();
  const attributed =
    kind === "implementation_hunk" || kind === "test_hunk" || kind === "baseline_excerpt";
  const [open, setOpen] = useState(attributed);
  const symbol = evidenceSymbolName(item);
  const lineRange = evidenceLineRange(item);
  const sourceUrl = evidenceSourceUrl(item);
  const origin = evidenceOriginLabel(item);
  const path = (item.path ?? "").trim();
  const viewerId = `scope-evidence-${item.evidence_id ?? `${path}-${symbol ?? "excerpt"}`}`;
  const symbolLabel = symbol === "module level" ? "module level" : symbol ? `${symbol}()` : "";
  const reference = path && symbolLabel ? `${path} → ${symbolLabel}` : path || symbolLabel || "Evidence excerpt";

  return (
    <li className="cid-scope-evidence-item">
      <button
        type="button"
        className="cid-scope-evidence-ref"
        aria-label={reference}
        onClick={() => setOpen((value) => !value)}
      >
        <ScopeFileIcon />
        {path && symbol ? (
          <>
            <span className="cid-scope-evidence-link">{path}</span>
            <span aria-hidden="true"> → </span>
            <span className="cid-scope-evidence-symbol">{symbolLabel}</span>
          </>
        ) : (
          <span className="cid-scope-evidence-link">{reference}</span>
        )}
        <ScopeExternalIcon />
      </button>
      <details
        className="cid-scope-evidence-viewer"
        data-testid="scope-evidence-viewer"
        open={open}
        onToggle={(event) => setOpen(event.currentTarget.open)}
      >
        <summary>View evidence excerpt</summary>
        <div className="cid-scope-evidence-detail" id={viewerId}>
          {path ? (
            <p>
              File: <code>{path}</code>
            </p>
          ) : null}
          {symbol ? (
            <p>
              {symbol === "module level" ? "Scope" : "Function"}:{" "}
              <code>{symbolLabel}</code>
            </p>
          ) : null}
          {lineRange ? <p>{lineRange}</p> : null}
          <p>
            {origin === "PR diff"
              ? "PR diff evidence"
              : origin === "Pre-existing baseline"
                ? "Pre-existing baseline evidence"
                : `${origin} evidence`}
          </p>
          {item.excerpt ? <pre className="cid-scope-excerpt">{item.excerpt}</pre> : null}
          {sourceUrl ? (
            <p>
              <a href={sourceUrl} target="_blank" rel="noreferrer">
                Open source
              </a>
            </p>
          ) : null}
        </div>
      </details>
    </li>
  );
}

const CROSS_TASK_LABELS: Record<string, string> = {
  behaviour_change: "Behaviour change",
  conflict_risk: "Conflict risk",
  regression_risk: "Regression risk",
  implements_other_task: "Implements another task",
  possibly_impacted: "Possibly impacted",
  no_impact: "No impact",
};

const CROSS_TASK_ORDER = [
  "behaviour_change",
  "conflict_risk",
  "regression_risk",
  "implements_other_task",
  "possibly_impacted",
  "no_impact",
];

function CrossTaskSection({ pullRequest, readable }: SectionProps) {
  const decision = pullRequest.scope.semantic?.scope_decision;
  const impacts = decision?.cross_task_impacts ?? [];
  const notes = decision?.cross_task_notes ?? [];
  const affected = impacts.filter((item) => item.impact_type !== "no_impact");
  const quiet = impacts.filter((item) => item.impact_type === "no_impact");
  return (
    <ReportSection id="cross-task" title="Other tasks affected">
      {notes.length > 0 ? (
        <ul data-testid="cross-task-notes">
          {notes.map((note) => (
            <li key={note}>{text(readable(note))}</li>
          ))}
        </ul>
      ) : null}
      {impacts.length === 0 ? (
        <p className="cid-note">No other-task assessment was published for this pull request.</p>
      ) : (
        <>
          {CROSS_TASK_ORDER.filter((kind) => kind !== "no_impact").map((kind) => {
            const rows = affected.filter((item) => item.impact_type === kind);
            if (rows.length === 0) return null;
            return (
              <div key={kind} data-testid={`cross-task-${kind}`}>
                <h3>{CROSS_TASK_LABELS[kind]}</h3>
                <ul>
                  {rows.map((item) => (
                    <li key={item.task_id}>
                      <strong>{item.title}</strong> ({item.status})
                      {item.delivery ? ` — ${item.delivery}` : ""}
                      {item.severity ? ` — severity ${item.severity}` : ""} — {text(readable(item.reason))}
                      {(item.affected_criteria ?? []).length > 0 ? (
                        <ul>
                          {(item.affected_criteria ?? []).map((criterion) => (
                            <li key={criterion}>{criterion}</li>
                          ))}
                        </ul>
                      ) : null}
                      {(item.evidence ?? []).length > 0 ? (
                        <ul>
                          {(item.evidence ?? []).map((line) => (
                            <li key={line}>
                              <code>{line}</code>
                            </li>
                          ))}
                        </ul>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            );
          })}
          {quiet.length > 0 ? (
            <details className="cid-cross-task-quiet" data-testid="cross-task-no-impact">
              <summary>No impact ({quiet.length})</summary>
              <ul>
                {quiet.map((item) => (
                  <li key={item.task_id}>
                    {item.title}: {text(readable(item.reason))}
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
        </>
      )}
    </ReportSection>
  );
}

function ImpactSection({ pullRequest, readable }: SectionProps) {
  const impact = pullRequest.impact;
  const summary = impactSummary(pullRequest);
  return (
    <ReportSection
      id="impact"
      title="Impact Analysis"
      status={
        <Chip tone={impact.status === "complete" ? "good" : "warn"}>
          <span data-testid="impact-status">{impactStatusLabel(impact.status)}</span>
        </Chip>
      }
    >
      {summary ? (
        <p data-testid="impact-summary">{summary}</p>
      ) : (
        <p className="cid-note" data-testid="impact-summary">
          {text(readable(impact.explanation) || "Impact analysis is unavailable.")}
        </p>
      )}
    </ReportSection>
  );
}

function RiskSection({ pullRequest, readable }: SectionProps) {
  const risk = pullRequest.risk;
  const factors = riskFactors(pullRequest);
  return (
    <ReportSection id="risk" title="Risk Assessment" status={<StatusBadge kind="risk" value={risk.level} />}>
      {!risk.available ? (
        <p className="cid-note">{text(readable(risk.explanation))}</p>
      ) : (
        <>
          <p data-testid="risk-summary">
            {risk.score === null
              ? `Risk is ${sentence(risk.level).toLowerCase()}, but no overall score was produced.`
              : `Risk is ${sentence(risk.level).toLowerCase()} with an overall score of ${formatScore(risk.score)}.`}
            {factors.length > 0
              ? ` Highest factors: ${factors
                  .slice(0, 3)
                  .map((factor) => `${factor.name} (${factor.score})`)
                  .join(", ")}.`
              : ""}
          </p>
          <div className="cid-stats">
            <Stat label="Risk score" value={risk.score === null ? "Not scored" : formatScore(risk.score)} />
            <Stat
              label="Evidence coverage"
              value={risk.coverage_ratio === null ? "Not supplied" : `${Math.round(risk.coverage_ratio * 100)}%`}
              tone={risk.meets_minimum_coverage === false ? "warn" : undefined}
            />
            <Stat
              label="Unscored dimensions"
              value={risk.unscored_dimensions.length}
              tone={risk.unscored_dimensions.length > 0 ? "warn" : undefined}
            />
          </div>
          {risk.dimensions.length > 0 ? (
            <div className="table-wrap">
              <table className="analytics-table cid-compact-table">
                <thead>
                  <tr>
                    <th>Risk factor</th>
                    <th>Score</th>
                    <th>Evidence</th>
                  </tr>
                </thead>
                <tbody>
                  {risk.dimensions.map((dimension) => (
                    <tr key={dimension.dimension}>
                      <td>{riskLabel(dimension.dimension, true)}</td>
                      <td>{dimension.scored && dimension.score !== null ? formatScore(dimension.score) : "Not scored"}</td>
                      <td>
                        <Chip tone={dimension.status === "available" || dimension.status === "complete" ? "good" : "warn"}>
                          {sentence(dimension.status)}
                        </Chip>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </>
      )}
    </ReportSection>
  );
}

function TestsSection({ pullRequest }: SectionProps) {
  const tests = pullRequest.tests;
  return (
    <ReportSection id="tests" title="Test Recommendations" status={<Chip>{tests.length} recommended</Chip>}>
      {tests.length === 0 ? (
        <p className="cid-note">No recommended tests were produced for this pull request.</p>
      ) : (
        <>
          <div className="cid-cards">
            {tests.map((test) => {
              const summary = summarizeRecommendation(test.reason);
              return (
                <article key={test.recommendation_id} className="cid-card" data-testid="test-recommendation">
                  <header>
                    <code>{test.name}</code>
                    {test.priority ? <Chip tone={priorityTone(test.priority)}>{test.priority}</Chip> : null}
                  </header>
                  <dl className="cid-rows">
                    <div>
                      <dt>Changed file</dt>
                      <dd>
                        {test.related_files.length > 0 ? <CodeList items={test.related_files} /> : "Not supplied"}
                      </dd>
                    </div>
                    <div>
                      <dt>Execution</dt>
                      <dd data-testid="test-execution">
                        <Chip tone={executionTone(test.execution_label)}>{sentence(test.execution_label)}</Chip>
                      </dd>
                    </div>
                    {summary.points !== null ? (
                      <div>
                        <dt>Evidence score</dt>
                        <dd>{summary.points} points</dd>
                      </div>
                    ) : null}
                    <div>
                      <dt>Why</dt>
                      <dd>{summary.explanation}</dd>
                    </div>
                  </dl>
                </article>
              );
            })}
          </div>
          <p className="cid-note" data-testid="tests-disclaimer">
            Recommendations are based on static code relationships. A test counts as executed only
            when a test report for this head commit names it; a passing CI check alone does not.
          </p>
        </>
      )}
    </ReportSection>
  );
}

function checkStatus(check: { execution_status: string; observed_result: string }): {
  label: string;
  tone: "good" | "warn" | "bad";
} {
  if (check.observed_result === "passed") {
    return { label: "Passed", tone: "good" };
  }
  if (check.observed_result === "failed") {
    return { label: "Failed", tone: "bad" };
  }
  if (check.execution_status === "not_executed" || check.execution_status === "unknown") {
    return { label: "Not run", tone: "warn" };
  }
  return { label: sentence(check.observed_result), tone: "warn" };
}

function ValidationSection({ pullRequest }: SectionProps) {
  const checks = pullRequest.validation.checks;
  const statuses = checks.map(checkStatus);
  const passed = statuses.filter((status) => status.label === "Passed").length;
  const failed = statuses.filter((status) => status.label === "Failed").length;
  const notRun = statuses.filter((status) => status.label === "Not run").length;
  return (
    <ReportSection
      id="validation"
      title="Validation Evidence"
      status={
        <Chip tone={failed > 0 ? "bad" : checks.length === 0 ? "warn" : "good"}>
          {checks.length === 0 ? "No checks" : failed > 0 ? `${failed} failed` : "All passed"}
        </Chip>
      }
    >
      <div className="cid-stats">
        <Stat label="Checks" value={checks.length} />
        <Stat label="Passed" value={passed} tone={passed > 0 ? "good" : undefined} />
        <Stat label="Failed" value={failed} tone={failed > 0 ? "bad" : undefined} />
        <Stat label="Not run" value={notRun} tone={notRun > 0 ? "warn" : undefined} />
      </div>
      {checks.length === 0 ? (
        <p className="cid-note">No CI checks were supplied.</p>
      ) : (
        <div className="table-wrap">
          <table className="analytics-table cid-compact-table">
            <thead>
              <tr>
                <th>Check</th>
                <th>Requirement</th>
                <th>Status</th>
                <th>Run</th>
              </tr>
            </thead>
            <tbody>
              {checks.map((check, index) => (
                <tr key={check.name} data-testid="validation-check">
                  <td>
                    <code>{check.name}</code>
                    {check.workflow_name ? <small className="cid-row-sub">{check.workflow_name} workflow</small> : null}
                  </td>
                  <td>{sentence(check.requirement)}</td>
                  <td>
                    <Chip tone={statuses[index].tone}>{statuses[index].label}</Chip>
                  </td>
                  <td>
                    {check.run_id ? <code>#{check.run_id}</code> : "Not supplied"}
                    {check.completed_at ? (
                      <small className="cid-row-sub">Finished {formatDateTime(check.completed_at)}</small>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </ReportSection>
  );
}

function conciseReadinessExplanation(
  readiness: PocPullRequest["readiness"],
  readable: Readable,
): string {
  const status = readiness.status || "";
  const blockers = readiness.blockers.length;
  const conditions = readiness.conditions.length;
  switch (status) {
    case "ready":
      return "No blockers, and the required evidence is present.";
    case "conditionally_ready":
      return `Not ready yet: ${conditions} ${conditions === 1 ? "condition must" : "conditions must"} be resolved.`;
    case "not_ready":
      return `${blockers} confirmed blocking ${blockers === 1 ? "issue prevents" : "issues prevent"} this pull request from being ready.`;
    case "insufficient_evidence": {
      const titles = readiness.missing_evidence
        .map((item) => readable(item.title).trim())
        .filter(Boolean)
        .slice(0, 2);
      if (titles.length > 0) {
        return `${titles.join("; ")}.`;
      }
      return "Required analysis evidence is incomplete.";
    }
    default:
      return "No confirmed blocker, but required evidence is missing.";
  }
}

function readinessHighlights(
  readiness: PocPullRequest["readiness"],
): { title: string; tone: "bad" | "warn"; group: "blockers" | "missing" | "conditions" }[] {
  const items: { title: string; tone: "bad" | "warn"; group: "blockers" | "missing" | "conditions" }[] = [];
  for (const item of readiness.blockers) {
    items.push({ title: item.title, tone: "bad", group: "blockers" });
  }
  for (const item of readiness.missing_evidence) {
    items.push({ title: item.title, tone: "warn", group: "missing" });
  }
  for (const item of readiness.conditions) {
    items.push({ title: item.title, tone: "warn", group: "conditions" });
  }
  return items.slice(0, MAX_READINESS_HIGHLIGHTS);
}

function ReadinessSection({ pullRequest, readable }: SectionProps) {
  const readiness = pullRequest.readiness;
  const highlights = readiness.available && readiness.status ? readinessHighlights(readiness) : [];
  const hasBlockers = highlights.some((item) => item.group === "blockers");
  const hasMissing = highlights.some((item) => item.group === "missing");
  const highlightTitle = hasBlockers
    ? "Blocking issues"
    : hasMissing
      ? "Missing evidence"
      : "Key conditions";
  return (
    <ReportSection
      id="readiness"
      title="Readiness Decision"
      status={<StatusBadge kind="readiness" value={readiness.status} />}
    >
      {!readiness.available || !readiness.status ? (
        <p className="cid-note" data-testid="readiness-decision">
          {readable(readiness.explanation) || "Readiness was not produced for this pull request."}
        </p>
      ) : (
        <div className="cid-stack" data-testid="readiness-decision">
          <p data-testid="readiness-summary">
            {conciseReadinessExplanation(readiness, readable)}
          </p>
          {highlights.length > 0 ? (
            <Callout tone={hasBlockers ? "bad" : "warn"} title={highlightTitle}>
              <ul className="cid-evidence" data-testid="readiness-highlights">
                {highlights.map((item) => (
                  <li key={`${item.group}:${item.title}`}>
                    <strong>{readable(item.title)}</strong>
                  </li>
                ))}
              </ul>
            </Callout>
          ) : null}
        </div>
      )}
    </ReportSection>
  );
}
