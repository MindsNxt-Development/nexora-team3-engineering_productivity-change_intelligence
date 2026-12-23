"""Phase 5.5.6 — end-to-end change risk assessment orchestration.

Assembles snapshot → extraction/graph → impact → scope → CI → historical
evidence into ``RiskEvaluationInput``, then invokes ``ChangeRiskAggregationService``.

Does not duplicate evaluator logic. Missing evidence never becomes zero / pass /
clean history. No public HTTP route.
"""

from __future__ import annotations

from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.risk.aggregation import (
    ChangeRiskAggregationService,
)
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationProvider,
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.historical_reliability import (
    HistoricalReliabilityAvailability,
    HistoricalReliabilityProvider,
    HistoricalReliabilityResult,
)
from app.change_intelligence.schemas.repository_impact import (
    ScopeComparisonAvailability,
    UnifiedImpactAnalysisResult,
)
from app.change_intelligence.schemas.risk import RiskAssessmentRequest
from app.change_intelligence.schemas.risk_assessment_run import (
    ChangeRiskAssessmentRunRequest,
    ChangeRiskAssessmentRunResult,
)


def _impact_matches(
    impact: UnifiedImpactAnalysisResult, request: ChangeRiskAssessmentRunRequest
) -> bool:
    scope_requested = (
        impact.scope is not None
        and impact.scope.availability != ScopeComparisonAvailability.SKIPPED_NOT_REQUESTED
    )
    return (
        impact.repository_id == request.repository_id
        and impact.base_revision == request.base_revision
        and impact.head_revision == request.head_revision
        and impact.pull_request_number == request.pull_request_number
        and impact.task_id == request.task_id
        and request.paths is None
        and scope_requested == request.include_scope
    )


