"""Shopcore checkout POC source records — the single mock source of truth.

Every record here is a *source fact* as Team 1, Team 2, GitHub, CI, or a
historical-reliability feed would report it: organizations, teams, employees,
projects, tasks, explicit PR-to-task links, repository file trees per
revision, pull requests, commits, reviews, CI check runs, JUnit-style test
results, and historical events.

Nothing here states an analysis conclusion. Scope, impact, dependencies,
risk, test recommendations, validation coverage, and readiness are generated
at runtime by Modules 1-12 from these records. Changed files and diffs are
derived from the file trees for each revision, so a diff can never disagree
with the repository snapshot.

``CheckoutSourceRecords`` is mutable on purpose: tests change a task
description or a file at a revision and observe that the generated results
change with it.
"""

from __future__ import annotations

import copy
import difflib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.change_intelligence.analysis.test_discovery import (
    make_test_case_id,
    make_test_file_id,
)
from app.change_intelligence.providers.contracts import (
    ChangeIntelligenceProviders,
    ReferenceResolution,
)
from app.change_intelligence.providers.errors import ProviderError
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckEvidence,
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationCheckStatus,
    ContinuousIntegrationRequirementProvenance,
    ContinuousIntegrationValidationAvailability,
    ContinuousIntegrationValidationResult,
)
from app.change_intelligence.schemas.context import (
    BranchContext,
    ChangedFileContext,
    CommitContext,
    EmployeeContext,
    GitHubActorContext,
    OrganizationContext,
    ProjectContext,
    PullRequestBundle,
    PullRequestContext,
    PullRequestReviewContext,
    RepositoryContext,
    ResolutionStatus,
    SourceSystem,
    TaskActivityContext,
    TaskContext,
    TaskReferenceContext,
    TaskReferenceLocation,
    TeamContext,
)
from app.change_intelligence.schemas.historical_reliability import (
    HistoricalAssociationKind,
    HistoricalEventOutcome,
    HistoricalEventStatus,
    HistoricalEventType,
    HistoricalEvidenceProvenance,
    HistoricalReliabilityAvailability,
    HistoricalReliabilityEvent,
    HistoricalReliabilityResult,
)
from app.change_intelligence.schemas.repository_snapshot import (
    InventoryCompleteness,
    RepositoryFileSnapshot,
    RepositoryPathInventoryRequest,
    RepositoryPathInventoryResult,
    RepositorySnapshotRequest,
    RepositorySnapshotResult,
    SnapshotCoverage,
    SnapshotFileAvailability,
    SnapshotResultStatus,
    SnapshotScopeKind,
)
from app.change_intelligence.schemas.validation_evidence import (
    TestExecutionRecord,
    ValidationExecutionStatus,
    ValidationObservedResult,
    ValidationSourceRecords,
)

# --------------------------------------------------------------------------
# Identities
# --------------------------------------------------------------------------

ORGANIZATION_ID = "team1:org:shopcore"
REPOSITORY_ID = "github:repository:shopcore-checkout"
REPOSITORY_NAME = "shopcore/checkout"
REPOSITORY_URL = "https://github.com/shopcore/checkout"
PROJECT_ID = "team2:project:shopcore-commerce"

CHECKOUT_TEAM_ID = "team1:team:checkout-experience"
PLATFORM_TEAM_ID = "team1:team:commerce-platform"

ASSIGNEE_ID = "team1:employee:mina-kapoor"
EMPLOYEE_B_ID = "team1:employee:arjun-shah"
TASK_CREATOR_ID = "team1:employee:ravi-menon"
PAIRING_EMPLOYEE_ID = "team1:employee:sam-ortiz"
CONTRIBUTOR_EMPLOYEE_ID = "team1:employee:dana-li"

TASK_ID = "team2:task:checkout-inventory-reservation"
TASK_B_ID = "team2:task:marketplace-seller-inventory-reservation"
# Live hybrid demo PR #3 maps here via CI_HYBRID_PR_TASK_MAP (not pull_request_tasks).
CART_MANAGEMENT_TASK_ID = "team2:task:improve-cart-management"
# Live hybrid demo PR #4 maps here via CI_HYBRID_PR_TASK_MAP (not pull_request_tasks).
CART_AVAILABILITY_TASK_ID = "team2:task:improve-cart-management-and-product-availability"
# Live hybrid Library Management demo PR #1 and PR #2 both map here via
# CI_HYBRID_PR_TASK_MAP (not pull_request_tasks). Independent of Shopcore
# checkout / cart scenarios. Live GitHub remains the source of PR metadata.
LIBRARY_PROJECT_ID = "team2:project:library-management"
LIBRARY_TASK_ID = "team2:task:enforce-member-borrowing-limits"
LIBRARY_REPOSITORY_ID = "github:repository:nishty-00/library-manament-demo"

# Nexora Demo Technologies — shared mock identity for live hybrid demos.
# Department/role are configuration labels (not inferred from GitHub actors).
NEXORA_DEMO_ORGANIZATION_ID = "team1:org:nexora-demo-technologies"
NEXORA_DEMO_DEPARTMENT = "Engineering"
NEXORA_DEMO_BACKEND_TEAM_ID = "team1:team:backend-engineering"
SRUSHTI_EMPLOYEE_ID = "team1:employee:emp-srushti-001"
SRUSHTI_ROLE = "Python Backend Engineer"
SRUSHTI_GITHUB_LOGIN = "Nishty-00"
# Explicit GitHub-login → Team 1 employee links. Never inferred from PR metadata.
GITHUB_EMPLOYEE_IDENTITY_LINKS: dict[str, str] = {
    SRUSHTI_GITHUB_LOGIN: SRUSHTI_EMPLOYEE_ID,
}

PULL_REQUEST_NUMBER = 88
UNMAPPED_PULL_REQUEST_NUMBER = 89
FAILED_CHECK_PULL_REQUEST_NUMBER = 90
EMPLOYEE_B_PULL_REQUEST_NUMBER = 91
CATALOG_PULL_REQUEST_NUMBERS = (
    PULL_REQUEST_NUMBER,
    UNMAPPED_PULL_REQUEST_NUMBER,
    FAILED_CHECK_PULL_REQUEST_NUMBER,
    EMPLOYEE_B_PULL_REQUEST_NUMBER,
)
PULL_REQUEST_ID = "github:pull_request:shopcore-checkout:88"


def pull_request_id_for(number: int) -> str:
    return f"github:pull_request:shopcore-checkout:{number}"


# Comparison base (merge base) used by impact, risk, tests, readiness, and the
# report. This is not the base branch tip.
BASE_REVISION = "1" * 40
HEAD_REVISION = "2" * 40
ALT_HEAD_REVISION = "3" * 40
BASE_BRANCH_TIP = "4" * 40
OLDER_HEAD_REVISION = "5" * 40
UNMAPPED_HEAD_REVISION = "6" * 40
FAILED_CHECK_HEAD_REVISION = "7" * 40
EMPLOYEE_B_HEAD_REVISION = "8" * 40
OTHER_REPOSITORY_ID = "github:repository:shopcore-other"
OTHER_PULL_REQUEST_NUMBER = 99
OTHER_PULL_REQUEST_ID = "github:pull_request:shopcore-other:99"

PR_CREATOR_LOGIN = "minakapoor"
COMMIT_AUTHOR_LOGIN = "sam-ortiz"
CONTRIBUTOR_LOGIN = "dana-li"
EMPLOYEE_B_LOGIN = "arjunshah"
REVIEWER_LOGIN = "ravi-menon"

