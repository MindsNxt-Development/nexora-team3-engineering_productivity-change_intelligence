"""Module 12 report identity, immutability, pagination, and comparison."""

from __future__ import annotations

import inspect
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.change_intelligence.analysis.report_identity import (
    ReportIdentityError,
    analysis_identity,
    build_stages,
    canonical_json,
    content_payload,
    make_analysis_id,
)
from app.change_intelligence.api.dependencies import create_analysis_report_service
from app.change_intelligence.api.router import router
from app.change_intelligence.core.errors import (
    ChangeIntelligenceConflictError,
    ChangeIntelligenceValidationError,
)
from app.change_intelligence.persistence.memory_analysis_report_store import (
    InMemoryAnalysisReportStore,
)
from app.change_intelligence.persistence.models import _reject_snapshot_mutation
from app.change_intelligence.persistence.report_database import (
    MODULE12_TEST_DATABASE,
    Module12DatabaseTargetError,
    assert_maintenance_database,
    assert_may_drop_owned_test_database,
    assert_safe_module12_target,
    refuse_existing_test_database,
    url_for_database,
)
from app.change_intelligence.schemas.analysis import CodeChangeAnalysisResponse
from app.change_intelligence.schemas.context import (
    AnalysisContext,
    BranchContext,
    PullRequestContext,
    RepositoryContext,
)
from app.change_intelligence.schemas.repository_impact import UnifiedImpactAnalysisResult
from app.change_intelligence.schemas.risk import ChangeRiskAssessment
from app.change_intelligence.schemas.test_pipeline import TestRecommendationPipelineResult
from app.change_intelligence.schemas.validation_evidence import ValidationEvidenceResult
from app.change_intelligence.schemas.analysis_report import AnalysisReportRequest
from app.change_intelligence.schemas.readiness import (
    ReadinessDecisionResult,
    ReadinessPolicy,
    ReadinessStatus,
)
from app.change_intelligence.services.analysis_report import AnalysisReportService

API_ROOT = Path(__file__).resolve().parents[3]
MIGRATION = (
    API_ROOT
    / "app"
    / "change_intelligence"
    / "persistence"
    / "alembic"
    / "versions"
    / "20260305_0002_ci_analysis_report_snapshots.py"
)
BASE = "a" * 40
HEAD = "b" * 40
OTHER_HEAD = "c" * 40


def _bind(request: AnalysisReportRequest, **fields: object) -> AnalysisReportRequest:
    values = {name: getattr(request, name) for name in AnalysisReportRequest.model_fields}
    values.update(fields)
    return AnalysisReportRequest.model_construct(**values)


def _request(**overrides: object) -> AnalysisReportRequest:
    payload: dict[str, object] = {
        "repository_id": "repo-a",
        "pull_request_id": "pr-1",
        "pull_request_number": 7,
        "base_revision": BASE,
        "head_revision": HEAD,
        "task_id": "task-1",
        "generated_at": datetime(2026, 3, 1, 12, 0, tzinfo=UTC),
    }
    payload.update(overrides)
    return AnalysisReportRequest.model_validate(payload)


def _readiness(
    status: ReadinessStatus,
    repository_id: str = "repo-a",
    *,
    base: str = BASE,
    head: str = HEAD,
) -> ReadinessDecisionResult:
    return ReadinessDecisionResult(
        decision_id=f"decision-{status.value}-{head[:8]}",
        repository_id=repository_id,
        pull_request_number=7,
        base_revision=base,
        head_revision=head,
        task_id="task-1",
        status=status,
        summary="Readiness from a supplied Module 11 result.",
        explanation="The report service did not recompute this decision.",
        policy=ReadinessPolicy(),
    )


def _impact(base: str | None, head: str | None, marker: str = "impact-1") -> UnifiedImpactAnalysisResult:
    return UnifiedImpactAnalysisResult.model_construct(
        repository_id="repo-a",
        pull_request_id="pr-1",
        pull_request_number=7,
        base_revision=base,
        head_revision=head,
        analysis_id=marker,
    )


def _pipeline(revision: str | None, base: str | None = BASE) -> TestRecommendationPipelineResult:
    return TestRecommendationPipelineResult.model_construct(
        repository_id="repo-a",
        base_revision=base,
        revision=revision,
        result_id="pipe-1",
        explanation="Supplied Module 9 result.",
    )


def _validation(revision: str | None, base: str | None = BASE) -> ValidationEvidenceResult:
    return ValidationEvidenceResult.model_construct(
        repository_id="repo-a",
        revision=revision,
        base_revision=base,
        result_id="val-1",
        explanation="Supplied Module 10 result.",
    )


