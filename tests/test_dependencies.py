import pytest

from oss_contributor.dependencies import python_wheels, system_packages
from oss_contributor.errors import EnvironmentFailure


def test_native_packages_are_derived_only_from_recognized_cmake_declarations():
    files = {
        "CMakeLists.txt": 'find_package(Leptonica 1.82 CONFIG)\n# find_package(OpenSSL REQUIRED)',
        "src/training/CMakeLists.txt": 'pkg_check_modules(TRA REQUIRED\n  pango>=1.38.0 cairo)',
        "cmake/tests.cmake": "find_package(GTest REQUIRED)\nfind_package(UNKNOWN REQUIRED)",
        "README.md": "apt install redis sudo\nfind_package(OpenSSL REQUIRED)",
    }
    assert system_packages(files) == [
        "libcairo2-dev", "libgmock-dev", "libgtest-dev", "libleptonica-dev", "libpango1.0-dev", "pkg-config"
    ]


def test_wheels_use_project_test_declarations_and_preserve_versions():
    files = {
        "pyproject.toml": '[project]\ndependencies=["requests>=2"]\n'
                          '[project.optional-dependencies]\ntest=["pytest>=8,<9"]\n'
                          '[tool.poetry.group.dev.dependencies]\ncolorama="^0.4.1"',
        "requirements-test.txt": "# test only\nrequests>=2\npluggy==1.6.0 # pinned",
    }
    assert python_wheels(files) == ["colorama<0.5,>=0.4.1", "pluggy==1.6.0", "pytest<9,>=8", "requests>=2"]


@pytest.mark.parametrize("files", [
    {"requirements.txt": "--extra-index-url https://example.org/simple"},
    {"requirements.txt": "package @ https://example.org/pkg.whl"},
    {"requirements.txt": "-e ."},
    {"pyproject.toml": '[project]\ndependencies = "pytest"'},
    {"pyproject.toml": '[project]\ndynamic = ["dependencies"]'},
    {"pyproject.toml": '[tool.poetry.dependencies]\npkg = {git="example"}'},
])
def test_non_registry_or_dynamic_installation_is_deferred(files):
    with pytest.raises(EnvironmentFailure, match="project-specific"):
        python_wheels(files)


def test_only_the_configured_native_build_uses_the_longer_command_budget(monkeypatch):
    import time

    from oss_contributor.config import AdmittedRepository
    from oss_contributor.models import CommandResult
    from oss_contributor.sandbox import DockerSandbox

    build = ["cmake", "--build", "/opt/venv/cmake-build", "--parallel", "2"]
    box = DockerSandbox(AdmittedRepository(name="org/demo", tests=[build], policy_digest="p"), {},
                        time.monotonic() + 1800)
    limits = []
    def capture(*args, timeout, **kwargs):
        limits.append(timeout)
        return CommandResult(argv=[], code=0)
    monkeypatch.setattr(box, "docker", capture)
    box.command(build)
    box.command(build, timeout=30)
    box.command(["cmake", "--build", "elsewhere"])
    assert limits == [600, 30, 120]
