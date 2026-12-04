from __future__ import annotations

import json

import pytest
from conftest import FixtureSandbox
from typer.testing import CliRunner

from oss_contributor import cli, rehearsal
from oss_contributor.cli import app


@pytest.fixture(scope="module")
def report():
    return rehearsal.run_rehearsal("synthetic-image", sandbox_factory=FixtureSandbox,
                                   image_resolver=lambda _: "sha256:" + "a" * 64)


def test_rehearsal_uses_production_controller_and_reports_every_contract(report):
    assert report["metrics"]["scenarios"] == len(rehearsal.SCENARIOS) == 10
    assert report["metrics"]["passed"] == 10, report["scenarios"]
    assert report["metrics"]["failed"] == 0
    assert report["execution"] == "injected_test_executor"
    assert report["model_calls"] == report["upstream_writes"] == 0
    assert {case["id"] for case in report["scenarios"]} == set(rehearsal.SCENARIOS)
    checks = {check["name"] for case in report["scenarios"] for check in case["checks"]}
    assert {"saved_cursor", "no_duplicate_pr", "stop_settlement_once", "invalid_handoff_never_publishes",
            "review_recorded", "baseline_red_green_full_suite", "no_second_attempt"} <= checks
    public = json.dumps(report)
    assert "oss-autopilot-rehearsal-" not in public
    assert "synthetic-restart-chat" in public  # Explicit fixture identity, no real chat export.


def test_changed_controller_behavior_fails_rehearsal(monkeypatch):
    monkeypatch.setattr(rehearsal, "SCENARIOS", ("attempt_budget",))
    monkeypatch.setattr(rehearsal.Desktop, "tick", lambda self: {"action": "dispatch"})
    result = rehearsal.run_rehearsal("unused", sandbox_factory=FixtureSandbox,
                                     image_resolver=lambda _: "sha256:" + "a" * 64)
    assert result["metrics"]["failed"] == 1
    assert not result["scenarios"][0]["checks"][0]["passed"]


def test_missing_image_fails_before_scenarios(monkeypatch):
    monkeypatch.setattr(rehearsal, "Rehearsal", lambda *a: pytest.fail("must not create state"))

    def missing(_):
        raise ValueError("no local image")

    with pytest.raises(ValueError, match="no local image"):
        rehearsal.run_rehearsal("missing", image_resolver=missing)


@pytest.mark.parametrize("failed", [0, 1])
def test_cli_is_offline_writes_private_report_and_exits_nonzero_on_failure(
    report, tmp_path, monkeypatch, failed,
):
    monkeypatch.setattr(cli, "load", lambda *a: pytest.fail("must not load live config"))
    value = {**report, "metrics": {**report["metrics"], "failed": failed}}
    monkeypatch.setattr(rehearsal, "run_rehearsal", lambda image: value)
    path = tmp_path / "report.json"
    result = CliRunner().invoke(app, ["rehearse", "--output", str(path)])
    assert result.exit_code == failed, result.output
    assert json.loads(path.read_text()) == value
    assert path.stat().st_mode & 0o777 == 0o600


def test_cli_rejects_linked_output_before_running(tmp_path, monkeypatch):
    target = tmp_path / "target"
    target.write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(target)
    monkeypatch.setattr(rehearsal, "run_rehearsal", lambda *a: pytest.fail("must not run"))
    result = CliRunner().invoke(app, ["rehearse", "--output", str(link)])
    assert result.exit_code != 0
    assert target.read_text() == "keep"
