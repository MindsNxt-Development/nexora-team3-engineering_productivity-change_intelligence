import { describe, expect, it } from "vitest";

import { dashboard } from "@/features/change-intelligence/changeIntelligence.fixtures";
import {
  changeSummaryParts,
  commitMessageContext,
  dependencyEdges,
  edgeLabel,
  fileChangeNotes,
  fileCount,
  impactStatusLabel,
  impactSummary,
  formatScore,
  primaryScopeDecision,
  primaryScopeLabel,
  semanticFileScopeGroups,
  riskFactors,
  riskLabel,
  summarizeRecommendation,
  symbolChangeLabel,
  symbolChangeSummary,
  readableFor,
} from "@/features/change-intelligence/reportText";
import { formatAnalysisDateTime } from "@/features/change-intelligence/mappingReviewUtils";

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

  it("rewrites awkward plurals and internal source labels", () => {
    expect(
      readable(
        "Mapped 3 test-scope relationship(s): 3 direct and 0 transitive; retained 0 unmapped observation(s)",
      ),
    ).toBe(
      "Mapped 3 test-scope relationships: 3 direct and 0 transitive; retained 0 unmapped observations",
    );
    expect(readable("Produced 1 recommendation(s) from incomplete inputs")).toBe(
      "Produced 1 recommendation from incomplete inputs",
    );
    expect(readable("No usable PR→task mapping is available.")).toBe(
      "No usable pull request to task mapping is available.",
    );
    expect(readable("No explicit Team 2 pull-request association was supplied.")).toBe(
      "No explicit task association was supplied.",
    );
  });
});

