"""Internal Modules 1–12 acceptance pipeline.

Calls the existing services in order and stores the results with Module 12.
It does not reimplement analysis, add an HTTP route, or execute repository code.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal

from pydantic import Field

logger = logging.getLogger(__name__)

from app.change_intelligence.analysis.extraction_service import DependencyExtractionService
from app.change_intelligence.analysis.cross_task_impact import attach_cross_task_impact
from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.risk import (
    ChangeRiskAggregationService,
    ChangeRiskAssessmentService,
)
from app.change_intelligence.api.dependencies import (
    create_analysis_report_service,
    create_test_pipeline_service,
    get_analysis_report_store,
    get_mapping_review_store,
    get_repository_risk_evaluator_registry,
)
from app.change_intelligence.providers.data_mode import (
    CiDataMode,
    create_providers_for_data_mode,
)
from app.change_intelligence.providers.e2e_checkout_fixture import (
    CheckoutSourceRecords,
    E2ECheckoutOptions,
)
from app.clients.github_client import GitHubClient
from app.change_intelligence.schemas.analysis import CodeChangeAnalysisResponse
from app.change_intelligence.schemas.analysis_report import (
    AnalysisReportRequest,
    AnalysisReportSnapshot,
    StageExecutionRecord,
    StageExecutionStatus,
)
from app.change_intelligence.schemas.context import AnalysisContext, CanonicalContext
from app.change_intelligence.schemas.model_explanations import PipelineModelExplanations
from app.change_intelligence.schemas.readiness import (
    ReadinessDecisionRequest,
    ReadinessDecisionResult,
)
from app.change_intelligence.schemas.repository_impact import (
    TraversalLimits,
    UnifiedImpactAnalysisResult,
)
from app.change_intelligence.schemas.risk import ChangeRiskAssessment
from app.change_intelligence.schemas.risk_assessment_run import ChangeRiskAssessmentRunRequest
from app.change_intelligence.schemas.test_pipeline import (
    TestRecommendationPipelineRequest,
    TestRecommendationPipelineResult,
)
from app.change_intelligence.schemas.validation_evidence import (
    ValidationEvidenceRequest,
    ValidationEvidenceResult,
)
from app.change_intelligence.services.analysis_report import AnalysisReportService
from app.change_intelligence.services.change_analysis import ChangeAnalysisService
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService
from app.change_intelligence.services.model_explanations import ModelExplanationService
from app.change_intelligence.services.readiness import ReadinessDecisionService
from app.change_intelligence.services.test_pipeline import TestRecommendationPipelineService
from app.change_intelligence.services.validation_evidence import ValidationEvidenceService
from app.change_intelligence.storage.mapping_review_store import MappingReviewStoreProtocol
from app.core.config import get_settings
from app.llm.service import LLMService

StageName = Literal[
    "context",
    "code_change",
    "impact",
    "risk",
    "tests",
    "validation",
    "readiness",
]

# code_change reads the context service again, so a failed context blocks it.
# The other stages can read their own providers without that result.
_BLOCKED_BY: dict[str, tuple[str, ...]] = {
    "code_change": ("context",),
}


class AcceptanceStageOverride(CanonicalContext):
    """Replace fields on one completed result before readiness and the report.

    This is how mismatch scenarios keep the original result traceable without
    treating it as evidence for the requested analysis. Clearing a revision is
    valid for risk, whose head revision is optional. Impact's schema requires
    both revisions, so a missing impact revision cannot be represented as a
    valid impact result.
    """

    stage: StageName
    repository_id: str | None = None
    pull_request_id: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    head_revision: str | None = None
    clear_head_revision: bool = False


class AcceptancePipelineRequest(CanonicalContext):
    repository_id: str = Field(min_length=1)
    pull_request_number: int = Field(ge=1)
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    pull_request_id: str | None = None
    generated_at: datetime | None = None
    override: AcceptanceStageOverride | None = None
    task_id: str | None = None


class AcceptancePipelineResult(CanonicalContext):
    repository_id: str
    pull_request_id: str | None = None
    pull_request_number: int
    base_revision: str
    head_revision: str
    task_id: str | None = None
    base_branch_tip: str | None = None
    head_commit_sha: str | None = None
    stage_executions: list[StageExecutionRecord]
    context: AnalysisContext | None = None
    code_change: CodeChangeAnalysisResponse | None = None
    impact: UnifiedImpactAnalysisResult | None = None
    risk: ChangeRiskAssessment | None = None
    tests: TestRecommendationPipelineResult | None = None
    validation: ValidationEvidenceResult | None = None
    readiness: ReadinessDecisionResult | None = None
    snapshot: AnalysisReportSnapshot | None = None
    report_error: str | None = None
    # When this run executed. The snapshot keeps its first generated_at when the
    # recorded content is unchanged, so it is not the time of the latest run.
    run_started_at: datetime | None = None
    run_completed_at: datetime | None = None
    # Built after the snapshot from deterministic results; never an input to them.
    model_explanations: PipelineModelExplanations | None = None
    model_explanation_error: str | None = None
    model_usage: dict | None = None


class AcceptancePipelineService:
    """Run Modules 1–12 for one requested repository, pull request, and revision pair."""

    def __init__(
        self,
        context_service: ChangeIntelligenceService,
        change_analysis_service: ChangeAnalysisService,
        impact_service: RepositoryImpactService,
        risk_service: ChangeRiskAssessmentService,
        test_pipeline_service: TestRecommendationPipelineService,
        validation_service: ValidationEvidenceService,
        readiness_service: ReadinessDecisionService,
        report_service: AnalysisReportService,
        model_explanations: ModelExplanationService | None = None,
        clock: Callable[[], datetime] | None = None,
        usage_recorder: object | None = None,
        cross_task_llm: object | None = None,
        github_client: GitHubClient | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._context = context_service
        self._change_analysis = change_analysis_service
        self._impact = impact_service
        self._risk = risk_service
        self._tests = test_pipeline_service
        self._validation = validation_service
        self._readiness = readiness_service
        self._reports = report_service
        self._explanations = model_explanations
        self._usage_recorder = usage_recorder
        self._cross_task_llm = cross_task_llm
        self._github_client = github_client

    async def run(self, request: AcceptancePipelineRequest) -> AcceptancePipelineResult:
        run_started_at = self._clock()
        executions: dict[str, StageExecutionRecord] = {}
        context = await self._stage(
            executions,
            "context",
            lambda: self._context.get_context(
                request.repository_id,
                request.pull_request_number,
                task_id=request.task_id,
            ),
        )
        task_id = None
        base_tip = None
        head_sha = None
        if isinstance(context, AnalysisContext):
            if context.task is not None:
                task_id = context.task.task_id
            base_tip = context.base_branch.commit_sha
            head_sha = context.head_branch.commit_sha

        code_change = await self._stage(
            executions,
            "code_change",
            lambda: self._change_analysis.analyze_pull_request(
                request.repository_id,
                request.pull_request_number,
                task_id=task_id,
                context=context if isinstance(context, AnalysisContext) else None,
            ),
        )
        # Live GitHub snapshots: start from PR changed paths. Impact analysis
        # expands one-hop internal import neighbours via inventory (not a full
        # Contents fan-out). Mock fixtures stay unscoped so Module 7 coverage
        # matches the complete fixture inventory.
        impact_paths: list[str] | None = None
        from app.change_intelligence.providers.github_live_snapshot import (
            LiveRepositorySnapshotProvider,
        )

        if (
            isinstance(self._impact._snapshots, LiveRepositorySnapshotProvider)
            and isinstance(context, AnalysisContext)
            and context.changed_files
        ):
            impact_paths = list(
                dict.fromkeys(item.path for item in context.changed_files if item.path)
            )
        impact = await self._stage(
            executions,
            "impact",
            lambda: self._impact.analyze(
                repository_id=request.repository_id,
                base_revision=request.base_revision,
                head_revision=request.head_revision,
                paths=impact_paths,
                pull_request_number=request.pull_request_number,
                task_id=task_id,
                include_scope=True,
                scope_llm_enabled=(
                    request.override is None
                    or request.override.stage not in {"context", "code_change", "impact"}
                ),
                code_change=(
                    code_change if isinstance(code_change, CodeChangeAnalysisResponse) else None
                ),
            ),
        )
        shared_impact = impact if isinstance(impact, UnifiedImpactAnalysisResult) else None
        if shared_impact is None and executions.get("impact") is not None:
            # Preserve Module 7 failure for Module 9. Do not let the test pipeline
            # re-run unscoped impact.analyze() (Contents fan-out on large live repos).
            record = executions["impact"]
            if record.execution_status == StageExecutionStatus.FAILED:
                shared_impact = self._impact._failed(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    analyzed_at=self._clock(),
                    explanation=(
                        "Module 7 impact did not complete; "
                        f"{record.reason or 'see stage execution reason'}."
                    ),
                    limitations=[
                        "Upstream Module 7 impact failed — Module 9 must not invent mappings",
                        record.reason or "impact stage failed",
                    ],
                    pull_request_number=request.pull_request_number,
                    task_id=task_id,
                )
        if isinstance(impact, UnifiedImpactAnalysisResult) and isinstance(context, AnalysisContext):
            try:
                # Every loaded board. Other tasks are then kept only when their
                # repository or linked pull requests match this pull request.
                tasks = await self._context.providers.project_task.list_tasks()
                impact = await attach_cross_task_impact(
                    impact,
                    context=context,
                    tasks=tasks,
                    snapshot=self._impact._snapshots,
                    github=self._github_client,
                    llm=self._cross_task_llm,
                )
                shared_impact = impact
            except Exception:  # noqa: BLE001 — scope result stays authoritative
                logger.warning("cross-task stage skipped")
        risk_run = await self._stage(
            executions,
            "risk",
            lambda: self._risk.assess(
                ChangeRiskAssessmentRunRequest(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    pull_request_number=request.pull_request_number,
                    task_id=task_id,
                ),
                impact=shared_impact,
            ),
        )
        risk = None if risk_run is None else risk_run.assessment
        tests = await self._stage(
            executions,
            "tests",
            lambda: self._tests.run(
                TestRecommendationPipelineRequest(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    # Discovery uses the repository inventory (tree API) and a
                    # candidate cap — do not pass PR changed paths as test_paths.
                    test_paths=None,
                    # Scope relationship extraction to PR changed paths on live
                    # hybrid. Unscoped extract() Contents-fetches hundreds of
                    # files and times out Modules 1–12.
                    extraction_paths=impact_paths,
                    run_missing_stages=True,
                ),
                impact=shared_impact,
            ),
        )
        validation = await self._stage(
            executions,
            "validation",
            lambda: self._validation.assess(
                ValidationEvidenceRequest(
                    repository_id=request.repository_id,
                    revision=request.head_revision,
                    base_revision=request.base_revision,
                    pull_request_number=request.pull_request_number,
                    pipeline_result=tests if isinstance(tests, TestRecommendationPipelineResult) else None,
                )
            ),
        )
        context, code_change, impact, risk, tests, validation = _apply_override(
            request.override,
            context if isinstance(context, AnalysisContext) else None,
            code_change if isinstance(code_change, CodeChangeAnalysisResponse) else None,
            impact if isinstance(impact, UnifiedImpactAnalysisResult) else None,
            risk,
            tests if isinstance(tests, TestRecommendationPipelineResult) else None,
            validation if isinstance(validation, ValidationEvidenceResult) else None,
        )
        readiness = await self._stage(
            executions,
            "readiness",
            lambda: self._readiness.decide(
                ReadinessDecisionRequest(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    pull_request_number=request.pull_request_number,
                    task_id=task_id,
                    context=context,
                    code_change=code_change,
                    impact=impact,
                    risk=risk,
                    tests=tests,
                    validation=validation,
                    run_missing_stages=False,
                )
            ),
        )
        ordered = [executions[name] for name, _, _ in _STAGE_ORDER]
        snapshot = None
        report_error = None
        try:
            snapshot = self._reports.record(
                AnalysisReportRequest(
                    repository_id=request.repository_id,
                    pull_request_id=request.pull_request_id,
                    pull_request_number=request.pull_request_number,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    task_id=task_id,
                    generated_at=request.generated_at,
                    context=context,
                    code_change=code_change,
                    impact=impact,
                    risk=risk,
                    tests=tests,
                    validation=validation,
                    readiness=readiness if isinstance(readiness, ReadinessDecisionResult) else None,
                    stage_executions=ordered,
                )
            )
            ordered = list(snapshot.stage_executions)
        except Exception as exc:  # noqa: BLE001 — the report must show the failure
            report_error = _reason(exc)
        explanations = None
        explanation_error = None
        if self._explanations is not None:
            try:
                explanations = await self._explanations.explain(
                    context=context,
                    code_change=code_change,
                    impact=impact,
                    task_id=task_id,
                    tests=tests if isinstance(tests, TestRecommendationPipelineResult) else None,
                    withheld=_unverified_inputs(snapshot),
                )
            except Exception as exc:  # noqa: BLE001 — explanations never fail the pipeline
                explanation_error = _reason(exc)
        return AcceptancePipelineResult(
            repository_id=request.repository_id,
            pull_request_id=request.pull_request_id,
            pull_request_number=request.pull_request_number,
            base_revision=request.base_revision,
            head_revision=request.head_revision,
            task_id=task_id,
            base_branch_tip=base_tip,
            head_commit_sha=head_sha,
            stage_executions=ordered,
            context=context,
            code_change=code_change,
            impact=impact,
            risk=risk,
            tests=tests,
            validation=validation,
            readiness=readiness if isinstance(readiness, ReadinessDecisionResult) else None,
            snapshot=snapshot,
            report_error=report_error,
            run_started_at=run_started_at,
            run_completed_at=self._clock(),
            model_explanations=explanations,
            model_explanation_error=explanation_error,
            model_usage=(
                None
                if self._usage_recorder is None
                else self._usage_recorder.summary()  # type: ignore[union-attr]
            ),
        )

    async def _stage(self, executions: dict[str, StageExecutionRecord], name: str, call):
        blocked = _blocked_reason(executions, name)
        if blocked is not None:
            executions[name] = _execution(
                name,
                StageExecutionStatus.BLOCKED,
                reason=blocked[0],
                blocked_by=blocked[1],
            )
            logger.info("acceptance_pipeline stage=%s status=blocked", name)
            return None
        started = time.monotonic()
        logger.info("acceptance_pipeline stage=%s status=start", name)
        try:
            result = await call()
        except Exception as exc:  # noqa: BLE001 — preserve the failure; do not invent a result
            elapsed = time.monotonic() - started
            executions[name] = _execution(
                name,
                StageExecutionStatus.FAILED,
                reason=_reason(exc),
            )
            logger.warning(
                "acceptance_pipeline stage=%s status=failed elapsed=%.2fs error=%s",
                name,
                elapsed,
                type(exc).__name__,
            )
            return None
        elapsed = time.monotonic() - started
        executions[name] = _execution(name, StageExecutionStatus.COMPLETED)
        logger.info(
            "acceptance_pipeline stage=%s status=completed elapsed=%.2fs",
            name,
            elapsed,
        )
        return result


_STAGE_ORDER: tuple[tuple[str, str, str], ...] = (
    ("context", "1-3", "context"),
    ("code_change", "4-6", "code_change"),
    ("impact", "7", "impact"),
    ("risk", "8", "risk"),
    ("tests", "9", "tests"),
    ("validation", "10", "validation"),
    ("readiness", "11", "readiness"),
)


def create_acceptance_pipeline(
    *,
    options: E2ECheckoutOptions | None = None,
    store: object | None = None,
    llm: LLMService | None = None,
    records: CheckoutSourceRecords | None = None,
    mapping_review_store: MappingReviewStoreProtocol | None = None,
    clock: Callable[[], datetime] | None = None,
    data_mode: CiDataMode | None = None,
    github_client: GitHubClient | None = None,
) -> AcceptancePipelineService:
    """Wire the existing services for the POC source records.

    There is no FastAPI dependency and no public route. Each run computes
    context, code change, extraction, and impact once and hands those results
    to the downstream modules. Mapping-review decisions are read from the
    configured mapping store and snapshots are written to the configured
    report store, so history is preserved across runs.

    ``llm`` enables Module 4–6 and 9 model explanations. They read the deterministic
    stage results after the snapshot is recorded. The impact instance shared
    with risk and readiness never receives the model.

    ``data_mode`` selects mock vs hybrid provider injection. Hybrid requires a
    live ``github_client`` (no silent mock GitHub fallback).
    """
    settings = get_settings()
    providers, _provenance = create_providers_for_data_mode(
        data_mode,
        world="poc",
        options=options,
        records=records,
        settings=settings,
        github_client=github_client,
    )
    context_service = ChangeIntelligenceService(
        providers,
        mapping_review_store=mapping_review_store or get_mapping_review_store(settings),
    )
    change_analysis = ChangeAnalysisService(context_service, providers)
    snapshot = providers.repository_snapshot
    from app.change_intelligence.providers.github_live_snapshot import (
        LiveRepositorySnapshotProvider,
    )
    from app.change_intelligence.analysis.python_parser import (
        DEFAULT_MAX_FILES_PER_EXTRACTION,
    )

    # Live safety net: even if a caller forgets extraction_paths, never Contents-fetch
    # hundreds of inventory files during Module 9 relationship analysis.
    live_snapshot = isinstance(snapshot, LiveRepositorySnapshotProvider)
    extraction = DependencyExtractionService(
        snapshot,
        memoize=True,
        max_files=120 if live_snapshot else DEFAULT_MAX_FILES_PER_EXTRACTION,
    )
    from app.llm.usage import UsageRecordingLLM

    recorded_llm = None if llm is None else UsageRecordingLLM(llm)
    impact = RepositoryImpactService(
        snapshot,
        extraction,
        change_analysis_service=change_analysis,
        traversal_limits=TraversalLimits(),
        scope_llm=recorded_llm,  # type: ignore[arg-type]
    )
    risk = ChangeRiskAssessmentService(
        impact,
        ChangeRiskAggregationService(get_repository_risk_evaluator_registry()),
        continuous_integration=providers.continuous_integration,
        historical_reliability=providers.historical_reliability,
        github_client=github_client,
    )
    if not getattr(providers.historical_reliability, "is_mock_provider", False) and providers.historical_reliability is not None:
        risk._aggregation = ChangeRiskAggregationService(
            get_repository_risk_evaluator_registry(include_historical=True)
        )
    tests = create_test_pipeline_service(providers=providers, extraction=extraction)
    validation = ValidationEvidenceService(
        providers.continuous_integration,
        validation_records=providers.validation_evidence,
    )
    readiness = ReadinessDecisionService(
        context_service=context_service,
        change_analysis_service=change_analysis,
        impact_service=impact,
        risk_service=risk,
        test_pipeline_service=tests,
        validation_service=validation,
    )
    return AcceptancePipelineService(
        context_service,
        change_analysis,
        impact,
        risk,
        tests,
        validation,
        readiness,
        create_analysis_report_service(store if store is not None else get_analysis_report_store()),
        None
        if recorded_llm is None or not get_settings().ci_model_explanations
        else ModelExplanationService(recorded_llm),  # type: ignore[arg-type]
        clock=clock,
        usage_recorder=recorded_llm,
        cross_task_llm=recorded_llm,
        github_client=github_client,
    )


def _unverified_inputs(snapshot: AnalysisReportSnapshot | None) -> dict[str, str]:
    """Model inputs Module 12 did not identity-verify for this request.

    Code change carries no revision, so it is accepted on the same terms readiness
    uses: a matched context for the same pull request.
    """
    if snapshot is None:
        reason = "Module 12 did not record stage identity, so no result was sent to the model."
        return {"code_change": reason, "impact": reason, "tests": reason}
    identity = {stage.name: stage.identity_status for stage in snapshot.stages}
    withheld: dict[str, str] = {}
    if identity.get("context") != "matched" or identity.get("code_change") not in {
        "matched",
        "revision_unverifiable",
    }:
        withheld["code_change"] = (
            f"Module 12 identity is context={identity.get('context')}, "
            f"code_change={identity.get('code_change')}, so task and code text were not sent to the model."
        )
    if identity.get("impact") != "matched":
        withheld["impact"] = (
            f"Module 12 identity is impact={identity.get('impact')}, "
            "so the scope comparison was not sent to the model."
        )
    if identity.get("tests") != "matched":
        withheld["tests"] = (
            f"Module 12 identity is tests={identity.get('tests')}, "
            "so the test recommendations were not sent to the model."
        )
    return withheld


def _apply_override(override, context, code_change, impact, risk, tests, validation):
    if override is None:
        return context, code_change, impact, risk, tests, validation
    values = {
        "context": context,
        "code_change": code_change,
        "impact": impact,
        "risk": risk,
        "tests": tests,
        "validation": validation,
    }
    current = values.get(override.stage)
    if current is None:
        return context, code_change, impact, risk, tests, validation
    updates: dict[str, object] = {}
    if override.repository_id is not None:
        updates["repository_id"] = override.repository_id
    if override.pull_request_id is not None:
        updates["pull_request_id"] = override.pull_request_id
    if override.pull_request_number is not None:
        updates["pull_request_number"] = override.pull_request_number
    revision_field = "revision" if override.stage in {"tests", "validation"} else "head_revision"
    if override.head_revision is not None:
        updates[revision_field] = override.head_revision
    if override.clear_head_revision:
        updates[revision_field] = None
    if updates:
        values[override.stage] = current.model_copy(update=updates)
    return (
        values["context"],
        values["code_change"],
        values["impact"],
        values["risk"],
        values["tests"],
        values["validation"],
    )


def _blocked_reason(
    executions: dict[str, StageExecutionRecord], name: str
) -> tuple[str, str] | None:
    for dependency in _BLOCKED_BY.get(name, ()):
        record = executions.get(dependency)
        if record is None:
            continue
        if record.execution_status in {
            StageExecutionStatus.FAILED,
            StageExecutionStatus.BLOCKED,
        }:
            return (
                f"Not executed because {dependency} {record.execution_status.value}: {record.reason}",
                dependency,
            )
    return None


def _execution(
    name: str,
    status: StageExecutionStatus,
    *,
    reason: str | None = None,
    blocked_by: str | None = None,
) -> StageExecutionRecord:
    return StageExecutionRecord(
        name=name,
        execution_status=status,
        identity_status="not_supplied",
        reason=reason,
        blocked_by=blocked_by,
    )


def _reason(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"
