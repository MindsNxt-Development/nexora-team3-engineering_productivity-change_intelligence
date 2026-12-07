"""Deterministic snapshot fixtures for Phase 5.6.2 test discovery.

Never executed as Python under test — content is loaded only via AST parse.
"""

from __future__ import annotations

from app.change_intelligence.providers.mock_repository_snapshot import (
    SnapshotFileAvailability,
    _FixtureEntry,
    _available,
)

TEST_DISCOVERY_REPOSITORY_ID = "github:repository:ci-fixture-test-discovery"
TEST_DISCOVERY_REVISION = "td1111111111111111111111111111111111111111"
TEST_DISCOVERY_EMPTY_REVISION = "td0000000000000000000000000000000000000000"

PATH_TEST_AUTH = "tests/test_auth.py"
PATH_BILLING_TEST = "tests/billing_test.py"
PATH_TEST_UNITTEST = "tests/test_payments_unittest.py"
PATH_TEST_ALIAS = "tests/test_alias_unittest.py"
PATH_TEST_MIXED = "tests/test_mixed_frameworks.py"
PATH_TEST_HELPERS = "tests/test_helpers_only.py"
PATH_TEST_BROKEN = "tests/test_broken_syntax.py"
PATH_TEST_MISSING = "tests/test_missing.py"
PATH_TEST_TRUNCATED = "tests/test_truncated.py"
PATH_TEST_BINARY = "tests/test_binary.py"
PATH_TEST_UNSUPPORTED = "tests/test_unsupported.py"
PATH_NOT_A_TEST = "tests/helpers.py"
PATH_PROD = "services/auth.py"

_PYTEST_AUTH = '''\
"""pytest-style tests."""

def helper_factory():
    return 1

def test_login():
    assert helper_factory() == 1

def test_logout():
    assert True

class TestAuthFlows:
    def setup_method(self):
        self.ready = True

    def test_session(self):
        assert self.ready

    def not_a_test(self):
        return None
'''

_BILLING_TEST = '''\
def test_invoice_total():
    assert 1 + 1 == 2
'''

_UNITTEST_PAYMENTS = '''\
import unittest

class PaymentTests(unittest.TestCase):
    def test_charge(self):
        self.assertEqual(1, 1)

    def helper(self):
        return True
'''

_UNITTEST_ALIAS = '''\
from unittest import TestCase as CoreTestCase

class AliasPaymentTests(CoreTestCase):
    def test_refund(self):
        self.assertTrue(True)
'''

_MIXED = '''\
import unittest

def test_pytest_style():
    assert True

class MixedUnit(unittest.TestCase):
    def test_unit(self):
        self.assertTrue(True)
'''

_HELPERS_ONLY = '''\
def helper_build_user():
    return {"id": 1}

def create_fixture():
    return []
'''

_BROKEN = '''\
def test_broken(
    assert True
'''

_TRUNCATED = '''\
def test_partial(
'''

_PROD = '''\
def login():
    return True
'''


def build_test_discovery_inventory() -> dict[str, _FixtureEntry]:
    return {
        PATH_TEST_AUTH: _available(_PYTEST_AUTH),
        PATH_BILLING_TEST: _available(_BILLING_TEST),
        PATH_TEST_UNITTEST: _available(_UNITTEST_PAYMENTS),
        PATH_TEST_ALIAS: _available(_UNITTEST_ALIAS),
        PATH_TEST_MIXED: _available(_MIXED),
        PATH_TEST_HELPERS: _available(_HELPERS_ONLY),
        PATH_TEST_BROKEN: _available(_BROKEN),
        PATH_TEST_MISSING: _FixtureEntry(
            availability=SnapshotFileAvailability.MISSING,
            content=None,
            message="Missing test candidate",
        ),
        PATH_TEST_TRUNCATED: _FixtureEntry(
            availability=SnapshotFileAvailability.TRUNCATED,
            content=_TRUNCATED,
            content_truncated=True,
            language_hint="python",
            message="Truncated test candidate",
        ),
        PATH_TEST_BINARY: _FixtureEntry(
            availability=SnapshotFileAvailability.BINARY,
            content=None,
            message="Binary masquerading as test path",
        ),
        PATH_TEST_UNSUPPORTED: _FixtureEntry(
            availability=SnapshotFileAvailability.UNSUPPORTED,
            content="not-really-python {{{",
            language_hint="unknown",
            message="Unsupported test candidate",
        ),
        PATH_NOT_A_TEST: _available("def helper():\n    return 1\n"),
        PATH_PROD: _available(_PROD),
    }


def build_empty_test_discovery_inventory() -> dict[str, _FixtureEntry]:
    return {
        PATH_NOT_A_TEST: _available("def helper():\n    return 1\n"),
        PATH_PROD: _available(_PROD),
    }
