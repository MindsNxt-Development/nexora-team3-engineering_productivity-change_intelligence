"""ENG-001 models. Importing this package registers the Team 3 tables."""

from app.models.actual_change_scope import ActualChangeScope
from app.models.analysis import ChangeAnalysis
from app.models.branch import Branch
from app.models.build import Build, BuildCommit, BuildPullRequest
from app.models.change_finding import ChangeFinding
from app.models.changed_file import PrChangedFile
from app.models.commit import Commit
from app.models.commit_branch import CommitBranch
from app.models.commit_pr_link import CommitPrLink
from app.models.component import CodeComponent
from app.models.contributor_identity import ContributorIdentity
from app.models.dependency import ComponentDependency
from app.models.deployment import Deployment
from app.models.expected_change_scope import ExpectedChangeScope
from app.models.ingestion_receipt import IngestionReceipt
from app.models.pr_metrics import PrMetrics
from app.models.pr_review import PrReview
from app.models.pull_request import PullRequest
from app.models.repository import Repository
from app.models.review_metrics import ReviewMetrics
from app.models.scope_finding import ScopeFinding
from app.models.task_pr_link import TaskPrLink
from app.core.database import Base

__all__ = [
    "ActualChangeScope",
    "Base",
    "Branch",
    "Build",
    "BuildCommit",
    "BuildPullRequest",
    "ChangeAnalysis",
    "ChangeFinding",
    "CodeComponent",
    "Commit",
    "CommitBranch",
    "CommitPrLink",
    "ComponentDependency",
    "ContributorIdentity",
    "Deployment",
    "ExpectedChangeScope",
    "IngestionReceipt",
    "PrChangedFile",
    "PrMetrics",
    "PrReview",
    "PullRequest",
    "Repository",
    "ReviewMetrics",
    "ScopeFinding",
    "TaskPrLink",
]
