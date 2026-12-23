"""Redesigned risk factors and normalisation."""

from __future__ import annotations

import pickle
from pathlib import Path

import pytest

from app.change_intelligence.analysis.risk.aggregation import ChangeRiskAggregationService
from app.change_intelligence.analysis.risk.context import RiskEvaluationInput
from app.change_intelligence.analysis.risk.facts import collect_callers
from app.change_intelligence.analysis.risk.registry import RepositoryRiskEvaluatorRegistry
from app.change_intelligence.schemas.repository_impact import UnifiedImpactAnalysisResult
from app.change_intelligence.schemas.risk import (
    DEFAULT_RISK_DIMENSION_WEIGHTS,
    RiskAssessmentRequest,
    RiskDimension,
    RiskLevel,
    aggregate_overall_risk_score,
)
from tests.unit.change_intelligence.test_phase5_5_2_risk_evaluators import _impact, _request


def _captured(cid: str) -> RiskEvaluationInput:
    path = Path("/tmp/risk_audit/inputs") / f"{cid}.pkl"
    if not path.exists():
        pytest.skip("local risk replay inputs are not present")
    data = pickle.loads(path.read_bytes())
    impact = UnifiedImpactAnalysisResult.model_validate(data["impact"])
    impact = impact.model_copy(
        update={
            "base_sources": data["base_content"],
            "head_sources": data["head_content"],
            "base_dependency_graph": impact.base_extraction.dependency_graph if impact.base_extraction else None,
        }
    )
    return RiskEvaluationInput(
        request=RiskAssessmentRequest(repository_id=data["rid"]),
        impact=impact,
    )


def _dims(context: RiskEvaluationInput):
    registry = RepositoryRiskEvaluatorRegistry()
    return {item.dimension: item for item in registry.evaluate_all(context)}


def test_default_weights_are_the_seven_factors() -> None:
    assert set(DEFAULT_RISK_DIMENSION_WEIGHTS) == {
        RiskDimension.BEHAVIOUR_CHANGE,
        RiskDimension.INTERFACE_CHANGE,
        RiskDimension.CROSS_TASK_RISK,
        RiskDimension.BLAST_RADIUS,
        RiskDimension.SCOPE_DEVIATION,
        RiskDimension.VALIDATION,
        RiskDimension.CHANGE_SIZE,
    }
    assert abs(sum(DEFAULT_RISK_DIMENSION_WEIGHTS.values()) - 1.0) < 1e-12
    assert RiskDimension.HISTORICAL_RELIABILITY not in DEFAULT_RISK_DIMENSION_WEIGHTS


def test_overall_keeps_the_worst_factor() -> None:
    context = _captured("leave-3")
    dims = list(_dims(context).values())
    scored = [item for item in dims if item.scored and item.score is not None]
    worst = max(item.score for item in scored)
    covered = sum(item.weight for item in scored)
    average = sum(item.weight * item.score for item in scored) / covered
    score, _level, _coverage = aggregate_overall_risk_score(dims)
    if score is not None:
        assert score == pytest.approx(0.6 * worst + 0.4 * average)


def test_optional_dataclass_field_is_low_interface_risk() -> None:
    dims = _dims(_captured("leave-6"))
    interface = dims[RiskDimension.INTERFACE_CHANGE]
    optional = [factor for factor in interface.factors if "optional member" in factor.summary]
    assert optional
    assert "+10.0" in (optional[0].explanation or "")


def test_added_only_change_has_no_behaviour_or_blast_risk() -> None:
    dims = _dims(_captured("ticketing-1"))
    assert dims[RiskDimension.BEHAVIOUR_CHANGE].score == 0.0
    assert dims[RiskDimension.BLAST_RADIUS].score == 0.0
    assert dims[RiskDimension.INTERFACE_CHANGE].score == 0.0


def test_rename_scores_interface_change() -> None:
    dims = _dims(_captured("ticketing-2"))
    interface = dims[RiskDimension.INTERFACE_CHANGE]
    assert interface.scored and interface.score and interface.score > 0
    assert any("renamed" in factor.summary for factor in interface.factors)


def test_modified_symbol_callers_include_reverse_callers() -> None:
    context = _captured("leave-1")
    impact = context.impact
    callers = collect_callers(
        None,
        "leave/requests.py",
        "submit_request",
        internal_names={"submit_request"},
        sources=impact.head_sources,
    )
    assert "leave/__main__.py::main" in callers.direct_product
    assert any(item.startswith("tests/") for item in callers.direct_test)


def test_scope_failure_withholds_overall() -> None:
    context = _captured("ticketing-5")
    assessment = ChangeRiskAggregationService(RepositoryRiskEvaluatorRegistry()).assess(context)
    # The captured impact has no scope, so Scope Validation is unscored.
    assert assessment.overall_score is None
    assert assessment.overall_level == RiskLevel.INSUFFICIENT_EVIDENCE
    assert "historical_reliability" in assessment.unscored_factors
    assert assessment.unscored_factors["historical_reliability"] == "Not configured"


def test_missing_impact_is_unscored_not_zero() -> None:
    context = RiskEvaluationInput(request=_request(), impact=None)
    dims = _dims(context)
    for dimension in (
        RiskDimension.BEHAVIOUR_CHANGE,
        RiskDimension.INTERFACE_CHANGE,
        RiskDimension.BLAST_RADIUS,
        RiskDimension.CHANGE_SIZE,
        RiskDimension.SCOPE_DEVIATION,
    ):
        assert dims[dimension].scored is False
        assert dims[dimension].score is None
    score, level, _coverage = aggregate_overall_risk_score(list(dims.values()))
    assert score is None
    assert level == RiskLevel.INSUFFICIENT_EVIDENCE
    assert _impact() is not None
