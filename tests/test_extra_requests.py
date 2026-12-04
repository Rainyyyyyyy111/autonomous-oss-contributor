import json
from pathlib import Path

import pytest
from conftest import FIX, REGRESSION, FixtureSandbox
from test_desktop import complete, handoff, monitored_read
from typer.testing import CliRunner

from oss_contributor.cli import app
from oss_contributor.config import AssignedIssue
from oss_contributor.config import TestExpectationEdit as ExpectationEdit
from oss_contributor.desktop import Desktop, only_test_comments_removed
from oss_contributor.engine import Engine
from oss_contributor.errors import AuthenticationBlocked
from oss_contributor.models import ReviewEvent
from oss_contributor.process import ContributorError
from oss_contributor.store import Store
from oss_contributor.tool_guard import ToolState, fingerprint


def test_assigned_verified_publication_can_recover_from_pre_write_auth_block(rig, tmp_path, monkeypatch):
    config, store, gh, _, engine = rig
    desktop = Desktop(engine)
    request = "assigned-fix"
    config.assigned_issue = AssignedIssue(repository=gh.issue_value.repo, number=1, login="contributor")
    gh.issue_value.assigned_to_viewer = "contributor"
    ident = store.create_task(gh.issue_value)
    store.discovery_evidence(ident, {"assignees": 1, "assignee_logins": ["contributor"]})
    desktop.extra_request(request, 1)
    desktop.extra_request("other-request", 1)
    action = desktop.tick(extra_request=request, task_id=ident)
    ticket = action["ticket"]
    find_pr = gh.find_pr

    def block_publication_read(repo, branch):
        if store.get(ident)["status"] == "validated":
            raise AuthenticationBlocked("GitHub authentication/permission blocked (HTTP 403)")
        return find_pr(repo, branch)

    monkeypatch.setattr(gh, "find_pr", block_publication_read)
    complete(desktop, action, tmp_path)
    assert store.get(ident)["status"] == "needs_attention"
    assert store.get(ident)["data"]["report"]["passed"]
    assert not store.has_extra_reservation(ident)
    assert not gh.published
    with pytest.raises(ContributorError, match="paused"):
        desktop.retry_publication(ident, ticket, request)

    store.set_meta("paused", "")
    monkeypatch.setattr(gh, "find_pr", find_pr)
    monkeypatch.setattr(gh, "login", lambda: "another-user", raising=False)
    with pytest.raises(ContributorError, match="contributor's GitHub account"):
        desktop.retry_publication(ident, ticket, request)
    with pytest.raises(ContributorError, match="not eligible"):
        desktop.retry_publication(ident, ticket, "other-request")
    monkeypatch.setattr(gh, "login", lambda: "contributor")
    with monkeypatch.context() as context:
        context.setattr(engine, "validate", lambda *args, **kwargs: pytest.fail("unchanged evidence was revalidated"))
        result = desktop.retry_publication(ident, ticket, request)
    assert result["reason"] == "open"
    assert desktop.extra_request(request)["published"] == 1
    assert len(gh.published) == 1
    with pytest.raises(ContributorError, match="not eligible"):
        desktop.retry_publication(ident, ticket, request)


def test_extra_request_bypasses_only_daily_capacity_and_keeps_count_across_restart(rig, tmp_path, monkeypatch):
    config, store, gh, codex, engine = rig
    desktop = Desktop(engine)
    assert store.reserve("attempts", config.limits.attempts_per_day)
    assert store.reserve("model_seconds", config.limits.model_seconds_per_day)
    assert store.reserve("publications", config.limits.prs_per_day)
    before = store.usage()
    assert desktop.extra_request("one-off", 1)["available"] == 1
    assert desktop.extra_request("one-off", 1)["available"] == 1
    with pytest.raises(ContributorError, match="different PR count"):
        desktop.extra_request("one-off", 2)
    ident = store.create_task(gh.issue_value)
    assert desktop.tick(task_id=ident)["action"] == "wait"
    first = desktop.tick(extra_request="one-off", task_id=ident)
    assert first["action"] == "dispatch"
    assert desktop.tick(monitor_only=True)["action"] == "wait"
    desktop.extra_request("another", 3)
    assert desktop.tick(extra_request="another", task_id=ident)["action"] == "wait"
    with pytest.raises(ContributorError, match="unknown"):
        desktop.tick(extra_request="typo", task_id=ident)
    original = gh.publish

    def lost_response(*args, **kwargs):
        original(*args, **kwargs)
        raise ContributorError("connection lost after remote PR creation")

    monkeypatch.setattr(gh, "publish", lost_response)
    complete(desktop, first, tmp_path)
    request = desktop.extra_request("one-off")
    assert (request["reserved"], request["published"], request["available"]) == (1, 0, 0)
    assert store.usage() == before
    store.update(ident, next_reconcile=0)
    monkeypatch.setattr(gh, "publish", original)
    second = Store(config)
    try:
        monkeypatch.setattr(second, "day", lambda: "2099-01-02")
        recovered = Desktop(Engine(config, second, gh, codex, FixtureSandbox))
        assert recovered.tick(extra_request="one-off")["action"] == "wait"
        assert recovered.extra_request("one-off", 1)["published"] == 1
        assert len(gh.published) == 1
        next_task = store.create_task(gh.issue_value.model_copy(update={"number": 2}))
        assert recovered.tick(extra_request="one-off", task_id=next_task)["action"] == "wait"
        assert second.get(next_task)["status"] == "queued"
        assert second.usage()["publications"] == 0
        assert recovered.extra_request("another")["available"] == 3
    finally:
        second.close()
    # The regular observer handles follow-up even after the daily budgets are exhausted.
    gh.state.events = [ReviewEvent(id="review:extra", body="Please document the function.")]
    store.set_meta("desktop_last_watch", "0")
    revision = desktop.tick(monitor_only=True)
    assert revision["action"] == "dispatch"
    assert desktop.tick(extra_request="one-off")["action"] == "wait"
    assert desktop.tick(monitor_only=True)["ticket"] == revision["ticket"]
    assert store.usage() == before


