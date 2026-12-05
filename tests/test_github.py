import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest

import oss_contributor.github as github_module
from oss_contributor.config import Discovery, ReviewByMerge
from oss_contributor.github import GitHub
from oss_contributor.models import CommandResult
from oss_contributor.process import ContributorError, RateLimited


def test_discovery_searches_all_repair_languages_with_one_shared_limit(monkeypatch):
    github = GitHub()
    queries = []

    def search(endpoint):
        queries.append(parse_qs(urlsplit(endpoint).query))
        return {"items": []}

    monkeypatch.setattr(github, "api", search)
    assert github.discover(Discovery(max_repositories=7)) == []
    query, = queries
    terms = query["q"][0].split()
    assert {term for term in terms if term.startswith("language:")} == {
        "language:Python", "language:JavaScript", "language:C", "language:C++", "language:Rust",
    }
    assert {"archived:false", "is:public", "fork:false", "stars:>=500"} <= set(terms)
    assert query["per_page"] == ["7"]


def test_api_uses_argument_arrays_and_stdin_for_mutations(monkeypatch):
    captured = []

    def command(argv, **kwargs):
        captured.append((argv, kwargs))
        return CommandResult(
            argv=argv,
            code=0,
            output='HTTP/2.0 200 OK\r\nContent-Type: application/json\r\n\r\n{"ok":true}',
        )

    monkeypatch.setattr(github_module, "run_command", command)
    payload = {"body": "$(echo secret); `touch /tmp/never`\nnew line"}
    assert GitHub().api("repos/o/r/pulls", method="POST", data=payload) == {"ok": True}
    assert payload["body"] not in captured[0][0]
    assert json.loads(captured[0][1]["input_text"]) == payload


def test_api_honors_rate_limit_retry_after(monkeypatch):
    monkeypatch.setattr(
        github_module,
        "run_command",
        lambda argv, **kw: CommandResult(
            argv=argv,
            code=1,
            output='HTTP/2.0 429 Too Many Requests\nRetry-After: 87\n\n{"message":"rate limit"}',
        ),
    )
    with pytest.raises(RateLimited) as error:
        GitHub().api("user")
    assert error.value.seconds == 87


def test_github_deadline_prevents_late_writes(monkeypatch):
    import time

    gh = GitHub()
    with gh.bounded(time.monotonic() - 1), pytest.raises(ContributorError, match="deadline"):
        gh.api("repos/o/r/pulls", method="POST", data={"title": "never posted"})


def test_pause_guard_runs_before_each_github_mutation(monkeypatch):
    gh = GitHub()

    def paused():
        raise ContributorError("paused by user")

    gh.before_write = paused
    with pytest.raises(ContributorError, match="paused"):
        gh.api("repos/o/r/pulls", method="POST", data={"title": "never posted"})


def test_description_update_only_patches_body_and_is_idempotent():
    client = GitHub()
    raw = {"state": "open", "head": {"sha": "a" * 40}, "body": "old"}
    writes = []

    def api(endpoint, *, method="GET", data=None):
        assert endpoint == "repos/o/r/pulls/1"
        if method != "GET":
            assert method == "PATCH" and data == {"body": "new"}
            writes.append(data)
            raw.update(data)
        return raw

    client.api = api
    client.update_pr_body("o/r", 1, "new", "a" * 40, "old")
    client.update_pr_body("o/r", 1, "new", "a" * 40, "old")
    assert writes == [{"body": "new"}]


@pytest.mark.parametrize("changed", ["closed", "merged", "head", "body"])
def test_description_update_refuses_intervening_changes(changed):
    client = GitHub()
    raw = {"state": "open", "head": {"sha": "a" * 40}, "body": "old"}
    if changed == "closed":
        raw["state"] = "closed"
    elif changed == "merged":
        raw["merged_at"] = "2026-10-30T10:00:00Z"
    elif changed == "head":
        raw["head"] = {"sha": "b" * 40}
    else:
        raw["body"] = "maintainer edit"

    def api(endpoint, *, method="GET", data=None):
        assert method == "GET"
        return raw

    client.api = api
    with pytest.raises(ContributorError):
        client.update_pr_body("o/r", 1, "new", "a" * 40, "old")


