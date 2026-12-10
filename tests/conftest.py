import importlib
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def app_mod(tmp_path, monkeypatch):
    """A fresh n8m.app with its own data directory."""
    monkeypatch.setenv("N8M_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("N8M_DEMO", "1")
    import n8m.app as A
    importlib.reload(A)
    A.ctx = A.Ctx()
    return A
