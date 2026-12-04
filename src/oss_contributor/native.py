"""Controller-side binding and checks for isolated native assertion evidence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .errors import EnvironmentFailure, ValidationFailure
from .models import CommandResult
from .runtime import native_checker

NATIVE_RUNNER = Path(native_checker.__file__).read_text(encoding="utf-8")
RUNNER_PREFIX = ["/usr/local/bin/python", "-I", "-c", NATIVE_RUNNER]
NATIVE_TEST_FORMAT = (
    "Use these exact test shapes, substituting the real relative path, function and integer or boolean literals. "
    "Import an existing production file that the patch changes. For C++ use <cassert> and a C++ source or header.\n"
    'C:\n#include <assert.h>\n#include "../src/calc.c"\nint main(void) { assert(add(2, 3) == 5); return 0; }\n'
    'Rust:\n#[path = "../src/calc.rs"] mod calc;\n#[test] fn sum() { assert_eq!(calc::add(2, 3), 5); }\n'
    "A boolean result can also be checked with assert(call) or assert!(module::call(...))."
)


def check_native_regression(content: str, path: str) -> native_checker.Case:
    try:
        return native_checker.parse_case(content, path)
    except ValueError as exc:
        raise ValidationFailure(str(exc)) from None


def native_regression_argv(path: str, digest: str = "") -> list[str]:
    return [*RUNNER_PREFIX, path, digest]


def bound_native_argv(path: str, content: str, base: dict[str, str], changes: dict) -> list[str]:
    case = check_native_regression(content, path)
    if case.dependency not in base or not changes.get(case.dependency):
        raise ValidationFailure("native test must directly import an existing changed production file")
    digest = hashlib.sha256(content.encode()).hexdigest()
    return native_regression_argv(path, digest)


def check_native_report(result: CommandResult, *, expect_failure: bool) -> None:
    if result.code == 127:
        raise EnvironmentFailure("the configured runner lacks its native compiler")
    path, digest = result.argv[-2:]
    try:
        data = json.loads(result.output)
        if not isinstance(data, dict):
            raise ValueError
        if "error" in data:
            raise ValidationFailure(str(data["error"])[:1000])
        valid = (
            result.argv == native_regression_argv(path, digest)
            and data["path"] == path
            and (not digest or data["sha256"] == digest)
            and data["matched"] is (not expect_failure)
            and result.code == int(expect_failure)
        )
    except (ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        raise ValidationFailure("native assertion outcome does not match the expected regression phase")
