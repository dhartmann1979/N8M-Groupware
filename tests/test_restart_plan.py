"""N8 Admin-Kit: after an update only the services whose files changed restart (restart-plan shows the decision)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not shutil.which("git") or not shutil.which("bash"), reason="needs git and bash")

CONF = """N8_ID=tst; N8_NAME=Test; N8_MAIN_UNIT=tweb.service; APP={app}; SVC_USER=root
N8_RESTART_UNITS=(tcore.service tweb.service tother.service tall.service)
N8_RESTART_PATHS=("tcore.service|core/" "tweb.service|web/ core/ VERSION" "tother.service|-")
n8_layout() {{ STATE_DIR={tmp}/state; N8_DATA_DIRS=({tmp}/state); N8_RESTART_WATCH=("tother.service|{tmp}/other.ini"); }}
n8_version() {{ cat "$APP/VERSION"; }}
"""


def git(cwd, *a):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    app = tmp_path / "app"
    (app / "scripts").mkdir(parents=True)
    for d in ("core", "web", "docs"):
        (app / d).mkdir()
    (app / "core" / "a.py").write_text("a")
    (app / "web" / "w.py").write_text("w")
    (app / "docs" / "x.md").write_text("d")
    (app / "VERSION").write_text("1")
    shutil.copy(ROOT / "scripts" / "n8-admin.sh", app / "scripts" / "n8-admin.sh")
    (app / "scripts" / "n8-admin.conf").write_text(CONF.format(app=app, tmp=tmp_path))
    git(app, "init", "-q", "-b", "main")
    git(app, "add", "-A")
    git(app, "commit", "-qm", "one")
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "systemctl").write_text(f'#!/bin/bash\n[[ "$1" == is-active && -f {tmp_path}/down-$3 ]] && exit 3\nexit 0\n')
    (stub / "systemctl").chmod(0o755)

    def commit(path, text):
        p = app / path
        p.write_text(p.read_text() + text)
        git(app, "add", "-A")
        git(app, "commit", "-qm", path)
        return git(app, "rev-parse", "HEAD")

    def plan(old, new):
        env = {**os.environ, "PATH": f"{stub}:{os.environ['PATH']}"}
        r = subprocess.run(["bash", str(app / "scripts" / "n8-admin.sh"), "restart-plan", old, new], env=env,
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return {line.split()[1]: line.strip()[0] for line in r.stdout.splitlines() if line.startswith("  ")}
    return SimpleNamespace(dir=app, commit=commit, plan=plan, tmp=tmp_path)


def test_only_changed_services_restart(repo):
    c0 = git(repo.dir, "rev-parse", "HEAD")
    c1 = repo.commit("docs/x.md", "more docs")
    assert repo.plan(c0, c1) == {"tcore.service": "✔", "tweb.service": "✔", "tother.service": "✔", "tall.service": "✔"}
    c2 = repo.commit("web/w.py", "w2")
    assert repo.plan(c1, c2) == {"tcore.service": "✔", "tweb.service": "↻", "tother.service": "✔", "tall.service": "↻"}
    c3 = repo.commit("core/a.py", "a2")
    assert repo.plan(c2, c3) == {"tcore.service": "↻", "tweb.service": "↻", "tother.service": "✔", "tall.service": "↻"}
    c4 = repo.commit("VERSION", "2")
    assert repo.plan(c3, c4)["tcore.service"] == "✔" and repo.plan(c3, c4)["tweb.service"] == "↻"


def test_stopped_service_is_started(repo):
    c0 = git(repo.dir, "rev-parse", "HEAD")
    (repo.tmp / "down-tother.service").write_text("")
    assert repo.plan(c0, c0) == {"tcore.service": "✔", "tweb.service": "✔", "tother.service": "↻", "tall.service": "✔"}
