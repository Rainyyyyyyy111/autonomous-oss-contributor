from __future__ import annotations

import ast
import base64
import difflib
import io
import re
import tarfile
import textwrap
import tomllib
from pathlib import PurePosixPath
from posixpath import normpath

from .config import AdmittedRepository, Limits, RegressionPlacement, Repository, TestExpectationEdit
from .errors import PermissionDenied, ValidationFailure
from .models import Issue
from .native import check_native_regression
from .native_paths import NATIVE_SUFFIXES, native_languages, native_regression_language
from .process import ContributorError

MAX_FILE = 4 * 1024 * 1024
MAX_ARCHIVE = 40_000_000
BINARY_PREFIX = "\x00base64:"
FORMAT_SKIP = "  # fmt: skip"
JAVASCRIPT_SUFFIXES = (".js", ".mjs", ".cjs")
SOURCE_SUFFIXES = (".py", *JAVASCRIPT_SUFFIXES, *NATIVE_SUFFIXES)
IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "node_modules",
    ".tox",
    ".nox",
    "build",
    "dist",
}
PROTECTED = re.compile(
    r"(^|/)(\.github|\.gitlab|\.circleci|\.buildkite|\.codex|\.agents|\.git|"
    r"\.env[^/]*|credentials[^/]*|secrets?[^/]*|AGENTS\.md|CLAUDE\.md|"
    r"pyproject\.toml|setup\.(py|cfg)|tox\.ini|pytest\.ini|conftest\.py|"
    r"requirements[^/]*|[^/]*lock[^/]*|Dockerfile[^/]*|Makefile|\.pre-commit-config\.yaml|"
    r"package\.json|\.[^/]+rc\.(?:js|mjs|cjs)|[^/]+[.-]config\.(?:js|mjs|cjs)|"
    r"Cargo\.toml|build\.rs|\.cargo|cmake|CMakeFiles|CMakeLists\.txt|[^/]+\.cmake|meson\.(?:build|options)|"
    r"BUILD(?:\.bazel)?|WORKSPACE(?:\.bazel)?)(/|$)",
    re.I,
)
STOP = re.compile(
    r"\b(stop|do not|don't|no longer)\b.{0,55}\b(bot|agent|automat|contribut|working)|"
    r"\bplease (close|withdraw)\b|停止.*(机器人|贡献|修复)",
    re.I | re.S,
)
CLAIM = re.compile(
    r"\b(i(?:'m| am|’m|'ll| will)?|we(?:'re| are)?)\s+"
    r"(?:currently\s+)?(?:working on|taking|will take|can take|would like to (?:work|take))|"
    r"\b(?:assigned to|in progress|PR (?:is |already )?opened)\b|"
    r"我.*(正在修|来修|处理这个|认领)",
    re.I,
)
CLAIM_CONFLICT = "a public comment indicates someone may be working on the issue"
MAINTAINERS = {"OWNER", "MEMBER", "COLLABORATOR"}
SECURITY_REPAIR = re.compile(
    r"\b(?:exploit(?:s|ed|ing|ation|able|ability)?|vulnerabilit(?:y|ies)|vulnerable|"
    r"security[ -](?:issues?|bug|flaw|advisory|testing|patch|regression|audit|risk)|"
    r"unsafe\s+(?:blocks?|code|Rust|fn|trait|impl|extern|pointer|FFI)|"
    r"unsound(?:ness)?|CVE(?:-\d+)?|GHSA(?:-[\w-]+)?|CWE-\d+|RCE|XSS|CSRF|SSRF|"
    r"ASan|UBSan|AddressSanitizer|UndefinedBehaviorSanitizer|"
    r"(?:heap|stack|buffer)[ -](?:over(?:flow|read|write|run)|under(?:flow|read|write|run)|corruption)|"
    r"(?:out[ -]of[ -]bounds|OOB)[ -](?:read|write)|use[ -]after[ -]free|double[ -]free|dangling[ -]pointer|"
    r"(?:invalid|null)[ -]pointer[ -]dereference|seg(?:mentation[ -]fault|fault)|"
    r"undefined[ -]behaviou?r|memory[ -](?:corruption|disclosure|safety)|"
    r"(?:remote[ -])?code[ -]execution|privilege[ -]escalation|sandbox[ -]escape|"
    r"auth(?:entication|ori[sz]ation)?[ -]bypass|denial[ -]of[ -]service|sql[ -]injection|path[ -]traversal|"
    r"penetration[ -]test(?:ing)?|shellcode|malware)\b|\bunsafe\s*\{|"
    r"漏洞|攻击载荷|缓冲[区區][溢越]出|内存(?:越界|破坏|安全)|記憶體(?:越界|破壞|安全)|"
    r"越[权權]|提[权權]|[远遠]程代[码碼][执執]行|安全(?:缺陷|问题|問題|公告)",
    re.I,
)
SECURITY_LABEL = re.compile(r"(?:(?:type|kind|area|topic)\s*[:/\-]\s*)?(?:security|unsafe|memory[ -]safety)", re.I)


