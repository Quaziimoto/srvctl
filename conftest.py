import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def tools_installed(monkeypatch):
    """Plans in tests run fake commands: treat every tool as installed unless a test says otherwise."""
    monkeypatch.setattr("srvctl.executor.find_tool", lambda cmd: True)
