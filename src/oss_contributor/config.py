from __future__ import annotations

import hashlib
import os
import re
import tempfile
import tomllib
from importlib.resources import files
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, PrivateAttr, field_validator, model_serializer, model_validator

from .accounting import MeteringPolicy
from .models import StrictModel
from .retries import RetryPolicy
from .tool_guard import ToolPolicy


def default_home() -> Path:
    return Path.home() / ".local/share/oss-contributor"


class Limits(StrictModel):
    unlimited_capacity: bool = False

    finalization_seconds: int = Field(300, ge=0, le=1800)
    tools: ToolPolicy = Field(default_factory=ToolPolicy)
    retries: RetryPolicy = Field(default_factory=RetryPolicy)
    attempts_per_day: int = Field(3, ge=1, le=100)
    prs_per_day: int = Field(1, ge=1, le=20)
    task_seconds: int = Field(1800, ge=1, le=7200)
    model_seconds_per_day: int = Field(7200, ge=1)
    revisions_per_pr: int = Field(2, ge=0, le=10)
    open_prs: int = Field(3, ge=1, le=20)
    open_prs_per_repo: int = Field(1, ge=1, le=20)
    max_files: int = Field(5, ge=2, le=20)
    max_lines: int = Field(200, ge=1, le=2000)
    publication_recovery_attempts: int = Field(5, ge=1, le=100)
    publication_recovery_seconds: int = Field(86400, ge=1)

    @property
    def attempt_limit(self) -> float:
        return float("inf") if self.unlimited_capacity else self.attempts_per_day

    @property
    def model_time_limit(self) -> float:
        return float("inf") if self.unlimited_capacity else self.model_seconds_per_day

    @property
    def open_pr_limit(self) -> float:
        return float("inf") if self.unlimited_capacity else self.open_prs


class Discovery(StrictModel):
    auto_admit: bool = False
    min_stars: int = Field(500, ge=0)
    pushed_days: int = Field(30, ge=1)
    max_repositories: int = Field(50, ge=1, le=100)
    issues_per_repo: int = Field(10, ge=1, le=100)
    interval_seconds: int = Field(3600, ge=1)
    watch_seconds: int = Field(600, ge=1)
    min_issue_age_hours: int = Field(24, ge=0, le=720)
    include_unlabelled: bool = True


class Notifications(StrictModel):
    enabled: bool = True
    desktop_alerts: bool = True
    poll_seconds: int = Field(60, ge=60, le=3600)
    lookback_days: int = Field(7, ge=1, le=90)
    max_pages: int = Field(10, ge=1, le=100)


class MemoryPolicy(StrictModel):
    ttl_days: int = Field(90, ge=1, le=3650)
    max_context_records: int = Field(200, ge=1, le=1000)


class Repository(StrictModel):
    name: str
    image: str = "oss-contributor-runner:0.1"
    install: list[list[str]] = [["python", "-m", "pip", "install", "-e", ".[test]"]]
    tests: list[list[str]] = [["python", "-m", "pytest", "-q"]]
    checks: list[list[str]] = []
    # A human configures repository-specific policy prerequisites once, never the model.
    contribution_policy_reviewed: bool = False
    cla_completed: bool = False

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value) or any(
            part in {".", ".."} for part in value.split("/")
        ):
            raise ValueError("repository must be owner/name")
        return value

    @field_validator("image")
    @classmethod
    def valid_image(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./:@-]*", value):
            raise ValueError("invalid image reference")
        return value

    @field_validator("install", "tests", "checks")
    @classmethod
    def valid_commands(cls, value: list[list[str]]) -> list[list[str]]:
        if any(not argv or any(not arg or "\x00" in arg for arg in argv) for argv in value):
            raise ValueError("commands must be nonempty argument arrays")
        return value

    @field_validator("tests")
    @classmethod
    def require_tests(cls, value: list[list[str]]) -> list[list[str]]:
        if not value:
            raise ValueError("at least one baseline test command is required")
        return value


class AdmittedRepository(Repository):
    """A successful baseline and a repository policy observed by the controller."""

    policy_digest: str

    def policy_matches(self, text: str) -> bool:
        return self.policy_digest == hashlib.sha256(text.encode()).hexdigest()


class AssignedIssue(StrictModel):
    repository: str
    number: int = Field(ge=1)
    login: str = Field(min_length=1, max_length=39)


class TestExpectationEdit(StrictModel):
    repository: str
    number: int = Field(ge=1)
    path: str = Field(pattern=r"^(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.py$")
    class_name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    method: str = Field(pattern=r"^test_[A-Za-z0-9_]+$")
    replacement: str | None = Field(default=None, pattern=r"^test_[A-Za-z0-9_]+$")


