"""Controller-supplied, standard-library-only runner for scalar native regressions."""

import hashlib
import json
import os
import posixpath
import re
import resource
import secrets
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
LITERAL = r"(?:true|false|-?(?:0|[1-9][0-9]{0,17}))"
CALL = rf"(?P<call>(?P<function>{IDENT}(?:::{IDENT})*)\s*\(\s*(?:{LITERAL}(?:\s*,\s*{LITERAL})*)?\s*\))"
INCLUDE = r'(?P<include>(?:\.\./)+(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]+)'
C_CASE = (
    r'\s*#\s*include\s*<(?P<header>assert\.h|cassert)>[ \t]*\n'
    rf'\s*#\s*include\s*"{INCLUDE}"[ \t]*\n'
    rf'\s*int\s+main\s*\(\s*(?:void\s*)?\)\s*\{{\s*assert\s*\(\s*{CALL}'
    rf'(?:\s*==\s*(?P<expected>{LITERAL}))?\s*\)\s*;\s*(?:return\s+0\s*;\s*)?\}}\s*'
)
RUST_CASE = (
    rf'\s*#\[\s*path\s*=\s*"{INCLUDE}"\s*\]\s*mod\s+(?P<module>{IDENT})\s*;'
    rf'\s*#\[\s*test\s*\]\s*fn\s+(?P<test>{IDENT})\s*\(\s*\)\s*\{{'
    rf'\s*(?P<macro>assert_eq|assert)!\s*\(\s*{CALL}(?:\s*,\s*(?P<expected>{LITERAL}))?'
    r'\s*,?\s*\)\s*;\s*\}\s*'
)
REGRESSION_PATH = r'tests/(?:[A-Za-z0-9_-]+/)*test_oss_regression_[1-9][0-9]*\.(c|cpp|rs)'
INCLUDES = {
    "c": {".c", ".h"},
    "cpp": {".cc", ".cpp", ".cxx", ".C", ".h", ".hh", ".hpp", ".hxx"},
    "rs": {".rs"},
}
COMPILER = {"c": "/usr/bin/gcc", "cpp": "/usr/bin/g++", "rs": "/usr/bin/rustc"}


@dataclass(frozen=True)
class Case:
    language: str
    dependency: str
    predicate: str
    module: str
    test: str


def parse_case(content: str, path: str) -> Case:
    reserved = re.fullmatch(REGRESSION_PATH, path)
    if not reserved:
        raise ValueError("invalid reserved native regression path")
    language = reserved[1]
    match = re.fullmatch(RUST_CASE if language == "rs" else C_CASE, content)
    if not match:
        raise ValueError("native regression requires a relative project import and one scalar function assertion")
    fields = match.groupdict()
    dependency = posixpath.normpath(posixpath.join(posixpath.dirname(path), fields["include"]))
    if dependency.startswith("../") or Path(dependency).suffix not in INCLUDES[language] or dependency.startswith("tests/"):
        raise ValueError("native regression must reference a production file inside the project")
    if language == "rs":
        if not fields["function"].startswith(fields["module"] + "::"):
            raise ValueError("Rust regression must call its imported project module")
        if (fields["macro"] == "assert_eq") != (fields["expected"] is not None):
            raise ValueError("Rust regression requires assert_eq!(call, literal) or assert!(call)")
    if language == "c" and (fields["header"] != "assert.h" or "::" in fields["function"]):
        raise ValueError("C regression requires assert.h and a C function")
    call, expected = fields["call"], fields["expected"]
    predicate = f"({call}) == ({expected})" if expected is not None else call
    return Case(language, dependency, predicate, fields.get("module", ""), fields.get("test", ""))


def build(compiler, arguments):
    with tempfile.TemporaryFile() as diagnostics:
        result = subprocess.run([compiler, *arguments], stdout=diagnostics, stderr=subprocess.STDOUT)
        if result.returncode:
            diagnostics.seek(0)
            detail = diagnostics.read(960).decode(errors="replace")
            raise ValueError("native regression did not compile/link: " + detail)


