from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import FixtureSandbox
from test_desktop import complete
from test_engine import run_issue

from oss_contributor.desktop import Desktop
from oss_contributor.errors import PublicationConflict, RemoteRejected
from oss_contributor.github import GitHub
from oss_contributor.models import Issue
from oss_contributor.preflight import maintainer_reason, requested_branch, scope_reason


def note(text, role="COLLABORATOR"):
    return {"body": text, "authorAssociation": role}


def test_runtime_provider_condition_preserves_independent_contribution_restrictions(rig):
    issue = rig[2].issue_value
    diagnostic = "Display 'not configured' and exit 1 if no viable LLM or TTS provider exists."
    issue.comments = [note(diagnostic)]
    assert maintainer_reason(issue) is None
    for restriction in ("No AI contributions.", "Do not submit a PR."):
        issue.comments = [note(diagnostic + " " + restriction)]
        assert maintainer_reason(issue)


@pytest.mark.parametrize(
    "title",
    [
        "Please publish a 2.1?",
        "Available package in PyPI is out of date",
        "Please package LICENSE into the tarball",
        "Document the reader API",
        "mypy stub for demo",
        "How can I use two readers together?",
    ],
)
def test_obvious_non_source_deliverables(title):
    assert scope_reason(Issue(repo="o/r", number=1, title=title))


@pytest.mark.parametrize(
    "body",
    [
        "The fix requires changing `setup.py`.",
        "This must update grammar/spec.txt.",
        "Please edit tests/test_legacy.py.",
        "Please edit gui/renderer.spec.mjs.",
        "This requires changing vite.config.mjs.",
        "Update .github/workflows/tests.yml.",
        "Please edit src/CalcTest.cpp.",
        "This requires changing Cargo.toml.",
        "Please edit tools/build.rs.",
        "Please update cmake/check.c.",
        "Update BUILD.",
    ],
)
def test_explicit_required_edits_follow_patch_scope(body):
    issue = Issue(repo="o/r", number=1, title="Wrong order", body=body)
    assert "file outside" in scope_reason(issue)


@pytest.mark.parametrize("source", ["gui/results.js", "src/results.c", "include/results.hpp", "src/results.rs"])
def test_editable_source_allowed_in_preflight(source):
    issue = Issue(repo="o/r", number=1, title="Wrong order", body=f"Update {source}.")
    assert scope_reason(issue) is None


@pytest.mark.parametrize(("field", "value"), [
    ("title", "Request to reproduce a vulnerability"), ("body", "The report concerns memory corruption."),
    ("labels", ["type: security", "bug"]), ("labels", ["area/unsafe"]),
    ("comments", [{"body": "Investigate unsafe Rust code.", "authorAssociation": "COLLABORATOR"}]),
    ("title", "调查已报告的漏洞"),
])
def test_security_work_blocked_at_intake(rig, field, value):
    from oss_contributor.safety import eligibility

    issue = rig[2].issue_value.model_copy(update={field: value})
    assert "security" in scope_reason(issue)
    assert "security" in eligibility(issue, rig[0].repositories[0])


def test_ordinary_bounds_errors_with_security_policy_acknowledgement_remain_eligible(rig):
    from oss_contributor.safety import eligibility

    issue = rig[2].issue_value
    issue.title = "Python range is out of bounds when sorting an empty date column"
    issue.body = ("I have read the security policy. We currently mark the fallback as unsafe for sorting; "
                  "the actual result is an IndexError. Expected an empty sequence.")
    assert scope_reason(issue) is None
    assert eligibility(issue, rig[0].repositories[0]) is None


def test_reproducer_mentions_and_quoted_directions_are_not_requests(rig):
    issue = rig[2].issue_value
    issue.body = "This does not require changes to setup.py.\n```\nEdit setup.py\n```"
    issue.comments = [
        note("> Please target quoted\n```\nPlease target example\n```"),
        note("Please target personal-fork", "CONTRIBUTOR"),
    ]
    assert scope_reason(issue) is None
    assert requested_branch(issue) is None
    issue.author_association = "OWNER"
    issue.body += "\nPlease target maintenance/v2."
    assert requested_branch(issue) == "maintenance/v2"


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("case", ["scope", "security", "declined", "unnamed", "conflict", "history", "missing"])
def test_rejections_cost_no_attempt_job_or_model_time(rig, native, case):
    _, store, gh, codex, engine = rig
    issue = gh.issue_value
    if case == "scope":
        issue.body += "\nThe fix requires changing setup.py."
    if case == "security":
        issue.labels = ["bug", "security"]
    if case == "declined":
        issue.comments = [note("This is working as intended.")]
    if case == "unnamed":
        issue.comments = [
            note("The active branch isn't the release branch but that's the default.")
        ]
    if case == "conflict":
        issue.policy = "Please target develop."
        issue.comments = [note("Please open PRs against staging.")]
    if case == "history":
        issue.recent_fix_bases = ["next", "next"]
    if case == "missing":
        issue.comments = [note("Please target gone.")]

        def missing(repo, branch):
            assert branch == "gone"
            raise PublicationConflict("contribution branch does not exist")

        gh.base = missing
    if native:
        Desktop(engine).tick()
    else:
        engine.once()
    (task,) = store.tasks()
    assert task["status"] == "skipped" and task["data"]["reason"]
    assert not store.desktop_jobs() and not codex.calls and not gh.published
    assert store.usage()["attempts"] == store.usage()["model_seconds"] == 0
    assert FixtureSandbox.created == 0


