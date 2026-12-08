import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { dashboard, renderAt } from "@/features/change-intelligence/changeIntelligence.fixtures";
import { clearDashboardCache } from "@/features/change-intelligence/useChangeIntelligenceDashboard";
import { getChangeIntelligenceDashboard } from "@/services/changeIntelligenceApi";

vi.mock("@/services/changeIntelligenceApi", () => ({
  getChangeIntelligenceDashboard: vi.fn(),
}));

function renderPage(entry = "/change-intelligence") {
  return renderAt(entry);
}

describe("ChangeIntelligencePage", () => {
  beforeEach(() => {
    clearDashboardCache();
    vi.mocked(getChangeIntelligenceDashboard).mockReset();
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(dashboard);
  });

  it("shows every organisation on load and recalculates the cards from those pull requests", async () => {
    renderPage();
    expect(await screen.findByTestId("pr-row-88")).toBeInTheDocument();
    expect(screen.getByTestId("pr-row-89")).toBeInTheDocument();
    expect(screen.getByTestId("pr-row-90")).toBeInTheDocument();
    expect(screen.getByTestId("pr-row-91")).toBeInTheDocument();
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("4");
    expect(screen.getByTestId("kpi-conditionally_ready")).toHaveTextContent("1");
    expect(screen.getByTestId("kpi-not_ready")).toHaveTextContent("2");
    expect(screen.getByTestId("kpi-insufficient_evidence")).toHaveTextContent("1");
    expect(screen.getByTestId("kpi-ready")).toHaveTextContent("0");
    expect(screen.getByTestId("poc-badge")).toHaveTextContent("POC – Mock Data");
    expect(screen.getByTestId("team-limitation")).toHaveTextContent(
      "1 pull request has no organisation, team, project, or employee because no task is linked to it.",
    );
  });

  it("filters by team and separates employees within the same team", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("pr-row-91");
    await user.selectOptions(screen.getByTestId("filter-team"), "team-checkout");
    expect(screen.queryByTestId("pr-row-89")).not.toBeInTheDocument();
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("3");
    expect(screen.getByTestId("location")).toHaveTextContent("team=team-checkout");

    await user.selectOptions(screen.getByTestId("filter-employee"), "emp-arjun");
    expect(screen.getByTestId("pr-row-91")).toBeInTheDocument();
    expect(screen.queryByTestId("pr-row-88")).not.toBeInTheDocument();
    expect(screen.getByTestId("pr-row-91")).toHaveTextContent("Checkout Experience");
    expect(screen.getByTestId("pr-row-91")).toHaveTextContent("Arjun Engineer");
    expect(screen.getByTestId("kpi-not_ready")).toHaveTextContent("1");
  });

  it("renders only the full-width pull request table without a side detail panel", async () => {
    renderPage();
    await screen.findByTestId("pr-row-88");
    expect(screen.getByTestId("pr-list")).toBeInTheDocument();
    expect(screen.queryByTestId("analysis-panel")).not.toBeInTheDocument();
    expect(screen.queryByTestId("readiness-decision")).not.toBeInTheDocument();
    expect(screen.queryByTestId("model-explanations")).not.toBeInTheDocument();
    expect(screen.getByTestId("pr-row-88")).toHaveTextContent("medium");
    expect(screen.getByTestId("pr-row-88")).toHaveTextContent("26.64");
    expect(screen.getByTestId("pr-row-90")).toHaveTextContent("not ready");
  });

  it("shows the branch and short head commit in each row, or Not supplied when missing", async () => {
    const [pr88, pr89, ...rest] = dashboard.pull_requests;
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue({
      ...dashboard,
      pull_requests: [pr88, { ...pr89, source_branch: null, head_revision: null }, ...rest],
    });
    renderPage();
    const row = await screen.findByTestId("pr-row-88");
    const [branch] = Array.from(row.querySelectorAll("[data-testid='pr-row-branch']"));
    expect(branch).toHaveTextContent("feature/checkout-inventory");
    expect(branch).toHaveTextContent("222222222222");
    expect(branch).not.toHaveTextContent("2222222222222222222222222222222222222222");
    const branchCode = branch.querySelector("code");
    expect(branchCode).toHaveAttribute("title", "feature/checkout-inventory");
    const missing = screen.getByTestId("pr-row-89").querySelector("[data-testid='pr-row-branch']");
    expect(missing).toHaveTextContent("Not supplied");
    expect(missing).toHaveTextContent("Head commit not supplied");
    expect(screen.getByRole("columnheader", { name: "Branch" })).toBeInTheDocument();
  });

  it("keeps second-precision in the Last analyzed header", async () => {
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue({
      ...dashboard,
      last_run_at: "2026-03-02T10:00:17Z",
      generated_at: "2026-03-02T10:00:05Z",
    });
    renderPage();
    await screen.findByTestId("pr-row-88");
    const stamp = screen.getByTestId("analysis-timestamp");
    expect(stamp).toHaveTextContent(/^Last analyzed /);
    expect(stamp.textContent).toMatch(/:\d{2}\b.*:\d{2}\b/);
  });

  it("uses singular and plural file counts in the rows", async () => {
    renderPage();
    expect(await screen.findByTestId("pr-row-90")).toHaveTextContent("1 file +");
    expect(screen.getByTestId("pr-row-88")).toHaveTextContent("3 files +");
    expect(screen.getByTestId("pr-row-90")).not.toHaveTextContent("1 files");
  });

  it("labels the header timestamp as the last analysis run", async () => {
    renderPage();
    await screen.findByTestId("pr-row-88");
    const stamp = screen.getByTestId("analysis-timestamp");
    expect(stamp).toHaveTextContent(/^Last analyzed /);
    expect(stamp).not.toHaveTextContent("Not supplied");
  });

  it("filters by organisation, project, and employee, then restores the broader set", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("pr-row-89");

    await user.selectOptions(screen.getByTestId("filter-organization"), "org-shopcore");
    expect(screen.queryByTestId("pr-row-89")).not.toBeInTheDocument();
    expect(screen.getByTestId("pr-row-88")).toBeInTheDocument();
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("3");
    expect(screen.getByTestId("kpi-insufficient_evidence")).toHaveTextContent("0");
    expect(screen.getByTestId("location")).toHaveTextContent("org=org-shopcore");

    await user.selectOptions(screen.getByTestId("filter-project"), "proj-commerce");
    await user.selectOptions(screen.getByTestId("filter-employee"), "emp-mina");
    expect(screen.getAllByRole("row")).toHaveLength(3);

    await user.selectOptions(screen.getByTestId("filter-employee"), "all");
    await user.selectOptions(screen.getByTestId("filter-project"), "all");
    await user.selectOptions(screen.getByTestId("filter-organization"), "all");
    expect(screen.getByTestId("pr-row-89")).toBeInTheDocument();
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("4");
    expect(screen.getByTestId("location")).toHaveTextContent(/^\/change-intelligence$/);
  });

  it("searches inside the current scope and shows an empty state", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("pr-row-88");
    await user.selectOptions(screen.getByTestId("filter-organization"), "org-shopcore");
    await user.type(screen.getByTestId("pr-search"), "failed");
    expect(screen.getByTestId("pr-row-90")).toBeInTheDocument();
    expect(screen.queryByTestId("pr-row-88")).not.toBeInTheDocument();

    await user.clear(screen.getByTestId("pr-search"));
    await user.type(screen.getByTestId("pr-search"), "zzzz-not-a-pr");
    expect(screen.getByTestId("empty-results")).toBeInTheDocument();
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("0");
  });

  it("restores filters and search from the URL", async () => {
    renderPage("/change-intelligence?org=org-shopcore&q=failed");
    expect(await screen.findByTestId("pr-row-90")).toBeInTheDocument();
    expect(screen.queryByTestId("pr-row-88")).not.toBeInTheDocument();
    expect(screen.getByTestId("filter-organization")).toHaveValue("org-shopcore");
    expect(screen.getByTestId("pr-search")).toHaveValue("failed");
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("1");
  });

  it("opens the dedicated report when a row is clicked", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByTestId("pr-row-90"));
    expect(await screen.findByTestId("pr-report")).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/change-intelligence/pull-requests/90");
    expect(screen.getByTestId("pr-report-title")).toHaveTextContent(
      "Checkout change with a failed required check",
    );
    expect(screen.queryByTestId("pr-list")).not.toBeInTheDocument();
  });

  it("opens the report from the keyboard through the row link", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("pr-row-88");
    const link = screen.getByRole("link", { name: "Open the report for pull request #88" });
    expect(link).toHaveAttribute("href", "/change-intelligence/pull-requests/88");
    link.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByTestId("pr-report")).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/change-intelligence/pull-requests/88");
  });

  it("returns to the list with the previous filters and search after going back", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("pr-row-88");
    await user.selectOptions(screen.getByTestId("filter-organization"), "org-shopcore");
    await user.type(screen.getByTestId("pr-search"), "failed");
    await user.click(screen.getByTestId("pr-row-90"));
    await screen.findByTestId("pr-report");

    await user.click(screen.getByTestId("back-to-list"));
    expect(await screen.findByTestId("pr-row-90")).toBeInTheDocument();
    expect(screen.queryByTestId("pr-row-88")).not.toBeInTheDocument();
    expect(screen.getByTestId("filter-organization")).toHaveValue("org-shopcore");
    expect(screen.getByTestId("pr-search")).toHaveValue("failed");
    expect(screen.getByTestId("location")).toHaveTextContent(
      "/change-intelligence?org=org-shopcore&q=failed",
    );
  });

  it("reuses the loaded analysis between the list and the report", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByTestId("pr-row-88"));
    await screen.findByTestId("pr-report");
    await user.click(screen.getByTestId("back-to-list"));
    await screen.findByTestId("pr-row-88");
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(1);
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledWith(false);
  });

  it("asks the server to rebuild the analysis when Refresh is pressed", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("pr-row-88");
    await user.click(screen.getByTestId("ci-refresh"));
    expect(getChangeIntelligenceDashboard).toHaveBeenLastCalledWith(true);
  });
});
