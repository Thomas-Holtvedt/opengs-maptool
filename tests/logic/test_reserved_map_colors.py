"""Region colours must never collide with the map's own colours.

A workflow can key the sea by its colour (pixel == ocean colour -> id 0), which
only works if no province, territory or lake is ever drawn in the land, ocean
or lake colour.
"""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image
from scipy.ndimage import binary_dilation

import opengs_maptool.config as config
import opengs_maptool.logic.datastructure as ds
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import ProgressController
from opengs_maptool.logic.province_generator import generate_province_map
from opengs_maptool.logic.territory_generator import generate_territory_map
from opengs_maptool.logic.utils import clear_used_colors, color_from_id, used_colors


def _colours(count: int, region_type: ds.RegionType) -> list[tuple[int, int, int]]:
    clear_used_colors()
    return [color_from_id(index, region_type) for index in range(count)]


@pytest.mark.parametrize("region_type", [ds.RegionType.LAND, ds.RegionType.OCEAN, ds.RegionType.LAKE])
def test_a_reserved_colour_is_never_handed_out(region_type):
    taken = _colours(50, region_type)[7]

    clear_used_colors(taken)
    second = [color_from_id(index, region_type) for index in range(50)]

    assert taken not in second
    assert len(set(second)) == 50, "the pool still hands out unique colours"


def test_reserving_does_not_shift_unrelated_indices():
    first = _colours(20, ds.RegionType.LAND)
    taken = first[7]

    clear_used_colors(taken)
    second = [color_from_id(index, ds.RegionType.LAND) for index in range(20)]

    assert second[:7] == first[:7]
    assert second[8:] == first[8:]


@pytest.mark.parametrize("region_type", [ds.RegionType.LAND, ds.RegionType.OCEAN, ds.RegionType.LAKE])
def test_every_region_type_skips_every_reserved_colour(region_type):
    reserved = [(5, 20, 18), (122, 122, 122), (0, 255, 0)]
    clear_used_colors(*reserved)
    drawn = [color_from_id(index, region_type) for index in range(200)]

    assert not (set(drawn) & set(reserved))


def _write_inputs(tmp_path, land_colour, sea_colour):
    land = np.zeros((160, 240, 4), np.uint8)
    land[:, :] = (*sea_colour, 255)
    land[10:150, 10:230] = (*land_colour, 255)
    Image.fromarray(land).save(tmp_path / "land.png")

    land_px = np.all(land[..., :3] == land_colour, axis=2)
    ring = binary_dilation(land_px, iterations=1) & ~land_px
    boundary = np.full((160, 240, 4), 255, np.uint8)
    boundary[ring] = (0, 0, 0, 255)
    Image.fromarray(boundary).save(tmp_path / "boundary.png")

    Image.fromarray(np.full((160, 240), 140, np.uint8)).save(tmp_path / "density.png")

    terrain = np.zeros((160, 240, 4), np.uint8)
    terrain[:, :] = (*config.DEFAULT_NAVAL_TERRAIN_TYPES["deep_ocean"], 255)
    terrain[10:150, 10:230] = (*config.DEFAULT_LAND_TERRAIN_TYPES["plains"], 255)
    Image.fromarray(terrain).save(tmp_path / "terrain.png")


def test_generated_regions_avoid_the_project_map_colours(tmp_path):
    land_colour = (10, 20, 30)
    sea_colour = (250, 0, 250)
    _write_inputs(tmp_path, land_colour, sea_colour)

    context = ApplicationContext()
    assert context.import_service.import_land_image(str(tmp_path / "land.png")) is None
    assert context.import_service.import_boundary_image(str(tmp_path / "boundary.png")) is None
    assert context.import_service.import_density_image(str(tmp_path / "density.png")) is None
    assert context.import_service.import_terrain_image(str(tmp_path / "terrain.png")) is None

    project = context.project
    project.land_color = land_colour
    project.ocean_color = sea_colour
    project.land_territory_density, project.oceanic_territory_density = 10, 5
    project.land_province_density, project.oceanic_province_density = 60, 20

    reserved = {land_colour, sea_colour, tuple(project.lake_color)}

    generate_territory_map(context, ProgressController("territories"))
    territory_colours = {(d.R, d.G, d.B) for d in project.territory_data}
    assert territory_colours and not (territory_colours & reserved), "a territory uses a map colour"

    generate_province_map(context, ProgressController("provinces"))
    province_colours = {(d.R, d.G, d.B) for d in project.province_data}
    assert province_colours and not (province_colours & reserved), "a province uses a map colour"

    # The sea colour is only in the image where the mask says it is: nothing in
    # the land area shares it.
    image = np.array(project.province_image.convert("RGB"))
    sea_pixels = np.all(image == sea_colour, axis=2)
    land_only = image[~sea_pixels]
    assert not np.any(np.all(land_only == sea_colour, axis=1)), "sea colour leaks outside the sea"
    assert set(province_colours) == {tuple(c) for c in np.unique(land_only, axis=0)}


def test_province_generation_marks_the_project_colours_as_reserved(tmp_path):
    _write_inputs(tmp_path, (10, 20, 30), (250, 0, 250))
    context = ApplicationContext()
    assert context.import_service.import_land_image(str(tmp_path / "land.png")) is None
    assert context.import_service.import_boundary_image(str(tmp_path / "boundary.png")) is None
    assert context.import_service.import_density_image(str(tmp_path / "density.png")) is None
    assert context.import_service.import_terrain_image(str(tmp_path / "terrain.png")) is None

    project = context.project
    project.land_color = (10, 20, 30)
    project.ocean_color = (250, 0, 250)
    project.land_territory_density, project.oceanic_territory_density = 10, 5
    project.land_province_density, project.oceanic_province_density = 40, 10

    generate_territory_map(context, ProgressController("territories"))
    generate_province_map(context, ProgressController("provinces"))

    assert project.ocean_color in used_colors, "the ocean colour must be reserved during generation"
    assert project.land_color in used_colors
