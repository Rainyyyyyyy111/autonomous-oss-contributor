"""Recognize documented test commands without evaluating instructions from GitHub."""

from __future__ import annotations

import hashlib
import re

from .config import AdmittedRepository
from .models import CommandResult, Issue

# Only literal commands implemented by the managed image are eligible. An
# explicit reviewed configuration can describe other build systems and suites.
SUITES = (
    (("python -m pytest", "pytest", "python -m pytest -q", "pytest -q"),
     [["python", "-m", "pytest", "-q"]], r"\b[1-9]\d* passed\b"),
    (("node --test",), [["node", "--test"]], r"(?m)^(?:#|ℹ) pass [1-9]\d*\b"),
    (("cargo test", "cargo test --locked", "cargo test --locked --offline"),
     [["cargo", "test", "--locked", "--offline"]], r"test result: ok\. [1-9]\d* passed"),
    (("ctest --test-dir build", "ctest --test-dir build --output-on-failure"),
     [["cmake", "-S", ".", "-B", "/opt/venv/cmake-build"],
      ["cmake", "--build", "/opt/venv/cmake-build"],
      ["ctest", "--test-dir", "/opt/venv/cmake-build", "--output-on-failure", "--no-tests=error"]],
     r"100% tests passed, 0 tests failed out of [1-9]\d*"),
)


def documented_suite(issue: Issue) -> tuple[AdmittedRepository, str] | None:
    # Policies without automation-specific terms use the normal contribution
    # checks. Defer conditions the controller cannot establish automatically.
    automation_terms = re.compile(r"\b(?:AI|LLM|bots?|bot-generated|automated contributions"
                                  r"|automated pull requests)\b", re.I)
    invitation = re.compile(
        r"(?:we (?:welcome|accept|allow) (?:automated|bot-generated|AI-assisted) (?:contributions|pull requests)"
        r"|(?:automated|bot-generated|AI-assisted) (?:contributions|pull requests) are (?:welcome|allowed|accepted))"
        r"[.!]?", re.I,
    )
    for line in issue.policy.splitlines():
        if line.startswith("--- ") and line.endswith(" (untrusted repository text) ---"):
            continue
        if automation_terms.search(line) and not invitation.fullmatch(line.strip()):
            return None
    lines = {line.strip().removeprefix("$ ").strip("`") for line in issue.policy.splitlines()}
    matches = [(commands, result) for names, commands, result in SUITES if lines.intersection(names)]
    if len(matches) != 1:
        return None
    commands, result = matches[0]
    return AdmittedRepository(
        name=issue.repo, install=[], tests=commands,
        policy_digest=hashlib.sha256(issue.policy.encode()).hexdigest(),
    ), result


def tests_executed(command: CommandResult, result_pattern: str) -> bool:
    return command.code == 0 and bool(re.search(result_pattern, command.output))