def test_extra_request_allows_multiple_prs_and_preserves_daily_slots(rig, tmp_path):
    config, store, gh, _, engine = rig
    desktop = Desktop(engine)
    desktop.extra_request("two", 2)
    daily = store.usage()
    config.limits.open_prs = 1
    for number in (1, 2):
        gh.issue_value.number = number
        gh.remote = None
        task = store.create_task(gh.issue_value)
        action = desktop.tick(extra_request="two", task_id=task)
        assert action["action"] == "dispatch"
        changes = {"calc.py": FIX, f"tests/test_oss_regression_{number}.py": REGRESSION}
        complete(desktop, action, tmp_path, changes=changes)
        assert desktop.extra_request("two")["published"] == number
        if number == 1:
            store.update(task, "merged")
    assert store.usage() == daily
    assert not engine.daily_open_limit_reached(engine.active())
    gh.issue_value.number = 3
    third = store.create_task(gh.issue_value)
    assert desktop.tick(task_id=third)["action"] == "wait"  # Same repo still has an open PR.
    store.update(task, "merged")
    assert desktop.tick(task_id=third)["action"] == "dispatch"
    assert store.usage()["attempts"] == 1


def test_extra_recovery_counts_a_pr_merged_before_the_create_response_was_saved(rig, tmp_path, monkeypatch):
    _, store, gh, _, engine = rig
    desktop = Desktop(engine)
    desktop.extra_request("fast-merge", 1)
    ident = store.create_task(gh.issue_value)
    action = desktop.tick(extra_request="fast-merge", task_id=ident)
    publish = gh.publish

    def merged_before_save(*args, **kwargs):
        publish(*args, **kwargs)
        gh.remote["state"], gh.state.state = "closed", "merged"
        raise ContributorError("connection lost after remote PR creation")

    monkeypatch.setattr(gh, "publish", merged_before_save)
    complete(desktop, action, tmp_path)
    store.update(ident, next_reconcile=0)
    desktop.tick(extra_request="fast-merge")
    assert store.get(ident)["status"] == "merged"
    assert desktop.extra_request("fast-merge")["published"] == 1
    assert len(gh.published) == 1
    assert store.usage()["publications"] == 0


def test_extra_request_respects_pause_monitor_allowlist_and_failed_validation(rig, tmp_path):
    _, store, gh, _, engine = rig
    desktop = Desktop(engine)
    desktop.extra_request("explicit", 1)
    ident = store.create_task(gh.issue_value)
    foreign = store.create_task(gh.issue_value.model_copy(update={"repo": "outside/scope"}))
    assert desktop.tick(extra_request="explicit", task_id=foreign)["action"] == "wait"
    store.pause("operator pause")
    assert desktop.tick(extra_request="explicit", task_id=ident)["action"] == "wait"
    store.set_meta("paused", "")
    store.set_meta("desktop_scope", '{"mode":"monitor","targets":[]}')
    with pytest.raises(ContributorError, match="scope"):
        desktop.tick(extra_request="explicit", task_id=ident)
    with pytest.raises(ContributorError, match="scope"):
        desktop.extra_request("another", 1)
    desktop.bind_scope(False)
    action = desktop.tick(extra_request="explicit", task_id=ident)
    complete(desktop, action, tmp_path, changes={"calc.py": "pass"})
    assert not gh.published
    assert desktop.extra_request("explicit")["available"] == 1
    assert desktop.extra_request("explicit")["attempts"] == 1
    assert store.usage()["attempts"] == 0