# Execute the library in its own process. Project stdout/stderr never become evidence.
# A process that exits early, aborts, or panics cannot count as a completed comparison.
INVOKE = """
import ctypes, os, sys
library, symbol, fd, nonce = sys.argv[1:]
probe = getattr(ctypes.CDLL(library), symbol)
probe.argtypes, probe.restype = [], ctypes.c_int
matched = probe()
if matched not in (0, 1):
    raise ValueError("invalid comparison result")
os.write(int(fd), bytes.fromhex(nonce) + bytes([matched]))
"""


def check(path, pinned_hash):
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    test_source = Path(path).read_bytes()
    digest = hashlib.sha256(test_source).hexdigest()
    if pinned_hash and digest != pinned_hash:
        raise ValueError("native regression does not match its pinned source")
    case = parse_case(test_source.decode(), path)
    project = Path(case.dependency).resolve(strict=True)
    if not project.is_relative_to(Path.cwd()) or not project.is_file():
        raise ValueError("native regression import is outside the workspace")
    compiler = COMPILER[case.language]
    if not os.access(compiler, os.X_OK):
        raise FileNotFoundError("required native compiler is unavailable: " + compiler)
    name = "oss_probe_" + secrets.token_hex(12)
    project_literal = json.dumps(str(project), ensure_ascii=False)
    with tempfile.TemporaryDirectory(dir="/opt/venv" if Path("/opt/venv").is_dir() else None) as temporary:
        directory = Path(temporary)
        executable = directory / "regression"
        library = directory / "probe.so"
        source = directory / ("probe." + case.language)
        if case.language == "rs":
            build(compiler, ["--edition=2021", "--test", path, "-o", executable])
            source.write_text(
                f"#[path = {project_literal}] mod {case.module};\n"
                f'#[no_mangle] pub extern "C" fn {name}() -> i32 {{ if {case.predicate} {{ 1 }} else {{ 0 }} }}\n'
            )
            build(compiler, ["--edition=2021", "--cfg", "test", "--crate-type=cdylib", source, "-o", library])
            args = [str(executable), "--exact", case.test, "--test-threads=1"]
            assertion_exit = 101
        else:
            flags = ["-std=c11"] if case.language == "c" else ["-std=c++17"]
            build(compiler, [*flags, path, "-o", executable])
            linkage = 'extern "C" ' if case.language == "cpp" else ""
            source.write_text(
                f"#include <{'assert.h' if case.language == 'c' else 'cassert'}>\n"
                f"#include {project_literal}\n{linkage}int {name}(void) {{ return ({case.predicate}) ? 1 : 0; }}\n"
            )
            build(compiler, [*flags, "-shared", "-fPIC", source, "-o", library])
            args = [str(executable)]
            assertion_exit = -signal.SIGABRT
        nonce = secrets.token_bytes(24)
        with tempfile.TemporaryFile() as channel:
            fd = channel.fileno()
            run = subprocess.run(
                [sys.executable, "-I", "-c", INVOKE, str(library), name, str(fd), nonce.hex()],
                pass_fds=(fd,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            channel.seek(0)
            record = channel.read(len(nonce) + 2)
        if run.returncode or record not in (nonce + b"\x00", nonce + b"\x01"):
            raise ValueError("project function did not return a comparison result")
        matched = bool(record[-1])
        run = subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if run.returncode != (0 if matched else assertion_exit):
            raise ValueError("standalone native test disagrees with the independent comparison")
        return {"path": path, "sha256": digest, "matched": matched}


if __name__ == "__main__":
    try:
        evidence = check(sys.argv[1], sys.argv[2])
    except (OSError, ValueError) as error:
        print(json.dumps({"error": str(error)}))
        sys.exit(127 if isinstance(error, FileNotFoundError) and "compiler is unavailable" in str(error) else 2)
    print(json.dumps(evidence))
    sys.exit(int(not evidence["matched"]))
