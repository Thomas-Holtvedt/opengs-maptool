"""A landmass keeps its pieces together.

Islands are their own landmasses: a seed on the coast must not be pulled onto
an island across the water by Lloyd relaxation, a seedless island must join one
region as a whole, and a border pixel across a narrow strait must not hand a
few pixels of one island to a region of the other shore. Boundary lines are
not water: they cut the fill mask into pieces, but those pieces belong to the
same landmass.
"""
from __future__ import annotations

from collections import Counter

import numpy as np
from scipy.ndimage import label as ndlabel

import opengs_maptool.config as config
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import NULL_PROGRESS, ProgressController
from opengs_maptool.logic import datastructure as ds
from opengs_maptool.logic.numb_gen import NumberSeries
from opengs_maptool.logic.province_generator import generate_province_map
from opengs_maptool.logic.territory_generator import generate_territory_map
from opengs_maptool.logic.utils import (
    _seed_empty_components, clear_used_colors, create_region_map,
    lloyd_relaxation, repair_cross_component_leaks,
)

from tests.logic.test_fragment_repair import EXAMPLE_INPUT, _pieces


def test_lloyd_keeps_seeds_on_their_own_landmass():
    """A coastal seed whose cell includes the island next door must not jump it."""
    mask = np.zeros((40, 80), dtype=bool)
    mask[5:35, 5:45] = True     # mainland, ends at x = 44
    mask[5:35, 46:70] = True    # island, one pixel of water between them
    seeds = [(44, 20), (10, 10), (12, 30), (68, 20)]

    relaxed = lloyd_relaxation(mask, seeds, NULL_PROGRESS, iterations=4)

    labeled, _ = ndlabel(mask)
    assert [labeled[y, x] for x, y in relaxed] == [labeled[y, x] for x, y in seeds]


def test_border_cut_pieces_are_not_extra_landmasses():
    """A boundary line through the fill mask must not add a seed."""
    join = np.zeros((30, 60), dtype=bool)
    join[5:25, 5:55] = True         # one landmass
    join[26:30, 42:50] = True       # a small island below it
    fill = join.copy()
    fill[:, 30] = False             # boundary line cuts the landmass in two
    fill[26:30, 42:50] = True
    seeds = [(10, 10), (12, 20)]

    with_join = _seed_empty_components(fill, seeds, join_mask=join)
    without_join = _seed_empty_components(fill, seeds)

    assert len(with_join) == len(seeds) + 1, "only the island gets a seed"
    assert len(without_join) == len(seeds) + 2, "both halves and the island would"
    x, y = with_join[-1]
    assert 42 <= x < 50 and 26 <= y < 30


def test_min_pixels_leaves_tiny_islands_without_a_seed():
    mask = np.zeros((40, 60), dtype=bool)
    mask[5:35, 5:35] = True         # mainland
    mask[5:8, 45:48] = True         # 9 px islet
    mask[20:30, 45:55] = True       # 100 px island
    seeds = [(10, 10), (20, 20)]

    seeded = _seed_empty_components(mask, seeds, min_pixels=50)

    assert len(seeded) == len(seeds) + 1
    x, y = seeded[-1]
    assert 45 <= x < 55 and 20 <= y < 30, "the seed goes to the big island"


def _region_map(fill, border, join, points, min_px=1):
    clear_used_colors()
    series = NumberSeries("TRT", 1, 999999)
    pmap, meta, _ = create_region_map(
        fill, border, points, 0, series, ds.RegionType.LAND,
        ds.RegionLevel.TERRITORY, NULL_PROGRESS,
        join_mask=join, min_component_seed_px=min_px,
    )
    return pmap, meta


def test_boundary_lines_do_not_add_regions():
    land = np.zeros((60, 80), dtype=bool)
    land[10:50, 10:70] = True
    boundary = np.zeros_like(land)
    boundary[:, 40] = True          # a boundary line cuts the land in two
    fill = land & ~boundary

    pmap, meta = _region_map(fill, boundary, land, 2)

    assert len(meta) == 2, "the two halves are one landmass, not two"
    assert (pmap[fill] >= 0).all()


