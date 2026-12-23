import type {
  PocDependencyEdge,
  PocPullRequest,
  PocSemanticEvidenceItemView,
  PocSemanticRequirementView,
  ScopeFulfilmentCounters,
} from "@/types/changeIntelligence";

export type Readable = (value: string | null | undefined) => string;

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

export function readableFor(pullRequest: PocPullRequest): Readable {
  const known: Array<[string, string]> = pullRequest.tests.map((test) => [
    test.recommendation_id,
    test.name,
  ]);
  if (pullRequest.task.task_id) {
    known.push([pullRequest.task.task_id, pullRequest.task.title ?? "the linked task"]);
  }
  return (value) => {
    if (!value) {
      return "";
    }
    let out = value;
    for (const [id, name] of known) {
      out = out.split(id).join(name);
    }
    return out
      .replace(/github:pull_request:[\w.-]+:(\d+)/g, "PR #$1")
      .replace(/github:repository:[\w.-]+#(\d+)/g, "PR #$1")
      .replace(/github:repository:[\w.-]+/g, pullRequest.repository_name)
      .replace(/\s*@[0-9a-f]{7,}\b/g, "")
      .replace(/\b(?:req|rd-\w+|team\d+)[\w-]*:[\w:.#-]+/g, "")
      .replace(/\b[\w./-]+\.[A-Za-z0-9]+#\d+\b/g, "")
      .replace(/\bNormalised hunk\s+from\s+\w+\s+to\s+\w+:\s*[^.]*\.?/gi, "")
      .replace(/\b[a-z][\w-]*:[0-9a-f]{8,}(?::[\w-]+)*/g, "")
      .replace(/\s*\(Phase [\d.]+\)/g, "")
      .replace(/\bPR→task\b/g, "pull request to task")
      .replace(/\bPR->task\b/g, "pull request to task")
      .replace(/\bTeam 2 pull-request association\b/g, "task association")
      .replace(/\bTeam 2 fields\b/g, "task fields")
      .replace(/\bTeam 2\b/g, "task")
      .replace(/\bTeam 1\b/g, "organisation")
      .replace(
        /(\d+)((?:\s+[\w-]+)*)\s+relationship\(s\)/g,
        (_match, count: string, middle: string) =>
          `${count}${middle} ${Number(count) === 1 ? "relationship" : "relationships"}`,
      )
      .replace(
        /(\d+)((?:\s+[\w-]+)*)\s+observation\(s\)/g,
        (_match, count: string, middle: string) =>
          `${count}${middle} ${Number(count) === 1 ? "observation" : "observations"}`,
      )
      .replace(
        /(\d+)((?:\s+[\w-]+)*)\s+recommendation\(s\)/g,
        (_match, count: string, middle: string) =>
          `${count}${middle} ${Number(count) === 1 ? "recommendation" : "recommendations"}`,
      )
      .replace(/: ([a-z]+(?:_[a-z]+)+)$/, (_match, words: string) => `: ${words.replaceAll("_", " ")}`)
      .replace(/\(\s*[,;]?\s*\)/g, "")
      .replace(/\(\s+/g, "(")
      .replace(/\s+\)/g, ")")
      .replace(/\s+([,.;:])/g, "$1")
      .replace(/\s{2,}/g, " ")
      .trim();
  };
}

export function changeSummaryParts(summary: string | null): string[] | null {
  if (!summary) {
    return null;
  }
  const parts: string[] = [];
  for (const segment of summary.replace(/\.$/, "").split(";").map((item) => item.trim())) {
    const completeness = /^diff completeness=(\w+)$/.exec(segment);
    const commits = /^(\d+) commit\(s\)$/.exec(segment);
    const contributors = /^(\d+) contributor identit(?:y|ies|y\(ies\))$/.exec(segment);
    if (/^\d+ changed file\(s\)$/.test(segment)) {
      continue;
    } else if (completeness) {
      const value = completeness[1].replaceAll("_", " ");
      parts.push(`${value.charAt(0).toUpperCase()}${value.slice(1)} diff`);
    } else if (commits) {
      parts.push(plural(Number(commits[1]), "commit", "commits"));
    } else if (contributors) {
      parts.push(plural(Number(contributors[1]), "contributor", "contributors"));
    } else {
      return null;
    }
  }
  return parts;
}

export interface FileChangeNote {
  components: string[];
  usedBy: string[];
}

function modulePath(path: string): string {
  return path.replace(/\.[^./]+$/, "").replaceAll("/", ".");
}

export function fileChangeNotes(pullRequest: PocPullRequest): Map<string, FileChangeNote> {
  const notes = new Map<string, FileChangeNote>();
  const noteFor = (path: string) => {
    let note = notes.get(path);
    if (!note) {
      note = { components: [], usedBy: [] };
      notes.set(path, note);
    }
    return note;
  };
  for (const edge of pullRequest.impact.edges) {
    if (!edge.changed_path) {
      continue;
    }
    if (edge.changed_path === edge.impacted_path) {
      const name = /Component '([^']+)' changed/.exec(edge.explanation)?.[1];
      const note = noteFor(edge.changed_path);
      if (name && name !== modulePath(edge.changed_path) && !note.components.includes(name)) {
        note.components.push(name);
      }
    } else {
      const note = noteFor(edge.changed_path);
      if (!note.usedBy.includes(edge.impacted_path)) {
        note.usedBy.push(edge.impacted_path);
      }
    }
  }
  for (const note of notes.values()) {
    note.components.sort((left, right) => left.localeCompare(right));
  }
  return notes;
}

export function changeVerb(changeType: string): string {
  switch (changeType) {
    case "added":
      return "Adds";
    case "deleted":
      return "Removes";
    case "renamed":
      return "Renames";
    default:
      return "Changes";
  }
}

const SYMBOL_CHANGE_LABELS: Record<string, string> = {
  added: "Added",
  modified: "Modified",
  deleted: "Removed",
  removed: "Removed",
};

export function symbolChangeLabel(change: string): string {
  return SYMBOL_CHANGE_LABELS[change] ?? change.replaceAll("_", " ");
}

/** Group symbols by their own change kind. Never borrow the file-level change type. */
export function symbolChangeSummary(
  symbols: Array<{ name: string; kind?: string; change: string }>,
  options: { includeKind?: boolean } = {},
): string | null {
  if (symbols.length === 0) {
    return null;
  }
  const includeKind = options.includeKind === true;
  const order = ["added", "modified", "deleted", "removed"];
  const groups = new Map<string, string[]>();
  for (const symbol of symbols) {
    const label = symbolChangeLabel(symbol.change);
    const name = includeKind && symbol.kind
      ? `${symbol.name} (${symbol.kind.replaceAll("_", " ")})`
      : symbol.name;
    const existing = groups.get(label) ?? [];
    if (!existing.includes(name)) {
      existing.push(name);
    }
    groups.set(label, existing);
  }
  const parts: string[] = [];
  for (const key of order) {
    const label = SYMBOL_CHANGE_LABELS[key];
    const names = label ? groups.get(label) : undefined;
    if (names && names.length > 0) {
      parts.push(`${label} ${names.join(", ")}`);
      groups.delete(label);
    }
  }
  for (const [label, names] of groups) {
    parts.push(`${label} ${names.join(", ")}`);
  }
  return parts.join("; ");
}

export function dependencyEdges(edges: PocDependencyEdge[]): PocDependencyEdge[] {
  const seen = new Set<string>();
  return edges.filter((edge) => {
    if (edge.changed_path === edge.impacted_path) {
      return false;
    }
    const key = `${edge.changed_path ?? ""}|${edge.relationship}|${edge.impacted_path}`;
    if (seen.has(key)) {
      return false;
    }
    seen.add(key);
    return true;
  });
}

export function relationshipLabel(relationship: string): string {
  switch (relationship) {
    case "confirmed_call":
      return "called from";
    case "confirmed_import":
      return "imported by";
    default:
      return relationship.replaceAll("_", " ");
  }
}

export function isIndirectEdge(edge: PocDependencyEdge): boolean {
  return /^Indirect impact\b/.test(edge.explanation);
}

export function edgeLabel(edge: PocDependencyEdge): string {
  return isIndirectEdge(edge) ? "indirectly used by" : relationshipLabel(edge.relationship);
}

export function distinctItems(items: string[], exclude: string[] = []): string[] {
  const skip = new Set(exclude);
  return Array.from(new Set(items)).filter((item) => !skip.has(item));
}

export interface TestRecommendationSummary {
  points: number | null;
  explanation: string;
}

function joinNames(names: string[]): string {
  return names.join(", ");
}

type RelationshipVerb = "calls" | "calls_method" | "creates" | "imports" | "relates";

interface RelationshipClause {
  impact: string | undefined;
  verb: RelationshipVerb;
  names: string[];
}

function relationshipVerb(relationship: string): RelationshipVerb {
  switch (relationship) {
    case "calls_function":
      return "calls";
    case "calls_method":
      return "calls_method";
    case "instantiates_class":
      return "creates";
    case "imports_symbol":
    case "imports_module":
      return "imports";
    default:
      return "relates";
  }
}

function relationshipClauses(evidence: string): RelationshipClause[] | null {
  const clauses: RelationshipClause[] = [];
  for (const segment of evidence.split("; ")) {
    const match = /^(?:(direct|transitive) )?([a-z]+(?:_[a-z]+)*) evidence for (.+)$/.exec(segment);
    if (!match) {
      return null;
    }
    const names = match[3].split(",").map((name) => name.trim()).filter(Boolean);
    const verb = relationshipVerb(match[2]);
    const existing = clauses.find((clause) => clause.impact === match[1] && clause.verb === verb);
    if (existing) {
      existing.names.push(...names.filter((name) => !existing.names.includes(name)));
    } else if (names.length > 0) {
      clauses.push({ impact: match[1], verb, names });
    }
  }
  return clauses.length > 0 ? clauses : null;
}

function singleClauseSentence({ impact, verb, names }: RelationshipClause): string {
  const list = joinNames(names);
  const transitive = impact === "transitive";
  switch (verb) {
    case "calls":
    case "calls_method": {
      const target = verb === "calls_method" ? `method ${list}` : list;
      return transitive
        ? `Reaches ${target} through another module; ${list} is changed in this pull request.`
        : `Directly calls ${target}, which is changed in this pull request.`;
    }
    case "creates":
      return transitive
        ? `Creates an instance of ${list} through another module; ${list} is changed in this pull request.`
        : `Directly creates an instance of ${list}, which is changed in this pull request.`;
    case "imports":
      return transitive
        ? `Depends on ${list} through another module; it does not import it directly.`
        : `Directly imports ${list} from code changed in this pull request.`;
    default:
      return transitive
        ? `Relates to ${list} through another module, which is changed in this pull request.`
        : impact === "direct"
          ? `Directly relates to ${list}, which is changed in this pull request.`
          : `Relates to ${list}, which is changed in this pull request.`;
  }
}

function clausePhrase({ impact, verb, names }: RelationshipClause): string {
  const list = joinNames(names);
  const prefix = impact === "transitive" ? "" : impact === "direct" ? "directly " : "";
  const via = impact === "transitive" ? " through another module" : "";
  switch (verb) {
    case "calls":
      return `${prefix}${impact === "transitive" ? "reaches" : "calls"} ${list}${via}`;
    case "calls_method":
      return `${prefix}${impact === "transitive" ? "reaches" : "calls"} method ${list}${via}`;
    case "creates":
      return `${prefix}creates an instance of ${list}${via}`;
    case "imports":
      return impact === "transitive" ? `depends on ${list}${via}` : `${prefix}imports ${list}`;
    default:
      return `${prefix}relates to ${list}${via}`;
  }
}

export function summarizeRecommendation(reason: string): TestRecommendationSummary {
  const points = /\bScore (\d+)\b/.exec(reason);
  const evidence = /because it has (.+?)\. Score \d+/.exec(reason);
  const clauses = evidence ? relationshipClauses(evidence[1]) : null;
  let explanation = "Has a static relationship to code changed in this pull request.";
  if (clauses && clauses.length === 1) {
    explanation = singleClauseSentence(clauses[0]);
  } else if (clauses) {
    const phrases = clauses.map(clausePhrase).join("; ");
    explanation = `${phrases.charAt(0).toUpperCase()}${phrases.slice(1)}. Each of these is changed in this pull request.`;
  }
  return { points: points ? Number(points[1]) : null, explanation };
}

export function fileCount(count: number): string {
  return plural(count, "file", "files");
}

export function impactSummary(pullRequest: PocPullRequest): string | null {
  if (!pullRequest.impact.available) {
    return null;
  }
  const edges = dependencyEdges(pullRequest.impact.edges);
  const dependants = Array.from(new Set(edges.map((edge) => edge.impacted_path)));
  const changed = pullRequest.files.length;
  const files = `${fileCount(changed)} changed`;
  if (dependants.length === 0) {
    return `${files}; no other dependent files were identified.`;
  }
  return `${files}; ${plural(dependants.length, "other dependent file was", "other dependent files were")} identified.`;
}

export function impactStatusLabel(status: PocPullRequest["impact"]["status"]): string {
  switch (status) {
    case "complete":
      return "Complete";
    case "partial":
      return "Partial";
    case "insufficient_evidence":
      return "Insufficient evidence";
    default:
      return "Unavailable";
  }
}

export const NEEDS_REVIEW_LABEL = "Needs review: judges disagreed";
const NEEDS_REVIEW_DETAIL =
  "The fulfilment judges gave different labels and none had a majority, so this criterion is not counted as delivered.";

export function scopeClassificationLabel(classification: string): string {
  switch (classification) {
    case "in_scope":
      return "In scope";
    case "partially_in_scope":
      return "Partly in scope";
    case "out_of_scope":
      return "Out of scope";
    default:
      return "Uncertain";
  }
}

/** Primary Scope Validation decision derived from Phase 8.2 semantic overall. */
export type PrimaryScopeDecision =
  | "in_scope"
  | "partially_in_scope"
  | "out_of_scope"
  | "insufficient_evidence"
  | "analysis_failed";

/**
 * Map semantic overall → primary UI decision.
 * Lexical Module 5 labels must not override this result.
 */
export function primaryScopeDecision(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
): PrimaryScopeDecision {
  if (semantic?.scope_decision?.analysis_status === "analysis_failed") {
    return "analysis_failed";
  }
  const verdict = semantic?.scope_decision?.scope_verdict;
  if (
    verdict === "in_scope" ||
    verdict === "partially_in_scope" ||
    verdict === "out_of_scope" ||
    verdict === "insufficient_evidence"
  ) {
    return verdict;
  }
  return "insufficient_evidence";
}

export function primaryScopeLabel(
  decision: PrimaryScopeDecision,
  reason?: string | null,
): string {
  switch (decision) {
    case "in_scope":
      return "In Scope";
    case "partially_in_scope":
      return "Partially In Scope — includes unrelated changes";
    case "out_of_scope":
      return "Out of Scope";
    case "insufficient_evidence":
      return "Insufficient Evidence";
    case "analysis_failed":
      return reason?.trim()
        ? `Analysis failed — ${reason.trim()}`
        : "Analysis failed";
  }
}

export function analysisFailureReason(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
): string | null {
  const reason = semantic?.scope_decision?.analysis_failure_reason;
  return reason?.trim() ? reason.trim() : null;
}

export type SemanticFileScopeBucket = "in_scope" | "partially_in_scope" | "out_of_scope";

export interface SemanticFileScopeGroups {
  in_scope: string[];
  partially_in_scope: string[];
  out_of_scope: string[];
}

/**
 * Present authoritative backend semantic file groups.
 *
 * Stage 3: the API derives groups via ``derive_semantic_file_scope_groups``.
 * The frontend only presents those lists. A legacy fallback remains for older
 * payloads that omit the backend fields.
 */
export function semanticFileScopeGroups(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
): SemanticFileScopeGroups {
  if (
    semantic &&
    (Array.isArray(semantic.in_scope_files) ||
      Array.isArray(semantic.partially_in_scope_files) ||
      Array.isArray(semantic.out_of_scope_files))
  ) {
    return {
      in_scope: [...(semantic.in_scope_files ?? [])],
      partially_in_scope: [...(semantic.partially_in_scope_files ?? [])],
      out_of_scope: [...(semantic.out_of_scope_files ?? [])],
    };
  }
  return legacySemanticFileScopeGroupsFallback(semantic);
}

/** @deprecated Prefer backend ``in_scope_files`` / ``partially_in_scope_files`` / ``out_of_scope_files``. */
function legacySemanticFileScopeGroupsFallback(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
): SemanticFileScopeGroups {
  const nonAuthoritative = new Set([
    "title",
    "description",
    "assignment",
    "project",
    "repository_association",
    "dependency",
  ]);
  const bucketFor = (classification: string): SemanticFileScopeBucket | null => {
    switch (classification) {
      case "implements":
      case "modified":
        return "in_scope";
      case "partially_implements":
        return "partially_in_scope";
      case "unrelated":
      case "not_implemented":
      case "contradicts":
        return "out_of_scope";
      case "related_supporting":
      case "ambiguous":
      case "insufficient_evidence":
      case "needs_review":
        // Already-implemented / unproven is not "partially implemented by this PR".
        return null;
      default:
        // Unknown classifications are omitted (not forced into a bucket).
        return null;
    }
  };
  const byPath = new Map<string, Set<SemanticFileScopeBucket>>();
  for (const requirement of semantic?.requirements ?? []) {
    const source = (requirement.source_kind ?? "").trim().toLowerCase();
    if (source && nonAuthoritative.has(source)) {
      continue;
    }
    if (
      requirement.classification !== "implements" &&
      requirement.classification !== "modified" &&
      requirement.classification !== "partially_implements" &&
      requirement.classification !== "unrelated" &&
      requirement.classification !== "not_implemented" &&
      requirement.classification !== "contradicts"
    ) {
      continue;
    }
    const bucket = bucketFor(requirement.classification);
    if (!bucket) {
      continue;
    }
    for (const path of requirement.files) {
      const trimmed = path.trim();
      if (!trimmed) {
        continue;
      }
      const buckets = byPath.get(trimmed) ?? new Set<SemanticFileScopeBucket>();
      buckets.add(bucket);
      byPath.set(trimmed, buckets);
    }
  }
  const groups: SemanticFileScopeGroups = {
    in_scope: [],
    partially_in_scope: [],
    out_of_scope: [],
  };
  for (const [path, buckets] of [...byPath.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    let resolved: SemanticFileScopeBucket;
    if (buckets.has("in_scope") && buckets.has("out_of_scope")) {
      resolved = "partially_in_scope";
    } else if (buckets.has("in_scope") && buckets.has("partially_in_scope")) {
      resolved = "partially_in_scope";
    } else if (buckets.has("in_scope")) {
      resolved = "in_scope";
    } else if (buckets.has("partially_in_scope")) {
      resolved = "partially_in_scope";
    } else {
      resolved = "out_of_scope";
    }
    groups[resolved].push(path);
  }
  return groups;
}

export function semanticFulfilmentLabel(classification: string): string {
  switch (classification) {
    case "implements":
      return "Implemented";
    case "modified":
      return "Modified";
    case "partially_implements":
      return "Partially Completed";
    case "related_supporting":
      return "Already Implemented";
    case "unrelated":
      return "Out of Scope";
    case "not_implemented":
      return "Not Completed";
    case "contradicts":
      return "Contradicts";
    case "insufficient_evidence":
      return "Insufficient Evidence";
    case "ambiguous":
      return "Insufficient Evidence";
    case "needs_review":
      return NEEDS_REVIEW_LABEL;
    default: {
      const label = classification.replaceAll("_", " ");
      return label.charAt(0).toUpperCase() + label.slice(1);
    }
  }
}

export interface SemanticCriterionCounts {
  total: number;
  implemented: number;
  modified: number;
  partiallyImplemented: number;
  notImplemented: number;
  insufficientEvidence: number;
  alreadyImplemented: number;
  outOfScope: number;
  contradicts: number;
}

/** Authoritative requirement rows: explicit AC, else inferred, else all rows. */
export function scopeAcceptanceCriteria(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
): NonNullable<PocPullRequest["scope"]["semantic"]>["requirements"] {
  const rows = semantic?.requirements ?? [];
  const criteria = rows.filter(
    (row) => (row.source_kind ?? "").trim().toLowerCase() === "acceptance_criterion",
  );
  if (criteria.length > 0) {
    return criteria;
  }
  const inferred = rows.filter(
    (row) =>
      (row.source_kind ?? "").trim().toLowerCase() === "inferred_from_task" ||
      (row.requirement_origin ?? "").trim().toLowerCase() === "inferred_from_task",
  );
  return inferred.length > 0 ? inferred : rows;
}

export interface ScopeDashboardMetrics {
  total: number;
  satisfied: number;
  implementedInPr: number;
  alreadyImplemented: number;
  notCompleted: number;
  unsatisfied: number;
}

/** Dashboard metrics derived only from recorded requirement classifications. */
export function scopeDashboardMetrics(
  counts: SemanticCriterionCounts,
): ScopeDashboardMetrics {
  const implementedInPr = counts.implemented + counts.modified;
  const alreadyImplemented = counts.alreadyImplemented;
  const satisfied = implementedInPr + alreadyImplemented;
  const unsatisfied = Math.max(0, counts.total - satisfied);
  return {
    total: counts.total,
    satisfied,
    implementedInPr,
    alreadyImplemented,
    notCompleted: unsatisfied,
    unsatisfied,
  };
}

export function semanticCriterionCounts(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
): SemanticCriterionCounts {
  const rows = scopeAcceptanceCriteria(semantic);
  const counts: SemanticCriterionCounts = {
    total: rows.length,
    implemented: 0,
    modified: 0,
    partiallyImplemented: 0,
    notImplemented: 0,
    insufficientEvidence: 0,
    alreadyImplemented: 0,
    outOfScope: 0,
    contradicts: 0,
  };
  for (const row of rows) {
    switch (row.classification) {
      case "implements":
        counts.implemented += 1;
        break;
      case "modified":
        counts.modified += 1;
        break;
      case "partially_implements":
        counts.partiallyImplemented += 1;
        break;
      case "not_implemented":
        counts.notImplemented += 1;
        break;
      case "insufficient_evidence":
      case "ambiguous":
        counts.insufficientEvidence += 1;
        break;
      case "related_supporting":
        counts.alreadyImplemented += 1;
        break;
      case "unrelated":
        counts.outOfScope += 1;
        break;
      case "contradicts":
        counts.contradicts += 1;
        break;
      default:
        counts.insufficientEvidence += 1;
    }
  }
  return counts;
}

/** Each criterion sits in exactly one bucket, so the buckets sum to ``total``. */
export function countersAreConsistent(
  counters: ScopeFulfilmentCounters,
  criteriaShown: number,
): boolean {
  const buckets =
    counters.implemented_in_pr +
    counters.partially +
    counters.already_implemented +
    counters.not_completed +
    counters.unproven +
    (counters.needs_review ?? 0);
  return counters.total === criteriaShown && buckets === counters.total;
}

/**
 * Criterion counters. The API derives them from ``fulfilment_summary``; the
 * recount from per-criterion classifications serves legacy payloads and any
 * published counters that do not count the shown criteria exactly once.
 */
export function scopeFulfilmentCounters(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
): ScopeFulfilmentCounters {
  const published = semantic?.fulfilment_counters;
  if (
    published &&
    published.total > 0 &&
    countersAreConsistent(published, scopeAcceptanceCriteria(semantic).length)
  ) {
    return { ...published };
  }
  const counters: ScopeFulfilmentCounters = {
    total: 0,
    satisfied: 0,
    implemented_in_pr: 0,
    partially: 0,
    already_implemented: 0,
    not_completed: 0,
    unproven: 0,
    needs_review: 0,
  };
  for (const row of scopeAcceptanceCriteria(semantic)) {
    counters.total += 1;
    switch (row.classification) {
      case "needs_review":
        counters.needs_review = (counters.needs_review ?? 0) + 1;
        break;
      case "implements":
      case "modified":
        counters.implemented_in_pr += 1;
        break;
      case "related_supporting":
        counters.already_implemented += 1;
        break;
      case "partially_implements":
        counters.partially += 1;
        break;
      case "not_implemented":
      case "unrelated":
      case "contradicts":
        counters.not_completed += 1;
        break;
      default:
        counters.unproven += 1;
    }
  }
  counters.satisfied = counters.implemented_in_pr + counters.already_implemented;
  return counters;
}

/** Completion wording, independent of the scope verdict. */
export function scopeCompletionLine(
  counters: ScopeFulfilmentCounters,
  targetBranch?: string | null,
): string {
  const { total } = counters;
  if (total === 0) {
    return "No criteria were assessed.";
  }
  const criteria = total === 1 ? "criterion" : "criteria";
  if (counters.implemented_in_pr === total) {
    return `${total} of ${total} ${criteria} delivered`;
  }
  const branch = targetBranch?.trim() || "base";
  if (counters.already_implemented === total) {
    return `${total} of ${total} ${criteria} already on ${branch}`;
  }
  const parts: string[] = [];
  if (counters.implemented_in_pr > 0) parts.push(`${counters.implemented_in_pr} delivered`);
  if (counters.partially > 0) parts.push(`${counters.partially} partially`);
  if (counters.not_completed > 0) parts.push(`${counters.not_completed} not delivered`);
  if (counters.already_implemented > 0) {
    parts.push(`${counters.already_implemented} already on ${branch}`);
  }
  if (counters.unproven > 0) parts.push(`${counters.unproven} unproven`);
  if ((counters.needs_review ?? 0) > 0) parts.push(`${counters.needs_review} needs review`);
  return parts.join(", ");
}

const SCOPE_CLAUSE: Record<Exclude<PrimaryScopeDecision, "analysis_failed">, string> = {
  in_scope: "the PR contains only task-related changes.",
  partially_in_scope: "the PR also includes changes unrelated to the task.",
  out_of_scope: "the PR's changes are unrelated to the task.",
  insufficient_evidence: "the evidence is insufficient to judge the PR's scope.",
};

/** One sentence combining completion (from counters) and scope (from the verdict). */
export function scopeSummarySentence(
  decision: PrimaryScopeDecision,
  counters: ScopeFulfilmentCounters,
): string {
  const scope = decision === "analysis_failed" ? null : SCOPE_CLAUSE[decision];
  const { total } = counters;
  let completion: string;
  if (total === 0) {
    completion = "No criteria were assessed";
  } else if (counters.implemented_in_pr === total) {
    completion = "All criteria delivered";
  } else if (counters.satisfied === total && counters.implemented_in_pr === 0) {
    completion = "All criteria were already implemented before this PR";
  } else if (counters.satisfied === total) {
    completion = "All criteria satisfied, some by existing code";
  } else if (counters.implemented_in_pr === 0 && counters.partially === 0) {
    completion = "No criteria delivered";
  } else {
    completion = `${counters.implemented_in_pr} of ${total} criteria delivered`;
  }
  return scope ? `${completion}; ${scope}` : `${completion}.`;
}

export function criterionDecisionExplanation(
  requirement: NonNullable<PocPullRequest["scope"]["semantic"]>["requirements"][number],
): string {
  const concise = (requirement.decision_explanation ?? "").trim();
  if (concise) {
    return concise;
  }
  return (requirement.explanation ?? "").trim();
}

const INTERPRETATION_PREAMBLE =
  /^Interpreted expected behaviour:[\s\S]*?(?:\.\s+|\n+)(?=(?:The |This |Diff |Evidence |Pre-existing |Unchanged |Existing |Returning |Borrow))/i;

const CONCLUSION_CUES = [
  "The PR ",
  "This PR ",
  "Requirement-relevant behaviour",
  "Diff evidence",
  "Pre-existing behaviour",
  "Already implemented",
  "Evidence indicates",
  "No evidence",
  "Available evidence",
  "The requirement",
];

function looksLikeInterpretationDump(text: string): boolean {
  return (
    /\.\s*\./.test(text) ||
    /(?:^|[.]\s+)(?:The output is|The quantity requested|Inputs include|Failure occurs|Success occurs|Preconditions:)/i.test(
      text,
    )
  );
}

function shortenConclusion(text: string): string {
  if (text.length <= 280) {
    return text;
  }
  const cut = text.slice(0, 277);
  const breakAt = Math.max(cut.lastIndexOf(". "), cut.lastIndexOf("; "));
  const shortened = (breakAt >= 80 ? cut.slice(0, breakAt + 1) : cut).trim();
  return `${shortened}…`;
}

const INTERNAL_EXPLANATION_PATTERNS = [
  /Recovered as already implemented before this PR from validated baseline\/pre-existing Phase-2 evidence after LLM assessment was unavailable or rejected\.?/gi,
  /after LLM assessment was unavailable or rejected\.?/gi,
  /validated baseline\/pre-existing Phase-2 evidence/gi,
  /Baseline excerpts establish the distinctive expected behaviour without PR-introduced fulfilment\.?/gi,
];

function classificationFallbackExplanation(
  classification: string,
  statement?: string | null,
): string {
  switch (classification) {
    case "implements":
      return "This pull request implements the requested behaviour.";
    case "modified":
      return "This pull request changes pre-existing behaviour in a requirement-relevant way.";
    case "related_supporting": {
      const requested = (statement ?? "").trim().replace(/\.$/, "");
      if (requested) {
        return `${requested}. This behaviour is already present in the baseline implementation. This PR did not introduce this behaviour.`;
      }
      return "This behaviour was already present in the baseline implementation. This PR did not introduce this behaviour.";
    }
    case "partially_implements":
      return "The available evidence shows only partial completion of the requested behaviour.";
    case "not_implemented":
      return "The requested behaviour was not completed.";
    case "unrelated":
      return "The analysed changes do not address this requirement.";
    case "insufficient_evidence":
    case "ambiguous":
      return "Available evidence was not enough to confirm fulfilment; this is not proof that the behaviour is absent.";
    case "needs_review":
      return NEEDS_REVIEW_DETAIL;
    default:
      return "";
  }
}

/** Business-facing conclusion text; does not invent fulfilment. */
export function criterionConclusionExplanation(
  requirement: PocSemanticRequirementView,
): string {
  let text = criterionDecisionExplanation(requirement);
  if (!text) {
    return classificationFallbackExplanation(
      requirement.classification,
      requirement.statement,
    );
  }
  text = text
    .replace(INTERPRETATION_PREAMBLE, "")
    .replace(/\s*Evidence:\s*(?:reqev-[\w-]+(?:,\s*)?)+/gi, "")
    .replace(/\s*Assessment semantics:\s*.+$/i, "");
  for (const pattern of INTERNAL_EXPLANATION_PATTERNS) {
    text = text.replace(pattern, " ");
  }
  text = text.replace(/\s+/g, " ").trim();
  if (looksLikeInterpretationDump(text)) {
    let cueAt = -1;
    for (const cue of CONCLUSION_CUES) {
      const index = text.indexOf(cue);
      if (index >= 0 && (cueAt < 0 || index < cueAt)) {
        cueAt = index;
      }
    }
    if (cueAt > 0) {
      text = text.slice(cueAt).trim();
    }
  }
  if (!text) {
    return classificationFallbackExplanation(
      requirement.classification,
      requirement.statement,
    );
  }
  return shortenConclusion(text);
}

const INDIRECT_EVIDENCE_KINDS = new Set([
  "dependency",
  "dependency_relation",
  "changed_symbol",
  "symbol_change",
  "lexical_overlap",
]);

const SOURCE_EVIDENCE_KINDS = new Set([
  "diff",
  "head_source",
  "baseline_source",
  "neighbour_context",
  "assertion",
  "test",
  "implementation_hunk",
  "test_hunk",
  "baseline_excerpt",
]);

const ATTRIBUTED_CARD_KINDS = new Set([
  "implementation_hunk",
  "test_hunk",
  "baseline_excerpt",
]);

const GENERIC_PRIMARY_TOKENS = new Set([
  "member",
  "members",
  "book",
  "books",
  "loan",
  "loans",
  "user",
  "users",
  "order",
  "item",
  "items",
  "successful",
  "available",
  "stock",
  "capacity",
  "copies",
  "clear",
  "current",
]);

const STOP_WORDS = new Set([
  "a",
  "an",
  "the",
  "of",
  "to",
  "for",
  "and",
  "or",
  "must",
  "not",
  "be",
  "is",
  "are",
  "can",
  "should",
  "with",
  "from",
  "that",
  "this",
  "when",
  "each",
  "into",
]);

function noveltyIsPreexisting(novelty: string | null | undefined): boolean {
  const value = (novelty ?? "").trim().toLowerCase();
  return value === "pre_existing" || value === "unchanged";
}

function classificationKeepsBaselineContext(classification: string): boolean {
  return (
    classification === "related_supporting" ||
    classification === "modified" ||
    classification === "partially_implements" ||
    classification === "not_implemented"
  );
}

function classificationHidesNoncoveringBaseline(classification: string): boolean {
  return (
    classification === "insufficient_evidence" ||
    classification === "ambiguous" ||
    classification === "needs_review" ||
    classification === "unrelated" ||
    classification === "related_supporting"
  );
}

function normalizeEvidenceText(value: string | null | undefined): string {
  return (value ?? "").replace(/\s+/g, " ").trim();
}

function excerptCitedAsDirect(
  item: PocSemanticEvidenceItemView,
  directEvidence: string[],
): boolean {
  if (directEvidence.length === 0) {
    return true;
  }
  const excerpt = normalizeEvidenceText(item.excerpt);
  if (!excerpt) {
    return (item.role ?? "").trim().toLowerCase() === "direct";
  }
  const excerptPrefix = excerpt.slice(0, 80);
  return directEvidence.some((entry) => {
    const cited = normalizeEvidenceText(entry);
    if (!cited) {
      return false;
    }
    return cited.includes(excerptPrefix) || excerpt.includes(cited.slice(0, 80));
  });
}

function tokenizeEvidenceText(value: string | null | undefined): string[] {
  return (value ?? "")
    .toLowerCase()
    .split(/[^a-z0-9_]+/)
    .flatMap((token) => token.split("_"))
    .map((token) => token.trim())
    .filter((token) => token.length > 2 && !STOP_WORDS.has(token));
}

function stemEvidenceToken(token: string): string {
  let value = token.toLowerCase();
  for (const suffix of [
    "ations",
    "ation",
    "tions",
    "tion",
    "ments",
    "ment",
    "ings",
    "ing",
    "ies",
    "ied",
    "ers",
    "er",
    "ed",
    "es",
    "s",
  ]) {
    if (value.length - suffix.length >= 4 && value.endsWith(suffix)) {
      value = value.slice(0, -suffix.length);
      break;
    }
  }
  if (value.endsWith("e") && value.length > 4) {
    value = value.slice(0, -1);
  }
  return value;
}

function tokensMatch(left: string, right: string): boolean {
  if (left === right) {
    return true;
  }
  const leftStem = stemEvidenceToken(left);
  const rightStem = stemEvidenceToken(right);
  if (leftStem === rightStem && leftStem.length >= 4) {
    return true;
  }
  const shorter = leftStem.length <= rightStem.length ? leftStem : rightStem;
  const longer = leftStem.length <= rightStem.length ? rightStem : leftStem;
  return shorter.length >= 4 && longer.startsWith(shorter);
}

function addedDiffSymbols(excerpt: string): string[] {
  const names = new Set<string>();
  for (const match of excerpt.matchAll(/^\+\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][\w]*)/gm)) {
    names.add(match[1]);
  }
  return [...names];
}

export function evidenceSymbolName(item: PocSemanticEvidenceItemView): string | null {
  const named = (item.symbol ?? "").trim();
  if (named) {
    return named;
  }
  const excerpt = item.excerpt ?? "";
  const kind = (item.kind ?? "").trim().toLowerCase();
  if (kind === "implementation_hunk" || kind === "test_hunk") {
    return null;
  }
  if (kind === "diff") {
    const added = addedDiffSymbols(excerpt);
    return added.length === 1 ? added[0] : null;
  }
  const defined =
    /(?:^|\n)\s*(?:async\s+)?def\s+([A-Za-z_][\w]*)/.exec(excerpt) ??
    /(?:^|\n)\s*class\s+([A-Za-z_][\w]*)/.exec(excerpt);
  if (defined) {
    return defined[1];
  }
  const inventoried = /Symbol '([^']+)'/.exec(excerpt);
  return inventoried?.[1] ?? null;
}

