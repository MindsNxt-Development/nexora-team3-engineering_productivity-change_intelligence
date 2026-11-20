import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RepositoriesPage } from "@/features/repositories/RepositoriesPage";
import * as githubApi from "@/services/githubIntegrationApi";
import * as repositoryApi from "@/services/repositoryApi";
import type {
  BranchSummary,
  CatalogueRepository,
  ChangedFileSummary,
  CommitSummary,
  GitHubStatus,
  PullRequestDetail,
  PullRequestSummary,
  ReviewSummary,
  UnifiedRepositoryCatalogue,
} from "@/types/github";

vi.mock("@/services/githubIntegrationApi");
vi.mock("@/services/repositoryApi");

const connectedStatus: GitHubStatus = {
  connected: true,
  connection_status: "connected",
  organisation: "acme-org",
  organisation_name: "Acme Organisation",
  account_login: "octocat",
  membership_verified: true,
  last_validated_at: "2026-11-08T12:00:00+00:00",
  message: "GitHub organisation is connected.",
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
};

function catalogueRepo(
  name: string,
  id: number,
  overrides: Partial<CatalogueRepository> = {},
): CatalogueRepository {
  const owner = overrides.owner_login ?? "acme-org";
  return {
    id,
    name,
    full_name: overrides.full_name ?? `${owner}/${name}`,
    owner_login: owner,
    description: `${name} description`,
    html_url: `https://github.com/${owner}/${name}`,
    private: name === "secret",
    visibility: name === "secret" ? "private" : "public",
    default_branch: "main",
    language: "TypeScript",
    created_at: "2024-01-01T00:00:00Z",
    updated_at: "2024-06-01T00:00:00Z",
    pushed_at: "2024-06-02T00:00:00Z",
    archived: name === "legacy",
    disabled: false,
    fork: false,
    stargazers_count: 2,
    forks_count: 1,
    accessible_via: ["conn-a"],
    organisations: [owner],
    ...overrides,
  };
}

function catalogueResponse(
  repositories: CatalogueRepository[],
  overrides: Partial<UnifiedRepositoryCatalogue> = {},
): UnifiedRepositoryCatalogue {
  return {
    repositories,
    total_repositories: repositories.length,
    connection_results: [],
    discovery_complete: true,
    truncated: false,
    warnings: [],
    message: `Unified catalogue contains ${repositories.length} unique repositories.`,
    ...overrides,
  };
}

function renderPage() {
  return render(
    <MemoryRouter>
      <RepositoriesPage />
    </MemoryRouter>,
  );
}