BASE_BRANCH = "main"
HEAD_BRANCH = "feature/checkout-inventory-reservation"

SOURCE_TIME = datetime(2026, 3, 2, 9, 0, tzinfo=UTC)

CHECKOUT_PATH = "shopcore/checkout.py"
INVENTORY_PATH = "shopcore/inventory.py"
ORDERS_PATH = "shopcore/orders.py"
GATEWAY_PATH = "shopcore/payments/gateway.py"
PROFILE_PATH = "shopcore/customers/profile.py"
TEST_PATH = "tests/test_checkout.py"
GATEWAY_TEST_PATH = "tests/test_gateway.py"
INIT_PATH = "shopcore/__init__.py"
MISSING_IMPORT = "shopcore.reservation_events"

REQUIRED_CHECK = "checkout-tests"
WORKFLOW_NAME = "CI"

# --------------------------------------------------------------------------
# Repository file trees
# --------------------------------------------------------------------------

_INIT = ""
_TEST = """\
from shopcore.checkout import checkout


def test_checkout_reserves_inventory():
    assert checkout("order-1") is not None
"""
_GATEWAY_TEST = """\
from shopcore.payments import gateway


def test_charge_card_retries_timeouts(monkeypatch):
    calls = []

    def flaky_post(path, payload):
        calls.append(path)
        if len(calls) < 2:
            raise gateway.GatewayTimeout(path)
        return {"id": "ch_123"}

    monkeypatch.setattr(gateway, "_post", flaky_post)
    monkeypatch.setattr(gateway.time, "sleep", lambda seconds: None)
    assert gateway.charge_card("tok_visa", 1299, "key-1") == "ch_123"
"""

_CHECKOUT_BASE = """\
def checkout(order_id):
    return {"order_id": order_id, "status": "pending_payment"}
"""
_INVENTORY_BASE = """\
STOCK_LEVELS = {"sku-espresso": 12, "sku-grinder": 3}


def available(sku):
    return STOCK_LEVELS.get(sku, 0)
"""
_GATEWAY_BASE = """\
import json
from urllib import request as http

API_BASE = "https://payments.example.com"


class GatewayTimeout(Exception):
    pass


def _post(path, payload):
    body = json.dumps(payload).encode()
    with http.urlopen(f"{API_BASE}{path}", data=body, timeout=5) as response:
        return json.loads(response.read())


def charge_card(token, amount_cents):
    response = _post("/v1/charges", {"token": token, "amount": amount_cents})
    return response["id"]
"""
_PROFILE_BASE = """\
class CustomerProfile:
    def __init__(self, customer_id, email, phone):
        self.customer_id = customer_id
        self.email = email
        self.phone = phone


def update_phone(profile, phone):
    profile.phone = phone
    return profile
"""

# PR 88 — Mina: reserve stock for each order line during checkout.
_ORDERS_88 = """\
class OrderLine:
    def __init__(self, sku, quantity):
        self.sku = sku
        self.quantity = quantity


class Order:
    def __init__(self, order_id, lines):
        self.order_id = order_id
        self.lines = lines
"""
_INVENTORY_88 = """\
from shopcore.orders import Order

STOCK_LEVELS = {"sku-espresso": 12, "sku-grinder": 3}


class ReservationError(Exception):
    pass


def available(sku):
    return STOCK_LEVELS.get(sku, 0)


def reserve(order_id, lines):
    for line in lines:
        if available(line.sku) < line.quantity:
            raise ReservationError(f"insufficient stock for {line.sku}")
    for line in lines:
        STOCK_LEVELS[line.sku] -= line.quantity
    return Order(order_id, lines)
"""
_CHECKOUT_88 = """\
from shopcore.inventory import reserve
from shopcore.orders import OrderLine


def checkout(order_id, lines=None):
    items = lines or [OrderLine("sku-espresso", 1)]
    order = reserve(order_id, items)
    return {"order_id": order.order_id, "status": "reserved"}
"""
# Later push on PR 88 (revision comparison scenario).
_CHECKOUT_88_ALT = """\
from shopcore.inventory import reserve
from shopcore.orders import OrderLine


def checkout(order_id, lines=None):
    if not order_id:
        return None
    items = lines or [OrderLine("sku-espresso", 1)]
    order = reserve(order_id, items)
    return {"order_id": order.order_id, "status": "reserved"}
"""

# PR 89 — no task reference: structured logging in checkout.
_CHECKOUT_89 = """\
import logging

logger = logging.getLogger(__name__)


def checkout(order_id):
    logger.info("checkout started", extra={"order_id": order_id})
    return {"order_id": order_id, "status": "pending_payment"}
"""

# PR 90 — Mina follow-up: publishes an event from a module that does not exist.
_INVENTORY_90 = """\
from shopcore.reservation_events import publish

STOCK_LEVELS = {"sku-espresso": 12, "sku-grinder": 3}


def available(sku):
    return STOCK_LEVELS.get(sku, 0)


def reserve_line(order_id, sku, quantity):
    if available(sku) < quantity:
        raise ValueError(f"insufficient stock for {sku}")
    STOCK_LEVELS[sku] -= quantity
    publish("inventory.reserved", {"order_id": order_id, "sku": sku, "quantity": quantity})
    return quantity
"""
_CHECKOUT_90 = """\
from shopcore.inventory import reserve_line


def checkout(order_id):
    reserve_line(order_id, "sku-espresso", 1)
    return {"order_id": order_id, "status": "reserved"}
"""

# PR 91 — Arjun: payment gateway retries and customer phone normalization.
_GATEWAY_91 = """\
import json
import time
from urllib import request as http

API_BASE = "https://payments.example.com"
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 0.5


class GatewayTimeout(Exception):
    pass


def _post(path, payload):
    body = json.dumps(payload).encode()
    with http.urlopen(f"{API_BASE}{path}", data=body, timeout=5) as response:
        return json.loads(response.read())


def charge_card(token, amount_cents, idempotency_key):
    payload = {"token": token, "amount": amount_cents, "idempotency_key": idempotency_key}
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = _post("/v1/charges", payload)
            return response["id"]
        except GatewayTimeout:
            if attempt == MAX_ATTEMPTS:
                raise
            time.sleep(BACKOFF_SECONDS * attempt)
"""
_PROFILE_91 = """\
import re

PHONE_PATTERN = re.compile(r"^\\+[1-9]\\d{7,14}$")


class InvalidPhoneNumber(ValueError):
    pass


class CustomerProfile:
    def __init__(self, customer_id, email, phone):
        self.customer_id = customer_id
        self.email = email
        self.phone = phone


def normalize_phone(phone):
    digits = re.sub(r"[\\s().-]", "", phone)
    if not digits.startswith("+"):
        digits = f"+1{digits}"
    if not PHONE_PATTERN.match(digits):
        raise InvalidPhoneNumber(phone)
    return digits


def update_phone(profile, phone):
    profile.phone = normalize_phone(phone)
    return profile
"""

_BASE_TREE: dict[str, str] = {
    INIT_PATH: _INIT,
    "shopcore/payments/__init__.py": _INIT,
    "shopcore/customers/__init__.py": _INIT,
    CHECKOUT_PATH: _CHECKOUT_BASE,
    INVENTORY_PATH: _INVENTORY_BASE,
    GATEWAY_PATH: _GATEWAY_BASE,
    PROFILE_PATH: _PROFILE_BASE,
    TEST_PATH: _TEST,
}


def _tree(**changes: str) -> dict[str, str]:
    return {**_BASE_TREE, **changes}


# --------------------------------------------------------------------------
# Source record containers
# --------------------------------------------------------------------------