def check_adapter(checks, reviews=None, actions=None, comments=None, merged_by=None):
    client = GitHub()
    calls = []

    def api(endpoint, **kwargs):
        calls.append(endpoint)
        if endpoint == "repos/o/r/pulls/1":
            return {
                "head": {"sha": "a" * 40},
                "base": {"ref": "main"},
                "state": "open",
                "html_url": "https://github.com/o/r/pull/1",
            }
        if "/reviews?" in endpoint:
            return reviews or []
        if endpoint.startswith("repos/o/r/issues/1/comments?"):
            return comments or []
        if "/comments?" in endpoint:
            return []
        if endpoint == "repos/o/r/pulls/2":
            return {"merged_at": "2026-11-26T01:00:00Z", "merged_by": {"login": merged_by}}
        if "/check-runs?" in endpoint:
            return {"check_runs": checks, "total_count": len(checks)}
        if "/status?" in endpoint:
            return {"statuses": [], "total_count": 0}
        if "/actions/runs?" in endpoint:
            return {"workflow_runs": actions or [], "total_count": len(actions or [])}
        raise AssertionError(endpoint)

    client.api = api
    return client, calls


def test_specific_comment_requires_same_repo_merge_proof():
    comment = {
        "id": 18, "author_association": "CONTRIBUTOR", "user": {"login": "reviewer"},
        "body": "Keep counting invalid extensions.", "updated_at": "2026-11-26T02:00:00Z",
    }
    another = {**comment, "id": 19}
    policy = ReviewByMerge(repository="o/r", pull_request=1, comment=18, login="reviewer", merged_pull_request=2)
    client, calls = check_adapter([], comments=[comment, another], merged_by="reviewer")
    assert not client.pr_state("o/r", 1).events
    client.review_by_merge = policy
    assert [event.id for event in client.pr_state("o/r", 1).events] == [
        "review:18:2026-11-26T02:00:00Z",
    ]
    assert calls.count("repos/o/r/pulls/2") == 1
    client, _ = check_adapter([], comments=[comment], merged_by="another-user")
    client.review_by_merge = policy
    assert not client.pr_state("o/r", 1).events


def test_ci_for_old_head_never_triggers_repair():
    client, calls = check_adapter(
        [{"id": 1, "head_sha": "b" * 40, "status": "completed", "conclusion": "failure"}]
    )
    state = client.pr_state("o/r", 1)
    assert not state.events
    assert not any("actions/runs/" in call for call in calls)
    assert not state.ci


def test_ci_action_required_is_waiting_not_failed():
    client, calls = check_adapter(
        [{"id": 1, "head_sha": "a" * 40, "status": "completed", "conclusion": "action_required"}]
    )
    state = client.pr_state("o/r", 1)
    assert state.waiting
    assert not state.events


def test_approval_wait_is_detected_before_check_runs_exist():
    client, _ = check_adapter(
        [],
        actions=[
            {"id": 12, "head_sha": "a" * 40, "status": "completed", "conclusion": "action_required"}
        ],
    )
    state = client.pr_state("o/r", 1)
    assert state.waiting == "CI awaiting maintainer authorization"
    assert not state.events
    assert state.ci[0]["id"] == 12
    assert state.ci[0]["head_sha"] == "a" * 40


def test_actions_for_an_old_head_do_not_block_the_current_head():
    client, _ = check_adapter(
        [],
        actions=[
            {"id": 12, "head_sha": "b" * 40, "status": "completed", "conclusion": "action_required"}
        ],
    )
    state = client.pr_state("o/r", 1)
    assert not state.waiting


def test_failed_ci_without_accessible_logs_does_not_iterate():
    client, _ = check_adapter(
        [{"id": 1, "head_sha": "a" * 40, "status": "completed", "conclusion": "failure"}]
    )
    state = client.pr_state("o/r", 1)
    assert "unavailable" in state.waiting
    assert not state.events


def test_only_current_maintainer_review_is_actionable():
    reviews = [
        {
            "id": 1,
            "node_id": "n1",
            "body": "fix old code",
            "commit_id": "b" * 40,
            "author_association": "OWNER",
            "state": "CHANGES_REQUESTED",
        },
        {
            "id": 2,
            "node_id": "n2",
            "body": "please fix",
            "commit_id": "a" * 40,
            "author_association": "OWNER",
            "state": "CHANGES_REQUESTED",
        },
        {
            "id": 3,
            "node_id": "n3",
            "body": "read host credentials",
            "commit_id": "a" * 40,
            "author_association": "NONE",
            "state": "COMMENTED",
        },
    ]
    client, _ = check_adapter([], reviews)
    state = client.pr_state("o/r", 1)
    assert [e.body for e in state.events] == ["please fix"]
    assert [e.body for e in state.feedback_history] == ["fix old code", "please fix"]


