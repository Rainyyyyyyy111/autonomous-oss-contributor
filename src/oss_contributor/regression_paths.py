"""Regression destinations issued by the controller and read from persisted tickets."""

from collections.abc import Iterable

from .errors import PermissionDenied
from .native_paths import native_languages, native_regression_language


def new_regression_paths(issue: int) -> dict[str, str]:
    stem = f"tests/test_oss_regression_{issue}"
    return {
        "python": stem + ".py",
        "javascript": stem + ".test.cjs",
        "c": stem + ".c",
        "cpp": stem + ".cpp",
        "rust": stem + ".rs",
    }


def ticket_regression_paths(data: dict) -> list[str]:
    paths = [data["regression_path"]]
    if javascript := data.get("javascript_regression_path"):
        paths.append(javascript)
    paths.extend(data.get("native_regression_paths", {}).values())
    return paths


def check_ticket_native_edits(regressions: Iterable[str], changes: Iterable[str]) -> None:
    languages = {native_regression_language(path) for path in regressions}
    for path in changes:
        if isinstance(path, str) and (required := native_languages(path)) and required.isdisjoint(languages):
            raise PermissionDenied(f"ticket has no corresponding native regression for {path}")
