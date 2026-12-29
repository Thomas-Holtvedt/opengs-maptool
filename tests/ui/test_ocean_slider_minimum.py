import os

# Must be set before any QApplication is constructed.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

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


@pytest.mark.parametrize(
    ("tab", "attribute"),
    [
        (TabName.TERRITORY, ProjectAttribute.oceanic_territory_density),
        (TabName.PROVINCE, ProjectAttribute.oceanic_province_density),
    ],
)
def test_ocean_sliders_can_be_set_to_zero(window, tab, attribute):
    window._tabs.setCurrentIndex(window._tab_names_by_index.index(tab))
    slider = window._left_panel._generation_sliders[attribute]

    assert slider.minimum() == 0

    slider.setValue(0)

    assert getattr(window._context.project, attribute.name) == 0