export function evidenceLineRange(item: PocSemanticEvidenceItemView): string | null {
  const start = item.start_line;
  const end = item.end_line;
  if (typeof start === "number" && start > 0) {
    if (typeof end === "number" && end > start) {
      return `Lines ${start}–${end}`;
    }
    return `Line ${start}`;
  }
  const hunk = /@@\s+-\d+(?:,\d+)?\s+\+(\d+)(?:,(\d+))?\s+@@/.exec(item.excerpt ?? "");
  if (!hunk) {
    return null;
  }
  const line = Number(hunk[1]);
  const span = hunk[2] ? Number(hunk[2]) : 1;
  if (!Number.isFinite(line) || line < 1) {
    return null;
  }
  if (span > 1) {
    return `Lines ${line}–${line + span - 1}`;
  }
  return `Line ${line}`;
}

export function evidenceSourceUrl(item: PocSemanticEvidenceItemView): string | null {
  const url = (item.source_url ?? item.html_url ?? "").trim();
  return /^https?:\/\//i.test(url) ? url : null;
}

/** Short preview of an existing excerpt; does not invent source text. */
export function conciseEvidenceExcerpt(
  excerpt: string | null | undefined,
  maxLines = 8,
): string {
  const lines = (excerpt ?? "").replace(/\s+$/g, "").split("\n");
  if (lines.length <= maxLines) {
    return lines.join("\n");
  }
  return `${lines.slice(0, maxLines).join("\n")}\n…`;
}

