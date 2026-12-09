import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GitHubConnectionPage } from "@/features/github-connection/GitHubConnectionPage";
import * as githubApi from "@/services/githubIntegrationApi";
import type { GitHubConnectionSummary, GitHubStatus } from "@/types/github";

vi.mock("@/services/githubIntegrationApi");

const connectionA: GitHubConnectionSummary = {
  connection_id: "conn-a",
  organisation: "acme-org",
  organisation_name: "Acme Organisation",
  account_login: "octocat",
  membership_verified: true,
  last_validated_at: "2026-11-08T12:00:00+00:00",
  status: "connected",
};

const connectionB: GitHubConnectionSummary = {
  connection_id: "conn-b",
  organisation: "beta-org",
  organisation_name: "Beta Organisation",
  account_login: "hubot",
  membership_verified: true,
  last_validated_at: "2026-11-09T12:00:00+00:00",
  status: "connected",
};

const disconnectedStatus: GitHubStatus = {
  connected: false,
  connection_status: "disconnected",
  organisation: null,
  organisation_name: null,
  account_login: null,
  membership_verified: false,
  last_validated_at: null,
  message: "GitHub organisation is not connected.",
  eligible_organisations: [],
  connections: [],
};

const connectedStatus: GitHubStatus = {
  connected: true,
  connection_status: "connected",
  organisation: "acme-org",
  organisation_name: "Acme Organisation",
  account_login: "octocat",
  membership_verified: true,
  last_validated_at: "2026-11-08T12:00:00+00:00",
  message: "GitHub organisation is connected.",
  eligible_organisations: [],
  connections: [connectionA],
  connection_id: "conn-a",
};

const multiStatus: GitHubStatus = {
  connected: true,
  connection_status: "connected",
  organisation: "acme-org",
  organisation_name: "Acme Organisation",
  account_login: "octocat",
  membership_verified: true,
  last_validated_at: "2026-11-08T12:00:00+00:00",
  message: "2 GitHub connection(s) configured.",
  eligible_organisations: [],
  connections: [connectionA, connectionB],
  connection_id: "conn-a",
};

const selectionStatus: GitHubStatus = {
  connected: false,
  connection_status: "selection_required",
  organisation: null,
  organisation_name: null,
  account_login: "octocat",
  membership_verified: false,
  last_validated_at: null,
  message:
    "Multiple eligible organisations detected (2). Select one organisation to complete the connection.",
  eligible_organisations: [
    { login: "acme-org", name: "Acme Organisation", role: "member" },
    { login: "beta-org", name: "Beta Organisation", role: "admin" },
  ],
  connections: [],
};

