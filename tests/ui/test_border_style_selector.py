import os

# Must be set before any QApplication is constructed.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PyQt6.QtWidgets import QApplication

import opengs_maptool.config as config
from opengs_maptool.app import App
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import NULL_PROGRESS
from opengs_maptool.controllers.project_controller import ProjectAttribute
from opengs_maptool.logic import datastructure as ds
from opengs_maptool.logic.numb_gen import NumberSeries
from opengs_maptool.logic.utils import clear_used_colors, create_region_map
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


def _generate(style):
    """Run create_region_map on a small mask with the given border style."""
    mask = np.zeros((80, 100), dtype=bool)
    mask[6:74, 8:92] = True

    clear_used_colors()
    series = NumberSeries("PRV", 1, 999999)
    pmap, meta, _ = create_region_map(
        mask, ~mask, 20, 0, series, ds.RegionType.LAND,
        ds.RegionLevel.PROVINCE, NULL_PROGRESS,
        amplitude_factor=0.25, jagged_style=style,
    )
    return pmap, meta


@pytest.mark.parametrize("style", [config.JAGGED_STYLE_FRACTAL, config.JAGGED_STYLE_SINGLE_OCTAVE])
def test_every_border_style_produces_a_complete_map(style):
    pmap, meta = _generate(style)

    assert len(meta) > 0
    assert (pmap >= 0).sum() == pmap.size, "the whole mask must be covered"
    assert len({(m.R, m.G, m.B) for m in meta}) == len(meta)


def test_each_style_runs_its_own_implementation(monkeypatch):
    """The selector must pick the classic field for classic and the warp otherwise."""
    import opengs_maptool.logic.utils as utils

    used = []
    real_classic = utils._build_jitter_maps
    real_warp = utils._JaggedWarp

    def classic(*args, **kwargs):
        used.append("classic")
        return real_classic(*args, **kwargs)

    class CountingWarp(real_warp):
        def __init__(self, *args, **kwargs):
            used.append("fractal")
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(utils, "_build_jitter_maps", classic)
    monkeypatch.setattr(utils, "_JaggedWarp", CountingWarp)

    _generate(config.JAGGED_STYLE_SINGLE_OCTAVE)
    assert "classic" in used and "fractal" not in used

    used.clear()
    _generate(config.JAGGED_STYLE_FRACTAL)
    assert "fractal" in used and "classic" not in used


def test_border_style_selector_exists_on_both_generation_tabs(window):
    left_panel = window._left_panel
    selectors = left_panel._border_style_buttons

    assert set(selectors) == {TabName.TERRITORY, TabName.PROVINCE}
    for style_buttons in selectors.values():
        labels = [button.text() for button in style_buttons.values()]
        assert labels == list(config.JAGGED_STYLE_LABELS.values())
        checked = [value for value, button in style_buttons.items() if button.isChecked()]
        assert checked == [config.JAGGED_STYLE_DEFAULT]


def test_selector_changes_the_project_style_and_stays_in_sync(window):
    app_context = window._context
    selectors = window._left_panel._border_style_buttons

    selectors[TabName.PROVINCE][config.JAGGED_STYLE_SINGLE_OCTAVE].setChecked(True)
    assert app_context.project.jagged_style == config.JAGGED_STYLE_SINGLE_OCTAVE

    # the territory selector follows the same project setting
    assert selectors[TabName.TERRITORY][config.JAGGED_STYLE_SINGLE_OCTAVE].isChecked()

    app_context.project_controller.set_jagged_style(config.JAGGED_STYLE_FRACTAL)
    assert selectors[TabName.PROVINCE][config.JAGGED_STYLE_FRACTAL].isChecked()
    assert not selectors[TabName.PROVINCE][config.JAGGED_STYLE_SINGLE_OCTAVE].isChecked()


def test_project_controller_rejects_unknown_styles():
    app_context = ApplicationContext()
    with pytest.raises(ValueError):
        app_context.project_controller.set_jagged_style("something-else")
