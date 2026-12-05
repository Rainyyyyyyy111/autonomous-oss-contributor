"""Optional loopback UI. Reads never initialize/migrate the live controller store."""
from __future__ import annotations

import hashlib
import json
import secrets
import shlex
import sqlite3
import time
import tomllib
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from .accounting import Accounting
from .config import TEMPLATE, Config, Repository, create_config_file
from .desktop import heartbeat_prompt
from .errors import ContributorError
from .learning import LearningMemory
from .store import Store

ASSETS = Path(__file__).parent / "web"


class ReadOnlyStore(Store):
    def __init__(self, config: Config):
        self.config = config
        self.home = config.state_dir.expanduser().resolve()
        path = self.home / "state.sqlite3"
        self.db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA query_only=ON")
        self.db.execute("BEGIN")
        self.load_admissions()


def task_view(task: dict) -> dict:
    data = task["data"]
    report = data.get("report") or {}
    repair = data.get("repair") or {}
    return {"id": task["id"], "repo": task["repo"], "issue": task["issue"],
            "title": (data.get("issue") or data.get("discovery") or {}).get("title", "待查看的问题"),
            "status": task["status"], "updated": task["updated"],
            "reason": data.get("waiting") or data.get("reason", ""),
            "summary": repair.get("summary", ""), "root_cause": repair.get("root_cause", ""),
            "verified": report.get("passed", False), "failure": report.get("failure", ""),
            "commands": [{"argv": c.get("argv", []), "code": c.get("code")} for c in report.get("commands", [])],
            "pr_number": (data.get("pr") or {}).get("number"),
            "files": sorted((data.get("changes") or {}).keys())}


def render_setup_config(cfg: Config, limits: dict[str, int]) -> str:
    def literal(value):
        # JSON strings, arrays and booleans work in TOML when DEL is also escaped.
        return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")

    lines = [f"state_dir = {literal(str(cfg.state_dir))}"]
    in_limits = False
    for line in TEMPLATE.splitlines():
        entry, mark, comment = line.partition("#")
        header = entry.strip()
        if header.startswith("["):
            in_limits = header[1:-1].strip() == "limits"
        elif in_limits:
            name, equals, value = entry.partition("=")
            key = name.strip()
            if equals and key in limits:
                entry = name + equals + value.replace(value.strip(), str(limits[key]), 1)
        lines.append(entry + mark + comment)
    for repo in cfg.repositories:
        lines.extend(("", "[[repositories]]"))
        lines.extend(f"{key} = {literal(value)}" for key, value in repo.model_dump().items())
    content = "\n".join(lines) + "\n"
    if Config.model_validate(tomllib.loads(content)) != cfg:
        raise ContributorError("配置模板生成的设置与接入信息不一致")
    return content


