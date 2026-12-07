import { describe, expect, it } from "vitest";

import { dashboard } from "@/features/change-intelligence/changeIntelligence.fixtures";
import {
  changeSummaryParts,
  dependencyEdges,
  edgeLabel,
  fileChangeNotes,
  impactSummary,
  formatScore,
  riskFactors,
  riskLabel,
  summarizeRecommendation,
  readableFor,
} from "@/features/change-intelligence/reportText";

const pr88 = dashboard.pull_requests[0];
const readable = readableFor(pr88);

describe("readableFor", () => {
  it("replaces recommendation and task identifiers with their names", () => {
    expect(readable("Recommendation testrec:64f1788bb34fb8b1: no_execution_evidence")).toBe(
      "Recommendation test_checkout_reserves_inventory: no execution evidence",
    );
    expect(readable("Linked to team2:task:checkout-inventory-reservation")).toBe(
      "Linked to Reserve inventory during checkout",
    );
  });

  it("turns repository and pull request identifiers into readable labels", () => {
    expect(
      readable("Readiness for github:repository:shopcore-checkout#88 @222222222222: conditionally_ready"),
    ).toBe("Readiness for PR #88: conditionally ready");
    expect(
      readable(
        "Validation evidence for github:repository:shopcore-checkout@2222222222222222222222222222222222222222: provider=available",
      ),
    ).toBe("Validation evidence for shopcore/checkout: provider=available");
  });

  it("drops opaque hashes, requirement references, and phase numbers", () => {
    expect(readable("Recommended test (P0 testcase:198293e4e1fb0397) has no execution evidence")).toBe(
      "Recommended test (P0) has no execution evidence",
    );
    expect(
      readable(
        "Overlap with requirements (req:title:team2:task:x, req:ac:team2:task:x:1).",
      ),
    ).toBe("Overlap with requirements.");
    expect(readable("Graph edge edge:2a5b2a5ea72f01d40dcd has no target node")).toBe(
      "Graph edge has no target node",
    );
    expect(readable("Imports are resolved against the module index (Phase 5.3.4)")).toBe(
      "Imports are resolved against the module index",
    );
  });

  it("leaves ordinary text and file paths untouched", () => {
    expect(readable("Required CI check 'checkout-tests' failed")).toBe(
      "Required CI check 'checkout-tests' failed",
    );
    expect(readable("Recommended test (P1 tests/test_checkout.py) has no execution evidence")).toBe(
      "Recommended test (P1 tests/test_checkout.py) has no execution evidence",
    );
    expect(readable(null)).toBe("");
  });
});

describe("code change helpers", () => {
  it("summarises the change header into short labels", () => {
    expect(
      changeSummaryParts("3 changed file(s); diff completeness=complete; 1 commit(s); 3 contributor identity(ies)."),
    ).toEqual(["Complete diff", "1 commit", "3 contributors"]);
    expect(changeSummaryParts("Analysis skipped because no usable PR→task mapping is available.")).toBeNull();
    expect(changeSummaryParts(null)).toBeNull();
  });

  it("collects changed symbols and dependants per file without module names", () => {
    const notes = fileChangeNotes(pr88);
    expect(notes.get("shopcore/checkout.py")).toEqual({
      components: ["checkout"],
      usedBy: ["tests/test_checkout.py"],
    });
    expect(notes.get("shopcore/orders.py")).toEqual({ components: ["Order"], usedBy: [] });
  });

  it("keeps only cross-file dependency links, once each", () => {
    expect(dependencyEdges(pr88.impact.edges).map((edge) => edge.impacted_path)).toEqual([
      "tests/test_checkout.py",
    ]);
  });
});

describe("recommendation, impact and risk summaries", () => {
  it("turns a recommendation into points and a plain explanation", () => {
    const [calls, imports] = pr88.tests;
    expect(summarizeRecommendation(calls.reason)).toEqual({
      points: 100,
      explanation: "Directly calls checkout, which is changed in this pull request.",
    });
    expect(summarizeRecommendation(imports.reason)).toEqual({
      points: 65,
      explanation:
        "Directly imports checkout, shopcore.checkout from code changed in this pull request.",
    });
  });

  it("falls back to a generic sentence without leaking raw text or claiming a direct link", () => {
    expect(summarizeRecommendation("Something unexpected.")).toEqual({
      points: null,
      explanation: "Has a static relationship to code changed in this pull request.",
    });
  });

  it("never describes transitive evidence as direct", () => {
    const calls = summarizeRecommendation(
      "Recommend test_x because it has transitive calls_function evidence for reserve. Score 70 is the maximum approved evidence category.",
    );
    expect(calls.points).toBe(70);
    expect(calls.explanation).toBe(
      "Reaches reserve through another module; reserve is changed in this pull request.",
    );
    const imports = summarizeRecommendation(
      "Recommend tests/test_x.py because it has transitive imports_module evidence for shopcore.inventory. Score 40 is the maximum approved evidence category.",
    );
    expect(imports.explanation).toBe(
      "Depends on shopcore.inventory through another module; it does not import it directly.",
    );
    for (const summary of [calls, imports]) {
      expect(summary.explanation).not.toMatch(/^Directly/);
    }
  });

  it("labels indirect impact edges as indirect", () => {
    const indirect = {
      changed_path: "shopcore/inventory.py",
      relationship: "confirmed_call",
      impacted_path: "tests/test_checkout.py",
      explanation: "Indirect impact: 'test_checkout' depends on changed 'shopcore/inventory.py' via function_call (depth 2).",
    };
    expect(edgeLabel(indirect)).toBe("indirectly used by");
    expect(edgeLabel({ ...indirect, explanation: "Direct impact via function_call (depth 1)." })).toBe("called from");
  });

  it("summarises impact and orders risk factors", () => {
    expect(impactSummary(pr88)).toBe(
      "2 files changed; 1 other file depends on them.",
    );
    expect(impactSummary(dashboard.pull_requests[1])).toBeNull();
    expect(riskFactors(pr88)).toEqual([
      { name: "change complexity", score: 45 },
      { name: "CI validation", score: 0 },
    ]);
  });

  it("rounds scores and spells CI in capitals", () => {
    expect(formatScore(24.882353)).toBe("24.88");
    expect(formatScore(40)).toBe("40");
    expect(riskLabel("ci_validation", true)).toBe("CI validation");
  });
});
