from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_outer_claude_config_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer shell's `CLAUDE_CONFIG_DIR`, and a worker's `SHIPYARD_CONFIG_ROOT`, out of every test."""
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("SHIPYARD_CONFIG_ROOT", raising=False)
