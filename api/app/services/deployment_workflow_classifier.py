"""DORA Discovery Phase 2 — read-only confidence-based workflow classifier.

Discovers GitHub Actions workflows via Phase 1 client methods, scores deployment
likelihood from name/path/YAML evidence, and never enables candidates for DORA.
Does not modify the ICP allowlist or persist engineering events.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

import yaml

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    GitHubAuthError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubValidationError,
    NotFoundError,
)
from app.schemas.repository import CatalogueRepository
from app.schemas.workflow_discovery import (
    CatalogueWorkflowDiscoveryResult,
    RepositoryWorkflowDiscoveryResult,
    SuggestedDeploymentComponent,
    SuggestedDeploymentEnvironment,
    WorkflowClassificationLabel,
    WorkflowClassificationResult,
    WorkflowConfidenceBand,
)
from app.services.github_integration_service import GitHubIntegrationService

logger = logging.getLogger(__name__)

_DEPLOY_NAME_RE = re.compile(
    r"(deploy|deployment|production|prod[\-_]|release|rollout|ship|publish)",
    re.IGNORECASE,
)
_CI_NAME_RE = re.compile(
    r"(^|[_\-/])(ci|test|tests|lint|linters|build|unit|e2e|coverage|codeql|"
    r"dependabot|sast|scan|check|typecheck|prettier|eslint|pytest|jest)([_\-/]|$)",
    re.IGNORECASE,
)
_PROD_ENV_RE = re.compile(r"\b(production|prod)\b", re.IGNORECASE)
_STAGING_ENV_RE = re.compile(r"\b(staging|stage|pre[\-_]?prod|uat)\b", re.IGNORECASE)
_DEV_ENV_RE = re.compile(
    r"\b(development|develop|dev|icp[\-_]?dev)\b",
    re.IGNORECASE,
)
_FRONTEND_RE = re.compile(r"(frontend|front[\-_]?end|\bui\b|\bweb\b)", re.IGNORECASE)
_BACKEND_RE = re.compile(r"(backend|back[\-_]?end|\bapi\b|\bserver\b)", re.IGNORECASE)

_DEPLOY_ACTION_HINTS = (
    "kubectl",
    "helm",
    "aws deploy",
    "aws-actions",
    "azure/webapps-deploy",
    "azure/aks-deploy",
    "google-github-actions/deploy",
    "vercel",
    "netlify",
    "cloudflare",
    "docker push",
    "softprops/action-gh-release",
    "peaceiris/actions-gh-pages",
    "serverless deploy",
    "flyctl deploy",
    "railway",
    "render.com",
    "eb deploy",
    "sam deploy",
    "terraform apply",
    "pulumi up",
    "ansible-playbook",
)

_CI_ACTION_HINTS = (
    "pytest",
    "jest",
    "vitest",
    "eslint",
    "prettier",
    "ruff",
    "mypy",
    "flake8",
    "golangci-lint",
    "codecov",
    "sonar",
    "codeql",
)


class DeploymentWorkflowClassifier:
    """Bounded, read-only classifier for likely deployment workflows."""

    def __init__(
        self,
        settings: Settings,
        integration: GitHubIntegrationService | None = None,
    ) -> None:
        self._settings = settings
        self._integration = integration
        self._max_workflow_pages = max(1, int(settings.discovery_max_workflow_pages))
        self._workflows_per_page = max(1, int(settings.discovery_workflows_per_page))
        self._max_yaml_fetches = max(1, int(settings.discovery_max_yaml_fetches_per_repo))
        self._max_repositories = max(1, int(settings.discovery_max_repositories))
        self._repo_concurrency = max(1, min(int(settings.discovery_repo_concurrency), 3))

    # ------------------------------------------------------------------ scoring

    @staticmethod
    def _filename(path: str | None, name: str | None) -> str:
        raw = (path or name or "").strip()
        if "/" in raw:
            return raw.rsplit("/", 1)[-1]
        return raw

    @classmethod
    def _suggest_environment(
        cls,
        *,
        name: str,
        path: str,
        env_names: list[str],
    ) -> SuggestedDeploymentEnvironment:
        haystack = " ".join([name, path, *env_names])
        if _PROD_ENV_RE.search(haystack):
            return "production"
        if _STAGING_ENV_RE.search(haystack):
            return "staging"
        if _DEV_ENV_RE.search(haystack):
            return "development"
        return "unknown"

    @classmethod
    def _suggest_component(
        cls,
        *,
        name: str,
        path: str,
        repository_name: str,
    ) -> SuggestedDeploymentComponent | None:
        haystack = f"{name} {path} {repository_name}"
        front = bool(_FRONTEND_RE.search(haystack))
        back = bool(_BACKEND_RE.search(haystack))
        if front and not back:
            return "frontend"
        if back and not front:
            return "backend"
        return None

    @classmethod
    def _extract_branches_from_on(cls, on_block: Any) -> list[str]:
        branches: list[str] = []

        def _from_branch_value(value: Any) -> None:
            if isinstance(value, str):
                branches.append(value)
            elif isinstance(value, list):
                branches.extend(str(item) for item in value if item is not None)

        if not isinstance(on_block, dict):
            return branches
        for key in ("push", "workflow_dispatch", "release"):
            block = on_block.get(key)
            if isinstance(block, dict):
                _from_branch_value(block.get("branches"))
                _from_branch_value(block.get("branches-ignore"))
                tags = block.get("tags")
                if tags and key == "release":
                    _from_branch_value(tags)
            elif block is True or block == {}:
                continue
        # workflow_dispatch may nest inputs only — ignore.
        return branches

    @classmethod
    def _collect_job_signals(cls, jobs: Any) -> tuple[list[str], list[str], list[str], bool]:
        """Return env names, job names, step/action text blobs, has_environment."""
        env_names: list[str] = []
        job_names: list[str] = []
        step_blobs: list[str] = []
        has_environment = False
        if not isinstance(jobs, dict):
            return env_names, job_names, step_blobs, has_environment

        for job_id, job in jobs.items():
            job_names.append(str(job_id))
            if not isinstance(job, dict):
                continue
            if job.get("name"):
                job_names.append(str(job["name"]))
            environment = job.get("environment")
            if isinstance(environment, str) and environment.strip():
                env_names.append(environment.strip())
                has_environment = True
            elif isinstance(environment, dict):
                env_name = environment.get("name")
                if isinstance(env_name, str) and env_name.strip():
                    env_names.append(env_name.strip())
                    has_environment = True
            steps = job.get("steps")
            if not isinstance(steps, list):
                continue
            for step in steps:
                if not isinstance(step, dict):
                    continue
                parts = [
                    str(step.get("name") or ""),
                    str(step.get("uses") or ""),
                    str(step.get("run") or ""),
                ]
                step_blobs.append(" ".join(parts).lower())
        return env_names, job_names, step_blobs, has_environment

    @classmethod
    def classify_workflow(
        cls,
        *,
        owner_login: str,
        repository_name: str,
        workflow: dict[str, Any],
        yaml_text: str | None = None,
        yaml_parse_error: str | None = None,
        yaml_fetched: bool = False,
        connection_id: str | None = None,
        warnings: list[str] | None = None,
    ) -> WorkflowClassificationResult:
        """Score one workflow from metadata + optional YAML. Never sets dora_enabled."""
        full_name = f"{owner_login}/{repository_name}"
        workflow_id = workflow.get("id")
        workflow_name = str(workflow.get("name") or "").strip() or None
        workflow_path = str(workflow.get("path") or "").strip() or None
        workflow_state = str(workflow.get("state") or "").strip() or None
        filename = cls._filename(workflow_path, workflow_name)
        name = workflow_name or filename or ""
        path = workflow_path or filename or ""

        evidence: list[str] = []
        uncertainty: list[str] = []
        rejection: list[str] = []
        score = 0.0
        deploy_signals = 0
        ci_signals = 0

        # --- name / path ---
        if _DEPLOY_NAME_RE.search(f"{name} {path} {filename}"):
            score += 28
            deploy_signals += 1
            evidence.append(f"Name/path suggests deployment ({filename or name}).")
        if _CI_NAME_RE.search(f"{name} {path} {filename}"):
            score -= 35
            ci_signals += 1
            evidence.append(f"Name/path suggests CI/test/build ({filename or name}).")

        env_names: list[str] = []
        job_names: list[str] = []
        step_blobs: list[str] = []
        has_environment = False
        on_block: Any = None
        parsed: Any = None

        if yaml_text:
            try:
                parsed = yaml.safe_load(yaml_text)
            except yaml.YAMLError as exc:
                yaml_parse_error = yaml_parse_error or str(exc)
                uncertainty.append("Workflow YAML could not be parsed.")
                parsed = None

        if isinstance(parsed, dict):
            on_block = parsed.get("on", parsed.get(True))
            jobs = parsed.get("jobs")
            env_names, job_names, step_blobs, has_environment = cls._collect_job_signals(
                jobs
            )
            if has_environment:
                score += 30
                deploy_signals += 1
                evidence.append(
                    "Workflow declares GitHub Actions job environment(s): "
                    + ", ".join(sorted(set(env_names)))
                )
            for job_name in job_names:
                if _DEPLOY_NAME_RE.search(job_name):
                    score += 8
                    deploy_signals += 1
                    evidence.append(f"Job name suggests deploy ({job_name}).")
                    break
            deploy_step_hits = [
                hint
                for hint in _DEPLOY_ACTION_HINTS
                if any(hint in blob for blob in step_blobs)
            ]
            if deploy_step_hits:
                score += 25
                deploy_signals += 1
                evidence.append(
                    "Deployment-related commands/actions detected: "
                    + ", ".join(sorted(set(deploy_step_hits))[:5])
                )
            ci_step_hits = [
                hint
                for hint in _CI_ACTION_HINTS
                if any(hint in blob for blob in step_blobs)
            ]
            if ci_step_hits and not deploy_step_hits and not has_environment:
                score -= 20
                ci_signals += 1
                evidence.append(
                    "CI/test tooling dominates steps: "
                    + ", ".join(sorted(set(ci_step_hits))[:5])
                )

            # Trigger analysis
            if isinstance(on_block, dict):
                if "pull_request" in on_block and "push" not in on_block and "workflow_dispatch" not in on_block and "release" not in on_block:
                    score -= 15
                    ci_signals += 1
                    evidence.append("Triggered only by pull_request (typical CI).")
                if "workflow_dispatch" in on_block or "release" in on_block:
                    score += 6
                    evidence.append("Manual/release trigger present.")
                if "push" in on_block:
                    evidence.append("Push trigger present.")
            elif on_block in ("push", "workflow_dispatch", "release"):
                evidence.append(f"Trigger event: {on_block}.")
        elif yaml_fetched and not yaml_parse_error:
            uncertainty.append("YAML fetched but contained no mapping document.")
        elif not yaml_fetched:
            uncertainty.append("YAML was not fetched; classification uses metadata only.")

        if yaml_parse_error:
            uncertainty.append(f"Malformed YAML: {yaml_parse_error}")

        # Never treat success/conclusion as evidence (explicit non-signal).
        evidence.append(
            "Run success/failure is ignored — classification never uses execution conclusion alone."
        )

        score = max(0.0, min(100.0, score))
        suggested_environment = cls._suggest_environment(
            name=name, path=path, env_names=env_names
        )
        suggested_component = cls._suggest_component(
            name=name, path=path, repository_name=repository_name
        )
        branches = cls._extract_branches_from_on(on_block) if on_block is not None else []
        expected_branch = None
        if suggested_environment == "production":
            for candidate in ("main", "master", "production", "prod"):
                if candidate in branches:
                    expected_branch = candidate
                    break
            if expected_branch is None and branches:
                expected_branch = branches[0]
            if expected_branch is None:
                expected_branch = "main"
                uncertainty.append(
                    "Production-like workflow without explicit branch filter; "
                    "suggested expected_branch=main."
                )
        elif branches:
            # Prefer non-main for development/staging when available.
            non_main = [b for b in branches if b.lower() not in {"main", "master"}]
            expected_branch = non_main[0] if non_main else branches[0]

        if suggested_component:
            evidence.append(f"Suggested component: {suggested_component}.")
        else:
            uncertainty.append("Component (frontend/backend) could not be determined.")

        if suggested_environment == "unknown" and deploy_signals > 0:
            uncertainty.append("Deployment signals present but environment is unclear.")

        # Bands — require real deploy evidence for HIGH; CI-dominant → LOW.
        confidence: WorkflowConfidenceBand
        classification: WorkflowClassificationLabel
        if ci_signals >= 1 and deploy_signals == 0:
            confidence = "low"
            classification = "likely_ci"
            rejection.append("Likely CI/test/build workflow; excluded from deployment candidates.")
        elif score >= 70 and deploy_signals >= 1 and (
            has_environment or any("Deployment-related commands" in e for e in evidence)
        ):
            confidence = "high"
            classification = "likely_deployment"
            uncertainty.append(
                "High confidence is advisory only — workflow is not enabled for DORA."
            )
        elif score >= 40 and deploy_signals >= 1:
            confidence = "medium"
            classification = "possible_deployment"
            uncertainty.append("Manual confirmation required before DORA use.")
        elif deploy_signals >= 1:
            confidence = "medium"
            classification = "possible_deployment"
            uncertainty.append("Weak/partial deployment evidence; confirmation required.")
        elif score < 25:
            confidence = "low"
            classification = "likely_ci"
            rejection.append("Insufficient deployment evidence; treated as non-deployment.")
        else:
            confidence = "low"
            classification = "unclassified"
            uncertainty.append("Ambiguous workflow; not auto-selected for DORA.")

        return WorkflowClassificationResult(
            repository_full_name=full_name,
            owner_login=owner_login,
            repository_name=repository_name,
            workflow_id=workflow_id if isinstance(workflow_id, (int, str)) else None,
            workflow_name=workflow_name,
            workflow_path=workflow_path,
            workflow_state=workflow_state,
            confidence=confidence,
            confidence_score=round(score, 1),
            classification=classification,
            suggested_environment=suggested_environment,
            suggested_component=suggested_component,
            expected_branch=expected_branch,
            evidence=evidence,
            uncertainty_reasons=uncertainty,
            rejection_reasons=rejection,
            yaml_fetched=yaml_fetched,
            yaml_parse_error=yaml_parse_error,
            dora_enabled=False,
            connection_id=connection_id,
            warnings=list(warnings or []),
        )

    # -------------------------------------------------------------- discovery

    @staticmethod
    def _outcome_for_inspected(
        *,
        workflows_listed: int,
        discovery_complete: bool,
        truncated: bool,
        rate_limited: bool,
        yaml_budget_hit: bool,
        workflow_pages_truncated: bool,
        contents_permission_failed: bool,
    ) -> tuple[str, str]:
        """Return (outcome, reason) for a repository that listed Actions successfully."""
        if rate_limited and not discovery_complete:
            return "inspected", "inspected_rate_limited_during_yaml"
        if contents_permission_failed:
            return "inspected", "inspected_yaml_permission_denied"
        if yaml_budget_hit:
            return "inspected", "inspected_yaml_budget_exhausted"
        if workflow_pages_truncated:
            return "inspected", "inspected_workflow_pagination_incomplete"
        if truncated and not discovery_complete:
            return "inspected", "inspected_incomplete"
        if workflows_listed == 0:
            return "inspected", "inspected_empty_no_workflows"
        return "inspected", "inspected_ok"

    async def discover_repository(
        self,
        client: GitHubClient,
        owner: str,
        repo: str,
        *,
        connection_id: str | None = None,
        default_branch: str | None = None,
        yaml_cache: dict[tuple[str, str, str | None], tuple[str | None, str | None, list[str]]]
        | None = None,
    ) -> RepositoryWorkflowDiscoveryResult:
        """List workflows, fetch bounded YAML, classify. Read-only."""
        owner_ref = owner.strip()
        repo_ref = repo.strip()
        full_name = f"{owner_ref}/{repo_ref}"
        warnings: list[str] = []
        workflows_meta: list[dict[str, Any]] = []
        truncated = False
        discovery_complete = True
        rate_limited = False
        permission_error: str | None = None
        yaml_fetches = 0
        workflow_pages_truncated = False
        yaml_budget_hit = False
        contents_permission_failed = False
        cache = yaml_cache if yaml_cache is not None else {}

        try:
            for page in range(1, self._max_workflow_pages + 1):
                page_items, has_next, _total = await client.list_workflows(
                    owner_ref,
                    repo_ref,
                    page=page,
                    per_page=self._workflows_per_page,
                )
                workflows_meta.extend(page_items)
                if not has_next:
                    break
                if page >= self._max_workflow_pages:
                    truncated = True
                    discovery_complete = False
                    workflow_pages_truncated = True
                    warnings.append(
                        f"Workflow listing truncated after {self._max_workflow_pages} "
                        f"page(s) ({self._workflows_per_page}/page)."
                    )
                    break
        except GitHubPermissionError as exc:
            permission_error = exc.message
            warnings.append(exc.message)
            return RepositoryWorkflowDiscoveryResult(
                repository_full_name=full_name,
                owner_login=owner_ref,
                repository_name=repo_ref,
                workflows=[],
                discovery_complete=False,
                truncated=False,
                rate_limited=False,
                permission_error=permission_error,
                connection_id=connection_id,
                workflows_listed=0,
                yaml_fetches_used=0,
                warnings=warnings,
                outcome="failed",
                outcome_reason="failed_permission",
            )
        except GitHubRateLimitError as exc:
            warnings.append(exc.message)
            return RepositoryWorkflowDiscoveryResult(
                repository_full_name=full_name,
                owner_login=owner_ref,
                repository_name=repo_ref,
                workflows=[],
                discovery_complete=False,
                truncated=True,
                rate_limited=True,
                permission_error=None,
                connection_id=connection_id,
                workflows_listed=0,
                yaml_fetches_used=0,
                warnings=warnings,
                outcome="failed",
                outcome_reason="failed_rate_limit",
            )
        except NotFoundError as exc:
            warnings.append(exc.message)
            return RepositoryWorkflowDiscoveryResult(
                repository_full_name=full_name,
                owner_login=owner_ref,
                repository_name=repo_ref,
                workflows=[],
                discovery_complete=False,
                truncated=False,
                rate_limited=False,
                permission_error=exc.message,
                connection_id=connection_id,
                workflows_listed=0,
                yaml_fetches_used=0,
                warnings=warnings,
                outcome="failed",
                outcome_reason="failed_not_found",
            )
        except AppError as exc:
            warnings.append(exc.message)
            return RepositoryWorkflowDiscoveryResult(
                repository_full_name=full_name,
                owner_login=owner_ref,
                repository_name=repo_ref,
                workflows=[],
                discovery_complete=False,
                truncated=False,
                rate_limited=False,
                permission_error=None,
                connection_id=connection_id,
                workflows_listed=0,
                yaml_fetches_used=0,
                warnings=warnings,
                outcome="failed",
                outcome_reason="failed_api",
            )

        # Prioritise YAML fetches: non-obvious CI names first, then remainder.
        def _yaml_priority(item: dict[str, Any]) -> int:
            label = f"{item.get('name') or ''} {item.get('path') or ''}"
            if _CI_NAME_RE.search(label) and not _DEPLOY_NAME_RE.search(label):
                return 2
            if _DEPLOY_NAME_RE.search(label):
                return 0
            return 1

        ordered = sorted(workflows_meta, key=_yaml_priority)
        yaml_by_path: dict[str, tuple[str | None, str | None, list[str]]] = {}

        for item in ordered:
            if yaml_fetches >= self._max_yaml_fetches:
                truncated = True
                discovery_complete = False
                yaml_budget_hit = True
                warnings.append(
                    f"YAML fetch budget reached ({self._max_yaml_fetches} per repository)."
                )
                break
            path = str(item.get("path") or "").strip()
            if not path:
                continue
            if contents_permission_failed:
                break
            cache_key = (full_name.lower(), path, default_branch)
            if cache_key in cache:
                yaml_by_path[path] = cache[cache_key]
                # Cached hits do not consume the per-repo YAML budget again.
                continue
            try:
                file_content = await client.get_repository_file_content(
                    owner_ref,
                    repo_ref,
                    path,
                    ref=default_branch,
                )
                yaml_fetches += 1
                payload = (file_content.decoded_text, None, [])
                yaml_by_path[path] = payload
                cache[cache_key] = payload
            except GitHubPermissionError as exc:
                contents_permission_failed = True
                discovery_complete = False
                warnings.append(exc.message)
                break
            except GitHubRateLimitError as exc:
                rate_limited = True
                discovery_complete = False
                truncated = True
                warnings.append(exc.message)
                break
            except (NotFoundError, GitHubValidationError) as exc:
                yaml_fetches += 1
                payload = (None, exc.message, [exc.message])
                yaml_by_path[path] = payload
                cache[cache_key] = payload
            except AppError as exc:
                yaml_fetches += 1
                payload = (None, exc.message, [exc.message])
                yaml_by_path[path] = payload
                cache[cache_key] = payload

        classifications: list[WorkflowClassificationResult] = []
        for item in workflows_meta:
            path = str(item.get("path") or "").strip()
            yaml_text: str | None = None
            parse_error: str | None = None
            fetched = False
            local_warnings: list[str] = []
            if path and path in yaml_by_path:
                yaml_text, parse_error, local_warnings = yaml_by_path[path]
                fetched = True
            elif path and truncated:
                local_warnings.append("YAML not fetched due to discovery budget.")
            result = self.classify_workflow(
                owner_login=owner_ref,
                repository_name=repo_ref,
                workflow=item,
                yaml_text=yaml_text,
                yaml_parse_error=parse_error,
                yaml_fetched=fetched and yaml_text is not None,
                connection_id=connection_id,
                warnings=local_warnings,
            )
            # If fetch failed with error message stored as parse_error but no text.
            if fetched and yaml_text is None and parse_error and not result.yaml_parse_error:
                result = result.model_copy(
                    update={
                        "yaml_fetched": False,
                        "yaml_parse_error": parse_error,
                        "uncertainty_reasons": list(result.uncertainty_reasons)
                        + [parse_error],
                    }
                )
            classifications.append(result)

        complete = discovery_complete and not rate_limited
        outcome, outcome_reason = self._outcome_for_inspected(
            workflows_listed=len(workflows_meta),
            discovery_complete=complete,
            truncated=truncated,
            rate_limited=rate_limited,
            yaml_budget_hit=yaml_budget_hit,
            workflow_pages_truncated=workflow_pages_truncated,
            contents_permission_failed=contents_permission_failed,
        )
        return RepositoryWorkflowDiscoveryResult(
            repository_full_name=full_name,
            owner_login=owner_ref,
            repository_name=repo_ref,
            workflows=classifications,
            discovery_complete=complete,
            truncated=truncated,
            rate_limited=rate_limited,
            permission_error=permission_error,
            connection_id=connection_id,
            workflows_listed=len(workflows_meta),
            yaml_fetches_used=yaml_fetches,
            warnings=warnings,
            outcome=outcome,  # type: ignore[arg-type]
            outcome_reason=outcome_reason,
        )

    async def _discover_repo_with_failover(
        self,
        repo: CatalogueRepository,
        *,
        permanently_failed: set[str],
        rate_limited_connections: set[str],
        yaml_cache: dict[tuple[str, str, str | None], tuple[str | None, str | None, list[str]]],
    ) -> RepositoryWorkflowDiscoveryResult:
        if self._integration is None:
            raise RuntimeError("GitHubIntegrationService is required for catalogue discovery.")

        last_error: str | None = None
        last_reason = "failed_api"
        tried: set[str] = set()
        owned_clients: list[GitHubClient] = []
        try:
            for connection_id in repo.accessible_via:
                if connection_id in permanently_failed or connection_id in rate_limited_connections:
                    continue
                if connection_id in tried:
                    continue
                tried.add(connection_id)
                client: GitHubClient | None = None
                try:
                    client = self._integration.build_client_for(connection_id)
                    owned_clients.append(client)
                    result = await self.discover_repository(
                        client,
                        repo.owner_login,
                        repo.name,
                        connection_id=connection_id,
                        default_branch=repo.default_branch,
                        yaml_cache=yaml_cache,
                    )
                    if result.outcome == "failed" and result.outcome_reason == "failed_rate_limit":
                        rate_limited_connections.add(connection_id)
                        last_error = result.outcome_reason
                        last_reason = "failed_rate_limit"
                        continue
                    if result.rate_limited and result.outcome == "failed":
                        rate_limited_connections.add(connection_id)
                        last_error = "rate_limited"
                        last_reason = "failed_rate_limit"
                        continue
                    if result.outcome == "failed" and result.permission_error and not result.workflows:
                        last_error = result.permission_error
                        last_reason = result.outcome_reason or "failed_permission"
                        # Try next PAT for Actions/Contents permission gaps.
                        continue
                    return result
                except GitHubAuthError as exc:
                    permanently_failed.add(connection_id)
                    last_error = exc.message
                    last_reason = "failed_auth"
                except GitHubRateLimitError as exc:
                    rate_limited_connections.add(connection_id)
                    last_error = exc.message
                    last_reason = "failed_rate_limit"
                except AppError as exc:
                    last_error = exc.message
                    last_reason = "failed_api"
            return RepositoryWorkflowDiscoveryResult(
                repository_full_name=repo.full_name,
                owner_login=repo.owner_login,
                repository_name=repo.name,
                workflows=[],
                discovery_complete=False,
                truncated=False,
                rate_limited=bool(rate_limited_connections) or last_reason == "failed_rate_limit",
                permission_error=last_error,
                connection_id=None,
                workflows_listed=0,
                yaml_fetches_used=0,
                warnings=[last_error] if last_error else ["No usable PAT for discovery."],
                outcome="failed",
                outcome_reason=last_reason if last_error else "failed_no_usable_pat",
            )
        finally:
            for client in owned_clients:
                try:
                    await client.aclose()
                except Exception:  # noqa: BLE001 — cleanup must not mask results
                    logger.debug(
                        "Failed to close GitHub client after workflow discovery",
                        exc_info=True,
                    )

    async def discover_catalogue_repositories(
        self,
        repositories: list[CatalogueRepository],
        *,
        organisation: str | None = None,
        repository: str | None = None,
    ) -> CatalogueWorkflowDiscoveryResult:
        """Classify workflows across the full catalogue scope with multi-PAT failover.

        Empty organisation/repository filters mean catalogue-wide discovery (still
        bounded by ``discovery_max_repositories``). Budget-skipped repositories are
        emitted with ``outcome=skipped`` and never treated as empty inspections.
        """
        started = time.perf_counter()
        selected = list(repositories)
        org = (organisation or "").strip()
        repo_filter = (repository or "").strip()
        if org:
            org_l = org.lower()
            selected = [
                item
                for item in selected
                if item.owner_login.lower() == org_l
                or any(value.lower() == org_l for value in item.organisations)
            ]
        if repo_filter:
            repo_l = repo_filter.lower()
            selected = [
                item
                for item in selected
                if item.full_name.lower() == repo_l or item.name.lower() == repo_l
            ]
        selected.sort(key=lambda item: item.full_name.lower())
        matched_count = len(selected)

        warnings: list[str] = []
        skip_reasons: list[str] = []
        failure_reasons: list[str] = []
        repository_budget_truncated = False
        skipped_repos: list[CatalogueRepository] = []
        if len(selected) > self._max_repositories:
            repository_budget_truncated = True
            skipped_repos = selected[self._max_repositories :]
            selected = selected[: self._max_repositories]
            reason = (
                f"Repository discovery capped at {self._max_repositories} "
                f"(of {matched_count} matched); "
                f"{len(skipped_repos)} repository(ies) skipped."
            )
            warnings.append(reason)
            skip_reasons.append(reason)

        permanently_failed: set[str] = set()
        rate_limited_connections: set[str] = set()
        # Refresh-scoped YAML cache: (repo_full_name_lower, path, ref) → payload.
        yaml_cache: dict[
            tuple[str, str, str | None], tuple[str | None, str | None, list[str]]
        ] = {}
        semaphore = asyncio.Semaphore(self._repo_concurrency)
        results: list[RepositoryWorkflowDiscoveryResult | None] = [None] * len(selected)

        async def _run(index: int, repo: CatalogueRepository) -> None:
            async with semaphore:
                results[index] = await self._discover_repo_with_failover(
                    repo,
                    permanently_failed=permanently_failed,
                    rate_limited_connections=rate_limited_connections,
                    yaml_cache=yaml_cache,
                )

        if selected:
            await asyncio.gather(*(_run(i, repo) for i, repo in enumerate(selected)))

        finalized = [item for item in results if item is not None]
        for skipped in skipped_repos:
            finalized.append(
                RepositoryWorkflowDiscoveryResult(
                    repository_full_name=skipped.full_name,
                    owner_login=skipped.owner_login,
                    repository_name=skipped.name,
                    workflows=[],
                    discovery_complete=False,
                    truncated=True,
                    rate_limited=False,
                    permission_error=None,
                    connection_id=None,
                    workflows_listed=0,
                    yaml_fetches_used=0,
                    warnings=[
                        "Repository skipped because discovery_max_repositories budget was reached."
                    ],
                    outcome="skipped",
                    outcome_reason="skipped_repository_budget",
                )
            )

        rate_limited = any(item.rate_limited for item in finalized) or bool(
            rate_limited_connections
        )
        for item in finalized:
            warnings.extend(item.warnings)
            if item.outcome == "failed" and item.outcome_reason:
                failure_reasons.append(
                    f"{item.repository_full_name}: {item.outcome_reason}"
                    + (f" ({item.permission_error})" if item.permission_error else "")
                )
            if item.outcome == "skipped" and item.outcome_reason:
                skip_reasons.append(
                    f"{item.repository_full_name}: {item.outcome_reason}"
                )

        inspected = [item for item in finalized if item.outcome == "inspected"]
        failed = [item for item in finalized if item.outcome == "failed"]
        skipped = [item for item in finalized if item.outcome == "skipped"]
        any_incomplete = any(not item.discovery_complete for item in inspected)
        discovery_complete = (
            not repository_budget_truncated
            and not rate_limited
            and len(failed) == 0
            and len(skipped) == 0
            and not any_incomplete
            and all(item.discovery_complete for item in inspected)
        )
        return CatalogueWorkflowDiscoveryResult(
            repositories=finalized,
            selected_repository_count=matched_count,
            processed_repository_count=len(inspected) + len(failed),
            truncated=repository_budget_truncated
            or any(item.truncated for item in finalized),
            rate_limited=rate_limited,
            discovery_complete=discovery_complete,
            warnings=list(dict.fromkeys(warnings)),
            total_duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
            repositories_inspected=len(inspected),
            repositories_skipped=len(skipped),
            repositories_failed=len(failed),
            workflows_discovered=sum(item.workflows_listed for item in inspected),
            yaml_files_inspected=sum(item.yaml_fetches_used for item in inspected),
            repository_budget_truncated=repository_budget_truncated,
            skip_reasons=list(dict.fromkeys(skip_reasons)),
            failure_reasons=list(dict.fromkeys(failure_reasons)),
        )
