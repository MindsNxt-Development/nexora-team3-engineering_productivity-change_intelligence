"""Structured Module 12 report sections copied from supplied results.

Sections restate existing fields. They do not invent evidence, scores, or
execution outcomes. Timestamp keys are not copied.
"""

from __future__ import annotations

from typing import Any

from app.change_intelligence.schemas.analysis import CodeChangeAnalysisResponse
from app.change_intelligence.schemas.context import AnalysisContext
from app.change_intelligence.schemas.readiness import ReadinessDecisionResult
from app.change_intelligence.schemas.repository_impact import UnifiedImpactAnalysisResult
from app.change_intelligence.schemas.risk import ChangeRiskAssessment
from app.change_intelligence.schemas.test_pipeline import TestRecommendationPipelineResult
from app.change_intelligence.schemas.validation_evidence import ValidationEvidenceResult

SECTION_ORDER: tuple[tuple[str, str, str], ...] = (
    ("pr_overview", "PR overview", "context"),
    ("task_understanding", "Task understanding", "code_change"),
    ("code_change_scope", "Code change and scope analysis", "code_change"),
    ("impact", "Dependency and impact findings", "impact"),
    ("risk", "Risk assessment", "risk"),
    ("test_recommendations", "Test recommendations and reliability", "tests"),
    ("validation", "Validation and CI evidence", "validation"),
    ("readiness", "Readiness decision", "readiness"),
    ("decision_items", "Blockers, conditions, warnings, and missing evidence", "readiness"),
    ("provenance", "Evidence and provenance index", "report"),
)