def security_repair_text(text: str) -> bool:
    """Exclude security reports and memory-safety work from autonomous repairs."""
    return bool(SECURITY_REPAIR.search(text))


def security_repair_reason(issue: Issue) -> str | None:
    flagged_label = any(SECURITY_LABEL.fullmatch(label.strip()) for label in issue.labels)
    texts = (issue.title, issue.body, *issue.labels, *(c.get("body") or "" for c in issue.comments))
    if flagged_label or any(security_repair_text(text) for text in texts):
        return "security or memory-safety work is outside ordinary source repairs"
    return None


BAN = re.compile(
    r"\b(no|not|don't|do not|prohibit\w*|ban\w*|reject\w*)\b[^.\n]{0,100}"
    r"\b(ai|llm|automat\w*|bots?)\b|"
    r"\b(ai|llm|bots?|automat\w*)\b[^.\n]{0,100}\b(prohibit\w*|banned|not accepted|not allowed)\b|"
    r"禁止[^\n]{0,40}(AI|自动|机器人)",
    re.I,
)

# A test isolation rule can appear alongside an independent authorship restriction.
OFFLINE_TEST_RULE = re.compile(
    r"(?:^|(?<=[.!?;]))[ \t]*(?:unit )?tests? must not call (?:real|live) "
    r"(?:LLM|AI)(?: or search)? APIs?(?=[.;!]|$)", re.I | re.M,
)
DETERMINISTIC_VERDICT_RULE = re.compile(
    r"\b(?:checks?|verdicts?) must not depend on (?:an? )?(?:LLMs?|AI)(?=[.;!]|$)",
    re.I | re.M,
)
DESTRUCTIVE_SCOPE_RULE = re.compile(
    r"\bthis (?:issue|report) does not request automatic (?:overwrite|resume|deletion)"
    r"(?:, (?:overwrite|resume|deletion))*(?:[,]? (?:or|and) (?:overwrite|resume|deletion))?"
    r"(?=[.;!]|$)",
    re.I | re.M,
)


def restricts_automated_contributions(text: str) -> bool:
    for runtime_rule in (OFFLINE_TEST_RULE, DETERMINISTIC_VERDICT_RULE, DESTRUCTIVE_SCOPE_RULE):
        text = runtime_rule.sub("", text)
    return bool(BAN.search(text))



def safe_path(path: str) -> str:
    p = PurePosixPath(path)
    if (
        not path
        or len(path) > 300
        or path != p.as_posix()
        or p.is_absolute()
        or any(part in {"", ".", ".."} for part in path.split("/"))
        or any(ord(c) < 32 for c in path)
        or "\\" in path
        or any(part in IGNORED_DIRS for part in p.parts)
    ):
        raise PermissionDenied(f"unsafe repository path: {path!r}")
    return path


def unpack_archive(payload: bytes) -> dict[str, str]:
    """Never extract an untrusted tar to the host filesystem."""
    if len(payload) > MAX_ARCHIVE:
        raise ContributorError("repository archive too large")
    files: dict[str, str] = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        for index, member in enumerate(archive):
            if index > 30_000:
                raise ContributorError("too many archive entries")
            parts = PurePosixPath(member.name).parts
            if len(parts) < 2:
                continue
            path = "/".join(parts[1:])
            if any(p in IGNORED_DIRS for p in parts[1:]):
                continue
            safe_path(path)
            if member.isdir():
                continue
            if not member.isfile():
                raise ContributorError("symlinks, hardlinks and special files are unsupported")
            if member.size > MAX_FILE:
                raise ContributorError(f"repository file too large: {path}")
            total += member.size
            if total > MAX_ARCHIVE:
                raise ContributorError("expanded archive too large")
            stream = archive.extractfile(member)
            assert stream is not None
            raw = stream.read(MAX_FILE + 1)
            try:
                content = raw.decode("utf-8")
                if "\x00" in content:
                    content = BINARY_PREFIX + base64.b64encode(raw).decode()
            except UnicodeDecodeError:
                content = BINARY_PREFIX + base64.b64encode(raw).decode()
            if path in files:
                raise ContributorError("duplicate archive entry")
            files[path] = content
    return files