export function evidenceOriginLabel(item: PocSemanticEvidenceItemView): string {
  const kind = (item.kind ?? "").trim().toLowerCase();
  if (kind === "diff" || kind === "implementation_hunk" || kind === "test_hunk") {
    return "PR diff";
  }
  if (kind === "baseline_excerpt") {
    return "Pre-existing baseline";
  }
  if ((item.novelty ?? "").trim().toLowerCase() === "introduced_by_pr") {
    return "Changed in this PR";
  }
  if (kind === "baseline_source" || noveltyIsPreexisting(item.novelty)) {
    return "Pre-existing baseline";
  }
  if (kind === "head_source") {
    return "Current source";
  }
  if (kind === "assertion" || kind === "test") {
    return "Test assertion";
  }
  return "Direct evidence";
}

function itemIsDisplayableEvidence(item: PocSemanticEvidenceItemView): boolean {
  const kind = (item.kind ?? "").trim().toLowerCase();
  if (INDIRECT_EVIDENCE_KINDS.has(kind)) {
    return false;
  }
  if (kind && !SOURCE_EVIDENCE_KINDS.has(kind)) {
    return false;
  }
  return Boolean((item.excerpt ?? "").trim() || (item.path ?? "").trim());
}

function evidenceKindRank(kind: string): number {
  switch (kind) {
    case "baseline_source":
      return 6;
    case "head_source":
      return 5;
    case "assertion":
      return 5;
    case "diff":
      return 4;
    case "neighbour_context":
      return 3;
    case "test":
      return 2;
    default:
      return 1;
  }
}

