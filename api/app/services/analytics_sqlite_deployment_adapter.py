"""Phase 7.1/7.2 — adapt persisted workflow runs to NormalizedDeploymentEvent.

Reuses ``DeploymentService._normalize_run``, ``normalize_deployment_status``,
and date-range membership rules. Does not reinterpret success/failure,
environment, component, or branch eligibility.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.core.deployment_workflows import DeploymentWorkflowConfig
from app.db.models import WorkflowRun
from app.schemas.deployments import DeploymentCompleteness, NormalizedDeploymentEvent
from app.services.analytics_service import ensure_utc
from app.services.deployment_service import DeploymentCollectionResult, DeploymentService

if TYPE_CHECKING:
    from app.services.analytics_sqlite_provider import SqliteDeploymentQueryResult


def workflow_run_to_github_payload(row: WorkflowRun) -> dict[str, Any]:
    """Project a persisted ``WorkflowRun`` into the GitHub Actions run shape.

    Field names match what ``DeploymentService._normalize_run`` already consumes
    from live ``list_workflow_runs`` payloads.
    """
    return {
        "id": row.github_run_id,
        "workflow_id": row.github_workflow_id,
        "run_number": row.run_number,
        "run_attempt": row.run_attempt,
        "head_sha": row.head_sha,
        "head_branch": row.head_branch,
        "status": row.status,
        "conclusion": row.conclusion,
        "name": row.name,
        "path": row.path,
        "html_url": row.html_url,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "run_started_at": row.run_started_at.isoformat() if row.run_started_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }


def match_workflow_for_run(
    row: WorkflowRun,
    workflows: list[DeploymentWorkflowConfig],
) -> DeploymentWorkflowConfig | None:
    """Map a run to a DORA-eligible workflow config by path/filename (Phase 4 rules)."""
    path = (row.path or "").strip()
    by_path = {wf.workflow_path: wf for wf in workflows}
    if path in by_path:
        return by_path[path]
    for workflow in workflows:
        if path.endswith(workflow.workflow_filename) or path == workflow.workflow_filename:
            return workflow
    return None


def normalize_workflow_run(
    row: WorkflowRun,
    *,
    workflow: DeploymentWorkflowConfig,
    owner: str,
    repo: str,
) -> NormalizedDeploymentEvent | None:
    """Normalize one persisted run with the exact live ``_normalize_run`` rules."""
    payload = workflow_run_to_github_payload(row)
    return DeploymentService._normalize_run(payload, workflow, owner, repo)


def collect_normalized_deployments_from_runs(
    runs: list[WorkflowRun],
    *,
    workflows: list[DeploymentWorkflowConfig],
    owner: str,
    repo: str,
    range_from: datetime | None = None,
    range_to: datetime | None = None,
    status: str | None = None,
) -> list[NormalizedDeploymentEvent]:
    """Normalize and optionally filter runs using live membership rules."""
    events: list[NormalizedDeploymentEvent] = []
    for row in runs:
        workflow = match_workflow_for_run(row, workflows)
        if workflow is None:
            continue
        event = normalize_workflow_run(
            row,
            workflow=workflow,
            owner=owner,
            repo=repo,
        )
        if event is None:
            continue
        if status is not None and event.status != status:
            continue
        if range_from is not None and range_to is not None:
            if not DeploymentService._in_date_range(event, range_from, range_to):
                continue
        elif range_from is not None or range_to is not None:
            # Partial bounds: mirror effective-time checks without requiring both.
            from app.services.deployment_service import deployment_effective_at

            stamp = deployment_effective_at(event)
            if stamp is not None:
                stamp = ensure_utc(stamp)
                if range_from is not None and stamp < ensure_utc(range_from):
                    continue
                if range_to is not None and stamp >= ensure_utc(range_to):
                    continue
        events.append(event)
    return events


def sqlite_query_to_deployment_collection(
    result: SqliteDeploymentQueryResult,
    *,
    environment: str | None = "production",
) -> DeploymentCollectionResult:
    """Map provider output to the live ``DeploymentCollectionResult`` shape.

    Completeness mirrors sync freshness: incomplete/missing SQLite history must
    not be reported as a complete production sample. No GitHub fallback.
    """
    notes = list(result.notes)
    sync = result.sync_status
    sync_complete = (
        sync is not None
        and sync.completeness == "complete"
        and not sync.cursor_incomplete
    )
    # Production sample is complete only when configured, sync is complete, and
    # we are not in a catalogue-miss / empty-unknown state.
    production_complete = (
        result.configured
        and sync_complete
        and not result.data_incomplete
        and not result.data_missing
    )
    if result.configured and result.data_missing and sync_complete:
        # Complete sync with zero matching runs is a valid empty history.
        production_complete = True
        notes.append(
            "SQLite workflow_runs sync is complete but no matching runs were found "
            "for the requested window."
        )
    if result.configured and not sync_complete:
        notes.append(
            "SQLite workflow_runs sync is incomplete or stale; production DORA "
            "metrics that depend on deployment history are not sample-complete."
        )

    prod_workflows = [
        w for w in result.eligible_workflows if w.environment == (environment or "production")
    ]
    attempted = len(prod_workflows) if result.configured else 0
    succeeded = attempted if production_complete and result.configured else (
        attempted if result.configured and result.events else 0
    )
    # If configured but sync failed/partial, treat as retrieval not fully succeeded.
    retrieval_succeeded = bool(result.configured and production_complete)

    completeness = DeploymentCompleteness(
        sample_complete=production_complete,
        production_sample_complete=production_complete,
        development_sample_complete=True,  # production-only fetch path
        timestamp_classification_complete=True,  # refined later by metrics service
        unclassifiable_production_events=0,
        workflows_attempted=attempted,
        workflows_succeeded=succeeded if retrieval_succeeded else 0,
        workflows_failed=0 if retrieval_succeeded else (1 if result.configured else 0),
        workflows_not_found=0,
        production_workflows_attempted=attempted,
        production_workflows_succeeded=succeeded if retrieval_succeeded else 0,
        production_workflows_failed=(
            0 if retrieval_succeeded else (1 if result.configured else 0)
        ),
        production_workflows_not_found=0,
        development_workflows_attempted=0,
        development_workflows_succeeded=0,
        development_workflows_failed=0,
        development_workflows_not_found=0,
        notes=notes,
    )

    return DeploymentCollectionResult(
        configured=result.configured,
        configuration_message=result.configuration_message,
        events=list(result.events),
        completeness=completeness,
        truncated=bool(result.data_incomplete and not production_complete),
        truncation_notes=[n for n in notes if "partial" in n.lower() or "incomplete" in n.lower()],
        warnings=notes,
        requests_used=0,
        retrieval_succeeded=retrieval_succeeded,
        permission_error=None,
    )
