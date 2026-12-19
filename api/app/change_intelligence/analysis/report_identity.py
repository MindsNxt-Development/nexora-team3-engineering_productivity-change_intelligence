"""Canonical identity for Module 12 analysis-report snapshots.

``generated_at`` is report metadata. It is not an input to ``analysis_id``
or ``content_hash``. Retrying the same logical analysis therefore addresses
the same snapshot. A different repository, pull request, task, or revision
is a different analysis. Changed upstream evidence is a different content
hash and a new snapshot of that analysis.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from pydantic import BaseModel

SCHEMA_VERSION = "12.0"
ANALYSIS_ID_PREFIX = "cia:"
SNAPSHOT_ID_PREFIX = "cis:"

# Removed from evidence documents before hashing. These timestamps describe
# when a result was produced, not what the result decided.
EVIDENCE_METADATA_KEYS = frozenset(
    {
        "generated_at",
        "analyzed_at",
        "requested_at",
        "created_at",
        "updated_at",
        # Context assembly stamps these at request time. They describe when
        # the run happened, not which evidence was supplied.
        "resolved_at",
        "retrieved_at",
    }
)

# Fixed stage order. Modules 1–3, 4–6, and 7–11 match the existing contracts.
STAGE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("1-3", "context", "context"),
    ("4-6", "code_change", "code_change"),
    ("7", "impact", "impact"),
    ("8", "risk", "risk"),
    ("9", "tests", "tests"),
    ("10", "validation", "validation"),
    ("11", "readiness", "readiness"),
)

REPORT_LIMITATIONS = (
    "Module 12 records precomputed Module 1–11 results and does not execute missing upstream stages.",
    "A persisted snapshot does not approve, merge, deploy, or run tests.",
)


class ReportIdentityError(ValueError):
    """Raised when a hash payload contains report metadata or a non-finite number."""


def canonical_json(value: Any) -> str:
    """Serialize ``value`` for hashing.

    Rules:
    - objects have lexicographically sorted keys;
    - arrays keep their existing order;
    - strings, integers, booleans, and null are encoded as JSON;
    - finite floats are encoded with ``json.dumps``;
    - no insignificant whitespace (separators are ``,`` and ``:``);
    - UTF-8, ``ensure_ascii=False``;
    - a ``generated_at`` key at any depth is rejected.
    """
    return json.dumps(
        _normalize(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def analysis_identity(
    *,
    repository_id: str,
    pull_request_id: str | None,
    pull_request_number: int | None,
    base_revision: str,
    head_revision: str,
    task_id: str | None,
) -> dict[str, Any]:
    """Exact ``analysis_id`` input.

    Keys, always present: ``schema_version``, ``repository_id``,
    ``pull_request_id``, ``pull_request_number``, ``base_revision``,
    ``head_revision``, ``task_id``.
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "repository_id": repository_id,
        "pull_request_id": pull_request_id,
        "pull_request_number": pull_request_number,
        "base_revision": base_revision,
        "head_revision": head_revision,
        "task_id": task_id,
    }


def make_analysis_id(identity: dict[str, Any]) -> str:
    digest = hashlib.sha256(canonical_json(identity).encode("utf-8")).hexdigest()
    return f"{ANALYSIS_ID_PREFIX}{digest[:40]}"


def make_content_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def make_snapshot_id(analysis_id: str, content_hash: str) -> str:
    raw = f"{analysis_id}\n{content_hash}".encode("utf-8")
    return f"{SNAPSHOT_ID_PREFIX}{hashlib.sha256(raw).hexdigest()[:40]}"


