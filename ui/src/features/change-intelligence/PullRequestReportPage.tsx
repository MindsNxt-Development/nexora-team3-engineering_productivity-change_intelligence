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
  completenessIndicatorLabel,
  criterionDecisionExplanation,
  criterionEvidenceGuidance,
  criterionExpectedBehaviour,
  criterionMissingBehaviour,
  criterionPreexistingBehaviour,
  criterionPrContribution,
  criterionShowsActualBehaviour,
  evidenceNoveltyLabel,
  fileChangeNotes,
  fileCount,
  impactStatusLabel,
  impactSummary,
  primaryScopeDecision,
  primaryScopeLabel,
  readableFor,
  formatScore,
  riskFactors,
  riskLabel,
  scopeAcceptanceCriteria,
  scopeAnswerBanner,
  semanticCriterionCounts,
  semanticFileScopeGroups,
  semanticFulfilmentLabel,
  sortScopeRequirements,
  symbolChangeSummary,
  summarizeRecommendation,
  type FileChangeNote,
  type Readable,
} from "@/features/change-intelligence/reportText";
import {
  Bullet,
  Callout,
  Chip,
  Expand,
  Facts,
  Stat,
  StatusBadge,
  completenessTone,
  executionTone,
  priorityTone,
  scopeTone,
  semanticFulfilmentTone,
  sentence,
  text,
} from "@/features/change-intelligence/reportUi";
import { useChangeIntelligenceDashboard } from "@/features/change-intelligence/useChangeIntelligenceDashboard";
import type {
  PocPullRequest,
  PocSemanticEvidenceItemView,
  PocSemanticRequirementView,
  RequirementInspectionDiagnostics,
} from "@/types/changeIntelligence";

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
  const routePullRequest = prNumber && /^\d+$/.test(prNumber) ? Number(prNumber) : null;
  // Unfiltered hybrid analyses a single default PR, so request the routed PR
  // explicitly. Mock mode keeps loading the full list (shared list cache).
  const { dashboard, loading, error, load } = useChangeIntelligenceDashboard({
    dataMode,
    repository: searchParams.get("repository"),
    pullRequest: dataMode === "hybrid" ? routePullRequest : null,
    taskId: searchParams.get("task_id"),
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
          value={primaryScopeLabel(primaryScopeDecision(pullRequest.scope.semantic))}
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
  const decisionLabel = primaryScopeLabel(decision);
  const counts = semanticCriterionCounts(semantic);
  const criteria = sortScopeRequirements(scopeAcceptanceCriteria(semantic));
  const banner = scopeAnswerBanner(semantic, counts);
  // Stage 3/4: authoritative backend file groups only (presentation helper).
  const files = semanticFileScopeGroups(semantic);
  const fileGroups: Array<[string, string[], "good" | "warn" | "bad", string]> = [
    ["In-scope files", files.in_scope, "good", "in-scope-files"],
    ["Partially in-scope files", files.partially_in_scope, "warn", "partially-in-scope-files"],
    ["Out-of-scope files", files.out_of_scope, "bad", "out-of-scope-files"],
  ];
  const fileCountTotal =
    files.in_scope.length + files.partially_in_scope.length + files.out_of_scope.length;
  const limitations = semantic?.limitations ?? [];

  return (
    <ReportSection
      id="scope"
      title="Scope Validation"
      status={<Chip tone={scopeTone(decision)}>{decisionLabel}</Chip>}
    >
      <div className="cid-scope-validation" data-testid="semantic-scope">
        <div className="cid-scope-overall" data-testid="scope-overall">
          <div className="cid-semantic-scope-head">
            <h3>Overall decision</h3>
            <Chip tone={scopeTone(decision)}>{decisionLabel}</Chip>
          </div>
          <div className="cid-scope-answer-banner" data-testid="scope-answer-banner">
            <p className="cid-scope-answer-headline">{banner.headline}</p>
            <p className="cid-scope-answer-detail">{banner.detail}</p>
          </div>
          <div className="cid-stats" data-testid="scope-criterion-counts">
            <Stat label="Requirements" value={counts.total} />
            <Stat
              label="Implemented"
              value={counts.implemented}
              tone={counts.implemented > 0 ? "good" : undefined}
            />
            <Stat
              label="Modified"
              value={counts.modified}
              tone={counts.modified > 0 ? "good" : undefined}
            />
            <Stat
              label="Already implemented"
              value={counts.alreadyImplemented}
              tone={counts.alreadyImplemented > 0 ? "good" : undefined}
            />
            <Stat
              label="Partially completed"
              value={counts.partiallyImplemented}
              tone={counts.partiallyImplemented > 0 ? "warn" : undefined}
            />
            <Stat
              label="Not completed"
              value={counts.notImplemented}
              tone={counts.notImplemented > 0 ? "bad" : undefined}
            />
            <Stat
              label="Out of scope"
              value={counts.outOfScope}
              tone={counts.outOfScope > 0 ? "bad" : undefined}
            />
            <Stat
              label="Insufficient evidence"
              value={counts.insufficientEvidence}
              tone={counts.insufficientEvidence > 0 ? "warn" : undefined}
            />
          </div>
          {counts.contradicts > 0 ? (
            <div className="cid-chips cid-scope-extra-counts" data-testid="scope-extra-counts">
              <Chip tone="bad">Contradicts: {counts.contradicts}</Chip>
            </div>
          ) : null}
        </div>

        <div className="cid-scope-criteria" data-testid="scope-criteria">
          <div className="cid-semantic-scope-head">
            <h3>Requirements</h3>
          </div>
          {criteria.length === 0 ? (
            <p className="cid-note" data-testid="scope-criteria-empty">
              No acceptance criteria or inferred requirements were available for
              semantic fulfilment assessment.
            </p>
          ) : (
            <ul className="cid-semantic-list">
              {criteria.map((requirement, index) => (
                <ScopeCriterionCard
                  key={`${requirement.statement}-${index}`}
                  requirement={requirement}
                  index={index}
                />
              ))}
            </ul>
          )}
        </div>

        <div data-testid="scope-file-classification">
          <Expand
            summary="Where the changes landed"
            count={fileCountTotal}
            testId="scope-file-classification-expand"
          >
            <div className="cid-scope-file-groups">
              <p className="cid-note">
                Files grouped from requirement evidence. Unlisted files were not classified from
                acceptance-criterion evidence and are not treated as out of scope by default.
              </p>
              {fileGroups.map(([label, paths, tone, testId]) => (
                <div key={testId} className="cid-scope-file-group" data-testid={testId}>
                  <div className="cid-semantic-scope-head">
                    <h4>{label}</h4>
                    <Chip tone={paths.length > 0 ? tone : "neutral"}>{paths.length}</Chip>
                  </div>
                  {paths.length > 0 ? (
                    <div className="cid-chips">
                      {paths.map((path) => (
                        <Chip key={path} tone={tone}>
                          {path}
                        </Chip>
                      ))}
                    </div>
                  ) : (
                    <p className="cid-note" data-testid={`${testId}-empty`}>
                      No files in this category.
                    </p>
                  )}
                </div>
              ))}
            </div>
          </Expand>
        </div>

        {limitations.length > 0 ? (
          <Expand summary="Analysis limitations" count={limitations.length} testId="scope-limitations">
            <Bullet items={limitations} />
          </Expand>
        ) : null}
      </div>
    </ReportSection>
  );
}

function requirementOriginLabel(requirement: PocSemanticRequirementView): string {
  const origin = (requirement.requirement_origin ?? "").trim().toLowerCase();
  if (origin === "inferred_from_task") {
    return "AI-inferred";
  }
  const source = (requirement.source_kind ?? "").trim().toLowerCase();
  if (source === "inferred_from_task") {
    return "AI-inferred";
  }
  if (source === "acceptance_criterion" || origin === "explicit_acceptance_criterion") {
    return "Explicit AC";
  }
  return "Requirement";
}

function ScopeCriterionCard({
  requirement,
  index,
}: {
  requirement: PocSemanticRequirementView;
  index: number;
}) {
  const expected = criterionExpectedBehaviour(requirement);
  const decisionText = criterionDecisionExplanation(requirement);
  const guidance = criterionEvidenceGuidance(requirement);
  const missingBehaviour = criterionMissingBehaviour(requirement);
  const evidenceItems = requirement.evidence_items ?? [];
  const assertions = requirement.assertion_evidence ?? [];
  const prContribution = criterionPrContribution(requirement);
  const preexisting = criterionPreexistingBehaviour(requirement);
  const showActual = criterionShowsActualBehaviour(requirement);
  const diagnostics = requirement.inspection_diagnostics ?? null;
  const evidenceCount =
    evidenceItems.length ||
    requirement.direct_evidence.length +
      requirement.indirect_evidence.length +
      assertions.length;
  // Avoid repeating guidance content inside a second limitations list.
  const limitationItems = uniqueLimitationItems(requirement, guidance);

  return (
    <li className="cid-scope-criterion" data-testid="scope-criterion">
      <div className="cid-semantic-row-head">
        <Chip tone="neutral">
          {requirementOriginLabel(requirement)} {index + 1}
        </Chip>
        <Chip tone={semanticFulfilmentTone(requirement.classification)}>
          {semanticFulfilmentLabel(requirement.classification)}
        </Chip>
        {requirement.certainty ? (
          <Chip tone="neutral">{sentence(requirement.certainty)} certainty</Chip>
        ) : null}
      </div>
      <p className="cid-semantic-statement">{requirement.statement}</p>
      {decisionText ? <p className="cid-scope-decision">{decisionText}</p> : null}
      {guidance ? (
        <p className="cid-scope-guidance" data-testid="scope-criterion-guidance">
          {guidance}
        </p>
      ) : null}
      <div className="cid-scope-confidence" data-testid="scope-criterion-confidence">
        <span className="cid-scope-confidence-label">Evidence availability</span>
        <Chip tone={completenessTone(requirement.retrieval_complete)}>
          Repository retrieval: {completenessIndicatorLabel(requirement.retrieval_complete)}
        </Chip>
        <Chip tone={completenessTone(requirement.baseline_complete)}>
          Baseline comparison: {completenessIndicatorLabel(requirement.baseline_complete)}
        </Chip>
      </div>
      {requirement.retrieval_complete !== true || requirement.baseline_complete !== true ? (
        <p className="cid-note cid-scope-confidence-note">
          Incomplete retrieval or baseline comparison means we could not fully inspect evidence — it
          is not proof that functionality is absent.
        </p>
      ) : null}
      <dl className="cid-rows cid-scope-criterion-facts">
        {expected ? (
          <div>
            <dt>Expected behaviour</dt>
            <dd>{expected}</dd>
          </div>
        ) : null}
        {showActual ? (
          <div>
            <dt>Actual behaviour found</dt>
            <dd>{(requirement.actual_behaviour ?? "").trim()}</dd>
          </div>
        ) : null}
        {prContribution.length > 0 ? (
          <div>
            <dt>What this PR changed</dt>
            <dd>
              <Bullet items={prContribution} />
            </dd>
          </div>
        ) : null}
        {preexisting.length > 0 ? (
          <div>
            <dt>Already present before the PR</dt>
            <dd>
              <Bullet items={preexisting} />
            </dd>
          </div>
        ) : null}
        {missingBehaviour.length > 0 &&
        requirement.classification !== "not_implemented" ? (
          <div>
            <dt>Missing or incomplete</dt>
            <dd>
              <Bullet items={missingBehaviour} />
            </dd>
          </div>
        ) : null}
        {limitationItems.length > 0 ? (
          <div>
            <dt>Evidence notes</dt>
            <dd>
              <Bullet items={limitationItems} />
            </dd>
          </div>
        ) : null}
      </dl>
      <Expand
        summary="Evidence details"
        count={evidenceCount}
        testId={`scope-criterion-evidence-${index}`}
      >
        <ScopeEvidenceDetails
          requirement={requirement}
          evidenceItems={evidenceItems}
          assertions={assertions}
        />
      </Expand>
      {diagnostics ? (
        <Expand
          summary="Inspection diagnostics"
          testId={`scope-criterion-diagnostics-${index}`}
        >
          <ScopeInspectionDiagnostics diagnostics={diagnostics} />
        </Expand>
      ) : null}
    </li>
  );
}

function uniqueLimitationItems(
  requirement: PocSemanticRequirementView,
  guidance: string | null,
): string[] {
  const guidanceLower = (guidance ?? "").toLowerCase();
  const missingBehaviour = new Set(
    criterionMissingBehaviour(requirement).map((item) => item.toLowerCase()),
  );
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of [
    ...(requirement.limitations ?? []),
    ...(requirement.missing_evidence ?? []),
  ]) {
    const trimmed = item.trim();
    if (!trimmed) {
      continue;
    }
    const key = trimmed.toLowerCase();
    if (seen.has(key) || missingBehaviour.has(key)) {
      continue;
    }
    if (guidanceLower && guidanceLower.includes(key)) {
      continue;
    }
    seen.add(key);
    out.push(trimmed);
  }
  return out;
}

