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
  const them = changed === 1 ? "it" : "them";
  if (dependants.length === 0) {
    return `${files}; no other file was found to depend on ${them}.`;
  }
  return `${files}; ${plural(dependants.length, "other file depends", "other files depend")} on ${them}.`;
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

export function semanticFulfilmentLabel(classification: string): string {
  switch (classification) {
    case "implements":
      return "Implements";
    case "partially_implements":
      return "Partially implements";
    case "related_supporting":
      return "Related supporting";
    case "unrelated":
      return "Unrelated";
    case "contradicts":
      return "Contradicts";
    case "insufficient_evidence":
      return "Insufficient evidence";
    case "ambiguous":
      return "Ambiguous";
    default: {
      const label = classification.replaceAll("_", " ");
      return label.charAt(0).toUpperCase() + label.slice(1);
    }
  }
}

export function semanticOverallLabel(overall: string | null | undefined): string {
  if (!overall) {
    return "Not evaluated";
  }
  switch (overall) {
    case "fully_addressed":
      return "Fully addressed";
    case "partially_addressed":
      return "Partially addressed";
    case "supporting_only":
      return "Supporting changes only";
    case "unsupported":
      return "Unsupported by the change";
    case "contradicted":
      return "Contradicted";
    case "insufficient_evidence":
      return "Insufficient evidence";
    case "ambiguous":
      return "Ambiguous";
    case "not_evaluated":
      return "Not evaluated";
    default: {
      const label = overall.replaceAll("_", " ");
      return label.charAt(0).toUpperCase() + label.slice(1);
    }
  }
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
