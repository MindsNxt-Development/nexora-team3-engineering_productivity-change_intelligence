# Scope replay regression fixtures

`inputs.json` holds the cached no-LLM replay inputs for:

- library Task A PR #1–#4 and Task B PR #2
- leave PR #1–#7
- ticketing PR #1–#5

Each case stores the cached hunk attributions, fulfilment labels, cross-task
findings, pull-request patches, and head-file sources. The regression test
replays the deterministic scope steps and compares the result with
`expectations.json`.

## Update expectations after a reviewed change

From `api/`:

```bash
PYTHONPATH=. .venv/bin/python scripts/update_scope_replay_expectations.py
```

That command rewrites `expectations.json` from the current code and the
committed inputs. It does not call the LLM or GitHub. Review the diff and
commit it only when the new verdicts, hunk roles, fulfilment labels, and
cross-task findings are intentional.

Do not run the update command from the test suite.