@pytest.mark.parametrize("native", [True, False])
def test_branch_from_maintainer_survives_through_verified_pr(rig, native, tmp_path):
    _, store, gh, _, engine = rig
    issue = gh.issue_value
    issue.comments = [note("Please submit pull requests against the `maint/v2` branch.")]
    target_sha = "c" * 40

    def base(repo, branch):
        assert repo == issue.repo and branch == "maint/v2"
        return branch, target_sha

    def snapshot(repo, sha):
        assert repo == issue.repo and sha == target_sha
        return dict(gh.files)

    gh.base, gh.snapshot = base, snapshot
    gh.contribution_files = lambda repo, ref: ("Use maint/v2 for PRs.", "Target checklist")
    if native:
        desk = Desktop(engine)
        action = desk.tick()
        job = store.desktop_job(action["ticket"])
        assert (job["data"]["base_branch"], job["data"]["base_sha"]) == ("maint/v2", target_sha)
        complete(desk, action, tmp_path)
    else:
        run_issue(rig)
    (task,) = store.tasks()
    assert task["status"] == "open" and task["data"]["report"]["base_sha"] == target_sha
    assert gh.published[0]["base_branch"] == "maint/v2"
    assert "Target checklist" in gh.published[0]["body"]
    assert store.usage()["attempts"] == 1


def test_target_policy_blocked_before_native_dispatch(rig):
    _, store, gh, _, engine = rig
    gh.issue_value.comments = [note("Please target next.")]
    gh.contribution_files = lambda repo, ref: ("No AI contributions.", "")
    Desktop(engine).tick()
    (task,) = store.tasks()
    assert task["status"] == "skipped" and "policy" in task["data"]["reason"]
    assert store.usage()["attempts"] == 0


def test_new_target_same_sha_cannot_redirect_pending_publication(rig, tmp_path):
    _, store, gh, _, engine = rig
    desk = Desktop(engine)
    action = desk.tick()
    gh.issue_value.comments = [note("Please target next.")]
    complete(desk, action, tmp_path)
    (task,) = store.tasks()
    assert task["status"] == "needs_attention"
    assert not gh.published and store.usage()["publications"] == 0


def test_recovery_detects_remote_pr_retarget(rig):
    task = run_issue(rig)
    _, store, gh, _, engine = rig
    gh.remote["base"]["ref"] = "elsewhere"
    store.update(task["id"], "publishing")
    gh.publish = lambda *args, **kwargs: pytest.fail("unexpected write")
    engine.recover()
    assert store.get(task["id"])["status"] == "needs_attention"


def test_api_confirms_exact_named_head_and_never_resolves_tags(monkeypatch):
    gh = GitHub()

    def api(endpoint):
        assert endpoint == "repos/o/r/branches/maint%2Fv1"
        return {"name": "maint/v1", "commit": {"sha": "c" * 40}}

    monkeypatch.setattr(gh, "api", api)
    assert gh.base("o/r", "maint/v1") == ("maint/v1", "c" * 40)

    def missing(endpoint):
        raise RemoteRejected(404)

    monkeypatch.setattr(gh, "api", missing)
    with pytest.raises(PublicationConflict, match="does not exist"):
        gh.base("o/r", "missing")