describe("GitHubConnectionPage", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.spyOn(window, "confirm").mockReturnValue(true);
  });

  it("requires only a PAT for the first connection", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(disconnectedStatus);
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);

    expect(await screen.findByTestId("connection-status")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Connection" })).toBeInTheDocument();
    expect(screen.getByText("Manage your GitHub connections and organisation access.")).toBeInTheDocument();
    expect(screen.getByTestId("overview-org-count")).toHaveTextContent("0");
    expect(screen.getByTestId("overview-active-count")).toHaveTextContent("0");
    expect(screen.getByTestId("overview-health")).toHaveTextContent("Disconnected");
    expect(screen.queryByTestId("unified-catalogue")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Connect GitHub" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Enter a fine-grained GitHub personal access token.",
    );
  });

  it("toggles PAT visibility", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(disconnectedStatus);
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);
    await screen.findByTestId("connection-status");

    const tokenInput = screen.getByPlaceholderText("github_pat_…");
    expect(tokenInput).toHaveAttribute("type", "password");

    await user.click(screen.getByRole("button", { name: "Show" }));
    expect(tokenInput).toHaveAttribute("type", "text");

    await user.click(screen.getByRole("button", { name: "Hide" }));
    expect(tokenInput).toHaveAttribute("type", "password");
  });

  it("connects the first PAT and shows a connection card", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(disconnectedStatus);
    vi.mocked(githubApi.connectGitHub).mockResolvedValue(connectedStatus);
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);
    await screen.findByTestId("connection-status");

    await user.type(screen.getByPlaceholderText("github_pat_…"), "github_pat_secret");
    await user.click(screen.getByRole("button", { name: "Connect GitHub" }));

    await waitFor(() => {
      expect(githubApi.connectGitHub).toHaveBeenCalledWith({
        personal_access_token: "github_pat_secret",
      });
    });

    expect(await screen.findByTestId("connection-list")).toBeInTheDocument();
    expect(screen.getByTestId("connection-card-conn-a")).toHaveTextContent("acme-org");
    expect(screen.getByTestId("connection-card-conn-a")).toHaveTextContent("octocat");
    expect(screen.queryByPlaceholderText("github_pat_…")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add GitHub Connection" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("GitHub organisation is connected.");
    expect(screen.getByTestId("overview-org-count")).toHaveTextContent("1");
    expect(screen.getByTestId("overview-active-count")).toHaveTextContent("1");
    expect(screen.getByTestId("overview-health")).toHaveTextContent("Healthy");
  });

  it("adds a second PAT without losing the first connection", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(githubApi.connectGitHub).mockResolvedValue(multiStatus);
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);
    expect(await screen.findByTestId("connection-card-conn-a")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Add GitHub Connection" }));
    await user.type(screen.getByPlaceholderText("github_pat_…"), "github_pat_second");
    await user.click(screen.getByRole("button", { name: "Add connection" }));

    await waitFor(() => {
      expect(githubApi.connectGitHub).toHaveBeenCalledWith({
        personal_access_token: "github_pat_second",
      });
    });

    expect(await screen.findByTestId("connection-card-conn-a")).toBeInTheDocument();
    expect(screen.getByTestId("connection-card-conn-b")).toBeInTheDocument();
    expect(screen.getByTestId("connection-list").querySelectorAll(".connection-item")).toHaveLength(
      2,
    );
  });

  it("displays multiple connection cards and overview totals", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(multiStatus);

    render(<GitHubConnectionPage />);

    expect(await screen.findByTestId("connection-card-conn-a")).toHaveTextContent(
      "Acme Organisation",
    );
    expect(screen.getByTestId("connection-card-conn-b")).toHaveTextContent("Beta Organisation");
    expect(screen.getByTestId("overview-org-count")).toHaveTextContent("2");
    expect(screen.getByTestId("overview-active-count")).toHaveTextContent("2");
    expect(screen.getByTestId("overview-health")).toHaveTextContent("Healthy");
  });

  it("validates an individual connection by id", async () => {
    vi.mocked(githubApi.getGitHubStatus)
      .mockResolvedValueOnce(multiStatus)
      .mockResolvedValueOnce(multiStatus);
    vi.mocked(githubApi.validateGitHubConnection).mockResolvedValue({
      valid: true,
      organisation: "acme-org",
      organisation_name: "Acme Organisation",
      account_login: "octocat",
      membership_verified: true,
      message: "Organisation membership verified for acme-org.",
      connection_id: "conn-a",
      status: "connected",
    });
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);
    const card = await screen.findByTestId("connection-card-conn-a");
    await user.click(within(card).getByRole("button", { name: "Validate Connection" }));

    await waitFor(() => {
      expect(githubApi.validateGitHubConnection).toHaveBeenCalledWith("conn-a");
    });
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Organisation membership verified for acme-org.",
    );
    expect(screen.queryByText(/github_pat/i)).not.toBeInTheDocument();
  });

  it("disconnects one connection after confirmation and keeps the other", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(multiStatus);
    vi.mocked(githubApi.disconnectGitHubConnection).mockResolvedValue({
      ...connectedStatus,
      connections: [connectionB],
      organisation: "beta-org",
      organisation_name: "Beta Organisation",
      account_login: "hubot",
      connection_id: "conn-b",
      message: "Disconnected connection 'conn-a'. Other GitHub connections remain intact.",
    });
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);
    const card = await screen.findByTestId("connection-card-conn-a");
    await user.click(within(card).getByRole("button", { name: "Disconnect" }));

    expect(window.confirm).toHaveBeenCalled();
    await waitFor(() => {
      expect(githubApi.disconnectGitHubConnection).toHaveBeenCalledWith("conn-a");
    });
    expect(githubApi.disconnectGitHub).not.toHaveBeenCalled();
    expect(await screen.findByTestId("connection-card-conn-b")).toBeInTheDocument();
    expect(screen.queryByTestId("connection-card-conn-a")).not.toBeInTheDocument();
  });

  it("cancels disconnection when confirmation is dismissed", async () => {
    vi.mocked(window.confirm).mockReturnValue(false);
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);
    const card = await screen.findByTestId("connection-card-conn-a");
    await user.click(within(card).getByRole("button", { name: "Disconnect" }));

    expect(githubApi.disconnectGitHubConnection).not.toHaveBeenCalled();
    expect(screen.getByTestId("connection-card-conn-a")).toBeInTheDocument();
  });

  it("keeps remaining connections visible when one token is invalid", async () => {
    const mixed: GitHubStatus = {
      ...multiStatus,
      connections: [connectionA, { ...connectionB, status: "invalid" }],
    };
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(mixed);

    render(<GitHubConnectionPage />);

    expect(await screen.findByTestId("connection-card-conn-b")).toHaveTextContent(
      "Invalid / expired",
    );
    expect(screen.getByTestId("connection-card-conn-a")).toHaveTextContent("Connected");
    expect(screen.getByTestId("overview-active-count")).toHaveTextContent("1");
    expect(screen.getByTestId("overview-health")).toHaveTextContent("Degraded");
  });

  it("does not render the repository catalogue on the connection screen", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(multiStatus);

    render(<GitHubConnectionPage />);

    expect(await screen.findByTestId("connection-list")).toBeInTheDocument();
    expect(screen.queryByTestId("unified-catalogue")).not.toBeInTheDocument();
    expect(screen.queryByTestId("catalogue-search")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Refresh catalogue" })).not.toBeInTheDocument();
  });

  it("prevents repeated submission while connecting", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(disconnectedStatus);
    let resolveConnect: (value: GitHubStatus) => void = () => undefined;
    vi.mocked(githubApi.connectGitHub).mockImplementation(
      () =>
        new Promise<GitHubStatus>((resolve) => {
          resolveConnect = resolve;
        }),
    );
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);
    await screen.findByTestId("connection-status");

    await user.type(screen.getByPlaceholderText("github_pat_…"), "github_pat_secret");
    await user.click(screen.getByRole("button", { name: "Connect GitHub" }));
    expect(screen.getByRole("button", { name: /Connecting/i })).toBeDisabled();
    expect(githubApi.connectGitHub).toHaveBeenCalledTimes(1);

    resolveConnect(connectedStatus);
    expect(await screen.findByTestId("connection-list")).toBeInTheDocument();
  });

  it("shows connect API failures", async () => {
    const { ApiError } = await import("@/services/apiClient");
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(disconnectedStatus);
    vi.mocked(githubApi.connectGitHub).mockRejectedValue(
      new ApiError("GitHub token is invalid, expired, or revoked.", 401),
    );
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);
    await screen.findByTestId("connection-status");
    await user.type(screen.getByPlaceholderText("github_pat_…"), "bad-token");
    await user.click(screen.getByRole("button", { name: "Connect GitHub" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "GitHub token is invalid, expired, or revoked.",
    );
  });

  it("shows an organisation dropdown when multiple eligible organisations are returned", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(disconnectedStatus);
    vi.mocked(githubApi.connectGitHub)
      .mockResolvedValueOnce(selectionStatus)
      .mockResolvedValueOnce(connectedStatus);
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);
    await screen.findByTestId("connection-status");

    await user.type(screen.getByPlaceholderText("github_pat_…"), "github_pat_secret");
    await user.click(screen.getByRole("button", { name: "Connect GitHub" }));

    expect(await screen.findByTestId("organisation-select")).toBeInTheDocument();
    expect(screen.getByTestId("overview-health")).toHaveTextContent("Pending");
    expect(screen.getByRole("combobox")).toHaveDisplayValue(
      "Acme Organisation (acme-org) · organisation",
    );

    await user.selectOptions(screen.getByRole("combobox"), "beta-org");
    await user.click(screen.getByRole("button", { name: "Connect selected organisation" }));

    await waitFor(() => {
      expect(githubApi.connectGitHub).toHaveBeenLastCalledWith({
        personal_access_token: "github_pat_secret",
        organisation: "beta-org",
      });
    });

    expect(await screen.findByTestId("connection-list")).toBeInTheDocument();
  });

  it("supports single-PAT regression without connections array", async () => {
    const legacyStatus: GitHubStatus = {
      connected: true,
      connection_status: "connected",
      organisation: "acme-org",
      organisation_name: "Acme Organisation",
      account_login: "octocat",
      membership_verified: true,
      last_validated_at: "2026-11-08T12:00:00+00:00",
      message: "GitHub organisation is connected.",
      eligible_organisations: [],
    };
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(legacyStatus);

    render(<GitHubConnectionPage />);

    expect(await screen.findByTestId("connection-list")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Validate Connection" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Disconnect" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add GitHub Connection" })).toBeInTheDocument();
  });

  it("shows status load errors with retry", async () => {
    const { ApiError } = await import("@/services/apiClient");
    vi.mocked(githubApi.getGitHubStatus)
      .mockRejectedValueOnce(new ApiError("Status unavailable", 503))
      .mockResolvedValueOnce(disconnectedStatus);
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Status unavailable");
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("connection-empty")).toBeInTheDocument();
  });
});
