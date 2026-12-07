import type { MappingDecisionHistoryEntry } from "@/types/changeIntelligence";
import { formatDateTime, statusLabel } from "@/features/change-intelligence/mappingReviewUtils";

interface MappingReviewHistoryProps {
  entries: MappingDecisionHistoryEntry[];
}

export function MappingReviewHistory({ entries }: MappingReviewHistoryProps) {
  if (entries.length === 0) {
    return (
      <p className="muted" data-testid="mapping-history-empty">
        No decision history yet.
      </p>
    );
  }

  const chronological = [...entries].sort(
    (a, b) =>
      new Date(a.decision.decided_at).getTime() - new Date(b.decision.decided_at).getTime(),
  );

  return (
    <ol className="ci-history-list" data-testid="mapping-history-list">
      {chronological.map((entry) => {
        const decision = entry.decision;
        return (
          <li key={decision.decision_id} className="ci-history-item">
            <div className="ci-history-item-head">
              <strong className="ci-history-action">{decision.action}</strong>
              <span className="muted">{formatDateTime(decision.decided_at)}</span>
            </div>
            <p className="ci-history-status">
              {decision.previous_status ? statusLabel(decision.previous_status) : "—"}
              {" → "}
              {statusLabel(decision.new_status)}
            </p>
            {decision.reviewer ? (
              <p className="muted">
                Reviewer: {decision.reviewer.display_name} ({decision.reviewer.reviewer_id})
              </p>
            ) : (
              <p className="muted">System decision</p>
            )}
            {decision.rationale ? <p>{decision.rationale}</p> : null}
            {decision.reopen_reason ? (
              <p className="muted">Reopen reason: {decision.reopen_reason}</p>
            ) : null}
            {decision.corrected_target_entity_id ? (
              <p className="muted">
                Corrected to {decision.corrected_target_entity_type}:{" "}
                {decision.corrected_target_entity_id}
              </p>
            ) : null}
            {entry.previous_override?.target_entity_id || entry.new_override?.target_entity_id ? (
              <p className="muted">
                Override: {entry.previous_override?.target_entity_id ?? "—"} →{" "}
                {entry.new_override?.target_entity_id ?? "—"}
              </p>
            ) : null}
            <p className="ci-fingerprint muted" title={decision.source_fingerprint}>
              Fingerprint: {decision.source_fingerprint.slice(0, 12)}…
            </p>
          </li>
        );
      })}
    </ol>
  );
}