def test_github_issue_uses_current_roles_pinned_policy_and_comparable_prs(monkeypatch):
    gh = GitHub()
    now = datetime.now(UTC)
    assignees = {"totalCount": 0, "nodes": []}

    def pr(ref, **changes):
        return {
            "baseRefName": ref,
            "title": "Fix parser",
            "mergedAt": now.isoformat(),
            "authorAssociation": "CONTRIBUTOR",
            "author": {"__typename": "User"},
            **changes,
        }

    def api(endpoint, **kwargs):
        if endpoint.startswith("search/issues?"):
            return {"items": []}
        assert endpoint == "graphql"
        return {
            "data": {
                "repository": {
                    "isArchived": False,
                    "visibility": "PUBLIC",
                    "defaultBranchRef": {"name": "release", "target": {"oid": "b" * 40}},
                    "pullRequests": {
                        "nodes": [
                            pr("dev"),
                            pr("dev"),
                            pr("other", authorAssociation="MEMBER"),
                            pr("old", mergedAt=(now - timedelta(days=100)).isoformat()),
                            pr("bot", author={"__typename": "Bot"}),
                            pr("docs", title="Document parser"),
                        ]
                    },
                    "issue": {
                        "assignees": assignees,
                        "comments": {
                            "pageInfo": {"hasNextPage": False},
                            "nodes": [note("Use dev for PRs.")],
                        },
                        "labels": {"nodes": [], "pageInfo": {"hasNextPage": False}},
                        "timelineItems": {"nodes": [], "pageInfo": {"hasPreviousPage": False}},
                        "state": "OPEN",
                        "title": "Parser broken",
                        "url": "",
                        "body": "Reproduction",
                        "authorAssociation": "NONE",
                    },
                }
            }
        }

    def files(repo, ref):
        assert ref == "b" * 40
        return "", ""

    monkeypatch.setattr(gh, "api", api)
    monkeypatch.setattr(gh, "contribution_files", files)
    issue = gh.issue("o/r", 1)
    assert issue.recent_fix_bases == ["dev", "dev"]
    assert requested_branch(issue) == "dev"
    assignees.update(totalCount=1, nodes=[{"login": "Operator"}])
    assert "issue has an assignee" in gh.issue("o/r", 1).conflicts
    gh.assignment_for = lambda repo, number: "operator" if (repo, number) == ("o/r", 1) else None
    monkeypatch.setattr(gh, "login", lambda: "Operator")
    assert gh.issue("o/r", 1).assigned_to_viewer == "operator"
    assert not gh.issue("o/r", 1).conflicts
    assert gh.issue("o/r", 2).conflicts
    assignees["totalCount"] = 2
    assert gh.issue("o/r", 1).conflicts
    assignees.update(totalCount=0, nodes=[])
    assert gh.issue("o/r", 1).conflicts
    assignees.update(totalCount=1, nodes=[{"login": "Operator"}])
    monkeypatch.setattr(gh, "login", lambda: "another-account")
    assert gh.issue("o/r", 1).conflicts


@pytest.mark.parametrize(
    ("guidance", "target"),
    [
        ("Please target the `release/v1.2` branch, not main.", "release/v1.2"),
        ("Pull requests should target develop.", "develop"),
        ("Please open a PR against the default branch.", "main"),
        ("2) Open a pull request against `develop`.", "develop"),
        ("5. Push your branch and open a pull request against `main`. Describe the change.", "main"),
        ("Open an issue.", None),
        ("Pilot the control arm before you fix a threshold against it.", None),
        ("Merging a stacked PR with `--delete-branch` auto-closes its child.", None),
        ("Work on a branch and keep the installed application separate from the source checkout.", None),
        ("Work on a new branch.", None),
        ("When ready to submit, use standard keywords in your PR description to link the issue.", None),
        ("To fix your code, update your existing branch and push the commits to your fork.", None),
    ],
)
def test_directives_resolve_whole_branch_names(rig, guidance, target):
    i = rig[2].issue_value
    i.policy = guidance
    assert requested_branch(i) == target


def test_numbered_branch_instruction_with_a_condition_is_still_ambiguous(rig):
    issue = rig[2].issue_value
    issue.policy = "5. Push your branch and open a pull request against main if the patch is small."
    with pytest.raises(PublicationConflict, match="unclear contribution branch"):
        requested_branch(issue)


def test_non_code_labels_and_sparse_history_do_not_exclude_a_bug(rig):
    _, _, gh, _, engine = rig
    issue = gh.issue_value
    issue.labels = ["documentation", "bug"]
    issue.recent_fix_bases = ["other"]
    assert engine.repair_base(issue, rig[0].repositories[0]) == ("main", gh.sha)


def test_filtered_candidate_leaves_native_slot_for_next_issue(rig):
    config, store, gh, _, engine = rig
    config.limits.attempts_per_day = 1
    issues = {n: gh.issue_value.model_copy(deep=True, update={"number": n}) for n in [1, 2]}
    issues[1].comments = [note("This is by design.")]
    gh.issue_candidates = lambda *args: [i.model_dump() for i in issues.values()]
    gh.issue = lambda repo, number: issues[number].model_copy(deep=True)
    action = Desktop(engine).tick()
    assert action["action"] == "dispatch"
    assert store.get(action["task_id"])["issue"] == 2
    assert store.usage()["attempts"] == 1


def test_explicit_maintainer_refusal_and_chinese_target(rig):
    issue = rig[2].issue_value
    issue.comments = [note("We are not accepting pull requests for this issue.")]
    assert maintainer_reason(issue)
    issue.comments = [note("请向 `support/v2` 分支提交 PR。")]
    assert requested_branch(issue) == "support/v2"


def test_stated_release_regression_is_admitted_and_branch_heading_is_read(rig):
    issue = rig[2].issue_value
    issue.title = "Release 2.3 crashes when the parser receives an empty field"
    issue.policy = "## Target branch\nTarget branch: `maint/2.3`"
    assert scope_reason(issue) is None
    assert requested_branch(issue) == "maint/2.3"
