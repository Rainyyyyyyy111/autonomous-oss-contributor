import io
import tarfile

import pytest
from conftest import BASE, FIX, REGRESSION, FixtureSandbox
from test_native import case_source, regression_path

from oss_contributor.config import Limits, Repository
from oss_contributor.config import TestExpectationEdit as ExpectationEdit
from oss_contributor.models import Issue
from oss_contributor.process import ContributorError
from oss_contributor.safety import (
    check_regression,
    eligibility,
    is_test,
    safe_path,
    unpack_archive,
    validate_changes,
)


@pytest.mark.parametrize(
    "path",
    [
        "../auth.json",
        "/etc/passwd",
        "a/../../auth.json",
        "a//b",
        "./a",
        "a\\b",
        ".git/config",
        "x/../y",
        "a\nfile",
    ],
)
def test_path_escape_rejected(path):
    with pytest.raises(ContributorError):
        safe_path(path)


@pytest.mark.parametrize("type_", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE])
def test_archive_special_files_rejected(type_):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        member = tarfile.TarInfo("repo/file")
        member.type = type_
        member.linkname = "/Users/example/.codex/auth.json"
        archive.addfile(member)
    with pytest.raises(ContributorError):
        unpack_archive(stream.getvalue())


def test_binary_assets_preserved_without_execution():
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        member = tarfile.TarInfo("repo/logo.png")
        member.size = 3
        archive.addfile(member, io.BytesIO(b"\x89\x00\xff"))
    assert unpack_archive(stream.getvalue())["logo.png"].startswith("\x00base64:")


def test_normal_large_fixture_is_preserved():
    raw = b"\x00" * 700_000
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        member = tarfile.TarInfo("repo/fixtures/sample.bin")
        member.size = len(raw)
        archive.addfile(member, io.BytesIO(raw))
    import base64

    from oss_contributor.safety import BINARY_PREFIX

    encoded = unpack_archive(stream.getvalue())["fixtures/sample.bin"]
    assert base64.b64decode(encoded[len(BINARY_PREFIX) :]) == raw


def test_oversized_archive_member_is_rejected():
    from oss_contributor.safety import MAX_FILE

    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        member = tarfile.TarInfo("repo/fixtures/oversized.bin")
        member.size = MAX_FILE + 1
        archive.addfile(member, io.BytesIO(b"x" * member.size))
    with pytest.raises(ContributorError, match="file too large"):
        unpack_archive(stream.getvalue())


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/test.yml",
        "pyproject.toml",
        "setup.py",
        "conftest.py",
        "tests/test_existing.py",
        ".env",
        "AGENTS.md",
    ],
)
def test_protected_and_existing_tests_cannot_change(path):
    final = {**BASE, "calc.py": FIX, "tests/test_oss_regression_1.py": REGRESSION, path: "pass\n"}
    with pytest.raises(ContributorError):
        validate_changes(BASE, final, "tests/test_oss_regression_1.py", Limits())


@pytest.mark.parametrize("change", ["allowed", "other_method", "fewer_checks", "changed_input",
                                    "dynamic_expected", "new_suppression", "no_source", "no_regression"])
def test_scoped_existing_expectation_edit(change):
    path = "tests/test_existing.py"
    regression = "tests/test_oss_regression_1.py"
    edit = ExpectationEdit(repository="owner/demo", number=1, path=path, class_name="Existing",
                           method="test_previous", replacement="test_current")
    original = (
        "class Existing:\n"
        "    def test_previous(self):\n"
        "        self.assertEqual(add(2, 3), -1)  # fmt: skip\n"
        "        self.assertEqual(add(0, 0), 0)\n"
        "\n    def test_unchanged(self):\n"
        "        self.assertEqual(add(0, 0), 0)\n"
    )
    updated = original.replace("test_previous", "test_current").replace("add(2, 3), -1", "add(2, 3), 5")
    base = {**BASE, path: original}
    final = {**base, "calc.py": FIX, regression: REGRESSION, path: updated}
    if change == "allowed":
        with pytest.raises(ContributorError, match="existing or unrelated test"):
            validate_changes(base, final, regression, Limits())
        accepted, _, _ = validate_changes(base, final, regression, Limits(), expectation_edit=edit)
        assert accepted == {"calc.py": FIX, path: updated, regression: REGRESSION}
        return
    if change == "other_method":
        final[path] = updated + "\n    def test_unrelated(self):\n        assert False\n"
    elif change == "fewer_checks":
        final[path] = updated.replace("        self.assertEqual(add(2, 3), 5)  # fmt: skip\n", "")
    elif change == "changed_input":
        final[path] = updated.replace("add(2, 3), 5", "add(0, 0), 0")
    elif change == "dynamic_expected":
        final[path] = updated.replace("add(2, 3), 5", "add(2, 3), add(2, 3)")
    elif change == "new_suppression":
        final[path] = updated.replace("assertEqual(add(0, 0), 0)", "assertEqual(add(0, 0), 0)  # fmt: skip", 1)
    elif change == "no_source":
        final["calc.py"] = BASE["calc.py"]
    else:
        del final[regression]
    with pytest.raises(ContributorError, match="existing or unrelated test|adds skipping|no source fix|new regression"):
        validate_changes(base, final, regression, Limits(), expectation_edit=edit)


