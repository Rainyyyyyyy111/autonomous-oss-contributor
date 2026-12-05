"""Build dependency images from trusted registries before offline project execution."""

from __future__ import annotations

import hashlib
import json
import re
import time
import tomllib
from pathlib import Path, PurePosixPath

from packaging.requirements import InvalidRequirement, Requirement
from packaging.version import InvalidVersion, Version

from .errors import EnvironmentFailure
from .process import run_command

# Only these distribution packages can be requested by upstream CMake declarations.
CMAKE_PACKAGES = {
    "leptonica": ("libleptonica-dev",), "lept": ("libleptonica-dev",),
    "gtest": ("libgtest-dev", "libgmock-dev"), "gmock": ("libgmock-dev",),
    "icu": ("libicu-dev",), "icu-uc": ("libicu-dev",), "icu-i18n": ("libicu-dev",),
    "pango": ("libpango1.0-dev",), "pangocairo": ("libpango1.0-dev",),
    "cairo": ("libcairo2-dev",), "fontconfig": ("libfontconfig-dev",),
    "libarchive": ("libarchive-dev",), "curl": ("libcurl4-openssl-dev",),
    "zlib": ("zlib1g-dev",), "png": ("libpng-dev",), "tiff": ("libtiff-dev",),
    "sqlite3": ("libsqlite3-dev",), "openssl": ("libssl-dev",),
    "pkgconfig": ("pkg-config",),
}
DECLARATION = re.compile(r"(?im)^\s*(find_package|pkg_check_modules)\s*\(([^()]*)\)")
BASE = "oss-contributor-runner:0.1"


def system_packages(files: dict[str, str]) -> list[str]:
    packages: set[str] = set()
    for path, source in files.items():
        if PurePosixPath(path).name != "CMakeLists.txt" and not path.lower().endswith(".cmake"):
            continue
        source = "\n".join(line.split("#", 1)[0] for line in source.splitlines())
        for call, arguments in DECLARATION.findall(source):
            words = arguments.lower().split()
            names = words[:1] if call.lower() == "find_package" else words[1:]
            for name in names:
                key = re.split(r"[<>=]", name.strip('"'), maxsplit=1)[0]
                packages.update(CMAKE_PACKAGES.get(key, ()))
            if call.lower() == "pkg_check_modules":
                packages.add("pkg-config")
    return sorted(packages)


def poetry_requirement(name: str, constraint: str) -> str:
    if constraint == "*":
        return name
    if constraint.startswith(("^", "~")) and not constraint.startswith("~="):
        version = Version(constraint[1:])
        release = list(version.release)
        if constraint.startswith("^"):
            index = next((i for i, n in enumerate(release) if n), len(release) - 1)
        else:
            index = min(1, len(release) - 1)
        upper = ".".join(map(str, [*release[:index], release[index] + 1]))
        constraint = f">={version},<{upper}"
    elif constraint[:1].isdigit():
        constraint = "==" + constraint
    return name + constraint


def python_wheels(files: dict[str, str]) -> list[str]:
    """Resolve static Python declarations only. Never submit upstream index or build options."""
    try:
        data = tomllib.loads(files.get("pyproject.toml", ""))
        project = data.get("project", {})
        declared: list[str] = []

        def add(group):
            if not isinstance(group, list) or not all(isinstance(value, str) for value in group):
                raise ValueError("unsupported dependency group")
            declared.extend(group)

        if "dependencies" in project.get("dynamic", []):
            raise ValueError("dynamic dependencies")
        add(project.get("dependencies", []))
        optional = project.get("optional-dependencies", {})
        groups = data.get("dependency-groups", {})
        for key in ("test", "tests", "testing"):
            add(optional.get(key, []))
            add(groups.get(key, []))
        poetry = data.get("tool", {}).get("poetry", {})
        tables = [poetry.get("dependencies", {})]
        for key in ("test", "tests", "testing", "dev"):
            tables.append(poetry.get("group", {}).get(key, {}).get("dependencies", {}))
        for table in tables:
            for name, constraint in table.items():
                if name.lower() == "python":
                    continue
                if not isinstance(constraint, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
                    raise ValueError("unsupported Poetry dependency")
                declared.append(poetry_requirement(name, constraint))
        for path in ("requirements.txt", "requirements-test.txt", "requirements-tests.txt",
                     "requirements/test.txt", "requirements/tests.txt"):
            for line in files.get(path, "").splitlines():
                line = re.split(r"\s+#", line, maxsplit=1)[0].strip()
                if line and not line.startswith("#"):
                    declared.append(line)
        result = set()
        for raw in declared:
            req = Requirement(raw)
            if req.url:
                raise ValueError("direct URL")
            result.add(str(req))
        return sorted(result)
    except (InvalidRequirement, InvalidVersion, ValueError, TypeError, AttributeError, RecursionError) as exc:
        raise EnvironmentFailure("Python dependency declaration requires a project-specific installation") from exc


def dependency_image(tests: list[list[str]], files: dict[str, str], deadline: float) -> str:
    packages = system_packages(files) if tests[0][0] == "cmake" else []
    wheels = python_wheels(files) if tests[0][:2] == ["python", "-m"] else []
    if not packages and not wheels:
        return BASE

    def docker(argv, *, text=None, timeout=30, check=True):
        remaining = deadline - time.monotonic()
        if remaining < 1:
            raise EnvironmentFailure("dependency image preparation deadline exceeded")
        return run_command(["docker", *argv], input_text=text, timeout=min(timeout, remaining),
                           max_output=100_000, check=check)

    base_id = docker(["image", "inspect", "--format", "{{.Id}}", BASE]).output.strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", base_id):
        raise EnvironmentFailure("invalid dependency base image identity")
    base_tag = "oss-contributor-base:" + base_id.removeprefix("sha256:")
    recipe = f"FROM {base_tag}\n"
    if packages:
        recipe += (
            "USER root\nRUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "
            + " ".join(packages) + " && rm -rf /var/lib/apt/lists/*\n"
        )
    recipe += "USER 10001:10001\n"
    ca = "/etc/ssl/certs/ca-certificates.crt"
    build_options: list[str] = []
    if wheels:
        argv = ["/opt/venv/bin/python", "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
                "install", "--no-input", "--no-cache-dir", "--only-binary=:all:", "--index-url", "https://pypi.org/simple"]
        mount = ""
        if Path(ca).is_file():
            build_options = ["--secret", f"id=pip_ca,src={ca}"]
            mount = "--mount=type=secret,id=pip_ca,mode=0444 "
            argv.extend(["--cert", "/run/secrets/pip_ca"])
        recipe += "RUN " + mount + json.dumps([*argv, "--", *wheels]) + "\n"
    digest = hashlib.sha256(recipe.encode()).hexdigest()
    image = "oss-contributor-deps:" + digest
    if docker(["image", "inspect", image], check=False).code:
        docker(["image", "tag", base_id, base_tag])
        # Stdin is the entire build context. Repository source never reaches the builder.
        built = docker(["build", "--pull=false", *build_options, "-t", image, "-"], text=recipe, timeout=600, check=False)
        if built.code:
            message = next((line.partition("ERROR: ")[2][:220] for line in built.output.splitlines()
                            if "ERROR: No matching distribution found for " in line), "")
            raise EnvironmentFailure(message or "could not install declared dependencies in the runner image")
    return image
