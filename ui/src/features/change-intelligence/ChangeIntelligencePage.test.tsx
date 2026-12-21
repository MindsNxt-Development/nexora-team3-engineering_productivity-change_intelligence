import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  dashboard,
  hybridDashboard,
  renderAt,
} from "@/features/change-intelligence/changeIntelligence.fixtures";
import { clearDashboardCache } from "@/features/change-intelligence/useChangeIntelligenceDashboard";
import { getChangeIntelligenceDashboard } from "@/services/changeIntelligenceApi";
import type { PocDashboardResponse } from "@/types/changeIntelligence";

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
    expect(screen.queryByTestId("poc-badge")).not.toBeInTheDocument();
    expect(screen.queryByTestId("data-mode-panel")).not.toBeInTheDocument();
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

  it("keeps a compact dashboard header without mode or timestamp chrome", async () => {
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue({
      ...dashboard,
      last_run_at: "2026-03-02T10:00:17Z",
      generated_at: "2026-03-02T10:00:05Z",
    });
    renderPage();
    await screen.findByTestId("pr-row-88");
    const header = screen.getByTestId("ci-dashboard-header");
    expect(header).toHaveTextContent("Change Intelligence");
    expect(header).toHaveTextContent("AI-assisted change analysis for pull requests.");
    expect(screen.getByTestId("ci-breadcrumb")).toHaveTextContent("Engineering Productivity");
    expect(screen.getByTestId("ci-refresh")).toBeInTheDocument();
    expect(screen.queryByTestId("analysis-timestamp")).not.toBeInTheDocument();
    expect(screen.queryByTestId("poc-badge")).not.toBeInTheDocument();
  });

  it("uses singular and plural file counts in the rows", async () => {
    renderPage();
    expect(await screen.findByTestId("pr-row-90")).toHaveTextContent("1 file +");
    expect(screen.getByTestId("pr-row-88")).toHaveTextContent("3 files +");
    expect(screen.getByTestId("pr-row-90")).not.toHaveTextContent("1 files");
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
    expect(screen.getByTestId("location")).toHaveTextContent(
      "/change-intelligence/pull-requests/90?mode=hybrid&repository=shopcore%2Fcheckout",
    );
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
    expect(link).toHaveAttribute(
      "href",
      "/change-intelligence/pull-requests/88?mode=hybrid&repository=shopcore%2Fcheckout",
    );
    link.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByTestId("pr-report")).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent(
      "/change-intelligence/pull-requests/88?mode=hybrid&repository=shopcore%2Fcheckout",
    );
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
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledWith({
      refresh: false,
      repository: null,
      pullRequest: null,
      taskId: null,
      dataMode: "hybrid",
    });
  });

  it("reloads repository metadata, without analysing, when Refresh is pressed", async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByTestId("pr-row-88");
    await user.click(screen.getByTestId("ci-refresh"));
    expect(getChangeIntelligenceDashboard).toHaveBeenLastCalledWith({
      refresh: true,
      repository: null,
      pullRequest: null,
      taskId: null,
      dataMode: "hybrid",
    });
    for (const [params] of vi.mocked(getChangeIntelligenceDashboard).mock.calls) {
      expect(params).not.toHaveProperty("analyse");
    }
  });

  describe("metadata-first overview", () => {
    function withStates(): PocDashboardResponse {
      const [first, second, third, fourth] = dashboard.pull_requests;
      const metadataOnly = {
        readiness_status: null,
        risk_level: null,
        risk_score: null,
        last_run_at: null,
      };
      return {
        ...dashboard,
        pull_requests: [
          { ...first, analysis_state: "analysed", analysed_head_revision: first.head_revision },
          { ...second, ...metadataOnly, analysis_state: "not_analysed" },
          {
            ...third,
            ...metadataOnly,
            analysis_state: "stale",
            analysed_head_revision: "b".repeat(40),
          },
          { ...fourth, ...metadataOnly, analysis_state: "not_analysed" },
        ],
      };
    }

    it("lists every PR immediately with its analysis status", async () => {
      vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(withStates());
      renderPage();
      for (const number of [88, 89, 90, 91]) {
        expect(await screen.findByTestId(`pr-row-${number}`)).toBeInTheDocument();
      }
      const state = (number: number) =>
        screen.getByTestId(`pr-row-${number}`).querySelector('[data-testid="analysis-state"]');
      expect(state(88)).toHaveTextContent("Analysed");
      expect(state(89)).toHaveTextContent("Not Analysed");
      expect(state(90)).toHaveTextContent("Analysis Stale");
      expect(state(91)).toHaveTextContent("Not Analysed");
      expect(screen.getByTestId("pr-row-89")).not.toHaveTextContent("Unavailable");
      expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(1);
      expect(vi.mocked(getChangeIntelligenceDashboard).mock.calls[0]?.[0]).toMatchObject({
        pullRequest: null,
      });
      expect(vi.mocked(getChangeIntelligenceDashboard).mock.calls[0]?.[0]).not.toHaveProperty(
        "analyse",
      );
    });

    it("counts Not Analysed separately from Insufficient Evidence", async () => {
      vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(withStates());
      renderPage();
      await screen.findByTestId("pr-row-88");
      expect(screen.getByTestId("kpi-total")).toHaveTextContent("4");
      expect(screen.getByTestId("kpi-not_analysed")).toHaveTextContent("2");
      expect(screen.getByTestId("kpi-insufficient_evidence")).toHaveTextContent("0");
    });

    it("shows a failed analysis state on the overview", async () => {
      const response = withStates();
      response.pull_requests[0] = { ...response.pull_requests[0], analysis_state: "failed" };
      vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(response);
      renderPage();
      const row = await screen.findByTestId("pr-row-88");
      expect(row.querySelector('[data-testid="analysis-state"]')).toHaveTextContent(
        "Analysis Failed",
      );
    });

    it("opens an unanalysed PR without requesting its analysis", async () => {
      const user = userEvent.setup();
      vi.mocked(getChangeIntelligenceDashboard).mockImplementation(async (params) => {
        const response = withStates();
        const number = typeof params === "object" ? params.pullRequest : null;
        return number == null
          ? response
          : {
              ...response,
              pull_requests: response.pull_requests.filter(
                (row) => row.pull_request_number === number,
              ),
            };
      });
      renderPage();
      await user.click(await screen.findByTestId("pr-row-89"));
      expect(await screen.findByTestId("pr-pending-analysis")).toBeInTheDocument();
      expect(getChangeIntelligenceDashboard).toHaveBeenLastCalledWith(
        expect.objectContaining({ refresh: false, pullRequest: 89, dataMode: "hybrid" }),
      );
      for (const [params] of vi.mocked(getChangeIntelligenceDashboard).mock.calls) {
        expect(params).not.toHaveProperty("analyse");
      }
    });
  });

  it("shows a data-mode selector next to repository filters without provenance chrome", async () => {
    renderPage();
    await screen.findByTestId("pr-row-88");
    const filters = screen.getByTestId("repository-pr-filters");
    expect(filters).toHaveTextContent("Data mode");
    expect(filters).toHaveTextContent("Repository");
    expect(filters).not.toHaveTextContent("Pull request");
    expect(screen.getByTestId("filter-data-mode")).toHaveValue("hybrid");
    expect(screen.getByTestId("active-data-mode")).toHaveTextContent("Hybrid (Live GitHub)");
    expect(screen.getByTestId("filter-repository")).toHaveValue("shopcore/checkout");
    expect(screen.queryByTestId("filter-pull-request")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Repository")).toBe(screen.getByTestId("filter-repository"));
    expect(screen.queryByLabelText("Pull request")).not.toBeInTheDocument();
    expect(screen.queryByTestId("poc-badge")).not.toBeInTheDocument();
    expect(screen.queryByTestId("data-mode-panel")).not.toBeInTheDocument();
    expect(screen.queryByTestId("source-provenance")).not.toBeInTheDocument();
    expect(screen.queryByTestId("evidence-limitations")).not.toBeInTheDocument();
    expect(screen.queryByTestId("data-source-label")).not.toBeInTheDocument();
  });

  it("switches to Hybrid mode by requesting live data_mode from the API", async () => {
    const user = userEvent.setup();
    vi.mocked(getChangeIntelligenceDashboard)
      .mockResolvedValueOnce(dashboard)
      .mockResolvedValueOnce(hybridDashboard);
    renderPage("/change-intelligence?mode=mock");
    await screen.findByTestId("pr-row-88");
    await user.selectOptions(screen.getByTestId("filter-data-mode"), "hybrid");
    expect(await screen.findByTestId("pr-row-7")).toBeInTheDocument();
    expect(screen.queryByTestId("pr-row-88")).not.toBeInTheDocument();
    expect(screen.getByTestId("active-data-mode")).toHaveTextContent("Hybrid (Live GitHub)");
    expect(screen.getByTestId("location")).toHaveTextContent("mode=hybrid");
    expect(getChangeIntelligenceDashboard).toHaveBeenLastCalledWith({
      refresh: false,
      repository: null,
      pullRequest: null,
      taskId: null,
      dataMode: "hybrid",
    });
    expect(screen.queryByTestId("source-provenance")).not.toBeInTheDocument();
    expect(screen.queryByTestId("evidence-limitations")).not.toBeInTheDocument();
    expect(screen.queryByText(/Hybrid mode/i)).not.toBeInTheDocument();
  });

  it("keeps hybrid repository selection without showing live provenance copy", async () => {
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(hybridDashboard);
    renderPage("/change-intelligence?mode=hybrid");
    expect(await screen.findByTestId("pr-row-7")).toBeInTheDocument();
    expect(screen.getByTestId("filter-data-mode")).toHaveValue("hybrid");
    expect(screen.getByTestId("filter-repository")).toHaveValue("acme/checkout");
    expect(screen.queryByTestId("filter-pull-request")).not.toBeInTheDocument();
    expect(screen.getByTestId("pr-row-8")).toBeInTheDocument();
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("2");
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledWith({
      refresh: false,
      repository: null,
      pullRequest: null,
      taskId: null,
      dataMode: "hybrid",
    });
    expect(screen.queryByTestId("poc-badge")).not.toBeInTheDocument();
    expect(screen.queryByTestId("source-provenance")).not.toBeInTheDocument();
    expect(screen.queryByTestId("evidence-limitations")).not.toBeInTheDocument();
    expect(screen.queryByText(/Hybrid mode/i)).not.toBeInTheDocument();
  });

  it("loads every pull request for the selected repository without a PR dropdown", async () => {
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(hybridDashboard);
    renderPage("/change-intelligence?mode=hybrid&repository=acme%2Fcheckout");
    expect(await screen.findByTestId("pr-row-7")).toBeInTheDocument();
    expect(screen.getByTestId("pr-row-8")).toBeInTheDocument();
    expect(screen.queryByTestId("filter-pull-request")).not.toBeInTheDocument();
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("2");
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledWith({
      refresh: false,
      repository: "acme/checkout",
      pullRequest: null,
      taskId: null,
      dataMode: "hybrid",
    });
  });

  it("opens each repository pull request on its own report", async () => {
    const user = userEvent.setup();
    vi.mocked(getChangeIntelligenceDashboard).mockImplementation(async (params) => {
      const requested = typeof params === "object" ? (params.pullRequest ?? null) : null;
      if (requested == null) {
        return hybridDashboard;
      }
      return {
        ...hybridDashboard,
        pull_requests: hybridDashboard.pull_requests.filter(
          (row) => row.pull_request_number === requested,
        ),
      };
    });
    renderPage("/change-intelligence?mode=hybrid&repository=acme%2Fcheckout");
    await user.click(await screen.findByTestId("pr-row-7"));
    expect(await screen.findByTestId("pr-report-title")).toHaveTextContent(
      hybridDashboard.pull_requests[0].title,
    );
    expect(screen.getByTestId("location")).toHaveTextContent(
      "/change-intelligence/pull-requests/7?mode=hybrid&repository=acme%2Fcheckout",
    );
    await user.click(screen.getByTestId("back-to-list"));
    expect(await screen.findByTestId("pr-row-7")).toBeInTheDocument();
    expect(screen.getByTestId("pr-row-8")).toBeInTheDocument();

    await user.click(screen.getByTestId("pr-row-8"));
    expect(await screen.findByTestId("pr-report-title")).toHaveTextContent(
      hybridDashboard.pull_requests[1].title,
    );
    expect(screen.getByTestId("location")).toHaveTextContent(
      "/change-intelligence/pull-requests/8?mode=hybrid&repository=acme%2Fcheckout",
    );
  });

  it("searches and counts across the complete repository pull request list", async () => {
    const user = userEvent.setup();
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(hybridDashboard);
    renderPage("/change-intelligence?mode=hybrid&repository=acme%2Fcheckout");
    await screen.findByTestId("pr-row-7");
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("2");
    await user.type(screen.getByTestId("pr-search"), hybridDashboard.pull_requests[1].title);
    expect(screen.getByTestId("pr-row-8")).toBeInTheDocument();
    expect(screen.queryByTestId("pr-row-7")).not.toBeInTheDocument();
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("1");
  });

  it("reloads the pull request list when the repository changes", async () => {
    const user = userEvent.setup();
    const paymentsDashboard: PocDashboardResponse = {
      ...hybridDashboard,
      selection: {
        ...hybridDashboard.selection!,
        repository: "acme/payments",
        available_repositories: ["acme/checkout", "acme/payments"],
        available_pull_request_numbers: [21],
      },
      pull_requests: [
        {
          ...hybridDashboard.pull_requests[0],
          id: "github:repository:acme/payments:21",
          pull_request_number: 21,
          title: "Payments reconciliation",
          repository_name: "acme/payments",
        },
      ],
    };
    const checkoutDashboard: PocDashboardResponse = {
      ...hybridDashboard,
      selection: {
        ...hybridDashboard.selection!,
        available_repositories: ["acme/checkout", "acme/payments"],
      },
    };
    vi.mocked(getChangeIntelligenceDashboard).mockImplementation(async (params) => {
      const repository = typeof params === "object" ? params.repository : null;
      return repository === "acme/payments" ? paymentsDashboard : checkoutDashboard;
    });
    renderPage("/change-intelligence?mode=hybrid");
    expect(await screen.findByTestId("pr-row-7")).toBeInTheDocument();
    expect(screen.getByTestId("pr-row-8")).toBeInTheDocument();
    await user.selectOptions(screen.getByTestId("filter-repository"), "acme/payments");
    expect(await screen.findByTestId("pr-row-21")).toBeInTheDocument();
    expect(screen.queryByTestId("pr-row-7")).not.toBeInTheDocument();
    expect(screen.queryByTestId("pr-row-8")).not.toBeInTheDocument();
    expect(screen.getByTestId("kpi-total")).toHaveTextContent("1");
    expect(getChangeIntelligenceDashboard).toHaveBeenLastCalledWith({
      refresh: false,
      repository: "acme/payments",
      pullRequest: null,
      taskId: null,
      dataMode: "hybrid",
    });
  });
});