@dataclass
class CheckRunRecord:
    """One GitHub Actions check run for a PR head."""

    name: str
    status: ContinuousIntegrationCheckStatus
    requirement: ContinuousIntegrationCheckRequirement
    job_id: int
    started_at: datetime
    duration: timedelta
    summary: str


@dataclass
class TestResultRecord:
    """One JUnit ``<testcase>`` result reported by a check run."""

    path: str
    qualname: str
    result: ValidationObservedResult
    message: str


@dataclass
class CIRunRecord:
    """One workflow run on a PR head: check runs plus the JUnit report."""

    run_id: int
    checks: list[CheckRunRecord]
    test_results: list[TestResultRecord]
    test_report_check: str = REQUIRED_CHECK


@dataclass
class PullRequestRecord:
    """GitHub pull request facts. ``head_revision`` names a tree in ``revisions``."""

    number: int
    title: str
    body: str
    head_branch: str
    head_revision: str
    creator_login: str
    commit_message: str
    commit_author_login: str
    contributor_logins: list[str]
    created_at: datetime
    task_reference: str | None = None
    reviews: list[PullRequestReviewContext] = field(default_factory=list)


@dataclass
class CheckoutSourceRecords:
    """Team 1 + Team 2 + GitHub + CI + history records for one organization."""

    organization: OrganizationContext
    teams: list[TeamContext]
    employees: dict[str, EmployeeContext]
    projects: dict[str, ProjectContext]
    tasks: dict[str, TaskContext]
    task_activity: dict[str, list[TaskActivityContext]]
    # Explicit Team 2 PR -> task associations. Absent = no mapping supplied.
    pull_request_tasks: dict[int, str]
    repository: RepositoryContext
    base_revision: str
    base_branch_tip: str
    revisions: dict[str, dict[str, str]]
    pull_requests: dict[int, PullRequestRecord]
    # Keyed by PR number; each run belongs to the PR's current head revision.
    ci_runs: dict[int, CIRunRecord]
    required_check_names: list[str]
    history: list[HistoricalReliabilityEvent] | None
    # Additional Team 1 organizations (e.g. Nexora Demo Technologies).
    additional_organizations: list[OrganizationContext] = field(default_factory=list)
    # Explicit GitHub login → Team 1 employee_id. Configuration-owned only.
    github_employee_identity_links: dict[str, str] = field(default_factory=dict)

    def head_revision(self, number: int) -> str | None:
        record = self.pull_requests.get(number)
        return None if record is None else record.head_revision

    def number_for_revision(self, revision: str) -> int | None:
        for number, record in self.pull_requests.items():
            if record.head_revision == revision:
                return number
        return None

    def clone(self) -> "CheckoutSourceRecords":
        return copy.deepcopy(self)


@dataclass(frozen=True)
class E2ECheckoutOptions:
    """Scenario switches applied on top of the source records."""

    explicit_mapping: bool = True
    include_tests: bool = True
    fail_required_check: bool = False
    ci_available: bool = True
    test_reports_available: bool = True
    historical_available: bool = True
    raise_on_pull_request: bool = False
    active_head: str = HEAD_REVISION


# --------------------------------------------------------------------------
# Record construction
# --------------------------------------------------------------------------


def _employee(employee_id: str, name: str, team_ids: list[str], manager: str | None) -> EmployeeContext:
    handle = employee_id.split(":")[-1]
    return EmployeeContext(
        employee_id=employee_id,
        organization_id=ORGANIZATION_ID,
        display_name=name,
        email=f"{handle.replace('-', '.')}@shopcore.example",
        manager_employee_id=manager,
        active=True,
        created_at=SOURCE_TIME - timedelta(days=400),
        team_ids=team_ids,
    )


def _review(number: int, login: str, state: str, commit_sha: str, at: datetime, body: str) -> PullRequestReviewContext:
    return PullRequestReviewContext(
        review_id=f"github:review:shopcore-checkout:{number}:{login}",
        repository_id=REPOSITORY_ID,
        pull_request_number=number,
        reviewer=GitHubActorContext(login=login, source_id=f"github:user:{login}"),
        state=state,
        commit_sha=commit_sha,
        submitted_at=at,
        body=body,
    )


def _check_run(
    name: str,
    status: ContinuousIntegrationCheckStatus,
    job_id: int,
    started_at: datetime,
    minutes: int,
    summary: str,
) -> CheckRunRecord:
    requirement = (
        ContinuousIntegrationCheckRequirement.REQUIRED
        if name == REQUIRED_CHECK
        else ContinuousIntegrationCheckRequirement.OPTIONAL
    )
    return CheckRunRecord(
        name=name,
        status=status,
        requirement=requirement,
        job_id=job_id,
        started_at=started_at,
        duration=timedelta(minutes=minutes, seconds=17),
        summary=summary,
    )


