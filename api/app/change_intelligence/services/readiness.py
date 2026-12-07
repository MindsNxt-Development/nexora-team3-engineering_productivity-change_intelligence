"""Internal Module 11 Readiness & Decision service (no HTTP route).

Consumes precomputed upstream results (reused verbatim). When
``run_missing_stages`` is set, it obtains only the *missing* results from the
existing upstream services — it never reimplements their logic. Upstream
failures are recorded as missing evidence, never replaced with defaults.

No persistence, no approval/merge/deploy actions, no live integrations
beyond whatever providers are injected (mock by default).
"""

from __future__ import annotations

import inspect

from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.readiness import decide_readiness
from app.change_intelligence.analysis.risk import ChangeRiskAssessmentService
from app.change_intelligence.schemas.readiness import (
    ReadinessDecisionRequest,
    ReadinessDecisionResult,
    ReadinessSourceModule,
)
from app.change_intelligence.schemas.risk_assessment_run import (
    ChangeRiskAssessmentRunRequest,
)
from app.change_intelligence.schemas.test_pipeline import (
    TestRecommendationPipelineRequest,
)
from app.change_intelligence.schemas.validation_evidence import ValidationEvidenceRequest
from app.change_intelligence.services.change_analysis import ChangeAnalysisService
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService
from app.change_intelligence.services.test_pipeline import (
    TestRecommendationPipelineService,
)
from app.change_intelligence.services.validation_evidence import (
    ValidationEvidenceService,
)

Src = ReadinessSourceModule


class ReadinessDecisionService:
    """Decide readiness from existing Change Intelligence outputs."""

    def __init__(
        self,
        *,
        context_service: ChangeIntelligenceService | None = None,
        change_analysis_service: ChangeAnalysisService | None = None,
        impact_service: RepositoryImpactService | None = None,
        risk_service: ChangeRiskAssessmentService | None = None,
        test_pipeline_service: TestRecommendationPipelineService | None = None,
        validation_service: ValidationEvidenceService | None = None,
    ) -> None:
        self._context = context_service
        self._change_analysis = change_analysis_service
        self._impact = impact_service
        self._risk = risk_service
        self._tests = test_pipeline_service
        self._validation = validation_service

    async def decide(self, request: ReadinessDecisionRequest) -> ReadinessDecisionResult:
        if not request.run_missing_stages:
            return decide_readiness(
                request,
                orchestration_notes=["Upstream results supplied by caller; no stage was run"],
            )
        resolved, generated, notes = await self._collect(request)
        return decide_readiness(resolved, generated_sources=generated, orchestration_notes=notes)

    async def _collect(
        self, request: ReadinessDecisionRequest
    ) -> tuple[ReadinessDecisionRequest, set[ReadinessSourceModule], list[str]]:
        updates: dict[str, object] = {}
        generated: set[ReadinessSourceModule] = set()
        notes: list[str] = []
        pr = request.pull_request_number

        async def attempt(field: str, source: ReadinessSourceModule, service, call, label: str) -> None:
            if getattr(request, field) is not None:
                return
            if service is None:
                notes.append(f"{label}: service not configured; result left missing")
                return
            try:
                updates[field] = await call()
                generated.add(source)
            except Exception as exc:  # noqa: BLE001 — preserve upstream failure explicitly
                notes.append(
                    f"{label} failed: {type(exc).__name__}: {exc} "
                    "(recorded as missing evidence, not a pass)"
                )

        if pr is not None:
            await attempt(
                "context", Src.CONTEXT_MAPPING, self._context,
                lambda: self._context.get_context(request.repository_id, pr),
                "Context & mapping",
            )
            await attempt(
                "code_change", Src.CODE_CHANGE_ANALYSIS, self._change_analysis,
                lambda: self._change_analysis.analyze_pull_request(
                    request.repository_id,
                    pr,
                    task_id=request.task_id,
                    context=updates.get("context", request.context),
                ),
                "Code change analysis",
            )
        else:
            notes.append("No pull request number — context and code change analysis not run")

        await attempt(
            "impact", Src.IMPACT_ANALYSIS, self._impact,
            lambda: self._impact.analyze(
                repository_id=request.repository_id,
                base_revision=request.base_revision,
                head_revision=request.head_revision,
                pull_request_number=pr,
                task_id=request.task_id,
                code_change=updates.get("code_change", request.code_change),
            ),
            "Impact analysis",
        )
        impact = updates.get("impact", request.impact)

        def reuse(method) -> dict[str, object]:
            if impact is None or "impact" not in inspect.signature(method).parameters:
                return {}
            return {"impact": impact}

        async def run_risk():
            run = await self._risk.assess(
                ChangeRiskAssessmentRunRequest(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    pull_request_number=pr,
                    task_id=request.task_id,
                ),
                **reuse(self._risk.assess),
            )
            notes.extend(f"Risk orchestration: {n}" for n in run.orchestration_limitations)
            return run.assessment

        await attempt("risk", Src.RISK_ASSESSMENT, self._risk, run_risk, "Risk assessment")
        await attempt(
            "tests", Src.TEST_RECOMMENDATION, self._tests,
            lambda: self._tests.run(
                TestRecommendationPipelineRequest(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    recommendations=None,
                ),
                **reuse(self._tests.run),
            ),
            "Test recommendation pipeline",
        )
        tests = updates.get("tests", request.tests)
        await attempt(
            "validation", Src.VALIDATION_EVIDENCE, self._validation,
            lambda: self._validation.assess(
                ValidationEvidenceRequest(
                    repository_id=request.repository_id,
                    revision=request.head_revision,
                    base_revision=request.base_revision,
                    pull_request_number=pr,
                    pipeline_result=tests,
                )
            ),
            "Validation evidence",
        )
        resolved = request.model_copy(update=updates) if updates else request
        return resolved, generated, notes
