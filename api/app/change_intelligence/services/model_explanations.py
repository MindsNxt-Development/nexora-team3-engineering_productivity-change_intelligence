"""Run the Module 4, 5, 6, and 9 language-model enrichers beside the pipeline.

Each enricher reads a deterministic result that the pipeline already produced
and returns an enriched copy or separate notes. Only the model-added parts are
kept here; the pipeline's own results are never replaced, so risk, validation,
readiness, and Module 12 keep consuming deterministic output.
"""

from __future__ import annotations

import asyncio

from app.change_intelligence.analysis.scope_validation_llm import explain_scope_comparison
from app.change_intelligence.analysis.test_recommendation_llm import (
    explain_test_recommendations,
)
from app.change_intelligence.schemas.analysis import (
    CodeChangeAnalysisResponse,
    CodeChangeAnalysisResult,
    RequirementSourceKind,
)
from app.change_intelligence.schemas.context import AnalysisContext, TaskContext
from app.change_intelligence.schemas.model_explanations import (
    ModelExplanationItem,
    ModelExplanationModule,
    ModelExplanationStatus,
    ModuleModelExplanation,
    PipelineModelExplanations,
)
from app.change_intelligence.schemas.repository_impact import UnifiedImpactAnalysisResult
from app.change_intelligence.schemas.test_pipeline import TestRecommendationPipelineResult
from app.change_intelligence.services.code_change_analysis_llm import enrich_code_change_analysis
from app.change_intelligence.services.task_understanding_llm import enrich_task_understanding
from app.llm.errors import LLMError, LLMNotConfiguredError, LLMTimeoutError
from app.llm.models import (
    LLMCompletion,
    LLMCompletionRequest,
    LLMConnectionReport,
    LLMConnectionStatus,
)
from app.llm.service import LLMService

_MODEL_METHODS = {"llm_objective", "llm_task_understanding"}
_CODE_KINDS = {"changed_functionality", "behaviour_change", "potential_issue"}
_REJECTED_GAPS = {"llm_response_rejected", "llm_statements_rejected"}


class _RecordingProvider:
    """Delegate to the shared service and remember each call's outcome."""

    def __init__(self, llm: LLMService) -> None:
        self._llm = llm
        self.model = llm.model
        self.provider_name = llm.provider_name
        self.outcomes: list[str] = []

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        try:
            completion = await self._llm.complete(request)
        except LLMNotConfiguredError:
            self.outcomes.append("not_configured")
            raise
        except LLMTimeoutError:
            self.outcomes.append("timeout")
            raise
        except LLMError:
            self.outcomes.append("unavailable")
            raise
        self.outcomes.append("ok")
        return completion

    def connection_report(
        self,
        *,
        status: LLMConnectionStatus,
        configured: bool,
        reachable: bool,
        latency_ms: int | None = None,
        detail: str | None = None,
    ) -> LLMConnectionReport:
        return LLMConnectionReport(
            status=status,
            configured=configured,
            reachable=reachable,
            provider=self.provider_name,
            model=self.model,
            latency_ms=latency_ms,
            detail=detail,
        )