def test_a_seedless_island_joins_one_region_as_a_whole():
    land = np.zeros((60, 80), dtype=bool)
    land[10:50, 5:45] = True        # mainland with seeds
    land[50:54, 60:72] = True       # a small island (48 px), seedless
    fill = land
    border = np.zeros_like(land)

    pmap, meta = _region_map(fill, border, land, 2, min_px=100)

    assert len(meta) == 2
    island_territories = np.unique(pmap[50:54, 60:72])
    assert len(island_territories) == 1, "the island is split between regions"
    assert island_territories[0] >= 0, "the island must be covered"


def test_repair_cross_component_leaks_moves_stray_pixels():
    pmap = np.full((40, 60), -1, np.int32)
    land = np.zeros((40, 60), dtype=bool)
    land[5:35, 5:45] = True         # mainland: region 1
    land[5:35, 50:58] = True        # island: region 2 holds most of it
    pmap[5:35, 5:45] = 1
    pmap[5:35, 50:58] = 2
    pmap[15:20, 50:53] = 1          # stray pixels of region 1 on the island

    moved = repair_cross_component_leaks(pmap, land)

    assert moved == 15
    assert (pmap[5:35, 50:58] == 2).all()
    assert (pmap[5:35, 5:45] == 1).all()


def test_repair_keeps_a_whole_island_exclave():
    pmap = np.full((40, 60), -1, np.int32)
    land = np.zeros((40, 60), dtype=bool)
    land[5:35, 5:45] = True         # mainland: region 1
    pmap[5:35, 5:45] = 1
    land[5:15, 50:58] = True        # island with no region of its own
    pmap[5:15, 50:58] = 3           # it is an exclave of region 3
    land[25:35, 50:58] = True
    pmap[25:35, 50:58] = 3

    assert repair_cross_component_leaks(pmap, land) == 0
    assert (pmap[5:15, 50:58] == 3).all()


def test_repair_keeps_an_island_shared_by_two_own_regions():
    pmap = np.full((40, 60), -1, np.int32)
    land = np.zeros((40, 60), dtype=bool)
    land[5:35, 5:45] = True
    pmap[5:35, 5:45] = 1
    land[5:35, 50:70] = True        # island big enough for two regions
    pmap[5:35, 50:60] = 2
    pmap[5:35, 60:70] = 3

    assert repair_cross_component_leaks(pmap, land) == 0
    assert (pmap[5:35, 50:60] == 2).all()
    assert (pmap[5:35, 60:70] == 3).all()


def test_territories_keep_islands_together(tmp_path):
    """Territory generation used to split islands between unrelated territories."""
    from PIL import Image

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
    land_points, sea_points = 60, 8
    project.land_territory_density, project.oceanic_territory_density = land_points, sea_points
    project.jagged_style = config.JAGGED_STYLE_SINGLE_OCTAVE

    generate_territory_map(context, ProgressController("territories"))

    masks = context.project.territory_pmap
    land_rgb = np.array(project.land_image.convert("RGB"))
    sea = np.all(land_rgb == np.array(project.ocean_color), axis=2)
    land_masses, count = ndlabel(~sea)
    sizes = np.bincount(land_masses.ravel())
    biggest = int(np.argmax(sizes[1:])) + 1

    # Boundary lines must not inflate the region count with cut-off pieces.
    assert len(project.territory_data) <= land_points + sea_points + count, (
        f"{len(project.territory_data)} territories from {land_points + sea_points} seeds"
    )

    pairs = Counter(zip(land_masses.ravel().tolist(), masks.ravel().tolist()))
    main_of = {}
    for (mass, region), px in pairs.items():
        if mass == 0 or region < 0:
            continue
        if region not in main_of or px > main_of[region][1]:
            main_of[region] = (mass, px)

    for mass in range(1, count + 1):
        on_mass = [(region, px) for (m, region), px in pairs.items() if m == mass and region >= 0]
        if not on_mass:
            continue
        owns_here = [region for region, _ in on_mass if main_of[region][0] == mass]
        if owns_here:
            stray = [region for region, _ in on_mass if main_of[region][0] != mass]
            assert not stray, f"landmass {mass} has stray pieces of other territories: {stray}"
        else:
            assert len(on_mass) == 1, f"landmass {mass} is split between exclaves: {on_mass}"