describe("RepositoriesPage", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("shows a connect prompt when GitHub is not connected", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(disconnectedStatus);
    renderPage();
    expect(await screen.findByText(/Connect a GitHub organisation/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to connection" })).toBeInTheDocument();
  });

  it("loads the unified catalogue across organisations by default", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([
        catalogueRepo("alpha", 1),
        catalogueRepo("secret", 2),
        catalogueRepo("legacy", 3),
        catalogueRepo("shared", 4, {
          owner_login: "beta-org",
          organisations: ["beta-org", "acme-org"],
        }),
      ]),
    );

    renderPage();

    expect(await screen.findByTestId("repository-list")).toBeInTheDocument();
    expect(screen.getByText("alpha")).toBeInTheDocument();
    expect(screen.getByText("alpha description")).toBeInTheDocument();
    expect(screen.getByText("Private")).toBeInTheDocument();
    expect(screen.getByText("Archived")).toBeInTheDocument();
    expect(screen.getByText("shared")).toBeInTheDocument();
    expect(screen.getByTestId("repo-owner-acme-org/alpha")).toHaveTextContent(
      "Owner / organisation: acme-org",
    );
    expect(screen.getByTestId("repo-owner-beta-org/shared")).toHaveTextContent("beta-org");
    expect(screen.getByTestId("repositories-org-filter")).toHaveValue("all");
    expect(screen.getByText(/Unified repository catalogue/i)).toBeInTheDocument();
    expect(repositoryApi.getRepositoryCatalogue).toHaveBeenCalled();
    expect(repositoryApi.listRepositories).not.toHaveBeenCalled();
  });

  it("filters the unified catalogue by organisation", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([
        catalogueRepo("alpha", 1),
        catalogueRepo("beta", 2, {
          owner_login: "beta-org",
          organisations: ["beta-org"],
        }),
      ]),
    );
    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByText("alpha")).toBeInTheDocument();
    expect(screen.getByText("beta")).toBeInTheDocument();

    await user.selectOptions(screen.getByTestId("repositories-org-filter"), "beta-org");
    expect(screen.queryByText("alpha")).not.toBeInTheDocument();
    expect(screen.getByText("beta")).toBeInTheDocument();
    expect(screen.getByTestId("repositories-summary")).toHaveTextContent("beta-org");
  });

  it("shows an empty state", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(catalogueResponse([]));

    renderPage();

    expect(await screen.findByText("No repositories found")).toBeInTheDocument();
  });

  it("shows an error state and retries", async () => {
    const { ApiError } = await import("@/services/apiClient");
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue)
      .mockRejectedValueOnce(
        new ApiError("GitHub API rate limit exceeded. Try again later.", 429),
      )
      .mockResolvedValueOnce(catalogueResponse([catalogueRepo("alpha", 1)]));

    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByRole("alert")).toHaveTextContent("rate limit");
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("alpha")).toBeInTheDocument();
    expect(repositoryApi.getRepositoryCatalogue).toHaveBeenCalledTimes(2);
  });

  it("refreshes the catalogue on demand", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([catalogueRepo("alpha", 1)]),
    );
    vi.mocked(repositoryApi.refreshRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([catalogueRepo("alpha", 1), catalogueRepo("beta", 2)]),
    );
    const user = userEvent.setup();

    renderPage();
    expect(await screen.findByText("alpha")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => {
      expect(repositoryApi.refreshRepositoryCatalogue).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByText("beta")).toBeInTheDocument();
  });

  it("supports client-side pagination next and previous", async () => {
    const repos = Array.from({ length: 12 }, (_, index) =>
      catalogueRepo(`repo-${index + 1}`, index + 1),
    );
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse(repos),
    );

    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByText("repo-1")).toBeInTheDocument();
    expect(screen.getByTestId("pagination")).toBeInTheDocument();
    expect(screen.queryByText("repo-11")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("repo-11")).toBeInTheDocument();
    expect(screen.queryByText("repo-1")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Previous" }));
    expect(await screen.findByText("repo-1")).toBeInTheDocument();
  });

  it("loads branches for a selected repository and commits for a selected branch", async () => {
    const branches: BranchSummary[] = [
      {
        name: "main",
        protected: true,
        commit_sha: "aaaaaaaa",
        commit_url: "https://api.github.com/repos/acme-org/alpha/commits/aaaaaaaa",
      },
      {
        name: "feature",
        protected: false,
        commit_sha: "bbbbbbbb",
        commit_url: "https://api.github.com/repos/acme-org/alpha/commits/bbbbbbbb",
      },
    ];
    const commits: CommitSummary[] = [
      {
        sha: "deadbeefcafebabe0123456789abcdef01234567",
        short_sha: "deadbee",
        message: "Initial commit",
        author_name: "Octo Cat",
        author_email: "octocat@example.com",
        author_date: "2024-06-01T12:00:00Z",
        html_url: "https://github.com/acme-org/alpha/commit/deadbeef",
        author_login: "octocat",
        author_avatar_url: "https://avatars.githubusercontent.com/u/1",
      },
    ];

    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([catalogueRepo("alpha", 1)]),
    );
    vi.mocked(repositoryApi.listBranches).mockResolvedValue({
      items: branches,
      page: 1,
      per_page: 30,
      has_next: false,
    });
    vi.mocked(repositoryApi.listCommits).mockResolvedValue({
      items: commits,
      page: 1,
      per_page: 20,
      has_next: true,
    });

    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByText("alpha")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "View branches" }));

    expect(await screen.findByTestId("branch-list")).toBeInTheDocument();
    expect(screen.getByText("Protected")).toBeInTheDocument();
    expect(screen.getByText("Select a branch to view its commits.")).toBeInTheDocument();
    expect(screen.getByTestId("selected-repo-owner")).toHaveTextContent("acme-org");

    await user.click(screen.getByRole("button", { name: /main/i }));
    expect(await screen.findByTestId("commit-list")).toBeInTheDocument();
    expect(screen.getByText("Initial commit")).toBeInTheDocument();
    expect(screen.getByText("deadbee")).toBeInTheDocument();
    expect(screen.getByText("octocat")).toBeInTheDocument();
    expect(repositoryApi.listCommits).toHaveBeenCalledWith("acme-org", "alpha", 1, 20, "main");
  });

  it("shows branch empty state and commit error with retry", async () => {
    const { ApiError } = await import("@/services/apiClient");
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([catalogueRepo("alpha", 1)]),
    );
    vi.mocked(repositoryApi.listBranches).mockResolvedValue({
      items: [
        {
          name: "main",
          protected: false,
          commit_sha: "aaaaaaaa",
          commit_url: null,
        },
      ],
      page: 1,
      per_page: 30,
      has_next: false,
    });
    vi.mocked(repositoryApi.listCommits)
      .mockRejectedValueOnce(new ApiError("Invalid repository, branch, or commit reference.", 404))
      .mockResolvedValueOnce({
        items: [
          {
            sha: "1111111111111111111111111111111111111111",
            short_sha: "1111111",
            message: "Recovered commit",
            author_name: null,
            author_email: null,
            author_date: null,
            html_url: null,
            author_login: null,
            author_avatar_url: null,
          },
        ],
        page: 1,
        per_page: 20,
        has_next: false,
      });

    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "View branches" }));
    await user.click(await screen.findByRole("button", { name: /main/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid repository");
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Recovered commit")).toBeInTheDocument();
  });

  it("loads more commits and navigates back to repositories", async () => {
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([catalogueRepo("alpha", 1)]),
    );
    vi.mocked(repositoryApi.listBranches).mockResolvedValue({
      items: [
        {
          name: "main",
          protected: false,
          commit_sha: "aaaaaaaa",
          commit_url: null,
        },
      ],
      page: 1,
      per_page: 30,
      has_next: false,
    });
    vi.mocked(repositoryApi.listCommits)
      .mockResolvedValueOnce({
        items: [
          {
            sha: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            short_sha: "aaaaaaa",
            message: "Commit one",
            author_name: "A",
            author_email: null,
            author_date: "2024-01-01T00:00:00Z",
            html_url: null,
            author_login: null,
            author_avatar_url: null,
          },
        ],
        page: 1,
        per_page: 20,
        has_next: true,
      })
      .mockResolvedValueOnce({
        items: [
          {
            sha: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            short_sha: "bbbbbbb",
            message: "Commit two",
            author_name: "B",
            author_email: null,
            author_date: "2024-01-02T00:00:00Z",
            html_url: null,
            author_login: null,
            author_avatar_url: null,
          },
        ],
        page: 2,
        per_page: 20,
        has_next: false,
      });

    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "View branches" }));
    await user.click(await screen.findByRole("button", { name: /main/i }));

    expect(await screen.findByText("Commit one")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Load more commits" }));
    expect(await screen.findByText("Commit two")).toBeInTheDocument();
    expect(repositoryApi.listCommits).toHaveBeenLastCalledWith("acme-org", "alpha", 2, 20, "main");

    await user.click(screen.getByRole("button", { name: /Back to repositories/i }));
    expect(await screen.findByTestId("repository-list")).toBeInTheDocument();
  });

  it("loads pull requests, filters by state, and shows detail, files and reviews", async () => {
    const openPr: PullRequestSummary = {
      number: 7,
      title: "Track pull requests",
      body: "Adds PR tracking.",
      state: "open",
      draft: false,
      user_login: "octocat",
      user_avatar_url: "https://avatars.githubusercontent.com/u/1",
      created_at: "2024-06-01T12:00:00Z",
      updated_at: "2024-06-02T12:00:00Z",
      closed_at: null,
      merged_at: null,
      html_url: "https://github.com/acme-org/alpha/pull/7",
      base_ref: "main",
      head_ref: "feature/pr",
      head_sha: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      base_sha: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    };
    const closedPr: PullRequestSummary = {
      ...openPr,
      number: 8,
      title: "Closed pull request",
      state: "closed",
      draft: false,
      closed_at: "2024-06-03T12:00:00Z",
      merged_at: "2024-06-03T13:00:00Z",
    };
    const detail: PullRequestDetail = {
      ...openPr,
      merged: false,
      mergeable: true,
      comments: 1,
      review_comments: 0,
      commits: 2,
      additions: 5,
      deletions: 1,
      changed_files: 2,
    };
    const files: ChangedFileSummary[] = [
      {
        filename: "api/app/main.py",
        status: "modified",
        additions: 2,
        deletions: 1,
        changes: 3,
        previous_filename: null,
        patch: "@@ -1 +1 @@\n-old\n+new\n",
        blob_url: null,
        raw_url: null,
        contents_url: null,
      },
      {
        filename: "assets/logo.png",
        status: "added",
        additions: 0,
        deletions: 0,
        changes: 0,
        previous_filename: null,
        patch: null,
        blob_url: null,
        raw_url: null,
        contents_url: null,
      },
    ];
    const reviews: ReviewSummary[] = [
      {
        id: 99,
        user_login: "reviewer",
        user_avatar_url: null,
        state: "APPROVED",
        body: "Looks good.",
        submitted_at: "2024-06-02T15:00:00Z",
        commit_id: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        html_url: "https://github.com/acme-org/alpha/pull/7#pullrequestreview-99",
      },
    ];

    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([catalogueRepo("alpha", 1)]),
    );
    vi.mocked(repositoryApi.listPullRequests).mockImplementation(
      async (_owner, _repo, _page, _perPage, state = "open") => {
        if (state === "closed") {
          return { items: [closedPr], page: 1, per_page: 10, has_next: false };
        }
        return { items: [openPr], page: 1, per_page: 10, has_next: false };
      },
    );
    vi.mocked(repositoryApi.getPullRequest).mockResolvedValue(detail);
    vi.mocked(repositoryApi.listPullRequestFiles).mockResolvedValue({
      items: files,
      page: 1,
      per_page: 30,
      has_next: false,
    });
    vi.mocked(repositoryApi.listReviews).mockResolvedValue({
      items: reviews,
      page: 1,
      per_page: 20,
      has_next: false,
    });

    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByText("alpha")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "View pull requests" }));

    expect(await screen.findByTestId("pull-requests-panel")).toBeInTheDocument();
    expect(await screen.findByTestId("pull-request-list")).toBeInTheDocument();
    expect(screen.getByText(/#7 Track pull requests/)).toBeInTheDocument();
    expect(repositoryApi.listPullRequests).toHaveBeenCalledWith(
      "acme-org",
      "alpha",
      1,
      10,
      "open",
    );

    await user.click(screen.getByRole("button", { name: "Closed" }));
    expect(await screen.findByText(/#8 Closed pull request/)).toBeInTheDocument();
    expect(repositoryApi.listPullRequests).toHaveBeenLastCalledWith(
      "acme-org",
      "alpha",
      1,
      10,
      "closed",
    );

    await user.click(screen.getByRole("button", { name: "Open" }));
    expect(await screen.findByText(/#7 Track pull requests/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /#7 Track pull requests/ }));

    expect(await screen.findByTestId("pull-request-detail-content")).toBeInTheDocument();
    expect(screen.getByText("Adds PR tracking.")).toBeInTheDocument();
    expect(screen.getByText("octocat")).toBeInTheDocument();
    expect(screen.getByTestId("changed-file-list")).toBeInTheDocument();
    expect(screen.getByText("api/app/main.py")).toBeInTheDocument();
    expect(screen.getByText("No patch available for this file.")).toBeInTheDocument();
    expect(screen.getByTestId("review-list")).toBeInTheDocument();
    expect(screen.getByText("Looks good.")).toBeInTheDocument();
    expect(screen.getByText("APPROVED")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Show patch" }));
    expect(screen.getByTestId("patch-preview")).toHaveTextContent("+new");
  });

  it("shows pull request empty, error and load-more states without breaking branch flow", async () => {
    const { ApiError } = await import("@/services/apiClient");
    vi.mocked(githubApi.getGitHubStatus).mockResolvedValue(connectedStatus);
    vi.mocked(repositoryApi.getRepositoryCatalogue).mockResolvedValue(
      catalogueResponse([catalogueRepo("alpha", 1)]),
    );
    vi.mocked(repositoryApi.listPullRequests)
      .mockResolvedValueOnce({ items: [], page: 1, per_page: 10, has_next: false })
      .mockRejectedValueOnce(new ApiError("GitHub API rate limit exceeded.", 429))
      .mockResolvedValueOnce({
        items: [
          {
            number: 1,
            title: "First",
            body: null,
            state: "open",
            draft: true,
            user_login: null,
            user_avatar_url: null,
            created_at: null,
            updated_at: null,
            closed_at: null,
            merged_at: null,
            html_url: null,
            base_ref: "main",
            head_ref: "draft",
            head_sha: null,
            base_sha: null,
          },
        ],
        page: 1,
        per_page: 10,
        has_next: true,
      })
      .mockResolvedValueOnce({
        items: [
          {
            number: 2,
            title: "Second",
            body: null,
            state: "open",
            draft: false,
            user_login: "octocat",
            user_avatar_url: null,
            created_at: null,
            updated_at: null,
            closed_at: null,
            merged_at: null,
            html_url: null,
            base_ref: "main",
            head_ref: "next",
            head_sha: null,
            base_sha: null,
          },
        ],
        page: 2,
        per_page: 10,
        has_next: false,
      });
    vi.mocked(repositoryApi.listBranches).mockResolvedValue({
      items: [
        {
          name: "main",
          protected: false,
          commit_sha: "aaaaaaaa",
          commit_url: null,
        },
      ],
      page: 1,
      per_page: 30,
      has_next: false,
    });

    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "View pull requests" }));

    expect(
      await screen.findByText("No pull requests found for this filter."),
    ).toBeInTheDocument();

    const prPanel = screen.getByTestId("pull-requests-panel");
    await user.click(within(prPanel).getByRole("button", { name: "Refresh" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("rate limit");
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText(/#1 First/)).toBeInTheDocument();
    expect(screen.getByText("Draft")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Load more pull requests" }));
    expect(await screen.findByText(/#2 Second/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Branches & commits" }));
    expect(await screen.findByTestId("branch-list")).toBeInTheDocument();
    expect(screen.getByText("main")).toBeInTheDocument();
  });
});
