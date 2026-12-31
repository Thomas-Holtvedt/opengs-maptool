"""The growth mode selector (Geodesic / Classic) on both generation tabs."""
import os

# Must be set before any QApplication is constructed.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

import opengs_maptool.config as config
from opengs_maptool.app import App
from opengs_maptool.context import ApplicationContext
from opengs_maptool.simple_types import TabName


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if existing is not None:
        yield existing
        return
    yield App()


@pytest.fixture
def window(app):
    from opengs_maptool.ui.main_window import MainWindow
    return MainWindow(app)


def test_growth_selector_exists_on_both_generation_tabs(window):
    selectors = window._left_panel._growth_buttons

    assert set(selectors) == {TabName.TERRITORY, TabName.PROVINCE}
    for buttons in selectors.values():
        labels = [button.text() for button in buttons.values()]
        assert labels == list(config.REGION_GROWTH_LABELS.values())
        checked = [value for value, button in buttons.items() if button.isChecked()]
        assert checked == [config.REGION_GROWTH_DEFAULT]


def test_growth_selector_changes_the_project_setting_and_stays_in_sync(window):
    app_context = window._context
    selectors = window._left_panel._growth_buttons

    selectors[TabName.PROVINCE][config.REGION_GROWTH_VORONOI].setChecked(True)
    assert app_context.project.region_growth == config.REGION_GROWTH_VORONOI
    assert selectors[TabName.TERRITORY][config.REGION_GROWTH_VORONOI].isChecked()

    app_context.project_controller.set_region_growth(config.REGION_GROWTH_GEODESIC)
    assert selectors[TabName.PROVINCE][config.REGION_GROWTH_GEODESIC].isChecked()
    assert not selectors[TabName.PROVINCE][config.REGION_GROWTH_VORONOI].isChecked()


def test_project_controller_rejects_unknown_growth_mode():
    app_context = ApplicationContext()
    with pytest.raises(ValueError):
        app_context.project_controller.set_region_growth("something-else")