def test_closed_sea_gets_its_own_provinces(tmp_path):
    """A sea cut off by land must not end up inside a province of the open sea.

    The Caspian used to be coloured as one Mediterranean province: the sea
    territory of the open ocean reached across the land, and province seeds
    were assigned over that territory's whole window regardless of the water
    in between.
    """
    from PIL import Image

    context = ApplicationContext()
    project = context.project
    ocean = tuple(project.ocean_color)
    land = tuple(project.land_color)
    height, width = 300, 420
    yy, xx = np.mgrid[0:height, 0:width]
    img = np.empty((height, width, 3), np.uint8)
    img[:] = land
    img[:, :80] = ocean
    closed = ((xx - 270) / 70.0) ** 2 + ((yy - 150) / 55.0) ** 2 <= 1
    img[closed] = ocean

    Image.fromarray(img).save(tmp_path / "land.png")
    Image.fromarray(np.full((height, width, 3), 255, np.uint8)).save(tmp_path / "density.png")
    Image.fromarray(np.full((height, width, 3), 255, np.uint8)).save(tmp_path / "boundary.png")
    Image.fromarray(np.full((height, width, 3), (255, 129, 66), np.uint8)).save(tmp_path / "terrain.png")
    assert context.import_service.import_land_image(str(tmp_path / "land.png")) is None
    assert context.import_service.import_density_image(str(tmp_path / "density.png")) is None
    assert context.import_service.import_boundary_image(str(tmp_path / "boundary.png")) is None
    assert context.import_service.import_terrain_image(str(tmp_path / "terrain.png")) is None

    project.land_territory_density, project.oceanic_territory_density = 30, 6
    project.land_province_density, project.oceanic_province_density = 300, 60
    generate_territory_map(context, ProgressController("territories"))
    generate_province_map(context, ProgressController("provinces"))

    sea = np.all(img == np.array(ocean), axis=2)
    sea_parts, sea_parts_n = ndlabel(sea)
    assert sea_parts_n == 2, "the map should have an open ocean and one closed sea"

    image = np.array(project.province_image.convert("RGB"))
    provinces = np.unique(image.reshape(-1, 3), axis=0)
    split = [
        tuple(c) for c in provinces
        if _pieces(np.all(image == c, axis=2)) > 1
    ]
    assert not split, f"{len(split)} provinces are split"
    spanning = [
        tuple(c) for c in provinces
        if len(set(sea_parts[np.all(image == c, axis=2)].tolist()) - {0}) > 1
    ]
    assert not spanning, f"provinces span an open ocean and a closed sea: {spanning}"

    closed_sea_colours = np.unique(image[sea_parts == 2], axis=0)
    assert len(closed_sea_colours) >= 1
    for colour in closed_sea_colours:
        assert not np.all(image[sea_parts == 1] == colour, axis=1).any(), (
            "a closed sea province also holds pixels of the open ocean"
        )


def test_an_island_split_between_two_exclaves_goes_to_one_of_them():
    """A boundary line across a small island let two regions each take a half.

    Neither has its main body on the island, so it is an exclave, and an
    exclave belongs to one region as a whole: the one holding most of it.
    """
    mask = np.zeros((20, 40), dtype=bool)
    mask[2:18, 2:12] = True          # landmass of region 1
    mask[2:18, 28:38] = True         # landmass of region 2
    mask[8:12, 18:24] = True         # small island between them, 24 px
    pmap = np.full(mask.shape, -1, np.int32)
    pmap[2:18, 2:12] = 1
    pmap[2:18, 28:38] = 2
    pmap[8:12, 18:21] = 1            # 12 px of the island to region 1
    pmap[8:12, 21:24] = 2            # 12 px to region 2: a tie
    pmap[8:9, 21:24] = 1             # 3 px more to region 1, it now holds most

    moved = repair_cross_component_leaks(pmap, mask)

    assert moved == 9
    assert (pmap[8:12, 18:24] == 1).all()
    assert (pmap[2:18, 28:38] == 2).all(), "region 2 keeps its own landmass"


def test_a_tied_exclave_island_goes_to_the_lowest_region():
    mask = np.zeros((20, 40), dtype=bool)
    mask[2:18, 2:12] = True
    mask[2:18, 28:38] = True
    mask[8:12, 18:24] = True
    pmap = np.full(mask.shape, -1, np.int32)
    pmap[2:18, 2:12] = 1
    pmap[2:18, 28:38] = 2
    pmap[8:12, 18:21] = 2
    pmap[8:12, 21:24] = 1

    repair_cross_component_leaks(pmap, mask)

    assert (pmap[8:12, 18:24] == 1).all()