def build_checkout_source_records(
    options: E2ECheckoutOptions | None = None,
) -> CheckoutSourceRecords:
    """Fresh, independent source records with scenario switches applied."""
    selected = options or E2ECheckoutOptions()
    passed = ContinuousIntegrationCheckStatus.PASSED
    failed = ContinuousIntegrationCheckStatus.FAILED
    ok = ValidationObservedResult.PASSED

    teams = [
        TeamContext(
            team_id=CHECKOUT_TEAM_ID,
            organization_id=ORGANIZATION_ID,
            name="Checkout Experience",
            lead_employee_id=TASK_CREATOR_ID,
        ),
        TeamContext(
            team_id=PLATFORM_TEAM_ID,
            organization_id=ORGANIZATION_ID,
            name="Commerce Platform",
            lead_employee_id=TASK_CREATOR_ID,
        ),
        TeamContext(
            team_id=NEXORA_DEMO_BACKEND_TEAM_ID,
            organization_id=ORGANIZATION_ID,
            name="Backend Engineering",
            lead_employee_id=TASK_CREATOR_ID,
        ),
    ]
    employees = {
        item.employee_id: item
        for item in (
            _employee(ASSIGNEE_ID, "Mina Kapoor", [CHECKOUT_TEAM_ID], TASK_CREATOR_ID),
            _employee(EMPLOYEE_B_ID, "Arjun Shah", [CHECKOUT_TEAM_ID], TASK_CREATOR_ID),
            _employee(PAIRING_EMPLOYEE_ID, "Sam Ortiz", [CHECKOUT_TEAM_ID], TASK_CREATOR_ID),
            _employee(CONTRIBUTOR_EMPLOYEE_ID, "Dana Li", [PLATFORM_TEAM_ID], TASK_CREATOR_ID),
            _employee(TASK_CREATOR_ID, "Ravi Menon", [PLATFORM_TEAM_ID], None),
            EmployeeContext(
                employee_id=SRUSHTI_EMPLOYEE_ID,
                # Same org as Shopcore Commerce so task assignee resolution succeeds;
                # Nexora Demo Technologies remains listed as an additional organization.
                organization_id=ORGANIZATION_ID,
                display_name="Srushti",
                email="srushti@nexora-demo.example",
                manager_employee_id=TASK_CREATOR_ID,
                active=True,
                created_at=SOURCE_TIME - timedelta(days=120),
                team_ids=[NEXORA_DEMO_BACKEND_TEAM_ID],
            ),
        )
    }
    project = ProjectContext(
        project_id=PROJECT_ID,
        organization_id=ORGANIZATION_ID,
        name="Shopcore Commerce",
        status="active",
        updated_at=SOURCE_TIME,
    )
    library_project = ProjectContext(
        project_id=LIBRARY_PROJECT_ID,
        organization_id=ORGANIZATION_ID,
        name="Library Management",
        status="active",
        updated_at=SOURCE_TIME,
    )
    tasks = {
        TASK_ID: TaskContext(
            task_id=TASK_ID,
            project_id=PROJECT_ID,
            repository_ids=[REPOSITORY_ID],
            title="Implement inventory reservation during checkout",
            description=(
                "Checkout must reserve inventory for every order line before the order "
                "is confirmed, and reject the checkout when stock is insufficient."
            ),
            acceptance_criteria=[
                "Checkout calls inventory reservation for each order line.",
                "Reservation fails with a clear error when stock is insufficient.",
                "A successful reservation decrements available stock.",
            ],
            status="in_progress",
            assignee_employee_id=ASSIGNEE_ID,
            created_by_employee_id=TASK_CREATOR_ID,
            updated_at=SOURCE_TIME,
        ),
        TASK_B_ID: TaskContext(
            task_id=TASK_B_ID,
            project_id=PROJECT_ID,
            repository_ids=[REPOSITORY_ID],
            title="Implement inventory reservation during checkout for marketplace sellers",
            description=(
                "Checkout must reserve marketplace seller inventory and expire "
                "unconfirmed reservations after fifteen minutes."
            ),
            acceptance_criteria=[
                "Checkout reserves seller inventory quantities.",
                "Unconfirmed reservations expire after fifteen minutes.",
            ],
            status="in_progress",
            assignee_employee_id=EMPLOYEE_B_ID,
            created_by_employee_id=TASK_CREATOR_ID,
            updated_at=SOURCE_TIME,
        ),
        CART_MANAGEMENT_TASK_ID: TaskContext(
            task_id=CART_MANAGEMENT_TASK_ID,
            project_id=PROJECT_ID,
            repository_ids=[REPOSITORY_ID],
            title="Improve cart management experience",
            description=(
                "Improve the existing shopping cart experience so customers can add "
                "products, update quantities, remove products, see correctly "
                "calculated cart totals, keep cart contents consistent across "
                "operations, and receive safe handling when product or quantity "
                "inputs are invalid."
            ),
            acceptance_criteria=[
                "Customers can add active products to their cart.",
                "Customers can update product quantities.",
                "Customers can remove products from their cart.",
                "Cart totals are recalculated correctly after modifications.",
                "Invalid product or quantity inputs are handled safely.",
                "Cart contents remain consistent when multiple operations occur.",
                "Relevant unit and integration tests cover cart operations.",
            ],
            status="in_progress",
            assignee_employee_id=SRUSHTI_EMPLOYEE_ID,
            created_by_employee_id=TASK_CREATOR_ID,
            updated_at=SOURCE_TIME,
        ),
        CART_AVAILABILITY_TASK_ID: TaskContext(
            task_id=CART_AVAILABILITY_TASK_ID,
            project_id=PROJECT_ID,
            repository_ids=[REPOSITORY_ID],
            title="Improve Cart Management and Product Availability",
            description=(
                "Improve the existing shopping cart experience by introducing product "
                "availability awareness. Customers should be able to identify when "
                "products in their cart are no longer active or available for purchase. "
                "The cart should communicate availability changes clearly while "
                "preserving existing cart operations. The implementation should "
                "integrate with the existing product catalogue, inventory, and cart "
                "services."
            ),
            acceptance_criteria=[
                "Customers can view the availability status of each product in their cart.",
                "Products that become inactive or unavailable are clearly identified.",
                "Customers receive an indication when a cart item is no longer available for purchase.",
                "Cart totals are recalculated correctly when product availability changes.",
                "Quantity updates are validated against current available inventory.",
                "Cart data remains consistent when product availability changes during a shopping session.",
                "Unit and integration tests cover product availability detection and cart availability behaviour.",
            ],
            status="in_progress",
            assignee_employee_id=SRUSHTI_EMPLOYEE_ID,
            created_by_employee_id=TASK_CREATOR_ID,
            updated_at=SOURCE_TIME,
        ),
        LIBRARY_TASK_ID: TaskContext(
            task_id=LIBRARY_TASK_ID,
            project_id=LIBRARY_PROJECT_ID,
            repository_ids=[LIBRARY_REPOSITORY_ID],
            title="Enforce Member Borrowing Limits",
            description=(
                "Implement borrowing limits so that members cannot borrow more than "
                "three books simultaneously."
            ),
            acceptance_criteria=[
                "A member can borrow a maximum of 3 active books.",
                "Borrowing a fourth book must be rejected.",
                "Returning a book should restore borrowing capacity.",
                "Inactive members must not borrow books.",
            ],
            status="in_progress",
            assignee_employee_id=SRUSHTI_EMPLOYEE_ID,
            created_by_employee_id=TASK_CREATOR_ID,
            updated_at=SOURCE_TIME,
        ),
    }
    task_activity = {
        TASK_ID: [
            TaskActivityContext(
                activity_id="team2:activity:checkout-reservation-assigned",
                task_id=TASK_ID,
                activity_type="assignment",
                occurred_at=SOURCE_TIME - timedelta(days=6),
                actor_employee_id=TASK_CREATOR_ID,
                new_assignee_employee_id=ASSIGNEE_ID,
                summary="Assigned the checkout inventory reservation task.",
            )
        ],
        TASK_B_ID: [
            TaskActivityContext(
                activity_id="team2:activity:seller-reservation-assigned",
                task_id=TASK_B_ID,
                activity_type="assignment",
                occurred_at=SOURCE_TIME - timedelta(days=5),
                actor_employee_id=TASK_CREATOR_ID,
                new_assignee_employee_id=EMPLOYEE_B_ID,
                summary="Assigned the marketplace seller reservation task.",
            )
        ],
        CART_MANAGEMENT_TASK_ID: [
            TaskActivityContext(
                activity_id="team2:activity:cart-management-assigned",
                task_id=CART_MANAGEMENT_TASK_ID,
                activity_type="assignment",
                occurred_at=SOURCE_TIME - timedelta(days=4),
                actor_employee_id=TASK_CREATOR_ID,
                new_assignee_employee_id=SRUSHTI_EMPLOYEE_ID,
                summary="Assigned the cart management improvement task.",
            )
        ],
        CART_AVAILABILITY_TASK_ID: [
            TaskActivityContext(
                activity_id="team2:activity:cart-availability-assigned",
                task_id=CART_AVAILABILITY_TASK_ID,
                activity_type="assignment",
                occurred_at=SOURCE_TIME - timedelta(days=3),
                actor_employee_id=TASK_CREATOR_ID,
                new_assignee_employee_id=SRUSHTI_EMPLOYEE_ID,
                summary="Assigned the cart product availability improvement task.",
            )
        ],
        LIBRARY_TASK_ID: [
            TaskActivityContext(
                activity_id="team2:activity:library-borrowing-limits-assigned",
                task_id=LIBRARY_TASK_ID,
                activity_type="assignment",
                occurred_at=SOURCE_TIME - timedelta(days=2),
                actor_employee_id=TASK_CREATOR_ID,
                new_assignee_employee_id=SRUSHTI_EMPLOYEE_ID,
                summary="Assigned the member borrowing limits enforcement task.",
            )
        ],
    }

    revisions = {
        BASE_REVISION: _tree(),
        HEAD_REVISION: _tree(
            **{CHECKOUT_PATH: _CHECKOUT_88, INVENTORY_PATH: _INVENTORY_88, ORDERS_PATH: _ORDERS_88}
        ),
        ALT_HEAD_REVISION: _tree(
            **{CHECKOUT_PATH: _CHECKOUT_88_ALT, INVENTORY_PATH: _INVENTORY_88, ORDERS_PATH: _ORDERS_88}
        ),
        UNMAPPED_HEAD_REVISION: _tree(**{CHECKOUT_PATH: _CHECKOUT_89}),
        FAILED_CHECK_HEAD_REVISION: _tree(
            **{CHECKOUT_PATH: _CHECKOUT_90, INVENTORY_PATH: _INVENTORY_90}
        ),
        EMPLOYEE_B_HEAD_REVISION: _tree(
            **{GATEWAY_PATH: _GATEWAY_91, PROFILE_PATH: _PROFILE_91, GATEWAY_TEST_PATH: _GATEWAY_TEST}
        ),
    }
    if not selected.include_tests:
        revisions = {
            revision: {path: content for path, content in tree.items() if not path.startswith("tests/")}
            for revision, tree in revisions.items()
        }

    t88 = SOURCE_TIME
    t89 = SOURCE_TIME + timedelta(hours=3)
    t90 = SOURCE_TIME + timedelta(days=1)
    t91 = SOURCE_TIME + timedelta(days=1, hours=4)
    pull_requests = {
        PULL_REQUEST_NUMBER: PullRequestRecord(
            number=PULL_REQUEST_NUMBER,
            title="Reserve inventory for each order line during checkout",
            body=(
                "Adds Order/OrderLine models and reserves stock per line from checkout. "
                "Raises ReservationError when stock is insufficient.\n\nTask: "
                f"{TASK_ID}"
            ),
            head_branch=HEAD_BRANCH,
            head_revision=selected.active_head,
            creator_login=PR_CREATOR_LOGIN,
            commit_message="Reserve stock per order line during checkout",
            commit_author_login=COMMIT_AUTHOR_LOGIN,
            contributor_logins=[CONTRIBUTOR_LOGIN],
            created_at=t88,
            task_reference=TASK_ID,
            reviews=[
                _review(
                    PULL_REQUEST_NUMBER,
                    REVIEWER_LOGIN,
                    "APPROVED",
                    selected.active_head,
                    t88 + timedelta(hours=5),
                    "Reservation flow looks right.",
                )
            ],
        ),
        UNMAPPED_PULL_REQUEST_NUMBER: PullRequestRecord(
            number=UNMAPPED_PULL_REQUEST_NUMBER,
            title="Add structured logging to checkout",
            body="Logs the order id when checkout starts.",
            head_branch="chore/checkout-logging",
            head_revision=UNMAPPED_HEAD_REVISION,
            creator_login=COMMIT_AUTHOR_LOGIN,
            commit_message="Log checkout start",
            commit_author_login=COMMIT_AUTHOR_LOGIN,
            contributor_logins=[],
            created_at=t89,
            task_reference=None,
            reviews=[
                _review(
                    UNMAPPED_PULL_REQUEST_NUMBER,
                    CONTRIBUTOR_LOGIN,
                    "COMMENTED",
                    UNMAPPED_HEAD_REVISION,
                    t89 + timedelta(hours=1),
                    "Which ticket is this for?",
                )
            ],
        ),
        FAILED_CHECK_PULL_REQUEST_NUMBER: PullRequestRecord(
            number=FAILED_CHECK_PULL_REQUEST_NUMBER,
            title="Publish inventory reserved events from checkout",
            body=f"Reserves a single line and publishes an inventory event.\n\nTask: {TASK_ID}",
            head_branch="feature/checkout-reservation-events",
            head_revision=FAILED_CHECK_HEAD_REVISION,
            creator_login=PR_CREATOR_LOGIN,
            commit_message="Publish inventory.reserved event",
            commit_author_login=PR_CREATOR_LOGIN,
            contributor_logins=[],
            created_at=t90,
            task_reference=TASK_ID,
            reviews=[
                _review(
                    FAILED_CHECK_PULL_REQUEST_NUMBER,
                    REVIEWER_LOGIN,
                    "CHANGES_REQUESTED",
                    FAILED_CHECK_HEAD_REVISION,
                    t90 + timedelta(hours=2),
                    "checkout-tests is red.",
                )
            ],
        ),
        EMPLOYEE_B_PULL_REQUEST_NUMBER: PullRequestRecord(
            number=EMPLOYEE_B_PULL_REQUEST_NUMBER,
            title="Retry payment gateway timeouts and normalize customer phone numbers",
            body=f"Adds charge retries with backoff and E.164 phone normalization.\n\nTask: {TASK_B_ID}",
            head_branch="feature/payment-retry-phone-normalization",
            head_revision=EMPLOYEE_B_HEAD_REVISION,
            creator_login=EMPLOYEE_B_LOGIN,
            commit_message="Retry gateway timeouts; normalize phone numbers",
            commit_author_login=EMPLOYEE_B_LOGIN,
            contributor_logins=[],
            created_at=t91,
            task_reference=TASK_B_ID,
            reviews=[],
        ),
    }
    pull_request_tasks = {
        number: record.task_reference
        for number, record in pull_requests.items()
        if record.task_reference is not None
    }
    if not selected.explicit_mapping:
        pull_request_tasks = {}
        for record in pull_requests.values():
            record.task_reference = None

    checkout_failed = selected.fail_required_check
    ci_runs = {
        PULL_REQUEST_NUMBER: CIRunRecord(
            run_id=7_310_042_881,
            checks=[
                _check_run(
                    REQUIRED_CHECK,
                    failed if checkout_failed else passed,
                    20_481_100_201,
                    t88 + timedelta(minutes=4),
                    3,
                    "1 failed" if checkout_failed else "1 passed",
                ),
                _check_run("lint", passed, 20_481_100_202, t88 + timedelta(minutes=4), 1, "ruff: no issues"),
            ],
            test_results=[
                TestResultRecord(
                    TEST_PATH,
                    "test_checkout_reserves_inventory",
                    ValidationObservedResult.FAILED if checkout_failed else ok,
                    "AssertionError" if checkout_failed else "passed in 0.04s",
                )
            ],
        ),
        UNMAPPED_PULL_REQUEST_NUMBER: CIRunRecord(
            run_id=7_310_118_330,
            checks=[
                _check_run(REQUIRED_CHECK, passed, 20_481_355_410, t89 + timedelta(minutes=3), 2, "1 passed"),
                _check_run("lint", passed, 20_481_355_411, t89 + timedelta(minutes=3), 1, "ruff: no issues"),
            ],
            test_results=[
                TestResultRecord(TEST_PATH, "test_checkout_reserves_inventory", ok, "passed in 0.03s")
            ],
        ),
        FAILED_CHECK_PULL_REQUEST_NUMBER: CIRunRecord(
            run_id=7_311_904_552,
            checks=[
                _check_run(
                    REQUIRED_CHECK,
                    failed,
                    20_484_002_918,
                    t90 + timedelta(minutes=5),
                    2,
                    f"ModuleNotFoundError: No module named '{MISSING_IMPORT}'",
                ),
                _check_run("lint", passed, 20_484_002_919, t90 + timedelta(minutes=5), 1, "ruff: no issues"),
            ],
            test_results=[
                TestResultRecord(
                    TEST_PATH,
                    "test_checkout_reserves_inventory",
                    ValidationObservedResult.FAILED,
                    f"ModuleNotFoundError: No module named '{MISSING_IMPORT}'",
                )
            ],
        ),
        EMPLOYEE_B_PULL_REQUEST_NUMBER: CIRunRecord(
            run_id=7_312_377_016,
            checks=[
                _check_run(REQUIRED_CHECK, passed, 20_485_771_640, t91 + timedelta(minutes=6), 3, "2 passed"),
                _check_run("lint", passed, 20_485_771_641, t91 + timedelta(minutes=6), 1, "ruff: no issues"),
            ],
            test_results=[
                TestResultRecord(TEST_PATH, "test_checkout_reserves_inventory", ok, "passed in 0.03s"),
                TestResultRecord(GATEWAY_TEST_PATH, "test_charge_card_retries_timeouts", ok, "passed in 0.02s"),
            ],
        ),
    }
    if not selected.ci_available:
        ci_runs = {}
    elif not selected.test_reports_available:
        for run in ci_runs.values():
            run.test_results = []
    if not selected.include_tests:
        for run in ci_runs.values():
            run.test_results = []

    history = [
        HistoricalReliabilityEvent(
            event_id="history:shopcore-checkout:ci-run-6981200417",
            event_type=HistoricalEventType.HISTORICAL_CI_FAILURE,
            status=HistoricalEventStatus.RESOLVED,
            outcome=HistoricalEventOutcome.RECOVERED,
            repository_id=REPOSITORY_ID,
            component_identifiers=[CHECKOUT_PATH],
            association_kind=HistoricalAssociationKind.EXACT_PATH,
            pull_request_number=61,
            occurred_at=SOURCE_TIME - timedelta(days=41),
            source_id="github:actions:run:6981200417",
            url=f"{REPOSITORY_URL}/actions/runs/6981200417",
            provenance=HistoricalEvidenceProvenance.EXPLICIT_RECORD,
            explanation="checkout-tests failed on PR 61 for shopcore/checkout.py and was fixed in a follow-up commit.",
        ),
        HistoricalReliabilityEvent(
            event_id="history:shopcore-checkout:incident-INC-2207",
            event_type=HistoricalEventType.PRODUCTION_INCIDENT,
            status=HistoricalEventStatus.MITIGATED,
            outcome=HistoricalEventOutcome.INCIDENT,
            repository_id=REPOSITORY_ID,
            component_identifiers=[INVENTORY_PATH],
            association_kind=HistoricalAssociationKind.EXACT_PATH,
            deployment_id="deploy:checkout:2026-01-18.2",
            occurred_at=SOURCE_TIME - timedelta(days=43),
            source_id="incident:INC-2207",
            provenance=HistoricalEvidenceProvenance.EXPLICIT_RECORD,
            explanation="INC-2207: stock levels in shopcore/inventory.py drifted after a concurrent update.",
        ),
        HistoricalReliabilityEvent(
            event_id="history:shopcore-checkout:rollback-deploy-2026-02-09.1",
            event_type=HistoricalEventType.ROLLBACK,
            status=HistoricalEventStatus.RESOLVED,
            outcome=HistoricalEventOutcome.ROLLBACK,
            repository_id=REPOSITORY_ID,
            component_identifiers=[GATEWAY_PATH],
            association_kind=HistoricalAssociationKind.EXACT_PATH,
            deployment_id="deploy:checkout:2026-02-09.1",
            occurred_at=SOURCE_TIME - timedelta(days=21),
            source_id="deploy:checkout:2026-02-09.1",
            provenance=HistoricalEvidenceProvenance.EXPLICIT_RECORD,
            explanation="A gateway timeout change in shopcore/payments/gateway.py was rolled back.",
        ),
    ]

    return CheckoutSourceRecords(
        organization=OrganizationContext(
            organization_id=ORGANIZATION_ID,
            name="Shopcore",
            domain="shopcore.example",
            created_at=SOURCE_TIME - timedelta(days=900),
        ),
        additional_organizations=[
            OrganizationContext(
                organization_id=NEXORA_DEMO_ORGANIZATION_ID,
                name="Nexora Demo Technologies",
                domain="nexora-demo.example",
                created_at=SOURCE_TIME - timedelta(days=200),
            )
        ],
        teams=teams,
        employees=employees,
        projects={PROJECT_ID: project, LIBRARY_PROJECT_ID: library_project},
        tasks=tasks,
        task_activity=task_activity,
        pull_request_tasks=pull_request_tasks,
        repository=RepositoryContext(
            repository_id=REPOSITORY_ID,
            full_name=REPOSITORY_NAME,
            default_branch=BASE_BRANCH,
            updated_at=SOURCE_TIME,
        ),
        base_revision=BASE_REVISION,
        base_branch_tip=BASE_BRANCH_TIP,
        revisions=revisions,
        pull_requests=pull_requests,
        ci_runs=ci_runs,
        required_check_names=[REQUIRED_CHECK],
        history=history if selected.historical_available else None,
        github_employee_identity_links=dict(GITHUB_EMPLOYEE_IDENTITY_LINKS),
    )


