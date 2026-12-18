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
  "impact",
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
      pullRequest: null,
      dataMode: "mock",
    });
  });

  it.each([88, 89, 90, 91])("never shows internal identifiers for pull request #%i", async (number) => {
    await openReport(number);
    expect(screen.getByTestId("pr-report-page").textContent).not.toMatch(INTERNAL_ID);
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

  it("shows overall decision, per-criterion assessments, and backend file groups", async () => {
    await openReport(88);
    const scope = screen.getByTestId("report-section-scope");
    expect(scope).toHaveTextContent("In Scope");
    expect(screen.getByTestId("scope-overall")).toHaveTextContent("Overall decision");
    expect(screen.getByTestId("scope-criterion-counts")).toHaveTextContent("Acceptance criteria");
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent(
      "Checkout calls inventory reservation for each order line.",
    );
    expect(screen.getAllByTestId("scope-criterion").length).toBeGreaterThan(0);
    expect(screen.getByTestId("in-scope-files")).toHaveTextContent("shopcore/checkout.py");
    expect(screen.getByTestId("in-scope-files")).toHaveTextContent("shopcore/inventory.py");
    expect(screen.getByTestId("out-of-scope-files-empty")).toHaveTextContent("No files in this category.");
    expect(screen.getByTestId("partially-in-scope-files-empty")).toHaveTextContent(
      "No files in this category.",
    );
    expect(scope).not.toHaveTextContent("Lexical scope");
    expect(screen.getByTestId("scope-file-classification")).toBeInTheDocument();
  });

  it("classifies files from semantic assessments, not lexical path lists", async () => {
    const enriched = structuredClone(dashboard);
    const target = enriched.pull_requests.find((item) => item.pull_request_number === 88);
    expect(target).toBeTruthy();
    target!.scope.within_scope = "in_scope";
    target!.scope.in_scope_paths = ["app/api/wishlist.py"];
    target!.scope.semantic = {
      available: true,
      overall: "unsupported",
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
    expect(screen.getByTestId("out-of-scope-files")).toHaveTextContent("app/api/wishlist.py");
    expect(screen.getByTestId("out-of-scope-files")).toHaveTextContent(
      "app/services/wishlist_service.py",
    );
    expect(screen.getByTestId("in-scope-files-empty")).toBeInTheDocument();
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent(
      "Customers can add active products to their cart.",
    );
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Out of Scope");
  });

  it("maps ambiguous semantic scope to Insufficient Evidence and partial file bucket", async () => {
    const enriched = structuredClone(dashboard);
    const target = enriched.pull_requests.find((item) => item.pull_request_number === 88);
    expect(target).toBeTruthy();
    target!.scope.semantic = {
      available: true,
      overall: "ambiguous",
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
    expect(screen.getByTestId("partially-in-scope-files")).toHaveTextContent("app/api/wishlist.py");
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Insufficient Evidence");
    expect(screen.getByTestId("scope-criteria")).toHaveTextContent("Already implemented");
  });

  it("shows a short impact summary without dependency lists or coverage diagnostics", async () => {
    await openReport(88);
    const impact = screen.getByTestId("report-section-impact");
    expect(screen.getByTestId("impact-summary")).toHaveTextContent(
      "2 files changed; 1 other dependent file was identified.",
    );
    expect(impact).not.toHaveTextContent("called from");
    expect(impact).not.toHaveTextContent("Unresolved");
    expect(impact).not.toHaveTextContent("Analysis detail");
    expect(impact).not.toHaveTextContent("Limitations");
    expect(impact).not.toHaveTextContent("Why impact coverage is incomplete");
    expect(screen.queryByTestId("impact-coverage-gaps")).not.toBeInTheDocument();
    expect(impact.querySelector("details")).toBeNull();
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
    expect(screen.getByTestId("out-of-scope-files-empty")).toBeInTheDocument();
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
    expect(report.querySelector("details")).toBeNull();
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

  it("takes the impact status from the explicit status field", async () => {
    await openReport(88);
    expect(screen.getByTestId("impact-status")).toHaveTextContent("Complete");
    expect(screen.queryByTestId("impact-coverage-gaps")).not.toBeInTheDocument();
  });

  it("keeps a complete impact complete when only generic limitations are present", async () => {
    const [pr88, ...rest] = dashboard.pull_requests;
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue({
      ...dashboard,
      pull_requests: [
        {
          ...pr88,
          impact: {
            ...pr88.impact,
            limitations: ["Static analysis cannot prove runtime behaviour."],
          },
        },
        ...rest,
      ],
    });
    await openReport(88);
    expect(screen.getByTestId("impact-status")).toHaveTextContent("Complete");
    expect(screen.getByTestId("report-section-impact")).not.toHaveTextContent("Partial");
  });

  it("keeps partial impact as a status and short summary without unresolved-import diagnostics", async () => {
    await openReport(90);
    expect(screen.getByTestId("impact-status")).toHaveTextContent("Partial");
    expect(screen.getByTestId("impact-summary")).toHaveTextContent(
      "1 file changed; no other dependent files were identified.",
    );
    const impact = screen.getByTestId("report-section-impact");
    expect(impact).not.toHaveTextContent("Unresolved internal import");
    expect(impact).not.toHaveTextContent("shopcore.reservation_events");
    expect(screen.queryByTestId("impact-coverage-gaps")).not.toBeInTheDocument();
  });

  it("shows an insufficient-evidence impact status without coverage-gap diagnostics", async () => {
    const [pr88, ...rest] = dashboard.pull_requests;
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue({
      ...dashboard,
      pull_requests: [
        {
          ...pr88,
          impact: {
            ...pr88.impact,
            status: "insufficient_evidence",
            status_explanation: "Dependency traversal was not run, so the impact of this change was not assessed.",
          },
        },
        ...rest,
      ],
    });
    await openReport(88);
    expect(screen.getByTestId("impact-status")).toHaveTextContent("Insufficient evidence");
    expect(screen.getByTestId("impact-summary")).toHaveTextContent(
      "2 files changed; 1 other dependent file was identified.",
    );
    expect(screen.queryByTestId("impact-coverage-gaps")).not.toBeInTheDocument();
    expect(screen.getByTestId("report-section-impact")).not.toHaveTextContent(
      "Dependency traversal was not run",
    );
  });

  it("lists out-of-scope paths without per-file reason diagnostics", async () => {
    await openReport(91);
    const scope = screen.getByTestId("report-section-scope");
    expect(scope).toHaveTextContent("Out of Scope");
    // Fixture requirement files are empty; file buckets stay empty without inventing lexical paths.
    expect(screen.getByTestId("out-of-scope-files-empty")).toBeInTheDocument();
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
    expect(scope).toHaveTextContent("Partially In Scope");
    expect(screen.getByTestId("partially-in-scope-files")).toHaveTextContent("shopcore/checkout.py");
    expect(screen.queryByTestId("file-scope-reasons")).not.toBeInTheDocument();
    expect(scope).not.toHaveTextContent("Shared words alone do not show");
  });

  it("uses singular wording for a single changed file", async () => {
    await openReport(90);
    expect(within(screen.getByTestId("report-section-code")).getByText("1 file")).toBeInTheDocument();
    expect(screen.getByTestId("impact-summary")).toHaveTextContent(
      "1 file changed; no other dependent files were identified.",
    );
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
    expect(screen.getByTestId("out-of-scope-files-empty")).toHaveTextContent(
      "No files in this category.",
    );
    expect(screen.getByTestId("in-scope-files-empty")).toBeInTheDocument();
    expect(screen.getByTestId("partially-in-scope-files-empty")).toBeInTheDocument();
    expect(screen.getByTestId("report-section-impact")).toHaveTextContent("Impact analysis is unavailable.");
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
      // Mirrors the hybrid backend: an explicit PR returns that PR only; an
      // unfiltered request analyses only the lowest mapped PR (#1).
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
        dataMode: "hybrid",
      });
    });
  });

  it("loads the full mock analysis without a pull request filter", async () => {
    renderAt("/change-intelligence/pull-requests/89?mode=mock");
    await screen.findByTestId("pr-report");
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(1);
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledWith({
      refresh: false,
      repository: null,
      pullRequest: null,
      dataMode: "mock",
    });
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
