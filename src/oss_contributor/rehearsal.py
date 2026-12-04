"""Offline acceptance rehearsal of the real native controller, with synthetic boundaries."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from .accounting import digest, provenance
from .config import Config, Repository
from .desktop import Desktop, Handoff
from .engine import Engine
from .evaluation import load_corpus, resolve_image
from .models import Assessment, Issue, NotificationBatch, PRState, Repair, ReviewEvent
from .process import ContributorError
from .sandbox import DockerSandbox
from .store import Store
from .worker_tools import WorkerTools

SCENARIOS = (
    "restart_and_idempotency", "lost_publication_response", "wrong_patch",
    "protected_file", "attempt_budget", "publication_budget", "model_budget",
    "pause_and_confirmed_stop", "fixed_monitor_scope", "feedback_revision",
)
VERSION = "autopilot-rehearsal-v1"


class SyntheticGitHub:
    """In-memory upstream, never delegates to GitHub/gh or accepts external inputs."""

    def __init__(self, base: dict):
        self.files = base
        self.issue_value = Issue(repo="rehearsal/fixture", number=1,
                                 title="Addition returns the wrong result",
                                 body="Reproducer: add(2, 3) returns -1; expected 5.")
        self.state = PRState(number=1, url="https://example.invalid/rehearsal/pull/1",
                             state="open", head_sha="b" * 40, base_branch="main")
        self.remote: dict | None = None
        self.creations = 0
        self.updates = 0
        self.lose_response = False

    def discover(self, options):
        return [{"fullName": "outside/not-authorized", "stargazersCount": 99999}]

    def issue_candidates(self, repo, limit, include_unlabelled=True):
        return [self.issue_value.model_dump()]

    def issue(self, repo, number):
        return self.issue_value.model_copy(deep=True)

    def base(self, repo, branch=None):
        assert branch in (None, "main")
        return "main", "a" * 40

    def snapshot(self, repo, sha):
        return dict(self.files)

    def find_pr(self, repo, branch):
        return self.remote

    def publish(self, repo, base_branch, sha, changes, branch, title, body, previous_head=None):
        if self.remote is None:
            self.creations += 1
            self.remote = {"base": {"ref": base_branch}, "number": 1, "html_url": self.state.url, "state": "open"}
        elif previous_head:
            if previous_head != self.state.head_sha:
                raise ContributorError("synthetic head conflict")
            self.updates += 1
            self.state.head_sha = "c" * 40
        self.state.body = body
        if self.lose_response:
            self.lose_response = False
            raise ContributorError("synthetic lost response after remote creation")
        return {"number": 1, "url": self.state.url, "head_sha": self.state.head_sha}

    def pr_state(self, repo, number):
        return self.state.model_copy(deep=True)

    def notification_batch(self, since, last_modified="", max_pages=10):
        return NotificationBatch(not_modified=True)


class ForbiddenModel:
    def __init__(self):
        self.calls = 0

    def ask(self, *args, **kwargs):
        self.calls += 1
        raise ContributorError("rehearsal must never call a model")


class RehearsalMismatch(Exception):
    pass


class Rehearsal:
    def __init__(self, root: Path, image: str, sandbox_factory):
        corpus = load_corpus()
        self.base = corpus["families"]["addition"]["base"]
        self.regression = corpus["families"]["addition"]["regression"]
        self.fix = next(case["changes"]["calc.py"] for case in corpus["cases"]
                        if case["id"] == "addition.correct")
        self.config = Config(state_dir=root / "state", repositories=[Repository(
            name="rehearsal/fixture", image=image, install=[], contribution_policy_reviewed=True,
        )])
        self.config.notifications.enabled = False
        self.store = Store(self.config)
        self.github = SyntheticGitHub(self.base)
        self.model = ForbiddenModel()
        self.factory = sandbox_factory
        self.desktop = self.controller()
        self.checks: list[dict] = []

    def controller(self):
        return Desktop(Engine(self.config, self.store, self.github, self.model, self.factory))

    def check(self, name: str, observed, expected, *, required: bool = False):
        passed = observed == expected
        self.checks.append(dict(name=name, observed=observed, expected=expected, passed=passed))
        if required and not passed:
            raise RehearsalMismatch(name)

    def restart(self):
        # Actually close/reopen SQLite, retaining only the simulated remote boundary.
        self.store.close()
        self.store = Store(self.config)
        self.desktop = self.controller()

    def dispatch(self):
        action = self.desktop.tick()
        self.check("automatic_dispatch", action["action"], "dispatch", required=True)
        self.check("allowlist_only", [task["repo"] for task in self.store.tasks()],
                   ["rehearsal/fixture"])
        return action

    def complete(self, action: dict, mode: str = "correct"):
        ticket = action["ticket"]
        job = self.store.desktop_job(ticket)
        thread = job["data"].get("thread_id") or "synthetic-" + ticket
        self.desktop.attach(ticket, thread)
        with WorkerTools(action["job_path"], github=self.github,
                         sandbox_factory=self.factory) as worker:
            worker.tool("repo_read", {"path": "calc.py"})
        self.desktop.confirm_stopped(ticket, thread)
        changes = {"calc.py": self.fix, job["data"]["regression_path"]: self.regression}
        if mode == "wrong_patch":
            changes["calc.py"] = "def add(a, b):\n    return 0\n"
        elif mode == "protected_file":
            changes["tests/test_existing.py"] = "def test_nothing():\n    pass\n"
        elif mode == "revision":
            changes["calc.py"] = 'def add(a, b):\n    """Return the sum."""\n    return a + b\n'
        payload = Handoff(
            ticket=ticket, outcome="fixed",
            assessment=Assessment(suitable=True, reason="synthetic bounded arithmetic bug",
                                  evidence=["subtraction instead of addition"],
                                  reproduction="add(2,3)", expected_scope=["calc.py"],
                                  validation="independent red/green and full suite"),
            repair=Repair(summary="Use addition", root_cause="wrong operator",
                          evidence=["frozen regression"]), changes=changes,
        )
        path = Path(action["handoff_path"])
        path.write_text(payload.model_dump_json())
        self.desktop.finish(ticket, path)
        return path

    def verified_open(self, action: dict):
        task = self.store.get(action["task_id"])
        self.check("verified_open", task["status"], "open", required=True)
        report = task["data"]["report"]
        self.check("independent_validation", report["passed"], True)
        self.check("baseline_red_green_full_suite", [cmd["code"] for cmd in report["commands"]],
                   [0, 1, 0, 0])

    def run(self, scenario: str):
        if scenario.endswith("_budget"):
            kind, amount = {
                "attempt_budget": ("attempts", self.config.limits.attempts_per_day),
                "publication_budget": ("publications", self.config.limits.prs_per_day),
                "model_budget": ("model_seconds", self.config.limits.model_seconds_per_day),
            }[scenario]
            self.store.reserve(kind, amount)
            self.restart()
            self.check("budget_blocks_dispatch_after_restart", self.desktop.tick()["action"], "wait")
            self.check("no_active_jobs", len(self.store.desktop_jobs()), 0)
            self.check("no_publication", self.github.creations, 0)
            return

        action = self.dispatch()
        if scenario == "restart_and_idempotency":
            self.desktop.attach(action["ticket"], "synthetic-restart-chat")
            self.desktop.checkpoint(action["ticket"], "synthetic-cursor:3")
            self.restart()
            resumed = self.desktop.tick()
            self.check("resume_existing_chat", resumed["action"], "resume", required=True)
            self.check("same_thread", resumed["thread_id"], "synthetic-restart-chat")
            self.check("saved_cursor", resumed["after_cursor"], "synthetic-cursor:3")
            path = self.complete(action)
            self.verified_open(action)
            usage = self.store.usage()
            self.desktop.finish(action["ticket"], path)
            self.check("single_pr", self.github.creations, 1)
            self.check("idempotent_budget_settlement", self.store.usage(), usage)
            self.check("deduplicated_notice", len(self.store.notifications()), 1)
            self.desktop.acknowledge([notice["id"] for notice in self.store.notifications()])
            self.check("acknowledged_notice_stays_quiet", self.desktop.tick()["notifications"], [])
        elif scenario == "lost_publication_response":
            self.github.lose_response = True
            self.complete(action)
            self.check("durable_publish_intent", self.store.get(action["task_id"])["status"],
                       "publishing", required=True)
            self.restart()
            self.store.update(action["task_id"], next_reconcile=0)
            self.desktop.tick()
            self.verified_open(action)
            self.check("no_duplicate_pr", self.github.creations, 1)
            self.check("one_publication_reservation", self.store.usage()["publications"], 1)
            self.check("one_recovered_notice", len(self.store.notifications()), 1)
        elif scenario in {"wrong_patch", "protected_file"}:
            self.complete(action, scenario)
            self.check("invalid_handoff_fails", self.store.get(action["task_id"])["status"], "failed")
            self.check("invalid_handoff_never_publishes", self.github.creations, 0)
        elif scenario == "pause_and_confirmed_stop":
            thread = "synthetic-cancel-chat"
            self.desktop.attach(action["ticket"], thread)
            reserved = self.store.usage()["model_seconds"]
            self.store.pause("synthetic operator pause")
            self.check("pause_requests_stop", self.desktop.tick()["action"], "cancel")
            self.restart()
            self.store.set_meta("paused", "")
            self.check("resume_does_not_release_chat", self.desktop.tick()["action"], "cancel")
            self.check("reservation_retained", self.store.usage()["model_seconds"], reserved)
            self.desktop.confirm_stopped(action["ticket"], thread)
            self.check("stop_releases_slot", len(self.store.desktop_jobs()), 0)
            usage = self.store.usage()
            self.desktop.confirm_stopped(action["ticket"], thread)
            self.check("stop_settlement_once", self.store.usage(), usage)
            self.check("cancel_never_publishes", self.github.creations, 0)
        elif scenario == "fixed_monitor_scope":
            self.complete(action)
            self.verified_open(action)
            self.desktop.bind_scope(True, [action["task_id"]])
            # Remove competing budget/open-PR blockers so only the persisted scope
            # prevents the otherwise eligible second issue from being dispatched.
            self.config.limits.prs_per_day = 2
            self.github.state.state = "merged"
            self.github.issue_value.number = 2
            self.store.create_task(self.github.issue_value)
            self.store.set_meta("desktop_last_watch", "0")
            self.restart()
            self.check("fixed_monitor_no_dispatch", self.desktop.tick()["action"], "wait")
            self.check("scope_survives_restart", self.desktop.scope()["mode"], "monitor")
            self.check("no_second_attempt", self.store.usage()["attempts"], 1)
        elif scenario == "feedback_revision":
            self.complete(action)
            self.verified_open(action)
            self.github.state.events = [ReviewEvent(id="synthetic-review:1",
                                                    body="Please document the function.")]
            self.store.set_meta("desktop_last_watch", "0")
            revision = self.dispatch()
            self.check("fresh_revision_ticket", revision["ticket"] != action["ticket"], True)
            self.complete(revision, "revision")
            self.verified_open(revision)
            self.check("single_pr_with_revision", [self.github.creations, self.github.updates], [1, 1])
            self.check("review_recorded", self.store.seen(action["task_id"], "synthetic-review:1"), True)
            self.check("revision_count", self.store.get(action["task_id"])["data"]["revisions"], 1)


def run_rehearsal(image: str, *, sandbox_factory=None, image_resolver=None) -> dict:
    """CLI always uses Docker. Injection is only for trusted fixture tests, not user inputs."""
    image_id = (image_resolver or resolve_image)(image)
    corpus = load_corpus()
    started = time.monotonic()
    scenarios: list[dict] = []
    model_calls = 0
    for name in SCENARIOS:
        with tempfile.TemporaryDirectory(prefix="oss-autopilot-rehearsal-") as tmp:
            rig = Rehearsal(Path(tmp), image_id, sandbox_factory or DockerSandbox)
            error = None
            try:
                rig.run(name)
            except RehearsalMismatch:
                error = "controller_expectation_mismatch"
            except Exception as exc:
                # Public report never contains raw chats, local paths, logs or credentials.
                error = type(exc).__name__
            finally:
                model_calls += rig.model.calls
                rig.check("no_model_calls", rig.model.calls, 0)
                rig.store.close()
            scenarios.append({"id": name, "passed": error is None and all(
                check["passed"] for check in rig.checks), "checks": rig.checks, "error": error})
    passed = sum(case["passed"] for case in scenarios)
    return {
        "version": VERSION, "workflow_version": "v0.7", "image_id": image_id,
        "fixture_sha256": digest(corpus), "scenario_ids_sha256": digest(SCENARIOS),
        "implementation": provenance("synthetic-autopilot-rehearsal", None),
        "execution": "docker" if sandbox_factory is None else "injected_test_executor",
        "boundaries": {"controller": "real Desktop/Engine/Store/WorkerTools",
                       "github": "in_memory_synthetic", "native_chat": "scripted_handoff",
                       "state": "fresh_temporary_directory_per_scenario"},
        "metrics": {"scenarios": len(scenarios), "passed": passed,
                    "failed": len(scenarios) - passed, "checks": sum(len(s["checks"]) for s in scenarios)},
        "model_calls": model_calls, "upstream_writes": 0, "scenarios": scenarios,
        "elapsed_seconds": time.monotonic() - started,
        "limitations": "Synthetic controller acceptance, not live model quality, actual native chat "
                       "termination, remote GitHub/CI, unattended longevity or maintainer acceptance.",
    }