def create_e2e_checkout_providers(
    options: E2ECheckoutOptions | None = None,
    *,
    records: CheckoutSourceRecords | None = None,
) -> ChangeIntelligenceProviders:
    """Providers that read the shared source records (built from ``options`` if absent)."""
    selected = options or E2ECheckoutOptions()
    source = records if records is not None else build_checkout_source_records(selected)
    sources = _CheckoutSources(source, selected)
    return ChangeIntelligenceProviders(
        organization=sources,
        project_task=sources,
        pull_request=sources,
        repository_snapshot=_CheckoutSnapshot(source),
        continuous_integration=_CheckoutChecks(source),
        historical_reliability=_CheckoutHistory(source),
        test_discovery=None,
        validation_evidence=_CheckoutTestReports(source),
    )


# --------------------------------------------------------------------------
# Team 1 / Team 2 / GitHub
# --------------------------------------------------------------------------


class _CheckoutSources:
    def __init__(self, records: CheckoutSourceRecords, options: E2ECheckoutOptions) -> None:
        self._records = records
        self._options = options

    async def list_organizations(self) -> list[OrganizationContext]:
        return [self._records.organization, *self._records.additional_organizations]

    async def get_organization(self, organization_id: str) -> OrganizationContext | None:
        if self._records.organization.organization_id == organization_id:
            return self._records.organization
        for organization in self._records.additional_organizations:
            if organization.organization_id == organization_id:
                return organization
        return None

    async def list_teams(self, organization_id: str | None = None) -> list[TeamContext]:
        return [
            team
            for team in self._records.teams
            if organization_id in {None, team.organization_id}
        ]

    async def list_employees(self, organization_id: str | None = None) -> list[EmployeeContext]:
        return [
            employee
            for employee in self._records.employees.values()
            if organization_id in {None, employee.organization_id}
        ]

    async def get_employee(self, employee_id: str) -> EmployeeContext | None:
        return self._records.employees.get(employee_id)

    def resolve_employee_for_github_login(self, github_login: str) -> str | None:
        """Return the explicitly configured Team 1 employee for a GitHub login."""
        login = (github_login or "").strip()
        if not login:
            return None
        return self._records.github_employee_identity_links.get(login)

    async def list_projects(self, organization_id: str | None = None) -> list[ProjectContext]:
        return [
            project
            for project in self._records.projects.values()
            if organization_id in {None, project.organization_id}
        ]

    async def get_project(self, project_id: str) -> ProjectContext | None:
        return self._records.projects.get(project_id)

    async def list_tasks(self, project_id: str | None = None) -> list[TaskContext]:
        return [
            task
            for task in self._records.tasks.values()
            if project_id in {None, task.project_id}
        ]

    async def get_task(self, task_id: str) -> TaskContext | None:
        return self._records.tasks.get(task_id)

    async def list_task_activity(self, task_id: str) -> list[TaskActivityContext]:
        return list(self._records.task_activity.get(task_id, []))

    async def resolve_task_for_pull_request(
        self, repository_id: str, pull_request_number: int
    ) -> ReferenceResolution[TaskContext]:
        task_id = (
            self._records.pull_request_tasks.get(pull_request_number)
            if repository_id == self._records.repository.repository_id
            else None
        )
        task = self._records.tasks.get(task_id) if task_id else None
        if task is None:
            return ReferenceResolution(
                status=ResolutionStatus.MISSING,
                message="no task linked",
            )
        return ReferenceResolution(
            status=ResolutionStatus.RESOLVED,
            source_id=task.task_id,
            value=task,
            message="Team 2 supplied an explicit pull-request association.",
        )

    async def list_repositories(self) -> list[RepositoryContext]:
        return [self._records.repository]

    async def list_pull_requests(self, repository_id: str | None = None) -> list[PullRequestContext]:
        if repository_id not in {None, self._records.repository.repository_id}:
            return []
        return [
            _bundle(self._records, number).pull_request
            for number in sorted(self._records.pull_requests)
        ]

    async def get_pull_request_bundle(
        self, repository_id: str, pull_request_number: int
    ) -> PullRequestBundle | None:
        if self._options.raise_on_pull_request:
            raise ProviderError(
                SourceSystem.GITHUB,
                "Checkout fixture provider failed before returning the pull request.",
            )
        if (
            repository_id != self._records.repository.repository_id
            or pull_request_number not in self._records.pull_requests
        ):
            return None
        return _bundle(self._records, pull_request_number)