def build_report_sections(
    *,
    context: AnalysisContext | None,
    code_change: CodeChangeAnalysisResponse | None,
    impact: UnifiedImpactAnalysisResult | None,
    risk: ChangeRiskAssessment | None,
    tests: TestRecommendationPipelineResult | None,
    validation: ValidationEvidenceResult | None,
    readiness: ReadinessDecisionResult | None,
    stages: list[dict[str, Any]],
    executions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return section dicts in the fixed report order."""
    stage_by_name = {str(stage["name"]): stage for stage in stages}
    execution_by_name = {str(item["name"]): item for item in executions}
    builders = {
        "pr_overview": lambda: _overview(context),
        "task_understanding": lambda: _task(code_change),
        "code_change_scope": lambda: _scope(code_change),
        "impact": lambda: _impact(impact),
        "risk": lambda: _risk(risk),
        "test_recommendations": lambda: _tests(tests),
        "validation": lambda: _validation(validation),
        "readiness": lambda: _readiness(readiness),
        "decision_items": lambda: _decisions(readiness),
        "provenance": lambda: _provenance(stages, executions),
    }
    sections: list[dict[str, Any]] = []
    for section_id, title, source in SECTION_ORDER:
        present, accepted, identity = _acceptance(stage_by_name.get(source))
        execution = execution_by_name.get(source)
        if source == "report":
            present, accepted = True, False
            identity = "not_supplied"
        try:
            summary, facts = builders[section_id]()
        except AttributeError:
            summary, facts = (
                "The supplied result did not include every field used by this section.",
                [],
            )
        if execution is not None and execution.get("execution_status") in {
            "failed",
            "blocked",
            "not_executed",
        }:
            present = False
            accepted = False
            reason = execution.get("reason") or execution["execution_status"]
            blocked = execution.get("blocked_by")
            summary = str(reason)
            facts = [
                _fact("execution_status", execution["execution_status"]),
                _fact("blocked_by", blocked),
            ]
        elif not present:
            summary = summary or "Result was not supplied."
        sections.append(
            {
                "section_id": section_id,
                "title": title,
                "source_stage": source,
                "present": present,
                "evidence_accepted": accepted,
                "summary": _summary(summary),
                "facts": [
                    *facts,
                    _fact("identity_status", identity),
                ],
            }
        )
    return sections


def default_stage_executions(stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Execution records implied by stage presence when the caller supplied none."""
    records: list[dict[str, Any]] = []
    for stage in stages:
        present = bool(stage["present"])
        records.append(
            {
                "name": stage["name"],
                "execution_status": "completed" if present else "not_supplied",
                "identity_status": stage["identity_status"],
                "reason": None,
                "blocked_by": None,
            }
        )
    return records


def align_stage_executions(
    executions: list[dict[str, Any]], stages: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Copy identity from the stage check onto completed executions.

    Failed, blocked, and not-executed records keep their execution status.
    Their identity status stays ``not_supplied`` unless a result was stored.
    """
    by_name = {str(stage["name"]): stage for stage in stages}
    aligned: list[dict[str, Any]] = []
    for record in executions:
        stage = by_name.get(str(record["name"]))
        updated = dict(record)
        if (
            stage is not None
            and updated.get("execution_status") == "completed"
            and stage["present"]
        ):
            updated["identity_status"] = stage["identity_status"]
        aligned.append(updated)
    return aligned


def _acceptance(stage: dict[str, Any] | None) -> tuple[bool, bool, str]:
    if stage is None:
        return False, False, "not_supplied"
    present = bool(stage["present"])
    identity = str(stage["identity_status"])
    return present, present and identity == "matched", identity


def _summary(value: str | None) -> str:
    text = (value or "").strip()
    return text or "No upstream summary was supplied."


def _fact(name: str, value: Any = None, items: list[str] | None = None) -> dict[str, Any]:
    rendered: str | None
    if value is None:
        rendered = None
    else:
        rendered = str(getattr(value, "value", value))
    return {"name": name, "value": rendered, "items": list(items or [])}


def _texts(values: list[Any], limit: int = 20) -> list[str]:
    rendered = [str(getattr(item, "value", item)) for item in values if item is not None]
    return rendered[:limit]


def _overview(context: AnalysisContext | None) -> tuple[str, list[dict[str, Any]]]:
    if context is None:
        return "Context was not supplied.", []
    pull_request = context.pull_request
    association = context.task_association
    return association.explanation, [
        _fact("repository_id", context.repository.repository_id),
        _fact("pull_request_id", pull_request.pull_request_id),
        _fact("pull_request_number", pull_request.number),
        _fact("title", pull_request.title),
        _fact("state", pull_request.state),
        _fact("base_branch", context.base_branch.name),
        _fact("base_branch_tip", context.base_branch.commit_sha),
        _fact("head_branch", context.head_branch.name),
        _fact("head_commit_sha", context.head_branch.commit_sha),
        _fact("creator_login", None if pull_request.creator is None else pull_request.creator.login),
        _fact(
            "contributor_logins",
            items=[item.login or "" for item in pull_request.contributors],
        ),
        _fact(
            "commit_author_logins",
            items=[item.author.login or "" for item in context.commits if item.author is not None],
        ),
        _fact(
            "task_assignee_employee_id",
            None if context.task_assignee is None else context.task_assignee.employee_id,
        ),
        _fact("task_association_status", association.status),
        _fact("task_association_method", association.method),
        _fact("task_id", association.task_id),
        _fact("changed_files", items=[item.path for item in context.changed_files]),
    ]


def _analysis(code_change: CodeChangeAnalysisResponse | None):
    if code_change is None or not code_change.analyses:
        return None
    return code_change.analyses[0]


def _task(code_change: CodeChangeAnalysisResponse | None) -> tuple[str, list[dict[str, Any]]]:
    analysis = _analysis(code_change)
    understanding = None if analysis is None else analysis.task_understanding
    if understanding is None:
        if code_change is None:
            return "Code-change analysis was not supplied.", []
        return code_change.explanation, [
            _fact("code_change_status", code_change.status),
            _fact(
                "unresolved_mapping_ids",
                items=[item.mapping_id for item in code_change.unresolved_mappings],
            ),
        ]
    return understanding.summary, [
        _fact("task_id", understanding.task_id),
        _fact("title", understanding.title),
        _fact("completeness", understanding.completeness),
        _fact(
            "requirements",
            items=[item.statement for item in understanding.requirements],
        ),
        _fact(
            "acceptance_criteria",
            items=[item.statement for item in understanding.acceptance_criteria],
        ),
        _fact(
            "missing_information",
            items=[item.code for item in understanding.missing_information],
        ),
        _fact("assignee_employee_id", understanding.assignee_employee_id),
    ]


def _scope(code_change: CodeChangeAnalysisResponse | None) -> tuple[str, list[dict[str, Any]]]:
    analysis = _analysis(code_change)
    if code_change is None:
        return "Code-change analysis was not supplied.", []
    if analysis is None:
        return code_change.explanation, [
            _fact("status", code_change.status),
            _fact(
                "unresolved_mappings",
                items=[item.explanation for item in code_change.unresolved_mappings],
            ),
        ]
    overall = analysis.overall
    return overall.summary, [
        _fact("status", analysis.status),
        _fact("overall_scope_classification", overall.overall_scope_classification),
        _fact("changed_paths", items=[item.path for item in analysis.file_analyses]),
        _fact("in_scope_paths", items=overall.in_scope_paths),
        _fact("out_of_scope_paths", items=overall.out_of_scope_paths),
        _fact("uncertain_paths", items=overall.uncertain_paths),
        _fact("missing_evidence", items=overall.missing_evidence),
        _fact("limitations", items=overall.limitations),
        _fact("change_summary", analysis.change_summary.summary),
    ]


def _impact(impact: UnifiedImpactAnalysisResult | None) -> tuple[str, list[dict[str, Any]]]:
    if impact is None:
        return "Impact analysis was not supplied.", []
    return impact.explanation, [
        _fact("analysis_id", impact.analysis_id),
        _fact("status", impact.status),
        _fact("repository_id", impact.repository_id),
        _fact("base_revision", impact.base_revision),
        _fact("head_revision", impact.head_revision),
        _fact("pull_request_number", impact.pull_request_number),
        _fact("incomplete_coverage", impact.coverage.incomplete_coverage),
        _fact(
            "unresolved_dependencies",
            items=[f"{item.label}: {item.explanation}" for item in impact.unresolved_dependencies],
        ),
        _fact("finding_count", len(impact.findings)),
        _fact("limitations", items=impact.limitations),
    ]


def _risk(risk: ChangeRiskAssessment | None) -> tuple[str, list[dict[str, Any]]]:
    if risk is None:
        return "Risk assessment was not supplied.", []
    return risk.explanation, [
        _fact("assessment_id", risk.assessment_id),
        _fact("status", risk.status),
        _fact("repository_id", risk.repository_id),
        _fact("base_revision", risk.base_revision),
        _fact("head_revision", risk.head_revision),
        _fact("overall_level", risk.overall_level),
        _fact("overall_score", risk.overall_score),
        _fact("overall_confidence", risk.overall_confidence),
        _fact("coverage_meets_minimum", risk.coverage.meets_minimum),
        _fact("scored_dimensions", items=_texts(list(risk.coverage.scored_dimensions))),
        _fact("unscored_dimensions", items=_texts(list(risk.coverage.unscored_dimensions))),
        _fact(
            "dimension_scores",
            items=[
                f"{dimension.dimension.value}:score={dimension.score}:scored={dimension.scored}"
                for dimension in risk.dimensions
            ],
        ),
        _fact("limitations", items=risk.limitations),
        _fact(
            "claims_production_failure_probability",
            risk.claims_production_failure_probability,
        ),
    ]


def _tests(tests: TestRecommendationPipelineResult | None) -> tuple[str, list[dict[str, Any]]]:
    if tests is None:
        return "Test recommendation pipeline was not supplied.", []
    recommendations = tests.recommendations
    discovery = tests.discovery
    reliability = tests.reliability
    recommendation_count = 0 if recommendations is None else len(recommendations.recommendations)
    return tests.explanation, [
        _fact("result_id", tests.result_id),
        _fact("status", tests.status),
        _fact("repository_id", tests.repository_id),
        _fact("base_revision", tests.base_revision),
        _fact("revision", tests.revision),
        _fact("discovery_status", None if discovery is None else discovery.status),
        _fact("recommendation_count", recommendation_count),
        _fact("reliability_status", None if reliability is None else reliability.status),
        _fact("limitations", items=tests.limitations),
    ]


def _validation(validation: ValidationEvidenceResult | None) -> tuple[str, list[dict[str, Any]]]:
    if validation is None:
        return "Validation evidence was not supplied.", []
    return validation.explanation, [
        _fact("result_id", validation.result_id),
        _fact("repository_id", validation.repository_id),
        _fact("revision", validation.revision),
        _fact("base_revision", validation.base_revision),
        _fact("provider_status", validation.provider_status),
        _fact("evidence_completeness", validation.evidence_completeness),
        _fact("required_checks_configured", validation.required_checks_configured),
        _fact("required_check_names", items=validation.required_check_names),
        _fact(
            "checks",
            items=[
                f"{check.name}:{check.observed_result.value}:{check.execution_status.value}"
                for check in validation.checks
            ],
        ),
        _fact(
            "recommendation_traces",
            items=[
                f"{trace.recommendation_id}:covered={trace.covered}"
                for trace in validation.recommendation_traces
            ],
        ),
        _fact("limitations", items=validation.limitations),
    ]


def _readiness(readiness: ReadinessDecisionResult | None) -> tuple[str, list[dict[str, Any]]]:
    if readiness is None:
        return "Readiness decision was not supplied.", []
    return readiness.summary, [
        _fact("decision_id", readiness.decision_id),
        _fact("status", readiness.status),
        _fact("repository_id", readiness.repository_id),
        _fact("pull_request_number", readiness.pull_request_number),
        _fact("base_revision", readiness.base_revision),
        _fact("head_revision", readiness.head_revision),
        _fact("task_id", readiness.task_id),
        _fact("claims_production_safety", readiness.claims_production_safety),
        _fact("performs_automatic_actions", readiness.performs_automatic_actions),
        _fact(
            "provenance",
            items=[
                f"{item.source_module.value}:{item.identity_status.value}"
                for item in readiness.provenance
            ],
        ),
        _fact("limitations", items=readiness.limitations),
    ]


def _decisions(readiness: ReadinessDecisionResult | None) -> tuple[str, list[dict[str, Any]]]:
    if readiness is None:
        return "Readiness decision was not supplied.", []
    return readiness.explanation, [
        _fact("blockers", items=[f"{item.blocker_id}:{item.category}" for item in readiness.blockers]),
        _fact(
            "conditions",
            items=[f"{item.condition_id}:{item.category}" for item in readiness.conditions],
        ),
        _fact("warnings", items=[f"{item.warning_id}:{item.category}" for item in readiness.warnings]),
        _fact(
            "missing_evidence",
            items=[
                f"{item.missing_id}:{item.kind.value}:{item.category}"
                for item in readiness.missing_evidence
            ],
        ),
    ]


def _provenance(
    stages: list[dict[str, Any]], executions: list[dict[str, Any]]
) -> tuple[str, list[dict[str, Any]]]:
    execution_by_name = {str(item["name"]): item for item in executions}
    items: list[str] = []
    for stage in stages:
        execution = execution_by_name.get(str(stage["name"]), {})
        items.append(
            ":".join(
                [
                    str(stage["name"]),
                    str(stage.get("result_id")),
                    str(stage["identity_status"]),
                    str(execution.get("execution_status")),
                    str(bool(stage["present"] and stage["identity_status"] == "matched")),
                ]
            )
        )
    return "Provenance lists stage identity and execution. It is not a production-safety claim.", items and [
        _fact("stages", items=items)
    ] or []
