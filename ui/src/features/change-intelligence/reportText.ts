import type { PocDependencyEdge, PocPullRequest } from "@/types/changeIntelligence";

export type Readable = (value: string | null | undefined) => string;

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
      .replace(/: ([a-z]+(?:_[a-z]+)+)$/, (_match, words: string) => `: ${words.replaceAll("_", " ")}`)
      .replace(/\(\s*[,;]?\s*\)/g, "")
      .replace(/\(\s+/g, "(")
      .replace(/\s+\)/g, ")")
      .replace(/\s+([,.;:])/g, "$1")
      .replace(/\s{2,}/g, " ")
      .trim();
  };
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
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

export function summarizeRecommendation(reason: string): TestRecommendationSummary {
  const points = /\bScore (\d+)\b/.exec(reason);
  const evidence =
    /because it has (?:(direct|transitive) )?([a-z]+(?:_[a-z]+)*) evidence for (.+?)\. Score \d+/.exec(reason);
  const names = evidence ? evidence[3].split(",").map((name) => name.trim()).filter(Boolean) : [];
  let explanation = "Has a static relationship to code changed in this pull request.";
  if (evidence && names.length > 0) {
    const transitive = evidence[1] === "transitive";
    const via = transitive ? " through another module" : "";
    switch (evidence[2]) {
      case "calls_function":
        explanation = transitive
          ? `Reaches ${joinNames(names)} through another module; ${joinNames(names)} is changed in this pull request.`
          : `Directly calls ${joinNames(names)}, which is changed in this pull request.`;
        break;
      case "imports_symbol":
      case "imports_module":
        explanation = transitive
          ? `Depends on ${joinNames(names)}${via}; it does not import it directly.`
          : `Directly imports ${joinNames(names)} from code changed in this pull request.`;
        break;
      default:
        explanation = transitive
          ? `Relates to ${joinNames(names)}${via}, which is changed in this pull request.`
          : evidence[1] === "direct"
            ? `Directly relates to ${joinNames(names)}, which is changed in this pull request.`
            : `Relates to ${joinNames(names)}, which is changed in this pull request.`;
    }
  }
  return { points: points ? Number(points[1]) : null, explanation };
}

export function impactSummary(pullRequest: PocPullRequest): string | null {
  if (!pullRequest.impact.available) {
    return null;
  }
  const edges = dependencyEdges(pullRequest.impact.edges);
  const dependants = Array.from(new Set(edges.map((edge) => edge.impacted_path)));
  const changed = pullRequest.files.length;
  const files = `${plural(changed, "file", "files")} changed`;
  if (dependants.length === 0) {
    return `${files}; no other file was found to depend on them.`;
  }
  return `${files}; ${plural(dependants.length, "other file depends", "other files depend")} on them.`;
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
