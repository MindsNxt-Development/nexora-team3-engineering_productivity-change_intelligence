import { Fragment, useMemo, type MouseEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";

import { Spinner } from "@/components/common/Loading";
import {
  LIST_PATH,
  findPullRequest,
  type ReportLocationState,
} from "@/features/change-intelligence/changeIntelligenceDashboard";
import {
  formatAnalysisDateTime,
  formatDateTime,
} from "@/features/change-intelligence/mappingReviewUtils";
import {
  changeSummaryParts,
  fileChangeNotes,
  fileCount,
  impactStatusLabel,
  impactSummary,
  readableFor,
  formatScore,
  riskFactors,
  riskLabel,
  symbolChangeSummary,
  summarizeRecommendation,
  type FileChangeNote,
  type Readable,
} from "@/features/change-intelligence/reportText";
import {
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
import type { PocPullRequest } from "@/types/changeIntelligence";

const MAX_READINESS_HIGHLIGHTS = 3;

const SECTIONS = [
  { id: "overview", label: "Overview" },
  { id: "task", label: "Task" },
  { id: "code", label: "Code" },
  { id: "scope", label: "Scope" },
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
  const dataMode = urlMode === "hybrid" ? "hybrid" : "mock";
  const { dashboard, loading, error, load } = useChangeIntelligenceDashboard({
    dataMode,
  });
  const pullRequest = dashboard ? findPullRequest(dashboard.pull_requests, prNumber) : null;

  return (
    <section className="ci-mapping-page cid-page cid-report" data-testid="pr-report-page">
      <header className="cid-report-top">
        <BackToList />
        <p className="eyebrow" data-testid="ci-breadcrumb">
          <Link to="/engineering-metrics">Engineering Productivity</Link>
          <span aria-hidden="true"> / </span>
          <Link
            to={
              dataMode
                ? `${LIST_PATH}?mode=${dataMode}`
                : LIST_PATH
            }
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

      {pullRequest ? <Report pullRequest={pullRequest} /> : null}
    </section>
  );
}

function BackToList() {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const fromList = (location.state as ReportLocationState | null)?.fromList;
  const mode = searchParams.get("mode");
  const fallbackSearch =
    mode === "mock" || mode === "hybrid" ? `?mode=${mode}` : "";

  function onClick(event: MouseEvent<HTMLAnchorElement>) {
    if (fromList !== undefined) {
      event.preventDefault();
      navigate(-1);
    }
  }

  return (
    <Link
      to={`${LIST_PATH}${fromList ?? fallbackSearch}`}
      className="button secondary cid-back"
      data-testid="back-to-list"
      onClick={onClick}
    >
      ← Back to Pull Requests
    </Link>
  );
}

function Report({ pullRequest }: { pullRequest: PocPullRequest }) {
  const readable = useMemo(() => readableFor(pullRequest), [pullRequest]);
  const props = { pullRequest, readable };
  return (
    <article className="cid-report-body" data-testid="pr-report">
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
          value={sentence(pullRequest.scope.within_scope)}
          tone={scopeTone(pullRequest.scope.within_scope)}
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

function ScopeSection({ pullRequest, readable }: SectionProps) {
  const scope = pullRequest.scope;
  const groups: Array<[string, string[], "good" | "warn" | "bad" | "neutral"]> = [
    ["In scope", scope.in_scope_paths, "good"],
    ["Partially related", scope.partially_related_paths, "warn"],
    ["Out of scope", scope.out_of_scope_paths, "bad"],
    ["Uncertain", scope.uncertain_paths, "neutral"],
  ];
  const classified = groups.some(([, paths]) => paths.length > 0);
  return (
    <ReportSection
      id="scope"
      title="Scope Validation"
      status={<Chip tone={scopeTone(scope.within_scope)}>{sentence(scope.within_scope)}</Chip>}
    >
      {classified ? (
        <>
          <div className="cid-stats">
            {groups.map(([label, paths, tone]) => (
              <Stat key={label} label={label} value={paths.length} tone={paths.length > 0 ? tone : undefined} />
            ))}
          </div>
          <div className="cid-path-groups">
            {groups
              .filter(([, paths]) => paths.length > 0)
              .map(([label, paths, tone]) => (
                <div key={label}>
                  <span className="cid-path-label">{label}</span>
                  <div className="cid-chips">
                    {paths.map((path) => (
                      <Chip key={path} tone={tone}>
                        {path}
                      </Chip>
                    ))}
                  </div>
                </div>
              ))}
          </div>
        </>
      ) : (
        <p className="cid-note" data-testid="scope-empty">
          {text(readable(scope.summary) || "No files were classified for this pull request.")}
        </p>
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
