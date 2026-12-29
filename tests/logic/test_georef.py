"""Map location: placing the GeoJSON exports where the map lies on Earth."""
from __future__ import annotations

import json

import numpy as np
import pytest

import opengs_maptool.config as config
import opengs_maptool.logic.datastructure as ds
import opengs_maptool.services.command_core as command_core
import opengs_maptool.services.commands  # noqa: F401  (registers the commands)
from opengs_maptool.context import ApplicationContext
from opengs_maptool.logic.export_module import export_border_geojson
from opengs_maptool.logic.georef import (
    fit_globe_bounds, pixel_to_lon_lat, validate_geo_bounds,
)
from opengs_maptool.services.project_service import ProjectService

ITALY = (6.6, 36.6, 18.5, 47.1)


def test_equirectangular_corners_are_the_bounds():
    convert = pixel_to_lon_lat(200, 100, ITALY, config.GEO_PROJECTION_EQUIRECTANGULAR)

    lon, lat = convert(np.array([0, 200, 100]), np.array([0, 100, 50]))

    assert lon.tolist() == pytest.approx([6.6, 18.5, 12.55])
    assert lat.tolist() == pytest.approx([47.1, 36.6, 41.85])


def test_mercator_corners_are_the_bounds_but_latitude_is_not_linear():
    convert = pixel_to_lon_lat(200, 100, ITALY, config.GEO_PROJECTION_MERCATOR)

    lon, lat = convert(np.array([0, 200, 100]), np.array([0, 100, 50]))

    assert lon.tolist() == pytest.approx([6.6, 18.5, 12.55])
    assert lat[:2].tolist() == pytest.approx([47.1, 36.6])
    # Mercator stretches the north, so the image's middle row lies north of
    # the latitude halfway between the edges: at the Mercator midpoint.
    def merc(phi):
        return np.log(np.tan(np.pi / 4 + np.radians(phi) / 2))
    middle = np.degrees(2 * np.arctan(np.exp((merc(47.1) + merc(36.6)) / 2)) - np.pi / 2)
    assert lat[2] == pytest.approx(middle)
    assert 41.85 < lat[2] < 47.1


def test_validation():
    eq, merc = config.GEO_PROJECTION_EQUIRECTANGULAR, config.GEO_PROJECTION_MERCATOR
    assert validate_geo_bounds(ITALY, eq) is None
    assert validate_geo_bounds((-180, -90, 180, 90), eq) is None
    assert validate_geo_bounds((18.5, 36.6, 6.6, 47.1), eq)        # west east swapped
    assert validate_geo_bounds((6.6, 47.1, 18.5, 36.6), eq)        # south north swapped
    assert validate_geo_bounds((-180, -90, 180, 90), merc)         # beyond Mercator
    assert validate_geo_bounds(ITALY, "lambert")                   # unknown projection


def test_without_a_location_the_map_fits_the_globe_evenly():
    west, south, east, north = fit_globe_bounds(400, 100)
    assert (west, east) == (-180, 180)
    assert (north - south) / (east - west) == pytest.approx(100 / 400)


def _project():
    context = ApplicationContext()
    project = context.project
    pmap = np.zeros((100, 200), dtype=np.int32)
    project.province_pmap = pmap
    project.province_data = [ds.RegionMetadata(
        region_level=ds.RegionLevel.PROVINCE, R=10, G=20, B=30, x=100.0, y=50.0,
        _pmap_index=0, territory_id="TRT_1", province_id="PRV_1",
        province_type=ds.RegionType.LAND, province_terrain=None,
        territory_type=None, province_ids=None,
    )]
    return context


@pytest.mark.parametrize("projection", list(config.GEO_PROJECTION_LABELS))
def test_export_lands_inside_the_bounds(tmp_path, projection):
    context = _project()
    context.project_controller.set_geo_projection(projection)
    context.project_controller.set_geo_bounds(ITALY)
    path = tmp_path / "borders.geojson"

    export_border_geojson(context.project, str(path))

    collection = json.loads(path.read_text(encoding="utf-8"))
    ring = collection["features"][0]["geometry"]["coordinates"][0][0]
    lons, lats = [p[0] for p in ring], [p[1] for p in ring]
    assert (min(lons), min(lats), max(lons), max(lats)) == pytest.approx(ITALY)
    assert collection["opengs_georeference"] == {
        "width": 200, "height": 100, "bounds": list(ITALY),
        "projection": projection, "located": True,
    }


def test_location_is_saved_with_the_project(tmp_path):
    context = _project()
    context.project_controller.set_geo_projection(config.GEO_PROJECTION_MERCATOR)
    context.project_controller.set_geo_bounds(ITALY)
    path = tmp_path / "italy.gsmap"

    ProjectService().save(context.project, str(path))
    reopened = ProjectService().load(str(path))

    assert reopened.geo_bounds == ITALY
    assert reopened.geo_projection == config.GEO_PROJECTION_MERCATOR


def test_mercator_refuses_bounds_it_cannot_show():
    context = _project()
    context.project_controller.set_geo_bounds((-180, -90, 180, 90))

    with pytest.raises(ValueError):
        context.project_controller.set_geo_projection(config.GEO_PROJECTION_MERCATOR)
    assert context.project.geo_projection == config.GEO_PROJECTION_EQUIRECTANGULAR


def _run(context, command):
    """Parse a console command and run it synchronously (no Qt worker thread)."""
    command_id, arguments = command_core.split_command(command)
    values = command_core.deserialize_command(command_id, arguments)
    return command_core._commands[command_id][0](context, *values)


def test_location_commands_accept_negative_degrees():
    context = _project()

    response = _run(context, "project.location.set -9.5 35.9 3.3 43.8 --projection mercator")

    assert response.message_type.name == "NORMAL", response.message
    assert context.project.geo_bounds == (-9.5, 35.9, 3.3, 43.8)
    assert context.project.geo_projection == config.GEO_PROJECTION_MERCATOR

    _run(context, "project.location.clear")
    assert context.project.geo_bounds is None


def test_location_command_rejects_bad_bounds():
    context = _project()

    response = _run(context, "project.location.set 18.5 36.6 6.6 47.1")

    assert response.message_type.name == "ERROR"
    assert context.project.geo_bounds is None
