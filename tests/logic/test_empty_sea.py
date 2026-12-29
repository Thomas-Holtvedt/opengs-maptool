"""A sea without ocean regions must stay empty.

When the ocean sliders are 0 there are no ocean regions, and the distance fill
that closes gaps inside a kind used to hand the whole sea to the nearest land
region, so land territories and provinces covered the sea.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image
from scipy.ndimage import binary_dilation

import opengs_maptool.config as config
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import ProgressController
from opengs_maptool.logic.province_generator import generate_province_map
from opengs_maptool.logic.territory_generator import generate_territory_map
from opengs_maptool.logic.utils import combine_maps, extract_masks


def _metadata(count: int):
    return [SimpleNamespace(R=10 + i, G=20 + i, B=30 + i) for i in range(count)]


def _halves(h=40, w=60):
    land = np.zeros((h, w), dtype=bool)
    land[:, : w // 2] = True
    return land, ~land


def test_a_sea_without_regions_stays_empty():
    land_mask, sea_mask = _halves()
    land_map = np.full(land_mask.shape, -1, np.int32)
    land_map[:, 1: land_mask.shape[1] // 2] = 0     # leave column 0 as a gap
    sea_map = np.full(sea_mask.shape, -1, np.int32)

    _, combined = combine_maps(
        land_map, sea_map, _metadata(1), land_mask, sea_mask, ProgressController("test"),
    )

    assert (combined[land_mask] >= 0).all(), "gaps inside the land are still filled"
    assert (combined[sea_mask] < 0).all(), "the empty sea was handed to a land region"


def test_an_empty_land_stays_empty_symmetrically():
    land_mask, sea_mask = _halves()
    land_map = np.full(land_mask.shape, -1, np.int32)
    sea_map = np.full(sea_mask.shape, -1, np.int32)
    sea_map[:, land_mask.shape[1] // 2:] = 0

    _, combined = combine_maps(
        land_map, sea_map, _metadata(1), land_mask, sea_mask, ProgressController("test"),
    )

    assert (combined[sea_mask] == 0).all()
    assert (combined[land_mask] < 0).all()


def test_both_kinds_are_filled_when_both_have_regions():
    land_mask, sea_mask = _halves()
    land_map = np.full(land_mask.shape, -1, np.int32)
    land_map[:, : land_mask.shape[1] // 2] = 0
    sea_map = np.full(sea_mask.shape, -1, np.int32)
    sea_map[:, land_mask.shape[1] // 2:] = 1

    _, combined = combine_maps(
        land_map, sea_map, _metadata(2), land_mask, sea_mask, ProgressController("test"),
    )

    assert (combined[land_mask] == 0).all()
    assert (combined[sea_mask] == 1).all()


def test_no_regions_at_all_leaves_the_map_empty():
    land_mask, sea_mask = _halves()
    empty = np.full(land_mask.shape, -1, np.int32)

    _, combined = combine_maps(
        empty, empty, [], land_mask, sea_mask, ProgressController("test"),
    )

    assert (combined < 0).all()


def test_unclaimed_pixels_keep_the_map_colours():
    land_mask, sea_mask = _halves()
    land_map = np.full(land_mask.shape, -1, np.int32)
    land_map[:, : land_mask.shape[1] // 2] = 0
    sea_map = np.full(sea_mask.shape, -1, np.int32)

    image, combined = combine_maps(
        land_map, sea_map, _metadata(1), land_mask, sea_mask, ProgressController("test"),
        land_color=(122, 122, 122), sea_color=(5, 20, 18),
    )

    pixels = np.array(image.convert("RGB"))
    assert (combined[sea_mask] < 0).all()
    assert np.all(pixels[sea_mask] == (5, 20, 18)), "the empty sea should keep the ocean colour"
    assert np.all(pixels[:, 1: land_mask.shape[1] // 2] == (10, 20, 30)), "the land region colour"


def _write_inputs(tmp_path):
    land = np.zeros((200, 300, 4), np.uint8)
    land[:, :] = (*config.DEFAULT_OCEAN_COLOR, 255)
    land[20:180, 30:270] = (*config.DEFAULT_LAND_COLOR, 255)
    Image.fromarray(land).save(tmp_path / "land.png")

    land_px = np.all(land[..., :3] == config.DEFAULT_LAND_COLOR, axis=2)
    ring = binary_dilation(land_px, iterations=1) & ~land_px
    boundary = np.full((200, 300, 4), 255, np.uint8)
    boundary[ring] = (0, 0, 0, 255)
    Image.fromarray(boundary).save(tmp_path / "boundary.png")

    Image.fromarray(np.full((200, 300), 140, np.uint8)).save(tmp_path / "density.png")

    terrain = np.zeros((200, 300, 4), np.uint8)
    terrain[:, :] = (*config.DEFAULT_NAVAL_TERRAIN_TYPES["deep_ocean"], 255)
    terrain[20:180, 30:270] = (*config.DEFAULT_LAND_TERRAIN_TYPES["plains"], 255)
    Image.fromarray(terrain).save(tmp_path / "terrain.png")


def _generate(tmp_path, ocean_territories: int, ocean_provinces: int):
    _write_inputs(tmp_path)
    context = ApplicationContext()
    assert context.import_service.import_land_image(str(tmp_path / "land.png")) is None
    assert context.import_service.import_boundary_image(str(tmp_path / "boundary.png")) is None
    assert context.import_service.import_density_image(str(tmp_path / "density.png")) is None
    assert context.import_service.import_terrain_image(str(tmp_path / "terrain.png")) is None

    project = context.project
    project.land_territory_density = 10
    project.oceanic_territory_density = ocean_territories
    project.land_province_density = 70
    project.oceanic_province_density = ocean_provinces

    generate_territory_map(context, ProgressController("territories"))
    generate_province_map(context, ProgressController("provinces"))
    return context, extract_masks(project)


@pytest.mark.parametrize(
    ("ocean_territories", "ocean_provinces"),
    [(0, 0), (30, 0), (30, 30)],
)
def test_the_sea_only_holds_the_ocean_regions_that_were_asked_for(
    tmp_path, ocean_territories, ocean_provinces,
):
    context, masks = _generate(
        tmp_path, ocean_territories=ocean_territories, ocean_provinces=ocean_provinces,
    )
    project = context.project
    sea = masks.sea_mask
    ocean = np.array(project.ocean_color, np.uint8)

    provinces = np.array(project.province_image.convert("RGB"))
    territories = np.array(project.territory_image.convert("RGB"))

    if ocean_territories == 0:
        assert (territories[sea] == ocean).all(), "an empty sea keeps the ocean colour"
    else:
        assert len({tuple(p) for p in territories[sea]}) > 1, "ocean territories are missing"

    if ocean_provinces == 0:
        assert (provinces[sea] == ocean).all(), "an empty sea keeps the ocean colour"
    else:
        assert len({tuple(p) for p in provinces[sea]}) > 1, "ocean provinces are missing"

    assert (territories[~sea] != ocean).any(), "the land is still drawn"
    assert (provinces[~sea] != ocean).any(), "the land is still drawn"


def test_zero_ocean_sliders_are_reachable_in_the_project(tmp_path):
    context, masks = _generate(tmp_path, ocean_territories=0, ocean_provinces=0)
    project = context.project

    assert project.oceanic_territory_density == 0
    assert project.oceanic_province_density == 0
    assert len(project.province_data) == 70
    assert all(
        d.province_type.value != "ocean" for d in project.province_data
    ), "no province should be typed as ocean"
