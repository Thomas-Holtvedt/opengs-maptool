"""Maps must be reproducible when a project seed is set.

With PROJECT_SEED = None (the default) every run draws new random seeds, which
is what the tool always did. Setting an int makes seed placement, Lloyd
relaxation and the border warp derive their seeds from it, so the same inputs
give the same map.
"""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image
from scipy.ndimage import binary_dilation

import opengs_maptool.config as config
import opengs_maptool.logic.datastructure as ds
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import NULL_PROGRESS, ProgressController
from opengs_maptool.logic.numb_gen import NumberSeries
from opengs_maptool.logic.province_generator import generate_province_map
from opengs_maptool.logic.territory_generator import generate_territory_map
from opengs_maptool.logic.utils import clear_used_colors, create_region_map


def _mask(h: int = 90, w: int = 110) -> np.ndarray:
    mask = np.zeros((h, w), dtype=bool)
    mask[8:h - 8, 10:w - 12] = True
    return mask


def _region_map(amplitude_factor: float = 0.0) -> np.ndarray:
    mask = _mask()
    border = binary_dilation(mask, iterations=1) & ~mask
    clear_used_colors()
    series = NumberSeries("PRV", 1, 999999)
    return create_region_map(
        mask, border, 20, 0, series, ds.RegionType.LAND, ds.RegionLevel.PROVINCE,
        NULL_PROGRESS, amplitude_factor=amplitude_factor,
    )[0]


@pytest.mark.parametrize("amplitude_factor", [0.0, 0.25])
def test_same_project_seed_gives_the_same_region_map(monkeypatch, amplitude_factor):
    monkeypatch.setattr(config, "PROJECT_SEED", 20261215)

    first = _region_map(amplitude_factor)
    second = _region_map(amplitude_factor)

    assert np.array_equal(first, second)


def test_a_different_seed_gives_a_different_map(monkeypatch):
    monkeypatch.setattr(config, "PROJECT_SEED", 1)
    one = _region_map()
    monkeypatch.setattr(config, "PROJECT_SEED", 2)
    two = _region_map()

    assert not np.array_equal(one, two)


def test_without_a_seed_every_run_differs(monkeypatch):
    monkeypatch.setattr(config, "PROJECT_SEED", None)

    assert not np.array_equal(_region_map(), _region_map())


def _write_inputs(tmp_path):
    land = np.zeros((200, 300, 4), np.uint8)
    land[:, :] = (*config.DEFAULT_OCEAN_COLOR, 255)
    land[20:180, 30:270] = (*config.DEFAULT_LAND_COLOR, 255)
    Image.fromarray(land).save(tmp_path / "land.png")

    ring = binary_dilation(land[..., 0] == config.DEFAULT_LAND_COLOR[0], iterations=1) & ~(
        land[..., 0] == config.DEFAULT_LAND_COLOR[0]
    )
    boundary = np.full((200, 300, 4), 255, np.uint8)
    boundary[ring] = (0, 0, 0, 255)
    Image.fromarray(boundary).save(tmp_path / "boundary.png")

    Image.fromarray(np.full((200, 300), 140, np.uint8)).save(tmp_path / "density.png")

    terrain = np.zeros((200, 300, 4), np.uint8)
    terrain[:, :] = (*config.DEFAULT_NAVAL_TERRAIN_TYPES["deep_ocean"], 255)
    terrain[20:180, 30:270] = (*config.DEFAULT_LAND_TERRAIN_TYPES["plains"], 255)
    Image.fromarray(terrain).save(tmp_path / "terrain.png")


def _generate(tmp_path):
    context = ApplicationContext()
    assert context.import_service.import_land_image(str(tmp_path / "land.png")) is None
    assert context.import_service.import_boundary_image(str(tmp_path / "boundary.png")) is None
    assert context.import_service.import_density_image(str(tmp_path / "density.png")) is None
    assert context.import_service.import_terrain_image(str(tmp_path / "terrain.png")) is None

    project = context.project
    project.land_territory_density, project.oceanic_territory_density = 12, 6
    project.land_province_density, project.oceanic_province_density = 90, 30

    generate_territory_map(context, ProgressController("territories"))
    generate_province_map(context, ProgressController("provinces"))
    return (
        np.array(project.territory_image.convert("RGB")),
        np.array(project.province_image.convert("RGB")),
    )


def test_a_seed_reproduces_territories_and_provinces(monkeypatch, tmp_path):
    _write_inputs(tmp_path)
    monkeypatch.setattr(config, "PROJECT_SEED", 4242)

    first = _generate(tmp_path)
    second = _generate(tmp_path)

    assert np.array_equal(first[0], second[0]), "territories differ between runs"
    assert np.array_equal(first[1], second[1]), "provinces differ between runs"


def test_the_pipeline_still_varies_without_a_seed(monkeypatch, tmp_path):
    _write_inputs(tmp_path)
    monkeypatch.setattr(config, "PROJECT_SEED", None)

    assert not np.array_equal(_generate(tmp_path)[1], _generate(tmp_path)[1])