def _risk(
    head: str | None,
    base: str | None = BASE,
    marker: str = "risk-a",
) -> ChangeRiskAssessment:
    return ChangeRiskAssessment.model_construct(
        repository_id="repo-a",
        pull_request_id="pr-1",
        pull_request_number=7,
        base_revision=base,
        head_revision=head,
        assessment_id=marker,
        explanation=marker,
    )


def _context(head_sha: str, base_sha: str = "c" * 40) -> AnalysisContext:
    return AnalysisContext.model_construct(
        repository=RepositoryContext.model_construct(repository_id="repo-a", name="repo"),
        pull_request=PullRequestContext.model_construct(
            pull_request_id="pr-1",
            repository_id="repo-a",
            number=7,
            title="Change",
            state="open",
            base_branch="main",
            head_branch="feature",
        ),
        head_branch=BranchContext.model_construct(
            repository_id="repo-a", name="feature", commit_sha=head_sha
        ),
        base_branch=BranchContext.model_construct(
            repository_id="repo-a", name="main", commit_sha=base_sha
        ),
    )


def _code_change() -> CodeChangeAnalysisResponse:
    return CodeChangeAnalysisResponse.model_construct(
        repository_id="repo-a",
        pull_request_id="pr-1",
        pull_request_number=7,
    )


def _named(snapshot, name: str):
    return next(stage for stage in snapshot.stages if stage.name == name)


def _service() -> AnalysisReportService:
    return AnalysisReportService(InMemoryAnalysisReportStore())


def test_canonical_analysis_identity_excludes_generated_at() -> None:
    identity = analysis_identity(
        repository_id="repo-a",
        pull_request_id="pr-1",
        pull_request_number=7,
        base_revision=BASE,
        head_revision=HEAD,
        task_id=None,
    )
    assert canonical_json(identity) == (
        '{"base_revision":"'
        + BASE
        + '","head_revision":"'
        + HEAD
        + '","pull_request_id":"pr-1","pull_request_number":7,'
        + '"repository_id":"repo-a","schema_version":"12.0","task_id":null}'
    )
    with pytest.raises(ReportIdentityError, match="generated_at"):
        canonical_json({**identity, "generated_at": "2026-03-05T00:00:00Z"})


def test_content_hash_payload_lists_every_stage_without_generated_at() -> None:
    identity = analysis_identity(
        repository_id="repo-a",
        pull_request_id=None,
        pull_request_number=None,
        base_revision=BASE,
        head_revision=HEAD,
        task_id=None,
    )
    stages = build_stages(
        {},
        repository_id="repo-a",
        pull_request_id=None,
        pull_request_number=None,
        base_revision=BASE,
        head_revision=HEAD,
    )
    encoded = canonical_json(content_payload(identity, stages))
    assert "generated_at" not in encoded
    assert '"report_sections":[]' in encoded
    assert '"stage_executions":[]' in encoded
    assert encoded.count('"present":false') == 7
    assert '"identity_status":"not_supplied"' in encoded
    assert [stage["module"] for stage in stages] == [
        "1-3",
        "4-6",
        "7",
        "8",
        "9",
        "10",
        "11",
    ]


def test_retry_returns_existing_snapshot_when_only_generated_at_changes() -> None:
    service = _service()
    first = service.record(_request())
    second = service.record(
        _request(generated_at=datetime(2026, 4, 1, 8, 30, tzinfo=UTC))
    )
    assert second.snapshot_id == first.snapshot_id
    assert second.analysis_id == first.analysis_id
    assert second.content_hash == first.content_hash
    assert second.generated_at == first.generated_at
    assert second.generated_at == datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def test_changed_upstream_evidence_creates_a_new_snapshot() -> None:
    service = _service()
    ready = service.record(_request(readiness=_readiness(ReadinessStatus.READY)))
    blocked = service.record(
        _request(
            readiness=_readiness(ReadinessStatus.NOT_READY),
            generated_at=datetime(2026, 4, 1, tzinfo=UTC),
        )
    )
    assert blocked.snapshot_id != ready.snapshot_id
    assert blocked.analysis_id == ready.analysis_id
    assert blocked.content_hash != ready.content_hash
    page = service.list_snapshots(repository_id="repo-a")
    assert page.total == 2
    assert {item.snapshot_id for item in page.snapshots} == {
        ready.snapshot_id,
        blocked.snapshot_id,
    }


def test_new_revision_is_a_different_analysis() -> None:
    service = _service()
    original = service.record(_request())
    revised = service.record(_request(head_revision=OTHER_HEAD))
    assert revised.analysis_id != original.analysis_id
    assert make_analysis_id(
        analysis_identity(
            repository_id="repo-a",
            pull_request_id="pr-1",
            pull_request_number=7,
            base_revision=BASE,
            head_revision=HEAD,
            task_id="task-1",
        )
    ) == original.analysis_id


