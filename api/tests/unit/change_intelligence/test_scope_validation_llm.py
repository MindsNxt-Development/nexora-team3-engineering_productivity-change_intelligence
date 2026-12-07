"""Mocked Nemotron explanations for Module 6 scope validation."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.change_intelligence.analysis.extraction_service import DependencyExtractionService
from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.scope_comparison import build_scope_result_from_phase4
from app.change_intelligence.analysis.scope_validation_llm import explain_scope_comparison
from app.change_intelligence.providers.mock_repository_snapshot import (
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.analysis import (
    AnalysisFactProvenance,
    AnalysisStatus,
    ChangeClassification,
    ChangeSummary,
    ChangeType,
    CodeChangeAnalysisResponse,
    CodeChangeAnalysisResult,
    DiffCompleteness,
    EvidenceCertainty,
    EvidenceReference,
    FileChangeAnalysis,
    OverallAnalysis,
    OverallScopeClassification,
    RequirementKind,
    RequirementSourceKind,
    StructuredRequirement,
    TaskUnderstandingResult,
)
from app.change_intelligence.schemas.context import SourceSystem
from app.change_intelligence.schemas.repository_impact import (
    ScopeComparisonAvailability,
    TaskScopeComparisonResult,
)
from app.llm.errors import LLMNotConfiguredError, LLMTimeoutError
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

_PATH = "api/app/change_intelligence/services/context_assembly.py"
_REQUIREMENT_ID = "req:description:scope-1"
_REQUIREMENT = "Implement the context assembly service and expose changed-file diffs."
_EVIDENCE = "return AnalysisContext(...)"
_WHEN = datetime(2026, 12, 7, tzinfo=UTC)


class _ScriptedModel:
    def __init__(self, result: LLMCompletion | Exception) -> None:
        self.result = result
        self.requests: list[LLMCompletionRequest] = []
        self.model = "nvidia/nemotron-3-ultra-550b-a55b"
        self.provider_name = "openai-compatible"

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        self.requests.append(request)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def connection_report(self, **kwargs: object) -> object:
        raise AssertionError(kwargs)


def _completion(payload: dict[str, object]) -> LLMCompletion:
    return LLMCompletion(content=json.dumps(payload), model="nvidia/nemotron-3-ultra-550b-a55b")


def _llm(result: LLMCompletion | Exception) -> tuple[LLMService, _ScriptedModel]:
    model = _ScriptedModel(result)
    return LLMService(model), model


def _relation(explanation: str | None = None) -> dict[str, str]:
    text = explanation or (
        f"{_PATH} implements the context assembly service. Evidence: {_EVIDENCE}"
    )
    return {
        "path": _PATH,
        "requirement_id": _REQUIREMENT_ID,
        "requirement_excerpt": "context assembly service",
        "evidence_excerpt": _EVIDENCE,
        "explanation": text,
    }


def _scope() -> TaskScopeComparisonResult:
    understanding = TaskUnderstandingResult(
        task_id="team2:task:scope-1",
        title="Implement context assembly",
        status="open",
        summary="Deterministic task understanding.",
        analyzed_at=_WHEN,
        requirements=[
            StructuredRequirement(
                requirement_id=_REQUIREMENT_ID,
                statement=_REQUIREMENT,
                kind=RequirementKind.EXPLICIT,
                source_kind=RequirementSourceKind.DESCRIPTION,
                provenance=AnalysisFactProvenance(
                    source_system=SourceSystem.TEAM2,
                    source_record_ids=["team2:task:scope-1"],
                    field_name="description",
                    method="task_description",
                ),
                related_task_ids=["team2:task:scope-1"],
            )
        ],
    )
    file_analysis = FileChangeAnalysis(
        path=_PATH,
        change_type=ChangeType.ADDED,
        additions=40,
        deletions=0,
        diff_available=True,
        classification=ChangeClassification.IN_SCOPE,
        explanation="Diff and path evidence overlap explicit requirements.",
        related_requirement_ids=[_REQUIREMENT_ID],
        evidence=[
            EvidenceReference(kind="diff", reference=_PATH, detail=_EVIDENCE)
        ],
        certainty=EvidenceCertainty.HIGH,
    )
    response = CodeChangeAnalysisResponse(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        pull_request_number=101,
        pull_request_id="pr-101",
        analyzed_at=_WHEN,
        analyses=[
            CodeChangeAnalysisResult(
                analysis_id="analysis:scope-1",
                status=AnalysisStatus.COMPLETE,
                analyzed_at=_WHEN,
                repository_id=SNAPSHOT_REPOSITORY_ID,
                pull_request_id="pr-101",
                pull_request_number=101,
                task_id="team2:task:scope-1",
                task_understanding=understanding,
                change_summary=ChangeSummary(
                    total_files_changed=1,
                    added_files=1,
                    modified_files=0,
                    removed_files=0,
                    renamed_files=0,
                    unknown_files=0,
                    files_with_diff=1,
                    files_without_diff=0,
                    diff_completeness=DiffCompleteness.COMPLETE,
                    commit_count=1,
                    summary="1 changed file.",
                ),
                file_analyses=[file_analysis],
                overall=OverallAnalysis(
                    overall_scope_classification=OverallScopeClassification.IN_SCOPE,
                    in_scope_paths=[_PATH],
                    summary="All analyzed files were classified in-scope.",
                    limitations=["Deterministic scope classification is authoritative."],
                ),
                source_references=["pr-101"],
            )
        ],
        status=AnalysisStatus.COMPLETE,
        explanation="Analyzed one usable relationship.",
    )
    return build_scope_result_from_phase4(response, pull_request_number=101, requested=True)


@pytest.mark.asyncio
async def test_grounded_explanation_preserves_scope_decisions() -> None:
    scope = _scope()
    llm, model = _llm(
        _completion(
            {
                "relations": [
                    _relation(),
                    {
                        "path": "billing/invoice.py",
                        "requirement_id": "req:invented",
                        "requirement_excerpt": "context assembly service",
                        "evidence_excerpt": _EVIDENCE,
                        "explanation": f"billing/invoice.py depends on another task. {_EVIDENCE}",
                    },
                ]
            }
        )
    )
    explained = await explain_scope_comparison(scope, llm)

    assert explained.availability == scope.availability
    assert explained.overall_classification == scope.overall_classification
    assert explained.file_classifications == scope.file_classifications
    assert explained.mapping == scope.mapping
    assert explained.unresolved_mappings == scope.unresolved_mappings
    assert explained.phase4_analysis == scope.phase4_analysis
    assert explained.explanation.startswith(scope.explanation)
    assert _PATH in explained.explanation
    assert "context assembly service" in explained.explanation
    assert _EVIDENCE in explained.explanation
    assert "billing" not in explained.explanation
    assert "req:invented" not in explained.explanation
    assert any("not supported" in item for item in explained.limitations)
    assert model.requests[0].disable_thinking is True
    assert _REQUIREMENT_ID in model.requests[0].messages[1].content


@pytest.mark.asyncio
async def test_timeout_preserves_the_deterministic_scope_result() -> None:
    scope = _scope()
    llm, _model = _llm(LLMTimeoutError())
    explained = await explain_scope_comparison(scope, llm)
    assert explained.explanation == scope.explanation
    assert explained.overall_classification == scope.overall_classification
    assert explained.file_classifications == scope.file_classifications
    assert explained.availability == scope.availability
    assert any("timed out" in item for item in explained.limitations)


@pytest.mark.asyncio
async def test_invalid_response_preserves_the_deterministic_scope_result() -> None:
    scope = _scope()
    llm, _model = _llm(LLMCompletion(content="not json", model="nvidia/nemotron-3-ultra-550b-a55b"))
    explained = await explain_scope_comparison(scope, llm)
    assert explained.file_classifications == scope.file_classifications
    assert explained.explanation == scope.explanation
    assert any("not valid JSON" in item for item in explained.limitations)


@pytest.mark.asyncio
async def test_unconfigured_model_matches_the_deterministic_result() -> None:
    scope = _scope()
    llm, model = _llm(LLMNotConfiguredError())
    assert await explain_scope_comparison(scope, llm) == scope
    assert model.requests


@pytest.mark.asyncio
async def test_unavailable_scope_does_not_call_the_model() -> None:
    scope = TaskScopeComparisonResult(
        availability=ScopeComparisonAvailability.SKIPPED_NO_USABLE_MAPPING,
        explanation="No usable mapping.",
    )
    llm, model = _llm(_completion({"relations": [_relation()]}))
    assert await explain_scope_comparison(scope, llm) == scope
    assert model.requests == []


@pytest.mark.asyncio
async def test_scope_without_a_model_matches_module6_regression() -> None:
    scope = _scope()
    assert await explain_scope_comparison(scope, None) == scope
    assert scope.overall_classification == OverallScopeClassification.IN_SCOPE
    assert scope.file_classifications[0].classification == ChangeClassification.IN_SCOPE
    assert scope.file_classifications[0].related_requirement_ids == [_REQUIREMENT_ID]


class _FakeChangeAnalysis:
    def __init__(self, response: CodeChangeAnalysisResponse) -> None:
        self.response = response

    async def analyze_pull_request(
        self,
        repository_id: str,
        pull_request_number: int,
        *,
        task_id: str | None = None,
    ) -> CodeChangeAnalysisResponse:
        _ = (repository_id, pull_request_number, task_id)
        return self.response


@pytest.mark.asyncio
async def test_impact_scope_caller_appends_only_a_grounded_explanation() -> None:
    scope = _scope()
    assert scope.phase4_analysis is not None
    response = CodeChangeAnalysisResponse(
        repository_id=scope.phase4_analysis.repository_id,
        pull_request_number=scope.phase4_analysis.pull_request_number,
        pull_request_id=scope.phase4_analysis.pull_request_id,
        analyzed_at=scope.phase4_analysis.analyzed_at,
        analyses=[scope.phase4_analysis],
        status=AnalysisStatus.COMPLETE,
        explanation="Analyzed one usable relationship.",
    )
    snapshots = MockRepositorySnapshotProvider()
    llm, model = _llm(_completion({"relations": [_relation()]}))
    service = RepositoryImpactService(
        snapshots,
        DependencyExtractionService(snapshots),
        change_analysis_service=_FakeChangeAnalysis(response),  # type: ignore[arg-type]
        scope_llm=llm,
    )
    result = await service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        pull_request_number=101,
        include_scope=True,
    )
    assert result.scope is not None
    deterministic = build_scope_result_from_phase4(
        response, pull_request_number=101, requested=True
    )
    assert result.scope.overall_classification == deterministic.overall_classification
    assert result.scope.file_classifications == deterministic.file_classifications
    assert result.scope.availability == deterministic.availability
    assert result.scope.explanation.startswith(deterministic.explanation)
    assert _EVIDENCE in result.scope.explanation
    assert model.requests
