"""Rewrite scope-replay expectations after a reviewed change.

This command does not call the LLM or GitHub. It replays the committed
fixtures in ``tests/fixtures/scope_replay/inputs.json`` and writes
``tests/fixtures/scope_replay/expectations.json``.

Review the diff before committing. Ordinary test runs must not rewrite
expectations.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

API = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API))

from tests.unit.change_intelligence.scope_replay import (  # noqa: E402
    EXPECTATIONS_PATH,
    replay_all,
)


def main() -> None:
    expectations = replay_all()
    EXPECTATIONS_PATH.write_text(
        json.dumps(expectations, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {EXPECTATIONS_PATH} ({len(expectations)} cases)")


if __name__ == "__main__":
    main()
