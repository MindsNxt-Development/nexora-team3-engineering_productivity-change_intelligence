import { Spinner } from "@/components/common/Loading";
import { MappingReviewActions } from "@/features/change-intelligence/MappingReviewActions";
import { MappingReviewHistory } from "@/features/change-intelligence/MappingReviewHistory";
import {
  describeSourceEntity,
  formatDateTime,
  provenanceLabel,
  proposedTarget,
  relationshipLabel,
  statusLabel,
  statusTone,
} from "@/features/change-intelligence/mappingReviewUtils";
import type {
  MappingDecisionHistoryEntry,
  MappingReviewDetailResponse,
  MappingReviewItem,
} from "@/types/changeIntelligence";

interface MappingReviewDetailProps {
  item: MappingReviewItem | null;
  history: MappingDecisionHistoryEntry[];
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  onActionCompleted: (detail: MappingReviewDetailResponse) => void;
  onClose: () => void;
}

function StatusBadge({
  status,
  stale,
}: {
  status: MappingReviewItem["status"];
  stale: boolean;
}) {
  const tone = statusTone(status, stale);
  return (
    <span className={`ci-status-badge ci-status-${tone}`} data-testid="detail-status-badge">
      {stale ? "Stale review · " : null}
      {statusLabel(status)}
    </span>
  );
}

