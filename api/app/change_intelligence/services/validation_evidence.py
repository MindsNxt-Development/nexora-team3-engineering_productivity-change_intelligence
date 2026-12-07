"""Internal Module 10 Validation & CI Evidence service (no HTTP route)."""

from __future__ import annotations

from app.change_intelligence.analysis.validation_evidence import (
    assess_validation_evidence,
)
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationProvider,
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.validation_evidence import (
    ValidationEvidenceRequest,
    ValidationEvidenceResult,
    ValidationEvidenceSourceProvider,
    ValidationProviderStatus,
)


class ValidationEvidenceService:
    """Assess supplied or provider-fetched CI evidence for one change.

    Reuses supplied ``ci_validation`` and Phase 5.6 recommendations verbatim;
    never reruns discovery, impact mapping, prioritization, or risk scoring.
    Never executes tests, triggers CI, or calls live services itself — it only
    reads from the injected ``ContinuousIntegrationProvider``.
    """

    def __init__(
        self,
        continuous_integration: ContinuousIntegrationProvider | None = None,
        validation_records: ValidationEvidenceSourceProvider | None = None,
    ) -> None:
        self._ci = continuous_integration
        self._records = validation_records

    async def assess(self, request: ValidationEvidenceRequest) -> ValidationEvidenceResult:
        request, record_notes = await self._with_source_records(request)
        ci_validation, status, provider_name, notes = await self._collect(request)
        return assess_validation_evidence(
            request,
            ci_validation=ci_validation,
            provider_status=status,
            provider_name=provider_name,
            provider_notes=[*notes, *record_notes],
        )

    async def _with_source_records(
        self, request: ValidationEvidenceRequest
    ) -> tuple[ValidationEvidenceRequest, list[str]]:
        """Add explicit execution records from the test-report source.

        Caller-supplied records always win; the source is only read when the
        request carries none. Missing reports stay missing.
        """
        supplied = (
            request.test_executions
            or request.check_executions
            or request.check_configurations
        )
        if self._records is None or supplied or not request.fetch_ci_validation:
            return request, []
        try:
            records = await self._records.get_validation_records(
                request.repository_id,
                request.revision,
                pull_request_number=request.pull_request_number,
            )
        except Exception as exc:  # noqa: BLE001 — preserve failure explicitly
            return request, [
                f"Test report source failed: {type(exc).__name__}: {exc}",
                "A test report failure is not treated as executed tests",
            ]
        notes = list(records.limitations)
        if not records.available:
            return request, notes or ["No test execution records were reported"]
        return (
            request.model_copy(
                update={
                    "test_executions": list(records.test_executions),
                    "check_executions": list(records.check_executions),
                    "check_configurations": list(records.check_configurations),
                }
            ),
            notes,
        )

    async def _collect(
        self, request: ValidationEvidenceRequest
    ) -> tuple[
        ContinuousIntegrationValidationResult | None,
        ValidationProviderStatus | None,
        str,
        list[str],
    ]:
        if request.ci_validation is not None:
            return request.ci_validation, None, "supplied_ci_validation", [
                "CI evidence supplied by caller; provider not called"
            ]
        if not request.fetch_ci_validation:
            return None, ValidationProviderStatus.NOT_CONFIGURED, "none", [
                "CI evidence not requested and not supplied"
            ]
        if self._ci is None:
            return None, ValidationProviderStatus.NOT_CONFIGURED, "none", [
                "ContinuousIntegrationProvider not configured",
                "Missing CI provider is not treated as passing checks",
            ]
        provider_name = type(self._ci).__name__
        try:
            if request.pull_request_number is not None:
                result = await self._ci.get_validation_for_pull_request(
                    request.repository_id,
                    request.pull_request_number,
                    expected_commit_sha=request.revision,
                )
            else:
                result = await self._ci.get_validation_for_revision(
                    request.repository_id, request.revision
                )
        except Exception as exc:  # noqa: BLE001 — preserve failure explicitly
            return None, ValidationProviderStatus.FAILED, provider_name, [
                f"CI provider failed: {type(exc).__name__}: {exc}",
                "CI provider failure is not treated as passing checks",
            ]
        return result, None, provider_name, []