def eligibility(issue: Issue, repo: Repository) -> str | None:
    if issue.state.lower() != "open":
        return "issue is no longer open"
    if issue.conflicts:
        return "; ".join(issue.conflicts)
    if isinstance(repo, AdmittedRepository):
        if not repo.policy_matches(issue.policy):
            return "contribution policy changed since automatic admission"
    elif not repo.contribution_policy_reviewed:
        return "repository contribution policy needs one-time local review"
    if reason := security_repair_reason(issue):
        return reason
    if restricts_automated_contributions(issue.policy):
        return "repository policy restricts AI/automated contributions"
    if (
        re.search(r"\bCLA\b|contributor licen[cs]e agreement", issue.policy, re.I)
        and not repo.cla_completed
    ):
        return "CLA prerequisite has not been completed"
    if len(issue.body.strip()) < 40:
        return "issue lacks sufficient reproduction detail"
    for comment in issue.comments:
        text = comment.get("body", "")
        maintainer = comment.get("authorAssociation") in MAINTAINERS
        if STOP.search(text) and maintainer:
            return "maintainer requested stopping automated work"
        assignee = issue.assigned_to_viewer
        if assignee and (comment.get("author") or {}).get("login", "").lower() == assignee.lower():
            continue
        if assignee and maintainer:
            text = re.sub(
                rf"^\s*(?:Thanks\s+)?@{re.escape(assignee)},\s+(?:I've\s+|I\s+)?assigned (?:it )?to you[.!](?=\s|$)",
                "", text, count=1, flags=re.I,
            )
        if CLAIM.search(text):
            return CLAIM_CONFLICT
    return None


def is_test(path: str) -> bool:
    parts = PurePosixPath(path).parts
    name = parts[-1] if parts else ""
    return (
        any(p in {"test", "tests", "testing", "__tests__", "__mocks__", "__snapshots__"} for p in parts)
        or name.startswith("test_")
        or name.endswith("_test.py")
        or (native_languages(path) and (
            any(p.lower() in {"test", "tests", "testing", "unittest", "unittests", "gtest", "fixtures",
                              "testdata", "spec", "specs", "benches", "fuzz"} for p in parts[:-1])
            or bool(re.search(r"(?:^|[_\-.])(?:tests?|specs?|unittests?)(?:$|[_\-.])",
                              PurePosixPath(name).stem, re.I))
            or bool(re.search(r"(?:Tests?|Specs?)$|^(?:test|Test)[A-Z]", PurePosixPath(name).stem))
        ))
        or (name.endswith(JAVASCRIPT_SUFFIXES) and (
            any(p in {"spec", "specs", "e2e"} for p in parts[:-1])
            or PurePosixPath(name).stem in {"test", "setupTests", "jest.setup", "vitest.setup"}
            or name.startswith("test-")
            or PurePosixPath(name).stem.endswith((".test", ".spec", ".e2e", "-test", "_test", "-spec", "_spec"))
        ))
    )