function requirementMatchText(requirement: PocSemanticRequirementView): string {
  return [requirement.statement, requirement.expected_behaviour, ...(requirement.symbols ?? [])]
    .filter(Boolean)
    .join(" ");
}

function evidenceRelevanceScore(
  item: PocSemanticEvidenceItemView,
  requirement: PocSemanticRequirementView,
  citedDirect: string[],
): number {
  const kind = (item.kind ?? "").trim().toLowerCase();
  const role = (item.role ?? "").trim().toLowerCase();
  const classification = requirement.classification;
  const symbol = evidenceSymbolName(item);
  let score = evidenceKindRank(kind);
  if (role === "direct") {
    score += 12;
  }
  if (symbol && (requirement.symbols ?? []).includes(symbol)) {
    score += 40;
  }
  if (citedDirect.length > 0 && excerptCitedAsDirect(item, citedDirect)) {
    score += 24;
  }
  const requirementTokens = tokenizeEvidenceText(requirementMatchText(requirement)).filter(
    (token) => !GENERIC_PRIMARY_TOKENS.has(token),
  );
  const leadTokens = tokenizeEvidenceText(requirement.statement)
    .filter((token) => !GENERIC_PRIMARY_TOKENS.has(token))
    .slice(0, 3);
  const symbolTokens = tokenizeEvidenceText(symbol);
  const excerptTokens = tokenizeEvidenceText(item.excerpt);
  const matched = new Set<string>();
  for (const token of requirementTokens) {
    if (symbolTokens.some((candidate) => tokensMatch(token, candidate))) {
      matched.add(token);
      score += 16;
    } else if (excerptTokens.some((candidate) => tokensMatch(token, candidate))) {
      matched.add(token);
      score += 4;
    }
  }
  if (leadTokens.some((token) => symbolTokens.some((candidate) => tokensMatch(token, candidate)))) {
    score += 18;
  }
  const primaryToken = leadTokens.find((token) => !GENERIC_PRIMARY_TOKENS.has(token));
  if (
    primaryToken &&
    symbolTokens.some((candidate) => tokensMatch(primaryToken, candidate))
  ) {
    score += 36;
  }
  if (classificationKeepsBaselineContext(classification) && noveltyIsPreexisting(item.novelty)) {
    score += 18;
  }
  if (
    (classification === "implements" || classification === "modified") &&
    ((item.novelty ?? "").trim().toLowerCase() === "introduced_by_pr" || kind === "diff")
  ) {
    score += 16;
  }
  if (
    classification === "related_supporting" &&
    (item.novelty ?? "").trim().toLowerCase() === "introduced_by_pr"
  ) {
    score -= 18;
  }
  if (kind === "neighbour_context") {
    score -= 4;
  }
  return score;
}

