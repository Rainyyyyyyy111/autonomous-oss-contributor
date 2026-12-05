from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from math import ceil
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlparse
from zoneinfo import ZoneInfo

from .admission import PROJECT_FILES, README
from .config import Discovery, ReviewByMerge
from .errors import (
    AuthenticationBlocked,
    Cancelled,
    InvalidArguments,
    ProtocolFailure,
    RemoteRejected,
    TransientFailure,
)
from .models import Issue, NotificationBatch, PRState, ReviewEvent
from .process import ContributorError, PublicationConflict, RateLimited, run_bytes, run_command
from .retries import RetryBudget, RetryPolicy, retry_read
from .safety import MAX_ARCHIVE, STOP, unpack_archive

ISSUE_QUERY = """query($owner:String!,$name:String!,$number:Int!){
 repository(owner:$owner,name:$name){isArchived isFork visibility defaultBranchRef{name target{oid}}
 pullRequests(first:20,states:[MERGED],orderBy:{field:UPDATED_AT,direction:DESC}){
 nodes{title mergedAt baseRefName authorAssociation author{__typename}}}
 issue(number:$number){number title body url state authorAssociation
 assignees(first:1){totalCount nodes{login}}
 labels(first:50){nodes{name} pageInfo{hasNextPage}}
 comments(first:100){nodes{body authorAssociation author{login}} pageInfo{hasNextPage}}
 timelineItems(last:100,itemTypes:[CROSS_REFERENCED_EVENT]){
 pageInfo{hasPreviousPage} nodes{... on CrossReferencedEvent{
 source{... on PullRequest{number title state url}}}}}}}}"""


# A fixed read-only query lets the retry policy distinguish blob reads from mutations.
BLOB_BATCH = 8
BLOBS_QUERY = (
    "query($owner:String!,$name:String!," + ",".join(f"$id{i}:GitObjectID!" for i in range(BLOB_BATCH))
    + "){repository(owner:$owner,name:$name){" + " ".join(
        f"b{i}:object(oid:$id{i}){{... on Blob{{oid isTruncated text}}}}" for i in range(BLOB_BATCH)
    ) + "}}"
)


def _is_not_found(exc: ContributorError) -> bool:
    """Recognize HTTP 404 without misclassifying RateLimited(404) or typed failures."""
    if isinstance(exc, RemoteRejected):
        return exc.status == 404
    return type(exc) is ContributorError and bool(re.search(r"\b404\b", str(exc)))


