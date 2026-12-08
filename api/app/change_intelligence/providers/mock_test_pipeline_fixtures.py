"""Small base/head snapshot for the Phase 5.6.7 pipeline.

Source text is AST-parsed by the existing engines and is never executed.
"""

from __future__ import annotations

from app.change_intelligence.providers.mock_repository_snapshot import (
    SnapshotFileAvailability,
    _FixtureEntry,
    _available,
)

TEST_PIPELINE_REPOSITORY_ID = "github:repository:ci-fixture-test-pipeline"
TEST_PIPELINE_BASE_REVISION = "a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1"
TEST_PIPELINE_HEAD_REVISION = "b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2"
TEST_PIPELINE_PARTIAL_REVISION = "c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3"
TEST_PIPELINE_EMPTY_REVISION = "d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4"
TEST_PIPELINE_TRUNCATED_REVISION = "e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5"

_INIT = ""

_AUTH_BASE = '''\
def login(user):
    return bool(user)


def logout(user):
    return None


class AuthService:
    def authenticate(self, user):
        return login(user)
'''

_AUTH_HEAD = '''\
def login(user):
    return bool(user) and user != "locked"


def logout(user):
    del user
    return None


class AuthService:
    def authenticate(self, user):
        return login(user) is True
'''

_BILLING = '''\
from shopcore.auth import login


def charge(amount):
    return amount if login("ok") else 0
'''

_REPORTS = '''\
import shopcore.billing


def render():
    return shopcore.billing.charge(1)
'''

_ORPHAN_BASE = '''\
def unused():
    return 1
'''

_ORPHAN_HEAD = '''\
def unused():
    return 2
'''

_DUP = '''\
def compute():
    return 1


def compute():
    return 2
'''

_TEST_AUTH = '''\
from shopcore.auth import login, logout, AuthService


def test_login():
    assert login("ada")
    assert login("ada")


def test_logout():
    assert logout("ada") is None


def test_authenticate():
    service = AuthService()
    assert service.authenticate("ada")
'''

_TEST_MODULE = '''\
import shopcore.auth


def test_auth_module_imported():
    assert True
'''

_TEST_REPORTS = '''\
import shopcore.reports


def test_render_module():
    assert True
'''

_TEST_CLASS = '''\
import unittest

from shopcore.auth import AuthService


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.service = AuthService()

    def test_ready(self):
        assert self.service is not None
'''

_TEST_BROKEN = '''\
def test_broken(
'''

_TEST_DYNAMIC = '''\
import importlib


def test_dynamic_import():
    module = importlib.import_module("shopcore.auth")
    assert module is not None
'''

_TEST_AMBIGUOUS = '''\
import shopcore.dup as dup


def test_ambiguous_attribute():
    assert dup.compute() in (1, 2)
'''


def _production(auth: str, orphan: str) -> dict[str, _FixtureEntry]:
    return {
        "shopcore/__init__.py": _available(_INIT),
        "shopcore/auth.py": _available(auth),
        "shopcore/billing.py": _available(_BILLING),
        "shopcore/reports.py": _available(_REPORTS),
        "shopcore/orphan.py": _available(orphan),
    }


def _tests() -> dict[str, _FixtureEntry]:
    return {
        "tests/test_auth.py": _available(_TEST_AUTH),
        "tests/test_module.py": _available(_TEST_MODULE),
        "tests/test_reports.py": _available(_TEST_REPORTS),
        "tests/test_auth_class.py": _available(_TEST_CLASS),
    }


def build_test_pipeline_base_inventory() -> dict[str, _FixtureEntry]:
    inventory = _production(_AUTH_BASE, _ORPHAN_BASE)
    inventory.update(_tests())
    return inventory


def build_test_pipeline_head_inventory() -> dict[str, _FixtureEntry]:
    inventory = _production(_AUTH_HEAD, _ORPHAN_HEAD)
    inventory.update(_tests())
    return inventory


def build_test_pipeline_partial_inventory() -> dict[str, _FixtureEntry]:
    inventory = build_test_pipeline_head_inventory()
    inventory["shopcore/dup.py"] = _available(_DUP)
    inventory["tests/test_broken.py"] = _available(_TEST_BROKEN)
    inventory["tests/test_dynamic.py"] = _available(_TEST_DYNAMIC)
    inventory["tests/test_ambiguous.py"] = _available(_TEST_AMBIGUOUS)
    return inventory


def build_test_pipeline_empty_inventory() -> dict[str, _FixtureEntry]:
    return _production(_AUTH_HEAD, _ORPHAN_HEAD)


def build_test_pipeline_truncated_inventory() -> dict[str, _FixtureEntry]:
    inventory = build_test_pipeline_head_inventory()
    inventory["shopcore/auth.py"] = _FixtureEntry(
        availability=SnapshotFileAvailability.TRUNCATED,
        content="def login(user):\n",
        content_truncated=True,
        language_hint="python",
        message="Provider returned truncated source",
    )
    inventory["tests/test_truncated.py"] = _FixtureEntry(
        availability=SnapshotFileAvailability.TRUNCATED,
        content="def test_cut(\n",
        content_truncated=True,
        language_hint="python",
        message="truncated test file",
    )
    return inventory
