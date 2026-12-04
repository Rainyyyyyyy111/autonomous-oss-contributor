from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from oss_contributor import github, sandbox
from oss_contributor.config import Repository
from oss_contributor.errors import CommandTimeout, EnvironmentFailure
from oss_contributor.models import CommandResult
from oss_contributor.retries import RetryBudget, RetryPolicy


def test_repository_archive_has_its_own_window_and_shares_retry_budget(monkeypatch):
    adapter = github.GitHub()
    adapter.retry_policy = RetryPolicy(
        base_delay_seconds=0,
        archive_attempt_timeout_seconds=24,
        archive_max_elapsed_seconds=40,
    )
    adapter.retry_budget = RetryBudget(adapter.retry_policy)
    download = Mock(side_effect=[CommandTimeout("archive timed out"), (0, b"fixture", 0)])
    monkeypatch.setattr(github, "run_bytes", download)
    monkeypatch.setattr(github, "unpack_archive", lambda payload: {"source.py": payload.decode()})

    assert adapter.snapshot("owner/project", "a" * 40) == {"source.py": "fixture"}

    assert download.call_count == 2
    assert all(20 < call.kwargs["timeout"] <= 24 for call in download.call_args_list)
    assert adapter.retry_budget.used == 1
    assert adapter.retry_policy.attempt_timeout_seconds == 5
    assert adapter.retry_policy.max_elapsed_seconds == 15
    assert adapter.deadline is None


def test_repository_archive_is_clamped_to_task_deadline(monkeypatch):
    adapter = github.GitHub()
    download = Mock(return_value=(0, b"fixture", 0))
    monkeypatch.setattr(github, "run_bytes", download)
    monkeypatch.setattr(github, "unpack_archive", lambda payload: {})

    with adapter.bounded(github.time.monotonic() + 8):
        assert adapter.snapshot("owner/project", "a" * 40) == {}

    assert 5 < download.call_args.kwargs["timeout"] <= 8


def test_install_stage_shares_deadline_and_keeps_normal_command_limit(monkeypatch):
    clock = [1_000.0]
    monkeypatch.setattr(sandbox.time, "monotonic", lambda: clock[0])
    repo = Repository(name="owner/project", install=[["python", "a"], ["python", "b"]])
    box = sandbox.DockerSandbox(repo, {}, deadline=1_400)
    monkeypatch.setattr(box, "install_network", nullcontext)

    def run(argv, **kwargs):
        clock[0] += 135
        return CommandResult(argv=argv, code=0, output="")

    commands = Mock(side_effect=run)
    monkeypatch.setattr(sandbox, "run_command", commands)

    assert len(box.install()) == 2
    assert [call.kwargs["timeout"] for call in commands.call_args_list] == [400, 265]
    assert all(
        "HTTPS_PROXY=http://pypi-proxy:8888" in call.args[0] for call in commands.call_args_list
    )
    assert all("UV_CONCURRENT_DOWNLOADS=8" in call.args[0] for call in commands.call_args_list)
    box.command(["python", "test"])
    assert commands.call_args.kwargs["timeout"] == 120
    assert "HTTPS_PROXY=http://pypi-proxy:8888" not in commands.call_args.args[0]
    assert "UV_CONCURRENT_DOWNLOADS=8" not in commands.call_args.args[0]


def test_install_timeout_is_terminal_and_uses_the_stage_cap(monkeypatch):
    monkeypatch.setattr(sandbox.time, "monotonic", lambda: 1_000.0)
    repo = Repository(name="owner/project", install=[["python", "a"], ["python", "b"]])
    box = sandbox.DockerSandbox(repo, {}, deadline=2_000)
    monkeypatch.setattr(box, "install_network", nullcontext)
    commands = Mock(side_effect=CommandTimeout("docker exec timed out"))
    monkeypatch.setattr(sandbox, "run_command", commands)

    with pytest.raises(EnvironmentFailure, match="dependency installation timed out"):
        box.install()

    assert commands.call_count == 1
    assert commands.call_args.kwargs["timeout"] == 600
