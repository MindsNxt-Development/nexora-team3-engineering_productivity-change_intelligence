import { describe, expect, it } from "vitest";

import {
  filterPrsForMetric,
  parseUnifiedDiffPatch,
  resolvePrRepository,
} from "@/features/engineering-metrics/codeChurnDiffUtils";

describe("resolvePrRepository", () => {
  it("parses owner and repo from a GitHub pull request URL", () => {
    expect(
      resolvePrRepository(
        "https://github.com/indiacollab/India-collaboration-frontend/pull/10",
        null,
      ),
    ).toEqual({ owner: "indiacollab", repo: "India-collaboration-frontend" });
  });

  it("falls back to the selected repository when the URL is missing", () => {
    expect(
      resolvePrRepository(null, { owner: "acme", repo: "api" }),
    ).toEqual({ owner: "acme", repo: "api" });
  });
});

describe("parseUnifiedDiffPatch", () => {
  it("returns an empty array when the patch is missing", () => {
    expect(parseUnifiedDiffPatch(null)).toEqual([]);
    expect(parseUnifiedDiffPatch("")).toEqual([]);
  });

  it("parses hunk headers with old and new line numbers", () => {
    const lines = parseUnifiedDiffPatch(
      [
        "@@ -1,3 +1,4 @@",
        " context",
        "-removed",
        "+added",
        "+also",
        " still",
      ].join("\n"),
    );
    expect(lines[0]).toMatchObject({ kind: "hunk", oldLine: null, newLine: null });
    expect(lines[1]).toMatchObject({ kind: "context", text: "context", oldLine: 1, newLine: 1 });
    expect(lines[2]).toMatchObject({ kind: "del", text: "removed", oldLine: 2, newLine: null });
    expect(lines[3]).toMatchObject({ kind: "add", text: "added", oldLine: null, newLine: 2 });
    expect(lines[4]).toMatchObject({ kind: "add", text: "also", oldLine: null, newLine: 3 });
    expect(lines[5]).toMatchObject({ kind: "context", text: "still", oldLine: 3, newLine: 4 });
  });
});

describe("filterPrsForMetric", () => {
  const prs = [
    {
      size_available: true,
      additions: 10,
      deletions: 0,
    },
    {
      size_available: true,
      additions: 0,
      deletions: 4,
    },
    {
      size_available: false,
      additions: 5,
      deletions: 5,
    },
  ];

  it("keeps measured PRs with additions", () => {
    expect(filterPrsForMetric(prs, "additions")).toHaveLength(1);
    expect(filterPrsForMetric(prs, "additions")[0].additions).toBe(10);
  });

  it("keeps measured PRs with deletions", () => {
    expect(filterPrsForMetric(prs, "deletions")).toHaveLength(1);
    expect(filterPrsForMetric(prs, "deletions")[0].deletions).toBe(4);
  });
});