def _patch(before: str | None, after: str | None) -> tuple[str, int, int]:
    """GitHub-style patch (hunks only) computed from the two file versions."""
    lines = list(
        difflib.unified_diff(
            (before or "").splitlines(),
            (after or "").splitlines(),
            lineterm="",
            n=3,
        )
    )[2:]
    additions = sum(1 for line in lines if line.startswith("+"))
    deletions = sum(1 for line in lines if line.startswith("-"))
    return "\n".join(lines) + "\n", additions, deletions


def _changed_files(records: CheckoutSourceRecords, head_revision: str) -> list[ChangedFileContext]:
    base = records.revisions.get(records.base_revision, {})
    head = records.revisions.get(head_revision, {})
    files: list[ChangedFileContext] = []
    for path in sorted(set(base) | set(head)):
        before, after = base.get(path), head.get(path)
        if before == after:
            continue
        status = "added" if before is None else "removed" if after is None else "modified"
        diff, additions, deletions = _patch(before, after)
        files.append(
            ChangedFileContext(
                path=path,
                status=status,
                additions=additions,
                deletions=deletions,
                diff=diff,
            )
        )
    return files


def _actor(login: str) -> GitHubActorContext:
    return GitHubActorContext(login=login, source_id=f"github:user:{login}")


def _bundle(records: CheckoutSourceRecords, number: int) -> PullRequestBundle:
    record = records.pull_requests[number]
    repository_id = records.repository.repository_id
    references = (
        [
            TaskReferenceContext(
                task_id=record.task_reference,
                location=TaskReferenceLocation.PULL_REQUEST_METADATA,
            )
        ]
        if record.task_reference
        else []
    )
    return PullRequestBundle(
        repository=records.repository,
        pull_request=PullRequestContext(
            pull_request_id=pull_request_id_for(number),
            repository_id=repository_id,
            number=number,
            title=record.title,
            body=record.body,
            state="open",
            created_at=record.created_at,
            updated_at=record.created_at + timedelta(hours=6),
            creator=_actor(record.creator_login),
            contributors=[_actor(login) for login in record.contributor_logins],
            task_references=references,
            base_branch=records.repository.default_branch or BASE_BRANCH,
            head_branch=record.head_branch,
        ),
        base=BranchContext(
            repository_id=repository_id,
            name=records.repository.default_branch or BASE_BRANCH,
            commit_sha=records.base_branch_tip,
            task_references=[],
        ),
        head=BranchContext(
            repository_id=repository_id,
            name=record.head_branch,
            commit_sha=record.head_revision,
            task_references=references,
        ),
        commits=[
            CommitContext(
                commit_sha=record.head_revision,
                repository_id=repository_id,
                message=record.commit_message,
                authored_at=record.created_at - timedelta(minutes=20),
                author=_actor(record.commit_author_login),
            )
        ],
        changed_files=_changed_files(records, record.head_revision),
        reviews=list(record.reviews),
    )


