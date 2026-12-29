import os

# Must be set before any QApplication is constructed.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

import opengs_maptool.config as config
from opengs_maptool.app import App
from opengs_maptool.controllers.project_controller import ProjectAttribute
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


def test_province_tab_has_a_minimum_size_slider(window):
    window._tabs.setCurrentIndex(window._tab_names_by_index.index(TabName.PROVINCE))
    slider = window._left_panel._generation_sliders.get(ProjectAttribute.min_province_px)

    assert slider is not None
    assert slider.value() == config.MIN_PROVINCE_PX_DEFAULT
    assert slider.minimum() == config.MIN_PROVINCE_PX_MIN
    assert slider.maximum() == config.MIN_PROVINCE_PX_MAX


def test_moving_the_slider_sets_the_project_value(window):
    window._tabs.setCurrentIndex(window._tab_names_by_index.index(TabName.PROVINCE))
    slider = window._left_panel._generation_sliders[ProjectAttribute.min_province_px]

    slider.setValue(30)

    assert window._context.project.min_province_px == 30


def test_project_controller_notifies_on_size_change(window):
    window._context.project_controller.set_min_province_px(45)
    slider = window._left_panel._generation_sliders[ProjectAttribute.min_province_px]

    assert window._context.project.min_province_px == 45
    assert slider.value() == 45
