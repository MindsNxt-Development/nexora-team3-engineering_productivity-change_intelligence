import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { StateMessage } from "@/components/common/StateMessage";
import { ApiError } from "@/services/apiClient";
import { getGitHubStatus } from "@/services/githubIntegrationApi";
import { PullRequestsPanel } from "@/features/repositories/PullRequestsPanel";
import { listBranches, listCommits, listRepositories } from "@/services/repositoryApi";
import type {
  BranchSummary,
  CommitSummary,
  GitHubStatus,
  RepositorySummary,
} from "@/types/github";

type RepoDetailTab = "branches" | "pulls";

const PAGE_SIZE = 10;
const BRANCH_PAGE_SIZE = 30;
const COMMIT_PAGE_SIZE = 20;

function formatDate(value: string | null): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

function formatDateTime(value: string | null): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function visibilityLabel(repo: RepositorySummary): string {
  if (repo.visibility) {
    return repo.visibility.charAt(0).toUpperCase() + repo.visibility.slice(1);
  }
  return repo.private ? "Private" : "Public";
}

export function RepositoriesPage() {
  const [connection, setConnection] = useState<GitHubStatus | null>(null);
  const [connectionLoading, setConnectionLoading] = useState(true);
  const [connectionError, setConnectionError] = useState<string | null>(null);

  const [repositories, setRepositories] = useState<RepositorySummary[]>([]);
  const [page, setPage] = useState(1);
  const [hasNext, setHasNext] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [selectedRepo, setSelectedRepo] = useState<RepositorySummary | null>(null);
  const [detailTab, setDetailTab] = useState<RepoDetailTab>("branches");

  const [branches, setBranches] = useState<BranchSummary[]>([]);
  const [branchPage, setBranchPage] = useState(1);
  const [branchHasNext, setBranchHasNext] = useState(false);
  const [branchesLoading, setBranchesLoading] = useState(false);
  const [branchesError, setBranchesError] = useState<string | null>(null);
  const [selectedBranch, setSelectedBranch] = useState<string | null>(null);

  const [commits, setCommits] = useState<CommitSummary[]>([]);
  const [commitPage, setCommitPage] = useState(1);
  const [commitHasNext, setCommitHasNext] = useState(false);
  const [commitsLoading, setCommitsLoading] = useState(false);
  const [commitsError, setCommitsError] = useState<string | null>(null);

  const branchRequestId = useRef(0);
  const commitRequestId = useRef(0);

  const loadConnection = useCallback(async () => {
    setConnectionLoading(true);
    setConnectionError(null);
    try {
      const status = await getGitHubStatus();
      setConnection(status);
    } catch (err) {
      setConnection(null);
      setConnectionError(
        err instanceof ApiError ? err.message : "Unable to load GitHub connection status.",
      );
    } finally {
      setConnectionLoading(false);
    }
  }, []);

  const loadRepositories = useCallback(async (targetPage: number) => {
    setLoading(true);
    setError(null);
    try {
      const response = await listRepositories(targetPage, PAGE_SIZE);
      setRepositories(response.items);
      setPage(response.page);
      setHasNext(response.has_next);
    } catch (err) {
      setRepositories([]);
      setError(err instanceof ApiError ? err.message : "Unable to load repositories.");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadBranches = useCallback(
    async (repo: RepositorySummary, targetPage: number, append = false) => {
      const requestId = append ? branchRequestId.current : ++branchRequestId.current;
      setBranchesLoading(true);
      setBranchesError(null);
      try {
        const response = await listBranches(
          repo.owner_login,
          repo.name,
          targetPage,
          BRANCH_PAGE_SIZE,
        );
        if (requestId !== branchRequestId.current) {
          return;
        }
        setBranches((current) =>
          append ? [...current, ...response.items] : response.items,
        );
        setBranchPage(response.page);
        setBranchHasNext(response.has_next);
      } catch (err) {
        if (requestId !== branchRequestId.current) {
          return;
        }
        if (!append) {
          setBranches([]);
        }
        setBranchesError(err instanceof ApiError ? err.message : "Unable to load branches.");
      } finally {
        if (requestId === branchRequestId.current) {
          setBranchesLoading(false);
        }
      }
    },
    [],
  );

  const loadCommits = useCallback(
    async (
      repo: RepositorySummary,
      branch: string,
      targetPage: number,
      append = false,
    ) => {
      const requestId = append ? commitRequestId.current : ++commitRequestId.current;
      setCommitsLoading(true);
      setCommitsError(null);
      try {
        const response = await listCommits(
          repo.owner_login,
          repo.name,
          targetPage,
          COMMIT_PAGE_SIZE,
          branch,
        );
        if (requestId !== commitRequestId.current) {
          return;
        }
        setCommits((current) =>
          append ? [...current, ...response.items] : response.items,
        );
        setCommitPage(response.page);
        setCommitHasNext(response.has_next);
      } catch (err) {
        if (requestId !== commitRequestId.current) {
          return;
        }
        if (!append) {
          setCommits([]);
        }
        setCommitsError(err instanceof ApiError ? err.message : "Unable to load commits.");
      } finally {
        if (requestId === commitRequestId.current) {
          setCommitsLoading(false);
        }
      }
    },
    [],
  );

  useEffect(() => {
    void loadConnection();
  }, [loadConnection]);

  useEffect(() => {
    if (connection?.connected) {
      void loadRepositories(1);
    }
  }, [connection?.connected, loadRepositories]);

  async function handleSelectRepository(
    repo: RepositorySummary,
    tab: RepoDetailTab = "branches",
  ) {
    branchRequestId.current += 1;
    commitRequestId.current += 1;
    setSelectedRepo(repo);
    setDetailTab(tab);
    setSelectedBranch(null);
    setBranches([]);
    setCommits([]);
    setBranchesError(null);
    setCommitsError(null);
    setBranchHasNext(false);
    setCommitHasNext(false);
    setBranchesLoading(false);
    setCommitsLoading(false);
    if (tab === "branches") {
      await loadBranches(repo, 1);
    }
  }

  async function handleSelectBranch(branchName: string) {
    if (!selectedRepo) {
      return;
    }
    setSelectedBranch(branchName);
    setCommits([]);
    setCommitsError(null);
    setCommitHasNext(false);
    await loadCommits(selectedRepo, branchName, 1);
  }

  function handleBackToRepositories() {
    branchRequestId.current += 1;
    commitRequestId.current += 1;
    setSelectedRepo(null);
    setDetailTab("branches");
    setSelectedBranch(null);
    setBranches([]);
    setCommits([]);
    setBranchesError(null);
    setCommitsError(null);
    setBranchesLoading(false);
    setCommitsLoading(false);
  }

  async function handleDetailTabChange(tab: RepoDetailTab) {
    setDetailTab(tab);
    if (tab === "branches" && selectedRepo && branches.length === 0 && !branchesLoading) {
      await loadBranches(selectedRepo, 1);
    }
  }

  if (connectionLoading) {
    return <StateMessage title="Repositories" description="Checking GitHub connection…" />;
  }

  if (connectionError) {
    return (
      <section className="panel">
        <StateMessage title="Repositories" description={connectionError} tone="error" />
        <div className="actions" style={{ marginTop: "1rem" }}>
          <button type="button" className="button primary" onClick={() => void loadConnection()}>
            Retry
          </button>
        </div>
      </section>
    );
  }

  if (!connection?.connected) {
    return (
      <section className="panel">
        <h1>Repositories</h1>
        <p className="muted">
          Connect a GitHub organisation before discovering repositories.
        </p>
        <div className="actions" style={{ marginTop: "1rem" }}>
          <Link className="button primary" to="/">
            Go to connection
          </Link>
        </div>
      </section>
    );
  }

  if (selectedRepo) {
    return (
      <section className="panel repo-panel" data-testid="repository-detail">
        <div className="repo-header">
          <div>
            <button
              type="button"
              className="button ghost"
              onClick={handleBackToRepositories}
            >
              ← Back to repositories
            </button>
            <h1>{selectedRepo.name}</h1>
            <p className="muted">{selectedRepo.full_name}</p>
          </div>
          {selectedRepo.html_url ? (
            <a
              className="button ghost"
              href={selectedRepo.html_url}
              target="_blank"
              rel="noreferrer"
            >
              Open on GitHub
            </a>
          ) : null}
        </div>

        <div className="filter-row" role="tablist" aria-label="Repository sections">
          <button
            type="button"
            className={`button ghost ${detailTab === "branches" ? "active-filter" : ""}`}
            onClick={() => void handleDetailTabChange("branches")}
          >
            Branches & commits
          </button>
          <button
            type="button"
            className={`button ghost ${detailTab === "pulls" ? "active-filter" : ""}`}
            onClick={() => void handleDetailTabChange("pulls")}
          >
            Pull requests
          </button>
        </div>

        {detailTab === "pulls" ? (
          <PullRequestsPanel
            key={`${selectedRepo.owner_login}/${selectedRepo.name}`}
            repository={selectedRepo}
          />
        ) : null}

        {detailTab === "branches" ? (
        <div className="detail-grid">
          <section className="detail-panel" data-testid="branch-panel">
            <div className="detail-panel-header">
              <h2>Branches</h2>
              <button
                type="button"
                className="button ghost"
                disabled={branchesLoading}
                onClick={() => void loadBranches(selectedRepo, 1)}
              >
                {branchesLoading && branches.length === 0 ? "Loading…" : "Refresh"}
              </button>
            </div>

            {branchesLoading && branches.length === 0 ? (
              <p className="muted">Loading branches…</p>
            ) : null}

            {branchesError ? (
              <div className="repo-state">
                <p className="error-text" role="alert">
                  {branchesError}
                </p>
                <button
                  type="button"
                  className="button primary"
                  onClick={() => void loadBranches(selectedRepo, 1)}
                >
                  Retry
                </button>
              </div>
            ) : null}

            {!branchesLoading && !branchesError && branches.length === 0 ? (
              <p className="muted">No branches found for this repository.</p>
            ) : null}

            {branches.length > 0 ? (
              <ul className="branch-list" data-testid="branch-list">
                {branches.map((branch) => (
                  <li key={branch.name}>
                    <button
                      type="button"
                      className={`branch-item ${selectedBranch === branch.name ? "active" : ""}`}
                      onClick={() => void handleSelectBranch(branch.name)}
                    >
                      <span className="branch-name">{branch.name}</span>
                      <span className="status-row">
                        {branch.protected ? (
                          <span className="chip warn">Protected</span>
                        ) : null}
                        {branch.commit_sha ? (
                          <span className="muted mono">{branch.commit_sha.slice(0, 7)}</span>
                        ) : null}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}

            {branchHasNext ? (
              <button
                type="button"
                className="button ghost"
                disabled={branchesLoading}
                onClick={() => void loadBranches(selectedRepo, branchPage + 1, true)}
              >
                {branchesLoading ? "Loading…" : "Load more branches"}
              </button>
            ) : null}
          </section>

          <section className="detail-panel" data-testid="commit-panel">
            <div className="detail-panel-header">
              <h2>Commits{selectedBranch ? ` · ${selectedBranch}` : ""}</h2>
              {selectedBranch ? (
                <button
                  type="button"
                  className="button ghost"
                  disabled={commitsLoading}
                  onClick={() => void loadCommits(selectedRepo, selectedBranch, 1)}
                >
                  {commitsLoading && commits.length === 0 ? "Loading…" : "Refresh"}
                </button>
              ) : null}
            </div>

            {!selectedBranch ? (
              <p className="muted">Select a branch to view its commits.</p>
            ) : null}

            {selectedBranch && commitsLoading && commits.length === 0 ? (
              <p className="muted">Loading commits…</p>
            ) : null}

            {commitsError ? (
              <div className="repo-state">
                <p className="error-text" role="alert">
                  {commitsError}
                </p>
                <button
                  type="button"
                  className="button primary"
                  onClick={() =>
                    selectedBranch
                      ? void loadCommits(selectedRepo, selectedBranch, 1)
                      : undefined
                  }
                >
                  Retry
                </button>
              </div>
            ) : null}

            {selectedBranch && !commitsLoading && !commitsError && commits.length === 0 ? (
              <p className="muted">No commits found on this branch.</p>
            ) : null}

            {commits.length > 0 ? (
              <ul className="commit-list" data-testid="commit-list">
                {commits.map((commit) => (
                  <li key={commit.sha} className="commit-item">
                    <div className="commit-top">
                      <p className="commit-message">{commit.message}</p>
                      <span className="mono muted">{commit.short_sha}</span>
                    </div>
                    <div className="commit-meta">
                      {commit.author_avatar_url ? (
                        <img
                          className="commit-avatar"
                          src={commit.author_avatar_url}
                          alt=""
                          width={24}
                          height={24}
                        />
                      ) : null}
                      <span>
                        {commit.author_login || commit.author_name || "Unknown author"}
                      </span>
                      <span className="muted">{formatDateTime(commit.author_date)}</span>
                    </div>
                    {commit.html_url ? (
                      <a
                        className="repo-link"
                        href={commit.html_url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Open commit
                      </a>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : null}

            {selectedBranch && commitHasNext ? (
              <button
                type="button"
                className="button ghost"
                disabled={commitsLoading}
                onClick={() =>
                  void loadCommits(selectedRepo, selectedBranch, commitPage + 1, true)
                }
              >
                {commitsLoading ? "Loading…" : "Load more commits"}
              </button>
            ) : null}
          </section>
        </div>
        ) : null}
      </section>
    );
  }

  return (
    <section className="panel repo-panel">
      <div className="repo-header">
        <div>
          <h1>Repositories</h1>
          <p className="muted">
            Live repositories for{" "}
            <strong>{connection.organisation_name || connection.organisation}</strong>,
            fetched directly from GitHub through Nexora.
          </p>
        </div>
        <button
          type="button"
          className="button ghost"
          onClick={() => void loadRepositories(page)}
          disabled={loading}
        >
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {loading && repositories.length === 0 ? (
        <StateMessage title="Loading repositories" description="Fetching organisation repositories from GitHub…" />
      ) : null}

      {error ? (
        <div className="repo-state">
          <p className="error-text" role="alert">
            {error}
          </p>
          <button
            type="button"
            className="button primary"
            onClick={() => void loadRepositories(page)}
          >
            Retry
          </button>
        </div>
      ) : null}

      {!loading && !error && repositories.length === 0 ? (
        <StateMessage
          title="No repositories found"
          description="This organisation has no repositories accessible with the current token, or the list is empty."
        />
      ) : null}

      {repositories.length > 0 ? (
        <ul className="repo-list" data-testid="repository-list">
          {repositories.map((repo) => (
            <li key={repo.id} className="repo-card">
              <div className="repo-card-top">
                <div>
                  <h2 className="repo-name">{repo.name}</h2>
                  <p className="muted repo-full-name">{repo.full_name}</p>
                </div>
                <div className="status-row">
                  <span className={`chip ${repo.private ? "warn" : ""}`}>
                    {visibilityLabel(repo)}
                  </span>
                  {repo.archived ? <span className="chip warn">Archived</span> : null}
                  {repo.fork ? <span className="chip">Fork</span> : null}
                </div>
              </div>

              <p className="repo-description">
                {repo.description?.trim() || "No description provided."}
              </p>

              <dl className="repo-meta">
                <div>
                  <dt>Language</dt>
                  <dd>{repo.language || "—"}</dd>
                </div>
                <div>
                  <dt>Default branch</dt>
                  <dd>{repo.default_branch || "—"}</dd>
                </div>
                <div>
                  <dt>Updated</dt>
                  <dd>{formatDate(repo.updated_at)}</dd>
                </div>
              </dl>

              <div className="actions">
                <button
                  type="button"
                  className="button primary"
                  onClick={() => void handleSelectRepository(repo, "branches")}
                >
                  View branches
                </button>
                <button
                  type="button"
                  className="button ghost"
                  onClick={() => void handleSelectRepository(repo, "pulls")}
                >
                  View pull requests
                </button>
                {repo.html_url ? (
                  <a
                    className="repo-link"
                    href={repo.html_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Open on GitHub
                  </a>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      ) : null}

      {(page > 1 || hasNext) && !error ? (
        <div className="pagination" data-testid="pagination">
          <button
            type="button"
            className="button ghost"
            disabled={loading || page <= 1}
            onClick={() => void loadRepositories(page - 1)}
          >
            Previous
          </button>
          <span className="muted">Page {page}</span>
          <button
            type="button"
            className="button ghost"
            disabled={loading || !hasNext}
            onClick={() => void loadRepositories(page + 1)}
          >
            Next
          </button>
        </div>
      ) : null}
    </section>
  );
}
