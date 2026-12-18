import type { PocDependencyEdge, PocPullRequest } from "@/types/changeIntelligence";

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
  | "insufficient_evidence";

/**
 * Map semantic overall → primary UI decision.
 * Lexical Module 5 labels must not override this result.
 */
export function primaryScopeDecision(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
): PrimaryScopeDecision {
  if (!semantic?.available || !semantic.overall) {
    return "insufficient_evidence";
  }
  switch (semantic.overall) {
    case "fully_addressed":
      // Includes all-already-implemented tasks (requested behaviour satisfied).
      return "in_scope";
    case "supporting_only":
      // Legacy payloads: already-implemented-only must read as IN SCOPE.
      return "in_scope";
    case "partially_addressed":
      return "partially_in_scope";
    case "unsupported":
    case "contradicted":
      return "out_of_scope";
    case "ambiguous":
    case "insufficient_evidence":
    case "not_evaluated":
      return "insufficient_evidence";
    default:
      return "insufficient_evidence";
  }
}

export function primaryScopeLabel(decision: PrimaryScopeDecision): string {
  switch (decision) {
    case "in_scope":
      return "In Scope";
    case "partially_in_scope":
      return "Partially Completed";
    case "out_of_scope":
      return "Out of Scope";
    case "insufficient_evidence":
      return "Insufficient Evidence";
  }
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
      return "In Scope — Implemented";
    case "modified":
      return "In Scope — Modified";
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

export function criterionDecisionExplanation(
  requirement: NonNullable<PocPullRequest["scope"]["semantic"]>["requirements"][number],
): string {
  const concise = (requirement.decision_explanation ?? "").trim();
  if (concise) {
    return concise;
  }
  return (requirement.explanation ?? "").trim();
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
      return "Partially Completed";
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

/** D1 completeness flag → Complete / Incomplete / Not available. */
export function completenessIndicatorLabel(
  value: boolean | null | undefined,
): "Complete" | "Incomplete" | "Not available" {
  if (value === true) {
    return "Complete";
  }
  if (value === false) {
    return "Incomplete";
  }
  return "Not available";
}

const SCOPE_REQUIREMENT_SORT_ORDER: Record<string, number> = {
  not_implemented: 0,
  partially_implements: 1,
  insufficient_evidence: 2,
  ambiguous: 2,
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
 * PoC answer banner. Does not equate fully_addressed with newly delivered PR work.
 */
export function scopeAnswerBanner(
  semantic: PocPullRequest["scope"]["semantic"] | null | undefined,
  counts: SemanticCriterionCounts,
): ScopeAnswerBanner {
  if (!semantic?.available || counts.total === 0) {
    return {
      headline: "Scope fulfilment could not be assessed.",
      detail:
        "No acceptance criteria or inferred requirements were available, or semantic assessment is unavailable for this pull request.",
    };
  }

  const prDelivered = counts.implemented + counts.modified;
  const already = counts.alreadyImplemented;
  const parts: string[] = [];
  if (prDelivered > 0) {
    parts.push(
      `${prDelivered} newly addressed by this PR (${counts.implemented} implemented, ${counts.modified} modified)`,
    );
  }
  if (already > 0) {
    parts.push(`${already} already implemented before this PR`);
  }
  if (counts.partiallyImplemented > 0) {
    parts.push(`${counts.partiallyImplemented} partially completed`);
  }
  if (counts.notImplemented > 0) {
    parts.push(`${counts.notImplemented} not completed`);
  }
  if (counts.insufficientEvidence > 0) {
    parts.push(`${counts.insufficientEvidence} could not be judged (insufficient evidence)`);
  }
  if (counts.outOfScope > 0) {
    parts.push(`${counts.outOfScope} out of scope`);
  }
  if (counts.contradicts > 0) {
    parts.push(`${counts.contradicts} contradicted`);
  }
  const distribution =
    parts.length > 0
      ? `Across ${counts.total} requirement${counts.total === 1 ? "" : "s"}: ${parts.join("; ")}.`
      : `Across ${counts.total} requirement${counts.total === 1 ? "" : "s"}.`;

  const satisfiedByPr = prDelivered > 0 && already === 0 && counts.partiallyImplemented === 0;
  const satisfiedByExisting =
    already > 0 && prDelivered === 0 && counts.partiallyImplemented === 0;
  const satisfiedByMix = prDelivered > 0 && already > 0;

  const decision = primaryScopeDecision(semantic);
  if (decision === "insufficient_evidence") {
    return {
      headline: "Evidence is insufficient to judge whether requested behaviour was implemented.",
      detail: `${distribution} Incomplete retrieval or baseline comparison means absence is not proven.`,
    };
  }
  if (decision === "out_of_scope") {
    return {
      headline: "Requested behaviour is not satisfied by this pull request.",
      detail: distribution,
    };
  }
  if (decision === "partially_in_scope" || counts.partiallyImplemented > 0 || counts.notImplemented > 0) {
    return {
      headline: "Requested behaviour is only partially completed.",
      detail: distribution,
    };
  }
  if (satisfiedByExisting) {
    return {
      headline: "Requested behaviour was already implemented before this PR.",
      detail: `${distribution} Overall status does not mean this PR newly delivered the work.`,
    };
  }
  if (satisfiedByMix) {
    return {
      headline: "Requested behaviour is satisfied by this PR and by pre-existing functionality.",
      detail: distribution,
    };
  }
  if (satisfiedByPr) {
    return {
      headline: "This PR addresses the requested behaviour.",
      detail: distribution,
    };
  }
  return {
    headline: semantic.summary?.trim()
      ? semantic.summary.trim()
      : semanticOverallLabel(semantic.overall),
    detail: distribution,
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
  if (classification === "insufficient_evidence" || classification === "ambiguous") {
    const bits: string[] = [];
    const retrieval = requirement.retrieval_complete;
    const baseline = requirement.baseline_complete;
    if (retrieval === false) {
      bits.push("repository evidence retrieval was incomplete");
    } else if (retrieval == null) {
      bits.push("repository evidence completeness was not available");
    }
    if (baseline === false) {
      bits.push("baseline comparison was incomplete or unavailable");
    } else if (baseline == null) {
      bits.push("baseline completeness was not available");
    }
    const missing = (requirement.missing_evidence ?? []).filter(Boolean);
    const limits = (requirement.limitations ?? []).filter(Boolean);
    // Prefer short missing-evidence notes; fall back to a single limitation line.
    if (missing.length > 0) {
      bits.push(`missing evidence: ${missing.slice(0, 2).join("; ")}`);
    } else if (limits.length > 0) {
      bits.push(limits[0]);
    }
    if (bits.length === 0) {
      return "Available evidence was not enough to confirm fulfilment; this is not proof that the behaviour is absent.";
    }
    return `Could not establish fulfilment because ${bits.join("; ")}. Incomplete evidence is not proof of absence.`;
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

export function riskLabel(name: string, capitalise = false): string {
  const label = name.replaceAll("_", " ").replace(/\bci\b/gi, "CI");
  return capitalise ? label.charAt(0).toUpperCase() + label.slice(1) : label;
}

export function riskFactors(pullRequest: PocPullRequest): Array<{ name: string; score: number }> {
  return pullRequest.risk.dimensions
    .filter((dimension) => dimension.scored && dimension.score !== null)
    .map((dimension) => ({ name: riskLabel(dimension.dimension), score: dimension.score as number }))
    .sort((left, right) => right.score - left.score);
}
