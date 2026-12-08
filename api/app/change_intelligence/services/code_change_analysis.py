"""Deterministic Code Change Analysis comparing PR evidence to task understanding."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from app.change_intelligence.schemas.analysis import (
    AnalysisStatus,
    ChangeClassification,
    ChangeSummary,
    ChangeType,
    DiffCompleteness,
    EvidenceCertainty,
    EvidenceReference,
    FileChangeAnalysis,
    OverallAnalysis,
    OverallScopeClassification,
    RequirementCoverage,
    RequirementKind,
    RequirementSourceKind,
    StructuredRequirement,
    TaskUnderstandingResult,
)
from app.change_intelligence.analysis.scope_evidence import truncate_diff_excerpt
from app.change_intelligence.schemas.context import (
    AnalysisContext,
    ChangedFileContext,
    CommitContext,
)
from app.llm.service import LLMService

_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "into",
    "onto",
    "a",
    "an",
    "of",
    "to",
    "in",
    "on",
    "is",
    "are",
    "be",
    "by",
    "as",
    "or",
    "at",
    "its",
    "it",
    "task",
    "project",
    "belongs",
    "assigned",
    "employee",
    "depends",
    "associated",
    "repositories",
}

_INFRA_PATH_MARKERS = (
    ".github/",
    "docker",
    "dockerfile",
    "compose",
    "package-lock",
    "yarn.lock",
    "poetry.lock",
    "requirements.txt",
    "pyproject.toml",
    "ci/",
    ".circleci/",
    "Makefile",
    "infra/",
    "deploy/",
    "k8s/",
    "helm/",
)

# Requirements that describe ownership/context, not functional change intent.
_CONTEXT_ONLY_SOURCES = {
    RequirementSourceKind.ASSIGNMENT,
    RequirementSourceKind.PROJECT,
    RequirementSourceKind.REPOSITORY_ASSOCIATION,
    RequirementSourceKind.DEPENDENCY,
}


class CodeChangeAnalysisEngine:
    """Classify PR file changes against structured task requirements."""

    def __init__(self, llm: LLMService | None = None) -> None:
        self._llm = llm

    async def explain(
        self,
        *,
        context: AnalysisContext,
        understanding: TaskUnderstandingResult,
        analyzed_at: datetime | None = None,
    ) -> tuple[ChangeSummary, list[FileChangeAnalysis], OverallAnalysis]:
        """Deterministic classification, plus grounded model notes when configured."""
        summary, file_analyses, overall = self.analyze(
            context=context,
            understanding=understanding,
            analyzed_at=analyzed_at,
        )
        if self._llm is None:
            return summary, file_analyses, overall
        from app.change_intelligence.services.code_change_analysis_llm import (
            enrich_code_change_analysis,
        )

        return await enrich_code_change_analysis(
            summary,
            file_analyses,
            overall,
            context.changed_files,
            self._llm,
        )

    def analyze(
        self,
        *,
        context: AnalysisContext,
        understanding: TaskUnderstandingResult,
        analyzed_at: datetime | None = None,
    ) -> tuple[ChangeSummary, list[FileChangeAnalysis], OverallAnalysis]:
        now = analyzed_at or datetime.now(UTC)
        _ = now
        functional_requirements = [
            req
            for req in understanding.requirements
            if req.kind == RequirementKind.EXPLICIT
            and req.source_kind not in _CONTEXT_ONLY_SOURCES
        ]
        file_analyses = [
            self._analyze_file(
                changed_file,
                functional_requirements,
                commits=context.commits,
            )
            for changed_file in context.changed_files
        ]
        summary = self._build_summary(context, file_analyses)
        overall = self._build_overall(understanding, functional_requirements, file_analyses)
        return summary, file_analyses, overall

    def _analyze_file(
        self,
        changed_file: ChangedFileContext,
        requirements: list[StructuredRequirement],
        *,
        commits: list[CommitContext],
    ) -> FileChangeAnalysis:
        change_type = self._change_type(changed_file.status)
        diff = changed_file.diff
        diff_available = diff is not None
        diff_truncated = bool(diff and ("\n... [truncated]" in diff or diff.endswith("…")))
        diff_excerpt = truncate_diff_excerpt(diff)
        evidence: list[EvidenceReference] = [
            EvidenceReference(
                kind="file_path",
                reference=changed_file.path,
                detail=f"status={changed_file.status}",
            )
        ]
        if diff_available:
            evidence.append(
                EvidenceReference(
                    kind="diff",
                    reference=changed_file.path,
                    detail="Provider-supplied patch content.",
                )
            )
        else:
            evidence.append(
                EvidenceReference(
                    kind="missing_diff",
                    reference=changed_file.path,
                    detail="No patch/diff was supplied for this file.",
                )
            )

        commit_hits = [
            commit
            for commit in commits
            if changed_file.path.split("/")[-1].split(".")[0].lower()
            in commit.message.lower()
            or any(
                token in commit.message.lower()
                for token in self._tokens(changed_file.path)
                if len(token) > 4
            )
        ]
        for commit in commit_hits[:3]:
            evidence.append(
                EvidenceReference(
                    kind="commit_message",
                    reference=commit.commit_sha,
                    detail=commit.message,
                )
            )

        if not requirements:
            return FileChangeAnalysis(
                path=changed_file.path,
                change_type=change_type,
                additions=changed_file.additions,
                deletions=changed_file.deletions,
                diff_available=diff_available,
                diff_truncated=diff_truncated,
                diff_excerpt=diff_excerpt,
                classification=ChangeClassification.UNCERTAIN,
                explanation=(
                    "No functional task requirements are available to compare against "
                    "this change."
                ),
                related_requirement_ids=[],
                evidence=evidence,
                certainty=EvidenceCertainty.NONE,
                uncertainty_reasons=["missing_functional_requirements"],
            )

        path_lower = changed_file.path.lower()
        diff_text = (diff or "").lower()
        blob = f"{path_lower}\n{diff_text}"
        matched: list[tuple[StructuredRequirement, set[str]]] = []
        for requirement in requirements:
            tokens = self._tokens(requirement.statement)
            hits = {token for token in tokens if token in blob or token in path_lower}
            # Explicit path mentions in the requirement statement.
            for fragment in re.findall(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9]+", requirement.statement):
                if fragment.lower() in path_lower:
                    hits.add(fragment.lower())
            for fragment in re.findall(r"(?:src|api|ui|app)/[A-Za-z0-9_./-]+", requirement.statement):
                if fragment.lower() in path_lower:
                    hits.add(fragment.lower())
            if hits:
                matched.append((requirement, hits))

        infra = self._is_infrastructure_path(changed_file.path)
        related_ids = [req.requirement_id for req, _ in matched]
        matched_token_count = sum(len(hits) for _, hits in matched)

        if matched and diff_available and not infra and matched_token_count >= 2:
            return FileChangeAnalysis(
                path=changed_file.path,
                change_type=change_type,
                additions=changed_file.additions,
                deletions=changed_file.deletions,
                diff_available=diff_available,
                diff_truncated=diff_truncated,
                diff_excerpt=diff_excerpt,
                classification=ChangeClassification.IN_SCOPE,
                explanation=(
                    "Diff and path evidence overlap multiple tokens from explicit task "
                    f"requirements ({', '.join(related_ids)})."
                ),
                related_requirement_ids=related_ids,
                evidence=evidence
                + [
                    EvidenceReference(
                        kind="requirement_match",
                        reference=req.requirement_id,
                        detail=", ".join(sorted(hits)),
                    )
                    for req, hits in matched
                ],
                certainty=EvidenceCertainty.HIGH if not diff_truncated else EvidenceCertainty.MEDIUM,
                uncertainty_reasons=["diff_truncated"] if diff_truncated else [],
            )

        if matched and infra:
            return FileChangeAnalysis(
                path=changed_file.path,
                change_type=change_type,
                additions=changed_file.additions,
                deletions=changed_file.deletions,
                diff_available=diff_available,
                diff_truncated=diff_truncated,
                diff_excerpt=diff_excerpt,
                classification=ChangeClassification.PARTIALLY_IN_SCOPE,
                explanation=(
                    "This appears to be supporting infrastructure with some overlap to "
                    "task requirement tokens; it is not itself a direct functional "
                    "implementation of the stated requirements."
                ),
                related_requirement_ids=related_ids,
                evidence=evidence,
                certainty=EvidenceCertainty.MEDIUM if diff_available else EvidenceCertainty.LOW,
                uncertainty_reasons=[] if diff_available else ["missing_diff"],
            )

        if matched and not diff_available:
            return FileChangeAnalysis(
                path=changed_file.path,
                change_type=change_type,
                additions=changed_file.additions,
                deletions=changed_file.deletions,
                diff_available=False,
                diff_truncated=False,
                diff_excerpt=diff_excerpt,
                classification=ChangeClassification.UNCERTAIN,
                explanation=(
                    "Path tokens overlap task requirements, but no diff is available so "
                    "the change cannot be classified confidently from filenames alone."
                ),
                related_requirement_ids=related_ids,
                evidence=evidence,
                certainty=EvidenceCertainty.LOW,
                uncertainty_reasons=["missing_diff", "filename_only_evidence"],
            )

        if matched and matched_token_count == 1:
            return FileChangeAnalysis(
                path=changed_file.path,
                change_type=change_type,
                additions=changed_file.additions,
                deletions=changed_file.deletions,
                diff_available=diff_available,
                diff_truncated=diff_truncated,
                diff_excerpt=diff_excerpt,
                classification=ChangeClassification.PARTIALLY_IN_SCOPE,
                explanation=(
                    "Only weak token overlap with task requirements was found; the change "
                    "may be related but is not strongly evidenced as in-scope."
                ),
                related_requirement_ids=related_ids,
                evidence=evidence,
                certainty=EvidenceCertainty.LOW,
                uncertainty_reasons=["weak_token_overlap"],
            )

        if infra and not matched:
            return FileChangeAnalysis(
                path=changed_file.path,
                change_type=change_type,
                additions=changed_file.additions,
                deletions=changed_file.deletions,
                diff_available=diff_available,
                diff_truncated=diff_truncated,
                diff_excerpt=diff_excerpt,
                classification=ChangeClassification.UNCERTAIN,
                explanation=(
                    "Infrastructure-looking path with no evidenced relationship to the "
                    "task requirements; it may be legitimate support work but cannot be "
                    "classified as in-scope from available evidence."
                ),
                related_requirement_ids=[],
                evidence=evidence,
                certainty=EvidenceCertainty.LOW,
                uncertainty_reasons=["infrastructure_without_requirement_overlap"],
            )

        if not matched and diff_available:
            return FileChangeAnalysis(
                path=changed_file.path,
                change_type=change_type,
                additions=changed_file.additions,
                deletions=changed_file.deletions,
                diff_available=True,
                diff_truncated=diff_truncated,
                diff_excerpt=diff_excerpt,
                classification=ChangeClassification.OUT_OF_SCOPE,
                explanation=(
                    "Available path and diff evidence do not overlap explicit functional "
                    "task requirements."
                ),
                related_requirement_ids=[],
                evidence=evidence,
                certainty=EvidenceCertainty.MEDIUM,
                uncertainty_reasons=[],
            )

        return FileChangeAnalysis(
            path=changed_file.path,
            change_type=change_type,
            additions=changed_file.additions,
            deletions=changed_file.deletions,
            diff_available=diff_available,
            diff_truncated=diff_truncated,
            diff_excerpt=diff_excerpt,
            classification=ChangeClassification.UNCERTAIN,
            explanation=(
                "Evidence is insufficient to relate this change to the task requirements."
            ),
            related_requirement_ids=[],
            evidence=evidence,
            certainty=EvidenceCertainty.NONE,
            uncertainty_reasons=["insufficient_evidence"],
        )

    def _build_summary(
        self, context: AnalysisContext, file_analyses: list[FileChangeAnalysis]
    ) -> ChangeSummary:
        counts = {
            ChangeType.ADDED: 0,
            ChangeType.MODIFIED: 0,
            ChangeType.REMOVED: 0,
            ChangeType.RENAMED: 0,
            ChangeType.UNKNOWN: 0,
        }
        with_diff = 0
        without_diff = 0
        for item in file_analyses:
            counts[item.change_type] += 1
            if item.diff_available:
                with_diff += 1
            else:
                without_diff += 1
        total = len(file_analyses)
        if total == 0:
            completeness = DiffCompleteness.EMPTY
        elif without_diff == 0:
            completeness = DiffCompleteness.COMPLETE
        elif with_diff == 0:
            completeness = DiffCompleteness.UNAVAILABLE
        else:
            completeness = DiffCompleteness.PARTIAL

        contributors = []
        if context.pull_request.creator and context.pull_request.creator.login:
            contributors.append(context.pull_request.creator.login)
        for actor in context.pull_request.contributors:
            if actor.login and actor.login not in contributors:
                contributors.append(actor.login)
        for commit in context.commits:
            if commit.author and commit.author.login and commit.author.login not in contributors:
                contributors.append(commit.author.login)

        return ChangeSummary(
            total_files_changed=total,
            added_files=counts[ChangeType.ADDED],
            modified_files=counts[ChangeType.MODIFIED],
            removed_files=counts[ChangeType.REMOVED],
            renamed_files=counts[ChangeType.RENAMED],
            unknown_files=counts[ChangeType.UNKNOWN],
            files_with_diff=with_diff,
            files_without_diff=without_diff,
            diff_completeness=completeness,
            commit_count=len(context.commits),
            contributor_logins=contributors,
            summary=(
                f"{total} changed file(s); diff completeness={completeness.value}; "
                f"{len(context.commits)} commit(s); {len(contributors)} contributor identity(ies)."
            ),
        )

    def _build_overall(
        self,
        understanding: TaskUnderstandingResult,
        functional_requirements: list[StructuredRequirement],
        file_analyses: list[FileChangeAnalysis],
    ) -> OverallAnalysis:
        in_scope = [item.path for item in file_analyses if item.classification == ChangeClassification.IN_SCOPE]
        out_of_scope = [
            item.path
            for item in file_analyses
            if item.classification == ChangeClassification.OUT_OF_SCOPE
        ]
        partial = [
            item.path
            for item in file_analyses
            if item.classification == ChangeClassification.PARTIALLY_IN_SCOPE
        ]
        uncertain = [
            item.path
            for item in file_analyses
            if item.classification == ChangeClassification.UNCERTAIN
        ]

        covered: list[RequirementCoverage] = []
        not_covered: list[RequirementCoverage] = []
        for requirement in functional_requirements:
            supporting = [
                item.path
                for item in file_analyses
                if requirement.requirement_id in item.related_requirement_ids
                and item.classification
                in {
                    ChangeClassification.IN_SCOPE,
                    ChangeClassification.PARTIALLY_IN_SCOPE,
                }
            ]
            if supporting:
                covered.append(
                    RequirementCoverage(
                        requirement_id=requirement.requirement_id,
                        statement=requirement.statement,
                        demonstrably_covered=True,
                        supporting_paths=supporting,
                        explanation=(
                            "At least one changed file evidenced overlap with this "
                            "requirement. This is not proof the requirement is fully implemented."
                        ),
                    )
                )
            else:
                not_covered.append(
                    RequirementCoverage(
                        requirement_id=requirement.requirement_id,
                        statement=requirement.statement,
                        demonstrably_covered=False,
                        supporting_paths=[],
                        explanation=(
                            "No changed-file evidence demonstrably overlapped this requirement."
                        ),
                    )
                )

        missing_evidence: list[str] = []
        limitations: list[str] = [
            "Deterministic token/path/diff overlap analysis only; not semantic code understanding.",
            "File classification is not a correctness, security, or test-adequacy judgment.",
            "A requirement may remain uncovered even when related files changed.",
        ]
        if understanding.completeness != "complete":
            limitations.append(understanding.summary)
            missing_evidence.extend(gap.message for gap in understanding.missing_information)
        if any(not item.diff_available for item in file_analyses):
            missing_evidence.append("One or more changed files lack provider diff content.")
            limitations.append("Filename-only evidence is never treated as high-certainty scope proof.")

        if not file_analyses:
            overall = OverallScopeClassification.UNCERTAIN
            summary = "No changed files were available to analyze."
        elif understanding.completeness == "insufficient" and not covered:
            overall = OverallScopeClassification.INCOMPLETE
            summary = "Task context is insufficient and no requirements were demonstrably covered."
        elif in_scope and not out_of_scope and not uncertain and not partial:
            overall = OverallScopeClassification.IN_SCOPE
            summary = "All analyzed files were classified in-scope based on available evidence."
        elif out_of_scope and not in_scope and not partial:
            overall = OverallScopeClassification.OUT_OF_SCOPE
            summary = "Analyzed files did not evidence a relationship to task requirements."
        elif in_scope or partial:
            overall = OverallScopeClassification.PARTIALLY_IN_SCOPE
            summary = (
                "The pull request mixes in-scope and/or partially related changes with "
                "out-of-scope or uncertain changes, or supporting infrastructure."
            )
        else:
            overall = OverallScopeClassification.UNCERTAIN
            summary = "Available evidence was insufficient to classify overall PR scope."

        return OverallAnalysis(
            overall_scope_classification=overall,
            requirements_covered=covered,
            requirements_not_demonstrably_covered=not_covered,
            in_scope_paths=in_scope,
            out_of_scope_paths=out_of_scope,
            partially_related_paths=partial,
            uncertain_paths=uncertain,
            missing_evidence=missing_evidence,
            limitations=limitations,
            summary=summary,
        )

    @staticmethod
    def analysis_status_for(
        understanding: TaskUnderstandingResult,
        overall: OverallAnalysis,
    ) -> AnalysisStatus:
        if overall.overall_scope_classification == OverallScopeClassification.INCOMPLETE:
            return AnalysisStatus.INCOMPLETE_TASK_CONTEXT
        if understanding.completeness == "insufficient":
            return AnalysisStatus.INCOMPLETE_TASK_CONTEXT
        if understanding.completeness == "partial" or overall.uncertain_paths or overall.missing_evidence:
            return AnalysisStatus.PARTIAL
        return AnalysisStatus.COMPLETE

    @staticmethod
    def _change_type(status: str) -> ChangeType:
        normalized = status.strip().lower()
        if normalized in {"added", "add", "new"}:
            return ChangeType.ADDED
        if normalized in {"modified", "changed", "edited", "update", "updated"}:
            return ChangeType.MODIFIED
        if normalized in {"removed", "deleted", "delete", "remove"}:
            return ChangeType.REMOVED
        if normalized in {"renamed", "rename"}:
            return ChangeType.RENAMED
        return ChangeType.UNKNOWN

    @staticmethod
    def _tokens(text: str) -> set[str]:
        raw = re.findall(r"[a-zA-Z][a-zA-Z0-9_]{2,}", text.lower())
        return {token for token in raw if token not in _STOPWORDS}

    @staticmethod
    def _is_infrastructure_path(path: str) -> bool:
        lowered = path.lower()
        return any(marker in lowered for marker in _INFRA_PATH_MARKERS)
