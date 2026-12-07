import { useCallback, useEffect, useMemo, useState } from "react";

import {
  LoadingButtonContent,
  RefreshIndicator,
  Spinner,
  TableSkeleton,
} from "@/components/common/Loading";
import { MappingReviewDetail } from "@/features/change-intelligence/MappingReviewDetail";
import {
  RELATIONSHIP_TYPE_OPTIONS,
  STATUS_OPTIONS,
  countStatuses,
  describeSourceEntity,
  formatDateTime,
  matchesTextQuery,
  provenanceLabel,
  proposedTarget,
  relationshipLabel,
  statusLabel,
  statusTone,
} from "@/features/change-intelligence/mappingReviewUtils";
import { ApiError } from "@/services/apiClient";
import * as mappingApi from "@/services/changeIntelligenceApi";
import type {
  MappingDecisionHistoryEntry,
  MappingRelationshipType,
  MappingReviewDetailResponse,
  MappingReviewItem,
  MappingReviewStatus,
} from "@/types/changeIntelligence";

export function MappingReviewPage() {
  const [items, setItems] = useState<MappingReviewItem[]>([]);
  const [overviewItems, setOverviewItems] = useState<MappingReviewItem[]>([]);
  const [storage, setStorage] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [statusFilter, setStatusFilter] = useState<MappingReviewStatus | "">("");
  const [relationshipFilter, setRelationshipFilter] = useState<MappingRelationshipType | "">(
    "",
  );
  const [includeAutomatic, setIncludeAutomatic] = useState(false);
  const [textQuery, setTextQuery] = useState("");
  const [staleOnly, setStaleOnly] = useState(false);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detailItem, setDetailItem] = useState<MappingReviewItem | null>(null);
  const [history, setHistory] = useState<MappingDecisionHistoryEntry[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const loadList = useCallback(
    async (options?: { quiet?: boolean }) => {
      if (options?.quiet) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setError(null);
      try {
        const [filtered, overview] = await Promise.all([
          mappingApi.listMappingReviews({
            status: statusFilter || null,
            relationship_type: relationshipFilter || null,
            include_automatic: includeAutomatic,
          }),
          mappingApi.listMappingReviews({ include_automatic: true }),
        ]);
        setItems(filtered.items);
        setStorage(filtered.storage);
        setOverviewItems(overview.items);
      } catch (err) {
        setItems([]);
        setOverviewItems([]);
        setError(
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Failed to load mapping reviews.",
        );
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [statusFilter, relationshipFilter, includeAutomatic],
  );

  const loadDetail = useCallback(async (mappingId: string) => {
    setDetailLoading(true);
    setDetailError(null);
    try {
      const detail = await mappingApi.getMappingReview(mappingId);
      setDetailItem(detail.item);
      setHistory(detail.history);
    } catch (err) {
      setDetailItem(null);
      setHistory([]);
      setDetailError(
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Failed to load mapping detail.",
      );
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  useEffect(() => {
    if (!selectedId) {
      setDetailItem(null);
      setHistory([]);
      setDetailError(null);
      return;
    }
    void loadDetail(selectedId);
  }, [selectedId, loadDetail]);

  const counts = useMemo(() => countStatuses(overviewItems), [overviewItems]);

  const visibleItems = useMemo(() => {
    return items.filter((item) => {
      if (staleOnly && !item.source_changed_since_review) {
        return false;
      }
      return matchesTextQuery(item, textQuery);
    });
  }, [items, staleOnly, textQuery]);

  function handleActionCompleted(detail: MappingReviewDetailResponse) {
    setDetailItem(detail.item);
    setHistory(detail.history);
    setItems((current) =>
      current.map((item) => (item.mapping_id === detail.item.mapping_id ? detail.item : item)),
    );
    setOverviewItems((current) => {
      const exists = current.some((item) => item.mapping_id === detail.item.mapping_id);
      if (!exists) {
        return [...current, detail.item];
      }
      return current.map((item) =>
        item.mapping_id === detail.item.mapping_id ? detail.item : item,
      );
    });
    void loadList({ quiet: true });
  }

  return (
    <section className="ci-mapping-page" data-testid="mapping-review-page">
      <header className="connection-header insights-header">
        <div>
          <p className="eyebrow">Change Intelligence</p>
          <h1>Mapping Review</h1>
          <p className="muted">
            Inspect unresolved, ambiguous, conflicting, and stale mapping decisions. Human
            overrides never rewrite provider source records.
          </p>
        </div>
        <div className="ci-header-actions">
          <RefreshIndicator active={refreshing} />
          <button
            type="button"
            className="button"
            data-testid="mapping-refresh"
            disabled={loading || refreshing}
            onClick={() => void loadList({ quiet: true })}
          >
            <LoadingButtonContent loading={refreshing} loadingLabel="Refreshing">
              Refresh
            </LoadingButtonContent>
          </button>
        </div>
      </header>

      {storage ? (
        <p className="muted" data-testid="mapping-storage-label">
          Persistence: {storage === "postgresql" ? "PostgreSQL" : "In-memory (development)"}
        </p>
      ) : null}

      <div className="ci-overview-grid" data-testid="mapping-overview">
        {(
          [
            ["Total", counts.total, "total"],
            ["Pending", counts.pending_review, "pending"],
            ["Conflicts", counts.conflict_requiring_review, "conflicts"],
            ["Unresolved", counts.unresolved, "unresolved"],
            ["Confirmed", counts.confirmed_by_reviewer, "confirmed"],
            ["Rejected", counts.rejected_by_reviewer, "rejected"],
            ["Stale", counts.stale, "stale"],
          ] as const
        ).map(([label, value, key]) => (
          <article key={key} className="ci-overview-card" data-testid={`overview-${key}`}>
            <span className="muted">{label}</span>
            <strong>{loading && overviewItems.length === 0 ? "—" : value}</strong>
          </article>
        ))}
      </div>

      <div className="insights-filters ci-filters" data-testid="mapping-filters">
        <label className="field">
          <span>Status</span>
          <select
            data-testid="filter-status"
            value={statusFilter}
            onChange={(event) =>
              setStatusFilter(event.target.value as MappingReviewStatus | "")
            }
          >
            <option value="">All review statuses</option>
            {STATUS_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Relationship type</span>
          <select
            data-testid="filter-relationship"
            value={relationshipFilter}
            onChange={(event) =>
              setRelationshipFilter(event.target.value as MappingRelationshipType | "")
            }
          >
            <option value="">All relationship types</option>
            {RELATIONSHIP_TYPE_OPTIONS.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Mapping / repository / task</span>
          <input
            data-testid="filter-text"
            placeholder="Filter by mapping ID, repo, task…"
            value={textQuery}
            onChange={(event) => setTextQuery(event.target.value)}
          />
        </label>
        <label className="ci-checkbox-field">
          <input
            type="checkbox"
            data-testid="filter-include-automatic"
            checked={includeAutomatic}
            onChange={(event) => setIncludeAutomatic(event.target.checked)}
          />
          <span>Include automatic confirmations</span>
        </label>
        <label className="ci-checkbox-field">
          <input
            type="checkbox"
            data-testid="filter-stale-only"
            checked={staleOnly}
            onChange={(event) => setStaleOnly(event.target.checked)}
          />
          <span>Stale reviews only</span>
        </label>
      </div>

      {error ? (
        <div className="ci-error-banner" data-testid="mapping-list-error">
          <p className="error-text">{error}</p>
          <button
            type="button"
            className="button"
            data-testid="mapping-list-retry"
            onClick={() => void loadList()}
          >
            Retry
          </button>
        </div>
      ) : null}

      <div className="ci-layout">
        <section className="ci-list-panel" data-testid="mapping-list-panel">
          <div className="insight-panel-header">
            <h2>Mappings</h2>
            <p className="muted">
              {loading ? "Loading…" : `${visibleItems.length} shown`}
            </p>
          </div>

          {loading && items.length === 0 ? (
            <TableSkeleton columns={5} rows={6} testId="mapping-list-loading" />
          ) : null}

          {!loading && !error && visibleItems.length === 0 ? (
            <div className="ci-empty" data-testid="mapping-list-empty">
              <h3>No mappings match</h3>
              <p className="muted">
                Adjust filters or refresh after source associations are discovered.
              </p>
            </div>
          ) : null}

          {visibleItems.length > 0 ? (
            <div className="table-wrap">
              <table className="analytics-table" data-testid="mapping-list-table">
                <thead>
                  <tr>
                    <th>Mapping</th>
                    <th>Relationship</th>
                    <th>Source</th>
                    <th>Proposed target</th>
                    <th>Status</th>
                    <th>Provenance</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleItems.map((item) => {
                    const tone = statusTone(item.status, item.source_changed_since_review);
                    const selected = item.mapping_id === selectedId;
                    return (
                      <tr
                        key={item.mapping_id}
                        className={selected ? "ci-row-selected" : undefined}
                        data-testid={`mapping-row-${item.mapping_id}`}
                      >
                        <td>
                          <button
                            type="button"
                            className="ci-link-button"
                            data-testid={`open-mapping-${item.mapping_id}`}
                            onClick={() => setSelectedId(item.mapping_id)}
                          >
                            {item.mapping_id}
                          </button>
                          {item.source_changed_since_review ? (
                            <span
                              className="ci-status-badge ci-status-warning"
                              data-testid={`stale-badge-${item.mapping_id}`}
                            >
                              Stale
                            </span>
                          ) : null}
                        </td>
                        <td>{relationshipLabel(item.relationship_type)}</td>
                        <td>{describeSourceEntity(item)}</td>
                        <td>{proposedTarget(item).label}</td>
                        <td>
                          <span className={`ci-status-badge ci-status-${tone}`}>
                            {statusLabel(item.status)}
                          </span>
                        </td>
                        <td>{provenanceLabel(item)}</td>
                        <td>{formatDateTime(item.updated_at)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}
        </section>

        <MappingReviewDetail
          item={detailItem}
          history={history}
          loading={detailLoading}
          error={detailError}
          onRetry={() => {
            if (selectedId) {
              void loadDetail(selectedId);
            }
          }}
          onActionCompleted={handleActionCompleted}
          onClose={() => setSelectedId(null)}
        />
      </div>

      {loading && items.length > 0 ? (
        <div className="ci-inline-loading" aria-live="polite">
          <Spinner size="sm" label="Updating list" />
        </div>
      ) : null}
    </section>
  );
}
