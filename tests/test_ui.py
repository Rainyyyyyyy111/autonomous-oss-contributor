from __future__ import annotations

import hashlib
import http.client
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from typer.testing import CliRunner

from oss_contributor import cli
from oss_contributor.config import TEMPLATE, load_config
from oss_contributor.desktop import Desktop
from oss_contributor.errors import ContributorError
from oss_contributor.models import Issue
from oss_contributor.ui import LocalUI, ReadOnlyStore, UIServer


def configured(rig, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('state_dir = '+json.dumps(str(rig[0].state_dir))+'\n'+TEMPLATE+'\n[[repositories]]\nname="owner/demo"\n')
    return path


def setup_payload(**changes):
    return {"repository": "owner/new", "install": "python -m pip install -e .[test]", "tests": "python -m pytest -q",
            "reviewed": True, "attempts": 2, "publications": 1, "minutes": 60, **changes}


@contextmanager
def serving(app):
    server = UIServer(app, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


def request(server, path="/api/state", *, method="GET", payload=None, headers=None, authorized=True):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    values = {"X-UI-Token": server.app.token} if authorized else {}
    if method == "POST":
        values.update({"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{server.server_port}"})
    values.update(headers or {})
    connection.request(method, path, json.dumps(payload) if payload is not None else None, values)
    response = connection.getresponse()
    result = response.status, dict(response.getheaders()), response.read()
    connection.close()
    return result


def test_demo_never_reads_or_changes_personal_configuration(tmp_path):
    config = tmp_path / "private.toml"
    config.write_text("this is deliberately invalid TOML")
    ui = LocalUI(config, demo=True)
    assert ui.state()["demo"] and len(ui.state()["tasks"]) == 3
    ui.control({"action": "pause", "revision": "demo"})
    assert ui.state()["paused"]
    assert config.read_text() == "this is deliberately invalid TOML"
    with pytest.raises(Exception, match="演示模式"):
        ui.create_config(setup_payload())
    assert list(tmp_path.iterdir()) == [config]


def test_missing_workspace_has_no_filesystem_side_effects(tmp_path):
    path = tmp_path / "new" / "config.toml"
    state = LocalUI(path).state()
    assert not state["configured"] and state["tasks"] == []
    assert not path.parent.exists()


def test_snapshot_is_readonly_and_preserves_legacy_expiry(rig, tmp_path):
    path = configured(rig, tmp_path)
    ident = rig[1].create_task(rig[2].issue_value)
    with rig[1].db:
        rig[1].db.execute("INSERT INTO feedback_memory VALUES(?,?,?,?,?)", (ident, "legacy", json.dumps({
            "record_id": "legacy", "repo": "owner/demo", "issue": 1, "pr": {},
            "event": {"id": "legacy", "kind": "review", "body": "Please improve this."},
            "categories": ["unclassified"], "analysis": [], "last_pr_state": "open",
        }), 100, 100))
    before = list(rig[1].db.iterdump())
    state = LocalUI(path).state()
    assert len(state["tasks"]) == 1 and state["feedback"][0]["status"] == "expired"
    assert list(rig[1].db.iterdump()) == before
    readonly = ReadOnlyStore(load_config(path))
    try:
        with pytest.raises(Exception, match="readonly"):
            readonly.set_meta("paused", "bad")
    finally:
        readonly.close()
    assert not rig[2].published and not rig[3].calls


def test_ui_filters_revoked_and_changed_monitor_identities(rig, tmp_path):
    path = configured(rig, tmp_path)
    ident = rig[1].create_task(rig[2].issue_value)
    rig[1].update(ident, pr={"number": 8})
    foreign = rig[1].create_task(Issue(repo="other/private", number=2, title="secret"))
    rig[1].update(foreign, "needs_attention")
    Desktop(rig[4]).bind_scope(True, [ident])
    assert [t["id"] for t in LocalUI(path).state()["tasks"]] == [ident]
    rig[1].update(ident, pr={"number": 99})
    assert not LocalUI(path).state()["tasks"]


def test_snapshot_projects_only_ui_fields_not_patches_or_model_inputs(rig, tmp_path):
    path = configured(rig, tmp_path)
    ident = rig[1].create_task(rig[2].issue_value)
    rig[1].update(ident, changes={"calc.py": "private-code-fixture"}, dispatch_prompt="private-chat-fixture")
    value = json.dumps(LocalUI(path).state())
    assert "private-code-fixture" not in value and "private-chat-fixture" not in value
    assert "calc.py" in value


def test_pause_resume_keeps_cancellation_slot_and_model_reservation(rig, tmp_path):
    path = configured(rig, tmp_path)
    desktop = Desktop(rig[4])
    action = desktop.tick()
    desktop.attach(action["ticket"], "ui-thread")
    ui = LocalUI(path)
    revision = ui.state()["revision"]
    before = rig[1].usage()
    ui.control({"action": "pause", "revision": revision})
    assert rig[1].desktop_job(action["ticket"])["state"] == "cancelling"
    ui.control({"action": "resume", "revision": revision})
    assert not rig[1].meta("paused")
    assert rig[1].desktop_job(action["ticket"])["state"] == "cancelling"
    assert rig[1].usage() == before
    assert not rig[2].published and not rig[3].calls


def test_stale_config_and_busy_controller_do_not_mutate_state(rig, tmp_path):
    path = configured(rig, tmp_path)
    ui = LocalUI(path)
    with pytest.raises(Exception, match="配置已变化"):
        ui.control({"action": "pause", "revision": "old"})
    with rig[1].lock(), pytest.raises(Exception, match="another worker"):
        ui.control({"action": "pause", "revision": hashlib.sha256(path.read_bytes()).hexdigest()})
    assert not rig[1].meta("paused")


def test_first_time_configuration_is_valid_exclusive_and_explicit(tmp_path):
    path = tmp_path / "new" / "config.toml"
    ui = LocalUI(path)
    ui.create_config(setup_payload())
    cfg = load_config(path)
    assert cfg.repositories[0].name == "owner/new"
    assert cfg.repositories[0].tests == [["python", "-m", "pytest", "-q"]]
    assert cfg.limits.attempts_per_day == 2 and cfg.limits.model_seconds_per_day == 3600
    assert path.stat().st_mode & 0o777 == 0o600
    assert not cfg.state_dir.exists()  # No engine, state migration or dispatch.
    before = path.read_bytes()
    with pytest.raises(Exception, match="不会覆盖"):
        ui.create_config(setup_payload())
    assert path.read_bytes() == before


def test_setup_applies_limits_with_template_comments(tmp_path, monkeypatch):
    from oss_contributor import ui

    template = TEMPLATE.replace("[limits]", "[ limits ] # Budget settings")
    template = template.replace("attempts_per_day = 3", "  attempts_per_day=3  # attempts")
    template = template.replace("prs_per_day = 1", "prs_per_day = 1 # publications")
    template = template.replace("model_seconds_per_day = 7200", "model_seconds_per_day = 7_200")
    monkeypatch.setattr(ui, "TEMPLATE", template)
    path = tmp_path / "config.toml"
    LocalUI(path).create_config(setup_payload(attempts=4, publications=2, minutes=10))

    cfg = load_config(path)
    assert (cfg.limits.attempts_per_day, cfg.limits.prs_per_day, cfg.limits.model_seconds_per_day) == (4, 2, 600)
    assert "  attempts_per_day=4  # attempts" in path.read_text()
    assert "prs_per_day = 2 # publications" in path.read_text()


def test_setup_preserves_unicode_state_path_and_command_arguments(tmp_path):
    path = tmp_path / "任务🚀" / "config.toml"
    LocalUI(path).create_config(setup_payload(tests="pytest '🚀\x7f'"))
    cfg = load_config(path)
    assert cfg.state_dir == path.parent / "state"
    assert cfg.repositories[0].tests == [["pytest", "🚀\x7f"]]


def test_setup_rejects_template_that_changes_unselected_limits(tmp_path, monkeypatch):
    from oss_contributor import ui

    monkeypatch.setattr(ui, "TEMPLATE", TEMPLATE.replace("unlimited_capacity = false", "unlimited_capacity = true"))
    path = tmp_path / "config.toml"
    with pytest.raises(ContributorError, match="配置模板"):
        LocalUI(path).create_config(setup_payload())
    assert list(tmp_path.iterdir()) == []


def test_concurrent_setup_publishes_one_complete_configuration(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    ui = LocalUI(path)
    publish = os.link
    ready = threading.Barrier(2, timeout=5)
    reader_snapshots = []

    def publish_together(source, destination):
        reader_snapshots.append(ui.state()["configured"])
        ready.wait()
        publish(source, destination)

    def configure(repository):
        try:
            ui.create_config(setup_payload(repository=repository))
        except ContributorError as exc:
            assert "不会覆盖" in str(exc)
            return None
        return repository

    monkeypatch.setattr(os, "link", publish_together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(configure, ["owner/first", "owner/second"]))

    assert reader_snapshots == [False, False]
    assert attempts.count(None) == 1
    assert ui.state()["repositories"] == [repo for repo in attempts if repo]
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("changes", [{"reviewed": False}, {"repository": "../bad"}, {"tests": ""},
                                      {"attempts": 0}, {"minutes": True}, {"publications": 21},
                                      {"extra": "not supported"}])
def test_invalid_setup_never_writes_a_file(tmp_path, changes):
    path = tmp_path / "new.toml"
    with pytest.raises((ValueError, TypeError)):
        LocalUI(path).create_config(setup_payload(**changes))
    assert not path.exists()


def test_http_capability_origin_host_and_resource_boundaries(tmp_path):
    with serving(LocalUI(tmp_path / "config.toml", demo=True)) as server:
        assert request(server, authorized=False)[0] == 403
        assert request(server, headers={"Host": "attacker.invalid"})[0] == 403
        assert request(server, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert request(server, method="POST", path="/api/control", payload={"action":"pause","revision":"demo"},
                       headers={"Origin": "https://attacker.invalid"})[0] == 403
        status, headers, body = request(server)
        assert status == 200 and json.loads(body)["demo"]
        assert headers["Cache-Control"] == "no-store" and "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        assert request(server, "/../config.toml")[0] == 404
        assert request(server, "/api/control", method="POST", payload="not-object")[0] == 400
        assert request(server, "/api/control", method="POST", payload={"action":"publish","revision":"demo"})[0] == 400
        assert request(server, "/api/control", method="POST", payload={"action":"pause","revision":"demo"})[0] == 200
        assert server.app.demo_paused
        for name in ("/", "/style.css", "/app.js", "/favicon.svg"):
            assert request(server, name, authorized=False)[0] == 200


def test_adding_ui_command_does_not_initialize_or_start_original_workflows(monkeypatch):
    calls = []
    from oss_contributor import ui
    class FakeServer:
        url = "http://127.0.0.1:1234/#token=demo"
        def __init__(self, app, port):
            calls.append((app.demo, port))
        def serve_forever(self):
            raise KeyboardInterrupt
        def server_close(self):
            calls.append("closed")
    monkeypatch.setattr(ui, "UIServer", FakeServer)
    result = CliRunner().invoke(cli.app, ["ui", "--demo", "--no-open", "--port", "0"])
    assert result.exit_code == 0, result.output
    assert calls == [(True, 0), "closed"]
    help_text = CliRunner().invoke(cli.app, ["--help"]).output
    assert "dashboard" in help_text and "desktop" in help_text and "ui" in help_text


def test_snapshot_revision_is_bound_to_exact_config_bytes(rig, tmp_path, monkeypatch):
    from pathlib import Path
    path = configured(rig, tmp_path)
    old = path.read_bytes()
    read = Path.read_bytes
    count = 0
    def concurrent_edit(target):
        nonlocal count
        result = read(target)
        if target == path:
            count += 1
            path.write_bytes(old.replace(b'prs_per_day = 1', b'prs_per_day = 2'))
        return result
    monkeypatch.setattr(Path, 'read_bytes', concurrent_edit)
    state = LocalUI(path).state()
    assert count == 1
    assert state['limits']['prs_per_day'] == 1
    assert state['revision'] == hashlib.sha256(old).hexdigest()
    with pytest.raises(Exception, match='配置已变化'):
        LocalUI(path).control({'action':'pause','revision':state['revision']})
    assert not rig[1].meta('paused')


@pytest.mark.parametrize("setting", ["unexpected_private_field", "timezone"])
def test_invalid_config_does_not_expose_private_values_in_http_errors(tmp_path, setting):
    path = tmp_path / 'bad.toml'
    path.write_text(f'{setting} = "private-token-fixture"')
    with serving(LocalUI(path)) as server:
        status, _, body = request(server)
        assert status == 400 and b'private-token-fixture' not in body


def test_non_ascii_capability_is_rejected_without_server_error(tmp_path):
    with serving(LocalUI(tmp_path / 'demo.toml', demo=True)) as server:
        assert request(server, headers={'X-UI-Token': '\xe9'})[0] == 403


def test_busy_control_never_initializes_a_writable_store(rig, tmp_path, monkeypatch):
    from oss_contributor import ui as ui_module
    path = configured(rig, tmp_path)
    def forbidden(*args):
        pytest.fail('a busy UI control request initialized a writable store')
    monkeypatch.setattr(ui_module, 'Store', forbidden)
    with rig[1].lock(), pytest.raises(Exception, match='another worker'):
        LocalUI(path).control({'action':'pause','revision':hashlib.sha256(path.read_bytes()).hexdigest()})
