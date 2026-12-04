"""Install the built wheel outside the checkout and verify CLI/runtime packaging."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    wheels = list((root / "dist").glob(f"autonomous_oss_contributor-{version}-*.whl"))
    if len(wheels) != 1:
        raise SystemExit("Build exactly one current Alpha wheel with uv build first")
    wheel = wheels[0]
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        for resource in ("Dockerfile", "bridge.py", "proxy.py", "native_checker.py"):
            assert f"oss_contributor/runtime/{resource}" in names, resource
        assert "oss_contributor/skills/oss-contributor/SKILL.md" in names
        assert "oss_contributor/resources/controller-eval-v1.json" in names
        for asset in ("index.html", "style.css", "app.js", "favicon.svg"):
            assert f"oss_contributor/web/{asset}" in names
        assert any(name.endswith("/licenses/LICENSE") for name in names)
        assert not any("auth.json" in name or ".sqlite" in name for name in names)

    with tempfile.TemporaryDirectory(prefix="oss-wheel-smoke-") as temporary:
        work = Path(temporary)
        env = work / "venv"
        subprocess.run(
            ["uv", "venv", "--python", sys.executable, str(env)], cwd=work, check=True
        )
        python = env / "bin/python"
        cli = env / "bin/oss-contributor"
        subprocess.run(
            ["uv", "pip", "install", "--python", str(python), str(wheel)],
            cwd=work,
            check=True,
        )
        subprocess.run(
            [str(python), "-I", "-c",
             "from oss_contributor.sandbox import RUNTIME; "
             "assert all((RUNTIME / f).is_file() for f in ('Dockerfile','bridge.py','proxy.py','native_checker.py'))"],
            cwd=work,
            check=True,
        )
        subprocess.run([str(python), "-I", "-c",
                        "from oss_contributor.evaluation import load_corpus; "
                        "from oss_contributor.rehearsal import SCENARIOS; "
                        "assert len(load_corpus()['cases']) == 14; assert len(SCENARIOS) == 10"],
                       cwd=work, check=True)
        subprocess.run([str(python), "-I", "-c",
                        "from pathlib import Path; from oss_contributor.ui import ASSETS, LocalUI; "
                        "assert (ASSETS / 'app.js').is_file(); "
                        "assert LocalUI(Path('never-created.toml'), demo=True).state()['demo']"],
                       cwd=work, check=True)
        subprocess.run([str(cli), "ui", "--help"], cwd=work, check=True, stdout=subprocess.DEVNULL)
        subprocess.run([str(cli), "rehearse", "--help"], cwd=work, check=True, stdout=subprocess.DEVNULL)
        subprocess.run([str(cli), "--help"], cwd=work, check=True, stdout=subprocess.DEVNULL)
        config = work / "config.toml"
        subprocess.run(
            [str(cli), "init", "--config", str(config)],
            cwd=work,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        assert config.read_bytes() == (root / "config.example.toml").read_bytes(), (
            "Installed CLI must generate the public example exactly"
        )
        subprocess.run(
            [
                str(python), "-I", "-c",
                "from pathlib import Path; from oss_contributor.config import Config, load_config; "
                "assert load_config(Path('config.toml')) == Config(), 'Example differs from defaults'",
            ],
            cwd=work,
            check=True,
        )
        # Redirect every state write away from the user's actual state directory.
        config.write_text(
            f"state_dir = {json.dumps(str(work / 'state'))}\n" + config.read_text()
        )
        result = subprocess.run(
            [str(cli), "status", "--config", str(config)],
            cwd=work,
            text=True,
            capture_output=True,
            check=True,
        )
        assert json.loads(result.stdout)["tasks"] == []
        subprocess.run(
            [str(cli), "desktop", "install-skill", "--config", str(config), "--directory", str(work / "skills")],
            cwd=work, check=True, stdout=subprocess.DEVNULL,
        )
        assert (work / "skills/oss-contributor/SKILL.md").is_file()
        original_config = json.loads((work / "skills/oss-contributor/installation.json").read_text())["config"]
        subprocess.run(
            [str(cli), "desktop", "install-skill", "--upgrade", "--directory", str(work / "skills")],
            cwd=work, check=True, stdout=subprocess.DEVNULL,
        )
        installed = json.loads((work / "skills/oss-contributor/installation.json").read_text())
        assert installed["config"] == original_config
        assert Path(installed["config"]).resolve() == config.resolve()
        health = subprocess.run([str(cli), "desktop", "status", "-c", str(config)],
                                cwd=work, check=True, text=True, capture_output=True)
        assert json.loads(health.stdout)["reason"] == "empty allowlist"
        dashboard = subprocess.run([str(cli), "dashboard", "-c", str(config)],
                                   cwd=work, check=True, text=True, capture_output=True)
        dashboard_path = Path(json.loads(dashboard.stdout)["dashboard"])
        assert "Content-Security-Policy" in dashboard_path.read_text()
        assert dashboard_path.stat().st_mode & 0o777 == 0o600
        learning = subprocess.run([str(cli), "learning", "report", "-c", str(config)],
                                  cwd=work, check=True, text=True, capture_output=True)
        assert json.loads(learning.stdout)["outcome_counts"] == {}
    print("Fresh wheel install, CLI, empty state, license and runtime resources: passed")


if __name__ == "__main__":
    main()
