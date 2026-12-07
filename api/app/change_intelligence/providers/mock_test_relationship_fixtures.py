"""Deterministic snapshot fixtures for Phase 5.6.3 test↔code relationships.

Source strings are only ever AST-parsed — never imported or executed.
"""

from __future__ import annotations

from app.change_intelligence.providers.mock_repository_snapshot import (
    SnapshotFileAvailability,
    _FixtureEntry,
    _available,
)

TEST_RELATIONSHIP_REPOSITORY_ID = "github:repository:ci-fixture-test-relationships"
TEST_RELATIONSHIP_REVISION = "tr11111111111111111111111111111111111111"
TEST_RELATIONSHIP_INCOMPLETE_REVISION = "tr22222222222222222222222222222222222222"

PATH_REQUIREMENTS = "requirements.txt"
PATH_PACKAGE_INIT = "shopcore/__init__.py"
PATH_SERVICES_INIT = "shopcore/services/__init__.py"
PATH_AUTH = "shopcore/services/auth.py"
PATH_BILLING = "shopcore/services/billing.py"
PATH_DUP_DEFS = "shopcore/services/dup_defs.py"
PATH_UTILS = "shopcore/utils.py"
PATH_LEGACY = "shopcore/services/legacy.py"
PATH_PAYMENTS = "shopcore/services/payments.py"
PATH_TESTS_INIT = "tests/__init__.py"
PATH_TESTS_UNIT_INIT = "tests/unit/__init__.py"
PATH_TEST_HELPERS = "tests/helpers.py"

PATH_TEST_AUTH_CALLS = "tests/unit/test_auth_calls.py"
PATH_TEST_BILLING_UNITTEST = "tests/unit/test_billing_unittest.py"
PATH_TEST_INLINE_RELATIVE = "shopcore/services/test_auth_inline.py"
PATH_TEST_DYNAMIC = "tests/unit/test_dynamic.py"
PATH_TEST_UNRESOLVED = "tests/unit/test_unresolved.py"
PATH_TEST_NO_PRODUCTION = "tests/unit/test_no_production.py"
PATH_TEST_AMBIGUOUS = "tests/unit/test_ambiguous.py"
PATH_TEST_LEGACY = "tests/unit/test_legacy.py"

_REQUIREMENTS = "pytest\nrequests\n"

_AUTH = '''\
def login(user):
    return bool(user)


def logout(user):
    return None


def unused_helper():
    return 0


class AuthService:
    def __init__(self, realm="default"):
        self.realm = realm

    def authenticate(self, user):
        return login(user)

    @staticmethod
    def hash_token(token):
        return token[::-1]
'''

_BILLING = '''\
def compute_total(items):
    return sum(items)


class Invoice:
    def __init__(self, items):
        self.items = items

    def total(self):
        return compute_total(self.items)
'''

_DUP_DEFS = '''\
def compute():
    return 1


def compute():
    return 2
'''

_UTILS = '''\
def slugify(value):
    return value.lower()
'''

_TEST_HELPERS = '''\
def make_user():
    return {"id": 1}
'''

_TEST_AUTH_CALLS = '''\
import json
import pytest
import requests
import shopcore.utils
import shopcore.services.billing as billing
from shopcore.services.auth import login, logout as do_logout, AuthService, unused_helper
from tests.helpers import make_user


def build_service():
    return AuthService("helper")


def test_login_direct():
    assert login(make_user())


def test_logout_alias():
    assert do_logout(make_user()) is None


def test_service_instantiation_and_methods():
    service = AuthService()
    assert service.authenticate(make_user())
    assert AuthService.hash_token("ab") == "ba"


def test_billing_module_attribute_calls():
    invoice = billing.Invoice([1, 2])
    assert invoice.total() == 3
    assert billing.compute_total([1]) == 1


def test_duplicate_calls():
    assert login(1)
    assert login(2)


def test_reference_without_call():
    handler = login
    assert handler is not None


def test_external_only():
    payload = json.dumps({"a": 1})
    with pytest.raises(KeyError):
        {}[payload]


def test_uses_helper():
    service = build_service()
    assert service is not None


def test_nested_scope():
    def inner():
        return do_logout(None)

    assert inner() is None
'''

