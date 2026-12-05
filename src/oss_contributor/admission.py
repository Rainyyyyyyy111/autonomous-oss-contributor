"""Resolve project test evidence to commands supported by the offline runner."""

from __future__ import annotations

import configparser
import hashlib
import json
import re
import tomllib
from collections.abc import Iterator

import yaml  # type: ignore[import-untyped]

from .config import AdmittedRepository
from .models import CommandResult, Issue
from .safety import restricts_automated_contributions

SUITES = (
    (("python -m pytest", "pytest", "python -m pytest -q", "pytest -q"),
     [["python", "-m", "pytest", "-q"]], r"\b[1-9]\d* passed\b"),
    (("pytest tests", "pytest tests/", "pytest -q tests", "pytest -q tests/", "python -m pytest tests",
      "python -m pytest -q tests"), [["python", "-m", "pytest", "-q", "tests"]], r"\b[1-9]\d* passed\b"),
    (("python -m unittest discover", "python3 -m unittest discover"),
     [["python", "-m", "unittest", "discover"]], r"(?m)^Ran [1-9]\d* tests? in "),
    (("node --test",), [["node", "--test"]], r"(?m)^(?:#|ℹ) pass [1-9]\d*\b"),
    (("jest", "jest --runInBand"), [["node", "node_modules/jest/bin/jest.js", "--runInBand"]],
     r"(?m)^Tests:\s+[^\n]*\b[1-9]\d* passed\b"),
    (("vitest run",), [["node", "node_modules/vitest/vitest.mjs", "run"]],
     r"(?m)^\s*Tests\s+[^\n]*\b[1-9]\d* passed\b"),
    (("cargo test", "cargo test --locked", "cargo test --locked --offline"),
     [["cargo", "test", "--locked", "--offline"]], r"test result: ok\. [1-9]\d* passed"),
    (("cargo test --workspace", "cargo test --locked --workspace", "cargo test --workspace --locked"),
     [["cargo", "test", "--workspace", "--locked", "--offline"]], r"test result: ok\. [1-9]\d* passed"),
    (("ctest --test-dir build", "ctest --test-dir build --output-on-failure"),
     [["cmake", "-S", ".", "-B", "/opt/venv/cmake-build"],
      ["cmake", "--build", "/opt/venv/cmake-build"],
      ["ctest", "--test-dir", "/opt/venv/cmake-build", "--output-on-failure", "--no-tests=error"]],
     r"100% tests passed, 0 tests failed out of [1-9]\d*"),
)

PROJECT_FILES = {"pyproject.toml", "pytest.ini", ".pytest.ini", "setup.cfg", "tox.ini",
                 "package.json", "Cargo.toml", "CMakeLists.txt"}
README = re.compile(r"README(?:\.(?:md|rst|markdown|txt))?", re.I)
AUTOMATION = re.compile(r"\b(?:AI|LLM|bots?|bot-generated|automated contributions|automated pull requests)\b", re.I)
INVITATION = re.compile(
    r"(?:we (?:welcome|accept|allow) (?:automated|bot-generated|AI-assisted) (?:contributions|pull requests)"
    r"|(?:automated|bot-generated|AI-assisted) (?:contributions|pull requests) are (?:welcome|allowed|accepted))"
    r"[.!]?", re.I,
)


def doc_commands(text: str) -> Iterator[str]:
    for line in text.splitlines():
        yield line.strip().removeprefix("$ ").strip("`")
        match = re.search(r"(?i)^(?:to run (?:the )?tests?,? |run (?:the )?(?:test suite|tests?) (?:using|with) |"
                          r"(?:run|execute) )`([^`]+)`[.!]?$", line.strip())
        if match:
            yield match[1]


def workflow_commands(text: str) -> Iterator[str]:
    # Parse only workflow -> jobs -> steps -> run. Never evaluate a workflow, alias or shell.
    try:
        workflow = yaml.load(text, Loader=yaml.BaseLoader)
    except (yaml.YAMLError, RecursionError, ValueError):
        return
    if not isinstance(workflow, dict) or not isinstance(workflow.get("jobs"), dict):
        return
    if len(workflow["jobs"]) > 128:
        return
    for job in workflow["jobs"].values():
        if not isinstance(job, dict) or not isinstance(job.get("steps"), list):
            continue
        if len(job["steps"]) > 256 or job.get("if") in ("false", "False", "${{ false }}"):
            continue
        for step in job["steps"]:
            if not isinstance(step, dict) or not isinstance(step.get("run"), str):
                continue
            if step.get("if") in ("false", "False", "${{ false }}"):
                continue
            settings = {}
            for level in (workflow, job):
                defaults = level.get("defaults")
                if isinstance(defaults, dict) and isinstance(defaults.get("run"), dict):
                    settings.update(defaults["run"])
            settings.update(step)
            if settings.get("working-directory", ".") not in (".", "./") or "uses" in step:
                continue
            if settings.get("shell", "bash") not in ("sh", "bash"):
                continue
            lines = [s.strip() for s in step["run"].splitlines() if s.strip() and not s.lstrip().startswith("#")]
            if len(lines) == 1:
                yield lines[0]


