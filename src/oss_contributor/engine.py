from __future__ import annotations

import hashlib
import json
import time
import uuid
import xml.etree.ElementTree as ET
from contextlib import nullcontext

from .accounting import Accounting, finalization_reserve, provenance
from .admission import documented_suite, permits_suite, recognized_suite, tests_executed
from .codex import Codex
from .config import AdmittedRepository, Config, RegressionPlacement, Repository, TestExpectationEdit
from .errors import Cancelled, ValidationFailure, classify_error, publication_recoverable
from .github import GitHub
from .javascript import NODE_REPORTER, check_javascript_report, javascript_regression_argv
from .learning import LearningMemory
from .models import (
    ACKNOWLEDGEMENT,
    FEEDBACK_GUIDANCE,
    Assessment,
    CommandResult,
    FeedbackPlan,
    Issue,
    Regression,
    Repair,
    ValidationReport,
)
from .native import (
    NATIVE_RUNNER,
    NATIVE_TEST_FORMAT,
    RUNNER_PREFIX,
    bound_native_argv,
    check_native_report,
    native_regression_argv,
)
from .native_paths import native_regression_language
from .preflight import maintainer_reason, requested_branch, scope_reason
from .process import ContributorError, PublicationConflict, QuotaExhausted, RateLimited
from .regression_paths import new_regression_paths
from .retries import RetryBudget
from .reviewed_revision import sha256
from .safety import (
    CLAIM_CONFLICT,
    JAVASCRIPT_SUFFIXES,
    check_regression,
    eligibility,
    embedded_test,
    security_repair_text,
    validate_changes,
)
from .sandbox import DockerSandbox
from .selection import Selector
from .store import Store
from .tool_guard import ExecutionLimitExceeded, ToolGuard

OPEN = (
    "open",
    "revising",
    "publishing",
    "validated",
    "needs_attention",
    "stopped",
    "desktop_pending",
    "desktop_running",
    "desktop_validating",
)


def merged(base: dict[str, str], changes: dict[str, str | None]) -> dict[str, str]:
    result = dict(base)
    for path, content in changes.items():
        if content is None:
            result.pop(path, None)
        else:
            result[path] = content
    return result


def regression_argv(path: str, *additional: str) -> list[str]:
    if native_regression_language(path):
        return native_regression_argv(path)
    if path.endswith(JAVASCRIPT_SUFFIXES):
        return javascript_regression_argv(path)
    return [
        "python",
        "-m",
        "pytest",
        "-q",
        "-o",
        "addopts=",
        path,
        *additional,
        "--junitxml=/tmp/oss-regression.xml",
    ]


def check_junit(sandbox, expect_failure: bool):
    result = sandbox.command(
        [
            "/usr/local/bin/python",
            "-I",
            "-c",
            "from pathlib import Path; print(Path('/tmp/oss-regression.xml').read_text())",
        ]
    )
    if result.code:
        raise ValidationFailure("regression did not produce JUnit evidence")
    if "<!" in result.output:
        raise ValidationFailure("unsafe XML evidence")
    try:
        root = ET.fromstring(result.output)
        cases = list(root.iter("testcase"))
    except ET.ParseError:
        raise ValidationFailure("invalid regression JUnit report") from None
    if not cases or any(list(c.iter("error")) or list(c.iter("skipped")) for c in cases):
        raise ValidationFailure("regression has errors, skipped tests or no collected tests")
    failures = [n for c in cases for n in c.iter("failure")]
    if expect_failure:
        if not failures or any("AssertionError" not in (n.text or "") for n in failures):
            raise ValidationFailure("original-code regression must fail on a real assertion")
    elif failures:
        raise ValidationFailure("regression assertions still fail")


def check_regression_result(sandbox, result: CommandResult, *, expect_failure: bool):
    if result.argv[:4] == RUNNER_PREFIX:
        check_native_report(result, expect_failure=expect_failure)
        return
    if result.argv[0] == "node":
        check_javascript_report(result, expect_failure=expect_failure)
        return
    if result.code != int(expect_failure):
        raise ValidationFailure(
            "regression must fail with pytest exit 1 on original source" if expect_failure
            else "regression did not pass after applying the fix"
        )
    check_junit(sandbox, expect_failure=expect_failure)


