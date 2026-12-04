import hashlib
import json
import os
from pathlib import Path

import pytest
from conftest import FixtureSandbox
from test_desktop import complete, handoff

from oss_contributor.desktop import Desktop, handoff_regression
from oss_contributor.engine import Engine, check_regression_result, regression_argv
from oss_contributor.models import Assessment, CommandResult, Regression, Repair, ReviewEvent
from oss_contributor.native import RUNNER_PREFIX
from oss_contributor.process import ContributorError
from oss_contributor.regression_paths import ticket_regression_paths
from oss_contributor.sandbox import DockerSandbox
from oss_contributor.worker_tools import WorkerTools


def arithmetic_case(language):
    suffix = {"c": "c", "cpp": "cpp", "rust": "rs"}[language]
    source_path = f"src/calc.{suffix}"
    if language == "rust":
        original = "pub fn add(a: i32, b: i32) -> i32 { a - b }\n"
        fixture = (
            '#[path = "../src/calc.rs"] mod calc;\n'
            "#[test] fn regression() { assert_eq!(calc::add(2, 3), 5); }\n"
        )
    else:
        original = "int add(int a, int b) { return a - b; }\n"
        fixture = (
            f'#include <assert.h>\n#include "../{source_path}"\n'
            "int main(void) { assert(add(2, 3) == 5); return 0; }\n"
        )
    return source_path, original, original.replace("a - b", "a + b"), fixture


def test_ticket_reserves_one_matching_native_regression(rig):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    data = desktop.job(action["ticket"])["data"]
    paths = data["native_regression_paths"]
    assert paths == {
        "c": "tests/test_oss_regression_1.c",
        "cpp": "tests/test_oss_regression_1.cpp",
        "rust": "tests/test_oss_regression_1.rs",
    }
    assert all(path in action["prompt"] for path in paths.values())
    assert handoff_regression(data, {paths["c"]: "test", "src/header.h": "fix"}) == paths["c"]
    with pytest.raises(ContributorError, match="multiple reserved"):
        handoff_regression(data, {paths["c"]: "one", data["regression_path"]: "two"})
    with pytest.raises(ContributorError, match="corresponding native regression"):
        handoff_regression(data, {paths["c"]: "test", "src/calc.rs": "fix"})


@pytest.mark.parametrize("action_name", ["repo_apply", "regression_write", "finish"])
def test_legacy_ticket_cannot_edit_native_source_or_claim_new_regression(rig, tmp_path, action_name):
    desktop = Desktop(rig[4])
    action = desktop.tick()
    job = desktop.job(action["ticket"])
    path = job["data"].pop("native_regression_paths")["c"]
    rig[1].save_desktop_job(job)
    source, _, fix, fixture = arithmetic_case("c")
    if action_name == "finish":
        complete(desktop, action, tmp_path, changes={source: fix, path: fixture})
        task = rig[1].get(action["task_id"])
        assert task["status"] == "failed"
        assert "corresponding native regression" in task["data"]["reason"]
        assert not rig[2].published
        return

    desktop.attach(action["ticket"], "legacy-functional-worker")
    args = {"changes": {source: fix}} if action_name == "repo_apply" else {"path": path, "content": fixture}
    with WorkerTools(action["job_path"], github=rig[2], sandbox_factory=FixtureSandbox) as worker:
        with pytest.raises(ContributorError, match="regression|reserved"):
            worker.tool(action_name, args)


class ArithmeticSandbox(FixtureSandbox):
    """Simulate only the known arithmetic compiler result in the default controller suite."""

    def command(self, argv):
        if argv[:len(RUNNER_PREFIX)] != RUNNER_PREFIX:
            return super().command(argv)
        path, expected_digest = argv[-2:]
        language = {".c": "c", ".cpp": "cpp", ".rs": "rust"}[Path(path).suffix]
        source, original, fixed, fixture = arithmetic_case(language)
        files = self.snapshot()
        assert files[path] == fixture
        assert files[source] in {original, fixed}
        digest = hashlib.sha256(files[path].encode()).hexdigest()
        assert not expected_digest or expected_digest == digest
        matched = files[source] == fixed
        return CommandResult(argv=argv, code=int(not matched), output=json.dumps({
            "path": path, "sha256": digest, "matched": matched,
        }))


@pytest.mark.parametrize("backend", [
    ArithmeticSandbox,
    pytest.param(DockerSandbox, marks=[
        pytest.mark.docker,
        pytest.mark.skipif(os.environ.get("OSS_TEST_DOCKER") != "1", reason="requires the managed Docker runner"),
    ]),
])
@pytest.mark.parametrize(("mode", "language"), [("desktop", "c"), ("desktop", "cpp"), ("standalone", "rust")])
def test_native_arithmetic_repair_through_controller(rig, monkeypatch, mode, language, backend):
    config, store, github, codex, _ = rig
    config.repositories[0].image = os.environ.get("OSS_TEST_RUNNER_IMAGE", config.repositories[0].image)
    source, original, fixed, fixture = arithmetic_case(language)
    github.files[source] = original
    github.issue_value.body = f"Calling add(2, 3) in {source} returns -1. Expected 5."
    engine = Engine(config, store, github, codex, backend)
    changes = {source: fixed}

    if mode == "standalone":
        original_ask = codex.ask

        def scripted(schema, prompt, sandbox, deadline, writable=False):
            if schema is Regression:
                return Regression(language=language, content=fixture, explanation="positive sum")
            if schema is Repair:
                sandbox.tool("repo_apply", {"changes": changes}, writable=writable)
                return Repair(summary="Add operands", root_cause="subtraction", evidence=["sum of 2 and 3"])
            assessment = original_ask(schema, prompt, sandbox, deadline, writable)
            assert schema is Assessment
            return assessment.model_copy(update={"expected_scope": [source]})

        monkeypatch.setattr(codex, "ask", scripted)
        ident = store.create_task(github.issue_value)
        engine.process(store.get(ident))
    else:
        desktop = Desktop(engine)
        action = desktop.tick()
        ident = action["task_id"]
        desktop.attach(action["ticket"], "functional-worker")
        job = desktop.job(action["ticket"])["data"]
        path = job["native_regression_paths"][language]
        with WorkerTools(action["job_path"], github=github, sandbox_factory=backend) as worker:
            worker.tool("regression_write", {"path": path, "content": fixture})
            command = {"argv": regression_argv(path)}
            red = CommandResult.model_validate(worker.tool("sandbox_exec", command))
            check_regression_result(worker.box, red, expect_failure=True)
            worker.tool("repo_apply", {"changes": changes})
            green = CommandResult.model_validate(worker.tool("sandbox_exec", command))
            check_regression_result(worker.box, green, expect_failure=False)
        desktop.confirm_stopped(action["ticket"], "functional-worker")
        handoff_path = Path(action["handoff_path"])
        handoff_path.write_text(handoff(action, changes={**changes, path: fixture}).model_dump_json())
        desktop.finish(action["ticket"], handoff_path)

    task = store.get(ident)
    assert task["status"] == "open", task["data"].get("reason")
    assert task["data"]["report"]["passed"]
    assert task["data"]["changes"] == {source: fixed, task["data"]["regression_path"]: fixture}
    assert len(github.published) == 1
    if mode == "desktop":
        github.state.events = [ReviewEvent(id="review:documentation", body="Please document the function.")]
        store.set_meta("desktop_last_watch", "0")
        revision = desktop.tick()
        assert revision["action"] == "dispatch"
        pinned = desktop.job(revision["ticket"])["data"]
        assert ticket_regression_paths(pinned) == [path]
        assert pinned["prior_changes"] == task["data"]["changes"]