_TEST_BILLING_UNITTEST = '''\
import unittest

from shopcore.services.billing import Invoice, compute_total


class InvoiceTests(unittest.TestCase):
    def setUp(self):
        self.invoice = Invoice([2, 3])

    def test_total(self):
        self.assertEqual(self.invoice.total(), 5)

    def test_compute_total(self):
        self.assertEqual(compute_total([4]), 4)
'''

_TEST_INLINE_RELATIVE = '''\
from .auth import login
from . import billing


def test_inline_relative():
    assert login("x")
    assert billing.compute_total([1]) == 1
'''

_TEST_DYNAMIC = '''\
import importlib

import shopcore.services.auth as auth


def test_dynamic_import():
    module = importlib.import_module("shopcore.services.auth")
    assert module is not None


def test_getattr_call():
    assert getattr(auth, "login")("u")


def test_unknown_receiver(tmp_path):
    assert tmp_path.exists() is not None
'''

_TEST_UNRESOLVED = '''\
from shopcore.services.auth import missing_function
from shopcore.services.ghost import phantom
import thirdparty_unknown


def test_missing_symbol():
    assert missing_function() is None


def test_missing_module():
    assert phantom() is None
    assert thirdparty_unknown.run() is None
'''

_TEST_NO_PRODUCTION = '''\
def test_arithmetic():
    assert 1 + 1 == 2


def test_lengths():
    assert len("ab") == 2
'''

_TEST_AMBIGUOUS = '''\
import shopcore.services.dup_defs as dup


def test_ambiguous_attribute():
    assert dup.compute() in (1, 2)
'''

_TEST_LEGACY = '''\
from shopcore.services.legacy import old_api
from shopcore.services.payments import charge


def test_legacy():
    assert old_api() is None
    assert charge() is None
'''


def build_test_relationship_inventory() -> dict[str, _FixtureEntry]:
    return {
        PATH_REQUIREMENTS: _available(_REQUIREMENTS, language_hint="text"),
        PATH_PACKAGE_INIT: _available(""),
        PATH_SERVICES_INIT: _available(""),
        PATH_AUTH: _available(_AUTH),
        PATH_BILLING: _available(_BILLING),
        PATH_DUP_DEFS: _available(_DUP_DEFS),
        PATH_UTILS: _available(_UTILS),
        PATH_TESTS_INIT: _available(""),
        PATH_TESTS_UNIT_INIT: _available(""),
        PATH_TEST_HELPERS: _available(_TEST_HELPERS),
        PATH_TEST_AUTH_CALLS: _available(_TEST_AUTH_CALLS),
        PATH_TEST_BILLING_UNITTEST: _available(_TEST_BILLING_UNITTEST),
        PATH_TEST_INLINE_RELATIVE: _available(_TEST_INLINE_RELATIVE),
        PATH_TEST_DYNAMIC: _available(_TEST_DYNAMIC),
        PATH_TEST_UNRESOLVED: _available(_TEST_UNRESOLVED),
        PATH_TEST_NO_PRODUCTION: _available(_TEST_NO_PRODUCTION),
        PATH_TEST_AMBIGUOUS: _available(_TEST_AMBIGUOUS),
    }


def build_incomplete_test_relationship_inventory() -> dict[str, _FixtureEntry]:
    inventory = build_test_relationship_inventory()
    inventory[PATH_LEGACY] = _FixtureEntry(
        availability=SnapshotFileAvailability.TRUNCATED,
        content="def old_api(:\n",
        content_truncated=True,
        language_hint="python",
        message="Truncated production module",
    )
    inventory[PATH_PAYMENTS] = _FixtureEntry(
        availability=SnapshotFileAvailability.MISSING,
        content=None,
        message="Production module missing at this revision",
    )
    inventory[PATH_TEST_LEGACY] = _available(_TEST_LEGACY)
    return inventory