def test_repository_mismatch_is_recorded_and_not_executed() -> None:
    service = _service()
    snapshot = service.record(
        _request(readiness=_readiness(ReadinessStatus.READY, repository_id="other-repo"))
    )
    readiness = next(stage for stage in snapshot.stages if stage.name == "readiness")
    assert readiness.present is True
    assert readiness.identity_status == "repository_mismatch"
    assert readiness.status == "identity_mismatch"
    assert snapshot.readiness_status == "identity_mismatch"


def test_request_rejects_automatic_stage_execution() -> None:
    with pytest.raises(ValidationError):
        AnalysisReportRequest.model_validate(
            {
                "repository_id": "repo-a",
                "base_revision": BASE,
                "head_revision": HEAD,
                "run_missing_stages": True,
            }
        )
    source = inspect.getsource(
        __import__(
            "app.change_intelligence.services.analysis_report",
            fromlist=["analysis_report"],
        )
    )
    assert "run_missing_stages" not in source
    assert "ReadinessDecisionService" not in source
    assert "RepositoryImpactService" not in source


def test_pagination_is_bounded_and_deterministic() -> None:
    service = _service()
    shared = datetime(2026, 1, 1, tzinfo=UTC)
    later = datetime(2026, 2, 1, tzinfo=UTC)
    created = [
        service.record(_request(head_revision="h1", generated_at=shared)),
        service.record(_request(head_revision="h2", generated_at=shared)),
        service.record(_request(head_revision="h3", generated_at=later)),
    ]
    service.record(
        _request(pull_request_number=8, head_revision="h4", generated_at=later)
    )
    ordered = sorted(created, key=lambda item: item.snapshot_id)
    ordered.sort(key=lambda item: item.generated_at, reverse=True)
    page = service.list_snapshots(repository_id="repo-a", pull_request_number=7, limit=2)
    assert page.total == 3
    assert [item.snapshot_id for item in page.snapshots] == [
        item.snapshot_id for item in ordered[:2]
    ]
    second = service.list_snapshots(
        repository_id="repo-a", pull_request_number=7, limit=2, offset=2
    )
    assert [item.snapshot_id for item in second.snapshots] == [ordered[2].snapshot_id]
    with pytest.raises(ChangeIntelligenceValidationError) as exc:
        service.list_snapshots(repository_id="repo-a", limit=101)
    assert exc.value.code == "ci_report_page_limit"


def test_comparison_separates_revision_changes_from_analysis_changes() -> None:
    service = _service()
    left = service.record(_request(readiness=_readiness(ReadinessStatus.READY)))
    same = service.record(
        _request(
            readiness=_readiness(ReadinessStatus.READY),
            generated_at=datetime(2026, 5, 1, tzinfo=UTC),
        )
    )
    unchanged = service.compare(left.snapshot_id, same.snapshot_id)
    assert unchanged.unchanged is True
    assert unchanged.revision_changed is False
    assert unchanged.analysis_changed is False
    assert unchanged.evidence_changed is False
    assert unchanged.readiness_changed is False
    assert unchanged.risk_changed is False
    assert "Snapshots match" in unchanged.summary

    revised = service.record(_request(head_revision=OTHER_HEAD))
    revision = service.compare(service.record(_request()).snapshot_id, revised.snapshot_id)
    assert revision.revision_changed is True
    assert revision.analysis_changed is False
    assert revision.evidence_changed is False
    assert revision.content_differs is True
    assert revision.changed_stages == []
    assert "Readiness evidence changed" not in revision.summary

    blocked = service.record(_request(readiness=_readiness(ReadinessStatus.NOT_READY)))
    analysis = service.compare(left.snapshot_id, blocked.snapshot_id)
    assert analysis.revision_changed is False
    assert analysis.analysis_changed is True
    assert analysis.evidence_changed is True
    assert analysis.readiness_changed is True
    assert analysis.risk_changed is False
    assert analysis.content_differs is True
    assert analysis.changed_stages == ["readiness"]
    assert "Readiness evidence changed." in analysis.summary


def test_comparison_refuses_different_repository_or_pull_request() -> None:
    service = _service()
    left = service.record(_request())
    other_repo = service.record(_request(repository_id="repo-b"))
    other_pr = service.record(_request(pull_request_number=9, pull_request_id="pr-9"))
    with pytest.raises(ChangeIntelligenceValidationError) as repo_error:
        service.compare(left.snapshot_id, other_repo.snapshot_id)
    assert repo_error.value.code == "ci_report_identity_mismatch"
    with pytest.raises(ChangeIntelligenceValidationError) as pr_error:
        service.compare(left.snapshot_id, other_pr.snapshot_id)
    assert "pull_request_number" in pr_error.value.message
    assert "pull_request_id" in pr_error.value.message


