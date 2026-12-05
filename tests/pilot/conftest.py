import os

import pytest


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """Logs and state go to a temp dir, never to the real ~/.kerfkit/pilot."""
    monkeypatch.setenv("KERFKIT_PILOT_HOME", str(tmp_path / "home"))
    yield