NATIVE_TEST_MARKER = re.compile(
    r"#\s*!?\s*\[\s*(?:[\w:]+::)?(?:test|rstest|test_case|bench|ignore)\b|"
    r"#\s*!?\s*\[\s*cfg(?:_attr)?\s*\([^\]]*?\btest\b|"
    r"#\s*(?:if(?:n?def)?|elif)\b[^\n]*\b(?:UNIT_TESTS?|TESTING|BUILD_TESTING)\b|"
    r"\bmod\s+tests?\b|^[ \t]*//[/!][^\n]*`{3}|"
    r"\b(?:TEST(?:_F|_P|_CASE(?:_METHOD)?|_SUITE)?|TYPED_TEST(?:_P)?|"
    r"TEMPLATE_TEST_CASE|SCENARIO|BOOST_(?:AUTO|FIXTURE|DATA)_TEST_\w+|START_TEST)\s*\(|"
    r"\b(?:EXPECT|ASSERT)_[A-Z_]+\s*\(|\b(?:QTEST_\w+|MOCK_METHOD|CPPUNIT_TEST\w*)\s*\(|"
    r"\b(?:gtest|gmock|catch2|doctest|boost/test)(?:[/.:]|\b)",
    re.M,
)
NATIVE_RESTRICTED_SOURCE = re.compile(
    r"\b(?:NDEBUG|NOLINT\w*|GTEST_SKIP|DISABLED_\w+|unsafe|no_mangle|export_name|"
    r"link_section|global_asm|asm|__asm__|reinterpret_cast|no_sanitize\w*)\b|"
    r"#\s*!?\s*\[\s*(?:allow|expect|deny|forbid|warn|ignore|should_panic|cfg_attr|rustfmt::skip)\b|"
    r"#\s*(?:if\s+0\b|(?:undef|define)\s+(?:assert\w*|main)\b|"
    r"pragma\s+(?:(?:GCC|clang)\s+diagnostic|warning\s*\(\s*disable))|"
    r"\b(?:system|popen|fork|exec[lv]\w*|socket|ptrace|mprotect|VirtualProtect|"
    r"malloc|calloc|realloc|free|memcpy|memmove|strcpy|strcat)\s*\(|"
    r"\bstd\s*::\s*(?:process|net|ffi)\b",
)


def check_native_source(path: str, base: dict[str, str], updated: str | None) -> None:
    """Keep native test harnesses, build hooks and restricted code outside source edits."""
    if path.endswith(".rs"):
        source_dirs = PurePosixPath(path).parents
        for manifest, document in base.items():
            if manifest != "Cargo.toml" and not manifest.endswith("/Cargo.toml"):
                continue
            directory = PurePosixPath(manifest).parent
            try:
                cargo = tomllib.loads(document)
                targets = [cargo.get("package", {}).get("build")]
                targets.extend(item.get("path") for kind in ("test", "bench") for item in cargo.get(kind, []))
                procedural_macros = cargo.get("lib", {}).get("proc-macro", False)
            except (ValueError, AttributeError, TypeError) as exc:
                if directory in source_dirs:
                    raise PermissionDenied("could not verify Rust build and test paths") from exc
                continue
            if procedural_macros and directory in source_dirs:
                raise PermissionDenied(f"protected Cargo build-time procedural macro: {path}")
            if any(isinstance(target, str) and normpath(directory / target) == path for target in targets):
                raise PermissionDenied(f"protected Cargo build or test target: {path}")
    for text in (base.get(path) or "", updated or ""):
        if "\x00" in text:
            raise PermissionDenied(f"binary native source is unsupported: {path}")
        if NATIVE_TEST_MARKER.search(text):
            raise PermissionDenied(f"source file contains native tests: {path}")
        if NATIVE_RESTRICTED_SOURCE.search(text):
            raise PermissionDenied(f"native suppression, unsafe code or system operation: {path}")


def check_regression(content: str, *, path: str = "", unittest_method: bool = False):
    if native_languages(path):
        check_native_regression(content, path)
        return
    if path.endswith(JAVASCRIPT_SUFFIXES):
        if not all(re.search(rf"""['"]node:{module}['"]""", content)
                   for module in ("test", "assert(?:/strict)?")):
            raise ValidationFailure("JavaScript regression must use node:test and node:assert")
        if re.search(
            r"\b(?:skip|todo|only)\s*[:(]|\bprocess\s*[.\[]|['\"](?:node:)?(?:child_process|worker_threads)['\"]",
            content,
        ):
            raise ValidationFailure("JavaScript regression contains skipping or unsafe harness manipulation")
        return
    try:
        tree = ast.parse(content)
    except SyntaxError as exc:
        raise ValidationFailure(f"invalid regression test: {exc}") from exc
    if not any(
        isinstance(n, ast.Assert)
        or (unittest_method and isinstance(n, ast.Call) and ast.unparse(n.func) == "self.assertEqual")
        for n in ast.walk(tree)
    ):
        raise ValidationFailure("regression must contain assertions")
    if not any(
        isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
        for n in ast.walk(tree)
    ):
        raise ValidationFailure("regression must contain pytest tests")
    if re.search(
        r"\b(skip|skipif|xfail|importorskip|exec|eval|__import__)\b|"
        r"pytest_plugins|sys\.modules|os\.environ|subprocess|socket",
        content,
    ):
        raise ValidationFailure("regression contains skipping or unsafe harness manipulation")


