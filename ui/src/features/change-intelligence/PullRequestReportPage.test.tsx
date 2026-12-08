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
    expect(screen.getByTestId("report-section-scope")).toHaveTextContent("In scope");
    expect(screen.getByTestId("report-section-risk")).toHaveTextContent("Change complexity");
    expect(screen.getByTestId("report-section-tests")).toHaveTextContent(
      "test_checkout_reserves_inventory",
    );
    expect(screen.getByTestId("report-section-validation")).toHaveTextContent("All passed");
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledWith(false);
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

  it("does not show requirement coverage in scope validation", async () => {
    await openReport(88);
    const scope = screen.getByTestId("report-section-scope");
    expect(scope).not.toHaveTextContent("Requirement coverage");
    expect(scope).not.toHaveTextContent("Requirements covered");
    expect(scope).not.toHaveTextContent("Not demonstrated");
    expect(scope).not.toHaveTextContent("Every requirement was covered");
    expect(scope).toHaveTextContent("shopcore/orders.py");
  });

  it("shows semantic requirement fulfilment without raw backend ids", async () => {
    await openReport(88);
    const semantic = screen.getByTestId("semantic-scope");
    expect(semantic).toHaveTextContent("Requirement fulfilment");
    expect(semantic).toHaveTextContent("Fully addressed");
    expect(semantic).toHaveTextContent("Implements");
    expect(semantic).not.toHaveTextContent("Unrelated");
    expect(semantic).not.toHaveTextContent("fifteen minutes");
    expect(semantic).toHaveTextContent("Direct evidence");
    expect(semantic).toHaveTextContent("Checkout calls inventory reservation");
    expect(semantic.textContent ?? "").not.toMatch(INTERNAL_ID);
    const rows = screen.getAllByTestId("semantic-requirement");
    expect(rows.length).toBeGreaterThanOrEqual(4);
    for (const row of rows) {
      expect(row).toHaveTextContent("Implements");
    }
  });

  it("distinguishes direct evidence, indirect evidence, and missing evidence", async () => {
    const enriched = structuredClone(dashboard);
    const target = enriched.pull_requests.find((item) => item.pull_request_number === 88);
    expect(target).toBeTruthy();
    target!.scope.semantic = {
      available: true,
      overall: "partially_addressed",
      summary: "Mixed evidence quality across requirements.",
      requirements: [
        {
          statement: "Checkout reserves inventory for each line.",
          classification: "partially_implements",
          certainty: "medium",
          explanation: "Reservation call is present; expiry behaviour is not.",
          supported_behaviours: ["checkout calls inventory reservation"],
          unsupported_behaviours: ["expire unconfirmed reservations on a timer"],
          files: ["shopcore/checkout.py"],
          symbols: ["checkout"],
          direct_evidence: ["Behaviour in shopcore/checkout.py: reserve(order_id, lines)"],
          indirect_evidence: ["Indirect dependency involving shopcore/orders.py: imports checkout"],
          missing_evidence: ["No diff evidence for reservation expiry timer."],
        },
        {
          statement: "Reject checkout when the caller is unauthenticated.",
          classification: "insufficient_evidence",
          certainty: "low",
          explanation: "Diffs were unavailable for the auth guard path.",
          supported_behaviours: [],
          unsupported_behaviours: ["authenticate or authorise access"],
          files: [],
          symbols: [],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: ["Diff unavailable for shopcore/auth.py"],
        },
      ],
    };
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(enriched);
    await openReport(88);
    const semantic = screen.getByTestId("semantic-scope");
    expect(semantic).toHaveTextContent("Partially implements");
    expect(semantic).toHaveTextContent("Insufficient evidence");
    expect(semantic).toHaveTextContent("Direct evidence");
    expect(semantic).toHaveTextContent("Indirect dependency evidence");
    expect(semantic).toHaveTextContent("Missing evidence for this requirement");
    expect(semantic).toHaveTextContent("No diff evidence for reservation expiry timer.");
    expect(semantic.textContent ?? "").not.toMatch(INTERNAL_ID);
  });

  it("shows an impact summary and each real dependency once, without unresolved or limitation blocks", async () => {
    await openReport(88);
    const impact = screen.getByTestId("report-section-impact");
    expect(screen.getByTestId("impact-summary")).toHaveTextContent(
      "2 files changed; 1 other file depends on them.",
    );
    expect(within(impact).getAllByText("tests/test_checkout.py")).toHaveLength(1);
    expect(impact).toHaveTextContent("called from");
    expect(impact).not.toHaveTextContent("Unresolved");
    expect(impact).not.toHaveTextContent("Analysis detail");
    expect(impact).not.toHaveTextContent("Limitations");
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

  it("does not present a conditionally ready pull request as ready and lists its conditions", async () => {
    await openReport(88);
    const readiness = screen.getByTestId("report-section-readiness");
    expect(readiness).toHaveTextContent("conditionally ready");
    const summary = screen.getByTestId("readiness-summary");
    expect(summary).toHaveTextContent("Not ready yet");
    expect(summary).toHaveTextContent("2 conditions must be resolved");
    expect(summary).not.toHaveTextContent("No blockers, and the required evidence is present.");
    const conditions = screen.getByTestId("readiness-conditions");
    expect(conditions).toHaveTextContent("Conditions to resolve");
    expect(conditions).toHaveTextContent("Test recommendation ranking is partial");
    expect(conditions).toHaveTextContent(
      "Recommended P0 test test_checkout_reserves_inventory has no execution evidence",
    );
    expect(readiness.querySelector("details")).toBeNull();
  });

  it("shows the out-of-scope blocker for another employee's pull request", async () => {
    await openReport(91);
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Arjun Engineer");
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Checkout Experience");
    expect(screen.getByTestId("report-section-scope")).toHaveTextContent("Out of scope");
    expect(screen.getByTestId("report-section-scope")).toHaveTextContent("shopcore/payments/gateway.py");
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

  it("explains a partial impact with the unresolved internal import", async () => {
    await openReport(90);
    expect(screen.getByTestId("impact-status")).toHaveTextContent("Partial");
    const gaps = screen.getByTestId("impact-coverage-gaps");
    expect(gaps).toHaveTextContent("Unresolved internal import");
    expect(gaps).toHaveTextContent(
      "shopcore/inventory.py imports shopcore.reservation_events, which could not be found",
    );
    expect(gaps).not.toHaveTextContent(/missing|truncated|\{|\[/i);
  });

  it("shows an insufficient-evidence impact status without calling it partial", async () => {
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
    expect(screen.getByTestId("impact-coverage-gaps")).toHaveTextContent("Dependency traversal was not run");
  });

  it("explains why each out-of-scope file does not match the task", async () => {
    await openReport(91);
    const reasons = screen.getByTestId("file-scope-reasons");
    expect(reasons).toHaveTextContent("What the task asks for");
    expect(reasons).toHaveTextContent("Checkout reserves seller inventory quantities.");
    const [profile, gateway] = within(reasons).getAllByTestId("file-scope-reason");
    expect(profile).toHaveTextContent("shopcore/customers/profile.py");
    expect(profile).toHaveTextContent("Out of scope");
    expect(profile).toHaveTextContent("Medium certainty");
    expect(profile).toHaveTextContent(
      "Added InvalidPhoneNumber (class), normalize_phone (function); Modified update_phone (function).",
    );
    expect(profile).toHaveTextContent("No task requirement shares words with this file’s path or diff.");
    expect(profile).not.toHaveTextContent("Commit context");
    expect(gateway).toHaveTextContent("Modified charge_card (function).");
    expect(gateway).toHaveTextContent(
      "Commit context (shared by every file in the commit, not only this one): “Retry gateway timeouts; normalize phone numbers”.",
    );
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

  it("labels shared requirement words as not proof of implementation", async () => {
    const [pr88, ...rest] = dashboard.pull_requests;
    const [file] = pr88.scope.files;
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue({
      ...dashboard,
      pull_requests: [
        { ...pr88, scope: { ...pr88.scope, files: [{ ...file, classification: "partially_in_scope" }] } },
        ...rest,
      ],
    });
    await openReport(88);
    const [reason] = screen.getAllByTestId("file-scope-reason");
    expect(reason).toHaveTextContent("Partly in scope");
    expect(reason).toHaveTextContent(
      "Shares the words “checkout”, “inventory” with “Implement inventory reservation during checkout”.",
    );
    expect(reason).toHaveTextContent("Shared words alone do not show the requirement is implemented.");
  });

  it("uses singular wording for a single changed file", async () => {
    await openReport(90);
    expect(within(screen.getByTestId("report-section-code")).getByText("1 file")).toBeInTheDocument();
    expect(screen.getByTestId("impact-summary")).toHaveTextContent(
      "1 file changed; no other file was found to depend on it.",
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
    expect(screen.getByTestId("report-section-scope")).toHaveTextContent("Task mapping was not supplied.");
    expect(screen.getByTestId("report-section-impact")).toHaveTextContent("Impact analysis is unavailable.");
    expect(screen.getByTestId("report-section-overview")).toHaveTextContent("Not supplied");
    expect(screen.getByTestId("readiness-decision")).toHaveTextContent(
      "No confirmed blocker, but required evidence is missing.",
    );
    expect(screen.getByTestId("readiness-decision")).toHaveTextContent("Task mapping unavailable");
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
