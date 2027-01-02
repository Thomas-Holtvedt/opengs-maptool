"""The region shape style option: even (default) or varied shapes."""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image
from scipy.ndimage import binary_erosion

import opengs_maptool.config as config
import opengs_maptool.services.command_core as command_core
import opengs_maptool.services.commands  # noqa: F401  (registers the commands)
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import NULL_PROGRESS, ProgressController
from opengs_maptool.logic.province_generator import generate_province_map
from opengs_maptool.logic.territory_generator import generate_territory_map
from opengs_maptool.logic.utils import assign_regions, assign_regions_geodesic
from opengs_maptool.services.project_service import ProjectService


def _run(context, command):
    command_id, arguments = command_core.split_command(command)
    values = command_core.deserialize_command(command_id, arguments)
    return command_core._commands[command_id][0](context, *values)


def test_presets():
    even = config.SHAPE_STYLE_PRESETS[config.SHAPE_STYLE_EVEN]
    varied = config.SHAPE_STYLE_PRESETS[config.SHAPE_STYLE_VARIED]

    assert even["domain_warp"] == 0.0
    assert even["size_variation"] == 0.0
    assert even["feature_line_cost"] == config.FEATURE_LINE_COST
    assert varied["domain_warp"] > 0.3
    assert varied["size_variation"] > 0.5
    assert varied["feature_line_cost"] > config.FEATURE_LINE_COST
    assert set(config.SHAPE_STYLE_LABELS) == set(config.SHAPE_STYLE_PRESETS)
    assert config.SHAPE_STYLE_DEFAULT == config.SHAPE_STYLE_EVEN


def test_project_default_and_controller():
    context = ApplicationContext()
    project = context.project

    assert project.shape_style == config.SHAPE_STYLE_DEFAULT
    context.project_controller.set_shape_style(config.SHAPE_STYLE_VARIED)
    assert project.shape_style == config.SHAPE_STYLE_VARIED

    with pytest.raises(ValueError):
        context.project_controller.set_shape_style("something-else")
    assert project.shape_style == config.SHAPE_STYLE_VARIED


def test_shape_style_command(tmp_path):
    context = ApplicationContext()

    response = _run(context, f"region.shape.set {config.SHAPE_STYLE_VARIED}")
    assert response.message_type.name == "NORMAL", response.message
    assert context.project.shape_style == config.SHAPE_STYLE_VARIED

    response = _run(context, "region.shape.set squiggly")
    assert response.message_type.name == "ERROR"
    assert context.project.shape_style == config.SHAPE_STYLE_VARIED

    path = tmp_path / "shapes.gsmap"
    ProjectService().save(context.project, str(path))
    reopened = ProjectService().load(str(path))
    assert reopened.shape_style == config.SHAPE_STYLE_VARIED


def test_varied_geodesic_shapes_are_unequal_and_still_reproducible():
    mask = np.zeros((170, 230), dtype=bool)
    mask[5:165, 5:225] = True
    rng = np.random.default_rng(11)
    seeds = [(int(x), int(y)) for x, y in zip(rng.integers(10, 220, 30), rng.integers(10, 160, 30))]
    cost = np.zeros(mask.shape, np.uint8)
    varied = config.SHAPE_STYLE_PRESETS[config.SHAPE_STYLE_VARIED]

    def grow(**kw):
        return assign_regions_geodesic(
            mask, seeds, 0, cost, NULL_PROGRESS, rng_seed=7, **kw,
        )

    even_map = grow()
    varied_map = grow(domain_warp=varied["domain_warp"], size_variation=varied["size_variation"])
    again = grow(domain_warp=varied["domain_warp"], size_variation=varied["size_variation"])
    assert np.array_equal(varied_map, again), "varied shapes must follow PROJECT_SEED"

    def size_spread(pmap):
        areas = [int((pmap == i).sum()) for i in np.unique(pmap[pmap >= 0])]
        return max(areas) / max(1, min(areas))

    def compactness(pmap):
        values = []
        for i in np.unique(pmap[pmap >= 0]):
            sub = pmap == i
            a = int(sub.sum())
            per = int((sub & ~binary_erosion(sub)).sum())
            if per:
                values.append(4 * np.pi * a / (per * per))
        return float(np.median(values))

    assert (even_map[mask] >= 0).all() and (varied_map[mask] >= 0).all()
    assert size_spread(varied_map) > size_spread(even_map) * 1.5
    assert compactness(varied_map) < compactness(even_map)
    assert np.count_nonzero(even_map != varied_map) > 0