def only_test_expectations_changed(original: str, updated: str, edit: TestExpectationEdit) -> bool:
    renamed = edit.replacement or edit.method
    outside = []
    normalized = []
    expectations = []
    for content, name in ((original, edit.method), (updated, renamed)):
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return False
        classes = [node for node in tree.body if isinstance(node, ast.ClassDef)
                   and node.name == edit.class_name]
        if len(classes) != 1:
            return False
        methods = [node for node in classes[0].body
                   if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and node.name in {edit.method, renamed}]
        if len(methods) != 1:
            return False
        method = methods[0]
        if not isinstance(method, ast.FunctionDef) or method.name != name or method.decorator_list:
            return False
        lines = content.splitlines(keepends=True)
        outside.append((lines[:method.lineno - 1], lines[method.end_lineno:]))
        method.name = edit.method
        expected_values = []
        for statement in method.body:
            call = statement.value if isinstance(statement, ast.Expr) else None
            if (not isinstance(call, ast.Call) or len(call.args) != 2 or call.keywords
                or ast.unparse(call.func) != "self.assertEqual"):
                return False
            try:
                ast.literal_eval(call.args[1])
            except (ValueError, SyntaxError, TypeError):
                return False
            expected_values.append(ast.dump(call.args[1]))
            call.args[1] = ast.Constant(None)
        expectations.append(expected_values)
        normalized.append(ast.dump(method))
    return (
        outside[0] == outside[1]
        and normalized[0] == normalized[1]
        and expectations[0] != expectations[1]
    )


def embedded_test(
    original: str, updated: str, edit: TestExpectationEdit, placement: RegressionPlacement,
) -> str:
    """Extract adjacent regression methods and add them verbatim to the pristine test for red."""
    def anchor(content: str, name: str):
        try:
            tree = ast.parse(content)
        except SyntaxError:
            raise ValidationFailure("embedded test file is invalid Python") from None
        classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == edit.class_name]
        if len(classes) == 1:
            children = classes[0].body
            matches = [i for i, n in enumerate(children) if isinstance(n, ast.FunctionDef) and n.name == name]
            if len(matches) == 1:
                return children, matches[0]
        raise ValidationFailure("embedded regression anchor was not found")

    children, index = anchor(updated, edit.replacement or edit.method)
    additions = children[index + 1:index + 1 + len(placement.methods)]
    if (
        any(not isinstance(n, ast.FunctionDef) or n.decorator_list for n in additions)
        or [n.name for n in additions] != placement.methods
        or any(sum(getattr(n, "name", None) == name for n in children) != 1 for name in placement.methods)
    ):
        raise ValidationFailure("embedded methods must follow the authorized existing method")
    lines = updated.splitlines(keepends=True)
    start, finish = children[index].end_lineno, additions[-1].end_lineno
    without_additions = "".join(lines[:start] + lines[finish:])
    existing_preserved = (
        without_additions == original if placement.unchanged_anchor
        else only_test_expectations_changed(original, without_additions, edit)
    )
    if not existing_preserved:
        raise ValidationFailure("embedded patch edited another part of the existing test file")
    for node in additions:
        # Pytest must collect these as ordinary unittest methods with no fixtures or decorators.
        if ast.unparse(node.args) != "self" or node.returns is not None:
            raise ValidationFailure("embedded regression must be an ordinary test method")
        check_regression(textwrap.dedent("".join(lines[node.lineno - 1:node.end_lineno])),
                         unittest_method=True)
    old_children, old_index = anchor(original, edit.method)
    old_lines = original.splitlines(keepends=True)
    insert = old_children[old_index].end_lineno
    return "".join(old_lines[:insert] + lines[start:finish] + old_lines[insert:])


def check_moved_regression(standalone: str, embedded: str, placement: RegressionPlacement):
    """Require the original regression methods' bodies, with only the class receiver added."""
    anchor = placement.unchanged_anchor
    if anchor is None:
        raise ValidationFailure("unchanged regression anchor is required")
    old_tests = [node for node in ast.parse(standalone).body if isinstance(node, ast.FunctionDef)
                 and node.name.startswith("test_")]
    target = next(node for node in ast.parse(embedded).body if isinstance(node, ast.ClassDef)
                  and node.name == anchor.class_name)
    new_tests = [node for node in target.body if isinstance(node, ast.FunctionDef)
                 and node.name in placement.methods]
    if [test.name for test in old_tests] != placement.methods or len(old_tests) != len(new_tests):
        raise ValidationFailure("embedded tests must match the prior standalone regression")
    for old, new in zip(old_tests, new_tests, strict=True):
        if old.decorator_list or ast.unparse(old.args) or [ast.dump(x) for x in old.body] != [ast.dump(x) for x in new.body]:
            raise ValidationFailure("moving the regression must preserve its original test body")


