from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from conftest import BASE, FIX, REGRESSION
from typer.testing import CliRunner

from oss_contributor.cli import app
from oss_contributor.config import RegressionPlacement
from oss_contributor.config import TestExpectationEdit as ExpectationEdit
from oss_contributor.desktop import Desktop, Handoff, install_skill
from oss_contributor.models import Assessment, Repair, ReviewEvent
from oss_contributor.process import ContributorError, RateLimited
from oss_contributor.store import Store
from oss_contributor.worker_tools import WorkerTools


def handoff(action, **updates):
    values = dict(
        ticket=action["ticket"],
        outcome="fixed",
        assessment=Assessment(
            suitable=True,
            reason="bounded arithmetic bug",
            evidence=["positive operands subtract"],
            reproduction="add(2, 3)",
            expected_scope=["calc.py"],
            validation="full pytest suite",
        ),
        repair=Repair(
            summary="Use addition", root_cause="wrong operator", evidence=["real red/green test"]
        ),
        changes={"calc.py": FIX, "tests/test_oss_regression_1.py": REGRESSION},
    )
    values.update(updates)
    return Handoff(**values)


def complete(desktop, action, tmp_path, *, finish_options=None, **updates):
    thread_id = (
        desktop.store.desktop_job(action["ticket"])["data"].get("thread_id")
        or "native-" + action["ticket"]
    )
    desktop.attach(action["ticket"], thread_id)
    if (updates.get("outcome", "fixed") == "fixed"
        and not desktop.store.desktop_job(action["ticket"])["data"].get("thread_stopped")):
        monitored_read(desktop, action)
    desktop.confirm_stopped(action["ticket"], thread_id)
    path = Path(action["handoff_path"])
    path.write_text(handoff(action, **updates).model_dump_json())
    return desktop.finish(action["ticket"], path, **(finish_options or {})), path


def monitored_read(desktop, action):
    from conftest import FixtureSandbox

    with WorkerTools(action["job_path"], github=desktop.engine.github,
                     sandbox_factory=FixtureSandbox) as worker:
        worker.tool("repo_read", {"path": "calc.py"})