def test_retained_safe_read_retry_preserves_scope_budget_and_validation(rig, tmp_path):
    config, store, gh, _, engine = rig
    desktop = Desktop(engine)
    desktop.extra_request("one-off", 1)
    desktop.extra_request("other", 1)
    test_path = "tests/test_existing.py"
    config.test_expectation_edit = ExpectationEdit(
        repository="owner/demo", number=1, path=test_path,
        class_name="Existing", method="test_result",
    )
    original_test = (
        "import unittest\nfrom calc import add\n\n"
        "class Existing(unittest.TestCase):\n"
        "    def test_result(self):\n"
        "        # Prior expectation\n"
        "        self.assertEqual(add(2, 3), -1)\n"
    )
    gh.files[test_path] = original_test
    ident = store.create_task(gh.issue_value)
    action = desktop.tick(extra_request="one-off", task_id=ident)
    ticket = action["ticket"]
    desktop.attach(ticket, "original-native-thread")
    changes = {**handoff(action).changes, test_path: original_test.replace(", -1)", ", 5)")}
    artifact = handoff(action, outcome="needs_attention", reason="source archive timed out", changes=changes)
    Path(action["handoff_path"]).write_text(artifact.model_dump_json())
    job = store.desktop_job(ticket)
    job["data"]["last_error"] = {"kind": "retry_exhausted", "action": "attention"}
    store.save_desktop_job(job)
    desktop.fail(ticket, "source archive timed out")
    assert desktop.tick(extra_request="one-off", task_id=ident, retry_ticket=ticket)["action"] == "cancel"
    desktop.confirm_stopped(ticket, "original-native-thread")
    assert desktop.tick(extra_request="one-off", task_id=ident)["action"] == "wait"
    assert desktop.tick(extra_request="other", task_id=ident, retry_ticket=ticket)["action"] == "wait"
    assert desktop.extra_request("other")["attempts"] == 0
    daily = store.usage()
    config.limits.retries.attempt_timeout_seconds = 12
    recovered = desktop.tick(extra_request="one-off", task_id=ident, retry_ticket=ticket)
    assert recovered["action"] == "dispatch"
    assert recovered["ticket"] != ticket
    assert store.desktop_job(ticket)["state"] == "failed"
    assert store.desktop_job(recovered["ticket"])["data"]["retry_policy"]["attempt_timeout_seconds"] == 12
    bundle = json.loads(Path(recovered["job_path"]).read_text())
    assert bundle["data"]["retained_handoff"]["changes"] == artifact.changes
    assert "native_regression_paths" not in bundle["data"]
    new_ticket = recovered["ticket"]
    desktop.attach(new_ticket, "recovery-native-thread")
    monitored_read(desktop, recovered)
    desktop.confirm_stopped(new_ticket, "recovery-native-thread")
    fresh_handoff = Path(recovered["handoff_path"])
    fresh_handoff.write_text(handoff(recovered, changes=changes).model_dump_json())
    reviewed_test = tmp_path / "reviewed-test.py"
    reviewed_test.write_text(changes[test_path].replace("        # Prior expectation\n", ""))
    desktop.finish(new_ticket, fresh_handoff, retry_test_text=reviewed_test)
    assert len(gh.published) == 1
    assert gh.published[0]["changes"][test_path] == reviewed_test.read_text()
    assert desktop.extra_request("one-off")["attempts"] == 2
    assert desktop.extra_request("one-off")["published"] == 1
    assert store.usage() == daily


def test_retained_retry_comment_edit_preserves_code_and_strings():
    original = 'def test_expected():\n    # Prior expectation\n    assert 1 == 1\n'
    reviewed = 'def test_expected():\n    assert 1 == 1\n'
    assert only_test_comments_removed(original, reviewed)
    assert not only_test_comments_removed(original, reviewed.replace("== 1", "== 2"))
    assert not only_test_comments_removed(
        'text = """\n# This is string content\n"""\n', 'text = """\n"""\n',
    )