class Engine:
    def __init__(self, config: Config, store: Store, github=None, codex=None, sandbox_factory=None):
        self.config, self.store = config, store
        self.accounting = Accounting(store)
        self.worker_deadline: float | None = None
        self.model_task: int | None = None
        self.learning = LearningMemory(store)
        self.selector = Selector(store)
        self.github = github if github is not None else GitHub(config.timezone)
        if isinstance(self.github, GitHub):
            self.github.assignment_for = config.assignment_for
            self.github.review_by_merge = config.review_by_merge
            self.github.before_write = self.ensure_unpaused
            self.github.before_read = self.ensure_unpaused
            self.github.retry_policy = config.limits.retries
            self.github.retry_budget = RetryBudget(config.limits.retries)
            self.github.on_error = lambda info: self.store.event(
                None, "github_error", info.model_dump(mode="json"),
            )
        self.codex = codex if codex is not None else Codex(config)
        self.owner = hashlib.sha256(str(store.home).encode()).hexdigest()[:20]
        self.cleanup_needed = sandbox_factory is None
        if sandbox_factory is None:
            self.sandbox = lambda repo, files, deadline: DockerSandbox(
                repo, files, deadline, owner=self.owner,
                host_proxy_port=config.pypi_host_proxy_port,
            )
        else:
            self.sandbox = sandbox_factory

    def discovery_due(self, now: float) -> bool:
        last = "last_admission_scan" if self.config.discovery.auto_admit else "last_discovery"
        return now - float(self.store.meta(last, "0")) >= self.config.discovery.interval_seconds

    def discover(self, repository: str | None = None):
        repos = self.config.active_repositories()
        if repository is not None:
            target = self.config.repository(repository)
            if target is None:
                raise ContributorError("repository is outside the configured allowlist")
            repos = [target]
        candidates = self.github.discover(self.config.discovery) if repository is None else []
        for raw in candidates:
            self.store.candidate(raw["fullName"].lower(), raw)
        for repo in repos:
            self.store.candidate(repo.name.lower(), {"allowlisted": True})
            for evidence in self.github.issue_candidates(
                repo.name, self.config.discovery.issues_per_repo,
                self.config.discovery.include_unlabelled,
            ):
                # Full evidence is deliberately refreshed when work starts.
                number = evidence["number"]
                self.store.create_task(Issue(
                    repo=repo.name.lower(), number=number,
                    title=evidence["title"], body=evidence.get("body", ""),
                    labels=evidence.get("labels", []), url=evidence.get("url", ""),
                ))
                task = self.store.db.execute(
                    "SELECT id FROM tasks WHERE repo=? AND issue=?", (repo.name.lower(), number),
                ).fetchone()
                task_id = task[0]
                assigned_login = self.config.assignment_for(repo.name, number)
                if repository is not None and assigned_login:
                    current = self.store.get(task_id)
                    if current["status"] == "skipped" and current["data"].get("reason") == CLAIM_CONFLICT:
                        issue = self.github.issue(repo.name, number)
                        if ((issue.assigned_to_viewer or "").lower() == assigned_login.lower()
                                and not eligibility(issue, repo)):
                            self.store.update(task_id, "queued", reason="")
                self.store.discovery_evidence(task_id, evidence)
        if repository is None:
            self.store.set_meta("last_discovery", str(time.time()))
            if self.config.discovery.auto_admit:
                self.store.set_meta("last_admission_scan", str(time.time()))
                self.admit_candidates(candidates)
        self.store.event(
            None,
            "discovery",
            {"candidates": len(candidates), "allowlisted": len(self.config.active_repositories())},
        )
        return candidates

    def admit_candidates(self, candidates):
        if json.loads(self.store.meta("desktop_scope", '{"mode":"autopilot"}'))["mode"] != "autopilot":
            return
        descriptions = {row["fullName"].lower(): row.get("description") or "" for row in candidates}
        names = list(descriptions)
        cursor = self.store.meta("admission_cursor")
        if cursor in names:
            cut = names.index(cursor) + 1
            names = names[cut:] + names[:cut]
        for name in names:
            if self.config.repository(name):
                continue
            self.ensure_unpaused()
            # A throttled or interrupted pass gives later candidates a turn.
            self.store.set_meta("admission_cursor", name)
            counts = {"issues_found": 0, "triage_ready": 0, "suite_recognized": 0,
                      "issue_eligible": 0, "baseline_started": 0}
            try:
                outcome = ("outside ordinary repair scope" if security_repair_text(descriptions[name])
                           else self.admit_candidate(name, counts))
            except ContributorError as exc:
                if classify_error(exc).action in {"pause", "wait", "stop"} or isinstance(exc, Cancelled):
                    raise
                self.store.event(None, "admission_deferred", {"repo": name, "reason": str(exc)[:300]})
                outcome = "evidence or runtime unavailable"
            self.store.event(None, "admission_checked", {"repo": name, "outcome": outcome, **counts})

    def admit_candidate(self, name: str, counts: dict[str, int]) -> str:
        rows = self.github.issue_candidates(
            name, self.config.discovery.issues_per_repo, self.config.discovery.include_unlabelled,
        )
        counts["issues_found"] = len(rows)
        ready = [row for row in rows if row.get("created_at") and self.selector.evaluate(
            {"repo": name, "issue": row["number"], "data": {"discovery": row}}
        )["ready"]]
        counts["triage_ready"] = len(ready)
        for evidence in ready:
            number = evidence["number"]
            issue = self.github.issue(name, number)
            if issue.repo.lower() != name or issue.number != number or not issue.default_sha:
                continue
            files = self.github.test_files(name, issue.default_sha)
            suite = recognized_suite(issue, files)
            if not suite:
                return "no unambiguous suite"
            counts["suite_recognized"] = 1
            if not permits_suite(issue, files):
                return "automation policy unresolved"
            profile, result_pattern = suite
            try:
                _, sha = self.repair_base(issue, profile)
            except PublicationConflict:
                continue
            counts["issue_eligible"] += 1
            base = self.github.snapshot(name, sha)
            report = ValidationReport(base_sha=sha)
            try:
                with self.sandbox(profile, base, time.monotonic() + self.config.limits.task_seconds) as box:
                    counts["baseline_started"] += 1
                    self.baseline(box, profile, report)
            except ValidationFailure:
                return "baseline failed"
            if not tests_executed(report.commands[-1], result_pattern):
                return "no passing tests observed"
            self.ensure_unpaused()
            self.store.admit(profile, issue, evidence, sha)
            self.store.event(None, "repository_admitted", {"repo": name, "issue": number, "base_sha": sha})
            return "admitted"
        return "no eligible issue" if ready else "no triage-ready issue"

    def model(self, schema, prompt, sandbox, deadline, writable=False):
        if self.store.meta("paused"):
            raise ContributorError("paused by user")
        deadline = min(deadline, self.worker_deadline) if self.worker_deadline is not None else deadline
        day = self.store.day()
        available = self.config.limits.model_time_limit - self.store.usage(day)["model_seconds"]
        budget = min(deadline - time.monotonic(), available)
        if budget < 1 or not self.store.reserve("model_seconds", budget, day=day):
            raise ContributorError("daily model execution budget exhausted")
        started = time.monotonic()
        call_id = uuid.uuid4().hex
        real = isinstance(self.codex, Codex)
        from .codex import INSTRUCTIONS, strict_schema, tools

        status = "failed"
        call_started = False
        try:
            self.accounting.start(call_id, self.model_task or 0, provenance(
                "standalone" if real else "injected", prompt, requested_model=self.config.model if real else None,
                instructions=INSTRUCTIONS, tools=tools(writable) if sandbox else [],
                schema=strict_schema(schema), stage=schema.__name__, protocol_version=self.config.codex_version,
            ), self.config.metering, day=day)
            call_started = True
            with self.codex.metered(self.accounting, call_id) if real else nullcontext():
                result = self.codex.ask(schema, prompt, sandbox, min(deadline, started + budget), writable)
            failure = self.accounting.constraint_failure(call_id, require_final=True)
            if failure:
                raise ExecutionLimitExceeded(failure)
            status = "complete"
            return result
        except QuotaExhausted:
            self.store.set_meta("paused", "Codex quota exhausted; resume after quota is available")
            raise
        finally:
            try:
                if call_started:
                    self.accounting.finish(call_id, status)
            finally:
                self.store.refund_model(day, max(0, budget - (time.monotonic() - started)))

    def active(self):
        return [
            t
            for t in self.store.tasks(OPEN)
            if t["status"] != "needs_attention" or t["data"].get("pr")
        ]

    def daily_open_limit_reached(self, active: list[dict]) -> bool:
        return sum(not t["data"].get("extra_request") for t in active) >= self.config.limits.open_pr_limit

    def repository_open_limit_reached(self, repo: str, active: list[dict]) -> bool:
        return sum(t["repo"] == repo for t in active) >= self.config.limits.open_prs_per_repo

    def publication_available(self, task: dict) -> bool:
        if request_id := task["data"].get("extra_request"):
            return (self.store.has_extra_reservation(task["id"])
                    or self.store.extra_request(request_id)["available"] > 0)
        return self.store.usage()["publications"] < self.config.limits.prs_per_day

    def ensure_unpaused(self):
        if self.store.meta("paused"):
            raise Cancelled("worker is paused")

    def ensure_task_scope(self, task: dict):
        scope = json.loads(self.store.meta("desktop_scope", '{"mode":"autopilot","targets":[]}'))
        if scope["mode"] == "monitor":
            identity = {
                "task": task["id"],
                "repo": task["repo"],
                "issue": task["issue"],
                "pr": (task["data"].get("pr") or {}).get("number"),
            }
            if identity not in scope["targets"]:
                raise PublicationConflict("task is outside the persisted monitor scope")

    def baseline(self, sandbox, repo: Repository, report: ValidationReport):
        report.commands.extend(sandbox.install())
        snapshot = sandbox.snapshot()
        for path, content in sandbox.files.items():
            if snapshot.get(path) != content:
                raise ValidationFailure(f"installation changed repository file: {path}")
        for argv in repo.tests + repo.checks:
            result = sandbox.command(argv)
            report.commands.append(result)
            if result.code:
                raise ValidationFailure("baseline tests/checks failed")

    def validate(
        self,
        repo: Repository,
        base: dict[str, str],
        changes: dict[str, str | None],
        path: str,
        sha: str,
        deadline: float,
        *,
        expectation_edit: TestExpectationEdit | None = None,
        regression_placement: RegressionPlacement | None = None,
    ) -> ValidationReport:
        final = merged(base, changes)
        accepted, added, removed = validate_changes(
            base, final, path, self.config.limits, expectation_edit=expectation_edit,
            regression_placement=regression_placement,
        )
        if regression_placement:
            if expectation_edit is None:
                raise ValidationFailure("embedded regression anchor is required")
            test_path = expectation_edit.path
            red_test = embedded_test(base[test_path], final[test_path], expectation_edit, regression_placement)
            nodes = [f"{test_path}::{expectation_edit.class_name}::{name}" for name in regression_placement.methods]
        else:
            test_path, red_test, nodes = path, final[path], [path]
        if native_regression_language(path):
            argv = bound_native_argv(path, red_test, base, accepted)
        else:
            argv = regression_argv(*nodes)
        report = ValidationReport(base_sha=sha, files=list(accepted), added=added, removed=removed)
        try:
            with self.sandbox(repo, base, deadline) as clean:
                self.baseline(clean, repo, report)
                # Grimp writes graph data and cache metadata when the upstream contract
                # checks run. Recognize only cache files also produced by pristine tests.
                baseline_cache = {
                    p for p in clean.snapshot() if p not in base and p.startswith(".grimp_cache/")
                    and (p.endswith(".json") or p in {".grimp_cache/.gitignore", ".grimp_cache/CACHEDIR.TAG"})
                }
                clean.apply({test_path: red_test})
                red = clean.command(argv)
                report.commands.append(red)
                check_regression_result(clean, red, expect_failure=True)
                clean.apply(accepted)
                for changed_path, content in accepted.items():
                    if content is not None and changed_path.endswith(JAVASCRIPT_SUFFIXES):
                        syntax = clean.command(["node", "--check", f"./{changed_path}"])
                        report.commands.append(syntax)
                        if syntax.code:
                            raise ValidationFailure(f"Node.js syntax check failed: {changed_path}")
                green = clean.command(argv)
                report.commands.append(green)
                check_regression_result(clean, green, expect_failure=False)
                for argv in repo.tests + repo.checks:
                    result = clean.command(argv)
                    report.commands.append(result)
                    if result.code:
                        raise ValidationFailure("existing tests/checks failed after fix")
                after = clean.snapshot()
                for cache_path in baseline_cache:
                    after.pop(cache_path, None)
                # Untracked caches are ignored by the bridge, never source/test mutations.
                validated, _, _ = validate_changes(
                    base, after, path, self.config.limits, expectation_edit=expectation_edit,
                    regression_placement=regression_placement,
                )
                if validated != accepted:
                    raise ValidationFailure("validation mutated the candidate patch")
            report.passed = True
            report.evidence_digest = self.validation_digest(
                repo, sha, accepted, path, expectation_edit=expectation_edit,
                regression_placement=regression_placement,
            )
        except ContributorError as exc:
            report.failure = str(exc)
            report.error = classify_error(exc)
        return report

    def validation_digest(
        self, repo: Repository, sha: str, changes: dict, path: str, *,
        expectation_edit: TestExpectationEdit | None = None,
        regression_placement: RegressionPlacement | None = None,
    ) -> str:
        """Bind controller evidence to its inputs; this is not a worker attestation."""
        inputs = {
            "validator": "independent-red-green-v1",
            "repository": repo.model_dump(),
            "base_sha": sha,
            "changes": changes,
            "regression_path": path,
            "max_files": self.config.limits.max_files,
            "max_lines": self.config.limits.max_lines,
        }
        if path.endswith(JAVASCRIPT_SUFFIXES):
            inputs["node_reporter"] = sha256(NODE_REPORTER)
        if native_regression_language(path):
            inputs["native_runner"] = sha256(NATIVE_RUNNER)
        if expectation_edit:
            inputs["test_expectation_edit"] = expectation_edit.model_dump()
        if regression_placement:
            inputs["regression_placement"] = regression_placement.model_dump()
        return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()

    def repair_base(self, issue: Issue, repo: Repository, *, expected: str | None = None,
                    new_issue: bool = True) -> tuple[str, str]:
        if isinstance(repo, AdmittedRepository) and not repo.policy_matches(issue.policy):
            self.store.revoke_admission(repo)
        reason = eligibility(issue, repo) or maintainer_reason(issue)
        if not reason and new_issue:
            reason = scope_reason(issue)
        if reason:
            raise PublicationConflict(reason)
        target = requested_branch(issue)
        branch, sha = self.github.base(repo.name, target or issue.default_branch or None)
        if expected is not None and branch != expected:
            raise PublicationConflict("contribution branch changed since the repair was admitted")
        history = issue.recent_fix_bases
        if new_issue and not target and len(history) >= 2 and len(set(history)) == 1 and branch != history[0]:
            raise PublicationConflict("recent external fixes consistently target another branch")
        if issue.default_sha and (branch != issue.default_branch or sha != issue.default_sha):
            # Apply both sets of policy restrictions; use the chosen target's template.
            policy, issue.pr_template = self.github.contribution_files(repo.name, sha)
            if policy != issue.policy:
                issue.policy = "\n".join((issue.policy, policy))
            reason = eligibility(issue, repo)
            if reason:
                raise PublicationConflict(reason)
            if (requested_branch(issue) or branch) != branch:
                raise PublicationConflict("policy on the target branch requests another branch")
        if isinstance(repo, AdmittedRepository):
            files = self.github.test_files(repo.name, sha)
            suite = documented_suite(issue, files)
            if not suite or suite[0].tests != repo.tests:
                self.store.revoke_admission(repo)
                raise PublicationConflict("project test suite changed since automatic admission")
        return branch, sha

    def process(self, task: dict, revision_events: list | None = None):
        deadline = time.monotonic() + self.config.limits.task_seconds
        previous_deadline, previous_task = self.worker_deadline, self.model_task
        self.worker_deadline = deadline - finalization_reserve(
            self.config.limits.task_seconds, self.config.limits.finalization_seconds,
        )
        self.model_task = task["id"]
        guard = ToolGuard(self.config.limits.tools, save=lambda state: self.store.update(
            task["id"], tool_activity=state.model_dump(),
        ))
        def check_tool():
            self.ensure_unpaused()
            current = self.store.get(task["id"])
            self.ensure_task_scope(current)
            if current["status"] not in {"running", "revising"}:
                raise Cancelled("task stopped before tool execution")

        try:
            with (
                self.github.bounded(deadline) if isinstance(self.github, GitHub) else nullcontext(),
                self.codex.guarded(guard, check_tool) if isinstance(self.codex, Codex) else nullcontext(),
            ):
                self._process(task, revision_events, deadline)
        finally:
            self.worker_deadline, self.model_task = previous_deadline, previous_task

    def _process(self, task: dict, revision_events: list | None, deadline: float):
        self.ensure_task_scope(task)
        if task["data"].get("extra_request"):
            return  # Explicit requests and their revisions use the native coordinator.
        task_id, name, number = task["id"], task["repo"], task["issue"]
        repo = self.config.repository(name)
        if repo is None:
            self.store.update(task_id, "skipped", reason="not allowlisted")
            return
        self.ensure_unpaused()
        revision = revision_events is not None
        if self.review_outside_scope(task_id, revision_events):
            return
        if not revision:
            if not self.selector.evaluate(task)["ready"]:
                return
            active = self.active()
            if self.daily_open_limit_reached(active) or self.repository_open_limit_reached(name, active):
                return
        issue = self.github.issue(name, number)
        if revision:
            own_url = task["data"]["pr"]["url"]
            issue.conflicts = [c for c in issue.conflicts if own_url not in c]
        try:
            branch, sha = self.repair_base(issue, repo, expected=task["data"].get("base_branch"),
                                           new_issue=not revision)
        except PublicationConflict as exc:
            self.store.update(task_id, "needs_attention" if revision else "skipped", reason=str(exc))
            return
        if revision and task["data"].get("revisions", 0) >= self.config.limits.revisions_per_pr:
            self.store.update(task_id, "needs_attention", reason="revision limit reached")
            return
        if not revision and not self.store.reserve("attempts"):
            return
        self.store.update(
            task_id, "revising" if revision else "running", issue=issue.model_dump(), base_branch=branch
        )
        learning_context = "\nHistorical feedback checklist:\n" + json.dumps(
            self.learning.context(name), ensure_ascii=False,
        )
        report = None
        try:
            base = self.github.snapshot(name, sha)
            destinations = new_regression_paths(number)
            path = task["data"]["regression_path"] if revision else destinations["python"]
            if revision and path in base:
                raise ContributorError("reserved regression path already exists upstream")
            with self.sandbox(repo, base, min(deadline, self.worker_deadline or deadline)) as worker:
                report = ValidationReport(base_sha=sha)
                self.baseline(worker, repo, report)
                if revision:
                    prior = task["data"]["changes"]
                    self.ensure_patch_fits(base, task["data"])
                    worker.apply(prior)
                    regression_content = prior[path]
                    remote = self.github.pr_state(name, task["data"]["pr"]["number"])
                    if remote.base_branch != branch:
                        raise PublicationConflict("existing PR target branch changed")
                    plan = self.model(
                        FeedbackPlan,
                        FEEDBACK_GUIDANCE + learning_context + "\n" + json.dumps({
                            "feedback": [e.model_dump() for e in revision_events or []],
                            "repair": task["data"]["repair"],
                            "pr": remote.model_dump(exclude={"feedback_history"}),
                        }, ensure_ascii=False),
                        worker, deadline,
                    )
                    if not plan.reason.strip() or not plan.evidence:
                        raise ContributorError("feedback classification lacks evidence")
                    if plan.action == "needs_attention":
                        raise ContributorError(plan.reason)
                    if plan.action == "description":
                        if plan.repair is None:
                            raise ContributorError("description feedback lacks revised explanation")
                        self.prepare_description(task, plan.repair, revision_events or [], remote.body)
                        self.publish(self.store.get(task_id), deadline)
                        return
                else:
                    assessment = self.model(
                        Assessment,
                        "Assess this issue. Inspect code using read/search tools. Return unsuitable if uncertain.\n"
                        + learning_context + "\n"
                        + json.dumps(issue.model_dump(), ensure_ascii=False),
                        worker,
                        deadline,
                    )
                    self.store.update(task_id, assessment=assessment.model_dump())
                    if (
                        not assessment.suitable
                        or not assessment.evidence
                        or not assessment.reproduction
                    ):
                        self.store.update(task_id, "skipped", reason=assessment.reason)
                        return
                    regression = self.model(
                        Regression,
                        f"Produce one NEW regression. Use pytest at {path} for Python, "
                        f"or use node:test and node:assert at {destinations['javascript']} for JavaScript. "
                        f"Choose the matching language and destination from {destinations}. "
                        f"For C, C++ and Rust use this format. {NATIVE_TEST_FORMAT}\n"
                        "The assertion must fail on the original code. "
                        "Preserve source, environment, harness and configuration.\n"
                        + learning_context + "\n"
                        + json.dumps(
                            {"issue": issue.model_dump(), "assessment": assessment.model_dump()},
                            ensure_ascii=False,
                        ),
                        worker,
                        deadline,
                    )
                    path = destinations[regression.language]
                    if path in base:
                        raise ContributorError("reserved regression path already exists upstream")
                    check_regression(regression.content, path=path)
                    regression_content = regression.content
                    worker.apply({path: regression_content})
                    red = worker.command(regression_argv(path))
                    report.commands.append(red)
                    check_regression_result(worker, red, expect_failure=True)
                feedback = [event.model_dump() for event in revision_events or []]
                repair = self.model(
                    Repair,
                    "Fix only this small functional bug in source covered by the selected regression. "
                    "Preserve tests and configuration. "
                    "Use repo_apply to edit and sandbox_exec to investigate in the offline container. "
                    "Write a concise factual summary (one or two sentences) and root cause (one sentence); "
                    "keep command logs and process assurances out of these fields. "
                    "If feedback cannot safely be addressed, make no changes and explain.\n"
                    + learning_context + "\n"
                    + json.dumps(
                        {
                            "issue": issue.model_dump(),
                            "regression_path": path,
                            "feedback": feedback,
                        },
                        ensure_ascii=False,
                    ),
                    worker,
                    deadline,
                    writable=True,
                )
                if (
                    not repair.summary.strip()
                    or not repair.root_cause.strip()
                    or not repair.evidence
                ):
                    raise ContributorError(
                        "repair lacks a root cause, summary or supporting evidence"
                    )
                final = worker.snapshot()
                if final.get(path) != regression_content:
                    raise ContributorError("agent changed the fixed regression test")
                changes, _, _ = validate_changes(base, final, path, self.config.limits)
                if revision and changes == task["data"]["changes"]:
                    raise ContributorError("review/CI feedback produced no new source changes")
            report = self.validate(repo, base, changes, path, sha, deadline)
            if not report.passed:
                raise ValidationFailure(report.failure, cause_info=report.error)
            self.store.update(
                task_id,
                "validated",
                base_sha=sha,
                base_branch=branch,
                regression_path=path,
                publication_kind="source",
                report=report.model_dump(),
                changes=changes,
                repair=repair.model_dump(),
                base_hashes=self.base_hashes(base, changes),
                pending_events=[e.id for e in revision_events or []],
                revisions=task["data"].get("revisions", 0) + int(revision),
            )
            self.publish(self.store.get(task_id), deadline)
        except RateLimited:
            raise
        except PublicationConflict as exc:
            self.store.transition(task_id, ("running", "revising", "validated", "publishing"),
                                  "needs_attention", reason=str(exc))
        except (ContributorError, OSError, ValueError) as exc:
            info = classify_error(exc)
            self.store.update(task_id, last_error=info.model_dump(mode="json"))
            if info.action == "pause":
                self.store.pause("authentication or quota blocked")
            if report is not None and not report.passed:
                report.failure = str(exc)
                if revision:
                    self.store.update(task_id, last_attempt_report=report.model_dump())
                else:
                    self.store.update(task_id, report=report.model_dump())
            current = self.store.get(task_id)
            if publication_recoverable(exc) and current["status"] in {"publishing", "validated"} and current["data"].get(
                "report", {}
            ).get("passed"):
                self.store.update(task_id, reason=str(exc), next_reconcile=time.time() + 600)
            else:
                self.store.transition(
                    task_id, ("running", "revising", "validated", "publishing"),
                    "needs_attention" if revision or current["status"] in {"validated", "publishing"}
                    else "failed", reason=str(exc),
                )

    @staticmethod
    def base_hashes(base: dict[str, str], changes: dict[str, str | None]) -> dict:
        return {
            p: hashlib.sha256(base[p].encode()).hexdigest() if p in base else None for p in changes
        }

    def ensure_patch_fits(self, base: dict[str, str], data: dict):
        if self.base_hashes(base, data["changes"]) != data["base_hashes"]:
            raise PublicationConflict(
                "upstream changed an affected file; patch needs a fresh diagnosis"
            )

    def body(self, task: dict) -> str:
        data = task["data"]
        if not data.get("report", {}).get("passed"):
            raise ContributorError("PR description requires independent validation")
        issue = Issue.model_validate(data["issue"])
        repair = Repair.model_validate(data["repair"])
        if (
            not repair.root_cause.strip() or not repair.summary.strip() or not repair.evidence
            or len(repair.root_cause) + len(repair.summary) > 2400
        ):
            raise ContributorError("PR explanation must be concise and supported by evidence")
        lines = [
            issue.pr_template.strip(),
            f"Fixes #{issue.number}",
            "",
            repair.root_cause.strip(),
            "",
            repair.summary.strip(),
            "",
            "Validation: the regression fails on the original code and passes with the fix; "
            "the configured test suite and checks pass.",
            "",
            "AI-assisted with Codex; independently tested by OSS Contributor.",
            f"<!-- oss-contributor:issue:{issue.number} -->",
        ]
        return "\n".join(lines).strip()

    def prepare_description(self, task: dict, repair: Repair, events: list, old_body: str):
        """Persist a description-only intent without changing the validated patch/report."""
        self.ensure_unpaused()
        self.ensure_task_scope(task)
        data = task["data"]
        if not data.get("pr") or not data.get("report", {}).get("passed"):
            raise ContributorError("description revision requires an existing verified PR")
        if not events or any(e.kind != "review" for e in events):
            raise ContributorError("description revision cannot address CI feedback")
        if data.get("revisions", 0) >= self.config.limits.revisions_per_pr:
            raise ContributorError("revision limit reached")
        candidate = {**task, "data": {**data, "repair": repair.model_dump()}}
        body = self.body(candidate)
        if body == old_body:
            raise ContributorError("description feedback produced no explanation change")
        self.store.update(
            task["id"], "validated", publication_kind="description",
            description_previous_body=old_body, description_body=body,
            pending_events=[e.id for e in events], repair=repair.model_dump(),
            revisions=data.get("revisions", 0) + 1,
        )

    def _publish_description(self, task: dict):
        data, ident = task["data"], task["id"]
        pr = data["pr"]
        remote = self.github.pr_state(task["repo"], pr["number"])
        if remote.state != "open" or remote.stop:
            self.store.update(
                ident, remote.state if remote.state != "open" else "stopped",
                reason="maintainer decision recorded",
            )
            return
        if remote.base_branch != data["base_branch"]:
            raise PublicationConflict("existing PR target branch changed")
        if remote.head_sha != pr["head_sha"]:
            raise PublicationConflict("PR Head changed before description update")
        pending = set(data["pending_events"])
        if any(e.id not in pending and not self.store.seen(ident, e.id)
               and not (e.kind == "review" and ACKNOWLEDGEMENT.fullmatch(e.body)) for e in remote.events):
            raise PublicationConflict("new feedback arrived during description revision")
        if remote.waiting:
            raise PublicationConflict("CI must settle before description update: " + remote.waiting)
        if not self.store.transition(ident, ("validated", "publishing"), "publishing"):
            raise PublicationConflict("task changed before description publication")
        self.ensure_unpaused()
        self.github.update_pr_body(
            task["repo"], pr["number"], data["description_body"], pr["head_sha"],
            data["description_previous_body"],
        )
        self.store.mark_seen(ident, data["pending_events"])
        self.learning.export_best_effort()
        self.store.transition(ident, ("publishing",), "open", reason="", waiting="", publication_kind="source")

    def publish(self, task: dict, deadline: float):
        previous = self.github.before_write if isinstance(self.github, GitHub) else None
        def before_write():
            self.ensure_unpaused()
            current = self.store.get(task["id"])
            self.ensure_task_scope(current)
            if current["status"] not in {"validated", "publishing", "open"}:
                raise PublicationConflict("task stopped before external write")
        if isinstance(self.github, GitHub):
            self.github.before_write = before_write
        try:
            with self.github.bounded(deadline) if isinstance(self.github, GitHub) else nullcontext():
                self._publish(task, deadline)
        finally:
            if isinstance(self.github, GitHub):
                self.github.before_write = previous

    def _publish(self, task: dict, deadline: float):
        self.ensure_unpaused()
        # Callers may retain a snapshot from before a stop or an observer update.
        task = self.store.get(task["id"])
        self.ensure_task_scope(task)
        if task["status"] in {"stopped", "closed", "merged", "failed", "skipped", "needs_attention"}:
            raise PublicationConflict("task is no longer eligible for publication")
        repo = self.config.repository(task["repo"])
        if repo is None:
            raise PublicationConflict("publication denied: repository removed from allowlist")
        data, task_id = task["data"], task["id"]
        if (
            not data.get("pr")
            and not data.get("publication_reserved")
            and not self.publication_available(task)
        ):
            self.store.update(
                task_id,
                "validated",
                reason="publication limit reached for this request" if data.get("extra_request") else "daily publication limit reached",
                next_reconcile=time.time() + 600,
            )
            return
        if not data.get("report", {}).get("passed"):
            raise ContributorError("publication requires independent validation")
        fresh = self.github.issue(task["repo"], task["issue"])
        own_url = (data.get("pr") or {}).get("url")
        if own_url:
            fresh.conflicts = [c for c in fresh.conflicts if own_url not in c]
        # A PR may already exist after a create-before-save interruption.
        branch_name = f"oss-contributor/issue-{task['issue']}"
        remote = self.github.find_pr(task["repo"], branch_name)
        extra_reserved = bool(data.get("extra_request")) and self.store.has_extra_reservation(task_id)
        if remote and data.get("extra_request") and not own_url and not extra_reserved:
            raise PublicationConflict("existing PR predates this extra request; cannot count it as a new PR")
        reviewed = data.get("reviewed_revision")
        if reviewed:
            if (reviewed["digest"] != self.config.reviewed_revision_sha256 or not remote
                    or remote["number"] != data["pr"]["number"] or reviewed["old_head"] != data["pr"]["head_sha"]):
                raise PublicationConflict("reviewed publication authorization or PR identity changed")
        if remote and remote["state"] != "open":
            if extra_reserved and not own_url:
                observed = self.github.pr_state(task["repo"], remote["number"])
                if observed.base_branch != data.get("base_branch") or observed.state not in {"merged", "closed"}:
                    raise PublicationConflict("unable to confirm terminal PR identity during extra request recovery")
                self.store.update(task_id, observed.state, pr={
                    "number": observed.number, "url": observed.url, "head_sha": observed.head_sha,
                }, reason="terminal PR confirmed after interrupted publication")
                return
            self.store.update(
                task_id, "closed", reason="existing PR was closed; no replacement will be created"
            )
            return
        if remote and (data.get("publication_reserved") or extra_reserved):
            fresh.conflicts = [c for c in fresh.conflicts if remote["html_url"] not in c]
        if not data.get("base_branch"):
            raise PublicationConflict("validated task has no recorded target branch")
        base_branch, latest_sha = self.repair_base(
            fresh, repo, expected=data["base_branch"], new_issue=not data.get("pr")
        )
        if reviewed and latest_sha != data["base_sha"]:
            raise PublicationConflict("reviewed revision base advanced before publication")
        if remote and remote["base"]["ref"] != base_branch:
            raise PublicationConflict("existing PR target branch changed")
        expectation_edit = self.config.expectation_edit_for(
            task["repo"], task["issue"], (data.get("pr") or {}).get("number"),
        )
        if (expectation_edit.model_dump() if expectation_edit else None) != data.get("test_expectation_edit"):
            raise PublicationConflict("existing test authorization changed since verification")
        placement = self.config.placement_for(task["repo"], task["issue"], (data.get("pr") or {}).get("number"))
        if (placement.model_dump() if placement else None) != data.get("regression_placement"):
            raise PublicationConflict("embedded regression authorization changed since verification")
        expected_digest = self.validation_digest(
            repo, data["base_sha"], data["changes"], data["regression_path"],
            expectation_edit=expectation_edit,
            regression_placement=placement,
        )
        if data.get("publication_kind") == "description":
            if (data["report"].get("base_sha") != data["base_sha"]
                or data["report"].get("evidence_digest") != expected_digest):
                raise PublicationConflict("description update requires matching validation evidence")
            self._publish_description(task)
            return
        if (latest_sha != data["base_sha"]
            or data["report"].get("base_sha") != data["base_sha"]
            or data["report"].get("evidence_digest") != expected_digest):
            latest = self.github.snapshot(task["repo"], latest_sha)
            self.ensure_patch_fits(latest, data)
            report = self.validate(
                repo, latest, data["changes"], data["regression_path"], latest_sha, deadline,
                expectation_edit=expectation_edit,
                regression_placement=placement,
            )
            if not report.passed:
                self.store.update(task_id, last_attempt_report=report.model_dump())
                raise PublicationConflict(
                    "patch failed verification on updated upstream: " + report.failure
                )
            self.store.update(
                task_id,
                base_sha=latest_sha,
                base_branch=base_branch,
                base_hashes=self.base_hashes(latest, data["changes"]),
                report=report.model_dump(),
            )
            task = self.store.get(task_id)
            data = task["data"]
            if self.github.base(task["repo"], base_branch)[1] != latest_sha:
                raise ContributorError("upstream advanced again during verification")
        publication_day = self.store.day()
        if request_id := data.get("extra_request"):
            if not data.get("pr") and not self.store.reserve_extra_publication(request_id, task_id):
                raise PublicationConflict("extra request publication slots are all reserved")
        elif (
            not data.get("pr")
            and not remote
            and data.get("publication_reserved") != publication_day
        ):
            if not self.store.reserve("publications", day=publication_day):
                self.store.update(
                    task_id,
                    "validated",
                    reason="daily publication limit reached",
                    next_reconcile=time.time() + 600,
                )
                return
            self.store.update(task_id, publication_reserved=publication_day)
        if data.get("pr"):
            current = self.github.pr_state(task["repo"], data["pr"]["number"])
            if current.state != "open" or current.stop:
                self.store.update(
                    task_id, current.state if current.state != "open" else "stopped",
                    reason="maintainer decision recorded before publication",
                )
                return
            if current.base_branch != base_branch:
                raise PublicationConflict("existing PR target branch changed")
            pushed = reviewed and current.head_sha == reviewed.get("prepared_head")
            if reviewed:
                if current.body != reviewed["old_body"] and not (pushed and current.body == reviewed["body"]):
                    raise PublicationConflict("PR description changed before reviewed publication")
                if not pushed and not any(
                    e.id == reviewed["event"] and e.commit_sha == reviewed["old_head"]
                    and e.review_state == "CHANGES_REQUESTED" and sha256(e.body) == reviewed["review_hash"]
                    for e in current.events
                ):
                    raise PublicationConflict("maintainer review changed before publication")
            if current.head_sha != data["pr"]["head_sha"] and not pushed:
                raise PublicationConflict("PR Head changed before revision publication")
            assigned = set(data.get("pending_events", []))
            if any(e.id not in assigned and not self.store.seen(task_id, e.id)
                   and not (e.kind == "review" and ACKNOWLEDGEMENT.fullmatch(e.body)) for e in current.events):
                raise PublicationConflict("new feedback arrived before revision publication")
            if current.waiting and not pushed:
                raise PublicationConflict("CI evidence changed before revision publication: " + current.waiting)
        if not self.store.transition(task_id, ("validated", "publishing", "open"),
                                     "publishing", publication_branch=branch_name):
            raise PublicationConflict("task changed before publication")
        self.ensure_unpaused()
        if self.store.get(task_id)["status"] != "publishing":
            raise PublicationConflict("task stopped before publication")
        def record_commit(sha: str):
            self.store.update(task_id, reviewed_revision={**reviewed, "prepared_head": sha})

        options = ({"expected_pr": data["pr"]["number"], "expected_body": reviewed["old_body"],
                    "record_commit": record_commit, "expected_ref": current.head_sha} if reviewed else {})
        result = self.github.publish(
            task["repo"],
            base_branch,
            latest_sha,
            data["changes"],
            branch_name,
            f"fix: {fresh.title}"[:200],
            reviewed["body"] if reviewed else self.body(task),
            previous_head=(data.get("pr") or {}).get("head_sha"),
            **options,
        )
        completed = ({"completed_reviewed_revision": reviewed["digest"], "reviewed_revision": None,
                      "github_notification_pending": False} if reviewed else {})
        if not self.store.transition(task_id, ("publishing",), "open", pr=result, reason="", waiting="", **completed):
            # An already-issued remote write may complete after a stop. Retain its result,
            # without reopening the locally terminal task.
            self.store.update(task_id, pr=result)
        elif reviewed:
            self.store.notify(f"reviewed:{reviewed['digest']}", kind="pr_updated", task=task_id, **result)
        self.store.mark_seen(task_id, data.get("pending_events", []))
        self.learning.export_best_effort()

    def recover(self, task_ids: set[int] | None = None):
        if self.store.meta("paused") or time.time() < float(self.store.meta("github_retry_after", "0")):
            return
        if task_ids is None:
            scope = json.loads(
                self.store.meta("desktop_scope", '{"mode":"autopilot","targets":[]}')
            )
            if scope["mode"] == "monitor":
                task_ids = {target["task"] for target in scope["targets"]}
        for task in self.store.tasks(("running", "revising")):
            if task_ids is not None and task["id"] not in task_ids:
                continue
            self.store.update(
                task["id"],
                "needs_attention" if task["data"].get("pr") else "failed",
                reason="interrupted before independent verification; not automatically retried",
            )
        for task in self.store.tasks(("publishing", "validated")):
            if task_ids is not None and task["id"] not in task_ids:
                continue
            if self.store.meta("paused"):
                return
            if time.time() < task["data"].get("next_reconcile", 0):
                continue
            now = time.time()
            data = task["data"]
            started = data.get("reconcile_started", now)
            attempts = data.get("reconcile_attempts", 0)
            if (attempts >= self.config.limits.publication_recovery_attempts
                or now - started >= self.config.limits.publication_recovery_seconds):
                reason = "publication recovery limit reached; reconcile external effects before resuming"
                self.store.transition(task["id"], ("validated", "publishing"),
                                      "needs_attention", reason=reason)
                self.store.notify(f"recovery-limit:{task['id']}", kind="needs_attention",
                                  task=task["id"], reason=reason)
                continue
            # Waiting for a daily allowance does not consume a recovery attempt.
            if (not data.get("pr") and not data.get("publication_reserved")
                and not self.publication_available(task)):
                continue
            # Persist before external operations, including retries whose response is lost.
            self.store.update(task["id"], reconcile_started=started,
                              reconcile_attempts=attempts + 1)
            try:
                self.publish(task, time.monotonic() + self.config.limits.task_seconds)
            except RateLimited:
                raise
            except PublicationConflict as exc:
                self.store.transition(task["id"], ("validated", "publishing"),
                                      "needs_attention", reason=str(exc))
            except (ContributorError, OSError, ValueError) as exc:
                info = classify_error(exc)
                self.store.update(task["id"], last_error=info.model_dump(mode="json"))
                if not publication_recoverable(exc):
                    self.store.transition(task["id"], ("validated", "publishing"),
                                          "needs_attention", reason=str(exc))
                    self.store.notify(f"publication-error:{task['id']}", kind="needs_attention",
                                      task=task["id"], error=info.model_dump(mode="json"))
                    if info.action == "pause":
                        self.store.pause("authentication or quota blocked")
                    continue
                # Preserve publication intent so a transient failure can reconcile next time.
                self.store.update(task["id"], reason=str(exc),
                                  next_reconcile=time.time() + min(3600, 600 * 2 ** min(attempts, 3)))

    def review_outside_scope(self, task_id: int, events: list | None) -> bool:
        if any(security_repair_text(event.body) for event in events or ()):
            self.store.update(task_id, "needs_attention", reason="review requests work outside the functional repair scope")
            return True
        return False

    def watch(self):
        scope = json.loads(self.store.meta("desktop_scope", '{"mode":"autopilot","targets":[]}'))
        allowed = (
            {target["task"] for target in scope["targets"]} if scope["mode"] == "monitor" else None
        )
        for task in self.store.tasks(("open", "needs_attention", "stopped")):
            if allowed is not None and task["id"] not in allowed:
                continue
            self.ensure_task_scope(task)
            pr = task["data"].get("pr")
            if not pr:
                continue
            remote = self.github.pr_state(task["repo"], pr["number"])
            self.learning.observe(task, remote)
            if remote.state != "open":
                self.store.update(task["id"], remote.state, reason="maintainer decision recorded")
                continue
            if remote.stop:
                self.store.update(task["id"], "stopped", reason="maintainer requested stopping")
                continue
            if remote.head_sha != pr["head_sha"]:
                self.store.update(
                    task["id"], "needs_attention", reason="PR branch changed outside this agent"
                )
                continue
            if task["status"] in {"needs_attention", "stopped"}:
                continue
            unseen = [e for e in remote.events if not self.store.seen(task["id"], e.id)]
            self.store.update(task["id"], waiting=remote.waiting)
            if not unseen or remote.waiting or self.store.meta("paused"):
                continue
            self.process(task, unseen)
        self.store.set_meta("last_watch", str(time.time()))

    def once(self):
        if self.store.meta("paused"):
            return
        if (
            json.loads(self.store.meta("desktop_scope", '{"mode":"autopilot"}'))["mode"]
            == "monitor"
        ):
            return
        # An asynchronous native repair holds the serial model slot across CLI calls.
        if self.store.desktop_jobs():
            return
        try:
            if self.cleanup_needed and (self.config.repositories or self.config.discovery.auto_admit):
                DockerSandbox.cleanup_owner(self.owner)
                self.cleanup_needed = False
            if time.time() < float(self.store.meta("github_retry_after", "0")):
                return
            self.recover()
            now = time.time()
            if (
                now - float(self.store.meta("last_watch", "0"))
                >= self.config.discovery.watch_seconds
            ):
                self.watch()
            if self.discovery_due(now):
                self.discover()
            for task in self.selector.queue(persist=True):
                if not task["selection"]["ready"]:
                    continue
                if self.store.meta("paused"):
                    break
                self.process(task)
        except RateLimited as exc:
            self.store.set_meta("github_retry_after", str(time.time() + exc.seconds))
            self.store.event(None, "github_backoff", {"seconds": exc.seconds})
