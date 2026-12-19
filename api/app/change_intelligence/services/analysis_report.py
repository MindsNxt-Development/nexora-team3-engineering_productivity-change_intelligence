"""Module 12 report service.

The service accepts precomputed Module 1–11 results and stores an immutable
snapshot. It has no upstream service dependencies and cannot run a missing
stage.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from app.change_intelligence.analysis.report_content import (
    align_stage_executions,
    build_report_sections,
    default_stage_executions,
)
from app.change_intelligence.analysis.report_identity import (
    REPORT_LIMITATIONS,
    SCHEMA_VERSION,
    analysis_identity,
    build_stages,
    content_payload,
    evidence_document,
    make_analysis_id,
    make_content_hash,
    make_snapshot_id,
    report_completeness,
)
from app.change_intelligence.core.errors import (
    ChangeIntelligenceConflictError,
    ChangeIntelligenceNotFoundError,
    ChangeIntelligenceValidationError,
)
from app.change_intelligence.schemas.analysis_report import (
    PAGE_LIMIT_DEFAULT,
    PAGE_LIMIT_MAX,
    AnalysisReportPage,
    AnalysisReportRequest,
    AnalysisReportSnapshot,
    ReportComparison,
    ReportSection,
    ReportStageRecord,
    StageExecutionRecord,
)


class AnalysisReportStore(Protocol):
    def get(self, snapshot_id: str) -> AnalysisReportSnapshot | None: ...

    def get_by_identity(
        self, analysis_id: str, content_hash: str
    ) -> AnalysisReportSnapshot | None: ...

    def insert(self, snapshot: AnalysisReportSnapshot) -> None: ...

    def list_snapshots(
        self,
        *,
        repository_id: str,
        pull_request_number: int | None,
        limit: int,
        offset: int,
    ) -> tuple[int, list[AnalysisReportSnapshot]]: ...


class AnalysisReportService:
    def __init__(self, store: AnalysisReportStore) -> None:
        self._store = store

    def record(self, request: AnalysisReportRequest) -> AnalysisReportSnapshot:
        snapshot = _build_snapshot(request)
        existing = self._store.get_by_identity(snapshot.analysis_id, snapshot.content_hash)
        if existing is not None:
            return existing
        try:
            self._store.insert(snapshot)
        except ChangeIntelligenceConflictError:
            existing = self._store.get_by_identity(
                snapshot.analysis_id, snapshot.content_hash
            )
            if existing is None:
                raise
            return existing
        return snapshot

    def get(self, snapshot_id: str) -> AnalysisReportSnapshot:
        found = self._store.get(snapshot_id)
        if found is None:
            raise ChangeIntelligenceNotFoundError(
                "ci_report_snapshot_not_found",
                f"Analysis report snapshot {snapshot_id} was not found.",
            )
        return found

    def list_snapshots(
        self,
        *,
        repository_id: str,
        pull_request_number: int | None = None,
        limit: int = PAGE_LIMIT_DEFAULT,
        offset: int = 0,
    ) -> AnalysisReportPage:
        if limit < 1 or limit > PAGE_LIMIT_MAX:
            raise ChangeIntelligenceValidationError(
                "ci_report_page_limit",
                f"Page limit must be between 1 and {PAGE_LIMIT_MAX}.",
            )
        if offset < 0:
            raise ChangeIntelligenceValidationError(
                "ci_report_page_offset",
                "Page offset must be zero or greater.",
            )
        total, rows = self._store.list_snapshots(
            repository_id=repository_id,
            pull_request_number=pull_request_number,
            limit=limit,
            offset=offset,
        )
        return AnalysisReportPage(
            repository_id=repository_id,
            pull_request_number=pull_request_number,
            limit=limit,
            offset=offset,
            total=total,
            snapshots=rows,
        )

    def compare(self, left_snapshot_id: str, right_snapshot_id: str) -> ReportComparison:
        left = self.get(left_snapshot_id)
        right = self.get(right_snapshot_id)
        _require_same_subject(left, right)
        revision_changed = (
            left.base_revision != right.base_revision
            or left.head_revision != right.head_revision
        )
        content_differs = left.content_hash != right.content_hash
        analysis_changed = content_differs and not revision_changed
        changed_stages = _changed_stages(left, right)
        evidence_changed = bool(changed_stages)
        readiness_changed = "readiness" in changed_stages
        risk_changed = "risk" in changed_stages
        unchanged = not revision_changed and not content_differs
        return ReportComparison(
            left_snapshot_id=left.snapshot_id,
            right_snapshot_id=right.snapshot_id,
            repository_id=left.repository_id,
            pull_request_id=left.pull_request_id,
            pull_request_number=left.pull_request_number,
            task_id=left.task_id,
            revision_changed=revision_changed,
            analysis_changed=analysis_changed,
            content_differs=content_differs,
            unchanged=unchanged,
            evidence_changed=evidence_changed,
            readiness_changed=readiness_changed,
            risk_changed=risk_changed,
            left_base_revision=left.base_revision,
            right_base_revision=right.base_revision,
            left_head_revision=left.head_revision,
            right_head_revision=right.head_revision,
            changed_stages=changed_stages,
            summary=_comparison_summary(
                revision_changed=revision_changed,
                content_differs=content_differs,
                evidence_changed=evidence_changed,
                readiness_changed=readiness_changed,
                risk_changed=risk_changed,
                unchanged=unchanged,
                changed_stages=changed_stages,
            ),
        )


def _build_snapshot(request: AnalysisReportRequest) -> AnalysisReportSnapshot:
    generated_at = request.generated_at or datetime.now(UTC)
    if generated_at.tzinfo is None:
        raise ChangeIntelligenceValidationError(
            "ci_report_generated_at",
            "generated_at must be timezone-aware. It is report metadata and is not hashed.",
        )
    identity = analysis_identity(
        repository_id=request.repository_id,
        pull_request_id=request.pull_request_id,
        pull_request_number=request.pull_request_number,
        base_revision=request.base_revision,
        head_revision=request.head_revision,
        task_id=request.task_id,
    )
    stages = build_stages(
        {
            "context": request.context,
            "code_change": request.code_change,
            "impact": request.impact,
            "risk": request.risk,
            "tests": request.tests,
            "validation": request.validation,
            "readiness": request.readiness,
        },
        repository_id=request.repository_id,
        pull_request_id=request.pull_request_id,
        pull_request_number=request.pull_request_number,
        base_revision=request.base_revision,
        head_revision=request.head_revision,
    )
    executions = _execution_payload(request, stages)
    if request.report_sections is None:
        section_payload = build_report_sections(
            context=request.context,
            code_change=request.code_change,
            impact=request.impact,
            risk=request.risk,
            tests=request.tests,
            validation=request.validation,
            readiness=request.readiness,
            stages=stages,
            executions=executions,
        )
    else:
        section_payload = [
            evidence_document(section.model_dump(mode="json"))
            for section in request.report_sections
        ]
    execution_payload = [evidence_document(item) for item in executions]
    trace_payload = [
        evidence_document(item.model_dump(mode="json"))
        for item in _scope_assessment_traces(request)
    ]
    payload = content_payload(
        identity,
        stages,
        report_sections=section_payload,
        stage_executions=execution_payload,
        scope_assessment_traces=trace_payload,
    )
    analysis_id = make_analysis_id(identity)
    content_hash = make_content_hash(payload)
    readiness = next(stage for stage in stages if stage["name"] == "readiness")
    return AnalysisReportSnapshot(
        schema_version=SCHEMA_VERSION,
        snapshot_id=make_snapshot_id(analysis_id, content_hash),
        analysis_id=analysis_id,
        content_hash=content_hash,
        generated_at=generated_at,
        repository_id=request.repository_id,
        pull_request_id=request.pull_request_id,
        pull_request_number=request.pull_request_number,
        base_revision=request.base_revision,
        head_revision=request.head_revision,
        task_id=request.task_id,
        stages=[_stage_record(stage) for stage in stages],
        readiness_status=readiness["status"],
        completeness=report_completeness(stages),
        limitations=list(REPORT_LIMITATIONS),
        report_sections=[ReportSection.model_validate(item) for item in section_payload],
        stage_executions=[
            StageExecutionRecord.model_validate(item) for item in execution_payload
        ],
        scope_assessment_traces=_scope_assessment_traces(request),
    )


def _scope_assessment_traces(request: AnalysisReportRequest):
    impact = request.impact
    scope = None if impact is None else impact.scope
    semantic = None if scope is None else scope.semantic_scope
    if semantic is None:
        return []
    traces = []
    for item in semantic.requirements:
        if item.assessment_trace is not None:
            traces.append(item.assessment_trace)
    return traces


def _execution_payload(request: AnalysisReportRequest, stages: list[dict[str, object]]) -> list[dict[str, object]]:
    stage_dicts = [dict(stage) for stage in stages]
    if request.stage_executions is None:
        executions = default_stage_executions(stage_dicts)
    else:
        executions = [item.model_dump(mode="json") for item in request.stage_executions]
    return align_stage_executions(executions, stage_dicts)


def _stage_record(stage: dict[str, object]) -> ReportStageRecord:
    identity_status = str(stage["identity_status"])
    present = bool(stage["present"])
    return ReportStageRecord.model_validate(
        {
            **stage,
            "section_status": identity_status,
            "evidence_accepted": present and identity_status == "matched",
        }
    )


def _comparison_summary(
    *,
    revision_changed: bool,
    content_differs: bool,
    evidence_changed: bool,
    readiness_changed: bool,
    risk_changed: bool,
    unchanged: bool,
    changed_stages: list[str],
) -> str:
    if unchanged:
        return "Snapshots match. Revisions and stage evidence are unchanged."
    parts: list[str] = []
    if revision_changed:
        parts.append("Revisions differ.")
    if evidence_changed:
        parts.append("Evidence changed in " + ", ".join(changed_stages) + ".")
    if content_differs and not evidence_changed:
        parts.append("Persisted report content differs.")
    if readiness_changed:
        parts.append("Readiness evidence changed.")
    if risk_changed:
        parts.append("Risk evidence changed.")
    if revision_changed and evidence_changed:
        parts.append("The revision change does not hide the evidence change.")
    return " ".join(parts)


def _require_same_subject(
    left: AnalysisReportSnapshot, right: AnalysisReportSnapshot
) -> None:
    mismatches = []
    if left.repository_id != right.repository_id:
        mismatches.append("repository_id")
    if left.pull_request_id != right.pull_request_id:
        mismatches.append("pull_request_id")
    if left.pull_request_number != right.pull_request_number:
        mismatches.append("pull_request_number")
    if left.task_id != right.task_id:
        mismatches.append("task_id")
    if mismatches:
        fields = ", ".join(mismatches)
        raise ChangeIntelligenceValidationError(
            "ci_report_identity_mismatch",
            "Refusing to compare snapshots with different "
            f"{fields}. Revision differences are compared only for the same "
            "repository, pull request, and task.",
        )


def _changed_stages(
    left: AnalysisReportSnapshot, right: AnalysisReportSnapshot
) -> list[str]:
    right_by_name = {stage.name: stage for stage in right.stages}
    changed: list[str] = []
    for stage in left.stages:
        other = right_by_name.get(stage.name)
        if other is None:
            changed.append(stage.name)
            continue
        if (
            stage.evidence_digest != other.evidence_digest
            or stage.status != other.status
            or stage.identity_status != other.identity_status
            or stage.present != other.present
        ):
            changed.append(stage.name)
    return changed