def content_payload(
    identity: dict[str, Any],
    stages: list[dict[str, Any]],
    *,
    report_sections: list[dict[str, Any]] | None = None,
    stage_executions: list[dict[str, Any]] | None = None,
    scope_assessment_traces: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Exact ``content_hash`` input.

    Keys: ``schema_version``, ``identity`` (the analysis-id object),
    ``stages`` in ``STAGE_SPECS`` order, ``report_sections``,
    ``stage_executions``, and ``scope_assessment_traces``. Each stage has
    ``module``, ``name``, ``present``, ``result_id``, ``schema_version``,
    ``status``, ``identity_status``, and ``evidence_digest``. Persisted
    report sections, execution records, and per-AC scope traces are part of
    the hash. ``generated_at`` is absent.
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "identity": identity,
        "stages": stages,
        "report_sections": [] if report_sections is None else report_sections,
        "stage_executions": [] if stage_executions is None else stage_executions,
        "scope_assessment_traces": (
            [] if scope_assessment_traces is None else scope_assessment_traces
        ),
    }


def build_stages(
    sources: dict[str, BaseModel | None],
    *,
    repository_id: str,
    pull_request_id: str | None,
    pull_request_number: int | None,
    base_revision: str,
    head_revision: str,
) -> list[dict[str, Any]]:
    stages: list[dict[str, Any]] = []
    for module, name, field_name in STAGE_SPECS:
        stages.append(
            _stage(
                module,
                name,
                sources.get(field_name),
                repository_id=repository_id,
                pull_request_id=pull_request_id,
                pull_request_number=pull_request_number,
                base_revision=base_revision,
                head_revision=head_revision,
            )
        )
    return stages


def report_completeness(stages: list[dict[str, Any]]) -> str:
    """Complete only when every stage was supplied and accepted.

    A stage that is missing, revision-mismatched, or revision-unverifiable
    keeps the report from being complete.
    """
    present = [stage for stage in stages if stage["present"]]
    if not present:
        return "unavailable"
    if any(stage["identity_status"] != "matched" for stage in present):
        return "incomplete"
    if len(present) == len(stages):
        return "complete"
    return "partial"


def evidence_document(value: Any) -> Any:
    """Drop production timestamps, then return a canonical-json-ready value."""
    if isinstance(value, dict):
        return {
            key: evidence_document(item)
            for key, item in value.items()
            if key not in EVIDENCE_METADATA_KEYS
        }
    if isinstance(value, list):
        return [evidence_document(item) for item in value]
    return value


def _stage(
    module: str,
    name: str,
    model: BaseModel | None,
    *,
    repository_id: str,
    pull_request_id: str | None,
    pull_request_number: int | None,
    base_revision: str,
    head_revision: str,
) -> dict[str, Any]:
    if model is None:
        return {
            "module": module,
            "name": name,
            "present": False,
            "result_id": None,
            "schema_version": None,
            "status": None,
            "identity_status": "not_supplied",
            "evidence_digest": None,
        }
    dumped = model.model_dump(mode="json")
    identity_status = _identity_status(
        name,
        dumped,
        repository_id=repository_id,
        pull_request_id=pull_request_id,
        pull_request_number=pull_request_number,
        base_revision=base_revision,
        head_revision=head_revision,
    )
    status = dumped.get("status")
    if status is not None:
        status = str(status)
    if identity_status != "matched":
        status = "identity_mismatch"
    result_id = (
        dumped.get("result_id")
        or dumped.get("analysis_id")
        or dumped.get("assessment_id")
        or dumped.get("decision_id")
    )
    schema_version = dumped.get("schema_version")
    digest = hashlib.sha256(
        canonical_json(evidence_document(dumped)).encode("utf-8")
    ).hexdigest()
    return {
        "module": module,
        "name": name,
        "present": True,
        "result_id": None if result_id is None else str(result_id),
        "schema_version": None if schema_version is None else str(schema_version),
        "status": status,
        "identity_status": identity_status,
        "evidence_digest": digest,
    }