def validate_changes(
    base: dict[str, str], final: dict[str, str], regression_path: str, limits: Limits,
    *, expectation_edit: TestExpectationEdit | None = None,
    regression_placement: RegressionPlacement | None = None,
) -> tuple[dict[str, str | None], int, int]:
    changes: dict[str, str | None] = {}
    added = removed = 0
    native_regression = native_regression_language(regression_path)
    for path in sorted(base.keys() | final.keys()):
        if base.get(path) == final.get(path):
            continue
        safe_path(path)
        if PROTECTED.search(path):
            raise ContributorError(f"protected file changed: {path}")
        content = final.get(path)
        if content is not None and len(content.encode()) > MAX_FILE:
            raise ContributorError("changed file too large")
        existing_test = is_test(path) and path != regression_path
        if existing_test:
            if (
                expectation_edit is None or path != expectation_edit.path
                or path not in base or content is None
            ):
                raise ContributorError(f"existing or unrelated test changed: {path}")
            if regression_placement:
                embedded_test(base[path], content, expectation_edit, regression_placement)
            elif not only_test_expectations_changed(base[path], content, expectation_edit):
                raise ContributorError(f"existing or unrelated test changed: {path}")
        if not path.endswith(SOURCE_SUFFIXES):
            raise ContributorError(f"unsupported source or regression file: {path}")
        if path != regression_path:
            languages = native_languages(path)
            if (native_regression or languages) and native_regression not in languages:
                raise ValidationFailure("native source and regression must use a matching language")
            if languages:
                check_native_source(path, base, content)
        old_lines = base.get(path, "").splitlines()
        new_lines = (content or "").splitlines()
        added_lines = []
        format_skips = 0
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old_lines, new_lines).get_opcodes():
            if tag in {"replace", "insert"}:
                added_lines.extend(new_lines[j1:j2])
            if tag in {"replace", "delete"}:
                removed += i2 - i1
                if existing_test:
                    format_skips += sum(line.endswith(FORMAT_SKIP) for line in old_lines[i1:i2])
        added += len(added_lines)
        if content is not None:
            if path.endswith(".py") and re.search(
                r"\b(?:pytest\.)?(?:skip|skipif|xfail|importorskip)\b|#\s*(?:noqa|type:\s*ignore)",
                content,
            ) and content != base.get(path):
                # Compare additions rather than rejecting pre-existing suppressions below.
                for line in added_lines:
                    if format_skips and line.endswith(FORMAT_SKIP):
                        line = line.removesuffix(FORMAT_SKIP)
                        format_skips -= 1
                    if re.search(r"\b(skip|skipif|xfail|importorskip)\b|noqa|type:\s*ignore", line):
                        raise ContributorError("patch adds skipping or suppressions")
            if path.endswith(".py"):
                try:
                    ast.parse(content)
                except SyntaxError:
                    raise ContributorError(f"patch contains invalid Python: {path}") from None
            elif any(
                re.search(r"eslint-disable|(?:istanbul|c8|v8) ignore|@ts-(?:ignore|nocheck)", line)
                for line in added_lines
            ):
                raise ContributorError("patch adds JavaScript check suppressions")
        changes[path] = content
    if regression_placement:
        if expectation_edit is None or expectation_edit.path not in changes or regression_path in final:
            raise ContributorError("authorized embedded regression must replace the standalone regression")
    else:
        if regression_path not in changes or regression_path in base or not final.get(regression_path):
            raise ContributorError("a new regression test is required")
        check_regression(final[regression_path], path=regression_path)
    if any(path.endswith(JAVASCRIPT_SUFFIXES) for path in changes) and not regression_path.endswith(JAVASCRIPT_SUFFIXES):
        raise ContributorError("JavaScript changes require a Node.js regression")
    if not any(not is_test(p) and p != regression_path for p in changes):
        raise ContributorError("no source fix was produced")
    if len(changes) > limits.max_files or added + removed > limits.max_lines:
        raise ContributorError("patch exceeds configured file/line limit")
    return changes, added, removed
