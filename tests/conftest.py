import pytest

from .test_jarvis import apps, log  # noqa: F401  (bendri fixture'ai)


@pytest.fixture(autouse=True)
def _no_real_programs(monkeypatch):
    """Testai neskaito tikro Start meniu ir nieko nepaleidžia."""
    from jarvis.tools import programs

    monkeypatch.setattr(programs, "_default_programs", lambda: [])
    monkeypatch.setattr(programs, "_default_start", lambda p: None)


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    """Testai niekada nepaleidžia tikro nuolatinio Claude Code proceso."""
    monkeypatch.setenv("JARVIS_PRO_KEEP_ALIVE", "0")