def test_revision_identity_rejects_older_or_missing_revisions() -> None:
    service = _service()
    older = "f" * 40

    impact = service.record(_bind(_request(), impact=_impact(older, older)))
    impact_stage = _named(impact, "impact")
    assert impact_stage.identity_status == "revision_mismatch"
    assert impact_stage.section_status == "revision_mismatch"
    assert impact_stage.status == "identity_mismatch"
    assert impact_stage.evidence_accepted is False
    assert impact.completeness == "incomplete"

    tests = service.record(_bind(_request(), tests=_pipeline(older)))
    assert _named(tests, "tests").identity_status == "revision_mismatch"
    assert _named(tests, "tests").evidence_accepted is False
    assert tests.completeness == "incomplete"

    validation = service.record(_bind(_request(), validation=_validation(older)))
    assert _named(validation, "validation").identity_status == "revision_mismatch"
    assert validation.completeness == "incomplete"

    readiness = service.record(
        _request(readiness=_readiness(ReadinessStatus.READY, base=older, head=older))
    )
    assert _named(readiness, "readiness").identity_status == "revision_mismatch"
    assert readiness.readiness_status == "identity_mismatch"
    assert readiness.completeness == "incomplete"

    context = service.record(_bind(_request(), context=_context(older)))
    assert _named(context, "context").identity_status == "revision_mismatch"
    assert context.completeness == "incomplete"

    missing_impact = service.record(
        _bind(_request(), impact=_impact(None, HEAD, "impact-missing"))
    )
    assert _named(missing_impact, "impact").identity_status == "revision_unverifiable"
    assert missing_impact.completeness == "incomplete"

    missing_risk = service.record(_bind(_request(), risk=_risk(None, None, "risk-missing")))
    assert _named(missing_risk, "risk").identity_status == "revision_unverifiable"
    assert _named(missing_risk, "risk").evidence_accepted is False

    code = service.record(_bind(_request(), code_change=_code_change()))
    code_stage = _named(code, "code_change")
    assert code_stage.identity_status == "revision_unverifiable"
    assert code_stage.section_status == "revision_unverifiable"
    assert code_stage.evidence_accepted is False
    assert code.completeness == "incomplete"

    matched = service.record(_bind(_request(), impact=_impact(BASE, HEAD, "impact-match")))
    matched_stage = _named(matched, "impact")
    assert matched_stage.identity_status == "matched"
    assert matched_stage.section_status == "matched"
    assert matched_stage.evidence_accepted is True
    assert matched.completeness == "partial"

    same_head_other_base_tip = service.record(
        _bind(_request(), context=_context(HEAD, base_sha="d" * 40))
    )
    assert _named(same_head_other_base_tip, "context").identity_status == "matched"
    assert same_head_other_base_tip.completeness == "partial"

    validation_without_base = service.record(
        _bind(_request(), validation=_validation(HEAD, base=None))
    )
    assert _named(validation_without_base, "validation").identity_status == "matched"
    assert _named(validation_without_base, "validation").evidence_accepted is True