export function MappingReviewDetail({
  item,
  history,
  loading,
  error,
  onRetry,
  onActionCompleted,
  onClose,
}: MappingReviewDetailProps) {
  if (!item && !loading && !error) {
    return (
      <section className="ci-detail-panel" data-testid="mapping-detail-empty">
        <h2>Mapping detail</h2>
        <p className="muted">Select a mapping to inspect evidence and take review actions.</p>
      </section>
    );
  }

  if (loading && !item) {
    return (
      <section className="ci-detail-panel" data-testid="mapping-detail-loading" aria-busy="true">
        <Spinner label="Loading mapping detail" />
      </section>
    );
  }

  if (error && !item) {
    return (
      <section className="ci-detail-panel" data-testid="mapping-detail-error">
        <h2>Mapping detail</h2>
        <p className="error-text">{error}</p>
        <button type="button" className="button" onClick={onRetry} data-testid="detail-retry">
          Retry
        </button>
      </section>
    );
  }

  if (!item) {
    return null;
  }

  const target = proposedTarget(item);
  const original = item.original_association;
  const awaitingConfirmation =
    item.status === "pending_review" ||
    item.status === "conflict_requiring_review" ||
    item.status === "unresolved";

  return (
    <section className="ci-detail-panel" data-testid="mapping-detail">
      <div className="ci-detail-header">
        <div>
          <p className="eyebrow">Mapping detail</p>
          <h2>{relationshipLabel(item.relationship_type)}</h2>
          <p className="muted" data-testid="detail-mapping-id">
            {item.mapping_id}
          </p>
        </div>
        <button type="button" className="button ghost" onClick={onClose} data-testid="detail-close">
          Close
        </button>
      </div>

      <div className="ci-detail-meta">
        <StatusBadge status={item.status} stale={item.source_changed_since_review} />
        <span className="ci-pill">{provenanceLabel(item)}</span>
        {item.source_changed_since_review ? (
          <span className="ci-status-badge ci-status-warning" data-testid="detail-stale-flag">
            Source evidence changed since review
          </span>
        ) : null}
      </div>

      {awaitingConfirmation ? (
        <p className="ci-awaiting-note" data-testid="detail-awaiting-note">
          This relationship is not confirmed. Downstream analysis must not treat the proposed
          target as human-approved.
        </p>
      ) : null}

      <div className="ci-evidence-grid">
        <article className="ci-evidence-card" data-testid="evidence-source">
          <h3>1. Original provider evidence</h3>
          <dl>
            <div>
              <dt>Source entity</dt>
              <dd>{describeSourceEntity(item)}</dd>
            </div>
            <div>
              <dt>Association status</dt>
              <dd>{original.status}</dd>
            </div>
            <div>
              <dt>Method</dt>
              <dd>{original.method ?? "—"}</dd>
            </div>
            <div>
              <dt>Explanation</dt>
              <dd>{original.explanation}</dd>
            </div>
            {original.candidate_source_ids.length ? (
              <div>
                <dt>Candidate source IDs</dt>
                <dd>{original.candidate_source_ids.join(", ")}</dd>
              </div>
            ) : null}
            {original.pull_request_references.length ? (
              <div>
                <dt>PR references</dt>
                <dd>
                  {original.pull_request_references.map((ref) => ref.task_id).join(", ")}
                </dd>
              </div>
            ) : null}
            {original.branch_references.length ? (
              <div>
                <dt>Branch references</dt>
                <dd>{original.branch_references.map((ref) => ref.task_id).join(", ")}</dd>
              </div>
            ) : null}
          </dl>
        </article>

        <article className="ci-evidence-card" data-testid="evidence-automatic">
          <h3>2. Automatic resolution</h3>
          <dl>
            <div>
              <dt>Automatic confirmed</dt>
              <dd>{item.automatic_confirmed ? "Yes" : "No"}</dd>
            </div>
            <div>
              <dt>Proposed / automatic target</dt>
              <dd>{target.label}</dd>
            </div>
            <div>
              <dt>Candidates</dt>
              <dd>
                {item.candidates.length === 0
                  ? "None"
                  : item.candidates.map((candidate) => (
                      <div key={candidate.candidate_id} className="ci-candidate-row">
                        <strong>{candidate.candidate_id}</strong>
                        <span>
                          {candidate.target_entity_type}: {candidate.target_entity_id ?? "—"}
                        </span>
                        <span className="muted">{candidate.explanation}</span>
                      </div>
                    ))}
              </dd>
            </div>
          </dl>
        </article>

        <article className="ci-evidence-card" data-testid="evidence-review">
          <h3>3. Current human review decision</h3>
          {item.current_override ? (
            <dl>
              <div>
                <dt>Reviewer</dt>
                <dd>
                  {item.current_override.reviewer.display_name} (
                  {item.current_override.reviewer.reviewer_id})
                </dd>
              </div>
              <div>
                <dt>Decided</dt>
                <dd>{formatDateTime(item.current_override.created_at)}</dd>
              </div>
              <div>
                <dt>Rationale</dt>
                <dd>{item.current_override.rationale}</dd>
              </div>
              <div>
                <dt>Override target</dt>
                <dd>
                  {item.current_override.target_entity_type}:{" "}
                  {item.current_override.target_entity_id}
                </dd>
              </div>
            </dl>
          ) : (
            <p className="muted">No human override is currently applied.</p>
          )}
        </article>

        <article className="ci-evidence-card" data-testid="evidence-effective">
          <h3>4. Effective relationship for analysis</h3>
          {item.source_changed_since_review &&
          (item.status === "confirmed_by_reviewer" ||
            item.status === "rejected_by_reviewer") ? (
            <p className="muted">
              Previous review is stale because source evidence changed. Reopen and re-review
              before treating any relationship as effective.
            </p>
          ) : item.status === "confirmed_by_reviewer" &&
            item.current_override?.target_entity_id ? (
            <p>
              Reviewer-confirmed: {item.current_override.target_entity_type}:{" "}
              {item.current_override.target_entity_id}
            </p>
          ) : item.status === "confirmed_automatically" && target.id ? (
            <p>
              Automatically confirmed: {target.type}: {target.id}
            </p>
          ) : item.status === "rejected_by_reviewer" ? (
            <p className="muted">Rejected — not available as a confirmed relationship.</p>
          ) : (
            <p className="muted">
              No confirmed effective relationship. Status remains {statusLabel(item.status)}.
            </p>
          )}
          <p className="muted ci-fingerprint" title={item.source_fingerprint}>
            Source fingerprint: {item.source_fingerprint.slice(0, 16)}…
          </p>
          <p className="muted">Updated {formatDateTime(item.updated_at)}</p>
        </article>
      </div>

      <MappingReviewActions item={item} onCompleted={onActionCompleted} />

      <div className="ci-history-section">
        <h3>Audit history</h3>
        {loading ? <Spinner size="sm" label="Refreshing history" /> : null}
        <MappingReviewHistory entries={history} />
      </div>
    </section>
  );
}
