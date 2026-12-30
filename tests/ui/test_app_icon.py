import os

# Must be set before any QApplication is constructed.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from opengs_maptool import app as app_module


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or app_module.App()


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_app_icon_loads_on_every_platform(app, monkeypatch, platform):
    """QIcon does not complain about a missing file, it is just empty."""
    monkeypatch.setattr(app_module.sys, "platform", platform)

    assert app_module._load_app_icon().availableSizes()
