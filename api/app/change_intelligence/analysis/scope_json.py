"""JSON parsing and response-shape normalization for scope validation LLM replies."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class _AssessmentRejection:
    """Structured reason an LLM assessment failed validation (no raw provider text)."""

    requirement_id: str | None
    stage: str
    category: str
    detail: str


def _truncate_text(value: str, limit: int) -> str:
    text = " ".join(value.split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _normalize_claim_list(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        return [{"description": _truncate_text(text, 500), "evidence_refs": []}] if text else []
    if not isinstance(raw, list):
        return []
    claims: list[dict[str, Any]] = []
    for entry in raw[:12]:
        if isinstance(entry, str):
            text = entry.strip()
            if text:
                claims.append(
                    {"description": _truncate_text(text, 500), "evidence_refs": []}
                )
            continue
        if not isinstance(entry, dict):
            continue
        description = entry.get("description")
        if not isinstance(description, str) or not description.strip():
            # Common alternate keys from structured-output drift.
            for alt in ("text", "claim", "summary", "statement"):
                alt_value = entry.get(alt)
                if isinstance(alt_value, str) and alt_value.strip():
                    description = alt_value
                    break
        if not isinstance(description, str) or not description.strip():
            continue
        refs_raw = entry.get("evidence_refs", entry.get("evidence_ids", []))
        refs: list[str] = []
        if isinstance(refs_raw, list):
            for ref in refs_raw[:32]:
                if isinstance(ref, str) and ref.strip():
                    refs.append(ref.strip())
        elif isinstance(refs_raw, str) and refs_raw.strip():
            refs.append(refs_raw.strip())
        claims.append(
            {
                "description": _truncate_text(description, 500),
                "evidence_refs": refs,
            }
        )
    return claims


def _normalize_interpretation(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        return {
            "expected_behaviour": _truncate_text(text, 500),
            "inputs_outputs": "",
            "preconditions": "",
            "state_changes": "",
            "success_failure": "",
            "error_handling": "",
            "observable_evidence": "",
        }
    if not isinstance(raw, dict):
        return None
    expected = raw.get("expected_behaviour") or raw.get("expected_behavior")
    if not isinstance(expected, str) or not expected.strip():
        for alt in ("summary", "behaviour", "behavior", "interpretation"):
            alt_value = raw.get(alt)
            if isinstance(alt_value, str) and alt_value.strip():
                expected = alt_value
                break
    if not isinstance(expected, str) or not expected.strip():
        return None

    def _field(*keys: str, limit: int = 400) -> str:
        for key in keys:
            value = raw.get(key)
            if isinstance(value, str):
                return _truncate_text(value, limit)
        return ""

    return {
        "expected_behaviour": _truncate_text(expected, 500),
        "inputs_outputs": _field("inputs_outputs", "inputs", "outputs"),
        "preconditions": _field("preconditions", "conditions"),
        "state_changes": _field("state_changes", "side_effects"),
        "success_failure": _field("success_failure", "success", "failure"),
        "error_handling": _field("error_handling", "errors"),
        "observable_evidence": _field("observable_evidence", "evidence_sought"),
    }


def _normalize_assessment_item(item: Any) -> Any:
    """Coerce common structured-output drift into the strict assessment schema."""
    if not isinstance(item, dict):
        return item
    allowed = {
        "requirement_id",
        "classification",
        "rationale",
        "evidence_refs",
        "interpretation",
        "direct_implementation",
        "supporting_functionality",
        "missing_functionality",
        "unrelated_changes",
    }
    out = {key: value for key, value in item.items() if key in allowed}
    # Alias recovery before dropping unknowns.
    if "requirement_id" not in out and isinstance(item.get("id"), str):
        out["requirement_id"] = item["id"]
    if "rationale" not in out:
        for alt in ("reasoning", "explanation", "summary"):
            if isinstance(item.get(alt), str) and item[alt].strip():
                out["rationale"] = item[alt]
                break
    if "evidence_refs" not in out and item.get("evidence_ids") is not None:
        out["evidence_refs"] = item.get("evidence_ids")
    if "classification" in out and isinstance(out["classification"], str):
        out["classification"] = out["classification"].strip().lower().replace(" ", "_")
        # Common near-miss labels.
        aliases = {
            "partial": "partially_implements",
            "partially": "partially_implements",
            "partially_completed": "partially_implements",
            "implemented": "implements",
            "in_scope": "implements",
            "already_implemented": "related_supporting",
            "not_completed": "not_implemented",
            "not_implement": "not_implemented",
            "out_of_scope": "unrelated",
            "supporting": "related_supporting",
            "related": "related_supporting",
            "insufficient": "insufficient_evidence",
            "modify": "modified",
            "changed": "modified",
        }
        out["classification"] = aliases.get(out["classification"], out["classification"])
    if isinstance(out.get("rationale"), str):
        out["rationale"] = _truncate_text(out["rationale"], 900)
    refs = out.get("evidence_refs", [])
    if isinstance(refs, str):
        refs = [refs]
    if isinstance(refs, list):
        out["evidence_refs"] = [
            ref.strip()
            for ref in refs[:32]
            if isinstance(ref, str) and ref.strip()
        ]
    else:
        out["evidence_refs"] = []
    out["interpretation"] = _normalize_interpretation(
        out.get("interpretation", item.get("interpretation"))
    )
    for key in (
        "direct_implementation",
        "supporting_functionality",
        "missing_functionality",
        "unrelated_changes",
    ):
        out[key] = _normalize_claim_list(out.get(key, item.get(key)))
    # insufficient_evidence must not carry claim arrays after coercion.
    if out.get("classification") == "insufficient_evidence":
        out["direct_implementation"] = []
        out["supporting_functionality"] = []
        out["missing_functionality"] = []
        out["unrelated_changes"] = []
    return out


def _json_object(content: str) -> dict[str, Any] | None:
    """Backward-compatible helper — prefer ``_parse_provider_json_object``."""
    payload, _rejection = _parse_provider_json_object(content, requirement_id=None)
    return payload


def _extract_assessments_payload(payload: dict[str, Any]) -> Any:
    """Return the assessments array from a parsed provider object.

    Supports the canonical ``{"assessments": [...]}`` shape and a single
    assessment object under ``assessments``. Does not invent assessments.
    """
    raw = payload.get("assessments")
    if raw is None and isinstance(payload.get("requirement_id"), str):
        # Model returned one assessment object as the root JSON object.
        return [payload]
    if isinstance(raw, dict):
        return [raw]
    return raw


def _strip_provider_noise(text: str) -> str:
    """Remove harmless provider wrappers without inventing JSON content."""
    cleaned = (text or "").strip().lstrip("\ufeff")
    # Reasoning / thinking wrappers some OpenAI-compatible hosts still emit.
    cleaned = re.sub(
        r"<think(?:ing)?\b[^>]*>[\s\S]*?</think(?:ing)?>",
        "",
        cleaned,
        flags=re.I,
    )
    cleaned = re.sub(r"</?think(?:ing)?>", "", cleaned, flags=re.I)
    fence = re.search(
        r"```(?:json|javascript|js)?\s*([\s\S]*?)\s*```",
        cleaned,
        flags=re.I,
    )
    if fence:
        cleaned = fence.group(1).strip()
    elif cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json|javascript|js)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _normalize_json_candidate(text: str) -> str:
    """Normalize only explicitly supported harmless JSON drift."""
    # Trailing commas before } or ] — common gpt-4o-mini drift.
    return re.sub(r",(\s*[}\]])", r"\1", text)


def _first_json_value_span(text: str) -> tuple[Any, int, int] | None:
    """Decode the first complete JSON value via ``raw_decode`` (brace-balanced).

    Returns ``(value, start_index, end_index)`` or ``None`` when no value decodes.
    Does not span from the first ``{`` to the last ``}`` — that incorrectly merges
    independent objects and triggers ``Extra data`` on ``json.loads``.
    """
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char not in "{[":
            continue
        slice_text = text[index:]
        try:
            value, consumed = decoder.raw_decode(slice_text)
        except json.JSONDecodeError:
            repaired = _normalize_json_candidate(slice_text)
            if repaired == slice_text:
                continue
            try:
                value, consumed = decoder.raw_decode(repaired)
            except json.JSONDecodeError:
                continue
            # Trailing-comma repair: consumed indexes the repaired string; use it
            # as a best-effort end bound within the original slice.
            return value, index, min(index + consumed, len(text))
        if consumed <= 0:
            continue
        return value, index, index + consumed
    return None


def _trailing_json_value_start(text: str, *, after: int) -> int | None:
    """Return the start index of another JSON value after ``after``, if any."""
    decoder = json.JSONDecoder()
    for offset, char in enumerate(text[after:]):
        if char not in "{[":
            if char.isspace():
                continue
            if char in ",;:.-*_`'\"()[]":
                continue
            # Letters/digits after the first value are trailing prose, not a
            # second JSON document — do not treat them as another assessment.
            if char.isalnum():
                return None
            continue
        absolute = after + offset
        try:
            decoder.raw_decode(text[absolute:])
        except json.JSONDecodeError:
            continue
        return absolute
    return None


def _assessment_objects(text: str) -> list[dict[str, Any]]:
    """Decode every complete assessment object already present in ``text``."""
    decoder = json.JSONDecoder()
    found: list[dict[str, Any]] = []
    index = 0
    while True:
        marker = text.find('"requirement_id"', index)
        if marker < 0:
            break
        start = text.rfind("{", 0, marker)
        if start < 0:
            index = marker + 1
            continue
        try:
            value, consumed = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            index = marker + 1
            continue
        if (
            isinstance(value, dict)
            and isinstance(value.get("requirement_id"), str)
            and isinstance(value.get("classification"), str)
        ):
            found.append(value)
            index = start + max(consumed, 1)
            continue
        index = marker + 1
    return found


def _recover_complete_assessment(text: str) -> dict[str, Any] | None:
    """Recover one complete assessment object from a truncated provider reply.

    Equivalent repeats of the same assessment are collapsed to the first
    complete object. Conflicting complete objects are not merged. Truncated
    fields are not invented.
    """
    found = _assessment_objects(text)
    if not found:
        return None
    first = found[0]
    signature = json.dumps(first, sort_keys=True, default=str)
    if any(json.dumps(item, sort_keys=True, default=str) != signature for item in found[1:]):
        return None
    return {"assessments": [first]}


def _parse_provider_json_object(
    content: str,
    *,
    requirement_id: str | None,
    finish_reason: str | None = None,
) -> tuple[dict[str, Any] | None, _AssessmentRejection | None]:
    """Extract exactly one JSON assessment payload with structured diagnostics.

    Accepts one object (``{"assessments":[...]}`` or a single assessment root) or
    one top-level assessments array. Trailing non-JSON prose after a single valid
    value is ignored. Multiple independent JSON values are rejected as ambiguous
    — never silently merged. Does not retry or log raw provider content.
    """
    finish_note = (
        f"; finish_reason={finish_reason}"
        if isinstance(finish_reason, str) and finish_reason.strip()
        else ""
    )
    if not (content or "").strip():
        return None, _AssessmentRejection(
            requirement_id=requirement_id,
            stage="json_parse",
            category="malformed_response",
            detail=f"provider response content was empty{finish_note}",
        )
    text = _strip_provider_noise(content)
    if not text:
        return None, _AssessmentRejection(
            requirement_id=requirement_id,
            stage="json_parse",
            category="malformed_response",
            detail=(
                "provider response had no JSON payload after wrapper stripping"
                f"{finish_note}"
            ),
        )

    span = _first_json_value_span(text)
    if span is None:
        recovered = _recover_complete_assessment(text)
        if recovered is not None:
            return recovered, None
        return None, _AssessmentRejection(
            requirement_id=requirement_id,
            stage="json_parse",
            category="malformed_response",
            detail=(
                "no complete JSON object or array could be decoded from provider "
                f"response{finish_note}"
            ),
        )

    value, _start, end = span
    second = _trailing_json_value_start(text, after=end)
    if second is not None:
        recovered = _recover_complete_assessment(text)
        if recovered is not None:
            return recovered, None
        return None, _AssessmentRejection(
            requirement_id=requirement_id,
            stage="json_parse",
            category="malformed_response",
            detail=(
                "ambiguous_multiple_json_values: provider response contained more "
                "than one independent JSON value; refusing to merge or discard "
                f"conflicting assessments{finish_note}"
            ),
        )

    if isinstance(value, dict):
        return value, None
    if isinstance(value, list):
        return {"assessments": value}, None
    return None, _AssessmentRejection(
        requirement_id=requirement_id,
        stage="json_parse",
        category="malformed_response",
        detail=f"json_root_type={type(value).__name__}{finish_note}",
    )
