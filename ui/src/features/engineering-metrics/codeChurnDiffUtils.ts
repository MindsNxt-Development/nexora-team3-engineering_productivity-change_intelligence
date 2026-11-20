/**
 * Display helpers for the Code Churn interactive diff explorer.
 * Parses GitHub PR URLs and unified-diff patches without fabricating content.
 */

export interface ResolvedPrRepo {
  owner: string;
  repo: string;
}

/** Resolve owner/repo from a PR html_url, falling back to the selected repository. */
export function resolvePrRepository(
  htmlUrl: string | null | undefined,
  fallback: ResolvedPrRepo | null,
): ResolvedPrRepo | null {
  if (htmlUrl) {
    const match = /github\.com\/([^/]+)\/([^/]+)\/pull\/\d+/i.exec(htmlUrl);
    if (match) {
      return { owner: match[1], repo: match[2] };
    }
  }
  return fallback;
}

export type DiffLineKind = "context" | "add" | "del" | "meta" | "hunk";

export interface DiffLine {
  kind: DiffLineKind;
  text: string;
  oldLine: number | null;
  newLine: number | null;
}

/**
 * Parse a GitHub unified-diff `patch` string into display rows.
 * Returns an empty array for blank input; never invents code lines.
 */
export function parseUnifiedDiffPatch(patch: string | null | undefined): DiffLine[] {
  if (!patch) {
    return [];
  }
  const lines = patch.replace(/\r\n/g, "\n").split("\n");
  const rows: DiffLine[] = [];
  let oldLine = 0;
  let newLine = 0;

  for (const raw of lines) {
    if (raw.startsWith("@@")) {
      const hunk = /^@@\s+-(\d+)(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@/.exec(raw);
      if (hunk) {
        oldLine = Number(hunk[1]);
        newLine = Number(hunk[2]);
      }
      rows.push({ kind: "hunk", text: raw, oldLine: null, newLine: null });
      continue;
    }
    if (raw.startsWith("\\")) {
      rows.push({ kind: "meta", text: raw, oldLine: null, newLine: null });
      continue;
    }
    if (raw.startsWith("+")) {
      rows.push({
        kind: "add",
        text: raw.slice(1),
        oldLine: null,
        newLine: newLine++,
      });
      continue;
    }
    if (raw.startsWith("-")) {
      rows.push({
        kind: "del",
        text: raw.slice(1),
        oldLine: oldLine++,
        newLine: null,
      });
      continue;
    }
    // Context line (leading space) or bare line from truncated patches.
    const text = raw.startsWith(" ") ? raw.slice(1) : raw;
    rows.push({
      kind: "context",
      text,
      oldLine: oldLine++,
      newLine: newLine++,
    });
  }
  return rows;
}

export type ChurnDiffMetric = "additions" | "deletions";

export function filterPrsForMetric<
  T extends { size_available: boolean; additions: number | null; deletions: number | null },
>(prs: T[], metric: ChurnDiffMetric): T[] {
  return prs.filter((pr) => {
    if (!pr.size_available) {
      return false;
    }
    if (metric === "additions") {
      return (pr.additions ?? 0) > 0;
    }
    return (pr.deletions ?? 0) > 0;
  });
}
