#!/usr/bin/env python3
"""Capture live scope cases and recorded judge replies.

Fetches the configured live repository pull requests and the live task, runs
the scope pipeline, and writes the prompts, replies, hunks, and verdicts.
Captures are generated only by this script. Re-run it when prompts change.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

API_ROOT = Path(__file__).resolve().parents[1] / "api"
sys.path.insert(0, str(API_ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(API_ROOT / ".env")

from app.change_intelligence.persistence.memory_analysis_report_store import (  # noqa: E402
    InMemoryAnalysisReportStore,
)
from app.change_intelligence.providers.github_live_mapping import (  # noqa: E402
    repository_id_for,
)
from app.change_intelligence.providers.hybrid_runtime import (  # noqa: E402
    require_hybrid_github_client,
)
from app.change_intelligence.providers.monday_tasks import (  # noqa: E402
    MondayProjectTaskProvider,
)
from app.change_intelligence.services.acceptance_pipeline import (  # noqa: E402
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.change_intelligence.storage.mapping_review_store import (  # noqa: E402
    create_in_memory_mapping_review_store,
)
from app.core.config import get_settings  # noqa: E402
from app.llm.factory import build_llm_service, build_nvidia_llm_service  # noqa: E402
from app.llm.models import LLMCompletion, LLMCompletionRequest  # noqa: E402
from app.llm.service import LLMService  # noqa: E402


class RecordingProvider:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.model = getattr(inner, "model", None)
        self.provider_name = getattr(inner, "provider_name", None)
        self.calls: list[dict[str, str]] = []

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        system = ""
        user = ""
        for message in request.messages:
            if message.role == "system":
                system = message.content
            elif message.role == "user":
                user = message.content
        completion = await self.inner.complete(request)
        self.calls.append(
            {
                "system": system,
                "user": user,
                "reply": completion.content,
                "model": completion.model,
            }
        )
        return completion

    def connection_report(self, **kwargs):
        return self.inner.connection_report(**kwargs)


async def _task_payload(task_id: str) -> dict:
    provider = MondayProjectTaskProvider()
    task = await provider.get_task(task_id)
    if task is None:
        raise SystemExit(f"task {task_id} was not found on the configured Monday board")
    return task.model_dump(mode="json")


async def capture_heads(client, args: argparse.Namespace) -> None:
    """Write each pull request's changed files at its head commit to heads/prN/."""
    root = Path(args.output) / "heads"
    for number in args.pull_requests:
        payload = await client.get_pull_request(args.owner, args.repo, number)
        head = str((payload.get("head") or {}).get("sha") or "")
        files: list[dict] = []
        page = 1
        while True:
            batch, more = await client.list_pull_request_files(
                args.owner, args.repo, number, page=page, per_page=100
            )
            files.extend(batch)
            if not more:
                break
            page += 1
        for item in files:
            if item.get("status") == "removed":
                continue
            path = str(item["filename"])
            content = await client.get_repository_file_content(
                args.owner, args.repo, path, ref=head
            )
            target = root / f"pr{number}" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content.decoded_text or "", encoding="utf-8")
            print(f"wrote {target} at {head[:12]}")


async def capture(args: argparse.Namespace) -> None:
    os.environ.setdefault("CI_TASK_PROVIDER", "monday")
    get_settings.cache_clear()
    settings = get_settings()
    client = require_hybrid_github_client(settings)
    if args.heads_only:
        try:
            await capture_heads(client, args)
        finally:
            await client.aclose()
        return
    judge_model = (settings.ci_scope_judge_model or "").strip()
    if judge_model.startswith("nvidia/") or judge_model == (settings.nvidia_model or "").strip():
        live = build_nvidia_llm_service(settings)
    else:
        live = build_llm_service(settings)
    recorder = RecordingProvider(live._provider)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    if not args.record_stem:
        task = await _task_payload(args.task_id)
        (out / "task.json").write_text(json.dumps(task, indent=2) + "\n", encoding="utf-8")
    summary = []
    try:
        for number in args.pull_requests:
            payload = await client.get_pull_request(
                args.owner, args.repo, number
            )
            base = str((payload.get("base") or {}).get("sha") or "")
            head = str((payload.get("head") or {}).get("sha") or "")
            recorder.calls.clear()
            pipeline = create_acceptance_pipeline(
                llm=LLMService(recorder),
                store=InMemoryAnalysisReportStore(),
                mapping_review_store=create_in_memory_mapping_review_store(),
                data_mode="hybrid",
                github_client=client,
            )
            result = await pipeline.run(
                AcceptancePipelineRequest(
                    repository_id=repository_id_for(f"{args.owner}/{args.repo}"),
                    pull_request_number=number,
                    base_revision=base,
                    head_revision=head,
                    generated_at=datetime(2026, 12, 19, tzinfo=UTC),
                    task_id=None if args.omit_task_id else args.task_id,
                )
            )
            decision = result.impact.scope.semantic_scope.scope_decision
            association = result.context.task_association if result.context else None
            record = {
                "pull_request": number,
                "title": payload.get("title"),
                "body": payload.get("body"),
                "head_ref": (payload.get("head") or {}).get("ref"),
                "base_revision": base,
                "head_revision": head,
                "task_id": result.task_id,
                "linking_method": None if association is None else association.method.value,
                "judge_model": None if decision is None else decision.judge_model,
                "scope_decision": None if decision is None else decision.model_dump(mode="json"),
                "calls": list(recorder.calls),
            }
            stem = args.record_stem or f"pr{number}"
            if args.record_stem and len(args.pull_requests) > 1:
                stem = f"{args.record_stem}{number}"
            (out / f"{stem}.json").write_text(
                json.dumps(record, indent=2) + "\n", encoding="utf-8"
            )
            summary.append(
                {
                    "pull_request": number,
                    "task_id": result.task_id,
                    "scope_verdict": None if decision is None else decision.scope_verdict,
                }
            )
    finally:
        await client.aclose()
    if not args.record_stem:
        (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", default="Nishty-00")
    parser.add_argument("--repo", default="library-manament-demo")
    parser.add_argument("--task-id", default="team2:task:enforce-member-borrowing-limits")
    parser.add_argument("--pull-requests", nargs="+", type=int, default=[1, 2, 3, 4])
    parser.add_argument(
        "--model",
        default="",
        help="Optional CI_SCOPE_JUDGE_MODEL override for this capture.",
    )
    parser.add_argument(
        "--output",
        default=str(Path(__file__).resolve().parents[1] / "api" / "tests" / "fixtures" / "scope_cases"),
    )
    parser.add_argument(
        "--omit-task-id",
        action="store_true",
        help="Run the pipeline without a requested task id so automatic linking is recorded.",
    )
    parser.add_argument(
        "--record-stem",
        default="",
        help="Write each capture as {stem}.json instead of prN.json, without rewriting summary.json.",
    )
    parser.add_argument(
        "--heads-only",
        action="store_true",
        help="Only write each PR's changed files at its head commit to heads/prN/ (no model calls).",
    )
    args = parser.parse_args()
    if args.model:
        os.environ["CI_SCOPE_JUDGE_MODEL"] = args.model
    asyncio.run(capture(args))


if __name__ == "__main__":
    main()