function ScopeInspectionDiagnostics({
  diagnostics,
}: {
  diagnostics: RequirementInspectionDiagnostics;
}) {
  return (
    <div className="cid-scope-diagnostics" data-testid="scope-inspection-diagnostics">
      <p className="cid-note">
        Packaging inspection signals only — not proof that required behaviour is missing.
      </p>
      <dl className="cid-rows">
        <div>
          <dt>Inadequate changed paths</dt>
          <dd>
            {diagnostics.inadequate_changed_path_count}
            {diagnostics.inadequate_changed_paths.length > 0 ? (
              <>
                {" "}
                (showing {diagnostics.inadequate_changed_paths.length}
                {diagnostics.inadequate_changed_path_count >
                diagnostics.inadequate_changed_paths.length
                  ? " of total"
                  : ""}
                )
                <div className="cid-chips" style={{ marginTop: "0.4rem" }}>
                  {diagnostics.inadequate_changed_paths.map((path) => (
                    <Chip key={path}>{path}</Chip>
                  ))}
                </div>
              </>
            ) : null}
          </dd>
        </div>
        <div>
          <dt>Definition selection (event counts)</dt>
          <dd>
            Discovered {diagnostics.definitions_discovered}; term-matching{" "}
            {diagnostics.definitions_term_matching}; selected {diagnostics.definitions_selected};{" "}
            term-matching unselected {diagnostics.definitions_term_matching_unselected}
          </dd>
        </div>
        <div>
          <dt>Window / excerpt omissions (event counts)</dt>
          <dd>
            Window regions omitted {diagnostics.window_regions_omitted}; changed-region compression{" "}
            {diagnostics.changed_regions_compressed}; relevant excerpt omission passes{" "}
            {diagnostics.relevant_excerpt_omissions}; final item clips {diagnostics.to_item_clips}
          </dd>
        </div>
      </dl>
    </div>
  );
}