class RegressionPlacement(StrictModel):
    repository: str
    number: int = Field(ge=1)
    pull_request: int = Field(ge=1)
    methods: list[str] = Field(min_length=1, max_length=3)
    unchanged_anchor: TestExpectationEdit | None = None

    @field_validator("methods")
    @classmethod
    def valid_methods(cls, methods: list[str]) -> list[str]:
        if len(set(methods)) != len(methods) or any(not re.fullmatch(r"test_[A-Za-z0-9_]+", name) for name in methods):
            raise ValueError("embedded regression names must be distinct pytest methods")
        return methods

    @model_validator(mode="after")
    def validate_anchor(self):
        if anchor := self.unchanged_anchor:
            if (anchor.repository.lower(), anchor.number) != (self.repository.lower(), self.number) or anchor.replacement:
                raise ValueError("unchanged regression anchor must match its issue and retain its method name")
        return self

    @model_serializer(mode="wrap")
    def serialize_placement(self, handler):
        data = handler(self)
        if self.unchanged_anchor is None:
            data.pop("unchanged_anchor", None)
        return data


class ReviewByMerge(StrictModel):
    repository: str
    pull_request: int = Field(ge=1)
    comment: int = Field(ge=1)
    login: str
    merged_pull_request: int = Field(ge=1)


class Config(StrictModel):
    _admitted: dict[str, AdmittedRepository] = PrivateAttr(default_factory=dict)
    state_dir: Path = Field(default_factory=default_home)
    timezone: str = "Asia/Singapore"
    pypi_host_proxy_port: int | None = Field(None, strict=True, ge=1, le=65535)
    codex_version: str = "0.140.0"
    model: str | None = None
    metering: MeteringPolicy = Field(default_factory=MeteringPolicy)
    memory: MemoryPolicy = Field(default_factory=MemoryPolicy)
    limits: Limits = Field(default_factory=lambda: Limits())
    discovery: Discovery = Field(default_factory=lambda: Discovery())
    notifications: Notifications = Field(default_factory=lambda: Notifications())
    repositories: list[Repository] = []
    assigned_issue: AssignedIssue | None = None
    test_expectation_edit: TestExpectationEdit | None = None
    regression_placement: RegressionPlacement | None = None
    review_by_merge: ReviewByMerge | None = None
    reviewed_revision_sha256: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")

    def placement_for(self, repository: str, number: int, pull_request: int | None) -> RegressionPlacement | None:
        placement = self.regression_placement
        if placement and (placement.repository.lower(), placement.number, placement.pull_request) == (
            repository.lower(), number, pull_request,
        ):
            return placement
        return None

    def assignment_for(self, repository: str, number: int) -> str | None:
        target = self.assigned_issue
        if target and repository.lower() == target.repository.lower() and number == target.number:
            return target.login
        return None

    def expectation_edit_for(self, repository: str, number: int, pull_request: int | None = None) -> TestExpectationEdit | None:
        placement = self.placement_for(repository, number, pull_request)
        if placement and placement.unchanged_anchor:
            return placement.unchanged_anchor
        edit = self.test_expectation_edit
        if edit and repository.lower() == edit.repository.lower() and number == edit.number:
            return edit
        return None

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError:
            raise ValueError("unknown IANA time zone") from None
        return value

    @field_validator("repositories")
    @classmethod
    def unique_repositories(cls, value: list[Repository]) -> list[Repository]:
        names = [r.name.lower() for r in value]
        if len(set(names)) != len(names):
            raise ValueError("duplicate repository")
        return value

    def repository(self, name: str) -> Repository | None:
        explicit = next((r for r in self.repositories if r.name.lower() == name.lower()), None)
        return explicit or (self._admitted.get(name.lower()) if self.discovery.auto_admit else None)

    def active_repositories(self) -> list[Repository]:
        if not self.discovery.auto_admit:
            return list(self.repositories)
        explicit = {r.name.lower() for r in self.repositories}
        return self.repositories + [r for key, r in self._admitted.items() if key not in explicit]


TEMPLATE = files(__package__).joinpath("resources", "config.example.toml").read_text(encoding="utf-8")


def load_config(path: Path) -> Config:
    with path.open("rb") as stream:
        return Config.model_validate(tomllib.load(stream))


def create_config_file(path: Path, content: str) -> None:
    """Publish a complete private configuration only when the destination is absent."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".oss-config-"
    ) as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
        # A hard link publishes the finished inode atomically and refuses an existing name.
        os.link(stream.name, path)