def test_varied_voronoi_shapes_use_the_domain_warp():
    mask = np.zeros((120, 160), dtype=bool)
    mask[5:115, 5:155] = True
    seeds = [(int(x), int(y)) for x, y in [(20, 20), (60, 30), (110, 25), (30, 80), (85, 75), (130, 95), (45, 105), (105, 108)]]

    even_map = assign_regions(mask, seeds, 0, NULL_PROGRESS, rng_seed=7)
    warp_map = assign_regions(mask, seeds, 0, NULL_PROGRESS, rng_seed=7, domain_warp=0.4)
    again = assign_regions(mask, seeds, 0, NULL_PROGRESS, rng_seed=7, domain_warp=0.4)

    assert np.array_equal(warp_map, again)
    assert (warp_map[mask] >= 0).all()
    assert np.count_nonzero(warp_map != even_map) > 0


def test_generators_forward_the_shape_style(tmp_path, monkeypatch):
    import opengs_maptool.logic.province_generator as pg
    import opengs_maptool.logic.utils as utils

    context = ApplicationContext()
    project = context.project
    land = tuple(project.land_color)
    height, width = 96, 128
    img = np.empty((height, width, 3), np.uint8)
    img[:] = land
    Image.fromarray(img).save(tmp_path / "land.png")
    Image.fromarray(np.full((height, width, 3), 255, np.uint8)).save(tmp_path / "boundary.png")
    Image.fromarray(np.full((height, width, 3), 255, np.uint8)).save(tmp_path / "density.png")
    terrain = np.empty((height, width, 3), np.uint8)
    plains = project.land_terrains["plains"]
    mountain = project.land_terrains["mountain"]
    terrain[:, : width // 2] = plains
    terrain[:, width // 2:] = mountain
    Image.fromarray(terrain).save(tmp_path / "terrain.png")
    assert context.import_service.import_land_image(str(tmp_path / "land.png")) is None
    assert context.import_service.import_boundary_image(str(tmp_path / "boundary.png")) is None
    assert context.import_service.import_density_image(str(tmp_path / "density.png")) is None
    assert context.import_service.import_terrain_image(str(tmp_path / "terrain.png")) is None
    project.land_territory_density, project.oceanic_territory_density = 6, 0
    project.land_province_density, project.oceanic_province_density = 24, 0
    # This test watches the geodesic growth path; the default is voronoi.
    context.project_controller.set_region_growth(config.REGION_GROWTH_GEODESIC)

    seen = {"warp": [], "size": [], "feature": []}
    real_geodesic = utils.assign_regions_geodesic

    def spy_geodesic(*args, **kwargs):
        seen["warp"].append(kwargs.get("domain_warp"))
        seen["size"].append(kwargs.get("size_variation"))
        return real_geodesic(*args, **kwargs)

    real_cost = pg.terrain_cost_image

    def spy_cost(*args, **kwargs):
        if len(args) >= 4:
            seen["feature"].append(args[3])
        else:
            seen["feature"].append(kwargs.get("feature_line_cost"))
        return real_cost(*args, **kwargs)

    monkeypatch.setattr(utils, "assign_regions_geodesic", spy_geodesic)
    monkeypatch.setattr(pg, "terrain_cost_image", spy_cost)

    for style in (config.SHAPE_STYLE_EVEN, config.SHAPE_STYLE_VARIED):
        seen["warp"].clear(); seen["size"].clear(); seen["feature"].clear()
        context.project_controller.set_shape_style(style)
        preset = config.SHAPE_STYLE_PRESETS[style]
        generate_territory_map(context, ProgressController("t"))
        generate_province_map(context, ProgressController("p"))
        assert seen["warp"] and all(v == preset["domain_warp"] for v in seen["warp"])
        assert seen["size"] and all(v == preset["size_variation"] for v in seen["size"])
        assert seen["feature"] and all(v == preset["feature_line_cost"] for v in seen["feature"])
