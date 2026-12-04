import hashlib
import json
from contextlib import nullcontext
from pathlib import Path

import pytest
from test_desktop import complete

from oss_contributor.desktop import Desktop
from oss_contributor.models import ReviewEvent
from oss_contributor.process import ContributorError
from oss_contributor.reviewed_revision import ReviewedRevision, rebase_prior_changes, sha256


@pytest.mark.parametrize("scenario", ["publish", "retry_after_push", "tamper", "changed_review", "changed_body"])
def test_pinned_existing_pr_revision(rig, tmp_path, monkeypatch, scenario):
    config, store, github, _, engine = rig
    desktop = Desktop(engine)
    action = desktop.tick()
    complete(desktop, action, tmp_path)
    ident = action["task_id"]
    data = store.get(ident)["data"]
    path = data["regression_path"]
    old_head = github.state.head_sha
    event = ReviewEvent(id="review:123", body="Update the test", commit_sha=old_head,
                        review_state="CHANGES_REQUESTED", url=f"{github.state.url}#pullrequestreview-123")
    github.state.events = [event]
    request = ReviewedRevision(repository="owner/demo", pull_request=8, review=123, review_sha256=sha256(event.body),
                               head_sha=old_head, base_sha=github.sha, regression_path=path,
                               regression=data["changes"][path] + "\n", previous_body_sha256=sha256(github.state.body),
                               body="Fixes #1. AI-assisted with Codex. <!-- oss-contributor:issue:1 -->")
    bundle = tmp_path / "revision.json"
    bundle.write_text(request.model_dump_json())
    config.reviewed_revision_sha256 = hashlib.sha256(bundle.read_bytes()).hexdigest()
    if scenario == "tamper":
        bundle.write_text(json.dumps({"body": "different"}))
    elif scenario == "changed_review":
        event.body = "new requirements"
    elif scenario == "changed_body":
        github.state.body = "human edit"

    monkeypatch.setattr(github, "bounded", lambda deadline: nullcontext(), raising=False)
    writes = []
    def publish(repo, base_branch, sha, changes, branch, title, body, *, expected_pr, previous_head,
                expected_body, expected_ref, record_commit):
        assert previous_head == old_head and expected_pr == 8 and expected_ref == github.state.head_sha
        if github.state.head_sha == old_head:
            record_commit("c" * 40)
            github.state.head_sha = "c" * 40
            github.state.events = []
            writes.append("head")
            if scenario == "retry_after_push":
                raise TimeoutError("lost ref response")
        github.update_pr_body(repo, expected_pr, body, github.state.head_sha, expected_body)
        writes.append("body")
        return {"number": 8, "head_sha": github.state.head_sha, "url": github.state.url}
    monkeypatch.setattr(github, "publish", publish)
    if scenario in ("tamper", "changed_review", "changed_body"):
        with pytest.raises(ContributorError):
            desktop.apply_reviewed_revision(ident, bundle)
        assert not writes and store.get(ident)["status"] == "open"
        return
    result = desktop.apply_reviewed_revision(ident, bundle)
    if scenario == "retry_after_push":
        assert result["status"] == "publishing"
        store.update(ident, next_reconcile=0)
        result = desktop.apply_reviewed_revision(ident, bundle)
    assert result["status"] == "open"
    assert desktop.apply_reviewed_revision(ident, bundle)["status"] == "already published"
    assert writes == ["head", "body"] and store.seen(ident, event.id)
    final = store.get(ident)["data"]
    assert final["revisions"] == 1
    assert json.loads((Path(final["evidence_dir"]) / "validation-report.json").read_text()) == final["report"]
    assert any(note["kind"] == "pr_updated" for note in store.notifications())


def test_source_rebase_preserves_unrelated_upstream_changes_and_refuses_conflict():
    request = ReviewedRevision.model_construct(regression_path="tests/test_x.py", regression="updated assertion")
    old = {"x.py": "alpha\nb\nc\nd\ne\n"}
    prior = {"x.py": "fixed\nb\nc\nd\ne\n", request.regression_path: "assertion"}
    result = rebase_prior_changes(prior, old, {"x.py": old["x.py"] + "new\n"}, request)
    assert result == {**prior, "x.py": prior["x.py"] + "new\n", request.regression_path: request.regression}
    with pytest.raises(ContributorError, match="conflict"):
        rebase_prior_changes(prior, old, {"x.py": old["x.py"].replace("alpha", "other")}, request)
