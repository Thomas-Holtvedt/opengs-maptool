"""The generators must forward the project's border style all the way down.

A regression test: it is easy to add the setting to one generator call and
forget the other, which silently keeps the old look for half the map.
"""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

import opengs_maptool.config as config
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import ProgressController
from opengs_maptool.logic import province_generator, territory_generator
from opengs_maptool.logic import utils
from opengs_maptool.logic.province_generator import generate_province_map
from opengs_maptool.logic.territory_generator import generate_territory_map


@pytest.fixture
def context(tmp_path):
    mask = np.zeros((160, 200, 4), np.uint8)
    mask[10:150, 10:190] = (255, 255, 255, 255)
    paths = {}
    for name in ("land", "boundary", "terrain"):
        paths[name] = tmp_path / f"{name}.png"
        Image.fromarray(mask).save(paths[name])
    paths["density"] = tmp_path / "density.png"
    Image.fromarray(np.full((160, 200), 128, np.uint8)).save(paths["density"])

    ctx = ApplicationContext()
    assert ctx.import_service.import_land_image(str(paths["land"])) is None
    assert ctx.import_service.import_boundary_image(str(paths["boundary"])) is None
    assert ctx.import_service.import_density_image(str(paths["density"])) is None
    assert ctx.import_service.import_terrain_image(str(paths["terrain"])) is None
    return ctx


@pytest.mark.parametrize("style", [config.JAGGED_STYLE_SINGLE_OCTAVE, config.JAGGED_STYLE_FRACTAL])
def test_both_generators_forward_the_border_style(context, monkeypatch, style):
    used = []
    real_classic = utils._build_jitter_maps
    real_warp = utils._JaggedWarp

    def classic(*args, **kwargs):
        used.append("territory" if len(used) == 0 else "more")
        return real_classic(*args, **kwargs)

    class CountingWarp(real_warp):
        def __init__(self, *args, **kwargs):
            used.append("territory")
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(territory_generator, "_JaggedWarp", CountingWarp, raising=False)
    monkeypatch.setattr(province_generator, "_JaggedWarp", CountingWarp, raising=False)
    monkeypatch.setattr(utils, "_build_jitter_maps", classic)
    monkeypatch.setattr(utils, "_JaggedWarp", CountingWarp)

    project = context.project
    project.jagged_style = style
    project.land_territory_density = project.oceanic_territory_density = 8
    project.land_province_density = project.oceanic_province_density = 60
    project.territory_jagged_land_amplitude = 12
    project.territory_jagged_ocean_amplitude = 12
    project.province_jagged_land_amplitude = 12
    project.province_jagged_ocean_amplitude = 12

    expected = "classic" if style == config.JAGGED_STYLE_SINGLE_OCTAVE else "fractal"
    territory_used = []

    def classic_territory(*args, **kwargs):
        territory_used.append("classic")
        return real_classic(*args, **kwargs)

    monkeypatch.setattr(utils, "_build_jitter_maps", classic_territory)

    class WarpTerritory(real_warp):
        def __init__(self, *args, **kwargs):
            territory_used.append("fractal")
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(utils, "_JaggedWarp", WarpTerritory)

    generate_territory_map(context, ProgressController("territories"))
    territories = set(territory_used)
    assert territories == {expected}, f"territory level ignored the style: {territories}"

    territory_used.clear()
    generate_province_map(context, ProgressController("provinces"))
    provinces = set(territory_used)
    assert provinces == {expected}, f"province level ignored the style: {provinces}"
