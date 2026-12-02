import os, sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch, request):
    """Every test gets its own SIGNOFF_HOME and the offline Jev stub, unless marked live_cache."""
    if request.node.get_closest_marker("corpus"):
        yield None; return
    monkeypatch.setenv("SIGNOFF_HOME", str(tmp_path))
    monkeypatch.setenv("SIGNOFF_JEV_STUB", "1")
    monkeypatch.delenv("SIGNOFF_CONFIG", raising=False)
    yield tmp_path


def pytest_configure(config):
    config.addinivalue_line("markers", "corpus: replays the recorded corpus against cached real Jev answers")
