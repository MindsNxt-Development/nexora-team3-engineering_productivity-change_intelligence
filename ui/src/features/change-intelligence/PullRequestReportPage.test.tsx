import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { dashboard, renderAt } from "@/features/change-intelligence/changeIntelligence.fixtures";
import { clearDashboardCache } from "@/features/change-intelligence/useChangeIntelligenceDashboard";
import { ApiError } from "@/services/apiClient";
import { getChangeIntelligenceDashboard } from "@/services/changeIntelligenceApi";

vi.mock("@/services/changeIntelligenceApi", () => ({
  getChangeIntelligenceDashboard: vi.fn(),
}));

const SECTION_IDS = [
  "overview",
  "task",
  "code",
  "scope",
  "cross-task",
  "risk",
  "tests",
  "validation",
  "readiness",
];

const INTERNAL_ID = /team\d+:|req:|testrec:|testcase:|edge:[0-9a-f]|analysis:[0-9a-f]|github:(repository|pull_request):|rd-(cond|warn|miss|block):|@[0-9a-f]{7,}/;

async function openReport(number: number) {
  renderAt(`/change-intelligence/pull-requests/${number}`);
  return screen.findByTestId("pr-report");
}

describe("PullRequestReportPage", () => {
  beforeEach(() => {
    clearDashboardCache();
    vi.mocked(getChangeIntelligenceDashboard).mockReset();
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(dashboard);
  });

  it("renders every report section on direct navigation", async () => {
    await openReport(88);
    for (const id of SECTION_IDS) {
      expect(screen.getByTestId(`report-section-${id}`)).toBeInTheDocument();
    }
    expect(screen.getByTestId("pr-report-title")).toHaveTextContent(
      "Reserve inventory when checkout starts",
    );
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Shopcore commerce");
    expect(screen.getByTestId("report-section-scope")).toHaveTextContent("In Scope");
    expect(screen.getByTestId("report-section-risk")).toHaveTextContent("Change complexity");
    expect(screen.getByTestId("report-section-tests")).toHaveTextContent(
      "test_checkout_reserves_inventory",
    );
    expect(screen.getByTestId("report-section-validation")).toHaveTextContent("All passed");
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledWith({
      refresh: false,
      repository: null,
      pullRequest: 88,
      taskId: null,
      dataMode: "hybrid",
    });
  });

  it.each([88, 89, 90, 91])("never shows internal identifiers for pull request #%i", async (number) => {
    await openReport(number);
    expect(screen.getByTestId("pr-report-page").textContent).not.toMatch(INTERNAL_ID);
  });

  it("shows only meaningfully affected tasks and hides no-impact tasks", async () => {
    await openReport(88);
    const section = screen.getByTestId("report-section-cross-task");
    expect(section).toHaveTextContent("Other Tasks Affected");
    expect(section).toHaveTextContent("Export orders");
    expect(section).toHaveTextContent("To Do");
    expect(section).toHaveTextContent("Implements Another Task");
    expect(section).toHaveTextContent("partially");
    expect(section).toHaveTextContent("Missing: header row not included");
    expect(section).toHaveTextContent("shopcore/orders.py");
    expect(section).toHaveTextContent("export_orders");
    expect(section).toHaveTextContent("line 12");
    expect(section).toHaveTextContent("def export_orders()");
    expect(section).not.toHaveTextContent("Why it matters:");
    expect(section).not.toHaveTextContent("Export writes a header row.");
    expect(section).not.toHaveTextContent("Other repository task");
    expect(section).not.toHaveTextContent("No impact");
    expect(section).not.toHaveTextContent("different repository");
    expect(within(section).queryByTestId("cross-task-no-impact")).not.toBeInTheDocument();
    expect(within(section).queryByTestId("cross-task-notes")).not.toBeInTheDocument();
  });

  it("explains a possibly impacted task in plain language", async () => {
    const patched = structuredClone(dashboard);
    const target = patched.pull_requests.find((item) => item.pull_request_number === 88);
    expect(target?.scope.semantic?.scope_decision).toBeTruthy();
    target!.scope.semantic!.scope_decision!.cross_task_notes = [
      "Boards loaded: 5033024870, 5033062203",
      "Other tasks were selected from every loaded board.",
    ];
    target!.scope.semantic!.scope_decision!.hunk_attributions = [
      {
        hunk_id: "leave/models.py#1",
        path: "leave/models.py",
        role: "supports",
        serves_criteria: ["req:ac:team3:task:half-day-leave:2"],
        what_it_does: "Changes the LeaveRequest model to allow working_days to be a float.",
        evidence_lines: ["-    working_days: int", "+    working_days: float", "+        working_days=0.5,"],
      },
    ];
    target!.scope.semantic!.scope_decision!.cross_task_impacts = [
      {
        task_id: "team3:task:leave-balance-statement",
        title: "Leave Balance Statement",
        status: "To Do",
        repository: "example/leave",
        impact_type: "possibly_impacted",
        affected_criteria: [
          "The statement shows the employee's entitlement, used days, pending days and available days.",
          "Carried-forward days are shown separately from the base entitlement.",
        ],
        evidence: [
          {
            file: "leave/models.py",
            symbol: "working_days",
            line: "    working_days: float",
            line_number: 18,
          },
        ],
        reason: "The pull request changes the type of working_days, which this task reads.",
        confidence: "medium",
      },
      {
        task_id: "team3:task:sick-leave-certificate",
        title: "Sick Leave Certificate",
        status: "In Progress",
        repository: "example/leave",
        impact_type: "conflict_risk",
        severity: "low",
        evidence: [
          {
            file: "leave/models.py",
            symbol: "LeaveRequest",
            line: "    working_days: float",
            line_number: 18,
          },
        ],
        reason: "Both pull requests edit working_days.",
        confidence: "high",
      },
      {
        task_id: "team3:task:half-day",
        title: "Half-Day Leave Requests",
        status: "To Do",
        repository: "example/leave",
        impact_type: "implements_other_task",
        delivery: "fully",
        missing: "",
        evidence: [
          {
            file: "leave/models.py",
            symbol: "half_day",
            line: "    half_day: bool = False",
            line_number: 19,
          },
        ],
        reason: "The pull request delivers half-day leave.",
        confidence: "medium",
      },
      {
        task_id: "team2:task:other-repo",
        title: "Other repository task",
        status: "To Do",
        repository: "example/other",
        impact_type: "no_impact",
        affected_criteria: [],
        evidence: [],
        reason: "different repository",
        confidence: "high",
      },
    ];
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(patched);
    const report = await openReport(88);
    const section = screen.getByTestId("report-section-cross-task");
    expect(section).toHaveTextContent("Possibly Impacted");
    expect(section).toHaveTextContent("Leave Balance Statement");
    expect(section).toHaveTextContent("To Do");
    expect(section).toHaveTextContent(
      "This PR changes working_days from an integer to a fractional number such as 0.5, which Leave Balance Statement may depend on.",
    );
    expect(section).toHaveTextContent("leave/models.py");
    expect(section).toHaveTextContent("working_days: float");
    expect(section).toHaveTextContent("line 18");
    expect(section).toHaveTextContent("Conflict Risk");
    expect(section).toHaveTextContent("Severity: low");
    expect(within(section).getAllByTestId("cross-task-severity")).toHaveLength(1);
    expect(section).toHaveTextContent("fully");
    expect(within(section).queryAllByTestId("cross-task-missing")).toHaveLength(0);
    expect(section).not.toHaveTextContent("Why it matters:");
    expect(section).not.toHaveTextContent(
      "The statement shows the employee's entitlement, used days, pending days and available days.",
    );
    expect(section).not.toHaveTextContent("Boards loaded");
    expect(section).not.toHaveTextContent("5033024870");
    expect(section).not.toHaveTextContent("Other tasks were selected");
    expect(section).not.toHaveTextContent("Other repository task");
    expect(section).not.toHaveTextContent("different repository");
    expect(report).not.toHaveTextContent("Hunk attribution");
    expect(report).not.toHaveTextContent("leave/models.py#1");
    expect(report.textContent).not.toMatch(/req:ac:/);
    expect(screen.queryByTestId("scope-hunk-attributions")).not.toBeInTheDocument();
  });

  it("says no other project tasks are potentially affected when none are", async () => {
    const patched = structuredClone(dashboard);
    const target = patched.pull_requests.find((item) => item.pull_request_number === 88);
    expect(target?.scope.semantic?.scope_decision).toBeTruthy();
    target!.scope.semantic!.scope_decision!.cross_task_notes = ["Boards loaded: 5033024870"];
    target!.scope.semantic!.scope_decision!.cross_task_impacts = [
      {
        task_id: "team2:task:other-repo",
        title: "Other repository task",
        status: "To Do",
        repository: "example/other",
        impact_type: "no_impact",
        affected_criteria: [],
        evidence: [],
        reason: "different repository",
        confidence: "high",
      },
    ];
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(patched);
    await openReport(88);
    const section = screen.getByTestId("report-section-cross-task");
    expect(section).toHaveTextContent("No other project tasks are potentially affected.");
    expect(section).not.toHaveTextContent("Other repository task");
    expect(section).not.toHaveTextContent("Possibly Impacted");
    expect(section).not.toHaveTextContent("Boards loaded");
  });

  it("does not show hunk attribution or the duplicate impact summary", async () => {
    const patched = structuredClone(dashboard);
    const target = patched.pull_requests.find((item) => item.pull_request_number === 88);
    expect(target?.scope.semantic?.scope_decision).toBeTruthy();
    target!.scope.semantic!.scope_decision!.hunk_attributions = [
      {
        hunk_id: "shopcore/checkout.py#1",
        path: "shopcore/checkout.py",
        role: "implements",
        serves_criteria: ["req:ac:team3:task:reserve:1"],
        what_it_does: "Reserves inventory.",
      },
    ];
    target!.scope.semantic!.scope_decision!.attribution_normalisations = [
      {
        hunk_id: "shopcore/checkout.py#1",
        from_role: "unrelated",
        to_role: "supports",
        reason: "used by checkout",
      },
    ];
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(patched);
    const report = await openReport(88);
    expect(screen.queryByTestId("scope-hunk-attributions")).not.toBeInTheDocument();
    expect(report).not.toHaveTextContent("Hunk attribution");
    expect(report).not.toHaveTextContent("shopcore/checkout.py#1");
    expect(report.textContent).not.toMatch(/req:ac:/);
    expect(screen.queryByTestId("report-section-impact")).not.toBeInTheDocument();
    expect(report).not.toHaveTextContent("Impact Analysis");
    expect(report).not.toHaveTextContent("other dependent file");
  });

  it("shows only the task name and description", async () => {
    await openReport(88);
    const task = screen.getByTestId("report-section-task");
    const details = within(task).getByTestId("task-details");
    expect(details).toHaveTextContent("TaskReserve inventory during checkout");
    expect(details).toHaveTextContent(
      "DescriptionCheckout must reserve inventory through the order service.",
    );
    expect(task).toHaveTextContent("Task linked");
    expect(task).not.toHaveTextContent("Identifiers");
    expect(task).not.toHaveTextContent("Mapped by");
    expect(task).not.toHaveTextContent("source-owned task ID");
    expect(within(task).queryByRole("link")).not.toBeInTheDocument();
  });

  it("describes each changed file without token-overlap evidence", async () => {
    await openReport(88);
    const code = screen.getByTestId("report-section-code");
    const [checkout, orders] = within(code).getAllByTestId("changed-file");
    expect(checkout).toHaveTextContent("shopcore/checkout.py");
    expect(checkout).toHaveTextContent("Modified checkout · used by tests/test_checkout.py");
    expect(checkout).not.toHaveTextContent("shopcore.checkout");
    expect(orders).toHaveTextContent("Added Order");
    expect(orders).not.toHaveTextContent("Changes Order");
    expect(orders).toHaveTextContent("+4");
    expect(within(code).getByTestId("change-summary")).toHaveTextContent(
      "Complete diff1 commit3 contributors",
    );
    expect(code).not.toHaveTextContent("File-level evidence");
    expect(code).not.toHaveTextContent("overlap");
  });

  it("shows overall decision, summary metrics, and the acceptance criteria table", async () => {
    await openReport(88);
    const scope = screen.getByTestId("report-section-scope");
    expect(scope).toHaveTextContent("Scope Validation");
    expect(scope).toHaveTextContent("In Scope");
    expect(screen.getByTestId("scope-answer-banner")).toHaveTextContent(
      "All criteria delivered; the PR contains only task-related changes.",
    );
    expect(screen.getByTestId("scope-completion-line")).toHaveTextContent(
      "4 of 4 criteria delivered",
    );
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("4 / 4");
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("Partially implemented");
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("Acceptance criteria satisfied");
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("Implemented in PR");
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("Already implemented");
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("Not completed");
    expect(screen.getByTestId("scope-progress")).toBeInTheDocument();
    expect(screen.getByTestId("scope-progress-legend")).toHaveTextContent("Implemented in PR (4)");
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent("Acceptance Criteria Review");
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent("Requirement (Acceptance Criteria)");
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent("Implemented");
    expect(screen.getByTestId("report-section-scope")).not.toHaveTextContent("Inspection diagnostics");
    expect(screen.getByTestId("report-section-scope")).not.toHaveTextContent("Analysis limitations");
    expect(screen.getByTestId("report-section-scope")).not.toHaveTextContent("Repository retrieval");
    expect(screen.getByTestId("report-section-scope")).not.toHaveTextContent("Baseline comparison");
    expect(screen.queryByTestId("scope-inspection-diagnostics")).not.toBeInTheDocument();
    expect(screen.queryByTestId("scope-limitations")).not.toBeInTheDocument();
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent(
      "Checkout calls inventory reservation for each order line.",
    );
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent("AC 1");
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent("AC 4");
    expect(screen.getByTestId("scope-criteria")).not.toHaveTextContent("Changed by this PR");
    expect(screen.getByTestId("scope-criteria")).not.toHaveTextContent("Already present before this PR");
    expect(screen.getByTestId("scope-criteria")).not.toHaveTextContent("Diff evidence demonstrates");
    expect(screen.getByTestId("scope-criteria")).not.toHaveTextContent("Direct evidence");
    expect(screen.getAllByTestId("scope-criterion")).toHaveLength(4);
    expect(scope).not.toHaveTextContent("Lexical scope");
    expect(scope).not.toHaveTextContent("Where the changes landed");
    expect(screen.queryByTestId("scope-file-classification")).not.toBeInTheDocument();
  });

  it("shows backend requirement classifications instead of lexical path lists", async () => {
    const enriched = structuredClone(dashboard);
    const target = enriched.pull_requests.find((item) => item.pull_request_number === 88);
    expect(target).toBeTruthy();
    target!.scope.within_scope = "in_scope";
    target!.scope.in_scope_paths = ["app/api/wishlist.py"];
    target!.scope.semantic = {
      available: true,
      overall: "unsupported",
      scope_decision: { scope_verdict: "out_of_scope", confidence: "high", fulfilment_summary: {}, limitations: [] },
      summary: "Wishlist changes do not fulfil cart requirements.",
      in_scope_files: [],
      partially_in_scope_files: [],
      out_of_scope_files: ["app/api/wishlist.py", "app/services/wishlist_service.py"],
      requirements: [
        {
          statement: "Customers can add active products to their cart.",
          classification: "not_implemented",
          certainty: "medium",
          explanation: "Wishlist implementation only.",
          source_kind: "acceptance_criterion",
          decision_explanation: "Wishlist implementation only.",
          supported_behaviours: [],
          unsupported_behaviours: ["add active products to cart"],
          missing_behaviour: ["add active products to cart"],
          files: ["app/api/wishlist.py", "app/services/wishlist_service.py"],
          symbols: ["add_wishlist_item"],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: [],
          evidence_items: [],
        },
      ],
    };
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(enriched);
    await openReport(88);
    const scope = screen.getByTestId("report-section-scope");
    expect(scope).toHaveTextContent("Out of Scope");
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent(
      "Customers can add active products to their cart.",
    );
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent("Not Completed");
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("0 / 1");
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Out of Scope");
    expect(scope).not.toHaveTextContent("app/api/wishlist.py");
  });

  it("maps ambiguous semantic scope to Insufficient Evidence and partial file bucket", async () => {
    const enriched = structuredClone(dashboard);
    const target = enriched.pull_requests.find((item) => item.pull_request_number === 88);
    expect(target).toBeTruthy();
    target!.scope.semantic = {
      available: true,
      overall: "ambiguous",
      scope_decision: { scope_verdict: "insufficient_evidence", confidence: "low", fulfilment_summary: {}, limitations: [] },
      summary: "Ambiguous fulfilment.",
      in_scope_files: [],
      partially_in_scope_files: ["app/api/wishlist.py"],
      out_of_scope_files: [],
      requirements: [
        {
          statement: "Customers can update product quantities.",
          classification: "related_supporting",
          certainty: "low",
          explanation: "Only adjacent evidence.",
          source_kind: "acceptance_criterion",
          decision_explanation: "Only adjacent evidence.",
          supported_behaviours: [],
          unsupported_behaviours: [],
          files: ["app/api/wishlist.py"],
          symbols: [],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: [],
        },
      ],
    };
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(enriched);
    await openReport(88);
    expect(screen.getByTestId("report-section-scope")).toHaveTextContent("Insufficient Evidence");
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Insufficient Evidence");
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent("Already Implemented");
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("1 / 1");
  });

  it("shows only direct requirement evidence, including pre-existing baseline", async () => {
    const enriched = structuredClone(dashboard);
    const target = enriched.pull_requests.find((item) => item.pull_request_number === 88);
    expect(target).toBeTruthy();
    target!.scope.semantic = {
      available: true,
      overall: "fully_addressed",
      summary: "Requirements satisfied.",
      in_scope_files: ["app/loans.py"],
      partially_in_scope_files: [],
      out_of_scope_files: [],
      limitations: ["Internal packaging limitation that must not be shown."],
      requirements: [
        {
          statement: "Returning a book should restore borrowing capacity.",
          classification: "related_supporting",
          certainty: "medium",
          explanation: "Return path already restores capacity.",
          source_kind: "acceptance_criterion",
          decision_explanation: "Return path already restores capacity.",
          supported_behaviours: [],
          unsupported_behaviours: [],
          files: ["app/loans.py"],
          symbols: ["return_book", "get_loan"],
          direct_evidence: [],
          indirect_evidence: ["Dependency involving get_loan"],
          missing_evidence: [],
          retrieval_complete: false,
          baseline_complete: true,
          inspection_diagnostics: {
            inadequate_changed_path_count: 0,
            inadequate_changed_paths: [],
            definitions_discovered: 45,
            definitions_term_matching: 43,
            definitions_selected: 8,
            definitions_term_matching_unselected: 35,
            window_regions_omitted: 19,
            changed_regions_compressed: 0,
            relevant_excerpt_omissions: 1,
            to_item_clips: 0,
          },
          evidence_items: [
            {
              kind: "baseline_source",
              role: "direct",
              path: "app/loans.py",
              symbol: "return_book",
              excerpt: "def return_book(...): mark the loan as returned",
              novelty: "unchanged",
            },
            {
              kind: "neighbour_context",
              role: "supporting",
              path: "app/loans.py",
              symbol: "get_loan",
              excerpt: "def get_loan(...): neighbouring helper",
              novelty: "unchanged",
            },
            {
              kind: "dependency",
              role: "supporting",
              path: "app/loans.py",
              excerpt: "Component borrow_book changed between base and head.",
              novelty: "unknown",
            },
            {
              kind: "changed_symbol",
              role: "supporting",
              path: "app/loans.py",
              symbol: "borrow_book",
              excerpt: "modified function borrow_book",
              novelty: "pre_existing",
            },
          ],
        },
      ],
    };
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(enriched);
    await openReport(88);
    const card = screen.getByTestId("scope-criterion");
    expect(card).toHaveTextContent("Returning a book should restore borrowing capacity.");
    expect(card).toHaveTextContent("Already Implemented");
    expect(card).toHaveTextContent("AC 1");
    expect(card).toHaveTextContent("app/loans.py");
    expect(card).toHaveTextContent("return_book()");
    expect(card).not.toHaveTextContent("Return path already restores capacity.");
    expect(card).not.toHaveTextContent("Changed by this PR");
    expect(card).not.toHaveTextContent("Already present before this PR");
    const viewer = within(card).getByTestId("scope-evidence-viewer");
    expect(viewer).not.toHaveAttribute("open");
    await userEvent.click(
      within(card).getByRole("button", { name: /app\/loans\.py → return_book\(\)/ }),
    );
    expect(viewer).toHaveAttribute("open");
    expect(viewer).toHaveTextContent("return_book()");
    expect(viewer).toHaveTextContent("Pre-existing baseline evidence");
    expect(viewer).toHaveTextContent("def return_book(...): mark the loan as returned");
    expect(card).not.toHaveTextContent("Source navigation is unavailable");
    expect(card).not.toHaveTextContent("Dependency involving get_loan");
    expect(card).not.toHaveTextContent("modified function borrow_book");
    expect(card).not.toHaveTextContent("neighbouring helper");
    expect(card).not.toHaveTextContent("get_loan");
    expect(screen.getByTestId("report-section-scope")).not.toHaveTextContent(
      "Internal packaging limitation that must not be shown.",
    );
    expect(screen.queryByTestId("scope-criterion-diagnostics-0")).not.toBeInTheDocument();
    expect(screen.queryByTestId("scope-criterion-confidence")).not.toBeInTheDocument();
  });

  it("does not repeat the impact analysis summary", async () => {
    const report = await openReport(88);
    expect(screen.queryByTestId("report-section-impact")).not.toBeInTheDocument();
    expect(screen.queryByTestId("impact-summary")).not.toBeInTheDocument();
    expect(screen.queryByTestId("impact-status")).not.toBeInTheDocument();
    expect(report).not.toHaveTextContent("Impact Analysis");
    expect(report).not.toHaveTextContent("other dependent file");
    expect(screen.queryByRole("button", { name: "Impact" })).not.toBeInTheDocument();
  });

  it("keeps the risk level, a concise explanation and the factors, without evidence or limitations", async () => {
    await openReport(88);
    const risk = screen.getByTestId("report-section-risk");
    expect(risk).toHaveTextContent("medium");
    expect(screen.getByTestId("risk-summary")).toHaveTextContent(
      "Risk is medium with an overall score of 26.64. Highest factors: change complexity (60), dependency exposure (35), historical reliability (28).",
    );
    expect(risk).toHaveTextContent("Change complexity");
    expect(risk).toHaveTextContent("Dependency exposure");
    expect(risk).toHaveTextContent("CI validation");
    expect(risk).not.toHaveTextContent("Ci validation");
    expect(risk).not.toHaveTextContent("Scoring evidence");
    expect(risk).not.toHaveTextContent("What drives each score");
    expect(risk).not.toHaveTextContent("Limitations");
    expect(risk.querySelector("details")).toBeNull();
  });

  it("shows compact recommendation cards without scoring jargon", async () => {
    await openReport(88);
    const [first, second] = screen.getAllByTestId("test-recommendation");
    expect(first).toHaveTextContent("test_checkout_reserves_inventory");
    expect(first).toHaveTextContent("Critical");
    expect(first).toHaveTextContent("Changed fileshopcore/checkout.py");
    expect(first).toHaveTextContent("ExecutionExecuted (passed)");
    expect(first).toHaveTextContent("Evidence score100 points");
    expect(first).toHaveTextContent("Directly calls checkout, which is changed in this pull request.");
    expect(second).toHaveTextContent("tests/test_checkout.py");
    expect(second).toHaveTextContent("High");
    expect(second).toHaveTextContent("Evidence score65 points");
    expect(second).toHaveTextContent(
      "Directly imports checkout, shopcore.checkout from code changed in this pull request.",
    );
    expect(second).toHaveTextContent("ExecutionNo execution evidence");
    expect(second).not.toHaveTextContent("Executed");

    const tests = screen.getByTestId("report-section-tests");
    expect(tests.textContent).not.toMatch(
      /calls_function|imports_symbol|imports_module|evidence site|Confidence|maximum approved|P0|P1/,
    );
    expect(tests.querySelector("details")).toBeNull();
    expect(screen.getByTestId("tests-disclaimer")).toHaveTextContent(
      "a passing CI check alone does not",
    );
  });

  it("shows CI run metadata for each check", async () => {
    await openReport(88);
    const [check] = screen.getAllByTestId("validation-check");
    expect(check).toHaveTextContent("checkout-tests");
    expect(check).toHaveTextContent("CI workflow");
    expect(check).toHaveTextContent("#20481100201");
    expect(check).toHaveTextContent("Finished");
  });

  it("shows plain check statuses and no missing-evidence or limitation blocks", async () => {
    await openReport(88);
    const validation = screen.getByTestId("report-section-validation");
    expect(validation).toHaveTextContent("Passed");
    expect(validation).not.toHaveTextContent("Missing validation evidence");
    expect(validation).not.toHaveTextContent("Missing evidence");
    expect(validation).not.toHaveTextContent("Limitations");
    expect(validation.querySelector("details")).toBeNull();
  });

  it("does not present a conditionally ready pull request as ready and lists concise highlights", async () => {
    await openReport(88);
    const readiness = screen.getByTestId("report-section-readiness");
    expect(readiness).toHaveTextContent("conditionally ready");
    const summary = screen.getByTestId("readiness-summary");
    expect(summary).toHaveTextContent("Not ready yet");
    expect(summary).toHaveTextContent("2 conditions must be resolved");
    expect(summary).not.toHaveTextContent("No blockers, and the required evidence is present.");
    const highlights = screen.getByTestId("readiness-highlights");
    expect(highlights).toHaveTextContent("Test recommendation ranking is partial");
    expect(highlights).toHaveTextContent(
      "Recommended P0 test test_checkout_reserves_inventory has no execution evidence",
    );
    expect(readiness).not.toHaveTextContent("Conditions to resolve");
    expect(readiness.querySelector("details")).toBeNull();
  });

  it("shows the out-of-scope blocker for another employee's pull request", async () => {
    await openReport(91);
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Arjun Engineer");
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Checkout Experience");
    expect(screen.getByTestId("report-section-scope")).toHaveTextContent("Out of Scope");
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent("Out of Scope");
    expect(screen.queryByTestId("file-scope-reasons")).not.toBeInTheDocument();
    expect(screen.getByTestId("readiness-decision")).toHaveTextContent(
      "Change is out of scope for the linked task",
    );
    expect(screen.queryByTestId("readiness-conditions")).not.toBeInTheDocument();
  });

  it("does not show model explanations even when the analysis includes them", async () => {
    const report = await openReport(88);
    expect(dashboard.pull_requests[0].model_explanations?.modules.length).toBeGreaterThan(0);
    expect(screen.queryByTestId("report-section-model")).not.toBeInTheDocument();
    expect(screen.queryByTestId("model-explanations")).not.toBeInTheDocument();
    expect(report.textContent).not.toMatch(/Model explanations?|Nemotron|model calls?|Module [49]\)/i);
    expect(screen.queryByRole("button", { name: "Model explanations" })).not.toBeInTheDocument();
  });

  it("links back to the list when the report was opened directly", async () => {
    const user = userEvent.setup();
    await openReport(88);
    const back = screen.getByTestId("back-to-list");
    expect(back).toHaveAttribute("href", "/change-intelligence");
    await user.click(back);
    expect(await screen.findByTestId("pr-list")).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent(/^\/change-intelligence$/);
  });

  it.each([88, 89, 90, 91])("does not show the stored analysis record for pull request #%i", async (number) => {
    const report = await openReport(number);
    expect(screen.queryByTestId("full-report")).not.toBeInTheDocument();
    const visible = (report.textContent ?? "").replace("Report snapshot generated", "");
    expect(visible).not.toMatch(/Stored analysis record|Module 12|content hash|snapshot|Evidence accepted/i);
    expect(report.querySelector("details:not(.cid-scope-evidence-viewer):not(.cid-cross-task-quiet)")).toBeNull();
  });

  it("separates the last analysis run from the report snapshot time", async () => {
    await openReport(88);
    const overview = screen.getByTestId("report-section-overview");
    const facts = Array.from(overview.querySelectorAll(".cid-facts > div")).map((row) => [
      row.querySelector("dt")?.textContent,
      row.querySelector("dd")?.textContent,
    ]);
    const lastAnalyzed = facts.find(([label]) => label === "Last analyzed")?.[1];
    const generated = facts.find(([label]) => label === "Report snapshot generated")?.[1];
    expect(lastAnalyzed).toBeTruthy();
    expect(generated).toBeTruthy();
    expect(lastAnalyzed).not.toBe(generated);
    expect(overview).not.toHaveTextContent("Analysed");
  });

  it("keeps the impact analysis summary off the report for every impact status", async () => {
    const report = await openReport(88);
    expect(screen.queryByTestId("report-section-impact")).not.toBeInTheDocument();
    expect(report).not.toHaveTextContent("Impact Analysis");
    expect(report).not.toHaveTextContent("other dependent file");
    expect(screen.queryByTestId("impact-coverage-gaps")).not.toBeInTheDocument();
  });

  it("does not show a partial impact summary", async () => {
    const report = await openReport(90);
    expect(screen.queryByTestId("report-section-impact")).not.toBeInTheDocument();
    expect(report).not.toHaveTextContent("no other dependent files were identified");
    expect(report).not.toHaveTextContent("Unresolved internal import");
  });

  it("lists out-of-scope paths without per-file reason diagnostics", async () => {
    await openReport(91);
    const scope = screen.getByTestId("report-section-scope");
    expect(scope).toHaveTextContent("Out of Scope");
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent(
      "Checkout reserves seller inventory quantities.",
    );
    expect(screen.queryByTestId("file-scope-reasons")).not.toBeInTheDocument();
    expect(scope).not.toHaveTextContent("What the task asks for");
    expect(scope).not.toHaveTextContent("normalize_phone");
  });

  it("keeps Last analyzed distinct from Report snapshot generated with second precision", async () => {
    const [pr88, ...rest] = dashboard.pull_requests;
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue({
      ...dashboard,
      pull_requests: [
        {
          ...pr88,
          last_run_at: "2026-03-02T10:00:17Z",
          report_generated_at: "2026-03-02T10:00:05Z",
        },
        ...rest,
      ],
    });
    await openReport(88);
    const overview = screen.getByTestId("report-section-overview");
    const facts = Array.from(overview.querySelectorAll(".cid-facts > div")).map((row) => [
      row.querySelector("dt")?.textContent,
      row.querySelector("dd")?.textContent,
    ]);
    const lastAnalyzed = facts.find(([label]) => label === "Last analyzed")?.[1] ?? "";
    const generated = facts.find(([label]) => label === "Report snapshot generated")?.[1] ?? "";
    expect(lastAnalyzed).toMatch(/:\d{2}\b/);
    expect(generated).toMatch(/:\d{2}\b/);
    expect(lastAnalyzed).not.toBe(generated);
  });

  it("labels mixed symbol changes from symbol kinds, not the file change type", async () => {
    const [pr88, ...rest] = dashboard.pull_requests;
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue({
      ...dashboard,
      pull_requests: [
        {
          ...pr88,
          files: [
            {
              path: "shopcore/inventory.py",
              change_type: "modified",
              additions: 15,
              deletions: 0,
              summary: null,
            },
          ],
          scope: {
            ...pr88.scope,
            files: [
              {
                path: "shopcore/inventory.py",
                classification: "in_scope",
                certainty: "high",
                explanation: "Matched requirements.",
                matched_requirements: [],
                unmatched_requirements: [],
                changed_symbols: [
                  { name: "ReservationError", kind: "class", change: "added" },
                  { name: "reserve", kind: "function", change: "added" },
                  { name: "available", kind: "function", change: "modified" },
                ],
                commit_messages: [],
                uncertainty_reasons: [],
              },
            ],
          },
          impact: { ...pr88.impact, edges: [] },
        },
        ...rest,
      ],
    });
    await openReport(88);
    const [inventory] = within(screen.getByTestId("report-section-code")).getAllByTestId("changed-file");
    expect(inventory).toHaveTextContent("Added ReservationError, reserve; Modified available");
    expect(inventory).not.toHaveTextContent("Changes ReservationError");
  });

  it("does not list per-file reasons when every file is in scope", async () => {
    await openReport(88);
    expect(screen.queryByTestId("file-scope-reasons")).not.toBeInTheDocument();
  });

  it("groups partially in-scope files from semantic assessments", async () => {
    const [pr88, ...rest] = dashboard.pull_requests;
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue({
      ...dashboard,
      pull_requests: [
        {
          ...pr88,
          scope: {
            ...pr88.scope,
            within_scope: "partially_in_scope",
            semantic: {
              available: true,
              overall: "partially_addressed",
              scope_decision: { scope_verdict: "partially_in_scope", confidence: "medium", fulfilment_summary: {}, limitations: [] },
              summary: "Some requirements are only partially evidenced.",
              requirements: [
                {
                  statement: "Checkout reserves inventory for each line.",
                  classification: "partially_implements",
                  certainty: "medium",
                  explanation: "Partial fulfilment only.",
                  supported_behaviours: [],
                  unsupported_behaviours: [],
                  files: ["shopcore/checkout.py"],
                  symbols: [],
                  direct_evidence: [],
                  indirect_evidence: [],
                  missing_evidence: [],
                },
              ],
            },
          },
        },
        ...rest,
      ],
    });
    await openReport(88);
    const scope = screen.getByTestId("report-section-scope");
    expect(screen.getByTestId("scope-decision-badge")).toHaveTextContent(
      "Partially In Scope — includes unrelated changes",
    );
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent("Partially Completed");
    expect(screen.getByTestId("scope-completion-line")).toHaveTextContent("1 partially");
    expect(screen.queryByTestId("file-scope-reasons")).not.toBeInTheDocument();
    expect(scope).not.toHaveTextContent("Shared words alone do not show");
  });

  it("keeps scope wording separate from completion wording", async () => {
    const enriched = structuredClone(dashboard);
    const target = enriched.pull_requests.find((item) => item.pull_request_number === 88)!;
    target.scope.semantic!.scope_decision = {
      scope_verdict: "partially_in_scope",
      confidence: "high",
      fulfilment_summary: {},
      limitations: [],
    };
    target.scope.semantic!.fulfilment_counters = {
      total: 4,
      satisfied: 4,
      implemented_in_pr: 4,
      partially: 0,
      already_implemented: 0,
      not_completed: 0,
      unproven: 0,
    };
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(enriched);
    await openReport(88);
    expect(screen.getByTestId("scope-decision-badge")).toHaveTextContent(
      "Partially In Scope — includes unrelated changes",
    );
    expect(screen.getByTestId("scope-completion-line")).toHaveTextContent("4 of 4 criteria delivered");
    expect(screen.getByTestId("scope-answer-banner")).toHaveTextContent(
      "All criteria delivered; the PR also includes changes unrelated to the task.",
    );
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("4 / 4");
    expect(screen.getByTestId("report-section-scope")).not.toHaveTextContent("Partially Completed");
  });

  it("reads counters from the published fulfilment counters", async () => {
    const enriched = structuredClone(dashboard);
    const target = enriched.pull_requests.find((item) => item.pull_request_number === 88)!;
    target.scope.semantic!.fulfilment_counters = {
      total: 4,
      satisfied: 2,
      implemented_in_pr: 1,
      partially: 1,
      already_implemented: 1,
      not_completed: 1,
      unproven: 0,
    };
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(enriched);
    await openReport(88);
    expect(screen.getByTestId("scope-completion-line")).toHaveTextContent(
      "1 delivered, 1 partially, 1 not delivered, 1 already on main",
    );
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("2 / 4");
    expect(screen.getByTestId("scope-progress-legend")).toHaveTextContent("Partially implemented (1)");
    expect(screen.getByTestId("scope-progress-legend")).toHaveTextContent("Not completed (1)");
  });

  it("shows the label normalisation, missing behaviour, and notes on a criterion card", async () => {
    const enriched = structuredClone(dashboard);
    const target = enriched.pull_requests.find((item) => item.pull_request_number === 88)!;
    const [first, ...others] = target.scope.semantic!.requirements;
    target.scope.semantic!.requirements = [
      {
        ...first,
        classification: "partially_implements",
        missing_behaviour: ["pending items are not checked"],
        notes: ["not covered by a test"],
        label_normalisation: "Normalised from Implemented: judge reported missing behaviour",
      },
      ...others,
    ];
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(enriched);
    await openReport(88);
    const findings = screen.getByTestId("scope-criterion-findings");
    expect(within(findings).getByTestId("scope-criterion-normalisation")).toHaveTextContent(
      "Normalised from Implemented: judge reported missing behaviour",
    );
    expect(within(findings).getByTestId("scope-criterion-missing")).toHaveTextContent(
      "pending items are not checked",
    );
    expect(within(findings).getByTestId("scope-criterion-notes")).toHaveTextContent(
      "not covered by a test",
    );
  });

  it("uses singular wording for a single changed file", async () => {
    await openReport(90);
    expect(within(screen.getByTestId("report-section-code")).getByText("1 file")).toBeInTheDocument();
    expect(screen.queryByTestId("impact-summary")).not.toBeInTheDocument();
  });

  it("styles readiness and risk badges differently", async () => {
    await openReport(88);
    const overview = screen.getByTestId("report-section-overview");
    const readiness = overview.querySelector(".cid-readiness-conditionally_ready");
    const risk = overview.querySelector(".cid-risk-medium");
    expect(readiness).toHaveClass("cid-badge", "cid-badge-readiness");
    expect(readiness).not.toHaveClass("cid-badge-risk");
    expect(risk).toHaveClass("cid-badge", "cid-badge-risk");
    expect(risk).not.toHaveClass("cid-badge-readiness");
  });

  it("keeps missing evidence visible for a pull request without a task", async () => {
    await openReport(89);
    const task = screen.getByTestId("report-section-task");
    expect(task).toHaveTextContent("No task linked");
    expect(task).toHaveTextContent("No task is linked to this pull request");
    expect(task).toHaveTextContent("No explicit task mapping was supplied.");
    expect(screen.queryByTestId("task-details")).not.toBeInTheDocument();
    expect(screen.getByTestId("scope-criteria-empty")).toHaveTextContent(
      "No acceptance criteria or inferred requirements were available",
    );
    expect(screen.queryByTestId("report-section-impact")).not.toBeInTheDocument();
    expect(screen.getByTestId("report-section-cross-task")).toHaveTextContent(
      "No other project tasks are potentially affected.",
    );
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Not supplied");
    expect(screen.getByTestId("readiness-summary")).toHaveTextContent("Task mapping unavailable.");
    expect(screen.getByTestId("readiness-highlights")).toHaveTextContent("Task mapping unavailable");
    expect(screen.getByTestId("report-section-tests")).toHaveTextContent("No recommended tests");
  });

  it("shows the blocker and the failed required check for a not-ready pull request", async () => {
    await openReport(90);
    expect(screen.getByTestId("readiness-decision")).toHaveTextContent(
      "1 confirmed blocking issue prevents this pull request from being ready.",
    );
    expect(screen.getByTestId("readiness-decision")).toHaveTextContent("Blocking issues");
    expect(screen.getByTestId("readiness-decision")).toHaveTextContent("Required check failed");
    expect(screen.getByTestId("report-section-validation")).toHaveTextContent("1 failed");
    expect(screen.getByTestId("report-section-validation")).toHaveTextContent("Failed");
    expect(screen.getByTestId("report-section-readiness")).toHaveTextContent("not ready");
  });

  it("explains when the pull request is not in the analysis", async () => {
    renderAt("/change-intelligence/pull-requests/999");
    expect(await screen.findByTestId("pr-not-found")).toHaveTextContent(
      "Pull request #999 was not found",
    );
    expect(screen.queryByTestId("pr-report")).not.toBeInTheDocument();
  });

  describe("hybrid mode", () => {
    const [template] = dashboard.pull_requests;
    const hybridRow = (number: number, title: string) => ({
      ...template,
      id: `live:${number}`,
      pull_request_number: number,
      title,
    });
    const hybridRows = [
      hybridRow(1, "Consume reserved inventory after successful payment"),
      hybridRow(2, "Feature/order payment status handling stacked"),
    ];

    beforeEach(() => {
      // The report page requests the routed PR explicitly. An unfiltered list
      // request is not used here.
      vi.mocked(getChangeIntelligenceDashboard).mockImplementation(async (params) => {
        const requested =
          typeof params === "object" ? (params.pullRequest ?? null) : null;
        const number = requested ?? 1;
        return {
          ...dashboard,
          pull_requests: hybridRows.filter((row) => row.pull_request_number === number),
        };
      });
    });

    it.each([
      [2, "Feature/order payment status handling stacked"],
      [1, "Consume reserved inventory after successful payment"],
    ])("requests and renders pull request #%i explicitly", async (number, title) => {
      renderAt(`/change-intelligence/pull-requests/${number}?mode=hybrid`);
      expect(await screen.findByTestId("pr-report-title")).toHaveTextContent(title);
      expect(screen.queryByTestId("pr-not-found")).not.toBeInTheDocument();
      expect(getChangeIntelligenceDashboard).toHaveBeenCalledWith({
        refresh: false,
        repository: null,
        pullRequest: number,
        taskId: null,
        dataMode: "hybrid",
      });
    });
  });

  it("requests only the routed pull request in mock mode", async () => {
    renderAt("/change-intelligence/pull-requests/89?mode=mock");
    await screen.findByTestId("pr-report");
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(1);
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledWith({
      refresh: false,
      repository: null,
      pullRequest: 89,
      taskId: null,
      dataMode: "mock",
    });
  });

  describe("metadata-first analysis", () => {
    const [template] = dashboard.pull_requests;
    const metadataRow = {
      ...template,
      readiness_status: null,
      risk_level: null,
      risk_score: null,
      last_run_at: null,
      head_revision: "c".repeat(40),
      analysis_state: "not_analysed" as const,
      analysed_head_revision: null,
    };

    function respondWith(row: typeof template) {
      return { ...dashboard, pull_requests: [row] };
    }

    it("offers Analyse for an unanalysed PR without requesting analysis on open", async () => {
      vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(respondWith(metadataRow));
      renderAt(`/change-intelligence/pull-requests/${template.pull_request_number}?mode=hybrid`);
      expect(await screen.findByTestId("pr-pending-analysis")).toBeInTheDocument();
      expect(screen.getByTestId("analysis-state")).toHaveTextContent("Not Analysed");
      expect(screen.getByTestId("pending-analysis-message")).toHaveTextContent(
        "has not been analysed yet",
      );
      expect(screen.getByTestId("pending-analyse")).toHaveTextContent("Analyse");
      expect(screen.queryByTestId("pr-report")).not.toBeInTheDocument();
      expect(screen.queryByText("Insufficient Evidence")).not.toBeInTheDocument();
      expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(1);
      expect(vi.mocked(getChangeIntelligenceDashboard).mock.calls[0]?.[0]).not.toHaveProperty(
        "analyse",
      );
    });

    it("analyses only the selected PR when Analyse is clicked", async () => {
      const user = userEvent.setup();
      vi.mocked(getChangeIntelligenceDashboard)
        .mockResolvedValueOnce(respondWith(metadataRow))
        .mockResolvedValueOnce(
          respondWith({ ...template, analysis_state: "analysed", analysed_head_revision: template.head_revision }),
        );
      renderAt(`/change-intelligence/pull-requests/${template.pull_request_number}?mode=hybrid`);
      await user.click(await screen.findByTestId("pending-analyse"));
      expect(await screen.findByTestId("pr-report")).toBeInTheDocument();
      expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(2);
      expect(getChangeIntelligenceDashboard).toHaveBeenLastCalledWith({
        refresh: false,
        analyse: true,
        repository: null,
        pullRequest: template.pull_request_number,
        taskId: null,
        dataMode: "hybrid",
      });
      expect(screen.getByTestId("analysis-state")).toHaveTextContent("Analysed");
    });

    it("reuses an existing analysis on open without another analysis request", async () => {
      vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(
        respondWith({ ...template, analysis_state: "analysed", analysed_head_revision: template.head_revision }),
      );
      renderAt(`/change-intelligence/pull-requests/${template.pull_request_number}?mode=hybrid`);
      expect(await screen.findByTestId("pr-report")).toBeInTheDocument();
      expect(screen.getByTestId("analysis-state")).toHaveTextContent("Analysed");
      expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(1);
      expect(vi.mocked(getChangeIntelligenceDashboard).mock.calls[0]?.[0]).toMatchObject({
        refresh: false,
      });
      expect(vi.mocked(getChangeIntelligenceDashboard).mock.calls[0]?.[0]).not.toHaveProperty(
        "analyse",
      );
    });

    it("marks a moved head commit stale and offers Reanalyse", async () => {
      const user = userEvent.setup();
      vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(
        respondWith({
          ...metadataRow,
          analysis_state: "stale",
          analysed_head_revision: "b".repeat(40),
          last_run_at: template.last_run_at,
        }),
      );
      renderAt(`/change-intelligence/pull-requests/${template.pull_request_number}?mode=hybrid`);
      expect(await screen.findByTestId("pr-pending-analysis")).toBeInTheDocument();
      expect(screen.getByTestId("analysis-state")).toHaveTextContent("Analysis Stale");
      expect(screen.getByTestId("pending-analysis-message")).toHaveTextContent("bbbbbbbbbbbb");
      expect(screen.getByTestId("pending-analysis-message")).toHaveTextContent("cccccccccccc");
      await user.click(screen.getByRole("button", { name: "Reanalyse" }));
      expect(getChangeIntelligenceDashboard).toHaveBeenLastCalledWith(
        expect.objectContaining({ analyse: true, pullRequest: template.pull_request_number }),
      );
    });

    it("retries a failed analysis explicitly for this PR only", async () => {
      const user = userEvent.setup();
      const failed = structuredClone(template);
      if (failed.scope.semantic?.scope_decision) {
        failed.scope.semantic.scope_decision.scope_verdict = null;
        failed.scope.semantic.scope_decision.analysis_status = "analysis_failed";
        failed.scope.semantic.scope_decision.analysis_failure_reason = "rate limit";
      }
      vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(
        respondWith({ ...failed, analysis_state: "failed" }),
      );
      renderAt(`/change-intelligence/pull-requests/${template.pull_request_number}?mode=hybrid`);
      expect(await screen.findByTestId("analysis-failed-banner")).toBeInTheDocument();
      expect(screen.getByTestId("analysis-state")).toHaveTextContent("Analysis Failed");
      expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(1);
      await user.click(screen.getByTestId("analysis-retry"));
      expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(2);
      expect(getChangeIntelligenceDashboard).toHaveBeenLastCalledWith(
        expect.objectContaining({ analyse: true, pullRequest: template.pull_request_number }),
      );
    });

    it("Refresh analysis reanalyses only the selected PR", async () => {
      const user = userEvent.setup();
      await openReport(88);
      await user.click(screen.getByTestId("reanalyse-pr"));
      expect(getChangeIntelligenceDashboard).toHaveBeenLastCalledWith({
        refresh: true,
        repository: null,
        pullRequest: 88,
        taskId: null,
        dataMode: "hybrid",
      });
    });
  });

  it("shows attributed hunk lines on an Implemented card", async () => {
    const patched = structuredClone(dashboard);
    const requirement = patched.pull_requests[0]?.scope.semantic?.requirements[0];
    expect(requirement).toBeTruthy();
    if (!requirement) {
      return;
    }
    requirement.evidence_items = [
      {
        kind: "implementation_hunk",
        role: "direct",
        path: "shopcore/inventory.py",
        symbol: "reserve",
        excerpt: "+def reserve(order_id, lines)",
        novelty: "introduced_by_pr",
      },
      {
        kind: "diff",
        role: "direct",
        path: "shopcore/helpers.py",
        excerpt: "+unrelated helper line",
        novelty: "introduced_by_pr",
      },
    ];
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(patched);
    await openReport(88);
    const card = screen.getAllByTestId("scope-criterion")[0];
    expect(card).toHaveTextContent("Implemented");
    expect(card).toHaveTextContent("shopcore/inventory.py");
    expect(card).toHaveTextContent("reserve()");
    expect(card).toHaveTextContent("+def reserve(order_id, lines)");
    expect(card).not.toHaveTextContent("unrelated helper line");
    expect(card).not.toHaveTextContent("No direct evidence was returned for this requirement.");
  });

  it("shows analysis failed with a retry button instead of a scope verdict", async () => {
    const patched = structuredClone(dashboard);
    const semantic = patched.pull_requests[0]?.scope.semantic;
    expect(semantic).toBeTruthy();
    if (!semantic?.scope_decision) {
      return;
    }
    semantic.scope_decision.scope_verdict = null;
    semantic.scope_decision.analysis_status = "analysis_failed";
    semantic.scope_decision.analysis_failure_reason = "AI provider unavailable: no credits";
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(patched);
    await openReport(88);
    expect(screen.getByTestId("analysis-failed-banner")).toHaveTextContent(
      "Analysis failed — AI provider unavailable: no credits",
    );
    expect(screen.getByTestId("analysis-retry")).toBeInTheDocument();
    expect(screen.getByTestId("report-section-overview")).not.toHaveTextContent("Insufficient Evidence");
  });

  it("keeps the last successful result visible when the latest refresh failed", async () => {
    const patched = structuredClone(dashboard);
    patched.latest_refresh_failed = true;
    patched.latest_refresh_failure_reason = "AI provider unavailable: no credits";
    patched.showing_cached_result = true;
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(patched);
    await openReport(88);
    expect(screen.getByTestId("refresh-failed-banner")).toHaveTextContent(
      "Latest refresh failed — AI provider unavailable: no credits",
    );
    expect(screen.getByTestId("refresh-failed-banner")).toHaveTextContent("Showing the last successful result");
    expect(screen.getByTestId("analysis-retry")).toBeInTheDocument();
    expect(screen.getByTestId("pr-report")).toBeInTheDocument();
  });

  it("shows the loading state and recovers from a failed request", async () => {
    const user = userEvent.setup();
    vi.mocked(getChangeIntelligenceDashboard)
      .mockRejectedValueOnce(new ApiError("Analysis service unavailable", 503))
      .mockResolvedValueOnce(dashboard);
    renderAt("/change-intelligence/pull-requests/88");
    expect(screen.getByTestId("ci-loading")).toBeInTheDocument();
    expect(await screen.findByTestId("ci-error")).toHaveTextContent("Analysis service unavailable");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("pr-report")).toBeInTheDocument();
  });
});
