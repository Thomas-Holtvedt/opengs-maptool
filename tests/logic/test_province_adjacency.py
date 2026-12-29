"""Province border graph and the exports built on it.

region_border_lengths / province_adjacency describe which provinces touch and
how much border they share, which the province definitions export and the
GeoJSON border export both use.
"""
from __future__ import annotations

import json

import numpy as np
import pytest
from PIL import Image
from scipy.ndimage import binary_dilation

import opengs_maptool.config as config
import opengs_maptool.logic.datastructure as ds
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.progress_controller import ProgressController
from opengs_maptool.logic.export_module import (
    ExportFormat, export_border_geojson, export_province_definitions,
)
from opengs_maptool.logic.province_generator import generate_province_map
from opengs_maptool.logic.territory_generator import generate_territory_map
from opengs_maptool.logic.utils import province_adjacency, region_border_lengths


def test_border_lengths_counts_left_right_neighbours():
    pmap = np.array([[1, 1, 2, 2]] * 4, dtype=np.int32)

    assert region_border_lengths(pmap) == {(1, 2): 4}


def test_border_lengths_counts_top_bottom_neighbours():
    """A pair that only meets horizontally used to be dropped entirely."""
    pmap = np.array([[1] * 4, [1] * 4, [2] * 4, [2] * 4], dtype=np.int32)

    assert region_border_lengths(pmap) == {(1, 2): 4}


def test_border_lengths_ignores_diagonal_touches():
    pmap = np.array([
        [1, -1],
        [-1, 2],
    ], dtype=np.int32)

    assert region_border_lengths(pmap) == {}


def test_adjacency_is_symmetric_and_flags_the_coast():
    # 1 | 2 side by side, with a sea column on the left of province 1
    pmap = np.array([
        [0, 1, 1, 2, 2],
        [0, 1, 1, 2, 2],
        [0, 1, 1, 2, 2],
    ], dtype=np.int32)
    land = pmap > 0
    ids = {1: "P1", 2: "P2"}

    graph = province_adjacency(pmap, ids, land)

    assert graph["P1"]["neighbours"] == {"P2": 3}
    assert graph["P2"]["neighbours"] == {"P1": 3}
    assert graph["P1"]["coastal"] is True, "province 1 touches the sea column"
    assert graph["P2"]["coastal"] is False


def test_adjacency_without_a_land_mask_has_no_coasts():
    pmap = np.array([[1, 1, 2, 2]] * 2, dtype=np.int32)

    graph = province_adjacency(pmap, {1: "P1", 2: "P2"})

    assert all(not entry["coastal"] for entry in graph.values())


def _project_with_two_provinces():
    context = ApplicationContext()
    project = context.project

    pmap = np.zeros((20, 30), dtype=np.int32)
    pmap[:, :16] = 1
    pmap[:, 16:] = 2
    project.province_pmap = pmap

    image = np.zeros((20, 30, 3), np.uint8)
    image[:, :16] = (10, 20, 30)
    image[:, 16:] = (200, 100, 50)
    project.province_image = Image.fromarray(image)

    project.province_data = [
        ds.RegionMetadata(
            region_level=ds.RegionLevel.PROVINCE, R=10, G=20, B=30, x=8.0, y=10.0,
            _pmap_index=1, territory_id="TRT_1", province_id="PRV_1",
            province_type=ds.RegionType.LAND, province_terrain="plains",
            territory_type=None, province_ids=None,
        ),
        ds.RegionMetadata(
            region_level=ds.RegionLevel.PROVINCE, R=200, G=100, B=50, x=23.0, y=10.0,
            _pmap_index=2, territory_id="TRT_1", province_id="PRV_2",
            province_type=ds.RegionType.LAND, province_terrain="hills",
            territory_type=None, province_ids=None,
        ),
    ]
    project.province_adjacency = province_adjacency(pmap, {1: "PRV_1", 2: "PRV_2"})
    return project


def test_province_definitions_carry_neighbours(tmp_path):
    project = _project_with_two_provinces()
    path = tmp_path / "provinces.json"

    export_province_definitions(project, str(path), ExportFormat.JSON)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["PRV_1"]["neighbours"] == ["PRV_2"]
    assert data["PRV_1"]["border_px"] == {"PRV_2": 20}
    assert data["PRV_1"]["coastal"] is False