def test_comparison_reports_evidence_changes_independently_of_revisions() -> None:
    service = _service()
    ready = service.record(_request(readiness=_readiness(ReadinessStatus.READY)))
    blocked = service.record(_request(readiness=_readiness(ReadinessStatus.NOT_READY)))
    readiness_only = service.compare(ready.snapshot_id, blocked.snapshot_id)
    assert readiness_only.revision_changed is False
    assert readiness_only.analysis_changed is True
    assert readiness_only.evidence_changed is True
    assert readiness_only.readiness_changed is True
    assert readiness_only.risk_changed is False

    low = service.record(_bind(_request(), risk=_risk(HEAD, marker="low")))
    high = service.record(_bind(_request(), risk=_risk(HEAD, marker="high")))
    risk_only = service.compare(low.snapshot_id, high.snapshot_id)
    assert risk_only.revision_changed is False
    assert risk_only.evidence_changed is True
    assert risk_only.risk_changed is True
    assert risk_only.readiness_changed is False
    assert risk_only.changed_stages == ["risk"]

    moved_readiness = service.record(
        _request(
            head_revision=OTHER_HEAD,
            readiness=_readiness(ReadinessStatus.NOT_READY, head=OTHER_HEAD),
        )
    )
    both = service.compare(ready.snapshot_id, moved_readiness.snapshot_id)
    assert both.revision_changed is True
    assert both.analysis_changed is False
    assert both.evidence_changed is True
    assert both.readiness_changed is True
    assert "does not hide the evidence change" in both.summary
    assert "Readiness evidence changed." in both.summary

    moved_risk = service.record(
        _bind(
            _request(head_revision=OTHER_HEAD),
            risk=_risk(OTHER_HEAD, marker="moved"),
        )
    )
    risk_and_revision = service.compare(low.snapshot_id, moved_risk.snapshot_id)
    assert risk_and_revision.revision_changed is True
    assert risk_and_revision.analysis_changed is False
    assert risk_and_revision.evidence_changed is True
    assert risk_and_revision.risk_changed is True
    assert risk_and_revision.readiness_changed is False
    assert "Risk evidence changed." in risk_and_revision.summary

    impact_a = service.record(_bind(_request(), impact=_impact(BASE, HEAD, "impact-a")))
    impact_b = service.record(_bind(_request(), impact=_impact(BASE, HEAD, "impact-b")))
    other_stage = service.compare(impact_a.snapshot_id, impact_b.snapshot_id)
    assert other_stage.changed_stages == ["impact"]
    assert other_stage.evidence_changed is True
    assert other_stage.readiness_changed is False
    assert other_stage.risk_changed is False
    assert other_stage.revision_changed is False
    assert other_stage.analysis_changed is True


def test_database_ownership_refuses_existing_or_unexpected_targets() -> None:
    with pytest.raises(Module12DatabaseTargetError, match="already exists"):
        refuse_existing_test_database(connected_database="postgres", exists=True)
    with pytest.raises(Module12DatabaseTargetError, match="did not create"):
        assert_may_drop_owned_test_database(
            connected_database="postgres",
            database_name=MODULE12_TEST_DATABASE,
            owned=False,
        )
    with pytest.raises(Module12DatabaseTargetError, match="nexora_ci"):
        assert_may_drop_owned_test_database(
            connected_database="postgres",
            database_name="nexora_ci",
            owned=True,
        )
    with pytest.raises(Module12DatabaseTargetError, match="template1"):
        assert_maintenance_database("template1")
    with pytest.raises(Module12DatabaseTargetError, match="other_db"):
        assert_safe_module12_target(
            "postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:5433/other_db"
        )
    refuse_existing_test_database(connected_database="postgres", exists=False)
    assert_may_drop_owned_test_database(
        connected_database="postgres",
        database_name=MODULE12_TEST_DATABASE,
        owned=True,
    )


def test_application_store_rejects_update_and_delete() -> None:
    store = InMemoryAnalysisReportStore()
    service = AnalysisReportService(store)
    service.record(_request())
    with pytest.raises(ChangeIntelligenceConflictError) as updated:
        store.update("snapshot")
    with pytest.raises(ChangeIntelligenceConflictError) as deleted:
        store.delete("snapshot")
    assert updated.value.code == "ci_report_snapshot_immutable"
    assert deleted.value.code == "ci_report_snapshot_immutable"
    with pytest.raises(ChangeIntelligenceConflictError):
        _reject_snapshot_mutation(None, None, None)


def test_module12_has_no_public_route_and_downgrade_is_scoped() -> None:
    paths = [getattr(route, "path", "") for route in router.routes]
    assert not any(
        "report" in path or "snapshot" in path or "module-12" in path or "module12" in path
        for path in paths
    )
    service = create_analysis_report_service()
    assert type(service).__name__ == "AnalysisReportService"
    downgrade = MIGRATION.read_text(encoding="utf-8").split("def downgrade", 1)[1]
    assert "ci_analysis_report_snapshots" in downgrade
    assert "ci_m12_snapshots_immutable" in downgrade
    assert "ci_m12_reject_snapshot_mutation" in downgrade
    assert "ci_mapping_reviews" not in downgrade
    assert "ci_mapping_history" not in downgrade
    assert "ci_mapping_overrides" not in downgrade


def test_test_database_target_rejects_developer_database() -> None:
    developer = (
        "postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:5433/nexora_ci"
    )
    with pytest.raises(Module12DatabaseTargetError, match="nexora_ci"):
        assert_safe_module12_target(developer)
    with pytest.raises(Module12DatabaseTargetError, match="nexora_ci"):
        url_for_database(developer, "nexora_ci")
    allowed = url_for_database(developer, MODULE12_TEST_DATABASE)
    assert assert_safe_module12_target(allowed) == MODULE12_TEST_DATABASE
    assert allowed.endswith("/nexora_ci_m12_test")
