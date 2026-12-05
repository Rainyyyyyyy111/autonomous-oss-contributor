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
def test_real_offline_baseline_before_admission(candidate):
    from oss_contributor.engine import Engine

    cfg, store, gh, _, _ = candidate
    Engine(cfg, store, github=gh).discover()
    assert cfg.repository("outside/popular")
    assert store.tasks()[0]["data"]["admission_base_sha"] == gh.sha
    assert gh.published == []


def test_general_contribution_guide_can_supply_verified_suite(candidate):
    cfg, _, gh, engine, _ = candidate
    gh.issue_value.policy = "Contributing guide\nRun the full test suite before opening a PR:\npytest -q"
    engine.discover()
    assert cfg.repository(gh.issue_value.repo)