class ChangeRiskAssessmentService:
    """Orchestrate existing CI analysis services into one ChangeRiskAssessment."""

    def __init__(
        self,
        impact_service: RepositoryImpactService,
        aggregation_service: ChangeRiskAggregationService,
        *,
        continuous_integration: ContinuousIntegrationProvider | None = None,
        historical_reliability: HistoricalReliabilityProvider | None = None,
        github_client=None,
    ) -> None:
        self._impact = impact_service
        self._aggregation = aggregation_service
        self._ci = continuous_integration
        self._historical = historical_reliability
        self._github = github_client

    @property
    def impact_service(self) -> RepositoryImpactService:
        return self._impact

    @property
    def aggregation_service(self) -> ChangeRiskAggregationService:
        return self._aggregation

    async def assess(
        self,
        request: ChangeRiskAssessmentRunRequest,
        *,
        impact: UnifiedImpactAnalysisResult | None = None,
    ) -> ChangeRiskAssessmentRunResult:
        """Run the full internal pipeline and return a unified assessment.

        ``impact`` reuses an existing Module 7 result when its repository,
        revisions, and pull request match the request; otherwise impact is
        recomputed.
        """
        orchestration_limitations: list[str] = [
            "End-to-end risk assessment is not a production failure probability",
            "Missing upstream evidence does not become zero / pass / clean history",
        ]

        impact, impact_notes = await self._assemble_impact(request, supplied=impact)
        orchestration_limitations.extend(impact_notes)

        ci_validation, ci_notes, ci_available = await self._assemble_ci(request)
        orchestration_limitations.extend(ci_notes)

        historical, hr_notes, hr_available = await self._assemble_historical(request)
        orchestration_limitations.extend(hr_notes)
        historical_real = self._historical is not None and not getattr(
            self._historical, "is_mock_provider", False
        )
        if not historical_real:
            historical = None
        else:
            self._ensure_historical_evaluator()
        impact, source_notes = await self._attach_sources(impact, request)
        orchestration_limitations.extend(source_notes)
        other_open = await self._other_open_pull_requests(request)

        risk_request = RiskAssessmentRequest(
            repository_id=request.repository_id,
            base_revision=request.base_revision,
            head_revision=request.head_revision,
            pull_request_number=request.pull_request_number,
            task_id=request.task_id,
            impact_analysis_id=impact.analysis_id if impact else None,
            phase4_analysis_id=(
                impact.scope.phase4_analysis.analysis_id
                if impact
                and impact.scope
                and impact.scope.phase4_analysis is not None
                else None
            ),
            include_ci_validation=request.include_ci_validation,
            include_historical_reliability=request.include_historical_reliability,
            weight_config=request.weight_config,
            explanation=request.explanation,
        )
        context = RiskEvaluationInput(
            request=risk_request,
            impact=impact,
            ci_validation=ci_validation,
            historical_reliability=historical,
            weight_config=request.weight_config or self._weights(historical_real),
            historical_provider_real=historical_real,
            other_open_pr_sources=other_open,
        )
        assessment = self._aggregation.assess(context)

        merged_limitations = list(
            dict.fromkeys([*assessment.limitations, *orchestration_limitations])
        )
        assessment = assessment.model_copy(update={"limitations": merged_limitations})

        explanation = (
            f"End-to-end risk assessment for {request.repository_id} "
            f"({request.base_revision[:8]}…→{request.head_revision[:8]}…). "
            f"impact={'yes' if impact else 'no'}, "
            f"ci={'yes' if ci_available else 'no'}, "
            f"historical={'yes' if hr_available else 'no'}. "
            f"{assessment.explanation}"
        )
        return ChangeRiskAssessmentRunResult(
            request=request,
            assessment=assessment,
            impact_analysis_id=impact.analysis_id if impact else None,
            phase4_analysis_id=risk_request.phase4_analysis_id,
            ci_validation_available=ci_available,
            historical_reliability_available=hr_available,
            orchestration_limitations=list(dict.fromkeys(orchestration_limitations)),
            explanation=explanation,
        )

    def _ensure_historical_evaluator(self) -> None:
        from app.change_intelligence.analysis.risk.historical_reliability import (
            HistoricalReliabilityEvaluator,
        )
        from app.change_intelligence.schemas.risk import RiskDimension

        registry = self._aggregation.registry
        if all(item.dimension != RiskDimension.HISTORICAL_RELIABILITY for item in registry.evaluators()):
            registry._evaluators.append(HistoricalReliabilityEvaluator())

    def _weights(self, historical_real: bool):
        from app.change_intelligence.schemas.risk import (
            HISTORICAL_RISK_DIMENSION_WEIGHTS,
            RiskWeightConfig,
            default_risk_weight_config,
        )

        if historical_real:
            return RiskWeightConfig(weights=dict(HISTORICAL_RISK_DIMENSION_WEIGHTS))
        return default_risk_weight_config()

    async def _attach_sources(self, impact, request):
        if impact is None:
            return impact, []
        notes: list[str] = []
        updates: dict = {}
        # Always reload the inventory so reverse callers outside the changed files are visible.
        if True:
            paths = [
                item.path
                for item in impact.change_summary.file_changes
                if str(getattr(item.change_kind, "value", item.change_kind)) != "unchanged"
            ]
            try:
                from app.change_intelligence.schemas.repository_snapshot import (
                    RepositoryPathInventoryRequest,
                )

                inventory = await self._impact._snapshots.list_paths(
                    RepositoryPathInventoryRequest(
                        repository_id=request.repository_id,
                        revision=request.head_revision,
                    )
                )
                paths = sorted(set(paths) | set(inventory.paths))[:400]
                maps = await self._impact._load_content_maps(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    paths=paths,
                )
                updates["base_sources"] = {
                    path: body for path, body in maps["base_content"].items() if isinstance(body, str)
                }
                updates["head_sources"] = {
                    path: body for path, body in maps["head_content"].items() if isinstance(body, str)
                }
            except Exception as exc:  # noqa: BLE001
                notes.append(f"Source content unavailable: {exc}")
        if updates:
            impact = impact.model_copy(update=updates)
        return impact, notes

    async def _other_open_pull_requests(self, request) -> dict[str, dict[str, str]]:
        github = self._github or getattr(getattr(self._impact, "_snapshots", None), "_client", None)
        if github is None or not hasattr(github, "list_pull_requests") or request.pull_request_number is None:
            return {}
        repository = request.repository_id.split("github:repository:")[-1]
        if "/" not in repository:
            return {}
        owner, repo = repository.split("/", 1)
        found: dict[str, dict[str, str]] = {}
        try:
            pulls, _more = await github.list_pull_requests(owner, repo, state="open", page=1, per_page=30)
        except Exception:  # noqa: BLE001
            return {}
        for pull in pulls:
            number = int(pull.get("number") or 0)
            if not number or number == int(request.pull_request_number):
                continue
            head = str((pull.get("head") or {}).get("sha") or "")
            if not head:
                continue
            try:
                files, _ = await github.list_pull_request_files(owner, repo, number, per_page=100)
                paths = [str(item.get("filename")) for item in files if item.get("filename")]
                from app.change_intelligence.schemas.repository_snapshot import RepositorySnapshotRequest

                snap = await self._impact._snapshots.get_snapshot(
                    RepositorySnapshotRequest(repository_id=request.repository_id, revision=head, paths=paths)
                )
                found[str(number)] = {
                    item.path: item.content for item in snap.files if item.content
                }
            except Exception:  # noqa: BLE001
                continue
        return found

    async def assemble_evaluation_context(
        self, request: ChangeRiskAssessmentRunRequest
    ) -> tuple[RiskEvaluationInput, list[str]]:
        """Assemble evidence context without aggregating (for tests / callers)."""
        limitations: list[str] = []
        impact, notes = await self._assemble_impact(request)
        limitations.extend(notes)
        ci_validation, notes, _ = await self._assemble_ci(request)
        limitations.extend(notes)
        historical, notes, _ = await self._assemble_historical(request)
        limitations.extend(notes)
        historical_real = self._historical is not None and not getattr(
            self._historical, "is_mock_provider", False
        )
        if not historical_real:
            historical = None
        impact, notes = await self._attach_sources(impact, request)
        limitations.extend(notes)
        other_open = await self._other_open_pull_requests(request)
        risk_request = RiskAssessmentRequest(
            repository_id=request.repository_id,
            base_revision=request.base_revision,
            head_revision=request.head_revision,
            pull_request_number=request.pull_request_number,
            task_id=request.task_id,
            impact_analysis_id=impact.analysis_id if impact else None,
            include_ci_validation=request.include_ci_validation,
            include_historical_reliability=request.include_historical_reliability,
            weight_config=request.weight_config,
        )
        return (
            RiskEvaluationInput(
                request=risk_request,
                impact=impact,
                ci_validation=ci_validation,
                historical_reliability=historical,
                weight_config=request.weight_config or self._weights(historical_real),
                historical_provider_real=historical_real,
                other_open_pr_sources=other_open,
            ),
            limitations,
        )

    async def _assemble_impact(
        self,
        request: ChangeRiskAssessmentRunRequest,
        *,
        supplied: UnifiedImpactAnalysisResult | None = None,
    ) -> tuple[UnifiedImpactAnalysisResult | None, list[str]]:
        try:
            if supplied is not None and _impact_matches(supplied, request):
                impact = supplied
            else:
                impact = await self._impact.analyze(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    paths=request.paths,
                    pull_request_number=request.pull_request_number,
                    task_id=request.task_id,
                    include_scope=request.include_scope,
                )
            notes: list[str] = []
            if impact.coverage.incomplete_coverage:
                notes.append(
                    "Repository snapshot/extraction coverage is incomplete — "
                    "limitations preserved on impact result"
                )
            if request.pull_request_number is None and request.include_scope:
                notes.append(
                    "Repository impact ran without PR identity; "
                    "scope comparison cannot invent task mappings"
                )
            return impact, notes
        except Exception as exc:  # noqa: BLE001 — preserve failure explicitly
            return None, [
                f"Impact analysis failed: {exc}",
                "Impact failure is not treated as zero repository risk",
            ]

    async def _assemble_ci(
        self, request: ChangeRiskAssessmentRunRequest
    ) -> tuple[
        ContinuousIntegrationValidationResult | None,
        list[str],
        bool,
    ]:
        if not request.include_ci_validation:
            return None, ["CI validation not requested"], False
        if self._ci is None:
            return None, [
                "ContinuousIntegrationProvider not configured",
                "Missing CI provider is not treated as passing checks",
            ], False
        if request.pull_request_number is None:
            return None, [
                "CI validation skipped — no pull request number supplied",
                "Missing CI evidence is not treated as a passing result",
            ], False
        try:
            result = await self._ci.get_validation_for_pull_request(
                request.repository_id,
                request.pull_request_number,
                expected_commit_sha=request.head_revision,
            )
            available = (
                result.availability
                != ContinuousIntegrationValidationAvailability.UNAVAILABLE
                and bool(result.checks)
            )
            notes: list[str] = []
            if not available:
                notes.append(
                    "CI provider returned unavailable or empty check evidence"
                )
            notes.extend(result.limitations)
            return result, notes, available
        except Exception as exc:  # noqa: BLE001
            return None, [
                f"CI provider failed: {exc}",
                "CI provider failure is not treated as passing checks",
            ], False

    async def _assemble_historical(
        self, request: ChangeRiskAssessmentRunRequest
    ) -> tuple[HistoricalReliabilityResult | None, list[str], bool]:
        if not request.include_historical_reliability:
            return None, ["Historical reliability not requested"], False
        if self._historical is None:
            return None, [
                "HistoricalReliabilityProvider not configured",
                "Missing historical provider is not treated as clean history",
            ], False
        try:
            result = await self._historical.get_reliability_for_repository(
                request.repository_id,
            )
            available = (
                result.availability
                != HistoricalReliabilityAvailability.UNAVAILABLE
            )
            notes: list[str] = []
            if not available:
                notes.append("Historical provider returned unavailable evidence")
            notes.extend(result.limitations)
            return result, notes, available
        except Exception as exc:  # noqa: BLE001
            return None, [
                f"Historical provider failed: {exc}",
                "Historical provider failure is not treated as clean history",
            ], False
