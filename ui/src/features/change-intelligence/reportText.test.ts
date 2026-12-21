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
  semanticFulfilmentLabel,
  scopeDashboardMetrics,
  scopeCompletionLine,
  scopeFulfilmentCounters,
  countersAreConsistent,
  scopeSummarySentence,
  semanticCriterionCounts,
  directScopeEvidenceItems,
  criterionEvidenceGuidance,
  criterionConclusionExplanation,
  conciseEvidenceExcerpt,
  evidenceSourceUrl,
  riskFactors,
  riskLabel,
  summarizeRecommendation,
  symbolChangeLabel,
  symbolChangeSummary,
  readableFor,
} from "@/features/change-intelligence/reportText";
import { formatAnalysisDateTime } from "@/features/change-intelligence/mappingReviewUtils";
import type { ScopeFulfilmentCounters } from "@/types/changeIntelligence";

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

  it("maps the published scope decision without using lexical labels", () => {
    expect(
      primaryScopeDecision({
        available: true,
        overall: "fully_addressed",
        summary: null,
        requirements: [],
        scope_decision: { scope_verdict: "in_scope" },
      }),
    ).toBe("in_scope");
    expect(
      primaryScopeDecision({
        available: true,
        overall: "partially_addressed",
        summary: null,
        requirements: [],
        scope_decision: { scope_verdict: "partially_in_scope" },
      }),
    ).toBe("partially_in_scope");
    expect(
      primaryScopeDecision({
        available: true,
        overall: "unsupported",
        summary: null,
        requirements: [],
        scope_decision: { scope_verdict: "out_of_scope" },
      }),
    ).toBe("out_of_scope");
    expect(
      primaryScopeDecision({
        available: true,
        overall: "fully_addressed",
        summary: null,
        requirements: [],
      }),
    ).toBe("insufficient_evidence");
    expect(primaryScopeDecision(null)).toBe("insufficient_evidence");
    expect(primaryScopeLabel("in_scope")).toBe("In Scope");
    expect(primaryScopeLabel("out_of_scope")).toBe("Out of Scope");
    expect(primaryScopeLabel("insufficient_evidence")).toBe("Insufficient Evidence");
    expect(primaryScopeLabel("partially_in_scope")).toBe(
      "Partially In Scope — includes unrelated changes",
    );
    expect(primaryScopeLabel("analysis_failed", "AI provider unavailable: no credits")).toBe(
      "Analysis failed — AI provider unavailable: no credits",
    );
  });

  it("builds completion wording from counters, independent of scope", () => {
    const counters = (partial: Partial<ScopeFulfilmentCounters>): ScopeFulfilmentCounters => ({
      total: 4,
      satisfied: 0,
      implemented_in_pr: 0,
      partially: 0,
      already_implemented: 0,
      not_completed: 0,
      unproven: 0,
      ...partial,
    });
    const allDelivered = counters({ satisfied: 4, implemented_in_pr: 4 });
    expect(scopeCompletionLine(allDelivered, "main")).toBe("4 of 4 criteria delivered");
    expect(
      scopeCompletionLine(
        counters({ satisfied: 2, implemented_in_pr: 1, partially: 1, not_completed: 1, already_implemented: 1 }),
        "main",
      ),
    ).toBe("1 delivered, 1 partially, 1 not delivered, 1 already on main");
    expect(scopeSummarySentence("partially_in_scope", allDelivered)).toBe(
      "All criteria delivered; the PR also includes changes unrelated to the task.",
    );
    expect(scopeSummarySentence("in_scope", allDelivered)).toBe(
      "All criteria delivered; the PR contains only task-related changes.",
    );
    expect(scopeSummarySentence("out_of_scope", counters({ not_completed: 4 }))).toBe(
      "No criteria delivered; the PR's changes are unrelated to the task.",
    );
    expect(
      scopeSummarySentence(
        "in_scope",
        counters({ satisfied: 1, implemented_in_pr: 1, partially: 1, not_completed: 2 }),
      ),
    ).toBe("1 of 4 criteria delivered; the PR contains only task-related changes.");
  });

  it("prefers published counters and recounts classifications for legacy payloads", () => {
    const requirement = (classification: string) => ({
      statement: classification,
      classification,
      certainty: "high",
      explanation: "",
      source_kind: "acceptance_criterion",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: [],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
    });
    const legacy = {
      available: true,
      overall: "fully_addressed",
      summary: null,
      requirements: ["implements", "partially_implements", "not_implemented", "related_supporting"].map(
        requirement,
      ),
    };
    expect(scopeFulfilmentCounters(legacy)).toEqual({
      total: 4,
      satisfied: 2,
      implemented_in_pr: 1,
      partially: 1,
      already_implemented: 1,
      not_completed: 1,
      unproven: 0,
      needs_review: 0,
    });
    const published = {
      total: 4,
      satisfied: 4,
      implemented_in_pr: 4,
      partially: 0,
      already_implemented: 0,
      not_completed: 0,
      unproven: 0,
    };
    expect(scopeFulfilmentCounters({ ...legacy, fulfilment_counters: published })).toEqual(published);
  });

  it("counts each shown criterion once when published counters double count", () => {
    const requirement = (classification: string) => ({
      statement: classification,
      classification,
      certainty: "high",
      explanation: "",
      source_kind: "acceptance_criterion",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: [],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
    });
    const semantic = {
      available: true,
      overall: "not_addressed",
      summary: null,
      requirements: Array.from({ length: 5 }, () => requirement("not_implemented")),
      fulfilment_counters: {
        total: 10,
        satisfied: 5,
        implemented_in_pr: 0,
        partially: 0,
        already_implemented: 5,
        not_completed: 5,
        unproven: 0,
      },
    };
    const counters = scopeFulfilmentCounters(semantic);
    expect(counters).toEqual({
      total: 5,
      satisfied: 0,
      implemented_in_pr: 0,
      partially: 0,
      already_implemented: 0,
      not_completed: 5,
      unproven: 0,
      needs_review: 0,
    });
    expect(countersAreConsistent(counters, 5)).toBe(true);
    expect(countersAreConsistent(semantic.fulfilment_counters, 5)).toBe(false);
  });

  it("shows needs_review criteria as judges disagreed and never as delivered", () => {
    const requirement = (classification: string) => ({
      statement: classification,
      classification,
      certainty: "low",
      explanation: "",
      source_kind: "acceptance_criterion",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: [],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
    });
    const semantic = {
      available: true,
      overall: "partially_addressed",
      summary: null,
      requirements: ["implements", "needs_review"].map(requirement),
    };
    const counters = scopeFulfilmentCounters(semantic);
    expect(counters).toMatchObject({ total: 2, implemented_in_pr: 1, satisfied: 1, needs_review: 1 });
    expect(countersAreConsistent(counters, 2)).toBe(true);
    expect(scopeCompletionLine(counters)).toBe("1 delivered, 1 needs review");
    expect(semanticFulfilmentLabel("needs_review")).toBe("Needs review: judges disagreed");
    expect(criterionEvidenceGuidance(requirement("needs_review"))).toContain("not counted as delivered");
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

describe("scope validation presentation helpers", () => {
  it("maps backend classifications to business labels without inferring from files", () => {
    expect(semanticFulfilmentLabel("implements")).toBe("Implemented");
    expect(semanticFulfilmentLabel("modified")).toBe("Modified");
    expect(semanticFulfilmentLabel("related_supporting")).toBe("Already Implemented");
    expect(semanticFulfilmentLabel("partially_implements")).toBe("Partially Completed");
    expect(semanticFulfilmentLabel("not_implemented")).toBe("Not Completed");
    expect(semanticFulfilmentLabel("unrelated")).toBe("Out of Scope");
    expect(semanticFulfilmentLabel("insufficient_evidence")).toBe("Insufficient Evidence");
  });

  it("derives dashboard metrics from recorded classifications", () => {
    const metrics = scopeDashboardMetrics({
      total: 4,
      implemented: 2,
      modified: 0,
      partiallyImplemented: 0,
      notImplemented: 0,
      insufficientEvidence: 0,
      alreadyImplemented: 2,
      outOfScope: 0,
      contradicts: 0,
    });
    expect(metrics).toEqual({
      total: 4,
      satisfied: 4,
      implementedInPr: 2,
      alreadyImplemented: 2,
      notCompleted: 0,
      unsatisfied: 0,
    });
    expect(semanticCriterionCounts(null).total).toBe(0);
  });

  it("shows only attributed hunk lines on an Implemented card", () => {
    const items = directScopeEvidenceItems({
      statement: "The service returns the computed limit.",
      classification: "implements",
      certainty: "high",
      explanation: "Attributed hunks implement the criterion.",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: ["src/service.py"],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
      evidence_items: [
        {
          kind: "implementation_hunk",
          role: "direct",
          path: "src/service.py",
          symbol: "compute",
          excerpt: "+    return compute(limit)",
          novelty: "introduced_by_pr",
        },
        {
          kind: "diff",
          role: "direct",
          path: "src/helpers.py",
          excerpt: "+    unrelated helper",
          novelty: "introduced_by_pr",
        },
      ],
    });
    expect(items).toHaveLength(1);
    expect(items[0]?.kind).toBe("implementation_hunk");
    expect(items[0]?.excerpt).toBe("+    return compute(limit)");
  });

  it("keeps pre-existing baseline evidence and drops neighbouring or dependency noise", () => {
    const items = directScopeEvidenceItems({
      statement: "Inactive members must not borrow books.",
      classification: "related_supporting",
      certainty: "medium",
      explanation: "Already present.",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: ["app/members.py"],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
      evidence_items: [
        {
          kind: "baseline_source",
          role: "supporting",
          path: "app/members.py",
          symbol: "validate_member_active",
          excerpt: "raise InactiveMemberError(member_id)",
          novelty: "unchanged",
        },
        {
          kind: "neighbour_context",
          role: "supporting",
          path: "app/members.py",
          symbol: "get_loan",
          excerpt: "def get_loan(...)",
          novelty: "unchanged",
        },
        {
          kind: "dependency",
          role: "supporting",
          path: "app/loans.py",
          excerpt: "changed component",
          novelty: "unknown",
        },
      ],
    });
    expect(items.map((item) => item.symbol)).toEqual(["validate_member_active"]);
  });

  it("prefers backend direct-evidence citations over supplementary package items", () => {
    const items = directScopeEvidenceItems({
      statement: "Checkout calls inventory reservation for each order line.",
      classification: "related_supporting",
      certainty: "medium",
      explanation: "Already present.",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: ["shopcore/checkout.py", "shopcore/inventory.py"],
      symbols: [],
      direct_evidence: [
        'def checkout(order_id):\n    return {"order_id": order_id, "status": "pending_payment"}',
        'Assertion: assert checkout("order-1") is not None',
      ],
      indirect_evidence: [],
      missing_evidence: [],
      evidence_items: [
        {
          kind: "baseline_source",
          role: "direct",
          path: "shopcore/checkout.py",
          excerpt: 'def checkout(order_id):\n    return {"order_id": order_id, "status": "pending_payment"}',
          novelty: "pre_existing",
        },
        {
          kind: "baseline_source",
          role: "supporting",
          path: "shopcore/inventory.py",
          excerpt: "def available(sku):\n    return STOCK_LEVELS.get(sku, 0)",
          novelty: "unchanged",
        },
        {
          kind: "diff",
          role: "direct",
          path: "shopcore/checkout.py",
          excerpt: "@@ -1,2 +1,8 @@\n-def checkout(order_id):",
          novelty: "introduced_by_pr",
        },
        {
          kind: "assertion",
          role: "direct",
          excerpt: 'assert checkout("order-1") is not None',
          note: "Assertion associated with this acceptance criterion.",
        },
      ],
    });
    expect(items.map((item) => item.kind)).toEqual(["baseline_source", "assertion"]);
  });

  it("shortens long conclusion text without changing the classification", () => {
    const text = criterionConclusionExplanation({
      statement: "A member can borrow a maximum of 3 active books.",
      classification: "implements",
      certainty: "medium",
      explanation: "x".repeat(400),
      decision_explanation: `${"Limit is enforced in borrow_book. ".repeat(20)}`,
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: ["app/loans.py"],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
    });
    expect(text.length).toBeLessThanOrEqual(281);
    expect(text.endsWith("…")).toBe(true);
  });

  it("selects the return_book baseline excerpt and drops unrelated helper copies", () => {
    const items = directScopeEvidenceItems({
      statement: "Returning a book should restore borrowing capacity.",
      classification: "related_supporting",
      certainty: "medium",
      explanation: "Already present.",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: ["app/books.py", "app/loans.py", "app/members.py"],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
      evidence_items: [
        {
          kind: "baseline_source",
          role: "supporting",
          path: "app/loans.py",
          excerpt: "def borrow_book(conn):\n    reduce available copies",
          novelty: "pre_existing",
        },
        {
          kind: "neighbour_context",
          role: "supporting",
          path: "app/loans.py",
          excerpt: "def return_book(conn):\n    mark the loan as returned",
          novelty: "unchanged",
        },
        {
          kind: "baseline_source",
          role: "supporting",
          path: "app/books.py",
          excerpt: "def adjust_available_copies(conn):\n    change copies",
          novelty: "unchanged",
        },
        {
          kind: "baseline_source",
          role: "supporting",
          path: "app/loans.py",
          excerpt: "def get_loan(conn, loan_id):\n    retrieve a loan",
          novelty: "unchanged",
        },
        {
          kind: "neighbour_context",
          role: "supporting",
          path: "app/members.py",
          excerpt: "def validate_member_active(conn):\n    confirm member is active",
          novelty: "unchanged",
        },
        {
          kind: "diff",
          role: "direct",
          path: "app/loans.py",
          excerpt: "@@ -11,6 +11,7 @@\n+MAX_ACTIVE_LOANS_PER_MEMBER = 3",
          novelty: "introduced_by_pr",
        },
      ],
    });
    expect(items.map((item) => item.excerpt)).toEqual([
      "def return_book(conn):\n    mark the loan as returned",
    ]);
  });

  it("prefers the reservation function over a neighbouring available() helper", () => {
    const items = directScopeEvidenceItems({
      statement: "A successful reservation decrements available stock.",
      classification: "implements",
      certainty: "medium",
      explanation: "Implemented by reserve.",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: ["shopcore/inventory.py", "shopcore/checkout.py"],
      symbols: [],
      direct_evidence: [
        "@@ -1,5 +1,20 @@\n def available(sku):\n+def reserve(order_id, lines):",
        "def reserve(order_id, lines):\n    STOCK_LEVELS[line.sku] -= line.quantity",
      ],
      indirect_evidence: [],
      missing_evidence: [],
      evidence_items: [
        {
          kind: "diff",
          role: "direct",
          path: "shopcore/inventory.py",
          excerpt:
            "@@ -1,5 +1,20 @@\n def available(sku):\n     return STOCK_LEVELS.get(sku, 0)\n+def reserve(order_id, lines):\n+    STOCK_LEVELS[line.sku] -= line.quantity",
          novelty: "introduced_by_pr",
        },
        {
          kind: "head_source",
          role: "direct",
          path: "shopcore/inventory.py",
          excerpt: "def reserve(order_id, lines):\n    STOCK_LEVELS[line.sku] -= line.quantity",
          novelty: "introduced_by_pr",
        },
        {
          kind: "baseline_source",
          role: "direct",
          path: "shopcore/inventory.py",
          excerpt: "def available(sku):\n    return STOCK_LEVELS.get(sku, 0)",
          novelty: "unchanged",
        },
      ],
    });
    expect(items.map((item) => item.excerpt)).toEqual([
      "def reserve(order_id, lines):\n    STOCK_LEVELS[line.sku] -= line.quantity",
    ]);
  });

  it("does not treat a generic noun as the primary evidence symbol", () => {
    const items = directScopeEvidenceItems({
      statement: "A member can borrow a maximum of 3 active books.",
      classification: "implements",
      certainty: "medium",
      explanation: "Limit enforced in borrow_book.",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: ["app/loans.py", "app/members.py"],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
      evidence_items: [
        {
          kind: "head_source",
          role: "direct",
          path: "app/loans.py",
          excerpt: "def borrow_book(conn):\n    enforce the active loan limit",
          novelty: "introduced_by_pr",
        },
        {
          kind: "baseline_source",
          role: "supporting",
          path: "app/members.py",
          excerpt: "def validate_member_active(conn):\n    confirm member is active",
          novelty: "unchanged",
        },
      ],
    });
    expect(items.map((item) => item.excerpt)).toEqual([
      "def borrow_book(conn):\n    enforce the active loan limit",
    ]);
  });

  it("shows inspected PR-change evidence for insufficient evidence and hides non-covering helpers", () => {
    const items = directScopeEvidenceItems({
      statement: "A patron may hold a maximum of 3 active loans.",
      classification: "insufficient_evidence",
      certainty: "low",
      explanation: "Evidence is incomplete.",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: [],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: ["Relevant baseline behaviour has not been fully inspected."],
      evidence_items: [
        {
          kind: "diff",
          role: "direct",
          path: "app/catalogue.py",
          excerpt: "@@ -1,4 +1,8 @@\n+    needle = query.strip().lower()",
          novelty: "introduced_by_pr",
        },
        {
          kind: "baseline_source",
          role: "supporting",
          path: "app/catalogue.py",
          symbol: "adjust_available_copies",
          excerpt: "def adjust_available_copies(item, delta):\n    return item",
          novelty: "unchanged",
        },
      ],
    });
    expect(items.map((item) => item.kind)).toEqual(["diff"]);
    expect(
      criterionEvidenceGuidance({
        statement: "A patron may hold a maximum of 3 active loans.",
        classification: "insufficient_evidence",
        certainty: "low",
        explanation: "Evidence is incomplete.",
        supported_behaviours: [],
        unsupported_behaviours: [],
        files: [],
        symbols: [],
        direct_evidence: [],
        indirect_evidence: [],
        missing_evidence: [],
        baseline_candidate_inspection_complete: false,
      }),
    ).toBe(
      "Relevant baseline behaviour has not been fully inspected. Missing evidence is not proof that the behaviour is absent.",
    );
  });

  it("keeps genuine covering baseline evidence for already-implemented results", () => {
    const items = directScopeEvidenceItems({
      statement: "Returning a loan should restore borrowing capacity.",
      classification: "related_supporting",
      certainty: "medium",
      explanation: "Already present.",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: ["app/circulation.py"],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
      evidence_items: [
        {
          kind: "baseline_source",
          role: "supporting",
          path: "app/circulation.py",
          symbol: "return_item",
          excerpt: "def return_item(conn):\n    mark the loan as returned",
          novelty: "unchanged",
        },
      ],
    });
    expect(items.map((item) => item.symbol)).toEqual(["return_item"]);
  });

  it("strips internal recovery diagnostics from the user-facing conclusion", () => {
    const text = criterionConclusionExplanation({
      statement: "Returning a book should restore borrowing capacity.",
      classification: "related_supporting",
      certainty: "medium",
      explanation:
        "Recovered as already implemented before this PR from validated baseline/pre-existing Phase-2 evidence after LLM assessment was unavailable or rejected.",
      decision_explanation:
        "Recovered as already implemented before this PR from validated baseline/pre-existing Phase-2 evidence after LLM assessment was unavailable or rejected. Baseline excerpts establish the distinctive expected behaviour without PR-introduced fulfilment",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: ["app/loans.py"],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
    });
    expect(text).toBe(
      "Returning a book should restore borrowing capacity. This behaviour is already present in the baseline implementation. This PR did not introduce this behaviour.",
    );
    expect(text).not.toContain("Recovered as already implemented");
    expect(text).not.toContain("LLM assessment");
    expect(text).not.toContain("Phase-2");
  });

  it("keeps the recorded conclusion without leftover interpretation dumps", () => {
    const text = criterionConclusionExplanation({
      statement: "A successful reservation decrements available stock.",
      classification: "implements",
      certainty: "medium",
      explanation: "Implemented by the reserve function.",
      decision_explanation:
        "The output is an Order object that reflects the reservation.. . The quantity requested must not exceed the available stock.. . The PR introduces the reserve function which decrements stock levels when a reservation is made. Assessment semantics: implemented by this PR. Evidence: reqev-001, reqev-003",
      supported_behaviours: [],
      unsupported_behaviours: [],
      files: ["shopcore/inventory.py"],
      symbols: [],
      direct_evidence: [],
      indirect_evidence: [],
      missing_evidence: [],
    });
    expect(text).toBe(
      "The PR introduces the reserve function which decrements stock levels when a reservation is made.",
    );
    expect(text).not.toContain("The output is an Order object");
    expect(text).not.toContain("Assessment semantics");
    expect(text).not.toContain("reqev-001");
  });

  it("keeps only a concise excerpt preview and reuses existing source URLs", () => {
    expect(
      conciseEvidenceExcerpt(
        ["def return_book():", "    restore capacity", "    mark returned", "    save", "    notify", "    log", "    audit", "    close", "    extra"].join(
          "\n",
        ),
      ),
    ).toBe(
      ["def return_book():", "    restore capacity", "    mark returned", "    save", "    notify", "    log", "    audit", "    close", "…"].join(
        "\n",
      ),
    );
    expect(
      evidenceSourceUrl({
        kind: "baseline_source",
        role: "direct",
        path: "app/loans.py",
        source_url: "https://github.com/example/library/blob/abc/app/loans.py",
      }),
    ).toBe("https://github.com/example/library/blob/abc/app/loans.py");
    expect(
      evidenceSourceUrl({
        kind: "baseline_source",
        role: "direct",
        path: "app/loans.py",
      }),
    ).toBeNull();
  });
});