class ModelExplanationService:
    """At most one model call per module for the primary analysis of a pull request."""

    def __init__(self, llm: LLMService) -> None:
        self._llm = llm

    async def explain(
        self,
        *,
        context: AnalysisContext | None,
        code_change: CodeChangeAnalysisResponse | None,
        impact: UnifiedImpactAnalysisResult | None,
        task_id: str | None,
        tests: TestRecommendationPipelineResult | None = None,
        withheld: dict[str, str] | None = None,
    ) -> PipelineModelExplanations:
        withheld = withheld or {}
        analysis = primary_analysis(code_change, task_id)
        code_reason = withheld.get("code_change")
        impact_reason = withheld.get("impact")
        tests_reason = withheld.get("tests")
        modules = await asyncio.gather(
            _withheld("task_understanding", code_reason) or self._task(context, analysis),
            _withheld("code_change", code_reason) or self._code(context, analysis),
            _withheld("scope", impact_reason) or self._scope(impact),
            _withheld("test_recommendations", tests_reason) or self._tests(tests),
        )
        return PipelineModelExplanations(
            provider=self._llm.provider_name,
            model=self._llm.model,
            model_calls=sum(item.model_calls for item in modules),
            modules=list(modules),
        )

    def _recorder(self) -> tuple[LLMService, _RecordingProvider]:
        recorder = _RecordingProvider(self._llm)
        return LLMService(recorder), recorder

    async def _task(
        self, context: AnalysisContext | None, analysis: CodeChangeAnalysisResult | None
    ) -> ModuleModelExplanation:
        base = None if analysis is None else analysis.task_understanding
        task = None if base is None else _task_context(context, base.task_id)
        if base is None or task is None:
            return _skipped("task_understanding", "No task understanding was available for the model.")
        llm, recorder = self._recorder()
        enriched = await enrich_task_understanding(base, task, llm)
        explicit_ids = {item.requirement_id for item in base.requirements}
        items = [
            ModelExplanationItem(
                kind=(
                    "objective"
                    if item.provenance.method == "llm_objective"
                    else "acceptance_criterion"
                    if item.source_kind == RequirementSourceKind.ACCEPTANCE_CRITERION
                    else "requirement"
                ),
                statement=item.statement,
                reference=f"{base.task_id}#{item.provenance.field_name or item.source_kind.value}",
            )
            for item in enriched.requirements
            if item.requirement_id not in explicit_ids and item.provenance.method in _MODEL_METHODS
        ]
        if enriched.summary != base.summary and enriched.summary.startswith(base.summary):
            items.append(
                ModelExplanationItem(
                    kind="summary",
                    statement=enriched.summary[len(base.summary) :].strip(),
                    reference=base.task_id,
                )
            )
        existing = {gap.code for gap in base.missing_information}
        gaps = [gap for gap in enriched.missing_information if gap.code not in existing]
        return _module(
            "task_understanding",
            recorder,
            items,
            [gap.message for gap in gaps],
            rejected=any(gap.code in _REJECTED_GAPS for gap in gaps),
        )

    async def _code(
        self, context: AnalysisContext | None, analysis: CodeChangeAnalysisResult | None
    ) -> ModuleModelExplanation:
        if context is None or analysis is None or not analysis.file_analyses:
            return _skipped("code_change", "No code change analysis was available for the model.")
        llm, recorder = self._recorder()
        _, files, overall = await enrich_code_change_analysis(
            analysis.change_summary,
            list(analysis.file_analyses),
            analysis.overall,
            list(context.changed_files),
            llm,
        )
        base_evidence = {
            item.path: {(e.kind, e.reference, e.detail) for e in item.evidence}
            for item in analysis.file_analyses
        }
        items = [
            ModelExplanationItem(kind=e.kind, statement=e.detail or "", reference=item.path)
            for item in files
            for e in item.evidence
            if e.kind in _CODE_KINDS
            and e.detail
            and (e.kind, e.reference, e.detail) not in base_evidence.get(item.path, set())
        ]
        notes = [text for text in overall.limitations if text not in analysis.overall.limitations]
        return _module(
            "code_change",
            recorder,
            items,
            notes,
            rejected=any("not supported" in text or "not valid JSON" in text for text in notes),
        )

    async def _scope(self, impact: UnifiedImpactAnalysisResult | None) -> ModuleModelExplanation:
        scope = None if impact is None else impact.scope
        if scope is None:
            return _skipped("scope", "No scope comparison was available for the model.")
        semantic = scope.semantic_scope
        if semantic is not None:
            llm_assessments = [
                item
                for item in semantic.requirements
                if item.assessment_method in {"llm", "llm_coerced"}
            ]
            assessment_notes = [
                item
                for item in semantic.limitations
                if item.startswith("Phase 8.2 ")
                or item.startswith("LLM requirement assessment")
                or item.startswith("LLM requirement fulfilment")
                or item.startswith("LLM response omitted requirement assessments")
            ]
            if llm_assessments or assessment_notes:
                return ModuleModelExplanation(
                    module="scope",
                    status="skipped",
                    limitations=[
                        "Phase 8.2 requirement fulfilment is attached to "
                        "impact.scope.semantic_scope; the explanation sidecar did not "
                        "make a duplicate scope model call."
                    ],
                )
        llm, recorder = self._recorder()
        explained = await explain_scope_comparison(scope, llm)
        if not recorder.outcomes:
            return _skipped(
                "scope",
                f"Scope comparison is '{scope.availability.value}', so no requirement-linked files were sent to the model.",
            )
        items = []
        if explained.explanation != scope.explanation and explained.explanation.startswith(
            scope.explanation
        ):
            items.append(
                ModelExplanationItem(
                    kind="scope_relation",
                    statement=explained.explanation[len(scope.explanation) :].strip(),
                    reference=(
                        scope.phase4_analysis.analysis_id
                        if scope.phase4_analysis is not None
                        else impact.analysis_id  # type: ignore[union-attr]
                    ),
                )
            )
        notes = [text for text in explained.limitations if text not in scope.limitations]
        return _module(
            "scope",
            recorder,
            items,
            notes,
            rejected=any("not supported" in text or "not valid JSON" in text for text in notes),
        )

    async def _tests(self, tests: TestRecommendationPipelineResult | None) -> ModuleModelExplanation:
        recommendations = None if tests is None else tests.recommendations
        if recommendations is None or not recommendations.recommendations:
            return _skipped(
                "test_recommendations", "No test recommendations were available for the model."
            )
        llm, recorder = self._recorder()
        explained = await explain_test_recommendations(recommendations, llm)
        if not recorder.outcomes:
            return _skipped(
                "test_recommendations",
                "No recommendation had a changed path and evidence lines to send to the model.",
            )
        items = [
            ModelExplanationItem(
                kind="test_relevance",
                statement=item.explanation,
                reference=item.recommendation_id,
            )
            for item in explained.explanations
        ]
        return _module(
            "test_recommendations",
            recorder,
            items,
            list(explained.limitations),
            rejected=explained.rejected > 0,
        )


