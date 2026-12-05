from __future__ import annotations

import fcntl
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .config import AdmittedRepository, Config
from .models import Issue
from .process import ContributorError


def _decode_task(row: sqlite3.Row) -> dict:
    task = dict(row)
    task["data"] = json.loads(task["data"])
    return task


class Store:
    def __init__(self, config: Config):
        self.config = config
        self.home = config.state_dir.expanduser().resolve()
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.home / "state.sqlite3", timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS candidates(repo TEXT PRIMARY KEY, data TEXT, discovered REAL);
          CREATE TABLE IF NOT EXISTS tasks(
            id INTEGER PRIMARY KEY, repo TEXT NOT NULL, issue INTEGER NOT NULL,
            status TEXT NOT NULL, data TEXT NOT NULL, updated REAL NOT NULL,
            UNIQUE(repo,issue));
          CREATE TABLE IF NOT EXISTS usage(
            day TEXT PRIMARY KEY, attempts INTEGER NOT NULL DEFAULT 0,
            publications INTEGER NOT NULL DEFAULT 0, model_seconds REAL NOT NULL DEFAULT 0);
          CREATE TABLE IF NOT EXISTS extra_requests(
            id TEXT PRIMARY KEY, target INTEGER NOT NULL CHECK(target > 0),
            attempts INTEGER NOT NULL DEFAULT 0, model_seconds REAL NOT NULL DEFAULT 0);
          CREATE TABLE IF NOT EXISTS extra_publications(
            task INTEGER PRIMARY KEY, request_id TEXT NOT NULL REFERENCES extra_requests(id));
          CREATE INDEX IF NOT EXISTS extra_publications_request ON extra_publications(request_id);
          CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY, task INTEGER, name TEXT, data TEXT, created REAL);
          CREATE TABLE IF NOT EXISTS processed(task INTEGER, event TEXT, PRIMARY KEY(task,event));
          CREATE TABLE IF NOT EXISTS desktop_jobs(
            ticket TEXT PRIMARY KEY, task INTEGER NOT NULL, state TEXT NOT NULL,
            data TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS notifications(
            id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL,
            data TEXT NOT NULL, acknowledged INTEGER NOT NULL DEFAULT 0);
          CREATE TABLE IF NOT EXISTS github_inbox(
            fingerprint TEXT PRIMARY KEY, task INTEGER NOT NULL,
            thread TEXT NOT NULL, updated TEXT NOT NULL,
            decision TEXT NOT NULL DEFAULT 'pending', created REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS notification_alerts(
            notification INTEGER PRIMARY KEY, delivered REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS feedback_memory(
            task INTEGER NOT NULL, event TEXT NOT NULL, data TEXT NOT NULL,
            first_seen REAL NOT NULL, last_seen REAL NOT NULL,
            PRIMARY KEY(task,event));
          CREATE TABLE IF NOT EXISTS pr_outcomes(
            task INTEGER PRIMARY KEY, data TEXT NOT NULL, observed REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS model_calls(
            id TEXT PRIMARY KEY, task INTEGER NOT NULL, day TEXT NOT NULL,
            status TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL, finished REAL);
          CREATE TABLE IF NOT EXISTS model_usage_events(
            call_id TEXT NOT NULL, event_id TEXT NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(call_id,event_id));
          CREATE TABLE IF NOT EXISTS memory_tombstones(
            task INTEGER NOT NULL, record_id TEXT NOT NULL, source_id TEXT NOT NULL,
            source_version REAL NOT NULL, revision INTEGER NOT NULL,
            deleted REAL NOT NULL, PRIMARY KEY(task,record_id));
          CREATE TABLE IF NOT EXISTS memory_audit(
            id INTEGER PRIMARY KEY, task INTEGER NOT NULL, record_id TEXT NOT NULL,
            action TEXT NOT NULL, created REAL NOT NULL);
          CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
          CREATE INDEX IF NOT EXISTS idx_events_task ON events(task);
          CREATE INDEX IF NOT EXISTS idx_desktop_jobs_state ON desktop_jobs(state);
          CREATE INDEX IF NOT EXISTS idx_notifications_ack ON notifications(acknowledged);
          CREATE INDEX IF NOT EXISTS idx_github_inbox_pending ON github_inbox(decision, task);
          CREATE INDEX IF NOT EXISTS idx_model_calls_task ON model_calls(task);
          CREATE INDEX IF NOT EXISTS idx_memory_audit_task ON memory_audit(task);
        """)
        self.load_admissions()
        # Pin legacy expiry once, only inside the current visible scope. Conditional
        # updates avoid replacing a concurrently refreshed record with our snapshot.
        legacy_rows = self.db.execute(
            "SELECT task,event,data,first_seen FROM feedback_memory "
            "WHERE data NOT LIKE '%\"expires_at\"%'"
        ).fetchall()
        if legacy_rows:
            visible = self.visible_task_ids()
            with self.db:
                for row in legacy_rows:
                    if row["task"] not in visible:
                        continue
                    data = json.loads(row["data"])
                    if "expires_at" not in data:
                        data["expires_at"] = row["first_seen"] + config.memory.ttl_days * 86400
                        self.db.execute(
                            "UPDATE feedback_memory SET data=? WHERE task=? AND event=? AND data=?",
                            (json.dumps(data), row["task"], row["event"], row["data"]),
                        )

    def load_admissions(self):
        self.config._admitted.clear()
        if self.config.discovery.auto_admit:
            for row in self.db.execute("SELECT value FROM meta WHERE key GLOB 'admission:*'"):
                profile = AdmittedRepository.model_validate_json(row[0])
                self.config._admitted[profile.name.lower()] = profile

    def admit(self, profile: AdmittedRepository, issue: Issue, evidence: dict, sha: str):
        name = profile.name.lower()
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)",
                            ("admission:" + name, profile.model_dump_json()))
            self.db.execute(
                "INSERT OR IGNORE INTO tasks(repo,issue,status,data,updated) VALUES(?,?,?,?,?)",
                (name, issue.number, "queued", json.dumps({"issue": issue.model_dump(),
                 "discovery": evidence, "admission_base_sha": sha}), time.time()),
            )
        self.config._admitted[name] = profile

    def revoke_admission(self, profile: AdmittedRepository):
        name = profile.name.lower()
        with self.db:
            self.db.execute("DELETE FROM meta WHERE key=? AND value=?",
                            ("admission:" + name, profile.model_dump_json()))
        self.config._admitted.pop(name, None)

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *_args):
        self.close()

    def close(self):
        self.db.close()

    def day(self) -> str:
        return datetime.now(ZoneInfo(self.config.timezone)).date().isoformat()

    def visible_task_ids(self) -> set[int]:
        """Local scope filtering for evidence reports, never publication authorization."""
        scope = json.loads(self.meta("desktop_scope", '{"mode":"autopilot"}'))
        visible = set()
        for task in self.tasks():
            if self.config.repository(task["repo"]) is None:
                continue
            identity = {"task": task["id"], "repo": task["repo"], "issue": task["issue"],
                        "pr": (task["data"].get("pr") or {}).get("number")}
            if scope["mode"] != "monitor" or identity in scope["targets"]:
                visible.add(task["id"])
        return visible

    @contextmanager
    def lock(self, *, wait_seconds: float = 0):
        with (self.home / "worker.lock").open("a+") as stream:
            deadline = time.monotonic() + wait_seconds
            while True:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ContributorError("another worker is running") from None
                    time.sleep(min(0.1, remaining))
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def meta(self, key: str, default: str = "") -> str:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, value))

    def event(self, task: int | None, name: str, data: Any):
        now = time.time()
        encoded = json.dumps(data, ensure_ascii=False, default=str)
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO events(task,name,data,created) VALUES(?,?,?,?)",
                (task, name, encoded, now),
            )
        # SQLite is authoritative. JSONL is an inspectable mirror, not a recovery journal.
        try:
            with (self.home / "events.jsonl").open("a") as stream:
                stream.write(
                    json.dumps(
                        {
                            "id": cursor.lastrowid,
                            "task": task,
                            "name": name,
                            "data": data,
                            "created": now,
                        },
                        ensure_ascii=False,
                        default=str,
                    )
                    + "\n"
                )
        except OSError:
            # A mirror failure must not turn an already committed publication into a failed task.
            pass

    def candidate(self, repo: str, data: dict):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO candidates VALUES(?,?,?)",
                (repo, json.dumps(data), time.time()),
            )

    def create_task(self, issue: Issue) -> int | None:
        with self.db:
            cursor = self.db.execute(
                "INSERT OR IGNORE INTO tasks(repo,issue,status,data,updated) VALUES(?,?,?,?,?)",
                (
                    issue.repo.lower(),
                    issue.number,
                    "queued",
                    json.dumps({"issue": issue.model_dump()}),
                    time.time(),
                ),
            )
            return cursor.lastrowid if cursor.rowcount else None

    def discovery_evidence(self, task_id: int, evidence: dict):
        """Refresh only cheap search evidence on queued tasks, preserving repair/publication state."""
        task = self.get(task_id)
        if task["status"] == "queued" and task["data"].get("discovery") != evidence:
            self.update(task_id, discovery=evidence)

    def get(self, task_id: int) -> dict:
        row = self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise ContributorError(f"unknown task {task_id}")
        return _decode_task(row)

    def tasks(self, statuses: tuple[str, ...] | None = None) -> list[dict]:
        query = "SELECT * FROM tasks"
        if statuses:
            query += " WHERE status IN (" + ",".join("?" for _ in statuses) + ")"
        rows = self.db.execute(query + " ORDER BY id", statuses or ())
        return [_decode_task(row) for row in rows]

    def update(self, task_id: int, status: str | None = None, **data):
        with self.db:
            task = self.get(task_id)
            task["data"].update(data)
            next_updated = max(time.time(), task["updated"] + 1e-6)
            self.db.execute(
                "UPDATE tasks SET status=?,data=?,updated=? WHERE id=?",
                (status or task["status"], json.dumps(task["data"]), next_updated, task_id),
            )
        self.event(task_id, status or task["status"], data)

    def usage(self, day: str | None = None) -> dict:
        day = day if day is not None else self.day()
        row = self.db.execute("SELECT * FROM usage WHERE day=?", (day,)).fetchone()
        return (
            dict(row)
            if row
            else {"day": day, "attempts": 0, "publications": 0, "model_seconds": 0}
        )

    def extra_request(self, request_id: str, target: int | None = None) -> dict:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}", request_id):
            raise ContributorError("invalid extra request ID")
        if target is not None:
            if target < 1:
                raise ContributorError("an extra request requires a positive PR count")
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO extra_requests(id,target) VALUES(?,?)",
                                (request_id, target))
        row = self.db.execute("SELECT * FROM extra_requests WHERE id=?", (request_id,)).fetchone()
        if row is None:
            raise ContributorError("unknown extra request ID")
        if target is not None and row["target"] != target:
            raise ContributorError("this extra request already has a different PR count")
        slots, published = self.db.execute(
            """SELECT COUNT(*), COUNT(json_extract(t.data,'$.pr.url'))
               FROM extra_publications p JOIN tasks t ON t.id=p.task WHERE p.request_id=?""",
            (request_id,),
        ).fetchone()
        return {**dict(row), "reserved": slots, "published": published, "available": row["target"] - slots}

    def reserve_extra_publication(self, request_id: str, task_id: int) -> bool:
        """One lifetime slot per issue, including unknown remote outcomes after a crash."""
        with self.db:
            self.db.execute(
                """INSERT OR IGNORE INTO extra_publications(task,request_id)
                   SELECT t.id,r.id FROM tasks t JOIN extra_requests r
                     ON r.id=json_extract(t.data,'$.extra_request')
                   WHERE t.id=? AND r.id=? AND
                     (SELECT COUNT(*) FROM extra_publications WHERE request_id=r.id)<r.target""",
                (task_id, request_id),
            )
            return self.db.execute("SELECT 1 FROM extra_publications WHERE task=? AND request_id=?",
                                   (task_id, request_id)).fetchone() is not None

    def has_extra_reservation(self, task_id: int) -> bool:
        return self.db.execute("SELECT 1 FROM extra_publications WHERE task=?", (task_id,)).fetchone() is not None

    def transition(self, task_id: int, allowed: tuple[str, ...], status: str, **data) -> bool:
        """An observed terminal state or concurrent update must not be overwritten."""
        task = self.get(task_id)
        task["data"].update(data)
        next_updated = max(time.time(), task["updated"] + 1e-6)
        with self.db:
            cursor = self.db.execute(
                "UPDATE tasks SET status=?,data=?,updated=? WHERE id=? AND updated=? "
                "AND status IN (" + ",".join("?" for _ in allowed) + ")",
                (status, json.dumps(task["data"]), next_updated, task_id, task["updated"], *allowed),
            )
        if cursor.rowcount:
            self.event(task_id, status, data)
        return bool(cursor.rowcount)

    def pause(self, reason: str):
        """Persist cancellation with pause, so an immediate resume cannot revive a chat."""
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES('paused',?)", (reason,))
            for job in self.desktop_jobs():
                if job["data"].get("thread_stopped") or job["state"] == "cancelling":
                    continue
                job["data"]["stop_reason"] = reason
                self.db.execute(
                    "UPDATE desktop_jobs SET state='cancelling',data=? WHERE ticket=?",
                    (json.dumps(job["data"]), job["ticket"]),
                )

    def reserve(self, kind: str, amount: float = 1, *, day: str | None = None) -> bool:
        caps = {
            "attempts": self.config.limits.attempt_limit,
            "publications": self.config.limits.prs_per_day,
            "model_seconds": self.config.limits.model_time_limit,
        }
        if kind not in caps:
            raise ValueError(kind)
        day = day if day is not None else self.day()
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO usage(day) VALUES(?)", (day,))
            cur = self.db.execute(
                f"UPDATE usage SET {kind}={kind}+? WHERE day=? AND {kind}+?<=?",
                (amount, day, amount, caps[kind]),
            )
            return bool(cur.rowcount)

    def refund_model(self, day: str, seconds: float):
        with self.db:
            self.db.execute(
                "UPDATE usage SET model_seconds=MAX(0,model_seconds-?) WHERE day=?", (seconds, day)
            )

    def seen(self, task: int, event: str) -> bool:
        return (
            self.db.execute(
                "SELECT 1 FROM processed WHERE task=? AND event=?", (task, event)
            ).fetchone()
            is not None
        )

    def mark_seen(self, task: int, events: list[str]):
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO processed VALUES(?,?)", [(task, event) for event in events]
            )

    def desktop_jobs(self, active_only: bool = True) -> list[dict]:
        jobs = [
            {**dict(row), "data": json.loads(row["data"])}
            for row in self.db.execute("SELECT * FROM desktop_jobs ORDER BY created").fetchall()
        ]
        if not active_only:
            return jobs
        active = [
            job
            for job in jobs
            if job["state"] in {"dispatching", "attached", "validating", "cancelling"}
        ]
        if active:
            return active
        # 0.2 failed leases did not persist native termination. Reconcile one at a time.
        return [
            job
            for job in jobs
            if job["state"] == "failed" and not job["data"].get("thread_stopped")
        ][:1]

    def desktop_job(self, ticket: str) -> dict:
        row = self.db.execute("SELECT * FROM desktop_jobs WHERE ticket=?", (ticket,)).fetchone()
        if row is None:
            raise ContributorError("unknown desktop job ticket")
        return {**dict(row), "data": json.loads(row["data"])}

    def save_desktop_job(self, job: dict):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO desktop_jobs VALUES(?,?,?,?,?,?)",
                (
                    job["ticket"],
                    job["task"],
                    job["state"],
                    json.dumps(job["data"]),
                    job["created"],
                    job["expires"],
                ),
            )

    def notify(self, fingerprint: str, **data):
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO notifications(fingerprint,data) VALUES(?,?)",
                (fingerprint, json.dumps(data)),
            )

    def notifications(self, include_acknowledged: bool = False) -> list[dict]:
        query = "SELECT id,data FROM notifications"
        if not include_acknowledged:
            query += " WHERE acknowledged=0"
        return [
            {"id": row["id"], **json.loads(row["data"])}
            for row in self.db.execute(query + " ORDER BY id").fetchall()
        ]

    def acknowledge(self, ids: list[int]):
        with self.db:
            self.db.executemany(
                "UPDATE notifications SET acknowledged=1 WHERE id=?", [(i,) for i in ids]
            )
