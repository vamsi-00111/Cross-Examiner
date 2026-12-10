
from enum import Enum
from datetime import datetime, timezone
from pydantic import Field
from .common import Schema, IssueSeverity


class IssueStatus(str, Enum):
    OPEN = "open"
    RESOLVED = "resolved"
    ACCEPTED = "accepted"


class Issue(Schema):
    issue_id: str

    file_name: str
    field_name: str
    reason: str

    document_id: str | None = None
    extracted_value: str | None = None
    expected_value: str | None = None

    severity: IssueSeverity = IssueSeverity.WARNING
    status: IssueStatus = IssueStatus.OPEN

    detected_by: str = "schema_validator"

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )


class FileValidationResult(Schema):
    file_name: str

    has_issues: bool
    issues: list[Issue] = Field(default_factory=list)

    summary: str
    validated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )



class IssueCollection(Schema):
    issues: list[Issue] = Field(default_factory=list)

    def add(self, issue: Issue) -> None:
        self.issues.append(issue)

    def add_many(self, issues: list[Issue]) -> None:
        self.issues.extend(issues)

    def get_by_file(self, file_name: str) -> list[Issue]:
        return [
            issue
            for issue in self.issues
            if issue.file_name == file_name
        ]

    def get_by_status(self, status: IssueStatus) -> list[Issue]:
        return [
            issue
            for issue in self.issues
            if issue.status == status
        ]

    def get_by_severity(
        self, severity: IssueSeverity
    ) -> list[Issue]:
        return [
            issue
            for issue in self.issues
            if issue.severity == severity
        ]

    def resolve(self, issue_id: str) -> bool:
        for issue in self.issues:
            if issue.issue_id == issue_id:
                issue.status = IssueStatus.RESOLVED
                return True

        return False

    def accept(self, issue_id: str) -> bool:
        for issue in self.issues:
            if issue.issue_id == issue_id:
                issue.status = IssueStatus.ACCEPTED
                return True

        return False

    @property
    def has_open_issues(self) -> bool:
        return any(
            issue.status == IssueStatus.OPEN
            for issue in self.issues
        )

    @property
    def total_count(self) -> int:
        return len(self.issues)

    def __len__(self) -> int:
        return len(self.issues)