class LocalUI:
    def __init__(self, config_path: Path, *, demo: bool = False):
        self.path = config_path.expanduser().absolute()
        self.demo = demo
        self.demo_paused = False
        self.token = secrets.token_urlsafe(32)

    def state(self) -> dict:
        if self.demo:
            return self.demo_state()
        raw = self.path.read_bytes() if self.path.is_file() else None
        cfg = Config.model_validate(tomllib.loads(raw.decode())) if raw is not None else Config(state_dir=self.path.parent / "state")
        now = datetime.now(ZoneInfo(cfg.timezone))
        result: dict[str, Any] = {
            "demo": False, "configured": raw is not None, "config_path": str(self.path),
            "revision": hashlib.sha256(raw).hexdigest() if raw is not None else "missing",
            "generated_at": now.isoformat(), "paused": False, "pause_reason": "", "tasks": [],
            "jobs": [], "feedback": [], "notices": [], "scope": {"mode": "autopilot", "targets": []},
            "usage": {"attempts": 0, "publications": 0, "model_seconds": 0},
            "limits": cfg.limits.model_dump(), "repositories": [r.name for r in cfg.repositories],
            "reset_at": (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).isoformat(),
            "accounting": None, "state_exists": False,
        }
        if (cfg.state_dir.expanduser() / "state.sqlite3").is_file():
            store = ReadOnlyStore(cfg)
            try:
                visible = store.visible_task_ids()
                result.update(repositories=[r.name for r in cfg.active_repositories()],
                              state_exists=True, paused=bool(store.meta("paused")),
                              pause_reason=store.meta("paused") or "", usage=store.usage(),
                              scope=json.loads(store.meta("desktop_scope", '{"mode":"autopilot","targets":[]}')),
                              tasks=[task_view(t) for t in store.tasks() if t["id"] in visible],
                              jobs=[{"task": j["task"], "state": j["state"], "expires": j["expires"]}
                                    for j in store.desktop_jobs() if j["task"] in visible],
                              notices=[{"id": n["id"], "reason": n.get("reason", n.get("kind", "需要关注"))}
                                       for n in store.notifications() if n.get("task") is None or n["task"] in visible],
                              feedback=[{"task": r["task"], "repo": r["repo"], "status": r["status"],
                                         "categories": r["categories"], "addressed": r["addressed"],
                                         "expires_at": r["expires_at"], "analysis": r["analysis"]}
                                        for r in LearningMemory(store).records()],
                              accounting={k: v for k, v in Accounting(store).report(visible).items() if k != "calls"})
            finally:
                store.close()
        result["tasks"].sort(key=lambda t: t["updated"], reverse=True)
        result["setup_prompt"] = heartbeat_prompt(self.path, result["scope"])
        return result

    def control(self, payload: dict) -> dict:
        if set(payload) != {"action", "revision"} or payload["action"] not in {"pause", "resume"}:
            raise ValueError("请选择暂停或恢复操作")
        if self.demo:
            self.demo_paused = payload["action"] == "pause"
            return {"message": "演示状态已更新，未操作真实助手"}
        raw = self.path.read_bytes() if self.path.is_file() else b""
        if not raw or payload["revision"] != hashlib.sha256(raw).hexdigest():
            raise ContributorError("配置已变化或尚未创建，请刷新后重试")
        cfg = Config.model_validate(tomllib.loads(raw.decode()))
        if not (cfg.state_dir.expanduser() / "state.sqlite3").is_file():
            raise ContributorError("协调器尚未建立状态库，请先完成 Codex 接入")
        guard = ReadOnlyStore(cfg)
        try:
            # Acquire the existing controller lock before any schema initialization
            # or legacy metadata pinning in the writable Store constructor.
            with guard.lock():
                store = Store(cfg)
                try:
                    if payload["action"] == "pause":
                        store.pause("paused by user via local UI")
                    else:
                        store.set_meta("paused", "")
                finally:
                    store.close()
        finally:
            guard.close()
        return {"message": "已请求暂停；活动聊天仍需协调器确认停止" if payload["action"] == "pause"
                else "已恢复调度许可；原有取消、额度与任务终态保持不变"}

    def create_config(self, payload: dict) -> dict:
        if self.demo:
            raise ContributorError("演示模式不保存真实配置，请退出后打开自己的工作空间")
        exists_message = "配置已存在；为保留高级设置，界面不会覆盖它"
        if self.path.exists() or self.path.is_symlink():
            raise ContributorError(exists_message)
        if set(payload) != {"repository", "install", "tests", "reviewed", "attempts", "publications", "minutes"}:
            raise ValueError("接入信息不完整")
        if payload["reviewed"] is not True:
            raise ValueError("请先确认已阅读该仓库的贡献规则并授权自动贡献")
        def commands(value):
            if not isinstance(value, str) or len(value) > 4000:
                raise ValueError("命令格式无效")
            return [shlex.split(line) for line in value.splitlines() if line.strip()]
        repo = Repository(name=payload["repository"].strip(), install=commands(payload["install"]),
                          tests=commands(payload["tests"]), contribution_policy_reviewed=True)
        if any(type(payload[field]) is not int for field in ("attempts", "publications", "minutes")):
            raise ValueError("每日额度必须为整数")
        limits = {"attempts_per_day": payload["attempts"], "prs_per_day": payload["publications"],
                  "model_seconds_per_day": payload["minutes"] * 60}
        cfg = Config.model_validate({"state_dir": self.path.parent / "state", "repositories": [repo], "limits": limits})
        content = render_setup_config(cfg, limits)
        try:
            create_config_file(self.path, content)
        except FileExistsError:
            raise ContributorError(exists_message) from None
        return {"message": "配置已创建。下一步把接入说明发送给 Codex。尚未启动自动贡献。"}

    def demo_state(self) -> dict:
        now = time.time()
        tasks = []
        for ident, title, status, verified in ((12, "修复空输入的处理", "desktop_running", False),
                                                (8, "修正数值计算", "open", True),
                                                (5, "改进文本解析", "merged", True)):
            tasks.append({"id": ident, "repo": "owner/demo", "issue": ident, "title": title,
                          "status": status, "updated": now-ident, "verified": verified,
                          "reason": "示例任务，仅用于熟悉界面", "summary": "在空输入时返回明确结果，保持正常输入行为。",
                          "root_cause": "边界条件遗漏（合成演示）", "failure": "", "files": ["example.py"],
                          "commands": [{"argv": ["python", "-m", "pytest", "-q"], "code": 0}] if verified else [],
                          "pr_number": ident if verified else None})
        return {"demo": True, "configured": True, "config_path": "演示工作空间 · 不读取个人配置", "revision": "demo",
                "generated_at": datetime.now().astimezone().isoformat(), "paused": self.demo_paused,
                "pause_reason": "演示暂停" if self.demo_paused else "", "tasks": tasks,
                "jobs": [{"task": 12, "state": "attached", "expires": now+900}],
                "feedback": [{"task": 8, "repo": "owner/demo", "status": "active", "categories": ["description_quality"],
                              "addressed": False, "expires_at": now+86400*30,
                              "analysis": [{"hypothesis": "说明应突出问题与验证结果（演示）"}]}],
                "notices": [{"id": 1, "reason": "运行环境待准备"}], "scope": {"mode": "autopilot", "targets": []},
                "usage": {"attempts": 2, "publications": 0, "model_seconds": 5400},
                "limits": Config().limits.model_dump(), "repositories": ["owner/demo"],
                "reset_at": "每天 00:00（演示）", "accounting": None, "state_exists": True,
                "setup_prompt": "这是演示数据。退出演示后，界面会生成绑定你自己配置和范围的 Codex 接入说明。"}


class UIServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, app: LocalUI, port: int = 8765):
        self.app = app
        super().__init__(("127.0.0.1", port), UIHandler)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}/#token={self.app.token}"


class UIHandler(BaseHTTPRequestHandler):
    server: UIServer

    def log_message(self, *_args):
        pass  # Do not log request URLs, local configuration paths or capabilities.

    def send(self, status: int, content: bytes, mime="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(content)

    def dispatch(self):
        authority = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != authority or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.send(403, b'{"error":"Local access only"}')
            return
        if self.command == "GET" and self.path in {"/", "/app.js", "/style.css", "/favicon.svg"}:
            filename, mime = {"/": ("index.html", "text/html; charset=utf-8"),
                              "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                              "/style.css": ("style.css", "text/css; charset=utf-8"),
                              "/favicon.svg": ("favicon.svg", "image/svg+xml")}[self.path]
            self.send(200, (ASSETS / filename).read_bytes(), mime)
            return
        token = self.headers.get("X-UI-Token", "")
        if not secrets.compare_digest(token.encode(), self.server.app.token.encode()):
            self.send(403, json.dumps({"error": "请用启动时显示的完整链接打开界面"}).encode())
            return
        try:
            if self.command == "GET" and self.path == "/api/state":
                value = self.server.app.state()
            elif self.command == "POST" and self.path in {"/api/control", "/api/config/create"}:
                if self.headers.get("Origin") != f"http://{authority}":
                    self.send(403, b'{"error":"Invalid origin"}')
                    return
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16000 or self.headers.get("Content-Type") != "application/json":
                    raise ValueError("请求格式或大小无效")
                self.connection.settimeout(3)
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload, dict):
                    raise ValueError("请求必须为对象")
                value = (self.server.app.control(payload) if self.path == "/api/control"
                         else self.server.app.create_config(payload))
            else:
                self.send(404, b'{"error":"Not found"}')
                return
            self.send(200, json.dumps(value, ensure_ascii=False).encode())
        except ValidationError:
            self.send(400, json.dumps({"error": "设置校验未通过，请检查仓库名称、命令和每日额度。已有配置的错误请通过本地 CLI 检查。"}, ensure_ascii=False).encode())
        except (ValueError, TypeError, AttributeError) as exc:
            self.send(400, json.dumps({"error": str(exc)[:1200]}, ensure_ascii=False).encode())
        except (OSError, sqlite3.Error, ContributorError):
            self.send(409, json.dumps({"error": "操作未完成：配置或状态可能已变化、版本不兼容或控制器正忙。请刷新；已有 CLI 可继续使用。"}, ensure_ascii=False).encode())

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()
