"""Ticket-bound native worker toolbox; host permissions remain an App boundary."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .config import Config, RegressionPlacement, Repository, TestExpectationEdit
from .errors import (
    Cancelled,
    ErrorInfo,
    FatalOperationError,
    InvalidArguments,
    PermissionDenied,
    classify_error,
)
from .github import GitHub
from .process import ContributorError
from .regression_paths import check_ticket_native_edits, ticket_regression_paths
from .retries import RetryPolicy, retry_read
from .safety import MAX_FILE, PROTECTED, check_regression, embedded_test, is_test, safe_path
from .sandbox import DockerSandbox
from .store import Store
from .tool_guard import ToolGuard, ToolPolicy, ToolState, fingerprint


class WorkerTools:
    """Use install(), tool(name, arguments), and snapshot() inside a with block.

    Repository bytes come from the pinned host adapter, execution from DockerSandbox.
    Dependency injection exists for trusted tests, never in a worker task bundle.
    """

    def __init__(self, job_path: Path | str, *, github=None, sandbox_factory=None):
        path = Path(job_path)
        if path.is_symlink() or path.name != "job.json" or path.parent.parent.name != "jobs":
            raise ContributorError("worker toolbox requires the assigned job.json path")
        self.ticket = path.parent.name
        self.store = Store(Config(state_dir=path.parent.parent.parent))
        self.github = github if github is not None else GitHub()
        self.factory = sandbox_factory
        self.box: Any = None
        self.pristine_test: str | None = None
        self.workspace = fingerprint({})

    @staticmethod
    def _worker_expires(job: dict) -> float:
        return min(job["expires"], job["data"].get("worker_expires", job["expires"]))

    def _bookkeeping_lock(self):
        job = self.store.desktop_job(self.ticket)
        expires = self._worker_expires(job)
        return self.store.lock(wait_seconds=max(0, expires - time.time()))

    def _job(self) -> dict:
        job = self.store.desktop_job(self.ticket)
        task = self.store.get(job["task"])
        scope = json.loads(self.store.meta("desktop_scope", '{"mode":"autopilot"}'))
        identity = {"task": task["id"], "repo": task["repo"], "issue": task["issue"],
                    "pr": (task["data"].get("pr") or {}).get("number")}
        if scope["mode"] == "monitor" and identity not in scope["targets"]:
            raise PermissionDenied("worker tool ticket is outside the persisted monitor scope")
        if (self.store.meta("paused") or job["state"] != "attached"
            or job["data"].get("thread_stopped") or time.time() >= self._worker_expires(job)
            or task["status"] != "desktop_running"):
            raise Cancelled("worker tool ticket is not running")
        if "tool_policy" not in job["data"]:
            raise ContributorError("legacy job has no tool monitoring policy")
        return job

    def _guard(self, job: dict) -> ToolGuard:
        def save(state):
            current = self.store.desktop_job(self.ticket)
            current["data"]["tool_activity"] = state.model_dump()
            if state.blocked:
                if current["state"] not in {"complete", "failed"}:
                    current["state"] = "cancelling"
                current["data"]["stop_reason"] = state.blocked
                self.store.notify(f"tool-limit:{self.ticket}", kind="needs_attention",
                                  task=current["task"], reason=state.blocked)
            self.store.save_desktop_job(current)

        return ToolGuard(ToolPolicy.model_validate(job["data"]["tool_policy"]),
                         ToolState.model_validate(job["data"].get("tool_activity", {})), save)

    def _run(self, name: str, arguments, operation):
        job = self._job()
        policy = RetryPolicy.model_validate(job["data"].get(
            "retry_policy", {"max_attempts": 1, "max_retries": 0},
        ))

        safe = name in {"repo_list", "repo_read", "repo_search", "repo_snapshot"}
        # Waiting for the shared controller lock is bounded by the worker lease.
        # Only repository I/O and retry delays consume the shorter safe-read window.
        worker_deadline = time.monotonic() + max(0, self._worker_expires(job) - time.time())
        accounting_seconds = 0.0

        @contextmanager
        def accounting_lock():
            nonlocal accounting_seconds
            started = time.monotonic()
            try:
                with self._bookkeeping_lock():
                    yield
            finally:
                accounting_seconds += time.monotonic() - started

        def read_clock():
            return time.monotonic() - accounting_seconds

        def attempt(end):
            def execute():
                box = self.box
                if safe and box is not None:
                    box.read_deadline = min(worker_deadline, end + accounting_seconds)
                try:
                    return operation()
                finally:
                    if safe and box is not None:
                        box.read_deadline = None

            return self._run_once(name, arguments, execute, accounting_lock)

        try:
            return retry_read(attempt, safe=safe,
                              policy=policy, reserve=lambda: self._reserve_retry(policy, accounting_lock),
                              deadline=worker_deadline,
                              check=self._job, on_error=lambda info: self._remember_error(info, accounting_lock),
                              clock=read_clock)
        except FatalOperationError as exc:
            with self._bookkeeping_lock():
                current = self.store.desktop_job(self.ticket)
                if current["state"] not in {"complete", "failed"}:
                    current["state"] = "cancelling"
                    current["data"]["stop_reason"] = str(exc)
                current["data"]["last_error"] = classify_error(exc).model_dump(mode="json")
                self.store.save_desktop_job(current)
                self.store.notify(f"worker-error:{self.ticket}", kind="needs_attention",
                                  task=current["task"], error=classify_error(exc).model_dump(mode="json"))
            raise

    def _remember_error(self, info: ErrorInfo, accounting_lock=None):
        with (accounting_lock or self._bookkeeping_lock)():
            self._guard(self.store.desktop_job(self.ticket)).record_error(info)
            if info.action == "pause":
                self.store.pause("worker authentication or quota blocked")
            if info.retry_after_seconds is not None:
                self.store.set_meta("github_retry_after", str(time.time() + info.retry_after_seconds))

    def _reserve_retry(self, policy: RetryPolicy, accounting_lock=None):
        with (accounting_lock or self._bookkeeping_lock)():
            return self._guard(self._job()).reserve_retry(policy)

    def _run_once(self, name: str, arguments, operation, accounting_lock):
        with accounting_lock():
            self._guard(self._job()).begin(name, arguments, self.workspace)
        try:
            result = operation()
        except (ContributorError, ValueError, TypeError, OSError):
            self._finish(name, None, False, accounting_lock)
            raise
        self._finish(name, result, True, accounting_lock)
        self._job()  # A successful read may have waited for bookkeeping past a pause or expiry.
        return result

    def _finish(self, name: str, result, success: bool, accounting_lock):
        # Read-only tools cannot change the workspace; mutating calls get a real snapshot.
        if self.box is not None and name in {
            "workspace_open", "repo_apply", "regression_write", "sandbox_exec", "repo_install",
            "repo_restore_prior", "regression_embed",
        }:
            try:
                self.workspace = fingerprint(self.box.snapshot())
            except (ContributorError, ValueError, TypeError, OSError):
                with self._bookkeeping_lock():
                    self._guard(self.store.desktop_job(self.ticket)).stop(
                        "tool guard: workspace observation unavailable"
                    )
        with accounting_lock():
            job = self.store.desktop_job(self.ticket)
            guard = self._guard(job)
            if guard.state.blocked:
                guard.stop(guard.state.blocked)
            guard.finish(name, result, success, self.workspace)

    def __enter__(self):
        try:
            # The App can start a chat while its coordinator is still attaching it.
            while True:
                job = self.store.desktop_job(self.ticket)
                if job["state"] != "dispatching" or self.store.meta("paused"):
                    break
                remaining = self._worker_expires(job) - time.time()
                if remaining <= 0 or job["data"].get("thread_stopped"):
                    break
                time.sleep(min(0.25, remaining))
            def open_workspace():
                job = self._job()
                repo = Repository.model_validate(job["data"]["repository"])
                deadline = time.monotonic() + max(0, self._worker_expires(job) - time.time())
                if isinstance(self.github, GitHub):
                    self.github.retry_policy = RetryPolicy.model_validate(job["data"].get(
                        "retry_policy", {"max_attempts": 1, "max_retries": 0},
                    ))
                    self.github.reserve_retry = lambda: self._reserve_retry(self.github.retry_policy)
                    self.github.before_read = self._job
                    self.github.on_error = self._remember_error
                    with self.github.bounded(deadline):
                        files = self.github.snapshot(repo.name, job["data"]["base_sha"])
                else:
                    files = self.github.snapshot(repo.name, job["data"]["base_sha"])
                if job["data"].get("regression_placement"):
                    self.pristine_test = files[job["data"]["test_expectation_edit"]["path"]]
                if self.factory is None:
                    self.box = DockerSandbox(
                        repo, files, deadline, host_proxy_port=job["data"].get("pypi_host_proxy_port"),
                    )
                else:
                    self.box = self.factory(repo, files, deadline)
                self.box.__enter__()
                return None

            self._run("workspace_open", {}, open_workspace)
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *args):
        try:
            if self.box is not None:
                self.box.__exit__(*args)
        finally:
            self.store.close()

    def install(self):
        return self._run("repo_install", {}, lambda: self.box.install())

    def snapshot(self):
        return self.tool("repo_snapshot", {})

    def tool(self, name: str, arguments: dict):
        def execute():
            if not isinstance(arguments, dict):
                raise InvalidArguments("tool arguments must be an object")
            if name == "repo_snapshot" and arguments == {}:
                return self.box.snapshot()
            if name == "repo_restore_prior" and arguments == {}:
                return self.box.apply(self._job()["data"]["prior_changes"])
            if name == "regression_embed" and set(arguments) == {"content", "original"}:
                job = self._job()["data"]
                if not job.get("regression_placement") or self.pristine_test is None:
                    raise PermissionDenied("no embedded regression is authorized")
                edit = TestExpectationEdit.model_validate(job["test_expectation_edit"])
                placement = RegressionPlacement.model_validate(job["regression_placement"])
                content, original = arguments["content"], arguments["original"]
                if not isinstance(content, str) or len(content.encode()) > MAX_FILE or not isinstance(original, bool):
                    raise InvalidArguments("invalid embedded regression content or mode")
                safe_path(edit.path)
                if PROTECTED.search(edit.path) or not is_test(edit.path):
                    raise PermissionDenied("embedded regression path is protected or not a test")
                red_test = embedded_test(self.pristine_test, content, edit, placement)
                changes: dict[str, str | None] = {edit.path: red_test if original else content}
                if job["regression_path"] in self.box.bridge("list"):
                    changes[job["regression_path"]] = None
                return self.box.apply(changes)
            if name == "regression_write" and set(arguments) in ({"content"}, {"content", "path"}):
                job = self._job()["data"]
                if job.get("regression_placement"):
                    raise PermissionDenied("this revision uses an embedded regression")
                content = arguments["content"]
                if not isinstance(content, str) or len(content.encode()) > MAX_FILE:
                    raise InvalidArguments("invalid regression content")
                allowed_paths = ticket_regression_paths(job)
                path = arguments.get("path", job["regression_path"])
                if path not in allowed_paths or path in self.box.files:
                    raise PermissionDenied("regression path is not reserved for this ticket")
                if "corrected_regression" in job and content != job["corrected_regression"]:
                    raise PermissionDenied("operator-corrected regression must remain unchanged")
                check_regression(content, path=path)
                workspace = self.box.snapshot()
                if any(candidate != path and candidate in workspace and candidate not in self.box.files
                       for candidate in allowed_paths):
                    raise PermissionDenied("only one reserved regression may be written")
                previous = workspace.get(path)
                prior = job["prior_changes"].get(path)
                if (previous is not None and previous != content) or (prior and prior != content):
                    raise PermissionDenied("original regression must remain unchanged")
                return self.box.apply({path: content})
            if name in {"repo_snapshot", "repo_restore_prior", "regression_write", "regression_embed"}:
                raise InvalidArguments("invalid arguments for worker tool")
            if name not in {"repo_list", "repo_read", "repo_search", "repo_apply", "sandbox_exec"}:
                raise PermissionDenied("tool not in native worker allowlist")
            if name == "repo_apply" and isinstance(arguments.get("changes"), dict):
                check_ticket_native_edits(ticket_regression_paths(self._job()["data"]), arguments["changes"])
            return self.box.tool(name, arguments, writable=True)

        return self._run(name, arguments, execute)
