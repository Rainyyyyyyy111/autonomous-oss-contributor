import os
from datetime import UTC, datetime, timedelta

import pytest

from oss_contributor.config import Config
from oss_contributor.errors import PublicationConflict, RateLimited
from oss_contributor.safety import eligibility
from oss_contributor.store import Store

POLICY = "Automated contributions are welcome.\nRun the full suite:\n```sh\npytest -q\n```"


@pytest.fixture
def candidate(rig, monkeypatch):
    cfg, store, gh, _, engine = rig
    cfg.repositories.clear()
    cfg.discovery.auto_admit = True
    issue = gh.issue_value
    issue.repo = "outside/popular"
    issue.policy = POLICY
    evidence = dict(issue.model_dump(), created_at=(datetime.now(UTC) - timedelta(days=3)).isoformat())
    monkeypatch.setattr(gh, "issue_candidates", lambda *args: [evidence])
    return cfg, store, gh, engine, evidence


def test_admits_after_eligible_issue_and_baseline_then_restores(candidate):
    cfg, store, gh, engine, _ = candidate
    engine.discover()
    assert not engine.discovery_due(datetime.now(UTC).timestamp())
    profile = cfg.repository(gh.issue_value.repo)
    assert profile and not profile.contribution_policy_reviewed
    assert len(store.tasks()) == 1
    engine.discover()
    assert len(store.tasks()) == 1
    fresh = Config.model_validate(cfg.model_dump())
    with Store(fresh):
        assert fresh.repository(gh.issue_value.repo) == profile
    assert store.usage()["attempts"] == 0
    gh.issue_value.policy += "\nA new policy"
    assert eligibility(gh.issue_value, profile) == "contribution policy changed since automatic admission"
    with pytest.raises(PublicationConflict, match="policy changed"):
        engine.repair_base(gh.issue_value, profile)
    assert cfg.repository(gh.issue_value.repo) is None
    engine.discover()
    assert cfg.repository(gh.issue_value.repo)
    cfg.discovery.auto_admit = False
    assert cfg.repository(gh.issue_value.repo) is None
    assert not cfg.active_repositories()


@pytest.mark.parametrize("condition", ["disabled", "monitor", "assigned", "young", "conflict", "security",
                                       "cla", "ambiguous", "policy", "broken", "zero"])
def test_unqualified_candidate_creates_no_authority_or_task(candidate, condition):
    cfg, store, gh, engine, evidence = candidate
    if condition == "disabled":
        cfg.discovery.auto_admit = False
    elif condition == "monitor":
        store.set_meta("desktop_scope", '{"mode":"monitor","targets":[]}')
    elif condition == "assigned":
        evidence["assignees"] = 1
    elif condition == "young":
        evidence["created_at"] = datetime.now(UTC).isoformat()
    elif condition == "conflict":
        gh.issue_value.conflicts.append("existing PR")
    elif condition == "security":
        gh.issue_value.labels = ["security"]
    elif condition == "cla":
        gh.issue_value.policy += "\nSign our CLA"
    elif condition == "ambiguous":
        gh.issue_value.policy += "\nnode --test"
    elif condition == "policy":
        gh.issue_value.policy = "AI-assisted contributions require prior approval.\npytest -q"
    elif condition == "broken":
        gh.files["tests/test_existing.py"] = "def test_broken(): assert False"
    elif condition == "zero":
        gh.files["tests/test_existing.py"] = ""
    engine.discover()
    assert not cfg.active_repositories()
    assert store.tasks() == []


def test_backoff_resumes_with_next_candidate(candidate, monkeypatch):
    _, store, gh, engine, _ = candidate
    monkeypatch.setattr(gh, "discover", lambda _: [{"fullName": "a/one"}, {"fullName": "b/two"}])
    seen = []

    def throttle(name, *_):
        seen.append(name)
        raise RateLimited(60)

    monkeypatch.setattr(gh, "issue_candidates", throttle)
    for _ in range(2):
        with pytest.raises(RateLimited):
            engine.discover()
    assert seen == ["a/one", "b/two"]
    assert not store.tasks()


@pytest.mark.docker
@pytest.mark.skipif(os.environ.get("OSS_TEST_DOCKER") != "1", reason="opt-in Docker test")
@pytest.mark.parametrize("source", ["contribution guide", "README"])
def test_real_offline_baseline_before_admission(candidate, source):
    from oss_contributor.engine import Engine

    cfg, store, gh, _, _ = candidate
    if source == "README":
        gh.issue_value.policy = "General contributing guide."
        gh.files["README.md"] = "Run the tests with `pytest -q`."
    Engine(cfg, store, github=gh).discover()
    assert cfg.repository("outside/popular")
    assert store.tasks()[0]["data"]["admission_base_sha"] == gh.sha
    assert gh.published == []


def test_general_contribution_guide_can_supply_verified_suite(candidate):
    cfg, _, gh, engine, _ = candidate
    gh.issue_value.policy = "Contributing guide\nRun the full test suite before opening a PR:\npytest -q"
    engine.discover()
    assert cfg.repository(gh.issue_value.repo)


