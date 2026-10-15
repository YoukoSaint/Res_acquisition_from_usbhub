"""Test configuration: headless Qt and a throw-away settings file for every test."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

import settings_manager  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    """Never let a test read or overwrite the developer's real settings.json."""
    path = tmp_path / "settings.json"
    monkeypatch.setattr(settings_manager, "SETTINGS_PATH", path)
    return path
