"""Provinces must be one connected piece each.

Province generation builds the map in passes: lake provinces are merged in
after the land pass, and each territory is assigned on its own. A region can
end up with an orphan piece somewhere else, which repair_region_fragments
hands to the surrounding region.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import label as ndlabel

import opengs_maptool.config as config
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import NULL_PROGRESS, ProgressController
from opengs_maptool.logic.province_generator import generate_province_map
from opengs_maptool.logic.territory_generator import generate_territory_map
from opengs_maptool.logic.utils import (
    _seed_empty_components, extract_masks, repair_region_fragments,
)

EXAMPLE_INPUT = Path(__file__).resolve().parents[2] / "examples" / "input"


def _pieces(mask: np.ndarray) -> int:
    return int(ndlabel(mask)[1])


def test_orphan_piece_goes_to_the_surrounding_region():
    pmap = np.full((60, 80), -1, np.int32)
    pmap[10:50, 10:70] = 6
    pmap[24:36, 30:40] = 5        # an island of region 5 inside 6
    pmap[12:20, 12:20] = 5        # the main piece of region 5
    pmap[46:52, 40:52] = 5        # a second orphan piece of 5

    repair_region_fragments(pmap, NULL_PROGRESS)

    for rid in np.unique(pmap[pmap >= 0]):
        assert _pieces(pmap == rid) == 1, f"region {rid} is still split"
    assert _pieces(pmap == 6) == 1


def test_repair_never_leaves_holes_inside_the_mask():
    pmap = np.full((40, 40), -1, np.int32)
    pmap[5:35, 5:35] = 3
    pmap[10:14, 10:14] = 4
    pmap[30:34, 30:34] = 4
    mask = pmap >= 0

    repair_region_fragments(pmap, NULL_PROGRESS)

    assert (pmap[mask] >= 0).all()
    assert (pmap[~mask] < 0).all()


def test_repair_is_a_no_op_on_a_clean_map():
    pmap = np.full((30, 30), -1, np.int32)
    pmap[5:15, 5:25] = 1
    pmap[15:25, 5:25] = 2
    before = pmap.copy()

    assert repair_region_fragments(pmap, NULL_PROGRESS) == 0
    assert np.array_equal(pmap, before)


def test_repair_handles_an_empty_map():
    pmap = np.full((10, 10), -1, np.int32)
    assert repair_region_fragments(pmap, NULL_PROGRESS) == 0


def test_an_orphan_prefers_a_same_type_neighbour():
    pmap = np.full((60, 80), -1, np.int32)
    pmap[0:60, 0:80] = 1                    # ocean region around everything
    pmap[10:30, 10:40] = 2                  # land region 2 (main piece)
    pmap[10:30, 42:60] = 3                  # land region 3
    pmap[30:50, 44:48] = 3                  # a leg of region 3, joined to its block
    pmap[46:50, 28:44] = 3                  # an arm of the leg reaching west
    pmap[42:46, 30:34] = 2                  # orphan of 2: 4 px against 3, 12 px against 1
    pmap[52:56, 10:14] = 2                  # orphan of 2 with only ocean around it
    types = {1: "ocean", 2: "land", 3: "land"}

    repair_region_fragments(pmap, NULL_PROGRESS, type_by_index=types)

    for rid in np.unique(pmap[pmap >= 0]):
        assert _pieces(pmap == rid) == 1, f"region {rid} is still split"
    # the piece has three times more sea border than land border, but it is land
    assert (pmap[42:46, 30:34] == 3).all(), "a land piece must go to land, not to the sea"
    # the piece with only ocean neighbours has nowhere else to go
    assert (pmap[52:56, 10:14] == 1).all()


def test_orphan_falls_back_when_no_same_type_neighbour_exists():
    pmap = np.full((40, 40), -1, np.int32)
    pmap[5:35, 5:35] = 1                    # ocean
    pmap[10:14, 10:14] = 2                  # land blob
    pmap[30:34, 30:34] = 2                  # land orphan, only sea around it
    types = {1: "ocean", 2: "land"}

    repair_region_fragments(pmap, NULL_PROGRESS, type_by_index=types)

    assert _pieces(pmap == 2) == 1
    assert (pmap[30:34, 30:34] == 1).all()


def test_every_component_gets_a_seed():
    mask = np.zeros((40, 60), dtype=bool)
    mask[5:35, 5:35] = True                 # mainland
    mask[5:10, 45:50] = True                # island
    seeds = [(10, 10), (30, 30), (20, 12)]

    seeded = _seed_empty_components(mask, seeds)

    assert len(seeded) == len(seeds) + 1, "one extra seed for the island"
    assert seeded[: len(seeds)] == seeds, "existing seeds are kept"
    x, y = seeded[-1]
    assert mask[y, x] and 45 <= x < 50 and 5 <= y < 10


def test_seeding_is_a_no_op_when_every_component_has_a_seed():
    mask = np.zeros((40, 60), dtype=bool)
    mask[5:35, 5:35] = True
    mask[5:10, 45:50] = True
    seeds = [(10, 10), (47, 7)]

    assert _seed_empty_components(mask, seeds) == seeds


def test_seeding_an_empty_mask_changes_nothing():
    mask = np.zeros((10, 10), dtype=bool)
    assert _seed_empty_components(mask, []) == []
    assert _seed_empty_components(np.ones((10, 10), dtype=bool), [(1, 1)]) == [(1, 1)]


def test_generated_provinces_are_never_split(tmp_path):
    """The real pipeline used to leave roughly one province in ten split.

    A province may hold several whole islands (small islands are grouped), but
    never two pieces of one landmass, and never part of an island.
    """
    scale = 4
    for name in ("land", "boundary", "density", "terrain"):
        source = EXAMPLE_INPUT / f"{'bound' if name == 'boundary' else name}.png"
        image = Image.open(source)
        image.resize((image.width // scale, image.height // scale), Image.NEAREST).save(
            tmp_path / f"{name}.png"
        )

    context = ApplicationContext()
    assert context.import_service.import_land_image(str(tmp_path / "land.png")) is None
    assert context.import_service.import_boundary_image(str(tmp_path / "boundary.png")) is None
    assert context.import_service.import_density_image(str(tmp_path / "density.png")) is None
    assert context.import_service.import_terrain_image(str(tmp_path / "terrain.png")) is None

    project = context.project
    project.land_territory_density, project.oceanic_territory_density = 60, 8
    project.land_province_density, project.oceanic_province_density = 700, 80
    project.jagged_style = config.JAGGED_STYLE_SINGLE_OCTAVE

    generate_territory_map(context, ProgressController("territories"))
    generate_province_map(context, ProgressController("provinces"))

    provinces = np.array(project.province_image.convert("RGB"))
    colours = np.unique(provinces.reshape(-1, 3), axis=0)
    assert len(colours) > 500

    sea = extract_masks(project).sea_mask
    land_masses, _ = ndlabel(~sea)
    ocean_colours = {
        (d.R, d.G, d.B) for d in project.province_data if d.province_type.value == "ocean"
    }
    # Which land provinces sit on each landmass (lake provinces on an island
    # and a stray coastal pixel of the sea do not make it shared).
    land_index = np.array(
        [d._pmap_index for d in project.province_data if d.province_type.value == "land"],
        dtype=np.int64,
    )
    pmap = project.province_pmap
    on_land = ~sea & np.isin(pmap, land_index)
    owners = np.unique(np.stack([land_masses[on_land], pmap[on_land]], axis=1), axis=0)
    owners_per_landmass = np.bincount(owners[:, 0], minlength=int(land_masses.max()) + 1)

    split = []
    island_groups = 0
    for colour in colours:
        key = tuple(int(channel) for channel in colour)
        pieces, n = ndlabel(np.all(provinces == colour, axis=2))
        if n <= 1:
            continue
        if key in ocean_colours:
            split.append(key)
            continue
        # One piece per landmass, and at most one of them on a landmass that
        # other provinces share: everything else must be a whole island.
        seen = set()
        shared_pieces = 0
        for piece in range(1, n + 1):
            zone = int(np.bincount(land_masses[pieces == piece]).argmax())
            if zone == 0 or owners_per_landmass[zone] > 1:
                shared_pieces += 1
            if zone in seen or shared_pieces > 1:
                split.append(key)
                break
            seen.add(zone)
        else:
            island_groups += 1
    assert not split, f"{len(split)} of {len(colours)} provinces are split"
    assert island_groups > 0, "small islands should be grouped into shared provinces"
    # A warp that crosses the coastline leaves a pixel or two on the other
    # side, so the check is aggregate: next to nothing lands on the wrong side.
    sea_in_land = 0
    land_in_sea = 0
    for colour in colours:
        key = tuple(int(channel) for channel in colour)
        pixels = np.all(provinces == colour, axis=2)
        if key in ocean_colours:
            land_in_sea += int((pixels & ~sea).sum())
        else:
            sea_in_land += int((pixels & sea).sum())
    assert sea_in_land <= 0.01 * int((~sea).sum()), "land provinces leak into the sea"
    assert land_in_sea <= 0.01 * int(sea.sum()), "ocean provinces leak onto the land"
