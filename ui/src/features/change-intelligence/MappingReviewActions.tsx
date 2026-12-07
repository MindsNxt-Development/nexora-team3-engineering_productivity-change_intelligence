import { useMemo, useState } from "react";

import { LoadingButtonContent } from "@/components/common/Loading";
import {
  DEFAULT_DEV_REVIEWER,
  canConfirm,
  canCorrect,
  canReject,
  canReopen,
  confirmableCandidates,
  createIdempotencyKey,
} from "@/features/change-intelligence/mappingReviewUtils";
import { ApiError } from "@/services/apiClient";
import * as mappingApi from "@/services/changeIntelligenceApi";
import type {
  MappingReviewDetailResponse,
  MappingReviewItem,
  MappingTargetEntityType,
  ReviewerIdentity,
} from "@/types/changeIntelligence";

type ActionKind = "confirm" | "reject" | "correct" | "reopen" | null;

interface MappingReviewActionsProps {
  item: MappingReviewItem;
  onCompleted: (detail: MappingReviewDetailResponse) => void;
}

export function MappingReviewActions({ item, onCompleted }: MappingReviewActionsProps) {
  const [activeAction, setActiveAction] = useState<ActionKind>(null);
  const [reviewer, setReviewer] = useState<ReviewerIdentity>(DEFAULT_DEV_REVIEWER);
  const [rationale, setRationale] = useState("");
  const [reopenReason, setReopenReason] = useState("");
  const [candidateId, setCandidateId] = useState("");
  const [targetType, setTargetType] = useState<MappingTargetEntityType>("task");
  const [targetId, setTargetId] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const candidates = useMemo(() => confirmableCandidates(item), [item]);

  function resetForm() {
    setRationale("");
    setReopenReason("");
    setCandidateId("");
    setTargetId("");
    setError(null);
  }

  function openAction(action: ActionKind) {
    resetForm();
    setSuccess(null);
    setActiveAction(action);
    if (action === "confirm" && candidates[0]) {
      setCandidateId(candidates[0].candidate_id);
    }
    if (action === "correct") {
      const preferred =
        item.relationship_type === "pull_request_task"
          ? "task"
          : item.relationship_type === "pull_request_project"
            ? "project"
            : item.relationship_type === "pull_request_repository"
              ? "repository"
              : item.relationship_type === "employee_task_assignment"
                ? "employee"
                : "task";
      setTargetType(preferred);
    }
  }

  async function submit() {
    if (submitting || !activeAction) {
      return;
    }
    if (!reviewer.reviewer_id.trim() || !reviewer.display_name.trim()) {
      setError("Reviewer ID and display name are required.");
      return;
    }
    if (!rationale.trim()) {
      setError("Rationale is required.");
      return;
    }
    if (activeAction === "confirm" && !candidateId) {
      setError("Select a candidate to confirm.");
      return;
    }
    if (activeAction === "correct" && !targetId.trim()) {
      setError("Correction requires a concrete target entity ID.");
      return;
    }
    if (activeAction === "reopen" && !reopenReason.trim()) {
      setError("Reopen reason is required.");
      return;
    }

    setSubmitting(true);
    setError(null);
    setSuccess(null);
    const idempotencyKey = createIdempotencyKey(activeAction);
    const reviewerPayload: ReviewerIdentity = {
      reviewer_id: reviewer.reviewer_id.trim(),
      display_name: reviewer.display_name.trim(),
      authenticity: "development_test",
    };

    try {
      let detail: MappingReviewDetailResponse;
      if (activeAction === "confirm") {
        detail = await mappingApi.confirmMappingReview(item.mapping_id, {
          reviewer: reviewerPayload,
          candidate_id: candidateId,
          rationale: rationale.trim(),
          expected_version: item.version,
          idempotency_key: idempotencyKey,
        });
      } else if (activeAction === "reject") {
        detail = await mappingApi.rejectMappingReview(item.mapping_id, {
          reviewer: reviewerPayload,
          rationale: rationale.trim(),
          candidate_id: candidateId || null,
          expected_version: item.version,
          idempotency_key: idempotencyKey,
        });
      } else if (activeAction === "correct") {
        detail = await mappingApi.correctMappingReview(item.mapping_id, {
          reviewer: reviewerPayload,
          target_entity_type: targetType,
          target_entity_id: targetId.trim(),
          rationale: rationale.trim(),
          expected_version: item.version,
          idempotency_key: idempotencyKey,
        });
      } else {
        detail = await mappingApi.reopenMappingReview(item.mapping_id, {
          reviewer: reviewerPayload,
          rationale: rationale.trim(),
          reopen_reason: reopenReason.trim(),
          expected_version: item.version,
          idempotency_key: idempotencyKey,
        });
      }
      setSuccess(`Mapping ${activeAction} succeeded.`);
      setActiveAction(null);
      resetForm();
      onCompleted(detail);
    } catch (err) {
      const message =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Review action failed.";
      setError(message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="ci-actions" data-testid="mapping-actions">
      <div className="ci-action-toolbar">
        {canConfirm(item) ? (
          <button
            type="button"
            className="button"
            data-testid="action-confirm"
            onClick={() => openAction("confirm")}
          >
            Confirm
          </button>
        ) : null}
        {canReject(item) ? (
          <button
            type="button"
            className="button ghost"
            data-testid="action-reject"
            onClick={() => openAction("reject")}
          >
            Reject
          </button>
        ) : null}
        {canCorrect(item) ? (
          <button
            type="button"
            className="button ghost"
            data-testid="action-correct"
            onClick={() => openAction("correct")}
          >
            Correct
          </button>
        ) : null}
        {canReopen(item) ? (
          <button
            type="button"
            className="button ghost"
            data-testid="action-reopen"
            onClick={() => openAction("reopen")}
          >
            Reopen
          </button>
        ) : null}
        {!canConfirm(item) && !canReject(item) && !canCorrect(item) && !canReopen(item) ? (
          <p className="muted" data-testid="actions-unavailable">
            No review actions are available for this mapping status.
          </p>
        ) : null}
      </div>

      {activeAction ? (
        <div className="ci-action-form" data-testid={`action-form-${activeAction}`}>
          <h3>
            {activeAction === "confirm"
              ? "Confirm mapping"
              : activeAction === "reject"
                ? "Reject mapping"
                : activeAction === "correct"
                  ? "Correct mapping"
                  : "Reopen mapping"}
          </h3>
          <p className="ci-dev-auth-banner" data-testid="dev-reviewer-banner">
            Reviewer identity uses the development_test contract only. This is not product
            authentication.
          </p>
          <label className="field">
            <span>Reviewer ID</span>
            <input
              data-testid="reviewer-id-input"
              value={reviewer.reviewer_id}
              onChange={(event) =>
                setReviewer((current) => ({ ...current, reviewer_id: event.target.value }))
              }
            />
          </label>
          <label className="field">
            <span>Display name</span>
            <input
              data-testid="reviewer-name-input"
              value={reviewer.display_name}
              onChange={(event) =>
                setReviewer((current) => ({ ...current, display_name: event.target.value }))
              }
            />
          </label>
          {activeAction === "confirm" ? (
            <label className="field">
              <span>Candidate</span>
              <select
                data-testid="candidate-select"
                value={candidateId}
                onChange={(event) => setCandidateId(event.target.value)}
              >
                <option value="">Select candidate</option>
                {candidates.map((candidate) => (
                  <option key={candidate.candidate_id} value={candidate.candidate_id}>
                    {candidate.target_entity_type}: {candidate.target_entity_id}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {activeAction === "correct" ? (
            <>
              <label className="field">
                <span>Target type</span>
                <select
                  data-testid="correct-target-type"
                  value={targetType}
                  onChange={(event) =>
                    setTargetType(event.target.value as MappingTargetEntityType)
                  }
                >
                  <option value="task">Task</option>
                  <option value="project">Project</option>
                  <option value="repository">Repository</option>
                  <option value="employee">Employee</option>
                </select>
              </label>
              <label className="field">
                <span>Target entity ID</span>
                <input
                  data-testid="correct-target-id"
                  value={targetId}
                  onChange={(event) => setTargetId(event.target.value)}
                />
              </label>
            </>
          ) : null}
          <label className="field">
            <span>Rationale</span>
            <textarea
              data-testid="rationale-input"
              rows={3}
              value={rationale}
              onChange={(event) => setRationale(event.target.value)}
            />
          </label>
          {activeAction === "reopen" ? (
            <label className="field">
              <span>Reopen reason</span>
              <textarea
                data-testid="reopen-reason-input"
                rows={2}
                value={reopenReason}
                onChange={(event) => setReopenReason(event.target.value)}
              />
            </label>
          ) : null}
          {error ? (
            <p className="error-text" data-testid="action-error">
              {error}
            </p>
          ) : null}
          <div className="ci-action-form-buttons">
            <button
              type="button"
              className="button"
              data-testid="action-submit"
              disabled={submitting}
              onClick={() => void submit()}
            >
              <LoadingButtonContent loading={submitting} loadingLabel="Submitting">
                Submit {activeAction}
              </LoadingButtonContent>
            </button>
            <button
              type="button"
              className="button ghost"
              data-testid="action-cancel"
              disabled={submitting}
              onClick={() => {
                setActiveAction(null);
                resetForm();
              }}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      {success ? (
        <p className="ci-success-text" data-testid="action-success">
          {success}
        </p>
      ) : null}
    </section>
  );
}
