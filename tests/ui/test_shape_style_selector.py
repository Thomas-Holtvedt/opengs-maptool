"""The shape style selector (Even / Varied) on both generation tabs."""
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


def test_shape_style_selector_exists_on_both_generation_tabs(window):
    selectors = window._left_panel._shape_style_buttons

    assert set(selectors) == {TabName.TERRITORY, TabName.PROVINCE}
    for style_buttons in selectors.values():
        labels = [button.text() for button in style_buttons.values()]
        assert labels == list(config.SHAPE_STYLE_LABELS.values())
        checked = [value for value, button in style_buttons.items() if button.isChecked()]
        assert checked == [config.SHAPE_STYLE_DEFAULT]


def test_shape_selector_changes_the_project_style_and_stays_in_sync(window):
    app_context = window._context
    selectors = window._left_panel._shape_style_buttons

    selectors[TabName.PROVINCE][config.SHAPE_STYLE_VARIED].setChecked(True)
    assert app_context.project.shape_style == config.SHAPE_STYLE_VARIED
    assert selectors[TabName.TERRITORY][config.SHAPE_STYLE_VARIED].isChecked()

    app_context.project_controller.set_shape_style(config.SHAPE_STYLE_EVEN)
    assert selectors[TabName.PROVINCE][config.SHAPE_STYLE_EVEN].isChecked()
    assert not selectors[TabName.PROVINCE][config.SHAPE_STYLE_VARIED].isChecked()


def test_project_controller_rejects_unknown_shape_style():
    app_context = ApplicationContext()
    with pytest.raises(ValueError):
        app_context.project_controller.set_shape_style("something-else")