def test_automatic_discovery_dispatch_resume_and_verified_publication(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    assert action["action"] == "dispatch"
    assert "sandbox_exec returns a dictionary with code and output keys" in action["prompt"]
    assert "snapshot() returns the whole workspace" in action["prompt"]
    assert "only the verified changed files in Handoff.changes" in action["prompt"]
    assert rig[1].usage()["attempts"] == 1
    assert not rig[3].calls  # No CLI/App Server invocation anywhere in this path.
    assert desktop.tick()["ticket"] == action["ticket"]
    desktop.attach(action["ticket"], "native-chat-1")
    desktop.checkpoint(action["ticket"], "cursor:3")
    second = Store(rig[0])
    try:
        from conftest import FixtureSandbox

        from oss_contributor.engine import Engine

        recovered = Desktop(Engine(rig[0], second, rig[2], rig[3], FixtureSandbox)).tick()
        assert recovered["action"] == "resume"
        assert recovered["thread_id"] == "native-chat-1"
        assert recovered["after_cursor"] == "cursor:3"
    finally:
        second.close()
    result, path = complete(desktop, action, tmp_path)
    task = rig[1].get(action["task_id"])
    assert task["status"] == "open"
    assert [cmd["code"] for cmd in task["data"]["report"]["commands"]] == [0, 1, 0, 0]
    assert result["notifications"][0]["kind"] == "pr_created"
    assert not rig[1].desktop_jobs()
    assert rig[1].usage()["model_seconds"] < rig[0].limits.task_seconds
    desktop.finish(action["ticket"], path)
    assert len(rig[2].published) == 1
    assert len(rig[1].notifications()) == 1
    rig[1].acknowledge([result["notifications"][0]["id"]])
    assert not desktop.tick()["notifications"]


@pytest.mark.parametrize("revoke", [False, True])
def test_native_expectation_edit_remains_bound_through_publication(rig, tmp_path, revoke):
    config, store, github, _, engine = rig
    path = "tests/test_existing.py"
    edit = ExpectationEdit(
        repository="owner/demo", number=1, path=path, class_name="Previously",
        method="test_previous", replacement="test_current",
    )
    config.test_expectation_edit = edit
    assert config.expectation_edit_for("owner/other", 1) is None
    assert config.expectation_edit_for("owner/demo", 2) is None
    original = (
        "import unittest\nfrom calc import add\n\n"
        "class Previously(unittest.TestCase):\n"
        "    def test_previous(self):\n"
        "        self.assertEqual(add(2, 3), -1)\n"
    )
    github.files[path] = original
    desktop = Desktop(engine)
    action = desktop.tick()
    assert "Previously.test_previous" in action["prompt"]
    assert "test_current" in action["prompt"]
    if revoke:
        config.test_expectation_edit = None
    new_base = "c" * 40
    github.sha = new_base
    github.issue_value.default_sha = new_base
    changes = {
        **handoff(action).changes,
        path: original.replace("test_previous", "test_current").replace(", -1)", ", 5)"),
    }
    complete(desktop, action, tmp_path, changes=changes)
    task = store.get(action["task_id"])
    if revoke:
        assert not github.published
        assert "existing test authorization changed" in task["data"]["reason"]
    else:
        assert task["status"] == "open"
        assert task["data"]["base_sha"] == new_base
        assert [cmd["code"] for cmd in task["data"]["report"]["commands"]] == [0, 1, 0, 0]
        assert github.published[0]["changes"] == changes


def test_targeted_revision_can_move_regression_to_one_authorized_class(rig, tmp_path):
    config, store, github, _, engine = rig
    path = "tests/test_existing.py"
    standalone = "tests/test_oss_regression_1.py"
    original = (
        "import unittest\nfrom calc import add\n\n"
        "class Existing(unittest.TestCase):\n"
        "    def test_previous(self):\n"
        "        # Former behavior\n"
        "        self.assertEqual(add(2, 3), -1)\n"
        "\n    def test_other(self):\n"
        "        self.assertEqual(add(0, 0), 0)\n"
    )
    github.files[path] = original
    config.test_expectation_edit = ExpectationEdit(
        repository="owner/demo", number=1, path=path, class_name="Existing", method="test_previous",
    )
    desktop = Desktop(engine)
    action = desktop.tick()
    fixed_test = original.replace(", -1)", ", 5)")
    complete(desktop, action, tmp_path, changes={"calc.py": FIX, path: fixed_test, standalone: REGRESSION})
    task_id = action["task_id"]
    config.regression_placement = RegressionPlacement(
        repository="owner/demo", number=1, pull_request=8, methods=["test_add_positive"],
    )
    github.state.events = [ReviewEvent(id="review:move", body="Move the regression next to the existing test.")]
    revision = desktop.tick(monitor_only=True, task_id=task_id)
    assert revision["action"] == "dispatch"
    assert "test_add_positive" in revision["prompt"]
    embedded = fixed_test.replace(
        "\n    def test_other(self):",
        "\n    def test_add_positive(self):\n        self.assertEqual(add(2, 3), 5)\n\n    def test_other(self):",
    )
    from conftest import FixtureSandbox

    desktop.attach(revision["ticket"], "revision-native-thread")
    with WorkerTools(revision["job_path"], github=github, sandbox_factory=FixtureSandbox) as worker:
        worker.tool("repo_restore_prior", {})
        worker.tool("regression_embed", {"content": embedded, "original": True})
        assert standalone not in worker.snapshot()
        assert "add(2, 3), -1" in worker.snapshot()[path]
        worker.tool("regression_embed", {"content": embedded, "original": False})
    reviewed = tmp_path / "reviewed-test.py"
    reviewed.write_text(embedded.replace("        # Former behavior\n", ""))
    complete(desktop, revision, tmp_path, changes={"calc.py": FIX, path: embedded},
             finish_options={"retry_test_text": reviewed})
    task = store.get(task_id)
    assert task["status"] == "open"
    assert task["data"]["revisions"] == 1
    assert task["data"]["changes"] == {"calc.py": FIX, path: reviewed.read_text()}
    assert [cmd["code"] for cmd in task["data"]["report"]["commands"]] == [0, 1, 0, 0]
    assert desktop.scope()["mode"] == "autopilot"


@pytest.mark.parametrize("case", ["success", "head", "feedback", "existing", "regression", "source"])
def test_targeted_recovery_preserves_existing_tests_and_prior_fix(rig, tmp_path, case):
    config, store, github, _, engine = rig
    path = "tests/test_existing.py"
    original = (
        "from calc import add\n\n"
        "class TestExisting:\n"
        "    def test_anchor(self):\n"
        "        assert add(0, 0) == 0\n"
    )
    github.files[path] = original
    desktop = Desktop(engine)
    action = desktop.tick()
    complete(desktop, action, tmp_path)
    task_id = action["task_id"]
    github.state.events = [ReviewEvent(id="review:move", body="Move the regression into the existing class.")]
    blocked = desktop.tick(monitor_only=True, task_id=task_id)
    complete(desktop, blocked, tmp_path, outcome="needs_attention", changes={}, repair=None,
             reason="existing test file not authorized")

    anchor = ExpectationEdit(repository="owner/demo", number=1, path=path,
                             class_name="TestExisting", method="test_anchor")
    config.regression_placement = RegressionPlacement(
        repository="owner/demo", number=1, pull_request=8, methods=["test_add_positive"],
        unchanged_anchor=anchor,
    )
    assert config.expectation_edit_for("owner/demo", 1) is None
    assert config.expectation_edit_for("owner/demo", 1, 7) is None
    assert desktop.tick(monitor_only=True, task_id=task_id)["action"] == "wait"
    kwargs = dict(monitor_only=True, task_id=task_id, resume_placement_ticket=blocked["ticket"])
    if case == "head":
        github.state.head_sha = "7" * 40
        result = desktop.tick(**kwargs)
        assert result["action"] == "wait"
        assert any("readiness changed" in n.get("reason", "") for n in result["notifications"])
        return
    if case == "feedback":
        github.state.events.append(ReviewEvent(id="review:new", body="Also update the docs."))
        result = desktop.tick(**kwargs)
        assert result["action"] == "wait"
        assert any("feedback changed" in n.get("reason", "") for n in result["notifications"])
        return

    revision = desktop.tick(**kwargs)
    assert revision["action"] == "dispatch"
    assert "Preserve the existing test file byte-for-byte" in revision["prompt"]
    assert "authorizes updating only the literal expected values" not in revision["prompt"]
    migrated = original + "\n    def test_add_positive(self):\n        assert add(2, 3) == 5\n"
    if case == "existing":
        migrated = migrated.replace("add(0, 0) == 0", "add(0, 0) != 1")
    if case == "regression":
        migrated = migrated.replace("add(2, 3)", "add(1, 4)")
    source = FIX + "\n# extra source change\n" if case == "source" else FIX
    result, _ = complete(desktop, revision, tmp_path, changes={"calc.py": source, path: migrated})
    task = store.get(task_id)
    assert task["data"]["desktop_revision_attempts"] == 2
    if case == "success":
        assert result["reason"] == "open"
        assert task["data"]["changes"] == {"calc.py": FIX, path: migrated}
        assert [cmd["code"] for cmd in task["data"]["report"]["commands"]] == [0, 1, 0, 0]
        assert any(notice["kind"] == "pr_updated" for notice in result["notifications"])
    else:
        assert task["status"] == "needs_attention"
        assert not any(notice["kind"] == "pr_updated" for notice in result["notifications"])
    repeated = desktop.tick(**kwargs)
    assert repeated["action"] == "wait"
    assert any("not eligible" in n.get("reason", "") for n in repeated["notifications"])
    assert len(store.desktop_jobs(active_only=False)) == 3


def test_empty_allowlist_pause_and_monitor_only_do_not_select_issues(rig):
    desktop = Desktop(rig[4])
    assert desktop.tick(monitor_only=True)["action"] == "wait"
    assert not rig[1].tasks()
    rig[0].repositories.clear()
    assert desktop.tick()["action"] == "wait"
    rig[1].set_meta("paused", "operator paused")
    assert desktop.tick()["reason"] == "operator paused"
    assert not rig[1].tasks()


def test_standalone_worker_cannot_compete_with_an_active_native_job(rig):
    action = Desktop(rig[4]).tick()
    assert action["action"] == "dispatch"
    rig[4].once()
    assert not rig[3].calls
    assert len(rig[1].desktop_jobs()) == 1
    assert rig[1].get(action["task_id"])["status"] == "desktop_pending"


@pytest.mark.parametrize("kind", ["attempts", "publications", "model_seconds"])
def test_exhausted_budget_never_dispatches_or_invokes_cli_model(rig, kind):
    desktop = Desktop(rig[4])
    amount = {"attempts": 3, "publications": 1, "model_seconds": 7200}[kind]
    assert rig[1].reserve(kind, amount)
    assert desktop.tick()["action"] == "wait"
    assert not rig[1].desktop_jobs()
    assert not rig[3].calls


def test_conflicting_issue_is_skipped_before_native_budget(rig):
    rig[2].issue_value.conflicts = ["someone has an open fix"]
    assert Desktop(rig[4]).tick()["action"] == "wait"
    assert rig[1].usage()["attempts"] == 0
    assert rig[1].usage()["model_seconds"] == 0


def test_expired_chat_keeps_slot_until_termination_is_confirmed(rig):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    desktop.attach(action["ticket"], "native-chat-1")
    job = rig[1].desktop_job(action["ticket"])
    job["created"] = time.time() - job["data"]["reserved_seconds"] - 1
    job["expires"] = time.time() - 1
    rig[1].save_desktop_job(job)
    result = desktop.tick()
    assert result["action"] == "cancel"
    assert rig[1].desktop_jobs()[0]["state"] == "cancelling"
    rig[1].set_meta("paused", "")  # Resume cannot release an unconfirmed native chat.
    assert desktop.tick()["action"] == "cancel"
    assert rig[1].usage()["attempts"] == 1
    assert rig[1].usage()["model_seconds"] == job["data"]["reserved_seconds"]
    desktop.confirm_stopped(action["ticket"], "native-chat-1")
    assert not rig[1].desktop_jobs()
    assert len(rig[1].notifications()) == 1


def test_job_cannot_be_attached_to_two_chats(rig):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    desktop.attach(action["ticket"], "native-chat-1")
    with pytest.raises(ContributorError, match="another chat"):
        desktop.attach(action["ticket"], "native-chat-2")


@pytest.mark.parametrize("mode", ["wrong", "weaken", "baseline"])
def test_worker_claim_cannot_bypass_independent_quality_gate(rig, tmp_path, mode):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    changes = handoff(action).changes
    if mode == "wrong":
        changes["calc.py"] = BASE["calc.py"] + "\n# claimed fixed\n"
    if mode == "weaken":
        changes["tests/test_existing.py"] = "def test_nothing(): pass\n"
    if mode == "baseline":
        rig[2].files["tests/test_existing.py"] = "def test_broken(): assert False\n"
    complete(desktop, action, tmp_path, changes=changes)
    assert not rig[2].published
    assert rig[1].get(action["task_id"])["status"] == "failed"


def test_handoff_identity_and_schema_reject_worker_authorization(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    desktop.attach(action["ticket"], "native-chat-1")
    desktop.confirm_stopped(action["ticket"], "native-chat-1")
    path = Path(action["handoff_path"])
    payload = handoff(action).model_dump()
    payload["ticket"] = "different-job"
    path.write_text(json.dumps(payload))
    with pytest.raises(ContributorError, match="another job"):
        desktop.finish(action["ticket"], path)
    payload["ticket"] = action["ticket"]
    payload["repository"] = {"name": "outside/unapproved"}
    path.write_text(json.dumps(payload))
    with pytest.raises(ContributorError, match="schema"):
        desktop.finish(action["ticket"], path)
    assert not rig[2].published


def test_authorization_change_during_native_repair_blocks_publish(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    rig[0].repositories[0].checks = [["python", "-m", "ruff", "check", "."]]
    complete(desktop, action, tmp_path)
    assert not rig[2].published
    assert "authorization" in rig[1].get(action["task_id"])["data"]["reason"]


def test_quota_handoff_pauses_and_settlement_is_idempotent(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    complete(desktop, action, tmp_path, outcome="quota", reason="native account usage limit")
    usage = rig[1].usage()
    desktop.fail(action["ticket"], "same failure", quota=True)
    assert rig[1].usage() == usage
    assert rig[1].meta("paused")
    assert not rig[2].published


def test_identical_failed_validation_can_be_rechecked_without_another_worker(rig, tmp_path, monkeypatch):
    from conftest import FixtureSandbox

    desktop = Desktop(rig[4])
    action = desktop.tick()
    command = FixtureSandbox.command
    fail_check = True

    def environment_check(box, argv):
        result = command(box, argv)
        if fail_check and argv in box.repo.tests:
            result.code = 1
        # Both the original and repaired upstream checks create this local cache.
        cache = box.root / ".grimp_cache"
        cache.mkdir(exist_ok=True)
        (cache / ".gitignore").write_text("*\n")
        return result

    monkeypatch.setattr(FixtureSandbox, "command", environment_check)
    _, path = complete(desktop, action, tmp_path)
    assert rig[1].get(action["task_id"])["status"] == "failed"
    original = path.read_bytes()
    path.write_bytes(original + b" ")
    with pytest.raises(ContributorError, match="cannot revalidate"):
        desktop.finish(action["ticket"], path, revalidate=True)
    path.write_bytes(original)
    fail_check = False
    result = desktop.finish(action["ticket"], path, revalidate=True)
    assert result["reason"] == "open" and len(rig[2].published) == 1
    assert rig[1].usage()["attempts"] == 1


def test_verified_publication_interruption_recovers_once_and_notifies(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    original = rig[2].publish

    def broken(*args, **kwargs):
        original(*args, **kwargs)
        raise ContributorError("connection lost after remote PR creation")

    rig[2].publish = broken
    complete(desktop, action, tmp_path)
    assert rig[1].get(action["task_id"])["status"] == "publishing"
    rig[2].publish = original
    rig[1].update(action["task_id"], next_reconcile=0)
    desktop.tick()
    assert rig[1].get(action["task_id"])["status"] == "open"
    assert len(rig[2].published) == 1
    assert len(rig[1].notifications()) == 1


def test_pending_ci_and_acknowledgement_do_not_create_revision_chat(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    complete(desktop, action, tmp_path)
    rig[2].state.waiting = "CI awaiting maintainer authorization"
    rig[2].state.events = [ReviewEvent(id="ci:1", kind="ci", body="failed log")]
    rig[1].set_meta("desktop_last_watch", "0")
    assert desktop.tick()["action"] == "wait"
    rig[2].state.waiting = ""
    rig[2].state.events = [ReviewEvent(id="review:thanks", body="Thanks!")]
    rig[1].set_meta("desktop_last_watch", "0")
    assert desktop.tick()["action"] == "wait"
    assert rig[1].seen(action["task_id"], "review:thanks")


def test_feedback_revision_uses_new_ticket_and_preserves_previous_head(rig, tmp_path):
    desktop = Desktop(rig[4])
    first = desktop.tick()
    complete(desktop, first, tmp_path)
    previous = rig[1].get(first["task_id"])["data"]["pr"]["head_sha"]
    rig[2].state.events = [ReviewEvent(id="review:doc", body="Please document the function.")]
    rig[1].set_meta("desktop_last_watch", "0")
    revision = desktop.tick()
    assert revision["action"] == "dispatch"
    assert revision["ticket"] != first["ticket"]
    assert rig[1].usage()["attempts"] == 1
    assert rig[1].desktop_job(revision["ticket"])["data"]["previous_head"] == previous
    assert "native_regression_paths" not in rig[1].desktop_job(revision["ticket"])["data"]
    original = rig[2].publish
    heads = []

    def publish(*args, **kwargs):
        heads.append(kwargs.get("previous_head"))
        return original(*args, **kwargs)

    rig[2].publish = publish
    complete(
        desktop,
        revision,
        tmp_path,
        changes={
            "calc.py": 'def add(a, b):\n    """Return the sum."""\n    return a + b\n',
            "tests/test_oss_regression_1.py": REGRESSION,
        },
    )
    assert heads == [previous]
    assert rig[1].get(first["task_id"])["data"]["revisions"] == 1
    assert rig[1].seen(first["task_id"], "review:doc")
    rig[1].set_meta("desktop_last_watch", "0")
    assert desktop.tick()["action"] == "wait"


@pytest.mark.parametrize("change", ["regression", "external_head"])
def test_revision_cannot_replace_original_regression_or_external_commits(rig, tmp_path, change):
    desktop = Desktop(rig[4])
    first = desktop.tick()
    complete(desktop, first, tmp_path)
    rig[2].state.events = [ReviewEvent(id="review:1", body="Please fix this.")]
    rig[1].set_meta("desktop_last_watch", "0")
    revision = desktop.tick()
    changes = {"calc.py": FIX + "\n# documentation\n", "tests/test_oss_regression_1.py": REGRESSION}
    if change == "regression":
        changes["tests/test_oss_regression_1.py"] += "\n# replacement\n"
    else:
        rig[2].state.head_sha = "c" * 40
    complete(desktop, revision, tmp_path, changes=changes)
    assert rig[1].get(first["task_id"])["status"] == "needs_attention"
    assert len(rig[2].published) == 1


def test_rate_limit_persists_backoff_without_model_or_chat(rig):
    def limited(options):
        raise RateLimited(123)

    rig[2].discover = limited
    assert Desktop(rig[4]).tick()["action"] == "wait"
    assert float(rig[1].meta("github_retry_after")) > time.time() + 100
    assert not rig[1].desktop_jobs()


def test_rate_limit_during_handoff_preserves_it_for_bounded_retry(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    original = rig[2].issue

    def limited(*args):
        raise RateLimited(120)

    rig[2].issue = limited
    result, path = complete(desktop, action, tmp_path)
    assert "backoff" in result["reason"]
    assert rig[1].desktop_job(action["ticket"])["state"] == "attached"
    assert float(rig[1].meta("github_retry_after")) > time.time() + 100
    assert not rig[2].published
    rig[2].issue = original
    rig[1].set_meta("github_retry_after", "0")
    desktop.finish(action["ticket"], path)
    assert len(rig[2].published) == 1


def test_installed_skill_is_bundled_and_existing_copy_is_preserved(tmp_path):
    target = install_skill(tmp_path / "skills", tmp_path / "config.toml")
    assert (target / "SKILL.md").is_file()
    assert json.loads((target / "installation.json").read_text())["config"] == str(
        tmp_path / "config.toml"
    )
    (target / "SKILL.md").write_text("user customization")
    with pytest.raises(ContributorError, match="already exists"):
        install_skill(tmp_path / "skills", tmp_path / "config.toml")
    assert (target / "SKILL.md").read_text() == "user customization"


def test_handoff_outside_job_directory_and_symlink_are_rejected(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    desktop.attach(action["ticket"], "native-chat-1")
    outside = tmp_path / "outside.json"
    outside.write_text(handoff(action).model_dump_json())
    with pytest.raises(ContributorError, match="assigned"):
        desktop.finish(action["ticket"], outside)
    Path(action["handoff_path"]).symlink_to(outside)
    with pytest.raises(ContributorError, match="assigned"):
        desktop.finish(action["ticket"], Path(action["handoff_path"]))
    assert not rig[2].published


def test_interrupted_validation_does_not_publish_a_worker_claim(rig):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    desktop.attach(action["ticket"], "native-chat-1")
    desktop.confirm_stopped(action["ticket"], "native-chat-1")
    job = rig[1].desktop_job(action["ticket"])
    job["state"] = "validating"
    rig[1].save_desktop_job(job)
    desktop.tick(monitor_only=True)
    assert rig[1].get(action["task_id"])["status"] == "failed"
    assert not rig[2].published


def test_native_revision_limit_does_not_create_another_chat(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    complete(desktop, action, tmp_path)
    rig[1].update(action["task_id"], desktop_revision_attempts=2)
    rig[2].state.events = [ReviewEvent(id="review:3", body="Please fix this too.")]
    rig[1].set_meta("desktop_last_watch", "0")
    assert desktop.tick()["action"] == "wait"
    assert rig[1].get(action["task_id"])["status"] == "needs_attention"
    assert not rig[1].desktop_jobs()


def test_active_revision_requests_cancellation_when_pr_is_closed(rig, tmp_path):
    desktop = Desktop(rig[4])
    first = desktop.tick()
    complete(desktop, first, tmp_path)
    rig[2].state.events = [ReviewEvent(id="review:1", body="Please document this.")]
    rig[1].set_meta("desktop_last_watch", "0")
    revision = desktop.tick()
    old_thread = rig[1].desktop_job(first["ticket"])["data"]["thread_id"]
    with pytest.raises(ContributorError, match="fresh"):
        desktop.attach(revision["ticket"], old_thread)
    desktop.attach(revision["ticket"], "fresh-revision-chat")
    rig[2].state.state = "closed"
    result = desktop.tick()
    assert result["action"] == "cancel"
    assert result["thread_id"] == "fresh-revision-chat"
    desktop.confirm_stopped(revision["ticket"], "fresh-revision-chat")
    assert rig[1].get(first["task_id"])["status"] == "closed"


def test_ci_blocker_notifies_once_and_real_completion_is_recorded(rig, tmp_path):
    desktop = Desktop(rig[4])
    first = desktop.tick()
    complete(desktop, first, tmp_path)
    rig[1].acknowledge([n["id"] for n in rig[1].notifications()])
    rig[2].state.ci = [{"id": 1, "kind": "check", "status": "in_progress", "conclusion": None}]
    rig[1].set_meta("desktop_last_watch", "0")
    assert not desktop.tick()["notifications"]
    rig[2].state.ci[0].update(status="completed", conclusion="success")
    rig[1].set_meta("desktop_last_watch", "0")
    assert desktop.tick()["notifications"][0]["kind"] == "ci_completed"
    rig[1].acknowledge([n["id"] for n in rig[1].notifications()])
    rig[2].state.waiting = "failed CI logs unavailable"
    rig[1].set_meta("desktop_last_watch", "0")
    assert desktop.tick()["notifications"][0]["kind"] == "needs_attention"
    rig[1].acknowledge([n["id"] for n in rig[1].notifications()])
    rig[1].set_meta("desktop_last_watch", "0")
    assert not desktop.tick()["notifications"]


def test_notification_outbox_survives_restart_and_terminal_state_is_not_repeated(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    complete(desktop, action, tmp_path)
    rig[1].acknowledge([notice["id"] for notice in rig[1].notifications()])
    rig[2].state.state = "merged"
    rig[1].set_meta("desktop_last_watch", "0")
    desktop.tick(monitor_only=True)
    second = Store(rig[0])
    try:
        assert [notice["kind"] for notice in second.notifications()] == ["merged"]
        second.acknowledge([notice["id"] for notice in second.notifications()])
        assert not rig[1].notifications()
    finally:
        second.close()
    rig[1].set_meta("desktop_last_watch", "0")
    assert not desktop.tick(monitor_only=True)["notifications"]


def test_desktop_cli_setup_uses_empty_allowlist_and_real_native_tools(tmp_path):
    runner = CliRunner()
    config = tmp_path / "config.toml"
    assert runner.invoke(app, ["init", "-c", str(config)]).exit_code == 0
    config.write_text(
        "state_dir = " + json.dumps(str(tmp_path / "state")) + "\n" + config.read_text()
    )
    result = runner.invoke(app, ["desktop", "setup", "-c", str(config)])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["allowlisted_repositories"] == 0
    assert "create_thread" in payload["required_app_tools"]


def test_rate_limit_during_verified_publication_reconciles_instead_of_escalating(rig, tmp_path):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    assert Path(action["job_path"]).stat().st_mode & 0o777 == 0o600
    original_publish = rig[2].publish

    def limited(*args, **kwargs):
        raise RateLimited(180)

    rig[2].publish = limited
    result, _ = complete(desktop, action, tmp_path)
    assert "reconcile" in result["reason"]
    task = rig[1].get(action["task_id"])
    assert task["status"] in {"validated", "publishing"}
    assert float(rig[1].meta("github_retry_after")) > time.time() + 150
    assert not any(n["kind"] == "needs_attention" for n in rig[1].notifications())

    rig[2].publish = original_publish
    rig[1].set_meta("github_retry_after", "0")
    rig[1].update(action["task_id"], next_reconcile=0)
    desktop.tick()
    assert rig[1].get(action["task_id"])["status"] == "open"
    assert len(rig[2].published) == 1


def test_autopilot_observes_only_currently_allowlisted_repositories(rig, monkeypatch):
    _, store, github, _, engine = rig
    engine.config.notifications.enabled = False
    desktop = Desktop(engine)
    for repo in ("prior/project", "owner/demo"):
        store.create_task(github.issue_value.model_copy(update={"repo": repo}))
        task = next(t for t in store.tasks() if t["repo"] == repo)
        store.update(task["id"], "open", pr={"number": 123})
    observed = []
    monkeypatch.setattr(desktop, "_observation", lambda t: observed.append(t["repo"]) or [])
    assert desktop.tick(monitor_only=True)["reason"] == "existing PRs observed; discovery disabled for this run"
    assert observed == ["owner/demo"]


def test_targeted_repair_with_unlimited_capacity(rig):
    config, store, _, _, engine = rig
    config.limits.unlimited_capacity = True
    assert store.reserve("model_seconds", config.limits.model_seconds_per_day + 1)
    assert store.reserve("attempts", config.limits.attempts_per_day + 1)
    with pytest.raises(ContributorError, match="allowlist"):
        engine.discover("outside/project")
    engine.discover("owner/demo")
    queued = store.tasks(("queued",))[0]
    desktop = Desktop(engine)
    assert desktop.tick(task_id=queued["id"] + 1)["action"] == "wait"
    assert desktop.status()["budget_remaining"]["attempts"] is None
    assert desktop.tick(task_id=queued["id"])["task_id"] == queued["id"]
    assert store.reserve("publications")
    assert not store.reserve("publications")


def test_per_repository_limit_still_counts_attention_with_a_pr(rig):
    config, store, github, _, engine = rig
    config.limits.unlimited_capacity = True
    desktop = Desktop(engine)
    first = store.create_task(github.issue_value.model_copy(update={"number": 2}))
    second = store.create_task(github.issue_value.model_copy(update={"number": 3}))
    queued = store.create_task(github.issue_value)
    store.update(first, "needs_attention", pr={"number": 20})
    assert desktop.dispatch(store.get(queued)) is None

    config.limits.open_prs_per_repo = 2
    store.update(second, "open", pr={"number": 21})
    assert desktop.dispatch(store.get(queued)) is None
    store.update(second, "merged")
    assert desktop.dispatch(store.get(queued))["task"] == queued


@pytest.mark.parametrize("alter_fixture", [False, True])
def test_retry_settled_daily_repair_with_pinned_fixture(rig, tmp_path, alter_fixture):
    from conftest import FixtureSandbox

    _, store, github, _, engine = rig
    desktop = Desktop(engine)
    first = desktop.tick()
    desktop.attach(first["ticket"], "failed-worker")
    path = "tests/test_oss_regression_1.py"
    with WorkerTools(first["job_path"], github=github, sandbox_factory=FixtureSandbox) as worker:
        worker.tool("regression_write", {"content": "def test_bad_fixture():\n    assert False\n"})
        assert worker.tool("sandbox_exec", {"argv": ["python", "-m", "pytest", "-q", path]})["code"] == 1
    reason = "fixture failed before exercising the bug"
    diagnosis = Repair(summary="No source patch", root_cause=reason, evidence=["original command failed"])
    complete(desktop, first, tmp_path, outcome="needs_attention", repair=diagnosis, changes={}, reason=reason)
    corrected = tmp_path / "corrected.py"
    corrected.write_text(REGRESSION)
    github.sha = github.issue_value.default_sha = "c" * 40

    retry = desktop.retry_regression(first["ticket"], corrected)
    assert retry["action"] == "dispatch"
    assert retry["ticket"] != first["ticket"]
    assert retry["task_id"] == first["task_id"]
    job = store.desktop_job(retry["ticket"])
    assert job["data"]["base_sha"] == github.sha
    assert job["data"]["corrected_regression"] == REGRESSION
    assert "javascript_regression_path" not in job["data"]
    assert "native_regression_paths" not in job["data"]
    assert store.usage()["attempts"] == 2
    assert store.desktop_job(first["ticket"])["state"] == "failed"
    revised = REGRESSION + "\n# modified\n" if alter_fixture else REGRESSION
    result, _ = complete(desktop, retry, tmp_path, changes={"calc.py": FIX, path: revised})
    assert len(github.published) == int(not alter_fixture)
    if alter_fixture:
        assert result["reason"] == "handoff changed the operator-corrected regression"
    else:
        assert store.usage()["publications"] == 1
    with pytest.raises(ContributorError, match="not eligible"):
        desktop.retry_regression(retry["ticket"], corrected)


def test_pending_new_chat_can_attach_before_a_slow_notification_poll(rig, monkeypatch):
    from oss_contributor.notifications import NotificationWatcher

    desktop = Desktop(rig[4])
    action = desktop.tick()
    monkeypatch.setattr(NotificationWatcher, "poll", lambda _: pytest.fail("poll before attach"))
    pending = desktop.tick(monitor_only=True)
    assert pending["action"] == "dispatch"
    assert pending["ticket"] == action["ticket"]
