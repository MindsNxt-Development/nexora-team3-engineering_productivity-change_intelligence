#!/usr/bin/env python3
"""Live hybrid validation for Nexora demo commerce PR #1.

Uses mock Team 1 / Team 2 (including the consume-inventory task and explicit
GitHub→employee identity link) with a live GitHub client for
Nishty-00/nexora-change-intelligence-demo#1.

Credential note: the encrypted store's org-scoped PATs do not currently reach
this user-owned private repo. The script therefore injects a live GitHubClient
built from ``gh auth token`` (still live GitHub — never mock GitHub). Fail-closed
hybrid DI without a client is still verified separately.

Usage (from api/):
  PYTHONPATH=. python3 scripts/nexora_demo_pr1_hybrid_validation.py
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.change_intelligence.providers.data_mode import create_providers_for_data_mode
from app.change_intelligence.providers.e2e_checkout_fixture import (
    CONSUME_INVENTORY_TASK_ID,
    SRUSHTI_EMPLOYEE_ID,
    SRUSHTI_GITHUB_LOGIN,
    build_checkout_source_records,
    create_e2e_checkout_providers,
)
from app.change_intelligence.providers.github_live import LivePullRequestProvider
from app.change_intelligence.providers.github_live_checks import (
    LiveContinuousIntegrationProvider,
)
from app.change_intelligence.providers.github_live_mapping import (
    normalize_full_name,
    repository_id_for,
)
from app.change_intelligence.providers.github_live_snapshot import (
    LiveRepositorySnapshotProvider,
)
from app.change_intelligence.providers.hybrid_runtime import (
    HybridConfigurationError,
    require_hybrid_github_client,
)
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationValidationAvailability,
)
from app.change_intelligence.schemas.context import ResolutionStatus
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.change_intelligence.services.poc_dashboard import build_poc_dashboard
from app.clients.github_client import GitHubClient
from app.core.config import get_settings
from app.core.exceptions import GitHubAuthError
from app.services.github_integration_service import GitHubIntegrationService

LIVE_REPO = "Nishty-00/nexora-change-intelligence-demo"
MAPPED_PR = 1
MAPPED_TASK = CONSUME_INVENTORY_TASK_ID
OUT = ROOT / "docs" / "NEXORA_DEMO_PR1_HYBRID_EVIDENCE.json"


def _stage(name: str, started: float, **extra) -> dict:
    return {"stage": name, "elapsed_seconds": round(time.time() - started, 3), **extra}


def _log(msg: str) -> None:
    print(msg, flush=True)


def _gh_auth_token() -> str:
    result = subprocess.run(
        ["gh", "auth", "token"],
        check=True,
        capture_output=True,
        text=True,
    )
    token = (result.stdout or "").strip()
    if not token:
        raise RuntimeError("gh auth token returned an empty token")
    return token


async def main() -> int:
    evidence: dict = {
        "started_at": datetime.now(UTC).isoformat(),
        "repository": LIVE_REPO,
        "mapped_pr": MAPPED_PR,
        "mapped_task": MAPPED_TASK,
        "expected_assignee": SRUSHTI_EMPLOYEE_ID,
        "expected_github_login": SRUSHTI_GITHUB_LOGIN,
        "stages": [],
        "requirements": {},
        "errors": [],
    }
    get_settings.cache_clear()
    base = get_settings()
    t0 = time.time()
    _log("demo-pr1: starting hybrid validation")

    status = GitHubIntegrationService(base).get_status()
    evidence["stages"].append(
        _stage(
            "credential_store",
            t0,
            connected=status.connected,
            organisation=getattr(status, "organisation", None),
            message=status.message,
        )
    )
    evidence["requirements"]["pat_via_encrypted_store"] = (
        "PASS" if status.connected else "FAIL"
    )
    if not status.connected:
        evidence["errors"].append("Encrypted GitHub credential store is not connected.")

    mapping_json = f'{{"{LIVE_REPO}#{MAPPED_PR}":"{MAPPED_TASK}"}}'
    settings = base.model_copy(
        update={
            "ci_data_mode": "hybrid",
            "ci_hybrid_repository": LIVE_REPO,
            "ci_hybrid_pr_task_map": mapping_json,
        }
    )

    t = time.time()
    try:
        create_providers_for_data_mode(
            "hybrid", world="poc", settings=settings, github_client=None
        )
        evidence["requirements"]["fail_closed_no_client"] = "FAIL"
        evidence["errors"].append("Expected HybridConfigurationError without client.")
    except HybridConfigurationError as exc:
        evidence["requirements"]["fail_closed_no_client"] = "PASS"
        evidence["stages"].append(_stage("fail_closed_no_client", t, message=exc.message))

    # Org-scoped store PATs cannot reach this user-owned private repo; use live
    # gh auth token explicitly (not a mock GitHub fallback).
    t = time.time()
    credential_source = "gh_auth_token_user_owned_repo"
    store_client_error = None
    try:
        require_hybrid_github_client(settings)
    except HybridConfigurationError as exc:
        store_client_error = exc.message

    try:
        token = _gh_auth_token()
        client = GitHubClient(
            settings,
            token=token,
            organisation=normalize_full_name(LIVE_REPO).split("/", 1)[0],
        )
        await client.get_authenticated_user()
        owner, name = normalize_full_name(LIVE_REPO).split("/", 1)
        await client.get_repository(owner, name)
    except (GitHubAuthError, RuntimeError, subprocess.CalledProcessError) as exc:
        evidence["requirements"]["live_pr_diff"] = "FAIL"
        evidence["requirements"]["modules_1_12_live_evidence"] = "NOT VERIFIED"
        evidence["errors"].append(f"Live GitHub client unavailable: {exc}")
        evidence["finished_at"] = datetime.now(UTC).isoformat()
        evidence["total_elapsed_seconds"] = round(time.time() - t0, 3)
        OUT.write_text(json.dumps(evidence, indent=2) + "\n")
        print(json.dumps(evidence, indent=2))
        return 2

    evidence["stages"].append(
        _stage(
            "live_credentials",
            t,
            credential_source=credential_source,
            store_client_error=store_client_error,
        )
    )

    records = build_checkout_source_records()
    providers, provenance = create_providers_for_data_mode(
        "hybrid",
        world="poc",
        records=records,
        settings=settings,
        github_client=client,
    )
    di_ok = (
        provenance.github == "live"
        and provenance.team1 == "mock"
        and provenance.team2 == "mock"
        and isinstance(providers.pull_request, LivePullRequestProvider)
        and isinstance(providers.repository_snapshot, LiveRepositorySnapshotProvider)
        and isinstance(providers.continuous_integration, LiveContinuousIntegrationProvider)
    )
    evidence["requirements"]["hybrid_di_live_providers"] = "PASS" if di_ok else "FAIL"
    evidence["stages"].append(
        _stage(
            "hybrid_di",
            time.time(),
            github=provenance.github,
            team1=provenance.team1,
            team2=provenance.team2,
            pull_request=type(providers.pull_request).__name__,
            snapshot=type(providers.repository_snapshot).__name__,
            checks=type(providers.continuous_integration).__name__,
        )
    )

    repo_id = repository_id_for(LIVE_REPO)

    t = time.time()
    mapped = await providers.project_task.resolve_task_for_pull_request(repo_id, MAPPED_PR)
    map_ok = (
        mapped.status == ResolutionStatus.RESOLVED
        and mapped.source_id == MAPPED_TASK
        and mapped.value is not None
        and mapped.value.assignee_employee_id == SRUSHTI_EMPLOYEE_ID
    )
    evidence["requirements"]["explicit_pr_task_mapping"] = "PASS" if map_ok else "FAIL"
    evidence["stages"].append(
        _stage(
            "task_mapping",
            t,
            mapped_status=mapped.status.value,
            mapped_task=mapped.source_id,
            assignee=(
                mapped.value.assignee_employee_id if mapped.value is not None else None
            ),
        )
    )
    if not map_ok:
        evidence["errors"].append(
            f"Expected resolved map to {MAPPED_TASK} assignee {SRUSHTI_EMPLOYEE_ID}; "
            f"got status={mapped.status} source_id={mapped.source_id}"
        )

    t = time.time()
    sources = create_e2e_checkout_providers(records=records).organization
    linked = sources.resolve_employee_for_github_login(SRUSHTI_GITHUB_LOGIN)
    identity_ok = linked == SRUSHTI_EMPLOYEE_ID
    evidence["requirements"]["explicit_github_employee_link"] = (
        "PASS" if identity_ok else "FAIL"
    )
    evidence["stages"].append(
        _stage(
            "github_identity_link",
            t,
            github_login=SRUSHTI_GITHUB_LOGIN,
            linked_employee_id=linked,
        )
    )

    t = time.time()
    bundle = await providers.pull_request.get_pull_request_bundle(repo_id, MAPPED_PR)
    live_pr_ok = bundle is not None and bool(bundle.changed_files)
    evidence["requirements"]["live_pr_diff"] = "PASS" if live_pr_ok else "FAIL"
    commit_authors = sorted(
        {
            (commit.author.login or "")
            for commit in (bundle.commits if bundle else [])
            if commit.author and commit.author.login
        }
    )
    changed_files = (
        [item.path for item in bundle.changed_files] if bundle else []
    )
    evidence["stages"].append(
        _stage(
            "live_pr_bundle",
            t,
            title=bundle.pull_request.title if bundle else None,
            creator_login=(
                bundle.pull_request.creator.login
                if bundle and bundle.pull_request.creator
                else None
            ),
            commit_authors=commit_authors,
            base_branch=bundle.pull_request.base_branch if bundle else None,
            head_branch=bundle.pull_request.head_branch if bundle else None,
            base_sha=bundle.base.commit_sha if bundle else None,
            head_sha=bundle.head.commit_sha if bundle else None,
            changed_files=changed_files,
            file_count=len(changed_files),
        )
    )
    if not live_pr_ok:
        evidence["errors"].append("Live PR bundle missing or has no changed files.")
        evidence["finished_at"] = datetime.now(UTC).isoformat()
        evidence["total_elapsed_seconds"] = round(time.time() - t0, 3)
        OUT.write_text(json.dumps(evidence, indent=2) + "\n")
        print(json.dumps(evidence, indent=2))
        return 2

    t = time.time()
    checks = await providers.continuous_integration.get_validation_for_pull_request(
        repo_id,
        MAPPED_PR,
        expected_commit_sha=bundle.head.commit_sha,
    )
    no_fake_pass = True
    if checks.availability == ContinuousIntegrationValidationAvailability.UNAVAILABLE:
        no_fake_pass = any(
            "must not be treated as passing" in item.lower()
            for item in checks.limitations
        ) or checks.availability != ContinuousIntegrationValidationAvailability.AVAILABLE
    if (
        checks.availability
        == ContinuousIntegrationValidationAvailability.AVAILABLE
        and not checks.checks
    ):
        no_fake_pass = False
    # Empty check list must not be treated as green.
    if not checks.checks and checks.availability != ContinuousIntegrationValidationAvailability.UNAVAILABLE:
        # partial/empty is conservative when limitations say so
        no_fake_pass = any(
            "not proof" in item.lower() or "must not be treated as passing" in item.lower()
            for item in checks.limitations
        ) or checks.availability != ContinuousIntegrationValidationAvailability.AVAILABLE
    evidence["requirements"]["checks_conservative"] = "PASS" if no_fake_pass else "FAIL"
    evidence["stages"].append(
        _stage(
            "checks",
            t,
            availability=checks.availability.value,
            check_count=len(checks.checks),
            limitations=list(checks.limitations)[:8],
        )
    )

    from app.change_intelligence.services import acceptance_pipeline as ap_mod
    from app.change_intelligence.services import poc_dashboard as dash_mod

    original_ap = ap_mod.get_settings
    original_dash = dash_mod.get_settings
    ap_mod.get_settings = lambda: settings  # type: ignore[assignment]
    dash_mod.get_settings = lambda: settings  # type: ignore[assignment]
    try:
        pipeline = create_acceptance_pipeline(
            data_mode="hybrid",
            github_client=client,
            llm=None,
            records=records,
        )
        t = time.time()
        _log(f"demo-pr1: modules_1_12 start PR#{MAPPED_PR}")
        result = await asyncio.wait_for(
            pipeline.run(
                AcceptancePipelineRequest(
                    repository_id=repo_id,
                    pull_request_number=MAPPED_PR,
                    pull_request_id=bundle.pull_request.pull_request_id,
                    base_revision=bundle.base.commit_sha,
                    head_revision=bundle.head.commit_sha,
                )
            ),
            timeout=120,
        )
        stages = {
            item.name: item.execution_status.value for item in result.stage_executions
        }
        completed = all(status == "completed" for status in stages.values())
        report_sections = (
            len(result.snapshot.report_sections) if result.snapshot else 0
        )
        report_ok = report_sections > 0

        assignee_id = (
            result.context.task_assignee.employee_id
            if result.context and result.context.task_assignee
            else None
        )
        creator_id = (
            result.context.task_creator.employee_id
            if result.context and result.context.task_creator
            else None
        )

        test_rec_count = 0
        if result.tests is not None and result.tests.recommendations is not None:
            test_rec_count = len(result.tests.recommendations.recommendations)

        scope_payload = None
        semantic = None
        if (
            result.impact is not None
            and result.impact.scope is not None
            and result.impact.scope.semantic_scope is not None
        ):
            semantic = result.impact.scope.semantic_scope
        if semantic is not None:
            scope_payload = {
                "classification": semantic.overall_classification.value,
                "requirement_count": len(semantic.requirements),
                "evidence": [
                    {
                        "requirement_id": item.requirement_id,
                        "classification": item.classification.value,
                    }
                    for item in list(semantic.requirements)[:8]
                ],
            }
        elif result.code_change is not None:
            overall = result.code_change.overall_scope_classification
            scope_payload = {
                "classification": getattr(overall, "value", overall),
            }

        module_summary = {
            "pr": MAPPED_PR,
            "task_id": result.task_id,
            "association_method": (
                result.context.task_association.method.value
                if result.context and result.context.task_association
                else None
            ),
            "association_status": (
                result.context.task_association.status.value
                if result.context and result.context.task_association
                else None
            ),
            "assignee": assignee_id,
            "creator_employee": creator_id,
            "changed_files": changed_files,
            "stages": stages,
            "stage_reasons": {
                item.name: item.reason
                for item in result.stage_executions
                if item.reason
            },
            "has_code_change": result.code_change is not None,
            "has_impact": result.impact is not None,
            "impact_status": (
                result.impact.status.value if result.impact is not None else None
            ),
            "has_risk": result.risk is not None,
            "risk_level": (
                result.risk.overall_level.value if result.risk is not None else None
            ),
            "has_tests": result.tests is not None,
            "test_recommendation_count": test_rec_count,
            "has_validation": result.validation is not None,
            "validation_provider_status": (
                result.validation.provider_status.value
                if result.validation is not None
                else None
            ),
            "validation_evidence_completeness": (
                result.validation.evidence_completeness.value
                if result.validation is not None
                else None
            ),
            "has_readiness": result.readiness is not None,
            "readiness_status": (
                result.readiness.status.value if result.readiness is not None else None
            ),
            "report_sections": report_sections,
            "scope": scope_payload,
            "limitations": list(result.snapshot.limitations)[:12]
            if result.snapshot
            else [],
        }

        modules_ok = (
            completed
            and result.task_id == MAPPED_TASK
            and assignee_id == SRUSHTI_EMPLOYEE_ID
            and report_ok
        )
        evidence["requirements"]["modules_1_12_live_evidence"] = (
            "PASS" if modules_ok else "FAIL"
        )
        evidence["stages"].append(_stage("modules_1_12", t, **module_summary))
        if not modules_ok:
            evidence["errors"].append(f"Modules 1–12 incomplete: {module_summary}")

        t = time.time()
        dashboard = await build_poc_dashboard(
            records=records,
            data_mode="hybrid",
            repository=LIVE_REPO,
            pull_request_number=MAPPED_PR,
            github_client=client,
        )
        provenance_github = (
            dashboard.source_provenance.github
            if dashboard.source_provenance is not None
            else None
        )
        dash_ok = provenance_github == "live" and dashboard.data_mode == "hybrid"
        evidence["requirements"]["dashboard_provenance"] = "PASS" if dash_ok else "FAIL"
        evidence["stages"].append(
            _stage(
                "dashboard",
                t,
                github=provenance_github,
                data_mode=dashboard.data_mode,
                data_source=dashboard.data_source,
                selected_pr=MAPPED_PR,
                repository=LIVE_REPO,
                pull_request_count=len(dashboard.pull_requests),
            )
        )
        if not dash_ok:
            evidence["errors"].append(
                f"Dashboard provenance github={provenance_github!r} "
                f"data_mode={dashboard.data_mode!r}, expected live/hybrid"
            )
    except Exception as exc:
        if evidence["requirements"].get("modules_1_12_live_evidence") != "PASS":
            evidence["requirements"]["modules_1_12_live_evidence"] = "FAIL"
        evidence["requirements"].setdefault("dashboard_provenance", "FAIL")
        evidence["errors"].append(f"{type(exc).__name__}: {exc}")
        evidence["errors"].append(traceback.format_exc())
    finally:
        ap_mod.get_settings = original_ap
        dash_mod.get_settings = original_dash
        close = getattr(client, "aclose", None) or getattr(client, "close", None)
        if close:
            maybe = close()
            if asyncio.iscoroutine(maybe):
                await maybe

    evidence["finished_at"] = datetime.now(UTC).isoformat()
    evidence["total_elapsed_seconds"] = round(time.time() - t0, 3)
    OUT.write_text(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps(evidence, indent=2))
    failed = [
        key
        for key, value in evidence["requirements"].items()
        if value not in {"PASS", "NOT VERIFIED"}
    ]
    return 0 if not failed and not evidence["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
