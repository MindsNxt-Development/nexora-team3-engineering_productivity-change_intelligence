"""CLI: import encrypted deployment workflow registry into SQLite.

Usage (from api/):
  python -m app.scripts.import_workflow_registry

Leaves the encrypted registry file unchanged. Never prints PATs or keys.
"""

from __future__ import annotations

import json
import sys

from app.core.config import get_settings
from app.db.session import init_db, shutdown_db
from app.services.workflow_registry_import import WorkflowRegistryImportService


def main() -> int:
    settings = get_settings()
    init_db(settings)
    try:
        report = WorkflowRegistryImportService(settings).import_from_encrypted_store()
        print(json.dumps(report.as_dict(), indent=2, sort_keys=True))
        return 0 if report.success else 1
    finally:
        shutdown_db()


if __name__ == "__main__":
    sys.exit(main())
