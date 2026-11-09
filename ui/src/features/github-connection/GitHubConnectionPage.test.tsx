import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GitHubConnectionPage } from "@/features/github-connection/GitHubConnectionPage";
import * as githubApi from "@/services/githubIntegrationApi";
import type { GitHubStatus } from "@/types/github";

vi.mock("@/services/githubIntegrationApi");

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
};

const selectionStatus: GitHubStatus = {
  connected: false,
  connection_status: "selection_required",
  organisation: null,
  organisation_name: null,
  account_login: "octocat",
  membership_verified: false,
  last_validated_at: null,
  message: "Multiple eligible organisations detected (2). Select one organisation to complete the connection.",
  eligible_organisations: [
    { login: "acme-org", name: "Acme Organisation", role: "member" },
    { login: "beta-org", name: "Beta Organisation", role: "admin" },
  ],
};

describe("GitHubConnectionPage", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("requires only a PAT", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(disconnectedStatus);
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);

    expect(await screen.findByTestId("connection-status")).toHaveTextContent("Not connected");
    expect(screen.queryByPlaceholderText("e.g. octo-org")).not.toBeInTheDocument();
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

  it("connects with PAT only, clears the token, and shows detected organisation", async () => {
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

    expect(await screen.findByTestId("connection-status")).toHaveTextContent("Connected");
    expect(screen.getByTestId("connection-status")).toHaveTextContent("acme-org");
    expect(screen.getByTestId("connection-status")).toHaveTextContent("Acme Organisation");
    expect(screen.queryByPlaceholderText("github_pat_…")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("GitHub organisation is connected.");
  });

  it("shows a connect failure message", async () => {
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

  it("shows loading state while connecting", async () => {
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

    expect(screen.getByRole("button", { name: "Validating with GitHub…" })).toBeDisabled();
    resolveConnect(connectedStatus);
    expect(await screen.findByTestId("connection-status")).toHaveTextContent("Connected");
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
    expect(screen.getByTestId("connection-status")).toHaveTextContent("Selection required");
    expect(screen.getByRole("combobox")).toHaveDisplayValue("Acme Organisation (acme-org)");

    await user.selectOptions(screen.getByRole("combobox"), "beta-org");
    await user.click(
      screen.getByRole("button", { name: "Connect selected organisation" }),
    );

    await waitFor(() => {
      expect(githubApi.connectGitHub).toHaveBeenLastCalledWith({
        personal_access_token: "github_pat_secret",
        organisation: "beta-org",
      });
    });

    expect(await screen.findByTestId("connection-status")).toHaveTextContent("Connected");
  });

  it("disconnects an existing connection", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(githubApi.disconnectGitHub).mockResolvedValue(disconnectedStatus);
    const user = userEvent.setup();

    render(<GitHubConnectionPage />);
    expect(await screen.findByTestId("connection-status")).toHaveTextContent("Connected");

    await user.click(screen.getByRole("button", { name: "Disconnect GitHub" }));
    await waitFor(() => {
      expect(githubApi.disconnectGitHub).toHaveBeenCalled();
    });
    expect(await screen.findByTestId("connection-status")).toHaveTextContent("Not connected");
  });
});