function evidenceGroupKey(item: PocSemanticEvidenceItemView): string {
  const path = (item.path ?? "").trim();
  const symbol = evidenceSymbolName(item) ?? "";
  const kind = (item.kind ?? "").trim().toLowerCase();
  if (kind === "assertion" || kind === "test") {
    return `assertion|${normalizeEvidenceText(item.excerpt)}`;
  }
  if (kind === "diff") {
    return `diff|${path}`;
  }
  if (symbol) {
    return `symbol|${path}|${symbol}`;
  }
  return `excerpt|${path}|${normalizeEvidenceText(item.excerpt).slice(0, 80)}`;
}

/**
 * Strongest distinct evidence for the recorded classification.
 * Duplicate symbols, helper neighbours, and inventory rows are dropped.
 */
export function directScopeEvidenceItems(
  requirement: PocSemanticRequirementView,
): PocSemanticEvidenceItemView[] {
  if (
    requirement.classification === "not_implemented" ||
    requirement.classification === "unrelated"
  ) {
    return [];
  }
  const items = requirement.evidence_items ?? [];
  const attributed = items.filter((item) =>
    ATTRIBUTED_CARD_KINDS.has((item.kind ?? "").trim().toLowerCase()),
  );
  if (attributed.length > 0) {
    if (requirement.classification === "related_supporting") {
      return attributed.filter(
        (item) => (item.kind ?? "").trim().toLowerCase() === "baseline_excerpt",
      );
    }
    return attributed.filter((item) => {
      const kind = (item.kind ?? "").trim().toLowerCase();
      return kind === "implementation_hunk" || kind === "test_hunk";
    });
  }
  const allowedPaths = new Set(
    (requirement.files ?? []).map((path) => path.trim()).filter(Boolean),
  );
  const citedDirect = (requirement.direct_evidence ?? []).filter((entry) => entry.trim());
  const hasAssertion = items.some(
    (item) => (item.kind ?? "").trim().toLowerCase() === "assertion",
  );
  const ranked: Array<{ item: PocSemanticEvidenceItemView; score: number }> = [];

  for (const item of items) {
    if (!itemIsDisplayableEvidence(item)) {
      continue;
    }
    const kind = (item.kind ?? "").trim().toLowerCase();
    if (kind === "test" && hasAssertion) {
      continue;
    }
    if (
      classificationHidesNoncoveringBaseline(requirement.classification) &&
      noveltyIsPreexisting(item.novelty) &&
      (kind === "baseline_source" || kind === "neighbour_context" || kind === "head_source") &&
      requirement.classification !== "related_supporting"
    ) {
      continue;
    }
    const path = (item.path ?? "").trim();
    if (allowedPaths.size > 0 && path && !allowedPaths.has(path)) {
      continue;
    }
    ranked.push({
      item,
      score: evidenceRelevanceScore(item, requirement, citedDirect),
    });
  }

  ranked.sort((left, right) => {
    if (right.score !== left.score) {
      return right.score - left.score;
    }
    return evidenceKindRank((right.item.kind ?? "").toLowerCase()) -
      evidenceKindRank((left.item.kind ?? "").toLowerCase());
  });

  const bestByGroup = new Map<string, { item: PocSemanticEvidenceItemView; score: number }>();
  for (const entry of ranked) {
    const key = evidenceGroupKey(entry.item);
    const current = bestByGroup.get(key);
    if (!current || entry.score > current.score) {
      bestByGroup.set(key, entry);
    }
  }

  const grouped = [...bestByGroup.values()].sort((left, right) => right.score - left.score);
  if (grouped.length === 0) {
    return [];
  }
  const primaryToken = tokenizeEvidenceText(requirement.statement).find(
    (token) => !GENERIC_PRIMARY_TOKENS.has(token),
  );
  const primaryMatches =
    primaryToken
      ? grouped.filter((entry) => {
          const symbolTokens = tokenizeEvidenceText(evidenceSymbolName(entry.item));
          return symbolTokens.some((candidate) => tokensMatch(primaryToken, candidate));
        })
      : [];
  const pool = primaryMatches.length > 0 ? primaryMatches : grouped;
  const bestScore = pool[0].score;
  const hasFunctionSource = pool.some((entry) => {
    const kind = (entry.item.kind ?? "").trim().toLowerCase();
    return kind === "head_source" || kind === "baseline_source" || kind === "neighbour_context";
  });
  const selected = pool
    .filter((entry, index) => {
      const kind = (entry.item.kind ?? "").trim().toLowerCase();
      if (kind === "assertion" || kind === "test") {
        return true;
      }
      if (
        kind === "diff" &&
        hasFunctionSource &&
        requirement.classification !== "insufficient_evidence" &&
        requirement.classification !== "ambiguous"
      ) {
        return false;
      }
      if (index === 0) {
        return true;
      }
      return entry.score >= Math.max(24, bestScore - 18);
    })
    .slice(0, 4)
    .map((entry) => entry.item);
  for (const entry of grouped) {
    const kind = (entry.item.kind ?? "").trim().toLowerCase();
    if (
      (kind === "assertion" || kind === "test") &&
      !selected.includes(entry.item)
    ) {
      selected.push(entry.item);
    }
  }
  return selected;
}

