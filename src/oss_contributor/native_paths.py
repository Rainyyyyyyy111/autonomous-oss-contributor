"""Languages accepted for compiled production sources and their regression files."""

from pathlib import PurePosixPath

from .runtime.native_checker import INCLUDES

_REGRESSION_LANGUAGES = {".c": "c", ".cpp": "cpp", ".rs": "rust"}
NATIVE_SUFFIXES = tuple(sorted(set.union(*INCLUDES.values())))


def native_languages(path: str) -> frozenset[str]:
    suffix = PurePosixPath(path).suffix
    return frozenset(_REGRESSION_LANGUAGES["." + ext] for ext, allowed in INCLUDES.items() if suffix in allowed)


def native_regression_language(path: str) -> str | None:
    return _REGRESSION_LANGUAGES.get(PurePosixPath(path).suffix)