function ScopeEvidenceDetails({
  requirement,
  evidenceItems,
  assertions,
}: {
  requirement: PocSemanticRequirementView;
  evidenceItems: PocSemanticEvidenceItemView[];
  assertions: string[];
}) {
  const directItems = evidenceItems.filter((item) => item.role !== "supporting");
  const supportingItems = evidenceItems.filter((item) => item.role === "supporting");
  const hasStructured = evidenceItems.length > 0;
  const fallbackDirect = requirement.direct_evidence;
  const fallbackSupporting = requirement.indirect_evidence;

  if (
    !hasStructured &&
    fallbackDirect.length === 0 &&
    fallbackSupporting.length === 0 &&
    assertions.length === 0 &&
    requirement.files.length === 0 &&
    requirement.symbols.length === 0
  ) {
    return <p className="cid-note">No evidence was returned for this criterion.</p>;
  }

  return (
    <div className="cid-scope-evidence">
      {requirement.files.length > 0 ? (
        <div>
          <h5>Repository paths</h5>
          <div className="cid-chips">
            {requirement.files.map((path) => (
              <Chip key={path}>{path}</Chip>
            ))}
          </div>
        </div>
      ) : null}
      {requirement.symbols.length > 0 ? (
        <div>
          <h5>Symbols</h5>
          <div className="cid-chips">
            {requirement.symbols.map((symbol) => (
              <Chip key={symbol}>{symbol}</Chip>
            ))}
          </div>
        </div>
      ) : null}
      {assertions.length > 0 ? (
        <div>
          <h5>Test assertions</h5>
          <p className="cid-note">Assertions associated with this criterion (not test names alone).</p>
          <Bullet items={assertions} />
        </div>
      ) : null}
      {hasStructured ? (
        <>
          <EvidenceItemList title="Direct evidence" items={directItems} empty="No direct evidence." />
          <EvidenceItemList
            title="Supporting context"
            items={supportingItems}
            empty="No supporting context."
            supporting
          />
        </>
      ) : (
        <>
          {fallbackDirect.length > 0 ? (
            <div>
              <h5>Direct evidence</h5>
              <Bullet items={fallbackDirect} />
            </div>
          ) : null}
          {fallbackSupporting.length > 0 ? (
            <div>
              <h5>Supporting context</h5>
              <p className="cid-note">Supporting only — not fulfilment proof.</p>
              <Bullet items={fallbackSupporting} />
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}

function EvidenceItemList({
  title,
  items,
  empty,
  supporting = false,
}: {
  title: string;
  items: PocSemanticEvidenceItemView[];
  empty: string;
  supporting?: boolean;
}) {
  return (
    <div>
      <h5>{title}</h5>
      {supporting ? (
        <p className="cid-note">Dependencies and discovery context are not fulfilment proof.</p>
      ) : null}
      {items.length === 0 ? (
        <p className="cid-note">{empty}</p>
      ) : (
        <ul className="cid-scope-evidence-items">
          {items.map((item, index) => (
            <li key={`${item.evidence_id ?? item.path ?? item.kind}-${index}`}>
              <div className="cid-chips">
                <Chip tone={supporting ? "warn" : "neutral"}>{sentence(item.kind)}</Chip>
                {item.novelty ? (
                  <Chip tone="neutral">{evidenceNoveltyLabel(item.novelty)}</Chip>
                ) : null}
                {item.provenance ? <Chip tone="neutral">{sentence(item.provenance)}</Chip> : null}
              </div>
              {item.path ? (
                <p>
                  <code>{item.path}</code>
                  {item.symbol ? <> · {item.symbol}</> : null}
                </p>
              ) : item.symbol ? (
                <p>{item.symbol}</p>
              ) : null}
              {item.excerpt ? <pre className="cid-scope-excerpt">{item.excerpt}</pre> : null}
              {item.note ? <p className="cid-note">{item.note}</p> : null}
            </li>
          ))}
        </ul>
      )}
    </div>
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
