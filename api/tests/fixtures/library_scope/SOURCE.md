# Library scope regression fixtures

Captured once from `https://github.com/Nishty-00/library-manament-demo` for
offline scope-validation regression tests. These trees are source facts, not
analysis conclusions.

| Ref | SHA |
| --- | --- |
| `main` (base) | `375b450bfa840b527c7b8ce6fbfbe1e780cb2572` |
| PR #1 head `feature/member-borrowing-limits` | `dbdf7952f680dec3efe4324069238b3772b57bf9` |
| PR #2 head `test/unrelated-catalogue-change` | `ab9657bce58f7b557dda5b0100e265e122b1c478` |

- `base/`, `pr1/`, `pr2/` are the repository trees at those revisions.
- `pr1_files.json` / `pr2_files.json` are the GitHub pull-request file lists.
- `pr3/` is a synthetic same-domain negative: `app/books.py` adds
  `format_book_availability`, a catalogue formatting helper that mentions
  `book` and `available_copies`. It is not a live GitHub PR.
- `recorded_replies/` holds one captured LLM judge reply per requirement for
  the offline stub. Replies were recorded with the production judge prompt
  (temperature 0) and are replayed by requirement id.

Do not refresh these files during ordinary test runs.