def primary_analysis(
    code_change: CodeChangeAnalysisResponse | None, task_id: str | None
) -> CodeChangeAnalysisResult | None:
    if code_change is None or not code_change.analyses:
        return None
    if task_id is not None:
        for item in code_change.analyses:
            if item.task_id == task_id:
                return item
    return code_change.analyses[0]


def _task_context(context: AnalysisContext | None, task_id: str) -> TaskContext | None:
    if context is None:
        return None
    for candidate in [context.task, *context.subtasks, *context.related_tasks]:
        if candidate is not None and candidate.task_id == task_id:
            return candidate
    return None


def _withheld(module: ModelExplanationModule, reason: str | None):
    if reason is None:
        return None

    async def skipped() -> ModuleModelExplanation:
        return _skipped(module, reason)

    return skipped()


def _skipped(module: ModelExplanationModule, reason: str) -> ModuleModelExplanation:
    return ModuleModelExplanation(module=module, status="skipped", limitations=[reason])


def _module(
    module: ModelExplanationModule,
    recorder: _RecordingProvider,
    items: list[ModelExplanationItem],
    limitations: list[str],
    *,
    rejected: bool,
) -> ModuleModelExplanation:
    # An unconfigured provider fails before any network request, so it is not a model call.
    calls = sum(1 for item in recorder.outcomes if item != "not_configured")
    status: ModelExplanationStatus
    failure = next((item for item in recorder.outcomes if item != "ok"), None)
    if not recorder.outcomes:
        status = "skipped"
        limitations = limitations or ["The enricher had no grounded input to send to the model."]
    elif failure == "not_configured":
        status = "not_configured"
        limitations = [*limitations, "Language model is not configured; deterministic results are shown."]
    elif failure == "timeout":
        status = "timeout"
    elif failure is not None:
        status = "unavailable"
    elif items:
        status = "applied"
    elif rejected:
        status = "rejected"
    else:
        status = "no_grounded_output"
    return ModuleModelExplanation(
        module=module,
        status=status,
        model_calls=calls,
        items=items,
        limitations=limitations,
    )