export function directScopeEvidenceFallback(requirement: PocSemanticRequirementView): string[] {
  if (directScopeEvidenceItems(requirement).length > 0) {
    return [];
  }
  return [...(requirement.direct_evidence ?? [])].filter((item) => item.trim());
}

export function evidenceSupportExplanation(
  item: PocSemanticEvidenceItemView,
  classification: string,
): string | null {
  const note = (item.note ?? "").trim();
  if (
    note &&
    !/not fulfilment proof|discovery only|phase-2|llm assessment|recovered as/i.test(note)
  ) {
    return note;
  }
  const origin = evidenceOriginLabel(item);
  const symbol = evidenceSymbolName(item);
  const subject = symbol
    ? symbol === "module level"
      ? "module level"
      : `${symbol}()`
    : "This excerpt";
  if (origin === "PR diff" || origin === "Changed in this PR") {
    return `${subject} is the pull-request change cited for this conclusion.`;
  }
  if (origin === "Pre-existing baseline" || classification === "related_supporting") {
    return `${subject} was already present before this pull request.`;
  }
  if (classification === "implements" || classification === "modified") {
    return `${subject} is cited as direct evidence for the recorded conclusion.`;
  }
  return null;
}

export function criterionBehaviourNotes(items: string[]): string[] {
  return items.filter((item) => {
    const text = item.trim();
    if (!text || text.length > 240) {
      return false;
    }
    return !/^(?:Pre-existing behaviour in |@@ |def |class )/i.test(text);
  });
}