def test_province_definitions_csv_keeps_neighbours_readable(tmp_path):
    project = _project_with_two_provinces()
    path = tmp_path / "provinces.csv"

    export_province_definitions(project, str(path), ExportFormat.CSV)

    lines = path.read_text(encoding="utf-8").strip().splitlines()
    header = lines[0].split(";")
    assert "neighbours" in header and "coastal" in header
    row = dict(zip(header, lines[1].split(";")))
    assert row["neighbours"] == "PRV_2"


def test_province_definitions_without_adjacency_are_unchanged(tmp_path):
    project = _project_with_two_provinces()
    project.province_adjacency = None
    path = tmp_path / "provinces.json"

    export_province_definitions(project, str(path), ExportFormat.JSON)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert "neighbours" not in data["PRV_1"]


def test_border_geojson_has_one_closed_polygon_per_province(tmp_path):
    project = _project_with_two_provinces()
    path = tmp_path / "borders.geojson"

    export_border_geojson(project, str(path))

    collection = json.loads(path.read_text(encoding="utf-8"))
    assert collection["type"] == "FeatureCollection"
    assert len(collection["features"]) == 2

    for feature in collection["features"]:
        assert feature["geometry"]["type"] == "MultiPolygon"
        assert feature["properties"]["id"] in ("PRV_1", "PRV_2")
        assert feature["properties"]["terrain"] in ("plains", "hills")
        for polygon in feature["geometry"]["coordinates"]:
            ring = polygon[0]
            assert ring[0] == ring[-1], "ring must be closed"
            xs = [p[0] for p in ring]
            ys = [p[1] for p in ring]
            assert min(xs) >= 0 and max(xs) <= 30
            assert min(ys) >= 0 and max(ys) <= 20


def test_border_geojson_falls_back_to_the_province_image(tmp_path):
    """A project loaded from disk has no pixel map in memory, only the image."""
    project = _project_with_two_provinces()
    project.province_pmap = None
    path = tmp_path / "borders.geojson"

    export_border_geojson(project, str(path))

    collection = json.loads(path.read_text(encoding="utf-8"))
    assert len(collection["features"]) == 2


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


def test_generation_stores_the_border_graph(tmp_path):
    _write_inputs(tmp_path)
    context = ApplicationContext()
    assert context.import_service.import_land_image(str(tmp_path / "land.png")) is None
    assert context.import_service.import_boundary_image(str(tmp_path / "boundary.png")) is None
    assert context.import_service.import_density_image(str(tmp_path / "density.png")) is None
    assert context.import_service.import_terrain_image(str(tmp_path / "terrain.png")) is None

    project = context.project
    project.land_territory_density, project.oceanic_territory_density = 10, 4
    project.land_province_density, project.oceanic_province_density = 70, 20
    generate_territory_map(context, ProgressController("territories"))
    generate_province_map(context, ProgressController("provinces"))

    graph = project.province_adjacency
    assert graph, "province generation must store the border graph"
    assert set(graph) == {d.province_id for d in project.province_data}

    for province_id, entry in graph.items():
        assert entry["neighbours"], f"{province_id} has no neighbours"
        for other, px in entry["neighbours"].items():
            assert graph[other]["neighbours"][province_id] == px, "border length must match both ways"
            assert px > 0

    assert any(entry["coastal"] for entry in graph.values()), "the land is surrounded by sea"


def test_border_geojson_keeps_tiny_sliver_provinces(tmp_path):
    """A one-pixel province simplifies to nothing; it must still be in the file."""
    project = _project_with_two_provinces()
    project.province_pmap[0, 0] = 3
    project.province_data.append(
        ds.RegionMetadata(
            region_level=ds.RegionLevel.PROVINCE, R=1, G=2, B=3, x=0.0, y=0.0,
            _pmap_index=3, territory_id="TRT_1", province_id="PRV_3",
            province_type=ds.RegionType.LAND, province_terrain="plains",
            territory_type=None, province_ids=None,
        )
    )
    path = tmp_path / "borders.geojson"

    export_border_geojson(project, str(path))

    collection = json.loads(path.read_text(encoding="utf-8"))
    ids = {feature["properties"]["id"] for feature in collection["features"]}
    assert ids == {"PRV_1", "PRV_2", "PRV_3"}
    for feature in collection["features"]:
        ring = feature["geometry"]["coordinates"][0][0]
        assert ring[0] == ring[-1]
        assert len(ring) >= 4
