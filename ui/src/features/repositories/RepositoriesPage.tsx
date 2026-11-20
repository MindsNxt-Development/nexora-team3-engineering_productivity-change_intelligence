import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import {
  ListSkeleton,
  LoadingButtonContent,
  RefreshIndicator,
  RepositoriesPageSkeleton,
} from "@/components/common/Loading";
import { StateMessage } from "@/components/common/StateMessage";
import { ApiError } from "@/services/apiClient";
import { getGitHubStatus } from "@/services/githubIntegrationApi";
import { PullRequestsPanel } from "@/features/repositories/PullRequestsPanel";
import {
  getRepositoryCatalogue,
  listBranches,
  listCommits,
  refreshRepositoryCatalogue,
} from "@/services/repositoryApi";
import type {
  BranchSummary,
  CatalogueRepository,
  CommitSummary,
  GitHubStatus,
  UnifiedRepositoryCatalogue,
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

function visibilityLabel(repo: CatalogueRepository): string {
  if (repo.visibility) {
    return repo.visibility.charAt(0).toUpperCase() + repo.visibility.slice(1);
  }
  return repo.private ? "Private" : "Public";
}

function repoMatchesOrganisation(repo: CatalogueRepository, organisation: string): boolean {
  if (organisation === "all") {
    return true;
  }
  const orgs = repo.organisations.length ? repo.organisations : [repo.owner_login];
  return orgs.includes(organisation) || repo.owner_login === organisation;
}

export function RepositoriesPage() {
  const [connection, setConnection] = useState<GitHubStatus | null>(null);
  const [connectionLoading, setConnectionLoading] = useState(true);
  const [connectionError, setConnectionError] = useState<string | null>(null);

  const [catalogue, setCatalogue] = useState<UnifiedRepositoryCatalogue | null>(null);
  const [organisationFilter, setOrganisationFilter] = useState("all");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [selectedRepo, setSelectedRepo] = useState<CatalogueRepository | null>(null);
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

  const loadCatalogue = useCallback(async (mode: "load" | "refresh" = "load") => {
    if (mode === "refresh") {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError(null);
    try {
      const response =
        mode === "refresh"
          ? await refreshRepositoryCatalogue()
          : await getRepositoryCatalogue();
      setCatalogue(response);
    } catch (err) {
      if (mode === "load") {
        setCatalogue(null);
      }
      setError(
        err instanceof ApiError
          ? err.message
          : "Unable to load the unified repository catalogue.",
      );
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  const organisations = useMemo(() => {
    const values = new Set<string>();
    for (const repo of catalogue?.repositories ?? []) {
      for (const org of repo.organisations) {
        if (org) {
          values.add(org);
        }
      }
      if (repo.owner_login) {
        values.add(repo.owner_login);
      }
    }
    return Array.from(values).sort((a, b) => a.localeCompare(b));
  }, [catalogue]);

  const filteredRepositories = useMemo(() => {
    const repos = catalogue?.repositories ?? [];
    return repos.filter((repo) => repoMatchesOrganisation(repo, organisationFilter));
  }, [catalogue, organisationFilter]);

  const totalPages = Math.max(1, Math.ceil(filteredRepositories.length / PAGE_SIZE) || 1);
  const currentPage = Math.min(page, totalPages);
  const pageRepositories = useMemo(() => {
    const start = (currentPage - 1) * PAGE_SIZE;
    return filteredRepositories.slice(start, start + PAGE_SIZE);
  }, [filteredRepositories, currentPage]);
  const hasNext = currentPage * PAGE_SIZE < filteredRepositories.length;
  const hasPrevious = currentPage > 1;

  const loadBranches = useCallback(
    async (repo: CatalogueRepository, targetPage: number, append = false) => {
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
      repo: CatalogueRepository,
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
      void loadCatalogue("load");
    }
  }, [connection?.connected, loadCatalogue]);

  async function handleSelectRepository(
    repo: CatalogueRepository,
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
    return <RepositoriesPageSkeleton />;
  }

  if (connectionError) {
    return (
      <section className="panel">
        <StateMessage title="Code Repositories" description={connectionError} tone="error" />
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
        <h1>Code Repositories</h1>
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
            <p className="muted" data-testid="selected-repo-owner">
              Owner / organisation: <strong>{selectedRepo.owner_login}</strong>
            </p>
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
              <div className="nx-skeleton-row">
                <RefreshIndicator
                  active={Boolean(branchesLoading && branches.length > 0)}
                  testId="branches-refresh-indicator"
                />
                <button
                  type="button"
                  className="button ghost"
                  disabled={branchesLoading}
                  onClick={() => void loadBranches(selectedRepo, 1)}
                >
                  <LoadingButtonContent
                    loading={branchesLoading && branches.length === 0}
                    loadingLabel="Loading"
                  >
                    Refresh
                  </LoadingButtonContent>
                </button>
              </div>
            </div>

            {branchesLoading && branches.length === 0 ? (
              <ListSkeleton rows={6} testId="branches-loading" />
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
                <LoadingButtonContent loading={branchesLoading} loadingLabel="Loading">
                  Load more branches
                </LoadingButtonContent>
              </button>
            ) : null}
          </section>

          <section className="detail-panel" data-testid="commit-panel">
            <div className="detail-panel-header">
              <h2>Commits{selectedBranch ? ` · ${selectedBranch}` : ""}</h2>
              {selectedBranch ? (
                <div className="nx-skeleton-row">
                  <RefreshIndicator
                    active={Boolean(commitsLoading && commits.length > 0)}
                    testId="commits-refresh-indicator"
                  />
                  <button
                    type="button"
                    className="button ghost"
                    disabled={commitsLoading}
                    onClick={() => void loadCommits(selectedRepo, selectedBranch, 1)}
                  >
                    <LoadingButtonContent
                      loading={commitsLoading && commits.length === 0}
                      loadingLabel="Loading"
                    >
                      Refresh
                    </LoadingButtonContent>
                  </button>
                </div>
              ) : null}
            </div>

            {!selectedBranch ? (
              <p className="muted">Select a branch to view its commits.</p>
            ) : null}

            {selectedBranch && commitsLoading && commits.length === 0 ? (
              <ListSkeleton rows={5} testId="commits-loading" />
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
                <LoadingButtonContent loading={commitsLoading} loadingLabel="Loading">
                  Load more commits
                </LoadingButtonContent>
              </button>
            ) : null}
          </section>
        </div>
        ) : null}
      </section>
    );
  }

  const catalogueBusy = loading || refreshing;
  const emptyCatalogue = !loading && !error && (catalogue?.total_repositories ?? 0) === 0;
  const emptyFilter =
    !loading &&
    !error &&
    (catalogue?.total_repositories ?? 0) > 0 &&
    filteredRepositories.length === 0;

  return (
    <section className="panel repo-panel">
      <div className="repo-header">
        <div>
          <h1>Code Repositories</h1>
          <p className="muted">
            Unified repository catalogue across all connected GitHub tokens. Duplicates are
            shown once.
          </p>
        </div>
        <div className="nx-skeleton-row">
          <RefreshIndicator active={Boolean(catalogueBusy && catalogue)} />
          <button
            type="button"
            className="button ghost"
            onClick={() => void loadCatalogue("refresh")}
            disabled={catalogueBusy}
          >
            <LoadingButtonContent
              loading={refreshing}
              loadingLabel="Refreshing"
            >
              Refresh
            </LoadingButtonContent>
          </button>
        </div>
      </div>

      <div className="catalogue-filters" data-testid="repositories-filters">
        <label className="field">
          <span>Organisation</span>
          <select
            value={organisationFilter}
            onChange={(event) => {
              setOrganisationFilter(event.target.value);
              setPage(1);
            }}
            disabled={loading && !catalogue}
            data-testid="repositories-org-filter"
          >
            <option value="all">All organisations</option>
            {organisations.map((org) => (
              <option key={org} value={org}>
                {org}
              </option>
            ))}
          </select>
        </label>
      </div>

      {loading && !catalogue ? (
        <ListSkeleton rows={6} testId="repositories-loading" />
      ) : null}

      {error ? (
        <div className="repo-state">
          <p className="error-text" role="alert">
            {error}
          </p>
          <button
            type="button"
            className="button primary"
            onClick={() => void loadCatalogue(catalogue ? "refresh" : "load")}
          >
            Retry
          </button>
        </div>
      ) : null}

      {emptyCatalogue ? (
        <StateMessage
          title="No repositories found"
          description="No repositories were discovered across the connected GitHub tokens."
        />
      ) : null}

      {emptyFilter ? (
        <StateMessage
          title="No repositories match"
          description="No repositories match the selected organisation filter."
        />
      ) : null}

      {pageRepositories.length > 0 ? (
        <ul className="repo-list" data-testid="repository-list">
          {pageRepositories.map((repo) => (
            <li key={repo.full_name} className="repo-card" data-testid={`repo-card-${repo.full_name}`}>
              <div className="repo-card-top">
                <div>
                  <h2 className="repo-name">{repo.name}</h2>
                  <p className="muted repo-full-name">{repo.full_name}</p>
                  <p className="muted" data-testid={`repo-owner-${repo.full_name}`}>
                    Owner / organisation: <strong>{repo.owner_login}</strong>
                    {repo.organisations.length > 1
                      ? ` · also ${repo.organisations.filter((org) => org !== repo.owner_login).join(", ")}`
                      : ""}
                  </p>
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

      {catalogue && !error ? (
        <p className="muted catalogue-footer" data-testid="repositories-summary">
          Showing {pageRepositories.length} of {filteredRepositories.length} filtered
          {organisationFilter === "all" ? "" : ` · ${organisationFilter}`}
          {" · "}
          {catalogue.total_repositories} unique in catalogue
          {catalogue.discovery_complete ? "" : " · discovery incomplete"}
          {catalogue.truncated ? " · truncated" : ""}.
        </p>
      ) : null}

      {(hasPrevious || hasNext) && !error ? (
        <div className="pagination" data-testid="pagination">
          <button
            type="button"
            className="button ghost"
            disabled={catalogueBusy || !hasPrevious}
            onClick={() => setPage((current) => Math.max(1, current - 1))}
          >
            Previous
          </button>
          <span className="muted">Page {currentPage}</span>
          <button
            type="button"
            className="button ghost"
            disabled={catalogueBusy || !hasNext}
            onClick={() => setPage((current) => current + 1)}
          >
            Next
          </button>
        </div>
      ) : null}
    </section>
  );
}