/** File names to show when no acceptance criteria or requirements were returned. */
export function scopeFallbackFileNames(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
): string[] {
  const names: string[] = [];
  const seen = new Set<string>();
  const add = (path: string | null | undefined) => {
    const trimmed = (path ?? "").trim();
    if (!trimmed || seen.has(trimmed)) {
      return;
    }
    seen.add(trimmed);
    names.push(trimmed);
  };
  for (const requirement of semantic?.requirements ?? []) {
    for (const path of requirement.files ?? []) {
      add(path);
    }
  }
  const groups = semanticFileScopeGroups(semantic);
  for (const path of [...groups.in_scope, ...groups.partially_in_scope, ...groups.out_of_scope]) {
    add(path);
  }
  return names;
}

export function criterionExpectedBehaviour(
  requirement: NonNullable<PocPullRequest["scope"]["semantic"]>["requirements"][number],
): string | null {
  const expected = (requirement.expected_behaviour ?? "").trim();
  if (expected) {
    return expected;
  }
  const supported = requirement.supported_behaviours?.[0]?.trim();
  return supported || null;
}

export function semanticOverallLabel(overall: string | null | undefined): string {
  if (!overall) {
    return "Not evaluated";
  }
  switch (overall) {
    case "fully_addressed":
      return "In Scope";
    case "partially_addressed":
      return "Partially In Scope — includes unrelated changes";
    case "supporting_only":
      return "In Scope";
    case "unsupported":
      return "Out of Scope";
    case "contradicted":
      return "Contradicted";
    case "insufficient_evidence":
      return "Insufficient Evidence";
    case "ambiguous":
      return "Insufficient Evidence";
    case "not_evaluated":
      return "Not evaluated";
    default: {
      const label = overall.replaceAll("_", " ");
      return label.charAt(0).toUpperCase() + label.slice(1);
    }
  }
}

/** Humanize evidence novelty for PoC readers (wire values unchanged). */
export function evidenceNoveltyLabel(novelty: string | null | undefined): string {
  switch ((novelty ?? "").trim().toLowerCase()) {
    case "introduced_by_pr":
      return "New in this PR";
    case "pre_existing":
      return "Existed before this PR";
    case "unchanged":
      return "Unchanged from baseline";
    case "removed_by_pr":
      return "Removed by this PR";
    case "unknown":
      return "Origin not established";
    default: {
      if (!novelty) {
        return "Origin not established";
      }
      const label = novelty.replaceAll("_", " ");
      return label.charAt(0).toUpperCase() + label.slice(1);
    }
  }
}

const SCOPE_REQUIREMENT_SORT_ORDER: Record<string, number> = {
  not_implemented: 0,
  partially_implements: 1,
  insufficient_evidence: 2,
  ambiguous: 2,
  needs_review: 2,
  implements: 3,
  modified: 4,
  related_supporting: 5,
  unrelated: 6,
  contradicts: 7,
};

/** PoC card order: gaps and uncertainty first, then delivered / already present. */
export function sortScopeRequirements<
  T extends { classification: string; statement?: string },
>(requirements: T[]): T[] {
  return [...requirements].sort((left, right) => {
    const leftOrder = SCOPE_REQUIREMENT_SORT_ORDER[left.classification] ?? 50;
    const rightOrder = SCOPE_REQUIREMENT_SORT_ORDER[right.classification] ?? 50;
    if (leftOrder !== rightOrder) {
      return leftOrder - rightOrder;
    }
    return (left.statement ?? "").localeCompare(right.statement ?? "");
  });
}

export interface ScopeAnswerBanner {
  /** Short headline answering whether requested behaviour was satisfied. */
  headline: string;
  /** How satisfaction relates to this PR vs pre-existing work (and gaps). */
  detail: string;
}

/**
 * PoC answer banner: the headline combines completion (counters) and scope
 * (verdict); the detail is the completion line.
 */
export function scopeAnswerBanner(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
  counters: ScopeFulfilmentCounters,
  targetBranch?: string | null,
): ScopeAnswerBanner {
  if (!semantic?.available || counters.total === 0) {
    return {
      headline: "Scope fulfilment could not be assessed.",
      detail:
        "No acceptance criteria or inferred requirements were available, or semantic assessment is unavailable for this pull request.",
    };
  }
  const decision = primaryScopeDecision(semantic);
  if (decision === "analysis_failed") {
    const reason = analysisFailureReason(semantic);
    return {
      headline: reason ? `Analysis failed — ${reason}` : "Analysis failed",
      detail: "The latest judge call did not complete, so no scope verdict was published.",
    };
  }
  return {
    headline: scopeSummarySentence(decision, counters),
    detail: scopeCompletionLine(counters, targetBranch),
  };
}

/**
 * Concise note for insufficient-evidence / not-completed cards.
 * Uses completeness flags, limitations, and missing behaviour — does not invent gaps.
 */
export function criterionEvidenceGuidance(
  requirement: NonNullable<PocPullRequest["scope"]["semantic"]>["requirements"][number],
): string | null {
  const classification = requirement.classification;
  if (classification === "needs_review") {
    return NEEDS_REVIEW_DETAIL;
  }
  if (classification === "insufficient_evidence" || classification === "ambiguous") {
    if (requirement.baseline_candidate_inspection_complete === false) {
      return "Relevant baseline behaviour has not been fully inspected. Missing evidence is not proof that the behaviour is absent.";
    }
    return "Available evidence was not enough to confirm fulfilment; this is not proof that the behaviour is absent.";
  }
  if (classification === "not_implemented") {
    const missing = (
      requirement.missing_behaviour?.length
        ? requirement.missing_behaviour
        : requirement.unsupported_behaviours
    ).filter(Boolean);
    if (missing.length > 0) {
      return `Expected behaviour still missing: ${missing.slice(0, 3).join("; ")}.`;
    }
    return "Evidence indicates the requested behaviour was not completed in this pull request.";
  }
  return null;
}

/** Prefer preexisting list; avoid showing actual_behaviour when it only restates PR + preexisting. */
export function criterionPreexistingBehaviour(
  requirement: NonNullable<PocPullRequest["scope"]["semantic"]>["requirements"][number],
): string[] {
  if (requirement.already_present_before_pr?.length) {
    return [...requirement.already_present_before_pr];
  }
  return [...(requirement.preexisting_behaviour ?? [])];
}

export function criterionPrContribution(
  requirement: NonNullable<PocPullRequest["scope"]["semantic"]>["requirements"][number],
): string[] {
  return [...(requirement.pr_contribution ?? [])];
}

export function criterionMissingBehaviour(
  requirement: NonNullable<PocPullRequest["scope"]["semantic"]>["requirements"][number],
): string[] {
  if (requirement.missing_behaviour?.length) {
    return [...requirement.missing_behaviour];
  }
  return [...(requirement.unsupported_behaviours ?? [])];
}

/** True when actual_behaviour adds information beyond PR/preexisting bullets. */
export function criterionShowsActualBehaviour(
  requirement: NonNullable<PocPullRequest["scope"]["semantic"]>["requirements"][number],
): boolean {
  const actual = (requirement.actual_behaviour ?? "").trim();
  if (!actual) {
    return false;
  }
  const pr = criterionPrContribution(requirement);
  const preexisting = criterionPreexistingBehaviour(requirement);
  if (pr.length === 0 && preexisting.length === 0) {
    return true;
  }
  const joined = [...pr, ...preexisting].join("; ").trim();
  return actual !== joined && !joined.startsWith(actual) && actual !== joined.slice(0, 500);
}

