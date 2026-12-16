"""Sliver provinces are merged away when a minimum province size is set.

A province of a few pixels is an artefact of the border noise rather than a
usable region, so generation can merge anything below a pixel threshold into
the neighbour it shares the most border with.
"""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image
from scipy.ndimage import binary_dilation

import opengs_maptool.config as config
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import NULL_PROGRESS, ProgressController
from opengs_maptool.logic.province_generator import generate_province_map
from opengs_maptool.logic.territory_generator import generate_territory_map
from opengs_maptool.logic.utils import extract_masks, merge_small_regions


def test_sliver_goes_to_the_neighbour_with_the_longest_border():
    pmap = np.full((20, 40), -1, np.int32)
    pmap[:, :20] = 1
    pmap[:, 20:] = 2
    # 2x8 sliver straddling the seam: 12 px of border against region 1
    # (6 px top + 6 px bottom), only 4 px against region 2
    pmap[8:10, 14:22] = 3

    assert merge_small_regions(pmap, min_pixels=40) == 1

    assert not (pmap == 3).any()
    assert (pmap[8:10, 14:22] == 1).all(), "only the longest border neighbour wins"


def test_merge_is_off_at_zero():
    pmap = np.full((10, 10), -1, np.int32)
    pmap[0:1, :] = 1
    pmap[1:, :] = 2
    before = pmap.copy()

    assert merge_small_regions(pmap, min_pixels=0) == 0
    assert np.array_equal(pmap, before)


def test_a_lonely_sliver_stays():
    pmap = np.full((10, 10), -1, np.int32)
    pmap[2:5, 2:5] = 1

    assert merge_small_regions(pmap, min_pixels=100) == 0
    assert (pmap == 1).sum() == 9


def test_large_provinces_are_left_alone():
    pmap = np.full((20, 20), -1, np.int32)
    pmap[:, :10] = 1
    pmap[:, 10:] = 2

    assert merge_small_regions(pmap, min_pixels=50) == 0
    assert (pmap == 1).sum() == 200 and (pmap == 2).sum() == 200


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


def _generate(tmp_path, min_px: int):
    context = ApplicationContext()
    assert context.import_service.import_land_image(str(tmp_path / "land.png")) is None
    assert context.import_service.import_boundary_image(str(tmp_path / "boundary.png")) is None
    assert context.import_service.import_density_image(str(tmp_path / "density.png")) is None
    assert context.import_service.import_terrain_image(str(tmp_path / "terrain.png")) is None

    project = context.project
    project.land_territory_density, project.oceanic_territory_density = 10, 4
    project.land_province_density, project.oceanic_province_density = 70, 20
    project.min_province_px = min_px

    generate_territory_map(context, ProgressController("territories"))
    terrains = {
        d.province_id: d.province_ids
        for d in (context.project.territory_data or [])
        if d.province_ids is not None
    }
    generate_province_map(context, ProgressController("provinces"))
    return context, terrains


def test_generation_merges_slivers_and_drops_their_metadata(tmp_path):
    _write_inputs(tmp_path)
    context, _ = _generate(tmp_path, min_px=0)
    baseline = len(context.project.province_data)

    _write_inputs(tmp_path)
    context, territory_provinces = _generate(tmp_path, min_px=600)
    project = context.project

    assert len(project.province_data) < baseline, "slivers should have been merged away"

    counts = np.bincount(project.province_pmap[project.province_pmap >= 0].ravel())
    for meta in project.province_data:
        assert meta._pmap_index < len(counts), f"{meta.province_id} vanished from the map"
        assert counts[meta._pmap_index] > 0, f"{meta.province_id} owns no pixels"
        assert counts[meta._pmap_index] >= 600, f"{meta.province_id} is still a sliver"

    sea = extract_masks(project).sea_mask
    for meta in project.province_data:
        pixels = project.province_pmap == meta._pmap_index
        if meta.province_type.value == "ocean":
            assert not (pixels & ~sea).any(), f"{meta.province_id} is ocean but holds land"
        else:
            assert not (pixels & sea).any(), f"{meta.province_id} is {meta.province_type.value} but holds sea"

    surviving = {d.province_id for d in project.province_data}
    assert set(project.province_adjacency) == surviving

    # The ids the merged provinces left behind are closed up: 1..n, no holes.
    prefix, width = config.PROVINCE_ID_PREFIX, len(str(config.PROVINCE_ID_END))
    expected = [f"{prefix}{number:0{width}d}" for number in range(1, len(project.province_data) + 1)]
    assert [d.province_id for d in project.province_data] == expected

    covered: list[str] = []
    for meta in (project.territory_data or []):
        if meta.province_ids is not None:
            assert set(meta.province_ids) <= surviving, "a territory still lists a merged province"
            assert len(meta.province_ids) == len(set(meta.province_ids))
            covered.extend(meta.province_ids)
    assert sorted(covered) == sorted(surviving), "every province belongs to exactly one territory"


def test_no_sliver_threshold_keeps_every_province(tmp_path):
    _write_inputs(tmp_path)
    context, _ = _generate(tmp_path, min_px=0)

    counts = np.bincount(context.project.province_pmap[context.project.province_pmap >= 0].ravel())
    assert all(counts[d._pmap_index] > 0 for d in context.project.province_data)

def test_slivers_never_cross_the_coast():
    # land (1) | sea (2) | island (3): the island is small and only borders sea
    pmap = np.full((20, 40), -1, np.int32)
    pmap[:, :15] = 1
    pmap[:, 15:35] = 2
    pmap[8:12, 24:27] = 3
    types = {1: "land", 2: "ocean", 3: "land"}
    before = pmap.copy()

    assert merge_small_regions(pmap, min_pixels=100, type_by_index=types) == 0

    assert np.array_equal(pmap, before), "an island must not be swallowed by the sea"


def test_a_small_land_province_merges_into_land_not_sea():
    pmap = np.full((20, 40), -1, np.int32)
    pmap[:, :15] = 1
    pmap[:, 15:35] = 2
    pmap[2:4, 10:15] = 3          # small land province inside the land, next to the sea
    types = {1: "land", 2: "ocean", 3: "land"}

    assert merge_small_regions(pmap, min_pixels=40, type_by_index=types) == 1

    assert not (pmap == 3).any()
    assert (pmap[2:4, 10:15] == 1).all(), "a land sliver merges into land, never into the sea"


def test_sliver_without_a_same_type_neighbour_stays():
    pmap = np.full((10, 20), -1, np.int32)
    pmap[:, :10] = 1
    pmap[:, 10:] = 2
    pmap[2:4, 8:12] = 3          # 2x4 across the seam, but typed differently from both
    types = {1: "land", 2: "ocean", 3: "lake"}

    assert merge_small_regions(pmap, min_pixels=40, type_by_index=types) == 0
    assert (pmap == 3).sum() == 8