# --------------------------------------------------------------------------
# Repository snapshot
# --------------------------------------------------------------------------


class _CheckoutSnapshot:
    def __init__(self, records: CheckoutSourceRecords) -> None:
        self._records = records

    async def list_paths(self, request: RepositoryPathInventoryRequest) -> RepositoryPathInventoryResult:
        inventory = self._inventory(request.repository_id, request.revision)
        if inventory is None:
            return self._missing_inventory(request)
        return RepositoryPathInventoryResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=SnapshotResultStatus.OK,
            paths=sorted(inventory),
            completeness=InventoryCompleteness.COMPLETE,
            limitations=[
                "Inventory lists the repository paths recorded at this revision.",
                "A complete inventory is not a claim that every import resolved.",
            ],
        )

    async def get_snapshot(self, request: RepositorySnapshotRequest) -> RepositorySnapshotResult:
        if request.scope != SnapshotScopeKind.SELECTED_PATHS:
            return self._snapshot_error(
                request,
                SnapshotResultStatus.PARTIAL,
                f"Unsupported snapshot scope: {request.scope}",
            )
        inventory = self._inventory(request.repository_id, request.revision)
        if inventory is None:
            missing = self._missing_inventory(
                RepositoryPathInventoryRequest(
                    repository_id=request.repository_id,
                    revision=request.revision,
                )
            )
            return self._snapshot_error(request, missing.status, missing.message or "Snapshot unavailable")
        files: list[RepositoryFileSnapshot] = []
        missing_paths: list[str] = []
        available: list[str] = []
        for path in request.paths:
            content = inventory.get(path)
            if content is None:
                missing_paths.append(path)
                files.append(
                    RepositoryFileSnapshot(
                        path=path,
                        revision=request.revision,
                        availability=SnapshotFileAvailability.MISSING,
                        message="Path does not exist at this revision.",
                    )
                )
                continue
            available.append(path)
            files.append(
                RepositoryFileSnapshot(
                    path=path,
                    revision=request.revision,
                    availability=SnapshotFileAvailability.AVAILABLE,
                    content=content,
                    language_hint="python",
                    byte_size=len(content.encode("utf-8")),
                )
            )
        status = SnapshotResultStatus.PARTIAL if missing_paths else SnapshotResultStatus.OK
        return RepositorySnapshotResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=status,
            files=files,
            coverage=SnapshotCoverage(
                repository_id=request.repository_id,
                revision=request.revision,
                scope=request.scope,
                paths_requested=list(request.paths),
                paths_returned=[item.path for item in files],
                available_paths=available,
                missing_paths=missing_paths,
                complete_repository_snapshot=False,
                limitations=[
                    "Selected-path snapshot. Empty path lists do not describe the whole repository.",
                ],
            ),
        )

    def _inventory(self, repository_id: str, revision: str) -> dict[str, str] | None:
        if repository_id != self._records.repository.repository_id:
            return None
        return self._records.revisions.get(revision)

    def _missing_inventory(self, request: RepositoryPathInventoryRequest) -> RepositoryPathInventoryResult:
        known = request.repository_id == self._records.repository.repository_id
        status = (
            SnapshotResultStatus.REVISION_NOT_FOUND
            if known
            else SnapshotResultStatus.REPOSITORY_NOT_FOUND
        )
        return RepositoryPathInventoryResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=status,
            completeness=InventoryCompleteness.UNAVAILABLE,
            limitations=["No repository tree is recorded for this repository or revision."],
            message=(
                f"Unknown revision: {request.revision}"
                if known
                else f"Unknown repository_id: {request.repository_id}"
            ),
        )

    def _snapshot_error(
        self,
        request: RepositorySnapshotRequest,
        status: SnapshotResultStatus,
        message: str,
    ) -> RepositorySnapshotResult:
        return RepositorySnapshotResult(
            repository_id=request.repository_id,
            revision=request.revision,
            status=status,
            coverage=SnapshotCoverage(
                repository_id=request.repository_id,
                revision=request.revision,
                scope=request.scope,
                paths_requested=list(request.paths),
                complete_repository_snapshot=False,
                limitations=[message],
            ),
            message=message,
        )