export function changedSymbolText(symbol: { name: string; kind: string; change: string }): string {
  const kind = symbol.kind.replaceAll("_", " ");
  return `${symbol.name} (${kind}, ${symbolChangeLabel(symbol.change)})`;
}

export function commitMessageContext(messages: string[]): string | null {
  if (messages.length === 0) {
    return null;
  }
  const quoted = messages.map((message) => `“${message}”`).join("; ");
  return `Commit context (shared by every file in the commit, not only this one): ${quoted}.`;
}

export function formatScore(score: number): string {
  return String(Math.round(score * 100) / 100);
}

const RISK_LABELS: Record<string, string> = {
  behaviour_change: "behaviour change",
  interface_change: "interface change",
  cross_task_risk: "cross-task risk",
  blast_radius: "blast radius",
  scope_deviation: "scope deviation",
  validation: "validation",
  change_size: "change size",
  historical_reliability: "historical reliability",
};

export function riskLabel(name: string, capitalise = false): string {
  const label = RISK_LABELS[name] ?? name.replaceAll("_", " ").replace(/\bci\b/gi, "CI");
  return capitalise ? label.charAt(0).toUpperCase() + label.slice(1) : label;
}

type CrossTaskImpact = NonNullable<
  NonNullable<NonNullable<PocPullRequest["scope"]["semantic"]>["scope_decision"]>["cross_task_impacts"]
>[number];

export interface CrossTaskEvidence {
  file: string;
  symbol: string;
  line: string;
  lineNumber: number | null;
}

export interface CrossTaskExplanation {
  title: string;
  status: string;
  reason: string;
  delivery: "fully" | "partially" | null;
  missing: string;
  severity: string | null;
  evidence: CrossTaskEvidence[];
}

const TYPE_NAMES: Record<string, string> = {
  int: "an integer",
  integer: "an integer",
  float: "a fractional number",
  str: "text",
  string: "text",
  bool: "true or false",
  boolean: "true or false",
};

function plainType(value: string): string {
  const key = value.trim().toLowerCase();
  return TYPE_NAMES[key] ?? `\`${value.trim()}\``;
}

function bareLine(line: string): string {
  return line[0] === "+" || line[0] === "-" || line[0] === " " ? line.slice(1) : line;
}

function fieldType(line: string, field: string): string | null {
  const match = new RegExp(`^\\s*${field}\\s*:\\s*([^,=(]+)`).exec(bareLine(line));
  return match ? match[1].trim() : null;
}

function typeChange(pullRequest: PocPullRequest, field: string): { before: string | null; after: string | null } {
  let before: string | null = null;
  let after: string | null = null;
  const hunks = pullRequest.scope.semantic?.scope_decision?.hunk_attributions ?? [];
  for (const hunk of hunks) {
    for (const line of hunk.evidence_lines ?? []) {
      const kind = fieldType(line, field);
      if (!kind) continue;
      if (line.startsWith("-")) before = kind;
      if (line.startsWith("+")) after = kind;
    }
  }
  return { before, after };
}

function fractionalExample(pullRequest: PocPullRequest, field: string): string | null {
  const hunks = pullRequest.scope.semantic?.scope_decision?.hunk_attributions ?? [];
  for (const hunk of hunks) {
    for (const line of hunk.evidence_lines ?? []) {
      if (!line.startsWith("+")) continue;
      const match = new RegExp(`\\b${field}\\s*=\\s*(\\d+\\.\\d+)`).exec(bareLine(line));
      if (match) return match[1];
    }
  }
  return null;
}

function cleanReason(value: string): string {
  return value
    .replace(/^(?:Fully implemented|Largely implemented|Partially implemented)\.\s*/i, "")
    .replace(/^(?:Largely|Partially) implemented:\s*/i, "")
    .replace(/\bPartial:\s*/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function asSentence(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return "";
  const body = trimmed.charAt(0).toUpperCase() + trimmed.slice(1);
  return /[.!?]$/.test(body) ? body : `${body}.`;
}

function taskTitle(item: CrossTaskImpact, readable: Readable): string {
  const title = readable(item.title).trim();
  if (title && !/^(?:team\d+:|req:)/i.test(title)) return title;
  return "Another project task";
}

function evidenceRows(item: CrossTaskImpact): CrossTaskEvidence[] {
  const rows: CrossTaskEvidence[] = [];
  for (const entry of item.evidence ?? []) {
    if (typeof entry === "string") {
      if (entry.trim()) rows.push({ file: "", symbol: "", line: entry, lineNumber: null });
      continue;
    }
    const line = entry.line ?? "";
    if (!line.trim() && !entry.file) continue;
    rows.push({
      file: entry.file ?? "",
      symbol: entry.symbol ?? "",
      line,
      lineNumber: typeof entry.line_number === "number" ? entry.line_number : null,
    });
  }
  return rows.slice(0, 3);
}

function oneLineReason(pullRequest: PocPullRequest, item: CrossTaskImpact, title: string, reason: string): string {
  const typeMatch = /changes the type of ([A-Za-z_]\w*)/i.exec(reason);
  if (typeMatch) {
    const field = typeMatch[1];
    const { before, after } = typeChange(pullRequest, field);
    const evidenceAfter = evidenceRows(item)
      .map((entry) => fieldType(entry.line, field))
      .find((value): value is string => Boolean(value));
    const next = after ?? evidenceAfter ?? null;
    const example = fractionalExample(pullRequest, field);
    if (before && next && before !== next) {
      const fractional = next.toLowerCase() === "float" && (before.toLowerCase() === "int" || before.toLowerCase() === "integer");
      const now = fractional
        ? `a fractional number${example ? ` such as \`${example}\`` : ""}`
        : plainType(next);
      return `This PR changes \`${field}\` from ${plainType(before)} to ${now}, which ${title} may depend on.`;
    }
    return `This PR changes how \`${field}\` is represented, which ${title} may depend on.`;
  }
  const behaviour = /A modified symbol changes behaviour this task's criteria rely on:\s*([A-Za-z_]\w*)/i.exec(reason);
  if (behaviour) {
    return `This PR changes how \`${behaviour[1]}\` behaves, and ${title} relies on that behaviour.`;
  }
  const overlap = /Both pull requests edit ([A-Za-z_]\w*)/i.exec(reason);
  if (overlap) {
    return `This PR and another pull request both change \`${overlap[1]}\`, so the two may overlap.`;
  }
  const renamed = /removes or renames ([A-Za-z_]\w*)/i.exec(reason);
  if (renamed) {
    return `This PR removes or renames \`${renamed[1]}\`, which ${title} may still rely on.`;
  }
  if (reason) return asSentence(reason.replace(/^The pull request\b/i, "This PR"));
  return `This PR changes code that ${title} may depend on.`;
}

export function crossTaskExplanation(
  pullRequest: PocPullRequest,
  item: CrossTaskImpact,
  readable: Readable,
): CrossTaskExplanation {
  const title = taskTitle(item, readable);
  const status = readable(item.status).trim() || "Status not given";
  const delivers = item.impact_type === "implements_other_task";
  const deliveryValue = (item.delivery ?? "").toLowerCase();
  const delivery = delivers ? (deliveryValue === "fully" ? "fully" : "partially") : null;
  const missing = delivers && delivery === "partially" ? (item.missing ?? "").trim() : "";
  const severity = item.impact_type === "conflict_risk" ? (item.severity ?? "").trim() || null : null;
  return {
    title,
    status,
    reason: oneLineReason(pullRequest, item, title, cleanReason(readable(item.reason))),
    delivery,
    missing,
    severity,
    evidence: evidenceRows(item),
  };
}

export function riskFactors(pullRequest: PocPullRequest): Array<{ name: string; score: number }> {
  return pullRequest.risk.dimensions
    .filter((dimension) => dimension.scored && dimension.score !== null)
    .map((dimension) => ({ name: riskLabel(dimension.dimension), score: dimension.score as number }))
    .sort((left, right) => right.score - left.score);
}