def project_commands(path: str, text: str) -> Iterator[str]:
    if README.fullmatch(path):
        yield from doc_commands(text)
    elif path.startswith(".github/workflows/"):
        yield from workflow_commands(text)
    elif path in {"pyproject.toml", "Cargo.toml"}:
        try:
            data = tomllib.loads(text)
        except (tomllib.TOMLDecodeError, RecursionError):
            return
        if path == "Cargo.toml" and isinstance(data.get("test"), list) and data["test"]:
            yield "cargo test"
        tool = data.get("tool")
        if path == "pyproject.toml" and isinstance(tool, dict) and isinstance(tool.get("pytest"), dict):
            yield "pytest"
    elif path in {"pytest.ini", ".pytest.ini", "setup.cfg", "tox.ini"}:
        ini = configparser.ConfigParser(interpolation=None)
        try:
            ini.read_string(text)
        except configparser.Error:
            return
        if ini.has_section("tool:pytest" if path == "setup.cfg" else "pytest"):
            yield "pytest"
    elif path == "CMakeLists.txt" and re.search(r"(?im)^\s*(?:enable_testing\(\s*\)|include\(\s*CTest\s*\))", text):
        yield "ctest --test-dir build"


def package_test(text: str) -> str:
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return ""
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict) or scripts.get("pretest") or scripts.get("posttest"):
        return ""
    return scripts["test"].strip() if isinstance(scripts.get("test"), str) else ""


def permits_suite(issue: Issue, files: dict[str, str]) -> bool:
    for line in issue.policy.splitlines():
        if line.startswith("--- ") and line.endswith(" (untrusted repository text) ---"):
            continue
        if AUTOMATION.search(line) and not INVITATION.fullmatch(line.strip()):
            return False
    for path, text in files.items():
        if README.fullmatch(path):
            for line in text.splitlines():
                authorship = re.search(r"\b(?:AI|LLM|bots?|PRs?|submissions?|contribut\w*)\b"
                                       r"|pull requests?|投稿|贡献|机器人|禁止.{0,30}自动", line, re.I)
                if (authorship and restricts_automated_contributions(line)) or (
                    AUTOMATION.search(line) and re.search(r"\b(?:contributions?|pull requests?)\b", line, re.I)
                    and not INVITATION.fullmatch(line.strip())
                ):
                    return False
    return True


def recognized_suite(issue: Issue, files: dict[str, str]) -> tuple[AdmittedRepository, str] | None:
    commands = set(doc_commands(issue.policy))
    config_defaults: set[str] = set()
    for path, text in files.items():
        target = commands if README.fullmatch(path) or path.startswith(".github/") else config_defaults
        target.update(project_commands(path, text))
    script = package_test(files.get("package.json", ""))
    if script:
        commands.add(script)
    # npm/yarn/pnpm test is evidence only for what its root package actually runs.
    # Only literal runner commands become argv. No package lifecycle or shell is dispatched.
    commands = {re.sub(r"^(?:uv run |poetry run )(?=(?:python -m )?pytest\b)", "", cmd) for cmd in commands}
    commands = {cmd.removeprefix("python3 -m ") if cmd.startswith("python3 -m pytest") else cmd
                for cmd in commands}
    # A pytest config confirms the framework. A documented test directory specifies its invocation.
    if any(cmd in commands for names, argv, _ in SUITES if argv[0][:3] == ["python", "-m", "pytest"]
           for cmd in names):
        config_defaults.discard("pytest")
    commands.update(config_defaults)
    matches = [(argv, result) for names, argv, result in SUITES if commands.intersection(names)]
    if len(matches) != 1:
        return None
    argv, result = matches[0]
    if argv[0][0] == "cmake":
        cmake = files.get("CMakeLists.txt", "")
        flags = [f"-D{option}=ON" for option in ("BUILD_TESTS", "BUILD_TESTING", "USE_SYSTEM_GTEST")
                 if re.search(rf"(?im)^\s*option\(\s*{option}\s", cmake)]
        argv = [[*argv[0], *flags], [*argv[1], "--parallel", "2"], *argv[2:]]
    return AdmittedRepository(
        name=issue.repo, install=[], tests=argv,
        policy_digest=hashlib.sha256(issue.policy.encode()).hexdigest(),
    ), result


def documented_suite(issue: Issue, files: dict[str, str] | None = None) -> tuple[AdmittedRepository, str] | None:
    files = files or {}
    return recognized_suite(issue, files) if permits_suite(issue, files) else None


def tests_executed(command: CommandResult, result_pattern: str) -> bool:
    return command.code == 0 and bool(re.search(result_pattern, command.output))
