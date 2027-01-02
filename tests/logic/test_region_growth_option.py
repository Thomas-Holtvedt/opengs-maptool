"""The region growth option: geodesic (default here) or classic voronoi."""
from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

import opengs_maptool.config as config
import opengs_maptool.services.command_core as command_core
import opengs_maptool.services.commands  # noqa: F401  (registers the commands)
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import ProgressController
from opengs_maptool.logic.province_generator import generate_province_map
from opengs_maptool.logic.territory_generator import generate_territory_map
from opengs_maptool.services.project_service import ProjectService


def _run(context, command):
    command_id, arguments = command_core.split_command(command)
    values = command_core.deserialize_command(command_id, arguments)
    return command_core._commands[command_id][0](context, *values)


def test_growth_options_beside_the_classic_one():
    assert set(config.REGION_GROWTH_LABELS) == {
        config.REGION_GROWTH_GEODESIC, config.REGION_GROWTH_VORONOI,
    }
    assert config.REGION_GROWTH_DEFAULT == config.REGION_GROWTH_VORONOI
    assert "classic" in config.REGION_GROWTH_LABELS[config.REGION_GROWTH_VORONOI].lower()


def test_project_default_and_controller():
    context = ApplicationContext()
    project = context.project

    assert project.region_growth == config.REGION_GROWTH_DEFAULT
    context.project_controller.set_region_growth(config.REGION_GROWTH_VORONOI)
    assert project.region_growth == config.REGION_GROWTH_VORONOI

    with pytest.raises(ValueError):
        context.project_controller.set_region_growth("something-else")
    assert project.region_growth == config.REGION_GROWTH_VORONOI


def test_growth_command_and_saving(tmp_path):
    context = ApplicationContext()

    response = _run(context, f"region.growth.set {config.REGION_GROWTH_VORONOI}")
    assert response.message_type.name == "NORMAL", response.message
    assert context.project.region_growth == config.REGION_GROWTH_VORONOI

    response = _run(context, "region.growth.set sideways")
    assert response.message_type.name == "ERROR"
    assert context.project.region_growth == config.REGION_GROWTH_VORONOI

    path = tmp_path / "growth.gsmap"
    ProjectService().save(context.project, str(path))
    reopened = ProjectService().load(str(path))
    assert reopened.region_growth == config.REGION_GROWTH_VORONOI


def _small_project(tmp_path):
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
    terrain[:, : width // 2] = project.land_terrains["plains"]
    terrain[:, width // 2:] = project.land_terrains["mountain"]
    Image.fromarray(terrain).save(tmp_path / "terrain.png")
    assert context.import_service.import_land_image(str(tmp_path / "land.png")) is None
    assert context.import_service.import_boundary_image(str(tmp_path / "boundary.png")) is None
    assert context.import_service.import_density_image(str(tmp_path / "density.png")) is None
    assert context.import_service.import_terrain_image(str(tmp_path / "terrain.png")) is None
    project.land_territory_density, project.oceanic_territory_density = 6, 0
    project.land_province_density, project.oceanic_province_density = 24, 0
    return context


def test_generators_follow_the_growth_option(tmp_path, monkeypatch):
    import opengs_maptool.logic.province_generator as pg
    import opengs_maptool.logic.utils as utils

    context = _small_project(tmp_path)
    calls = {"geodesic": 0, "voronoi": 0, "cost_image": 0}
    real_geodesic = utils.assign_regions_geodesic
    real_voronoi = utils.assign_regions
    real_cost = pg.terrain_cost_image

    def geodesic(*args, **kwargs):
        calls["geodesic"] += 1
        return real_geodesic(*args, **kwargs)

    def voronoi(*args, **kwargs):
        calls["voronoi"] += 1
        return real_voronoi(*args, **kwargs)

    def cost_image(*args, **kwargs):
        calls["cost_image"] += 1
        return real_cost(*args, **kwargs)

    monkeypatch.setattr(utils, "assign_regions_geodesic", geodesic)
    monkeypatch.setattr(utils, "assign_regions", voronoi)
    monkeypatch.setattr(pg, "terrain_cost_image", cost_image)

    context.project.region_growth = config.REGION_GROWTH_GEODESIC
    generate_territory_map(context, ProgressController("t"))
    generate_province_map(context, ProgressController("p"))
    assert calls["geodesic"] > 0, "geodesic mode must use the cost-field growth"
    assert calls["cost_image"] == 1

    calls.update(geodesic=0, voronoi=0, cost_image=0)
    context.project.region_growth = config.REGION_GROWTH_VORONOI
    generate_territory_map(context, ProgressController("t"))
    generate_province_map(context, ProgressController("p"))
    assert calls["geodesic"] == 0, "classic mode must not run the geodesic growth"
    assert calls["voronoi"] > 0
    assert calls["cost_image"] == 0, "classic mode does not need the terrain cost image"
