import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { LoadingButtonContent } from "@/components/common/Loading";
import {
  filterPrsForMetric,
  parseUnifiedDiffPatch,
  resolvePrRepository,
  type ChurnDiffMetric,
  type DiffLine,
  type ResolvedPrRepo,
} from "@/features/engineering-metrics/codeChurnDiffUtils";
import { ApiError } from "@/services/apiClient";
import { listPullRequestFiles } from "@/services/repositoryApi";
import type { CodeChurnMetric, CodeChurnPrSample } from "@/types/engineeringMetrics";
import type { ChangedFileSummary } from "@/types/github";

const FILE_PAGE_SIZE = 30;

function formatTimestamp(value: string | null | undefined): string {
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

function prKey(pr: CodeChurnPrSample): string {
  return `${pr.html_url ?? ""}#${pr.number}`;
}

function GitDiffView({
  file,
}: {
  file: ChangedFileSummary;
}) {
  const lines = useMemo(() => parseUnifiedDiffPatch(file.patch), [file.patch]);

  if (!file.patch) {
    return (
      <div className="cc-diff-unavailable" data-testid="cc-diff-unavailable">
        <p className="cc-diff-unavailable-title">Diff unavailable</p>
        <p className="muted">
          GitHub did not return a patch for this file. Binary files, oversized diffs, and some
          renamed paths omit patch content. No code was generated.
        </p>
      </div>
    );
  }

  if (lines.length === 0) {
    return (
      <p className="muted" data-testid="cc-diff-empty">
        Patch was empty.
      </p>
    );
  }

  return (
    <div className="cc-diff-viewer" data-testid="cc-diff-viewer">
      <div className="cc-diff-filehead">
        <div>
          <p className="cc-diff-filepath mono" data-testid="cc-diff-filepath">
            {file.previous_filename ? `${file.previous_filename} → ${file.filename}` : file.filename}
          </p>
          <p className="muted cc-diff-filestats" data-testid="cc-diff-filestats">
            {file.status} · +{file.additions} −{file.deletions} ({file.changes} changes)
          </p>
        </div>
      </div>
      <div className="cc-diff-scroll" role="table" aria-label={`Diff for ${file.filename}`}>
        {lines.map((line, index) => (
          <DiffRow key={`${index}-${line.kind}-${line.oldLine}-${line.newLine}`} line={line} />
        ))}
      </div>
    </div>
  );
}

function DiffRow({ line }: { line: DiffLine }) {
  return (
    <div className={`cc-diff-row cc-diff-${line.kind}`} data-testid="cc-diff-line" role="row">
      <span className="cc-diff-gutter cc-diff-old" data-testid="cc-diff-old-line">
        {line.oldLine ?? ""}
      </span>
      <span className="cc-diff-gutter cc-diff-new" data-testid="cc-diff-new-line">
        {line.newLine ?? ""}
      </span>
      <span className="cc-diff-sign" aria-hidden="true">
        {line.kind === "add" ? "+" : line.kind === "del" ? "−" : line.kind === "hunk" ? "@" : " "}
      </span>
      <code className="cc-diff-code">{line.text}</code>
    </div>
  );
}

export function CodeChurnDiffExplorer({
  churn,
  fallbackRepo,
}: {
  churn: CodeChurnMetric | undefined;
  fallbackRepo: ResolvedPrRepo | null;
}) {
  const [metric, setMetric] = useState<ChurnDiffMetric | null>(null);
  const [selectedPrKey, setSelectedPrKey] = useState<string | null>(null);
  const [selectedFileName, setSelectedFileName] = useState<string | null>(null);

  const [files, setFiles] = useState<ChangedFileSummary[]>([]);
  const [filesPage, setFilesPage] = useState(1);
  const [filesHasNext, setFilesHasNext] = useState(false);
  const [filesLoading, setFilesLoading] = useState(false);
  const [filesError, setFilesError] = useState<string | null>(null);

  const filesRequestId = useRef(0);

  const filteredPrs = useMemo(() => {
    if (!metric || !churn) {
      return [];
    }
    return filterPrsForMetric(churn.pull_requests, metric);
  }, [churn, metric]);

  const selectedPr = useMemo(
    () => filteredPrs.find((pr) => prKey(pr) === selectedPrKey) ?? null,
    [filteredPrs, selectedPrKey],
  );

  const selectedFile = useMemo(
    () => files.find((file) => file.filename === selectedFileName) ?? null,
    [files, selectedFileName],
  );

  const resolvedRepo = useMemo(
    () => (selectedPr ? resolvePrRepository(selectedPr.html_url, fallbackRepo) : null),
    [selectedPr, fallbackRepo],
  );

  const loadFiles = useCallback(
    async (pr: CodeChurnPrSample, page: number, append: boolean) => {
      const repo = resolvePrRepository(pr.html_url, fallbackRepo);
      if (!repo) {
        setFiles([]);
        setFilesHasNext(false);
        setFilesError(
          "Repository could not be resolved for this pull request. Select a repository or open a PR with a GitHub URL.",
        );
        setFilesLoading(false);
        return;
      }

      const requestId = append ? filesRequestId.current : ++filesRequestId.current;
      setFilesLoading(true);
      setFilesError(null);
      try {
        const response = await listPullRequestFiles(
          repo.owner,
          repo.repo,
          pr.number,
          page,
          FILE_PAGE_SIZE,
        );
        if (requestId !== filesRequestId.current) {
          return;
        }
        setFiles((prev) => (append ? [...prev, ...response.items] : response.items));
        setFilesPage(page);
        setFilesHasNext(response.has_next);
        if (!append) {
          setSelectedFileName(response.items[0]?.filename ?? null);
        }
      } catch (error) {
        if (requestId !== filesRequestId.current) {
          return;
        }
        const message =
          error instanceof ApiError
            ? error.message
            : error instanceof Error
              ? error.message
              : "Failed to load changed files.";
        setFilesError(message);
        if (!append) {
          setFiles([]);
          setSelectedFileName(null);
        }
      } finally {
        if (requestId === filesRequestId.current) {
          setFilesLoading(false);
        }
      }
    },
    [fallbackRepo],
  );

  useEffect(() => {
    if (!selectedPr) {
      return;
    }
    setFiles([]);
    setFilesPage(1);
    setFilesHasNext(false);
    setSelectedFileName(null);
    void loadFiles(selectedPr, 1, false);
  }, [selectedPrKey]); // eslint-disable-line react-hooks/exhaustive-deps -- reload only when PR selection changes

  const openMetric = (next: ChurnDiffMetric) => {
    setMetric(next);
    setSelectedPrKey(null);
    setSelectedFileName(null);
    setFiles([]);
    setFilesError(null);
  };

  const selectPr = (pr: CodeChurnPrSample) => {
    setSelectedPrKey(prKey(pr));
  };

  const additions =
    churn?.total_additions !== null && churn?.total_additions !== undefined
      ? churn.total_additions
      : null;
  const deletions =
    churn?.total_deletions !== null && churn?.total_deletions !== undefined
      ? churn.total_deletions
      : null;

  return (
    <div className="cc-diff-explorer" data-testid="code-churn-diff-explorer">
      <p className="metrics-card-detail" data-testid="code-churn-additions-deletions">
        Additions:{" "}
        {additions !== null ? (
          <button
            type="button"
            className={`cc-metric-link ${metric === "additions" ? "active" : ""}`}
            data-testid="code-churn-additions-link"
            onClick={() => openMetric("additions")}
          >
            {additions}
          </button>
        ) : (
          "—"
        )}{" "}
        · Deletions:{" "}
        {deletions !== null ? (
          <button
            type="button"
            className={`cc-metric-link ${metric === "deletions" ? "active" : ""}`}
            data-testid="code-churn-deletions-link"
            onClick={() => openMetric("deletions")}
          >
            {deletions}
          </button>
        ) : (
          "—"
        )}
      </p>

      {metric ? (
        <section className="cc-diff-panel" data-testid="code-churn-metric-drilldown">
          <div className="cc-diff-breadcrumb" data-testid="cc-diff-breadcrumb">
            <button
              type="button"
              className="eo-link-button"
              data-testid="cc-diff-back-summary"
              onClick={() => {
                setMetric(null);
                setSelectedPrKey(null);
                setSelectedFileName(null);
                setFiles([]);
                setFilesError(null);
              }}
            >
              Code Churn
            </button>
            <span aria-hidden="true">/</span>
            <button
              type="button"
              className={`eo-link-button ${!selectedPr ? "active" : ""}`}
              data-testid="cc-diff-metric-crumb"
              onClick={() => {
                setSelectedPrKey(null);
                setSelectedFileName(null);
                setFiles([]);
                setFilesError(null);
              }}
            >
              {metric === "additions" ? "Additions" : "Deletions"}
            </button>
            {selectedPr ? (
              <>
                <span aria-hidden="true">/</span>
                <button
                  type="button"
                  className={`eo-link-button ${!selectedFile ? "active" : ""}`}
                  data-testid="cc-diff-pr-crumb"
                  onClick={() => setSelectedFileName(null)}
                >
                  #{selectedPr.number}
                </button>
              </>
            ) : null}
            {selectedFile ? (
              <>
                <span aria-hidden="true">/</span>
                <span className="mono" data-testid="cc-diff-file-crumb">
                  {selectedFile.filename}
                </span>
              </>
            ) : null}
          </div>

          <div className={`cc-diff-layout ${selectedPr ? "has-pr" : ""} ${selectedFile ? "has-file" : ""}`}>
            <div className="cc-diff-col cc-diff-prs" data-testid="cc-diff-pr-list">
              <h3>{metric === "additions" ? "PRs with additions" : "PRs with deletions"}</h3>
              {filteredPrs.length === 0 ? (
                <p className="muted" data-testid="cc-diff-pr-empty">
                  No merged PRs with {metric} in the current sample.
                </p>
              ) : (
                <ul className="cc-diff-pr-items">
                  {filteredPrs.map((pr) => {
                    const active = prKey(pr) === selectedPrKey;
                    return (
                      <li key={prKey(pr)}>
                        <button
                          type="button"
                          className={`cc-diff-pr-item ${active ? "active" : ""}`}
                          data-testid="cc-diff-pr-item"
                          onClick={() => selectPr(pr)}
                        >
                          <span className="cc-diff-pr-title">
                            <span className="mono">#{pr.number}</span> {pr.title || "Untitled"}
                          </span>
                          <span className="cc-diff-pr-meta muted">
                            {pr.user_login || "unknown"} · {formatTimestamp(pr.merged_at)}
                          </span>
                          <span className="cc-diff-pr-stats">
                            +{pr.additions ?? 0} −{pr.deletions ?? 0}
                            {pr.changed_files !== null && pr.changed_files !== undefined
                              ? ` · ${pr.changed_files} files`
                              : ""}
                          </span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>

            {selectedPr ? (
              <div className="cc-diff-col cc-diff-files" data-testid="cc-diff-file-list">
                <div className="cc-diff-col-head">
                  <h3>Changed files</h3>
                  {resolvedRepo ? (
                    <p className="muted mono">
                      {resolvedRepo.owner}/{resolvedRepo.repo}#{selectedPr.number}
                    </p>
                  ) : null}
                </div>
                {filesLoading && files.length === 0 ? (
                  <p className="muted" data-testid="cc-diff-files-loading">
                    Loading changed files…
                  </p>
                ) : null}
                {filesError ? (
                  <div className="cc-diff-error" data-testid="cc-diff-files-error">
                    <p>{filesError}</p>
                    <button
                      type="button"
                      className="button secondary eo-small-button"
                      onClick={() => void loadFiles(selectedPr, 1, false)}
                    >
                      Retry
                    </button>
                  </div>
                ) : null}
                {!filesLoading && !filesError && files.length === 0 ? (
                  <p className="muted" data-testid="cc-diff-files-empty">
                    No changed files were returned for this pull request.
                  </p>
                ) : null}
                {files.length > 0 ? (
                  <ul className="cc-diff-file-items">
                    {files.map((file) => (
                      <li key={file.filename}>
                        <button
                          type="button"
                          className={`cc-diff-file-item ${
                            file.filename === selectedFileName ? "active" : ""
                          }`}
                          data-testid="cc-diff-file-item"
                          onClick={() => setSelectedFileName(file.filename)}
                        >
                          <span className="mono cc-diff-file-name">{file.filename}</span>
                          <span className="cc-diff-file-meta muted">
                            {file.status} · +{file.additions} −{file.deletions}
                            {!file.patch ? " · no patch" : ""}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : null}
                {filesHasNext ? (
                  <button
                    type="button"
                    className="button secondary eo-small-button"
                    data-testid="cc-diff-files-more"
                    disabled={filesLoading}
                    onClick={() => void loadFiles(selectedPr, filesPage + 1, true)}
                  >
                    <LoadingButtonContent loading={filesLoading} loadingLabel="Loading">
                      Load more files
                    </LoadingButtonContent>
                  </button>
                ) : null}
              </div>
            ) : null}

            {selectedPr && selectedFile ? (
              <div className="cc-diff-col cc-diff-patch" data-testid="cc-diff-patch-pane">
                <GitDiffView file={selectedFile} />
              </div>
            ) : selectedPr && !filesLoading && !filesError && files.length > 0 ? (
              <div className="cc-diff-col cc-diff-patch">
                <p className="muted" data-testid="cc-diff-select-file">
                  Select a file to view its diff.
                </p>
              </div>
            ) : null}
          </div>
        </section>
      ) : null}
    </div>
  );
}