describe("analysis timestamps and symbol wording", () => {
  it("includes seconds so same-minute refreshes differ", () => {
    expect(formatAnalysisDateTime("2026-03-02T10:00:05Z")).not.toBe(
      formatAnalysisDateTime("2026-03-02T10:00:17Z"),
    );
    expect(formatAnalysisDateTime("2026-03-02T10:00:17Z")).toMatch(/:\d{2}/);
    expect(formatAnalysisDateTime(null)).toBe("—");
  });

  it("labels each symbol from its own change kind", () => {
    expect(symbolChangeLabel("added")).toBe("Added");
    expect(symbolChangeLabel("modified")).toBe("Modified");
    expect(symbolChangeLabel("deleted")).toBe("Removed");
    expect(
      symbolChangeSummary([
        { name: "ReservationError", change: "added" },
        { name: "reserve", change: "added" },
        { name: "available", change: "modified" },
      ]),
    ).toBe("Added ReservationError, reserve; Modified available");
    expect(
      symbolChangeSummary(
        [
          { name: "normalize_phone", kind: "function", change: "added" },
          { name: "update_phone", kind: "function", change: "modified" },
        ],
        { includeKind: true },
      ),
    ).toBe("Added normalize_phone (function); Modified update_phone (function)");
  });

  it("frames commit messages as commit-level context", () => {
    expect(commitMessageContext(["Retry gateway timeouts; normalize phone numbers"])).toBe(
      "Commit context (shared by every file in the commit, not only this one): “Retry gateway timeouts; normalize phone numbers”.",
    );
    expect(commitMessageContext([])).toBeNull();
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

  it("describes object creation and method calls with the right verb", () => {
    expect(
      summarizeRecommendation(
        "Recommend test_retry because it has direct instantiates_class evidence for GatewayTimeout. Score 90 is the maximum approved evidence category.",
      ).explanation,
    ).toBe("Directly creates an instance of GatewayTimeout, which is changed in this pull request.");
    expect(
      summarizeRecommendation(
        "Recommend test_login because it has direct calls_method evidence for AuthService.authenticate. Score 100 is the maximum approved evidence category.",
      ).explanation,
    ).toBe("Directly calls method AuthService.authenticate, which is changed in this pull request.");
  });

  it("keeps each relationship's verb when a test has several relationships", () => {
    const summary = summarizeRecommendation(
      "Recommend test_retry because it has direct calls_function evidence for charge_card; direct instantiates_class evidence for GatewayTimeout. Score 100 is the maximum approved evidence category.",
    );
    expect(summary.points).toBe(100);
    expect(summary.explanation).toBe(
      "Directly calls charge_card; directly creates an instance of GatewayTimeout. Each of these is changed in this pull request.",
    );
    expect(summary.explanation).not.toMatch(/calls GatewayTimeout/);
  });

  it("merges symbol and module imports into one import sentence", () => {
    expect(
      summarizeRecommendation(
        "Recommend tests/test_checkout.py because it has direct imports_symbol evidence for checkout; direct imports_module evidence for shopcore.checkout. Score 65 is the maximum approved evidence category.",
      ).explanation,
    ).toBe("Directly imports checkout, shopcore.checkout from code changed in this pull request.");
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
      "2 files changed; 1 other dependent file was identified.",
    );
    expect(impactSummary(dashboard.pull_requests[1])).toBeNull();
    expect(impactSummary(dashboard.pull_requests[2])).toBe(
      "1 file changed; no other dependent files were identified.",
    );
    expect(fileCount(1)).toBe("1 file");
    expect(fileCount(0)).toBe("0 files");
    expect(fileCount(3)).toBe("3 files");
    expect(impactStatusLabel("complete")).toBe("Complete");
    expect(impactStatusLabel("partial")).toBe("Partial");
    expect(impactStatusLabel("insufficient_evidence")).toBe("Insufficient evidence");
    expect(impactStatusLabel("unavailable")).toBe("Unavailable");
    expect(riskFactors(pr88)).toEqual([
      { name: "change complexity", score: 60 },
      { name: "dependency exposure", score: 35 },
      { name: "historical reliability", score: 28 },
      { name: "CI validation", score: 0 },
    ]);
  });

  it("rounds scores and spells CI in capitals", () => {
    expect(formatScore(24.882353)).toBe("24.88");
    expect(formatScore(40)).toBe("40");
    expect(riskLabel("ci_validation", true)).toBe("CI validation");
  });

  it("maps semantic overall to the primary scope decision without using lexical labels", () => {
    expect(primaryScopeDecision({ available: true, overall: "fully_addressed", summary: null, requirements: [] })).toBe(
      "in_scope",
    );
    expect(primaryScopeDecision({ available: true, overall: "partially_addressed", summary: null, requirements: [] })).toBe(
      "partially_in_scope",
    );
    expect(primaryScopeDecision({ available: true, overall: "unsupported", summary: null, requirements: [] })).toBe(
      "out_of_scope",
    );
    expect(primaryScopeDecision({ available: true, overall: "ambiguous", summary: null, requirements: [] })).toBe(
      "insufficient_evidence",
    );
    expect(
      primaryScopeDecision({ available: true, overall: "insufficient_evidence", summary: null, requirements: [] }),
    ).toBe("insufficient_evidence");
    expect(primaryScopeDecision(null)).toBe("insufficient_evidence");
    expect(primaryScopeLabel("in_scope")).toBe("In Scope");
    expect(primaryScopeLabel("out_of_scope")).toBe("Out of Scope");
    expect(primaryScopeLabel("insufficient_evidence")).toBe("Insufficient Evidence");
  });

  it("prefers authoritative backend file groups when present", () => {
    const groups = semanticFileScopeGroups({
      available: true,
      overall: "partially_addressed",
      summary: null,
      requirements: [
        {
          statement: "Ignored client-side row",
          classification: "implements",
          certainty: "high",
          explanation: "Should not drive grouping when backend lists exist.",
          source_kind: "acceptance_criterion",
          supported_behaviours: [],
          unsupported_behaviours: [],
          files: ["client/derived/only.py"],
          symbols: [],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: [],
        },
      ],
      in_scope_files: ["backend/in_scope.py"],
      partially_in_scope_files: ["backend/partial.py"],
      out_of_scope_files: ["backend/out.py"],
    });
    expect(groups.in_scope).toEqual(["backend/in_scope.py"]);
    expect(groups.partially_in_scope).toEqual(["backend/partial.py"]);
    expect(groups.out_of_scope).toEqual(["backend/out.py"]);
    expect(groups.in_scope).not.toContain("client/derived/only.py");
  });

  it("groups files from semantic requirement classifications without lexical paths", () => {
    const groups = semanticFileScopeGroups({
      available: true,
      overall: "unsupported",
      summary: null,
      requirements: [
        {
          statement: "Cart add",
          classification: "not_implemented",
          certainty: "medium",
          explanation: "Wishlist only.",
          source_kind: "acceptance_criterion",
          supported_behaviours: [],
          unsupported_behaviours: [],
          files: ["app/api/wishlist.py", "app/services/wishlist_service.py"],
          symbols: [],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: [],
        },
        {
          statement: "Reserve stock",
          classification: "implements",
          certainty: "high",
          explanation: "Reservation present.",
          source_kind: "acceptance_criterion",
          supported_behaviours: [],
          unsupported_behaviours: [],
          files: ["shopcore/checkout.py"],
          symbols: [],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: [],
        },
        {
          statement: "Expire reservation",
          classification: "partially_implements",
          certainty: "medium",
          explanation: "Partial.",
          source_kind: "acceptance_criterion",
          supported_behaviours: [],
          unsupported_behaviours: [],
          files: ["shopcore/checkout.py", "shopcore/inventory.py"],
          symbols: [],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: [],
        },
      ],
    });
    expect(groups.out_of_scope).toEqual([
      "app/api/wishlist.py",
      "app/services/wishlist_service.py",
    ]);
    // Mixed implements + partially_implements on checkout → partially_in_scope.
    expect(groups.in_scope).toEqual([]);
    expect(groups.partially_in_scope).toEqual(["shopcore/checkout.py", "shopcore/inventory.py"]);
  });

  it("ignores title-level implements when bucketing files and mixes AC signals", () => {
    const groups = semanticFileScopeGroups({
      available: true,
      overall: "partially_addressed",
      summary: null,
      requirements: [
        {
          statement: "Improve Cart Management and Product Availability",
          classification: "implements",
          certainty: "high",
          explanation: "Title over-attributes every path.",
          source_kind: "title",
          supported_behaviours: [],
          unsupported_behaviours: [],
          files: [
            "README.md",
            "app/schemas/cart.py",
            "app/services/cart_service.py",
            "app/api/wishlist.py",
          ],
          symbols: [],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: [],
        },
        {
          statement: "Customers can view the availability status of each product in their cart.",
          classification: "implements",
          certainty: "medium",
          explanation: "Availability status present.",
          source_kind: "acceptance_criterion",
          supported_behaviours: [],
          unsupported_behaviours: [],
          files: ["app/schemas/cart.py"],
          symbols: [],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: [],
        },
        {
          statement: "Cart totals are recalculated correctly when product availability changes.",
          classification: "not_implemented",
          certainty: "low",
          explanation: "No recalculation.",
          source_kind: "acceptance_criterion",
          supported_behaviours: [],
          unsupported_behaviours: [],
          files: ["app/schemas/cart.py", "app/services/cart_service.py"],
          symbols: [],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: [],
        },
      ],
    });
    expect(groups.in_scope).toEqual([]);
    expect(groups.partially_in_scope).toEqual(["app/schemas/cart.py"]);
    expect(groups.out_of_scope).toEqual(["app/services/cart_service.py"]);
    expect(groups.in_scope).not.toContain("README.md");
    expect(groups.in_scope).not.toContain("app/api/wishlist.py");
  });
});