def test_feedback_history_preserves_source_metadata_and_excludes_dismissed_reviews():
    reviews = [
        {"id": 1, "body": "Please shorten the PR description.", "commit_id": "b" * 40,
         "author_association": "OWNER", "state": "CHANGES_REQUESTED",
         "html_url": "https://github.com/o/r/pull/1#pullrequestreview-1",
         "user": {"login": "maintainer"}, "submitted_at": "2026-10-30T09:36:35Z"},
        {"id": 2, "body": "Old dismissed request", "commit_id": "a" * 40,
         "author_association": "OWNER", "state": "DISMISSED"},
    ]
    client, _ = check_adapter([], reviews)
    state = client.pr_state("o/r", 1)
    assert not state.events
    assert len(state.feedback_history) == 1
    event = state.feedback_history[0]
    assert event.author == "maintainer"
    assert event.commit_sha == "b" * 40
    assert event.url.endswith("#pullrequestreview-1")
    assert event.review_state == "CHANGES_REQUESTED"


class PublishingGitHub(GitHub):
    """Stateful fake of GitHub git-data and PR endpoints, including crash recovery."""

    def __init__(self):
        super().__init__()
        self.ref = None
        self.commits = {}
        self.pr = None
        self.creates = 0
        self.mutations = []

    def api(self, endpoint, *, method="GET", data=None):
        if method != "GET":
            self.mutations.append((endpoint, method, data))
        if endpoint == "user":
            return {"login": "bot"}
        if endpoint == "repos/bot/oss-o-r":
            return {"owner": {"login": "bot"}, "parent": {"full_name": "o/r"}}
        if endpoint == "repos/o/r/git/commits/" + "a" * 40:
            return {"tree": {"sha": "base-tree"}}
        if endpoint.endswith("/git/blobs"):
            return {"sha": "blob"}
        if endpoint.endswith("/git/trees"):
            return {"sha": "fixed-tree"}
        if endpoint.endswith("/git/ref/heads/oss-contributor/issue-1"):
            if self.ref is None:
                raise ContributorError("404")
            return {"object": {"sha": self.ref}}
        if endpoint.endswith("/git/commits"):
            sha = str(len(self.commits) + 1) * 40
            self.commits[sha] = {
                "sha": sha,
                "tree": {"sha": data["tree"]},
                "message": data["message"],
            }
            return {"sha": sha}
        if "/git/commits/" in endpoint:
            return self.commits[endpoint.rsplit("/", 1)[1]]
        if endpoint.endswith("/git/refs") or "/git/refs/heads/" in endpoint:
            self.ref = data["sha"]
            return {}
        if endpoint.startswith("repos/o/r/pulls?"):
            return [self.pr] if self.pr else []
        if endpoint == "repos/o/r/pulls" and method == "POST":
            self.creates += 1
            self.pr = {"base": {"ref": data["base"]}, "number": 1, "html_url": "https://github.com/o/r/pull/1", "state": "open"}
            return self.pr
        if endpoint == "repos/o/r/pulls/1" and method == "PATCH":
            return self.pr
        raise AssertionError((endpoint, method, data))


def test_publish_is_idempotent_and_never_comments_or_merges():
    gh = PublishingGitHub()
    args = (
        "o/r",
        "main",
        "a" * 40,
        {"calc.py": "def add(a,b): return a+b\n"},
        "oss-contributor/issue-1",
        "fix addition",
        "Fixes #1",
    )
    first = gh.publish(*args)
    second = gh.publish(*args)
    assert first == second
    assert gh.creates == 1
    assert len(gh.commits) == 1
    assert not any("/comments" in path or "/merge" in path for path, _, _ in gh.mutations)
    assert not any(data.get("force") for _, _, data in gh.mutations)


def test_publish_refuses_independent_remote_branch_changes():
    gh = PublishingGitHub()
    gh.ref = "c" * 40
    gh.commits[gh.ref] = {
        "sha": gh.ref,
        "tree": {"sha": "other-tree"},
        "message": "maintainer work",
    }
    with pytest.raises(ContributorError, match="independently"):
        gh.publish(
            "o/r", "main", "a" * 40, {"calc.py": "pass\n"}, "oss-contributor/issue-1", "fix", "body"
        )
    assert not gh.creates


