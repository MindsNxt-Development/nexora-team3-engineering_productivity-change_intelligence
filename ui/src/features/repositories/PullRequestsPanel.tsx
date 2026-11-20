import { useCallback, useEffect, useRef, useState } from "react";

import {
  ListSkeleton,
  LoadingButtonContent,
  RefreshIndicator,
  Skeleton,
} from "@/components/common/Loading";
import { ApiError } from "@/services/apiClient";
import {
  getPullRequest,
  listPullRequestFiles,
  listPullRequests,
  listReviews,
} from "@/services/repositoryApi";
import type {
  ChangedFileSummary,
  PullRequestDetail,
  PullRequestSummary,
  RepositorySummary,
  ReviewSummary,
} from "@/types/github";

const PR_PAGE_SIZE = 10;
const FILE_PAGE_SIZE = 30;
const REVIEW_PAGE_SIZE = 20;

type PrStateFilter = "open" | "closed" | "all";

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

function statusChipClass(state: string, draft: boolean): string {
  if (draft) {
    return "chip";
  }
  if (state === "open") {
    return "chip";
  }
  return "chip warn";
}

interface PullRequestsPanelProps {
  repository: RepositorySummary;
}

export function PullRequestsPanel({ repository }: PullRequestsPanelProps) {
  const [stateFilter, setStateFilter] = useState<PrStateFilter>("open");
  const [pullRequests, setPullRequests] = useState<PullRequestSummary[]>([]);
  const [prPage, setPrPage] = useState(1);
  const [prHasNext, setPrHasNext] = useState(false);
  const [prsLoading, setPrsLoading] = useState(false);
  const [prsError, setPrsError] = useState<string | null>(null);

  const [selectedNumber, setSelectedNumber] = useState<number | null>(null);
  const [detail, setDetail] = useState<PullRequestDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [files, setFiles] = useState<ChangedFileSummary[]>([]);
  const [filesPage, setFilesPage] = useState(1);
  const [filesHasNext, setFilesHasNext] = useState(false);
  const [filesLoading, setFilesLoading] = useState(false);
  const [filesError, setFilesError] = useState<string | null>(null);
  const [expandedPatches, setExpandedPatches] = useState<Record<string, boolean>>({});

  const [reviews, setReviews] = useState<ReviewSummary[]>([]);
  const [reviewsPage, setReviewsPage] = useState(1);
  const [reviewsHasNext, setReviewsHasNext] = useState(false);
  const [reviewsLoading, setReviewsLoading] = useState(false);
  const [reviewsError, setReviewsError] = useState<string | null>(null);

  const prListRequestId = useRef(0);
  const detailRequestId = useRef(0);

  const loadPullRequests = useCallback(
    async (targetPage: number, state: PrStateFilter, append = false) => {
      const requestId = append ? prListRequestId.current : ++prListRequestId.current;
      setPrsLoading(true);
      setPrsError(null);
      try {
        const response = await listPullRequests(
          repository.owner_login,
          repository.name,
          targetPage,
          PR_PAGE_SIZE,
          state,
        );
        if (requestId !== prListRequestId.current) {
          return;
        }
        setPullRequests((current) =>
          append ? [...current, ...response.items] : response.items,
        );
        setPrPage(response.page);
        setPrHasNext(response.has_next);
      } catch (err) {
        if (requestId !== prListRequestId.current) {
          return;
        }
        if (!append) {
          setPullRequests([]);
        }
        setPrsError(err instanceof ApiError ? err.message : "Unable to load pull requests.");
      } finally {
        if (requestId === prListRequestId.current) {
          setPrsLoading(false);
        }
      }
    },
    [repository.name, repository.owner_login],
  );

  const loadDetailBundle = useCallback(
    async (number: number) => {
      const requestId = ++detailRequestId.current;
      setDetailLoading(true);
      setDetailError(null);
      setFilesError(null);
      setReviewsError(null);
      setFiles([]);
      setReviews([]);
      setFilesHasNext(false);
      setReviewsHasNext(false);
      setExpandedPatches({});
      try {
        const prDetail = await getPullRequest(
          repository.owner_login,
          repository.name,
          number,
        );
        if (requestId !== detailRequestId.current) {
          return;
        }
        setDetail(prDetail);
      } catch (err) {
        if (requestId !== detailRequestId.current) {
          return;
        }
        setDetail(null);
        setDetailError(
          err instanceof ApiError ? err.message : "Unable to load pull request details.",
        );
        setDetailLoading(false);
        return;
      }

      setFilesLoading(true);
      setReviewsLoading(true);
      try {
        const [filesResult, reviewsResult] = await Promise.allSettled([
          listPullRequestFiles(
            repository.owner_login,
            repository.name,
            number,
            1,
            FILE_PAGE_SIZE,
          ),
          listReviews(
            repository.owner_login,
            repository.name,
            number,
            1,
            REVIEW_PAGE_SIZE,
          ),
        ]);

        if (requestId !== detailRequestId.current) {
          return;
        }

        if (filesResult.status === "fulfilled") {
          setFiles(filesResult.value.items);
          setFilesPage(filesResult.value.page);
          setFilesHasNext(filesResult.value.has_next);
        } else {
          setFilesError(
            filesResult.reason instanceof ApiError
              ? filesResult.reason.message
              : "Unable to load changed files.",
          );
        }

        if (reviewsResult.status === "fulfilled") {
          setReviews(reviewsResult.value.items);
          setReviewsPage(reviewsResult.value.page);
          setReviewsHasNext(reviewsResult.value.has_next);
        } else {
          setReviewsError(
            reviewsResult.reason instanceof ApiError
              ? reviewsResult.reason.message
              : "Unable to load reviews.",
          );
        }
      } finally {
        if (requestId === detailRequestId.current) {
          setFilesLoading(false);
          setReviewsLoading(false);
          setDetailLoading(false);
        }
      }
    },
    [repository.name, repository.owner_login],
  );

  useEffect(() => {
    detailRequestId.current += 1;
    setPullRequests([]);
    setSelectedNumber(null);
    setDetail(null);
    setFiles([]);
    setReviews([]);
    setDetailError(null);
    setFilesError(null);
    setReviewsError(null);
    void loadPullRequests(1, stateFilter);
  }, [loadPullRequests, stateFilter]);

  async function handleSelectPullRequest(number: number) {
    setSelectedNumber(number);
    await loadDetailBundle(number);
  }

  async function handleLoadMoreFiles() {
    if (!selectedNumber) {
      return;
    }
    setFilesLoading(true);
    setFilesError(null);
    try {
      const response = await listPullRequestFiles(
        repository.owner_login,
        repository.name,
        selectedNumber,
        filesPage + 1,
        FILE_PAGE_SIZE,
      );
      setFiles((current) => [...current, ...response.items]);
      setFilesPage(response.page);
      setFilesHasNext(response.has_next);
    } catch (err) {
      setFilesError(err instanceof ApiError ? err.message : "Unable to load changed files.");
    } finally {
      setFilesLoading(false);
    }
  }

  async function handleLoadMoreReviews() {
    if (!selectedNumber) {
      return;
    }
    setReviewsLoading(true);
    setReviewsError(null);
    try {
      const response = await listReviews(
        repository.owner_login,
        repository.name,
        selectedNumber,
        reviewsPage + 1,
        REVIEW_PAGE_SIZE,
      );
      setReviews((current) => [...current, ...response.items]);
      setReviewsPage(response.page);
      setReviewsHasNext(response.has_next);
    } catch (err) {
      setReviewsError(err instanceof ApiError ? err.message : "Unable to load reviews.");
    } finally {
      setReviewsLoading(false);
    }
  }

  return (
    <div className="pr-layout" data-testid="pull-requests-panel">
      <section className="detail-panel">
        <div className="detail-panel-header">
          <h2>Pull requests</h2>
          <div className="nx-skeleton-row">
            <RefreshIndicator
              active={Boolean(prsLoading && pullRequests.length > 0)}
              testId="prs-refresh-indicator"
            />
            <button
              type="button"
              className="button ghost"
              disabled={prsLoading}
              onClick={() => void loadPullRequests(1, stateFilter)}
            >
              <LoadingButtonContent
                loading={prsLoading && pullRequests.length === 0}
                loadingLabel="Loading"
              >
                Refresh
              </LoadingButtonContent>
            </button>
          </div>
        </div>

        <div className="filter-row" role="group" aria-label="Pull request state filter">
          {(["open", "closed", "all"] as const).map((state) => (
            <button
              key={state}
              type="button"
              className={`button ghost ${stateFilter === state ? "active-filter" : ""}`}
              onClick={() => setStateFilter(state)}
              disabled={prsLoading}
            >
              {state.charAt(0).toUpperCase() + state.slice(1)}
            </button>
          ))}
        </div>

        {prsLoading && pullRequests.length === 0 ? (
          <ListSkeleton rows={5} testId="prs-loading" />
        ) : null}

        {prsError ? (
          <div className="repo-state">
            <p className="error-text" role="alert">
              {prsError}
            </p>
            <button
              type="button"
              className="button primary"
              onClick={() => void loadPullRequests(1, stateFilter)}
            >
              Retry
            </button>
          </div>
        ) : null}

        {!prsLoading && !prsError && pullRequests.length === 0 ? (
          <p className="muted">No pull requests found for this filter.</p>
        ) : null}

        {pullRequests.length > 0 ? (
          <ul className="pr-list" data-testid="pull-request-list">
            {pullRequests.map((pr) => (
              <li key={pr.number}>
                <button
                  type="button"
                  className={`branch-item ${selectedNumber === pr.number ? "active" : ""}`}
                  onClick={() => void handleSelectPullRequest(pr.number)}
                >
                  <span className="branch-name">
                    #{pr.number} {pr.title}
                  </span>
                  <span className="status-row">
                    <span className={statusChipClass(pr.state, pr.draft)}>
                      {pr.draft ? "Draft" : pr.state}
                    </span>
                    <span className="muted">
                      {pr.head_ref || "?"} → {pr.base_ref || "?"}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        ) : null}

        {prHasNext ? (
          <button
            type="button"
            className="button ghost"
            disabled={prsLoading}
            onClick={() => void loadPullRequests(prPage + 1, stateFilter, true)}
          >
            <LoadingButtonContent loading={prsLoading} loadingLabel="Loading">
              Load more pull requests
            </LoadingButtonContent>
          </button>
        ) : null}
      </section>

      <section className="detail-panel" data-testid="pull-request-detail">
        {!selectedNumber ? (
          <p className="muted">Select a pull request to view details, changed files and reviews.</p>
        ) : null}

        {detailLoading && !detail ? (
          <div data-testid="pr-detail-loading" aria-busy="true" className="nx-skeleton-stack">
            <Skeleton width="70%" height={22} />
            <Skeleton width="40%" height={14} />
            <Skeleton width="100%" height={64} rounded="md" />
            <ListSkeleton rows={3} />
          </div>
        ) : null}

        {detailError ? (
          <div className="repo-state">
            <p className="error-text" role="alert">
              {detailError}
            </p>
            <button
              type="button"
              className="button primary"
              onClick={() => selectedNumber && void loadDetailBundle(selectedNumber)}
            >
              Retry
            </button>
          </div>
        ) : null}

        {detail ? (
          <div className="pr-detail" data-testid="pull-request-detail-content">
            <div className="detail-panel-header">
              <h2>
                #{detail.number} {detail.title}
              </h2>
              {detail.html_url ? (
                <a className="button ghost" href={detail.html_url} target="_blank" rel="noreferrer">
                  Open on GitHub
                </a>
              ) : null}
            </div>

            <div className="status-row">
              <span className={statusChipClass(detail.state, detail.draft)}>
                {detail.draft ? "Draft" : detail.state}
              </span>
              {detail.merged ? <span className="chip">Merged</span> : null}
              <span className="muted">
                {detail.head_ref || "?"} → {detail.base_ref || "?"}
              </span>
            </div>

            <div className="commit-meta">
              {detail.user_avatar_url ? (
                <img
                  className="commit-avatar"
                  src={detail.user_avatar_url}
                  alt=""
                  width={24}
                  height={24}
                />
              ) : null}
              <span>{detail.user_login || "Unknown author"}</span>
              <span className="muted">Updated {formatDateTime(detail.updated_at)}</span>
            </div>

            <p className="repo-description">
              {detail.body?.trim() || "No description provided."}
            </p>

            <dl className="repo-meta">
              <div>
                <dt>Created</dt>
                <dd>{formatDateTime(detail.created_at)}</dd>
              </div>
              <div>
                <dt>Closed</dt>
                <dd>{formatDateTime(detail.closed_at)}</dd>
              </div>
              <div>
                <dt>Merged</dt>
                <dd>{formatDateTime(detail.merged_at)}</dd>
              </div>
            </dl>

            <section data-testid="changed-files-section">
              <h3>Changed files</h3>
              {filesLoading && files.length === 0 ? (
                <ListSkeleton rows={4} testId="files-loading" />
              ) : null}
              <RefreshIndicator
                active={Boolean(filesLoading && files.length > 0)}
                testId="files-refresh-indicator"
              />
              {filesError ? (
                <p className="error-text" role="alert">
                  {filesError}
                </p>
              ) : null}
              {!filesLoading && !filesError && files.length === 0 ? (
                <p className="muted">No changed files returned for this pull request.</p>
              ) : null}
              {files.length > 0 ? (
                <ul className="file-list" data-testid="changed-file-list">
                  {files.map((file) => {
                    const expanded = Boolean(expandedPatches[file.filename]);
                    return (
                      <li key={`${file.filename}-${file.status}`} className="file-item">
                        <div className="file-top">
                          <div>
                            <p className="file-name">{file.filename}</p>
                            {file.previous_filename ? (
                              <p className="muted">Renamed from {file.previous_filename}</p>
                            ) : null}
                          </div>
                          <div className="status-row">
                            <span className="chip">{file.status}</span>
                            <span className="muted">
                              +{file.additions} / -{file.deletions}
                            </span>
                          </div>
                        </div>
                        {file.patch ? (
                          <>
                            <button
                              type="button"
                              className="button ghost"
                              onClick={() =>
                                setExpandedPatches((current) => ({
                                  ...current,
                                  [file.filename]: !expanded,
                                }))
                              }
                            >
                              {expanded ? "Hide patch" : "Show patch"}
                            </button>
                            {expanded ? (
                              <pre className="patch-preview" data-testid="patch-preview">
                                {file.patch.length > 4000
                                  ? `${file.patch.slice(0, 4000)}\n…`
                                  : file.patch}
                              </pre>
                            ) : null}
                          </>
                        ) : (
                          <p className="muted">No patch available for this file.</p>
                        )}
                      </li>
                    );
                  })}
                </ul>
              ) : null}
              {filesHasNext ? (
                <button
                  type="button"
                  className="button ghost"
                  disabled={filesLoading}
                  onClick={() => void handleLoadMoreFiles()}
                >
                  <LoadingButtonContent loading={filesLoading} loadingLabel="Loading">
                    Load more files
                  </LoadingButtonContent>
                </button>
              ) : null}
            </section>

            <section data-testid="reviews-section">
              <h3>Reviews</h3>
              {reviewsLoading && reviews.length === 0 ? (
                <ListSkeleton rows={3} testId="reviews-loading" />
              ) : null}
              <RefreshIndicator
                active={Boolean(reviewsLoading && reviews.length > 0)}
                testId="reviews-refresh-indicator"
              />
              {reviewsError ? (
                <p className="error-text" role="alert">
                  {reviewsError}
                </p>
              ) : null}
              {!reviewsLoading && !reviewsError && reviews.length === 0 ? (
                <p className="muted">No reviews submitted for this pull request.</p>
              ) : null}
              {reviews.length > 0 ? (
                <ul className="review-list" data-testid="review-list">
                  {reviews.map((review) => (
                    <li key={review.id} className="review-item">
                      <div className="commit-meta">
                        {review.user_avatar_url ? (
                          <img
                            className="commit-avatar"
                            src={review.user_avatar_url}
                            alt=""
                            width={24}
                            height={24}
                          />
                        ) : null}
                        <span>{review.user_login || "Unknown reviewer"}</span>
                        <span className="chip">{review.state}</span>
                        <span className="muted">{formatDateTime(review.submitted_at)}</span>
                      </div>
                      <p className="repo-description">
                        {review.body?.trim() || "No review comment."}
                      </p>
                      {review.html_url ? (
                        <a
                          className="repo-link"
                          href={review.html_url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Open review
                        </a>
                      ) : null}
                    </li>
                  ))}
                </ul>
              ) : null}
              {reviewsHasNext ? (
                <button
                  type="button"
                  className="button ghost"
                  disabled={reviewsLoading}
                  onClick={() => void handleLoadMoreReviews()}
                >
                  <LoadingButtonContent loading={reviewsLoading} loadingLabel="Loading">
                    Load more reviews
                  </LoadingButtonContent>
                </button>
              ) : null}
            </section>
          </div>
        ) : null}
      </section>
    </div>
  );
}