@pytest.mark.parametrize(
    "text",
    [
        "import pytest\n@pytest.mark.skip\ndef test_x(): assert False",
        "import pytest\ndef test_x(): pytest.xfail(); assert False",
        "def test_x(): pass",
        "def test_x(): eval('1'); assert True",
    ],
)
def test_regression_cannot_skip_or_remove_assertions(text):
    with pytest.raises(ContributorError):
        check_regression(text)


@pytest.mark.parametrize(
    "policy",
    [
        "No AI contributions.",
        "We do not accept LLM generated fixes.",
        "禁止提交自动修复",
        "AI changes are prohibited. No bots allowed.",
    ],
)
def test_project_policy_is_enforced(policy):
    issue = Issue(
        repo="o/r", number=1, title="Bug", body="Detailed reproduction " * 5, policy=policy
    )
    assert eligibility(issue, Repository(name="o/r", contribution_policy_reviewed=True))


def test_claimed_issue_is_skipped():
    issue = Issue(
        repo="o/r",
        number=1,
        title="Bug",
        body="Detailed reproduction " * 5,
        comments=[{"body": "I'm working on this issue", "authorAssociation": "NONE"}],
    )
    assert "working" in eligibility(
        issue, Repository(name="o/r", contribution_policy_reviewed=True)
    )


@pytest.mark.parametrize(("role", "assignee", "suffix", "expected"), [
    ("OWNER", "operator", " Please include both cases.", None),
    ("OWNER", "someone-else", "", "working on the issue"),
    ("NONE", "operator", "", "working on the issue"),
    ("OWNER", "operator", " Someone else has a PR already opened.", "working on the issue"),
    ("OWNER", "operator", " Please stop working on this.", "requested stopping"),
])
def test_maintainer_assignment_acknowledgement_preserves_other_conflicts(role, assignee, suffix, expected):
    issue = Issue(
        repo="o/r", number=1, title="Bug", body="Detailed reproduction " * 5,
        assigned_to_viewer=assignee,
        comments=[{"body": f"Thanks @Operator, assigned to you.{suffix}", "authorAssociation": role}],
    )
    reason = eligibility(issue, Repository(name="o/r", contribution_policy_reviewed=True))
    if expected:
        assert reason and expected in reason
    else:
        assert reason is None


def test_cla_requires_explicit_local_prerequisite():
    issue = Issue(
        repo="o/r",
        number=1,
        title="Bug",
        body="Detailed reproduction " * 5,
        policy="Please sign our CLA before contributing.",
    )
    assert "CLA" in eligibility(issue, Repository(name="o/r", contribution_policy_reviewed=True))


def test_line_limit_counts_test_and_source():
    final = {**BASE, "calc.py": FIX, "tests/test_oss_regression_1.py": REGRESSION}
    with pytest.raises(ContributorError, match="limit"):
        validate_changes(BASE, final, "tests/test_oss_regression_1.py", Limits(max_lines=2))


def test_offline_llm_test_guidance_preserves_separate_contribution_bans():
    from oss_contributor.safety import restricts_automated_contributions

    guidance = "Use local fixtures. Tests must not call real LLM or search APIs; use mocks."
    assert not restricts_automated_contributions(guidance)
    assert restricts_automated_contributions(guidance + " No AI-generated PRs.")
    assert restricts_automated_contributions("Tests must not be AI-generated.")


@pytest.mark.parametrize(
    "guidance",
    [
        "Verdicts must not depend on an LLM. AI features stay optional.",
        "This report does not request automatic overwrite, resume or deletion.",
    ],
)
def test_runtime_restrictions_preserve_separate_contribution_bans(guidance):
    from oss_contributor.safety import restricts_automated_contributions

    assert not restricts_automated_contributions(guidance)
    assert restricts_automated_contributions(guidance + " No AI-generated PRs.")
    assert restricts_automated_contributions("No automated contributions. " + guidance)