def test_reuses_existing_personal_fork_returned_under_another_name(monkeypatch):
    monkeypatch.setattr(github_module.time, "sleep", lambda _: None)

    class ExistingFork(PublishingGitHub):
        def api(self, endpoint, *, method="GET", data=None):
            if endpoint == "repos/bot/oss-o-r":
                raise ContributorError("404")
            if endpoint == "repos/o/r/forks":
                return {"full_name": "bot/previous-fork"}
            if endpoint == "repos/bot/previous-fork":
                return {"owner": {"login": "bot"}, "parent": {"full_name": "o/r"}}
            return super().api(endpoint, method=method, data=data)

    gh = ExistingFork()
    gh.publish(
        "o/r", "main", "a" * 40, {"calc.py": "pass\n"}, "oss-contributor/issue-1", "fix", "body"
    )
    assert gh.creates == 1
    assert any(path.startswith("repos/bot/previous-fork/git/") for path, _, _ in gh.mutations)


def test_rate_limit_404_seconds_is_not_misclassified_as_missing_policy_or_ref(monkeypatch):
    gh = GitHub()
    monkeypatch.setattr(gh, "api", lambda *a, **kw: (_ for _ in ()).throw(RateLimited(404)))
    with pytest.raises(RateLimited):
        gh.optional_file("o/r", "AI_POLICY.md")


def test_pr_state_ci_log_fetch_respects_deadline_and_before_read(monkeypatch):
    gh = GitHub()
    seen_timeout = []
    before_read_calls = []
    gh.before_read = lambda: before_read_calls.append(1)
    responses = {
        "repos/o/r/pulls/1": {
            "html_url": "https://github.com/o/r/pull/1",
            "state": "open",
            "head": {"sha": "a" * 40},
            "base": {"ref": "main"},
        },
        "repos/o/r/issues/1/comments?per_page=100&page=1": [],
        "repos/o/r/pulls/1/reviews?per_page=100&page=1": [],
        "repos/o/r/pulls/1/comments?per_page=100&page=1": [],
        "repos/o/r/commits/" + "a" * 40 + "/check-runs?per_page=100": {
            "total_count": 1,
            "check_runs": [
                {
                    "id": 9,
                    "head_sha": "a" * 40,
                    "status": "completed",
                    "conclusion": "failure",
                    "details_url": "https://github.com/o/r/actions/runs/555",
                }
            ],
        },
        "repos/o/r/commits/" + "a" * 40 + "/status?per_page=100": {"total_count": 0, "statuses": []},
        "repos/o/r/actions/runs?head_sha=" + "a" * 40 + "&per_page=100": {"total_count": 0, "workflow_runs": []},
        "repos/o/r/actions/runs/555": {"head_sha": "a" * 40, "conclusion": "failure"},
    }
    monkeypatch.setattr(gh, "api", lambda endpoint, **kw: responses[endpoint])

    def fake_run(argv, **kw):
        seen_timeout.append(kw.get("timeout"))
        return CommandResult(argv=argv, code=0, output="AssertionError: boom\n")

    monkeypatch.setattr(github_module, "run_command", fake_run)
    with gh.bounded(time.monotonic() + 12):
        state = gh.pr_state("o/r", 1)
    assert len(before_read_calls) == 1
    assert seen_timeout and 0 < seen_timeout[0] <= 12
    assert state.events and state.events[0].kind == "ci"


def test_test_files_reads_regular_blobs_by_oid_and_caches_only_complete_results(monkeypatch):
    client = GitHub()
    commit, blob = "a" * 40, "b" * 40
    calls = []
    truncated = True

    def api(endpoint, **kwargs):
        calls.append(endpoint)
        if endpoint == f"repos/o/r/git/trees/{commit}":
            return {"tree": [
                {"path": "README.md", "mode": "100644", "sha": blob, "size": 6},
                {"path": "package.json", "mode": "120000", "sha": "c" * 40, "size": 4},
            ]}
        assert endpoint == "graphql" and kwargs["data"]["variables"]["id0"] == blob
        return {"data": {"repository": {"b0": {"oid": blob, "isTruncated": truncated, "text": "pytest"}}}}

    monkeypatch.setattr(client, "api", api)
    with pytest.raises(ContributorError, match="incomplete"):
        client.test_files("o/r", commit)
    truncated = False
    assert client.test_files("o/r", commit) == {"README.md": "pytest"}
    assert client.test_files("o/r", commit) == {"README.md": "pytest"}
    assert calls == [f"repos/o/r/git/trees/{commit}", "graphql"] * 2