class GitHub:
    def __init__(self, timezone: str = "Asia/Singapore"):
        self._login: str | None = None
        self._test_files: dict[tuple[str, str], dict[str, str]] = {}
        self._guides: dict[tuple[str, str], tuple[str, str]] = {}
        self.assignment_for: Callable[[str, int], str | None] = lambda repo, number: None
        self.timezone = timezone
        self.deadline: float | None = None
        self.before_write: Callable[[], None] | None = None
        self.before_read: Callable[[], Any] | None = None
        self.retry_policy = RetryPolicy()
        self.retry_budget = RetryBudget(self.retry_policy)
        self.reserve_retry: Callable[[], bool] | None = None
        self.on_error: Callable | None = None
        self.response_headers: dict[str, str] = {}
        self.response_status: int = 0
        self.notification_poll_interval: int = 60
        self.review_by_merge: ReviewByMerge | None = None

    @contextmanager
    def bounded(self, deadline: float):
        previous = self.deadline
        self.deadline = min(previous, deadline) if previous is not None else deadline
        try:
            yield
        finally:
            self.deadline = previous

    def timeout(self, maximum: float) -> float:
        if self.deadline is None:
            return maximum
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise Cancelled("GitHub task deadline exceeded")
        return min(maximum, remaining)

    def api(
        self, endpoint: str, *, method: str = "GET", data: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        safe = method == "GET" and endpoint != "graphql" or (
            method == "POST" and endpoint == "graphql" and data is not None
            and data.get("query") in (ISSUE_QUERY, BLOBS_QUERY)
        )

        def operation(deadline):
            with self.bounded(deadline) if deadline is not None else nullcontext():
                return self._api_once(endpoint, method=method, data=data, headers=headers, safe=safe)

        return retry_read(operation, safe=safe, policy=self.retry_policy,
                          reserve=self.reserve_retry or self.retry_budget.reserve,
                          deadline=self.deadline, check=(self.before_read or (lambda: None)) if safe else lambda: None,
                          on_error=self.on_error or (lambda info: None))

    def _api_once(self, endpoint: str, *, method: str, data: dict | None,
                  headers: dict | None, safe: bool):
        if not safe and self.before_write:
            self.before_write()
        self.response_headers, self.response_status = {}, 0
        argv = ["gh", "api", "--include", "--method", method, endpoint]
        for key, value in (headers or {}).items():
            argv += ["--header", f"{key}: {value}"]
        if data is not None:
            argv += ["--input", "-"]
        result = run_command(
            argv,
            input_text=json.dumps(data) if data is not None else None,
            timeout=self.timeout(60),
            max_output=2_000_000,
        )
        # gh --include returns HTTP headers followed by JSON; redirects can add blocks.
        match = list(re.finditer(r"(?m)^\s*[\[{]", result.output))
        header = result.output[: match[0].start()] if match else result.output
        # Keep only the final HTTP header block (gh may follow a redirect).
        blocks = re.split(r"(?im)^HTTP/[^\r\n]+", header)
        self.response_headers = {
            key.lower(): value.strip()
            for key, value in re.findall(r"(?m)^([\w-]+):[ \t]*([^\r\n]*)", blocks[-1])
        }
        statuses = re.findall(r"(?im)^HTTP/\S+\s+(\d{3})", header)
        self.response_status = int(statuses[-1]) if statuses else 0
        if self.response_status == 304:
            return None
        if result.code or self.response_status >= 400:
            if (
                self.response_status == 429
                or self.response_status == 403 and self.response_headers.get("x-ratelimit-remaining") == "0"
                or self.response_status in {403, 408, 500, 502, 503, 504}
                and "retry-after" in self.response_headers
            ):
                retry_value = self.response_headers.get("retry-after", "")
                retry = re.fullmatch(r"\d+", retry_value)
                reset_value = self.response_headers.get("x-ratelimit-reset", "")
                reset = re.fullmatch(r"\d+", reset_value)
                wait = (
                    int(retry_value)
                    if retry
                    else max(60, int(reset_value) - int(time.time()))
                    if reset
                    else 600
                )
                if retry_value and not retry:
                    try:
                        stamp = parsedate_to_datetime(retry_value)
                        if stamp.tzinfo is not None:
                            wait = max(0, ceil(stamp.timestamp() - time.time()))
                    except (ValueError, TypeError, OverflowError):
                        pass
                raise RateLimited(wait)
            status = self.response_status
            if status in {401, 403}:
                raise AuthenticationBlocked(f"GitHub authentication/permission blocked (HTTP {status})")
            if status in {408, 500, 502, 503, 504}:
                raise TransientFailure(f"GitHub temporary read/transport failure (HTTP {status})")
            if status in {400, 422}:
                raise InvalidArguments(f"GitHub request rejected (HTTP {status})")
            if status in {409, 412}:
                raise PublicationConflict(f"GitHub conflict (HTTP {status})")
            raise RemoteRejected(status)
        if not match:
            return None
        try:
            return json.loads(result.output[match[0].start() :])
        except ValueError:
            raise ProtocolFailure("GitHub returned invalid or oversized JSON evidence") from None

    def login(self) -> str:
        if self._login is None:
            self._login = self.api("user")["login"]
        return self._login

    def notification_batch(
        self, since: str, last_modified: str = "", max_pages: int = 10
    ) -> NotificationBatch:
        """Read the inbox without changing GitHub read state or following subject URLs."""
        endpoint = "notifications?" + urlencode({
            "all": "true", "participating": "false", "since": since, "per_page": 50,
        })
        result = NotificationBatch()
        self.notification_poll_interval = 60
        visited = set()
        for page in range(max_pages):
            if endpoint in visited:
                raise ContributorError("GitHub notification pagination loop")
            visited.add(endpoint)
            rows = self.api(
                endpoint, headers={"If-Modified-Since": last_modified}
                if page == 0 and last_modified else None,
            )
            interval = self.response_headers.get("x-poll-interval", "60")
            if not interval.isdigit():
                raise ContributorError("invalid GitHub notification poll interval")
            result.poll_interval = max(result.poll_interval, int(interval))
            self.notification_poll_interval = result.poll_interval
            if page == 0:
                result.last_modified = self.response_headers.get("last-modified", "")
                result.not_modified = self.response_status == 304
            if result.not_modified:
                return result
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ContributorError("invalid GitHub notifications response")
            result.rows.extend(rows)
            link = self.response_headers.get("link", "")
            following = re.search(r'<([^>]+)>;\s*rel="next"', link)
            if not following:
                return result
            target = urlparse(following[1])
            query = parse_qs(target.query)
            if (
                target.scheme != "https" or target.netloc != "api.github.com"
                or target.path != "/notifications" or target.fragment
                or query.get("since") != [since]
                or query.get("all") != ["true"]
                or query.get("participating") != ["false"]
                or query.get("per_page") != ["50"]
                or not query.get("page", [""])[0].isdigit()
            ):
                raise ContributorError("untrusted GitHub notification pagination URL")
            endpoint = target.path.lstrip("/") + "?" + target.query
        raise ContributorError("GitHub notification pagination bound exceeded; cursor unchanged")

    def discover(self, options: Discovery) -> list[dict]:
        since = datetime.now(ZoneInfo(self.timezone)).date() - timedelta(days=options.pushed_days)
        languages = "language:Python language:JavaScript language:C language:C++ language:Rust"
        query = f"{languages} stars:>={options.min_stars} pushed:>={since} archived:false is:public fork:false"
        result = self.api(
            "search/repositories?"
            + urlencode(
                {"q": query, "sort": "stars", "order": "desc", "per_page": options.max_repositories}
            )
        )
        return [
            {
                "fullName": row["full_name"],
                "stargazersCount": row["stargazers_count"],
                "description": row.get("description"),
                "url": row["html_url"],
            }
            for row in result["items"]
        ]

    def issue_numbers(self, repo: str, limit: int) -> list[int]:
        return [row["number"] for row in self.issue_candidates(repo, limit, False)]

    def issue_candidates(self, repo: str, limit: int, include_unlabelled: bool = True) -> list[dict]:
        """Bounded bug-first search. Search evidence is not an ownership clearance."""
        rows: list[dict] = []
        filters = ["label:bug"] + (["-label:bug"] if include_unlabelled else [])
        for label in filters:
            remaining = limit - len(rows)
            if remaining <= 0:
                break
            result = self.api(
                "search/issues?" + urlencode({
                    "q": f"repo:{repo} is:issue is:open {label}",
                    "sort": "updated", "order": "desc", "per_page": remaining,
                })
            )
            if result.get("incomplete_results"):
                raise ContributorError("issue discovery search is incomplete")
            for row in result["items"]:
                if row.get("pull_request") or any(r["number"] == row["number"] for r in rows):
                    continue
                rows.append({
                    "number": row["number"], "title": row.get("title") or "",
                    "body": (row.get("body") or "")[:20_000],
                    "url": row.get("html_url") or "",
                    "labels": [v["name"] for v in row.get("labels", [])],
                    "created_at": row.get("created_at") or "",
                    "updated_at": row.get("updated_at") or "",
                    "assignees": len(row.get("assignees", [])),
                    "assignee_logins": [person.get("login") for person in row.get("assignees", [])],
                    "source": "github_search", "ownership_checked": False,
                })
        return rows

    def optional_file(self, repo: str, path: str, ref: str | None = None) -> str:
        endpoint = f"repos/{repo}/contents/{path}" + ("?" + urlencode({"ref": ref}) if ref else "")
        try:
            data = self.api(endpoint)
        except ContributorError as exc:
            if _is_not_found(exc):
                return ""
            raise
        if not isinstance(data, dict) or data.get("encoding") != "base64":
            raise ContributorError("unsupported GitHub policy file")
        content = base64.b64decode(data["content"])
        if len(content) > 100_000:
            raise ContributorError("policy file too large")
        return content.decode("utf-8")

    def issue(self, repo: str, number: int) -> Issue:
        owner, name = repo.split("/")
        response = self.api(
            "graphql",
            method="POST",
            data={
                "query": ISSUE_QUERY,
                "variables": {"owner": owner, "name": name, "number": number},
            },
        )
        if response.get("errors"):
            raise ContributorError("Issue evidence could not be fully queried")
        repository = response["data"]["repository"]
        if not repository or not repository.get("issue"):
            return Issue(
                repo=repo.lower(),
                number=number,
                title="Unavailable issue",
                state="closed",
                conflicts=["issue or repository is unavailable"],
            )
        raw = repository["issue"]
        conflicts = []
        if repository["isArchived"] or repository["visibility"] != "PUBLIC":
            conflicts.append("repository must be public and active")
        required_login = self.assignment_for(repo, number)
        own_assignment = False
        if required_login:
            owners = raw["assignees"]
            own_assignment = (
                owners["totalCount"] == 1 and [n.get("login", "").lower() for n in owners.get("nodes", [])]
                == [required_login.lower()] and self.login().lower() == required_login.lower()
            )
            if not own_assignment:
                conflicts.append("the requested issue must be assigned solely to the authenticated contributor")
        elif raw["assignees"]["totalCount"]:
            conflicts.append("issue has an assignee")
        if (
            raw["comments"]["pageInfo"]["hasNextPage"]
            or raw["timelineItems"]["pageInfo"]["hasPreviousPage"]
            or raw["labels"]["pageInfo"]["hasNextPage"]
        ):
            conflicts.append("issue history is truncated; ownership is uncertain")
        for event in raw["timelineItems"]["nodes"]:
            source = (event or {}).get("source", {})
            if source.get("state") == "OPEN":
                conflicts.append(f"linked open PR: {source.get('url')}")
        linked = self.api(
            "search/issues?"
            + urlencode({"q": f"repo:{repo} is:pr is:open {number} in:body", "per_page": 100})
        )
        if linked.get("incomplete_results") or linked.get("total_count", 0) > len(linked["items"]):
            conflicts.append("open pull request search is incomplete")
        for pr in linked["items"]:
            if re.search(rf"(?:#|/issues/){number}\b", pr.get("body", "")):
                conflicts.append(f"open PR references issue: {pr['html_url']}")
        default = repository["defaultBranchRef"]
        if not default:
            conflicts.append("repository has no default branch")
        policy, template = self.contribution_files(repo, default["target"]["oid"]) if default else ("", "")
        cutoff = datetime.now(UTC) - timedelta(days=90)
        recent_fix_bases = [
            pr["baseRefName"] for pr in repository["pullRequests"]["nodes"]
            if pr["authorAssociation"] in {"NONE", "CONTRIBUTOR", "FIRST_TIMER", "FIRST_TIME_CONTRIBUTOR"}
            and (pr["author"] or {}).get("__typename") == "User"
            and re.search(r"\b(?:fix(?:es|ed)?|bugfix|regression)\b", pr["title"], re.I)
            and datetime.fromisoformat(pr["mergedAt"]) >= cutoff
        ]
        return Issue(
            repo=repo.lower(),
            number=number,
            title=raw["title"],
            body=raw["body"],
            url=raw["url"],
            state=raw["state"].lower(),
            labels=[x["name"] for x in raw["labels"]["nodes"]],
            comments=raw["comments"]["nodes"],
            assigned_to_viewer=required_login if own_assignment else None,
            conflicts=conflicts,
            policy=policy,
            recent_fix_bases=recent_fix_bases,
            author_association=raw["authorAssociation"],
            default_branch=default["name"] if default else "",
            default_sha=default["target"]["oid"] if default else "",
            pr_template=template,
        )

    def test_files(self, repo: str, sha: str) -> dict[str, str]:
        """Read small root manifests, READMEs and GitHub workflows at a single commit."""
        if not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise InvalidArguments("invalid test evidence SHA")

        key = (repo, sha)
        if key in self._test_files:
            return self._test_files[key]

        def tree(oid):
            result = self.api(f"repos/{repo}/git/trees/{oid}")
            if result.get("truncated"):
                raise ContributorError("incomplete test evidence tree")
            return {row["path"]: row for row in result["tree"]}

        root = tree(sha)
        selected = {path: row for path, row in root.items() if README.fullmatch(path) or path in PROJECT_FILES}
        if root.get(".github", {}).get("type") == "tree":
            workflows = tree(root[".github"]["sha"]).get("workflows", {})
            if workflows.get("type") == "tree":
                for path, row in tree(workflows["sha"]).items():
                    if path.lower().endswith((".yml", ".yaml")):
                        selected[f".github/workflows/{path}"] = row
        entries = [(path, row) for path, row in selected.items() if row.get("mode") in {"100644", "100755"}]
        if len(entries) > 128 or sum(row["size"] for _, row in entries) > 2_000_000:
            raise ContributorError("project test evidence exceeds size bound")
        result = {}
        owner, name = repo.split("/")
        for start in range(0, len(entries), BLOB_BATCH):
            batch = entries[start:start + BLOB_BATCH]
            if any(row["size"] > 300_000 for _, row in batch):
                raise ContributorError("project test evidence file exceeds size bound")
            ids = [row["sha"] for _, row in batch]
            variables = {"owner": owner, "name": name,
                         **{f"id{i}": ids[i] if i < len(ids) else "0" * 40 for i in range(BLOB_BATCH)}}
            payload = self.api("graphql", method="POST", data={"query": BLOBS_QUERY, "variables": variables})
            if payload.get("errors") or not (objects := (payload.get("data") or {}).get("repository")):
                raise ContributorError("could not read pinned project test evidence")
            for i, (path, row) in enumerate(batch):
                blob = objects.get(f"b{i}") or {}
                if blob.get("oid") != row["sha"] or blob.get("isTruncated") or not isinstance(blob.get("text"), str):
                    raise ContributorError("incomplete project test evidence file")
                result[path] = blob["text"]
        self._test_files = {key: result}
        return result

    def contribution_files(self, repo: str, ref: str) -> tuple[str, str]:
        key = (repo, ref)
        if key in self._guides:
            return self._guides[key]
        policy_parts = []
        for path in (
            "CONTRIBUTING.md",
            "CONTRIBUTING.rst",
            ".github/CONTRIBUTING.md",
            ".github/CONTRIBUTING.rst",
            "AI_POLICY.md",
            "AGENTS.md",
        ):
            text = self.optional_file(repo, path, ref)
            if text:
                policy_parts.append(f"--- {path} (untrusted repository text) ---\n{text}")
        template = ""
        for path in (
            ".github/PULL_REQUEST_TEMPLATE.md",
            "PULL_REQUEST_TEMPLATE.md",
            "docs/PULL_REQUEST_TEMPLATE.md",
            ".github/pull_request_template.md",
        ):
            template = self.optional_file(repo, path, ref)
            if template:
                break
        guides = ("\n".join(policy_parts), template)
        if re.fullmatch(r"[a-f0-9]{40}", ref):
            self._guides = {key: guides}
        return guides

    def base(self, repo: str, branch: str | None = None) -> tuple[str, str]:
        if branch is None:
            branch = self.api(f"repos/{repo}")["default_branch"]
        if (not branch or len(branch) > 255 or branch in {"@", "HEAD"} or ".." in branch
            or any(part in {"", ".", ".."} or part.startswith(".") or part.endswith(".lock")
                   for part in branch.split("/"))):
            raise PublicationConflict("invalid contribution branch")
        try:
            head = self.api(f"repos/{repo}/branches/{quote(branch, safe='')}")
        except RemoteRejected as exc:
            if exc.status == 404:
                raise PublicationConflict("contribution branch does not exist") from exc
            raise
        if head["name"] != branch or not re.fullmatch(r"[0-9a-f]{40}", head["commit"]["sha"]):
            raise PublicationConflict("GitHub did not confirm the exact contribution branch and SHA")
        return branch, head["commit"]["sha"]

    def snapshot(self, repo: str, sha: str) -> dict[str, str]:
        if not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise InvalidArguments("invalid base SHA")

        def operation(deadline):
            with self.bounded(deadline):
                code, payload, _ = run_bytes(
                    ["gh", "api", f"repos/{repo}/tarball/{sha}"],
                    timeout=self.timeout(self.retry_policy.archive_attempt_timeout_seconds),
                    max_output=MAX_ARCHIVE,
                    reject_truncation=True, merge_stderr=False,
                )
            if code:
                # Without trusted HTTP headers the failure is unknown, not guessed transient.
                raise ContributorError("repository download failed")
            return unpack_archive(payload)

        return retry_read(operation, safe=True, policy=self.retry_policy,
                          max_elapsed_seconds=self.retry_policy.archive_max_elapsed_seconds,
                          attempt_timeout_seconds=self.retry_policy.archive_attempt_timeout_seconds,
                          reserve=self.reserve_retry or self.retry_budget.reserve,
                          deadline=self.deadline, check=self.before_read or (lambda: None),
                          on_error=self.on_error or (lambda info: None))

    def _pages(self, endpoint: str) -> list[dict]:
        result = []
        for page in range(1, 11):
            rows = self.api(
                endpoint + ("&" if "?" in endpoint else "?") + f"per_page=100&page={page}"
            )
            result.extend(rows)
            if len(rows) < 100:
                return result
        raise ContributorError("GitHub evidence exceeds pagination bound")

    def pr_state(self, repo: str, number: int) -> PRState:
        raw = self.api(f"repos/{repo}/pulls/{number}")
        head = raw["head"]["sha"]
        state = "merged" if raw.get("merged_at") else raw["state"]
        events = []
        history = []
        stop = False
        comments = self._pages(f"repos/{repo}/issues/{number}/comments")
        reviews = self._pages(f"repos/{repo}/pulls/{number}/reviews")
        inline = self._pages(f"repos/{repo}/pulls/{number}/comments")
        for is_issue_comment, group in ((True, comments), (False, reviews), (False, inline)):
            for item in group:
                author = (item.get("user") or {}).get("login", "")
                if item.get("author_association") not in {"OWNER", "MEMBER", "COLLABORATOR"}:
                    approved = self.review_by_merge
                    if (
                        approved is None or not is_issue_comment
                        or (approved.repository.lower(), approved.pull_request, approved.comment, approved.login.lower())
                        != (repo.lower(), number, item.get("id"), author.lower())
                    ):
                        continue
                    previous = self.api(f"repos/{repo}/pulls/{approved.merged_pull_request}")
                    if not previous.get("merged_at") or (
                        (previous.get("merged_by") or {}).get("login", "").lower() != author.lower()
                    ):
                        continue
                body = item.get("body") or ""
                stop |= bool(STOP.search(body))
                if not body.strip() or item.get("state") == "DISMISSED":
                    continue
                event = ReviewEvent(
                    id=f"review:{item.get('node_id', item['id'])}:{item.get('updated_at', item.get('submitted_at', ''))}",
                    body=body,
                    url=item.get("html_url") or "",
                    author=author,
                    commit_sha=item.get("commit_id") or "",
                    path=item.get("path") or "",
                    review_state=item.get("state") or "",
                )
                history.append(event)
                if is_issue_comment or item.get("commit_id") == head:
                    events.append(event)
        checks = self.api(f"repos/{repo}/commits/{head}/check-runs?per_page=100")
        statuses = self.api(f"repos/{repo}/commits/{head}/status?per_page=100")
        waiting = ""
        ci = []
        # First-time fork contributions can require approval before GitHub creates
        # any check runs. Looking only at checks would incorrectly report no wait.
        try:
            actions = self.api(f"repos/{repo}/actions/runs?head_sha={head}&per_page=100")
        except RateLimited:
            raise
        except ContributorError:
            waiting = "GitHub Actions evidence unavailable"
        else:
            if actions.get("total_count", 0) > 100:
                waiting = "GitHub Actions evidence truncated"
            for action in actions.get("workflow_runs", []):
                if action.get("head_sha") != head:
                    continue
                ci.append({"kind": "actions", "id": action.get("id"), "head_sha": head,
                           "status": action.get("status"), "conclusion": action.get("conclusion")})
                if action.get("conclusion") == "action_required":
                    waiting = "CI awaiting maintainer authorization"
                elif action.get("status") != "completed":
                    waiting = waiting or "CI pending"
        if checks.get("total_count", 0) > 100 or statuses.get("total_count", 0) > 100:
            waiting = "CI evidence truncated"
        for check in checks.get("check_runs", []):
            if check.get("head_sha") != head:
                continue
            ci.append({"kind": "check", "id": check.get("id"), "head_sha": head,
                       "status": check.get("status"), "conclusion": check.get("conclusion")})
            if check.get("status") != "completed" or check.get("conclusion") in {
                "action_required",
                "stale",
            }:
                waiting = "CI pending or awaiting maintainer authorization"
                continue
            if check.get("conclusion") in {"failure", "timed_out"}:
                # Read GitHub Actions logs only for the exact current head, never external URLs.
                run_match = re.search(r"/actions/runs/(\d+)", check.get("details_url") or "")
                if not run_match:
                    waiting = "failed CI logs unavailable"
                    continue
                run = self.api(f"repos/{repo}/actions/runs/{run_match[1]}")
                if run["head_sha"] != head:
                    continue
                if run.get("conclusion") == "action_required":
                    waiting = "CI awaiting maintainer authorization"
                    continue
                if self.before_read:
                    self.before_read()
                log = run_command(
                    ["gh", "run", "view", run_match[1], "-R", repo, "--log-failed"],
                    timeout=self.timeout(60),
                )
                if log.code or not log.output.strip():
                    waiting = "failed CI logs unavailable"
                else:
                    events.append(
                        ReviewEvent(
                            id=f"ci:{check['id']}:{head}", kind="ci", body=log.output[-30_000:]
                        )
                    )
        for status in statuses.get("statuses", []):
            ci.append({"kind": "status", "id": status.get("id"), "head_sha": head,
                       "status": status["state"], "conclusion": None})
            if status["state"] in {"failure", "error"}:
                waiting = waiting or "external CI failure requires accessible logs"
            elif status["state"] == "pending":
                waiting = waiting or "external CI pending"
        return PRState.model_validate(
            dict(
                number=number,
                url=raw["html_url"],
                state=state,
                head_sha=head,
                base_branch=raw["base"]["ref"],
                body=raw.get("body") or "",
                events=events,
                feedback_history=history,
                waiting=waiting,
                stop=stop,
                ci=ci,
                created_at=raw.get("created_at") or "",
                closed_at=raw.get("closed_at") or "",
                merged_at=raw.get("merged_at") or "",
            )
        )

    def update_pr_body(
        self, repo: str, number: int, body: str, expected_head: str, expected_body: str
    ):
        """Edit only the description; refuse observed intervening human edits on retry."""
        endpoint = f"repos/{repo}/pulls/{number}"
        raw = self.api(endpoint)
        if raw["state"] != "open" or raw.get("merged_at"):
            raise PublicationConflict("PR closed before description update")
        if raw["head"]["sha"] != expected_head:
            raise PublicationConflict("PR Head changed before description update")
        current = raw.get("body") or ""
        if current == body:
            return  # A previous PATCH may have succeeded before its response was lost.
        if current != expected_body:
            raise PublicationConflict("PR description changed outside this agent")
        self.api(endpoint, method="PATCH", data={"body": body})

    def _check_reviewed_branch(self, repo, number, fork, branch, base, head, body):
        pr = self.api(f"repos/{repo}/pulls/{number}")
        if (pr["state"] != "open" or pr["base"]["ref"] != base or pr["head"]["ref"] != branch
                or (pr["head"].get("repo") or {}).get("full_name", "").lower() != fork.lower()
                or pr["head"]["sha"] != head or (pr.get("body") or "") != body):
            raise PublicationConflict("reviewed PR changed before branch update")

    def find_pr(self, repo: str, branch: str) -> dict | None:
        query = urlencode({"state": "all", "head": f"{self.login()}:{branch}", "per_page": 100})
        rows = self.api(f"repos/{repo}/pulls?{query}")
        if len(rows) > 1:
            raise ContributorError("multiple PRs found for deterministic branch")
        return rows[0] if rows else None

    def publish(
        self,
        repo: str,
        base_branch: str,
        base_sha: str,
        changes: dict[str, str | None],
        branch: str,
        title: str,
        body: str,
        previous_head: str | None = None,
        *,
        expected_pr: int | None = None,
        expected_body: str | None = None,
        expected_ref: str | None = None,
        record_commit: Callable[[str], None] | None = None,
    ) -> dict:
        owner = self.login()
        fork_name = ("oss-" + repo.replace("/", "-"))[:100]
        fork = f"{owner}/{fork_name}"
        try:
            metadata = self.api(f"repos/{fork}")
        except ContributorError as exc:
            if expected_pr is not None or not _is_not_found(exc):
                raise
            created = self.api(
                f"repos/{repo}/forks",
                method="POST",
                data={"name": fork_name, "default_branch_only": True},
            )
            # GitHub may return an existing personal fork under a different name.
            fork = created.get("full_name", fork)
            metadata = None
            for _ in range(10):
                time.sleep(2)
                try:
                    metadata = self.api(f"repos/{fork}")
                    break
                except ContributorError as error:
                    if not _is_not_found(error):
                        raise
            if metadata is None:
                raise ContributorError(
                    "fork is still provisioning; publication can be retried"
                ) from None
        if (
            metadata.get("parent", {}).get("full_name", "").lower() != repo.lower()
            or metadata["owner"]["login"].lower() != owner.lower()
        ):
            raise PublicationConflict("fork name belongs to a different repository")
        commit = self.api(f"repos/{repo}/git/commits/{base_sha}")
        tree_entries = []
        for path, content in changes.items():
            entry: dict[str, Any] = {"path": path, "mode": "100644", "type": "blob"}
            if content is None:
                entry["sha"] = None
            else:
                entry["sha"] = self.api(
                    f"repos/{fork}/git/blobs",
                    method="POST",
                    data={"content": content, "encoding": "utf-8"},
                )["sha"]
            tree_entries.append(entry)
        tree = self.api(
            f"repos/{fork}/git/trees",
            method="POST",
            data={"base_tree": commit["tree"]["sha"], "tree": tree_entries},
        )["sha"]
        try:
            ref = self.api(f"repos/{fork}/git/ref/heads/{branch}")
        except ContributorError as exc:
            if not _is_not_found(exc):
                raise
            ref = None
        if expected_pr is not None and (not ref or ref["object"]["sha"] != expected_ref
                                        or expected_body is None or record_commit is None):
            raise PublicationConflict("existing reviewed PR branch or publication binding missing")
        digest = hashlib.sha256(json.dumps(changes, sort_keys=True).encode()).hexdigest()
        marker = f"OSS-Contributor-Artifact: {digest}"
        current = None
        if ref:
            current = self.api(f"repos/{fork}/git/commits/{ref['object']['sha']}")
        if current and current["tree"]["sha"] == tree and marker in current["message"]:
            head_sha = current["sha"]  # recover push-before-PR and revision-before-save crashes
        else:
            if current and current["sha"] != previous_head:
                raise PublicationConflict("remote branch changed independently; refusing overwrite")
            parents = (
                [previous_head, base_sha]
                if previous_head and previous_head != base_sha
                else [base_sha]
            )
            head_sha = self.api(
                f"repos/{fork}/git/commits",
                method="POST",
                data={"message": f"{title}\n\n{marker}", "tree": tree, "parents": parents},
            )["sha"]
            if expected_pr is not None:
                self._check_reviewed_branch(repo, expected_pr, fork, branch, base_branch, expected_ref, expected_body)
            if record_commit:
                record_commit(head_sha)
            if ref:
                self.api(
                    f"repos/{fork}/git/refs/heads/{branch}",
                    method="PATCH",
                    data={"sha": head_sha, "force": False},
                )
            else:
                self.api(
                    f"repos/{fork}/git/refs",
                    method="POST",
                    data={"ref": f"refs/heads/{branch}", "sha": head_sha},
                )
        existing = self.find_pr(repo, branch)
        if expected_pr is not None and (not existing or existing["number"] != expected_pr):
            raise PublicationConflict("expected reviewed pull request no longer exists")
        if existing:
            if existing["base"]["ref"] != base_branch:
                raise PublicationConflict("existing PR target branch changed")
            if existing["state"] != "open":
                raise PublicationConflict("existing PR is closed; refusing a replacement")
            if expected_body is not None:
                self.update_pr_body(repo, existing["number"], body, head_sha, expected_body)
            else:
                self.api(
                    f"repos/{repo}/pulls/{existing['number']}", method="PATCH", data={"body": body}
                )
            return {"number": existing["number"], "url": existing["html_url"], "head_sha": head_sha}
        pr = self.api(
            f"repos/{repo}/pulls",
            method="POST",
            data={
                "title": title,
                "body": body,
                "head": f"{owner}:{branch}",
                "base": base_branch,
                "draft": False,
                "maintainer_can_modify": True,
            },
        )
        return {"number": pr["number"], "url": pr["html_url"], "head_sha": head_sha}
