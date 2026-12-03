"""Keep the test run out of the real logs folder (the command log there is the owner's history)."""
import pytest


@pytest.fixture(autouse=True)
def _private_logs(tmp_path, monkeypatch):
    from jarvis import config, engine
    monkeypatch.setattr(engine, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(config, "LOGS_DIR", tmp_path / "logs")