@pytest.mark.parametrize(("path", "document"), [
    ("README.rst", "Run the tests with `pytest -q`."),
    ("pyproject.toml", "[tool.pytest.ini_options]\ntestpaths = ['tests']"),
    ("pytest.ini", "[pytest]\ntestpaths = tests"),
    (".github/workflows/verify.yaml", "jobs:\n  unit:\n    steps:\n      - run: |\n          uv run pytest"),
])
def test_evidence_survives_admission_and_is_rechecked(candidate, path, document):
    cfg, store, gh, engine, _ = candidate
    gh.issue_value.policy = "Welcome contributors."
    gh.files[path] = document
    engine.discover()
    profile = cfg.repository(gh.issue_value.repo)
    assert profile and profile.tests == [["python", "-m", "pytest", "-q"]]
    assert len(store.tasks()) == 1
    gh.files[path] = ""
    gh.sha = gh.issue_value.default_sha = "c" * 40
    with pytest.raises(PublicationConflict, match="suite changed"):
        engine.repair_base(gh.issue_value, profile)
    assert not cfg.active_repositories()


@pytest.mark.parametrize(("files", "expected"), [
    ({"package.json": '{"scripts":{"test":"jest"}}', "README.md": "yarn test"},
     [["node", "node_modules/jest/bin/jest.js", "--runInBand"]]),
    ({"package.json": '{"scripts":{"test":"node --test","pretest":"setup"}}'}, None),
    ({"README.md": "npm test", "package.json": '{"scripts":{"test":"echo ok && node --test"}}'}, None),
    ({"README.md": "node --test", "pytest.ini": "[pytest]"}, None),
    ({"pyproject.toml": "[tool.pytest.ini_options]", "README.md": "pytest -q tests/"},
     [["python", "-m", "pytest", "-q", "tests"]]),
    ({".github/workflows/tests.yml": "jobs: {ut: {steps: [{name: pytest, run: echo OK}]}}"}, None),
    ({".github/workflows/tests.yml": "jobs: {ut: {steps: [{run: 'pytest', working-directory: docs}]}}"}, None),
    ({".github/workflows/test.yml": "jobs: {ut: {steps: [{run: 'cd docs && pytest'}]}}"}, None),
    ({".github/workflows/test.yml": "jobs: {ut: {if: false, steps: [{run: pytest}]}}"}, None),
    ({"pyproject.toml": "[project]\ndependencies=['pytest']"}, None),
])
def test_project_test_invocation(candidate, files, expected):
    from oss_contributor.admission import documented_suite

    _, _, gh, _, _ = candidate
    gh.issue_value.policy = ""
    suite = documented_suite(gh.issue_value, files)
    assert (suite[0].tests if suite else None) == expected


def test_readme_restrictions_survive_project_config(candidate):
    cfg, _, gh, engine, _ = candidate
    gh.files["README.md"] = "AI-assisted contributions require prior permission."
    gh.files["pytest.ini"] = "[pytest]"
    engine.discover()
    assert not cfg.active_repositories()


def test_readme_cli_option_is_not_a_contribution_rule(candidate):
    cfg, _, gh, engine, _ = candidate
    gh.files["README.md"] = "--no-resize-buffer     Do not automatically adjust the buffer"
    engine.discover()
    assert cfg.active_repositories()


def test_cmake_project_enables_declared_test_and_installed_gtest(candidate):
    from oss_contributor.admission import documented_suite

    _, _, gh, _, _ = candidate
    gh.issue_value.policy = ""
    suite = documented_suite(gh.issue_value, {"CMakeLists.txt": 'option(BUILD_TESTS "tests" OFF)\n'
                            'option(USE_SYSTEM_GTEST "gtest" OFF)\nenable_testing()'})
    assert suite and suite[0].tests[0][-2:] == ["-DBUILD_TESTS=ON", "-DUSE_SYSTEM_GTEST=ON"]


@pytest.mark.docker
@pytest.mark.skipif(os.environ.get("OSS_TEST_DEPENDENCIES") != "1", reason="opt-in registry-backed image build")
@pytest.mark.parametrize("language", ["cmake", "python"])
def test_declared_dependencies_reach_a_passing_offline_baseline(candidate, language):
    from oss_contributor.engine import Engine

    cfg, store, gh, _, _ = candidate
    gh.issue_value.policy = "General contributing guide."
    if language == "cmake":
        gh.files = {"CMakeLists.txt": """
cmake_minimum_required(VERSION 3.16)
project(example C)
find_package(PkgConfig REQUIRED)
pkg_check_modules(LEPT REQUIRED IMPORTED_TARGET lept)
enable_testing()
add_executable(version_probe main.c)
target_link_libraries(version_probe PRIVATE PkgConfig::LEPT)
add_test(NAME linked_library COMMAND version_probe)
""", "main.c": "#include <leptonica/allheaders.h>\nint main(void){return getLeptonicaVersion()==0;}\n"}
    else:
        gh.files = {"pytest.ini": "[pytest]", "requirements-test.txt": "colorama==0.4.6",
                    "tests/test_color.py": "import colorama\ndef test_color(): assert colorama.Fore.GREEN\n"}
    Engine(cfg, store, github=gh).discover()
    assert cfg.repository(gh.issue_value.repo) and len(store.tasks()) == 1
    assert not gh.published