def _identity_status(
    stage_name: str,
    dumped: dict[str, Any],
    *,
    repository_id: str,
    pull_request_id: str | None,
    pull_request_number: int | None,
    base_revision: str,
    head_revision: str,
) -> str:
    subject = _subject_identity(stage_name, dumped)
    if subject is not None:
        return subject
    model_repository, model_pull_request_id, model_number = _subject_fields(stage_name, dumped)
    if model_repository is not None and model_repository != repository_id:
        return "repository_mismatch"
    if (
        pull_request_id is not None
        and model_pull_request_id is not None
        and model_pull_request_id != pull_request_id
    ):
        return "pull_request_mismatch"
    if (
        pull_request_number is not None
        and model_number is not None
        and model_number != pull_request_number
    ):
        return "pull_request_mismatch"
    return _revision_status(
        stage_name,
        dumped,
        requested_base=base_revision,
        requested_head=head_revision,
    )


def _subject_identity(stage_name: str, dumped: dict[str, Any]) -> str | None:
    if stage_name != "context":
        return None
    repository = dumped.get("repository") if isinstance(dumped.get("repository"), dict) else {}
    pull_request = dumped.get("pull_request") if isinstance(dumped.get("pull_request"), dict) else {}
    repository_id = _text(repository.get("repository_id"))
    pull_repository_id = _text(pull_request.get("repository_id"))
    if repository_id is not None and pull_repository_id is not None and repository_id != pull_repository_id:
        return "repository_mismatch"
    return None


def _subject_fields(
    stage_name: str, dumped: dict[str, Any]
) -> tuple[str | None, str | None, int | None]:
    if stage_name == "context":
        repository = dumped.get("repository") if isinstance(dumped.get("repository"), dict) else {}
        pull_request = dumped.get("pull_request") if isinstance(dumped.get("pull_request"), dict) else {}
        number = pull_request.get("number")
        return (
            _text(pull_request.get("repository_id")) or _text(repository.get("repository_id")),
            _text(pull_request.get("pull_request_id")),
            number if isinstance(number, int) else None,
        )
    number = dumped.get("pull_request_number")
    return (
        _text(dumped.get("repository_id")),
        _text(dumped.get("pull_request_id")),
        number if isinstance(number, int) else None,
    )


def _revision_status(
    stage_name: str,
    dumped: dict[str, Any],
    *,
    requested_base: str,
    requested_head: str,
) -> str:
    if stage_name == "code_change":
        return "revision_unverifiable"
    if stage_name == "context":
        head_branch = dumped.get("head_branch") if isinstance(dumped.get("head_branch"), dict) else {}
        return _compare_revisions(
            base=None,
            head=_text(head_branch.get("commit_sha")),
            requested_base=requested_base,
            requested_head=requested_head,
            base_required=False,
        )
    if stage_name in {"impact", "readiness"}:
        return _compare_revisions(
            base=_text(dumped.get("base_revision")),
            head=_text(dumped.get("head_revision")),
            requested_base=requested_base,
            requested_head=requested_head,
            base_required=True,
        )
    if stage_name == "risk":
        return _compare_revisions(
            base=_text(dumped.get("base_revision")),
            head=_text(dumped.get("head_revision")),
            requested_base=requested_base,
            requested_head=requested_head,
            base_required=False,
        )
    if stage_name in {"tests", "validation"}:
        return _compare_revisions(
            base=_text(dumped.get("base_revision")),
            head=_text(dumped.get("revision")),
            requested_base=requested_base,
            requested_head=requested_head,
            base_required=False,
        )
    return "revision_unverifiable"


def _compare_revisions(
    *,
    base: str | None,
    head: str | None,
    requested_base: str,
    requested_head: str,
    base_required: bool,
) -> str:
    if head is None or (base_required and base is None):
        return "revision_unverifiable"
    if head != requested_head:
        return "revision_mismatch"
    if base is not None and base != requested_base:
        return "revision_mismatch"
    return "matched"


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text


def _normalize(value: Any) -> Any:
    if isinstance(value, dict):
        if "generated_at" in value:
            raise ReportIdentityError(
                "generated_at is report metadata and is excluded from "
                "analysis_id and content_hash."
            )
        return {key: _normalize(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ReportIdentityError("content hashing rejects non-finite numbers.")
        return value
    raise ReportIdentityError(f"Unsupported canonical value type: {type(value).__name__}")
