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
    expect(checkout).toHaveTextContent("Changes checkout · used by tests/test_checkout.py");
    expect(checkout).not.toHaveTextContent("shopcore.checkout");
    expect(orders).toHaveTextContent("Adds Order");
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
    expect(risk).toHaveTextContent("low");
    expect(screen.getByTestId("risk-summary")).toHaveTextContent(
      "Risk is low with an overall score of 21.15. Highest factors: change complexity (45), CI validation (0).",
    );
    expect(risk).toHaveTextContent("Change complexity");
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
    expect(conditions).toHaveTextContent("Test recommendations is partial");
    expect(conditions).toHaveTextContent("Recommended test (P0) has no execution evidence");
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
    expect(report.textContent).not.toMatch(/Stored analysis record|Module 12|content hash|snapshot|Evidence accepted/i);
    expect(report.querySelector("details")).toBeNull();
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
