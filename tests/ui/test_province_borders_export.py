import os

# Must be set before any QApplication is constructed.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton

import opengs_maptool.logic.datastructure as ds
from opengs_maptool.app import App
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


def _province_buttons(window):
    window._tabs.setCurrentIndex(window._tab_names_by_index.index(TabName.PROVINCE))
    page = window._left_panel._tab_pages[TabName.PROVINCE]
    return {button.text(): button for button in page.findChildren(QPushButton)}


def _province():
    return ds.RegionMetadata(
        region_level=ds.RegionLevel.PROVINCE, R=10, G=20, B=30, x=1.0, y=1.0,
        _pmap_index=1, territory_id="TRT_1", province_id="PRV_1",
        province_type=ds.RegionType.LAND, province_terrain="plains",
        territory_type=None, province_ids=None,
    )


def test_province_tab_offers_a_border_export(window):
    buttons = _province_buttons(window)

    assert "Export Province Borders (GeoJSON)" in buttons
    assert buttons["Export Province Borders (GeoJSON)"].isEnabled() is False


def test_border_export_unlocks_with_province_data(window):
    buttons = _province_buttons(window)
    button = buttons["Export Province Borders (GeoJSON)"]

    window._context.project_controller.set_province_data([_province()])

    assert button.isEnabled() is True


def _territory_buttons(window):
    window._tabs.setCurrentIndex(window._tab_names_by_index.index(TabName.TERRITORY))
    page = window._left_panel._tab_pages[TabName.TERRITORY]
    return {button.text(): button for button in page.findChildren(QPushButton)}


def _territory():
    return ds.RegionMetadata(
        region_level=ds.RegionLevel.TERRITORY, R=10, G=20, B=30, x=1.0, y=1.0,
        _pmap_index=0, territory_id="TRT_1", province_id=None,
        province_type=None, province_terrain=None,
        territory_type=ds.RegionType.LAND, province_ids=None,
    )


def test_territory_tab_offers_a_border_export(window):
    buttons = _territory_buttons(window)

    assert "Export Territory Borders (GeoJSON)" in buttons
    assert buttons["Export Territory Borders (GeoJSON)"].isEnabled() is False


def test_territory_border_export_unlocks_with_territory_data(window):
    button = _territory_buttons(window)["Export Territory Borders (GeoJSON)"]

    window._context.project_controller.set_territory_data([_territory()])

    assert button.isEnabled() is True
