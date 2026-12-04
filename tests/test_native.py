import json
import os
import time

import pytest

from oss_contributor.config import Config, Repository
from oss_contributor.engine import Engine, check_regression_result, regression_argv
from oss_contributor.errors import ValidationFailure
from oss_contributor.models import CommandResult
from oss_contributor.native import bound_native_argv, check_native_regression
from oss_contributor.sandbox import DockerSandbox
from oss_contributor.store import Store


def case_source(language, *, left=2, right=3, expected=5):
    call = f"add({left}, {right})"
    if language == "rs":
        return (
            '#[path = "../src/calc.rs"] mod calc;\n'
            f"#[test] fn sums_inputs() {{ assert_eq!(calc::{call}, {expected}); }}\n"
        )
    header = "assert.h" if language == "c" else "cassert"
    return (
        f'#include <{header}>\n#include "../src/calc.{language}"\n'
        f"int main(void) {{ assert({call} == {expected}); return 0; }}\n"
    )


def regression_path(language):
    return f"tests/test_oss_regression_3.{language}"


@pytest.mark.parametrize("language", ["c", "cpp", "rs"])
def test_native_regression_binds_the_import_and_test_digest(language):
    path = regression_path(language)
    content = case_source(language)
    project_file = f"src/calc.{language}"
    assert check_native_regression(content, path).dependency == project_file
    changes = {project_file: "corrected code", path: content}
    argv = bound_native_argv(path, content, {project_file: "previous code"}, changes)
    assert argv[:-1] == regression_argv(path)[:-1]
    for base, patch in [({}, changes), ({project_file: "previous code"}, {path: content})]:
        with pytest.raises(ValidationFailure, match="directly import"):
            bound_native_argv(path, content, base, patch)
    # Output from a project process, by itself, is never a native assertion record.
    for output in ("assertion failed", json.dumps({"path": path, "sha256": "wrong", "matched": False})):
        with pytest.raises(ValidationFailure):
            check_regression_result(None, CommandResult(argv=argv, code=1, output=output), expect_failure=True)


@pytest.mark.parametrize(("language", "old", "new"), [
    ("c", "../src/calc.c", "../../outside.c"),
    ("cpp", "add(2, 3)", "5"),
    ("rs", "calc::add", "another::add"),
    ("rs", "#[test]", "#[test] #[ignore]"),
    ("c", "assert(add(2, 3) == 5);", 'puts("assertion failed");'),
    ("c", "add(2, 3)", "add(2, 3) + 0"),
])
def test_native_regression_refuses_unbound_or_unsupported_cases(language, old, new):
    with pytest.raises(ValidationFailure):
        check_native_regression(case_source(language).replace(old, new), regression_path(language))


def test_rust_boolean_function_assertion():
    content = '#[path="../src/calc.rs"] mod calc; #[test] fn parity(){assert!(calc::even(2));}'
    case = check_native_regression(content, regression_path("rs"))
    assert case.dependency == "src/calc.rs"
    assert case.predicate == "calc::even(2)"


docker = pytest.mark.skipif(os.environ.get("OSS_TEST_DOCKER") != "1", reason="requires the native Docker runner")


@pytest.mark.docker
@docker
@pytest.mark.parametrize("language", ["c", "cpp", "rs"])
def test_offline_native_engine_red_green_and_existing_suite(language, tmp_path):
    original = (
        "pub fn add(a: i32, b: i32) -> i32 { a - b }\n" if language == "rs"
        else "int add(int a, int b) { return a - b; }\n"
    )
    project = f"src/calc.{language}"
    existing = f"tests/baseline.{language}"
    binary = "/opt/venv/native-baseline"
    compilers = {"c": ["/usr/bin/gcc"], "cpp": ["/usr/bin/g++"], "rs": ["/usr/bin/rustc", "--test"]}
    repo = Repository(name="owner/fixture", image=os.environ.get("OSS_TEST_RUNNER_IMAGE", "oss-contributor-runner:0.1"),
                      install=[], tests=[[*compilers[language], existing, "-o", binary], [binary]])
    config = Config(state_dir=tmp_path)
    store = Store(config)
    try:
        engine = Engine(config, store)
        path = regression_path(language)
        changes = {project: original.replace("a - b", "a + b"), path: case_source(language)}
        base = {project: original, existing: case_source(language, left=0, right=0, expected=0)}
        report = engine.validate(repo, base, changes, path, "a" * 40, time.monotonic() + 120)
        assert report.passed, report.failure
        assert [cmd.code for cmd in report.commands] == [0, 0, 1, 0, 0, 0]
        red, green = (json.loads(cmd.output) for cmd in report.commands[2:4])
        assert red == {**green, "matched": False}
        assert green["matched"] and green["path"] == path
        assert report.evidence_digest == engine.validation_digest(repo, "a" * 40, changes, path)
    finally:
        store.close()


@pytest.mark.docker
@docker
@pytest.mark.parametrize(("language", "body", "message"), [
    ("c", "int add(int a, int b) { return not_declared; }", "compile/link"),
    ("cpp", "int add(int, int);", "compile/link"),
    ("rs", 'pub fn add(_: i32, _: i32) -> i32 { panic!("assertion failed"); }', "did not return"),
    ("c", '#include <stdio.h>\n#include <stdlib.h>\nint add(int a,int b){puts("assertion failed");exit(1);}',
     "did not return"),
    ("c", "#define NDEBUG\n#undef assert\n#define assert(x) ((void)0)\nint add(int a,int b){return 0;}",
     "disagrees"),
])
def test_native_build_skip_panic_and_output_are_inconclusive(language, body, message):
    repo = Repository(name="owner/fixture", image=os.environ.get("OSS_TEST_RUNNER_IMAGE", "oss-contributor-runner:0.1"), install=[])
    path = regression_path(language)
    with DockerSandbox(repo, {path: case_source(language), f"src/calc.{language}": body}, time.monotonic() + 90) as box:
        result = box.command(regression_argv(path))
        with pytest.raises(ValidationFailure, match=message):
            check_regression_result(box, result, expect_failure=True)