@pytest.mark.parametrize(("source", "language"), [
    ("src/calc.c", "c"), ("include/calc.h", "c"), ("include/calc.h", "cpp"),
    ("src/calc.C", "cpp"), ("include/calc.hpp", "cpp"), ("src/calc.rs", "rs"),
])
def test_native_fix_and_assertion_share_a_language_and_line_budget(source, language):
    path = regression_path(language)
    before = ("pub fn add(x: i32, y: i32) -> i32 { x - y }" if language == "rs"
              else "int add(int x, int y) { return x - y; }")
    after = before.replace("x - y", "x + y")
    assertion = case_source(language).replace("../src/calc." + language, "../" + source)
    base = {source: before}
    final = {source: after, path: assertion}
    changes, added, removed = validate_changes(base, final, path, Limits())
    assert changes == final
    assert (added, removed) == (len(assertion.splitlines()) + 1, 1)
    with pytest.raises(ContributorError, match="line limit"):
        validate_changes(base, final, path, Limits(max_lines=2))


@pytest.mark.parametrize(("path", "regression"), [
    ("src/calc.c", "rs"), ("src/calc.rs", "python"), ("src/calc.cpp", "c"),
    ("src/calc.py", "cpp"), ("src/calc.js", "rs"),
])
def test_native_patch_rejects_unverified_languages(path, regression):
    assertion = REGRESSION if regression == "python" else case_source(regression)
    destination = regression_path("py" if regression == "python" else regression)
    with pytest.raises(ContributorError, match="matching language"):
        validate_changes({path: "previous"}, {path: "updated", destination: assertion}, destination, Limits())


@pytest.mark.parametrize("path", [
    "src/CalcTest.cpp", "lib/calc_spec.cc", "src/testCalc.h", "src/UnitTests/legacy.c", "src/tests.rs",
])
def test_native_existing_test_names_are_protected(path):
    assert is_test(path)


@pytest.mark.parametrize(("path", "protected_text"), [
    ("src/calc.rs", "#[cfg(any(test, feature = \"fixture\"))]\nmod internal_tests {}"),
    ("src/calc.rs", "#[test] fn existing() {}"), ("src/calc.cpp", "TEST(Sum, Existing) {}"),
    ("src/calc.cpp", "#define NDEBUG"), ("src/calc.c", "/* NOLINTBEGIN */"),
    ("src/calc.rs", "#[allow(unused)]"), ("src/calc.rs", "unsafe fn existing() {}"),
])
def test_embedded_tests_and_native_suppressions_block_removal_and_addition(path, protected_text):
    language = path.split(".")[-1]
    destination = regression_path(language)
    for original, updated in ((protected_text, "clean"), ("clean", protected_text)):
        repo = {path: original}
        with FixtureSandbox(None, repo, 0) as box:
            with pytest.raises(ContributorError, match="native"):
                box.tool("repo_apply", {"changes": {path: updated}}, writable=True)
            assert box.snapshot() == repo
        with pytest.raises(ContributorError, match="native"):
            validate_changes(repo, {path: updated, destination: case_source(language)}, destination, Limits())


@pytest.mark.parametrize("absolute", ["crate/build.rs", "crate/hook.rs", "crate/fixtures_dir/check.rs"])
def test_custom_cargo_build_and_test_target_remain_protected(absolute):
    base = {
        "crate/Cargo.toml": '[package]\nname = "calc"\nbuild = "./hook.rs"\n'
                             '[[test]]\nname = "integration"\npath = "fixtures_dir/check.rs"\n',
        absolute: "fn main() {}",
    }
    destination = regression_path("rs")
    changes = {absolute: "fn main() { }"}
    with FixtureSandbox(None, base, 0) as box:
        with pytest.raises(ContributorError):
            box.tool("repo_apply", {"changes": changes}, writable=True)
    with pytest.raises(ContributorError, match="protected"):
        validate_changes(base, {**base, **changes, destination: case_source("rs")}, destination, Limits())


def test_rust_procedural_macro_scope_and_unrelated_manifest_fixture():
    path = "src/calc.rs"
    base = {path: "pub fn add(a: i32, b: i32) -> i32 { a - b }", "fixtures/bad/Cargo.toml": "[incomplete"}
    changes = {path: base[path].replace("a - b", "a + b"), regression_path("rs"): case_source("rs")}
    validate_changes(base, {**base, **changes}, regression_path("rs"), Limits())
    base["Cargo.toml"] = '[package]\nname = "calc"\n[lib]\nproc-macro = true'
    with pytest.raises(ContributorError, match="procedural macro"):
        validate_changes(base, {**base, **changes}, regression_path("rs"), Limits())
