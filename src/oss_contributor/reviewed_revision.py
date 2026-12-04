"""An explicitly pinned, pre-authored regression revision for an existing PR."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import Field

from .models import PRState, ReviewEvent, StrictModel
from .process import PublicationConflict


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class ReviewedRevision(StrictModel):
    repository: str
    pull_request: int = Field(ge=1)
    review: int = Field(ge=1)
    review_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    head_sha: str = Field(pattern=r"^[a-f0-9]{40}$")
    base_sha: str = Field(pattern=r"^[a-f0-9]{40}$")
    regression_path: str
    regression: str
    previous_body_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    body: str = Field(min_length=1, max_length=65536)

    def review_event(self, remote: PRState) -> ReviewEvent:
        url = f"https://github.com/{self.repository}/pull/{self.pull_request}#pullrequestreview-{self.review}"
        for event in remote.events:
            if (event.url == url and event.commit_sha == self.head_sha
                    and event.review_state == "CHANGES_REQUESTED" and sha256(event.body) == self.review_sha256):
                return event
        raise PublicationConflict("the pinned maintainer review is no longer current")


def rebase_prior_changes(prior: dict, original: dict, current: dict, revision: ReviewedRevision) -> dict:
    """Only the regression comes from the bundle. Replay existing source changes cleanly."""
    test = revision.regression_path
    if test not in prior or test in current or test in original or prior[test] == revision.regression:
        raise PublicationConflict("a modified PR-owned regression is required")
    result = {test: revision.regression}
    for path, after in prior.items():
        if path == test:
            continue
        before, latest = original.get(path), current.get(path)
        if before == latest:
            result[path] = after
            continue
        if None in (before, latest, after):
            raise PublicationConflict("upstream changed the existence of a source file")
        with TemporaryDirectory() as directory:
            versions = [Path(directory) / name for name in ("latest", "base", "prior")]
            for file, value in zip(versions, (latest, before, after), strict=True):
                file.write_bytes(value.encode())
            merge = subprocess.run(["git", "merge-file", "-p", *versions], capture_output=True, timeout=15)
        if merge.returncode:
            raise PublicationConflict("prior source changes conflict with the pinned upstream")
        result[path] = merge.stdout.decode()
    return result