@pytest.mark.parametrize("opened_workspace", [False, True])
def test_archive_startup_retry_requires_unopened_workspace(rig, tmp_path, opened_workspace):
    _, store, gh, _, engine = rig
    desktop = Desktop(engine)
    request_id = "archive-recovery"
    desktop.extra_request(request_id, 1)
    ident = store.create_task(gh.issue_value)
    action = desktop.tick(extra_request=request_id, task_id=ident)
    ticket = action["ticket"]
    desktop.attach(ticket, "earlier-thread")
    job = store.desktop_job(ticket)
    del job["data"]["native_regression_paths"]  # A ticket issued before native regression support.
    empty = fingerprint({})
    workspaces = [empty, fingerprint({"calc.py": "pass"})] if opened_workspace else [empty]
    job["data"]["tool_activity"] = ToolState(
        steps=1, calls={fingerprint(["workspace_open", {}, empty]): 1}, workspaces=workspaces,
    ).model_dump()
    job["data"]["last_error"] = {"kind": "retry_exhausted", "action": "attention"}
    store.save_desktop_job(job)
    desktop.fail(ticket, "archive timed out")
    desktop.confirm_stopped(ticket, "earlier-thread")

    result = desktop.tick(extra_request=request_id, task_id=ident, retry_ticket=ticket)

    if opened_workspace:
        assert result["action"] == "wait"
        assert desktop.extra_request(request_id)["attempts"] == 1
        return

    assert result["action"] == "dispatch"
    new_job = store.desktop_job(result["ticket"])
    assert new_job["data"]["safe_read_retry_of"] == ticket
    assert "native_regression_paths" not in new_job["data"]
    assert new_job["data"]["javascript_regression_path"] == job["data"]["javascript_regression_path"]
    assert "retained_handoff" not in new_job["data"]
    assert new_job["data"]["base_sha"] == job["data"]["base_sha"]
    assert desktop.extra_request(request_id)["attempts"] == 2
    complete(desktop, result, tmp_path)
    assert desktop.extra_request(request_id)["published"] == 1
    assert store.usage()["publications"] == 0


def test_extra_request_cli_registration_status_and_retry(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(f"state_dir = {json.dumps(str(tmp_path / 'state'))}\n")
    command = ["desktop", "extra-request", "operator-order", "--config", str(path)]
    runner = CliRunner()
    for args in (["--prs", "3"], [], ["--prs", "3"]):
        result = runner.invoke(app, command + args)
        assert result.exit_code == 0, result.output
        assert json.loads(result.output)["available"] == 3


def test_daily_monitor_can_reconcile_an_abandoned_paused_extra_ticket(rig):
    _, store, gh, _, engine = rig
    desktop = Desktop(engine)
    desktop.extra_request("interrupted", 1)
    ident = store.create_task(gh.issue_value)
    job = desktop.tick(extra_request="interrupted", task_id=ident)
    store.pause("operator pause")
    stop = desktop.tick(monitor_only=True)
    assert stop["action"] == "cancel" and stop["ticket"] == job["ticket"]
    desktop.confirm_stopped(stop["ticket"], not_created=True)
    assert not store.desktop_jobs()
    assert desktop.extra_request("interrupted")["available"] == 1
    assert store.usage()["attempts"] == 0


@pytest.mark.parametrize("placement", [False, True])
def test_explicit_retained_recovery_revalidates_once_in_original_batch(rig, tmp_path, monkeypatch, placement):
    from oss_contributor.models import ValidationReport

    config, store, gh, _, engine = rig
    desktop = Desktop(engine)
    desktop.extra_request("recover", 1)
    desktop.extra_request("other-recovery", 1)
    old_path = "tests/test_oss_regression_1.py"
    new_path = "tests/unit/test_oss_regression_1.py" if placement else old_path
    if placement:
        gh.issue_value.author_association = "OWNER"
        gh.issue_value.body += "\nPlace the regression in `tests/unit/`."
        gh.files["tests/unit/test_other.py"] = "def test_existing():\n    assert True\n"
    task_id = store.create_task(gh.issue_value)
    action = desktop.tick(extra_request="recover", task_id=task_id)
    ticket = action["ticket"]
    if placement:
        thread = "stopped-native-thread"
        desktop.attach(ticket, thread)
        monitored_read(desktop, action)
        desktop.confirm_stopped(ticket, thread)
        Path(action["handoff_path"]).write_text(handoff(action).model_dump_json())
        desktop.fail(ticket, "Upstream requires regression coverage under tests/unit")
    else:
        with monkeypatch.context() as context:
            context.setattr(engine, "validate", lambda *args, **kw: ValidationReport(
                base_sha=store.desktop_job(ticket)["data"]["base_sha"],
                failure="dependency installation timed out",
                error={"kind": "environment", "action": "attention"},
            ))
            complete(desktop, action, tmp_path)
        config.pypi_host_proxy_port = 8080

    options = {"recover_ticket": ticket, "regression_dir": "tests/unit" if placement else None}
    with pytest.raises(ContributorError, match="not eligible"):
        desktop.recover_handoff(store.get(task_id), ticket, "other-recovery", options["regression_dir"])
    recovered = desktop.tick(extra_request="recover", task_id=task_id, **options)
    job = store.desktop_job(recovered["ticket"])
    assert job["data"]["regression_path"] == new_path
    assert job["data"]["retained_handoff"]["changes"] == {"calc.py": FIX, new_path: REGRESSION}
    complete(desktop, recovered, tmp_path, changes={"calc.py": FIX, new_path: REGRESSION})
    assert desktop.extra_request("recover")["published"] == 1
    assert desktop.extra_request("recover")["attempts"] == 2
    assert store.usage()["publications"] == 0