# --------------------------------------------------------------------------
# CI checks and JUnit test reports
# --------------------------------------------------------------------------


def _job_url(run: CIRunRecord, check: CheckRunRecord) -> str:
    return f"{REPOSITORY_URL}/actions/runs/{run.run_id}/job/{check.job_id}"


class _CheckoutChecks:
    def __init__(self, records: CheckoutSourceRecords) -> None:
        self._records = records

    async def get_validation_for_pull_request(
        self,
        repository_id: str,
        pull_request_number: int,
        *,
        expected_commit_sha: str | None = None,
    ) -> ContinuousIntegrationValidationResult:
        return self._result(repository_id, pull_request_number, expected_commit_sha)

    async def get_validation_for_revision(
        self, repository_id: str, revision: str
    ) -> ContinuousIntegrationValidationResult:
        return self._result(repository_id, self._records.number_for_revision(revision), revision)

    def _result(
        self,
        repository_id: str,
        pull_request_number: int | None,
        expected_sha: str | None,
    ) -> ContinuousIntegrationValidationResult:
        run = (
            self._records.ci_runs.get(pull_request_number)
            if pull_request_number is not None
            and repository_id == self._records.repository.repository_id
            else None
        )
        head = (
            self._records.head_revision(pull_request_number)
            if pull_request_number is not None
            else None
        ) or expected_sha
        if run is None:
            return ContinuousIntegrationValidationResult(
                repository_id=repository_id,
                pull_request_number=pull_request_number,
                head_commit_sha=expected_sha or head,
                availability=ContinuousIntegrationValidationAvailability.UNAVAILABLE,
                required_checks_configured=False,
                explanation="No CI check records were reported for this pull request.",
                limitations=["Missing CI evidence is not a passing result."],
            )
        checks = [
            ContinuousIntegrationCheckEvidence(
                check_id=f"github:check_run:{check.job_id}",
                name=check.name,
                status=check.status,
                repository_id=repository_id,
                pull_request_number=pull_request_number,
                commit_sha=head,
                expected_commit_sha=expected_sha or head,
                started_at=check.started_at,
                completed_at=check.started_at + check.duration,
                url=_job_url(run, check),
                external_id=str(check.job_id),
                requirement=check.requirement,
                requirement_provenance=ContinuousIntegrationRequirementProvenance.BRANCH_PROTECTION,
                workflow_name=WORKFLOW_NAME,
                stale_relative_to_head=bool(expected_sha and head and expected_sha != head),
                explanation=f"{WORKFLOW_NAME} / {check.name}: {check.summary}",
            )
            for check in run.checks
        ]
        return ContinuousIntegrationValidationResult(
            repository_id=repository_id,
            pull_request_number=pull_request_number,
            head_commit_sha=head,
            availability=ContinuousIntegrationValidationAvailability.AVAILABLE,
            checks=checks,
            required_checks_configured=True,
            required_check_names=list(self._records.required_check_names),
            analyzed_at=max(check.completed_at for check in checks if check.completed_at),
            explanation=f"GitHub Actions workflow run {run.run_id} reported {len(checks)} check run(s).",
        )


class _CheckoutTestReports:
    """JUnit results attached to each workflow run, as explicit execution records."""

    def __init__(self, records: CheckoutSourceRecords) -> None:
        self._records = records

    async def get_validation_records(
        self,
        repository_id: str,
        revision: str,
        *,
        pull_request_number: int | None = None,
    ) -> ValidationSourceRecords:
        number = pull_request_number or self._records.number_for_revision(revision)
        run = self._records.ci_runs.get(number) if number is not None else None
        head = self._records.head_revision(number) if number is not None else None
        if (
            run is None
            or repository_id != self._records.repository.repository_id
            or head != revision
        ):
            return ValidationSourceRecords(
                repository_id=repository_id,
                revision=revision,
                pull_request_number=number,
                available=False,
                limitations=["No test report was published for this revision."],
            )
        report_check = next(
            (check for check in run.checks if check.name == run.test_report_check), None
        )
        executions = [
            TestExecutionRecord(
                test_execution_id=f"junit:{run.run_id}:{result.path}::{result.qualname}",
                repository_id=repository_id,
                revision=revision,
                test_case_id=make_test_case_id(
                    repository_id, revision, result.path, kind="function", qualname=result.qualname
                ),
                test_file_id=make_test_file_id(repository_id, revision, result.path),
                check_id=f"github:check_run:{report_check.job_id}" if report_check else None,
                execution_id=str(report_check.job_id) if report_check else None,
                execution_status=ValidationExecutionStatus.EXECUTED,
                result=result.result,
                source_reference=f"{REPOSITORY_URL}/actions/runs/{run.run_id}#artifact:junit.xml",
                observed_at=(report_check.started_at + report_check.duration) if report_check else None,
                explanation=f"{result.path}::{result.qualname} {result.result.value} ({result.message})",
            )
            for result in run.test_results
        ]
        return ValidationSourceRecords(
            repository_id=repository_id,
            revision=revision,
            pull_request_number=number,
            available=bool(executions),
            test_executions=executions,
            limitations=(
                []
                if executions
                else ["The workflow run published no JUnit test results."]
            ),
        )


# --------------------------------------------------------------------------
# Historical reliability
# --------------------------------------------------------------------------


class _CheckoutHistory:
    # Fixture history is not a real historical reliability provider.
    is_mock_provider = True

    def __init__(self, records: CheckoutSourceRecords) -> None:
        self._records = records

    async def get_reliability_for_repository(
        self, repository_id: str, *, as_of: datetime | None = None
    ) -> HistoricalReliabilityResult:
        del as_of
        events = self._records.history
        if events is None or repository_id != self._records.repository.repository_id:
            return HistoricalReliabilityResult(
                repository_id=repository_id,
                availability=HistoricalReliabilityAvailability.UNAVAILABLE,
                sample_sufficient=False,
                incomplete=True,
                explanation="No historical reliability records were supplied for this repository.",
                limitations=["Missing historical evidence is not a clean history."],
            )
        selected = [event for event in events if event.repository_id == repository_id]
        return HistoricalReliabilityResult(
            repository_id=repository_id,
            availability=HistoricalReliabilityAvailability.AVAILABLE,
            events=selected,
            window_start=SOURCE_TIME - timedelta(days=90),
            window_end=SOURCE_TIME,
            window_description="Last 90 days of CI, deployment, and incident records.",
            examined_event_count=len(selected),
            sample_sufficient=True,
            analyzed_at=SOURCE_TIME,
            explanation=f"{len(selected)} explicit historical reliability record(s) were supplied.",
        )
