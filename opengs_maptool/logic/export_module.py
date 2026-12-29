from __future__ import annotations
from PIL import Image
from numpy.typing import NDArray
import json
import csv
import cv2
import svgwrite
import numpy as np
import yaml
import xml.etree.ElementTree as ET
from xml.dom import minidom
from typing import Any, Callable
from enum import Enum
from opengs_maptool.models.project import Project
import opengs_maptool.logic.datastructure as ds
import opengs_maptool.config as config
from opengs_maptool.logic.georef import fit_globe_bounds, pixel_to_lon_lat
from opengs_maptool.logic.utils import region_pmap_from_image, region_windows
from scipy.ndimage import label as ndlabel
from opengs_maptool.services.logging_service import LOGGING_SERVICE


def export_image(
        path: str, image: Image.Image,
        data: list[ds.RegionMetadata] | None = None,
        raise_on_error: bool = False,
    ) -> None:
    """Export an image to the specified file path."""
    if not image or not path:
        return

    try:
        ext = path.lower().rsplit('.', 1)[-1]
        if ext == "svg":
            if data is not None:
                try:
                    _export_svg(path, image, data)
                except Exception as error:
                    LOGGING_SERVICE.loggers.export.send(f"Error exporting SVG image: {error}")
                    if raise_on_error:
                        raise
            else:
                message = f"Data is required for SVG image export, but none is provided for {path}"
                LOGGING_SERVICE.loggers.export.send(message)
                if raise_on_error:
                    raise ValueError(message)
        else:
            # Remove the alpha channel for JPEG image export
            if ext in ("jpg", "jpeg"):
                background = Image.new('RGB', image.size, (255, 255, 255))
                background.paste(image, mask=image.split()[3]) 
                """ TODO: fix this error (happens on jpg export of province image)
                background.paste(image, mask=image.split()[3])
                                                ~~~~~~~~~~~~~^^^
                IndexError: tuple index out of range
                """
                image = background
            
            image.save(path)
        
    except Exception as error:
        LOGGING_SERVICE.loggers.export.send(f"Error saving image: {error}")
        if raise_on_error:
            raise



FORMAT_ALIASES = {
    "yml": "yaml"
}

class ExportFormat(Enum):
    JSON = "json"
    CSV = "csv"
    YAML = "yaml"
    XML = "xml"

    @classmethod
    def get_by_path(cls, path: str, raise_on_unknown: bool = False) -> ExportFormat:
        """Return the export format corresponding to the file extension."""
        suffix = path.rpartition(".")[2].lower()
        if suffix in FORMAT_ALIASES:
            suffix = FORMAT_ALIASES[suffix]

        try:
            return cls(suffix) # use the Enum constructor to get the corresponding enum
        except ValueError as error:
            if raise_on_unknown:
                raise ValueError(f"Please specify a valid export format (JSON, CSV, YAML, XML), invalid file extension: {path}") from error
            return cls.JSON  # default to JSON if unknown extension


def export_territory_definitions(project: Project, path: str, fmt: ExportFormat) -> None:
    """Export territory definitions to the specified path in the given format."""
    territory_data = project.territory_data
    if not territory_data:
        LOGGING_SERVICE.loggers.export.send("No territory data to export.")
        return

    data: dict[str, dict[str, Any]] = {}
    for d in territory_data:
        data[d.territory_id] = d.serialize_territory_json()

    if fmt in (ExportFormat.JSON, ExportFormat.YAML, ExportFormat.XML):
        if fmt == ExportFormat.JSON:
            _write_json(path, data)
        elif fmt == ExportFormat.YAML:
            _write_yaml(path, data)
        elif fmt == ExportFormat.XML:
            root = ET.Element("territories")

            for territory_id, info in data.items():
                territory_element = ET.SubElement(root, "territory")
                territory_element.set("id", str(territory_id))

                for key, value in info.items():
                    element = ET.SubElement(territory_element, key)
                    element.text = str(value)

            rough_xml = ET.tostring(root, encoding="unicode")
            pretty_xml = minidom.parseString(rough_xml).toprettyxml(indent="    ")

            with open(path, "w", encoding="utf-8") as f:
                f.write(pretty_xml)

    else:
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=';')
            keys = ds.RegionMetadata.TERRITORY_JSON_KEYS
            keys = ("id", *keys)

            w.writerow(keys)
            for territory_id, info in data.items():
                w.writerow(_get_csv_row_values(keys, info, id_value=territory_id, id_key="id"))


def export_territory_history(project: Project, path: str, fmt: ExportFormat) -> None:
    """Export territory history to the specified path in the given format."""
    territory_data = project.territory_data
    if not territory_data:
        LOGGING_SERVICE.loggers.export.send("No territory data to export.")
        return

    data: dict[str, dict[str, list[str]]] = {}
    for d in territory_data:
        data[d.territory_id] = {
            "provinces": d.province_ids or [],
        }

    if fmt in (ExportFormat.JSON, ExportFormat.YAML, ExportFormat.XML):
        if fmt == ExportFormat.JSON:
            _write_json(path, data)
        elif fmt == ExportFormat.YAML:
            _write_yaml(path, data)
        elif fmt == ExportFormat.XML:
            root = ET.Element("territories")

            for territory_id, info in data.items():
                territory_element = ET.SubElement(root, "territory")
                territory_element.set("id", str(territory_id))

                provinces_element = ET.SubElement(territory_element, "provinces")

                for province_id in info.get("provinces", []):
                    province_element = ET.SubElement(provinces_element, "province")
                    province_element.text = str(province_id)

            rough_xml = ET.tostring(root, encoding="unicode")
            pretty_xml = minidom.parseString(rough_xml).toprettyxml(indent="    ")

            with open(path, "w", encoding="utf-8") as f:
                f.write(pretty_xml)

    else:
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=';')
            w.writerow(["id", "provinces"])
            for territory_id, info in data.items():
                provinces = ",".join(info.get("provinces", []))
                w.writerow([territory_id, provinces])


def export_province_definitions(project: Project, path: str, fmt: ExportFormat) -> None:
    """Export province definitions to the specified path in the given format."""
    province_data = project.province_data
    if not province_data:
        LOGGING_SERVICE.loggers.export.send("No province data to export.")
        return

    has_terrain = any((d.province_terrain is not None) for d in province_data)
    adjacency = project.province_adjacency or {}

    data: dict[str, dict[str, Any]] = {}
    for d in province_data:
        entry = d.serialize_province_json(include_terrain=has_terrain)
        link = adjacency.get(d.province_id)
        if link:
            neighbours = sorted(link["neighbours"], key=lambda k: (-link["neighbours"][k], k))
            entry["neighbours"] = neighbours
            entry["border_px"] = {k: link["neighbours"][k] for k in neighbours}
            entry["coastal"] = bool(link["coastal"])
        data[d.province_id] = entry

    if fmt in (ExportFormat.JSON, ExportFormat.YAML, ExportFormat.XML):
        if fmt == ExportFormat.JSON:
            _write_json(path, data)
        elif fmt == ExportFormat.YAML:
            _write_yaml(path, data)
        elif fmt == ExportFormat.XML:
            root = ET.Element("provinces")

            for province_id, info in data.items():
                province_element = ET.SubElement(root, "province")
                province_element.set("id", str(province_id))

                for key, value in info.items():
                    element = ET.SubElement(province_element, key)
                    if isinstance(value, list):
                        value = ", ".join(str(item) for item in value)
                    elif isinstance(value, dict):
                        value = json.dumps(value)
                    element.text = str(value)

            rough_xml = ET.tostring(root, encoding="unicode")
            pretty_xml = minidom.parseString(rough_xml).toprettyxml(indent="    ")

            with open(path, "w", encoding="utf-8") as f:
                f.write(pretty_xml)

    else:
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=';')
            keys = ds.RegionMetadata.PROVINCE_JSON_KEYS_WITH_TERRAIN if has_terrain else ds.RegionMetadata.PROVINCE_JSON_KEYS_WITHOUT_TERRAIN
            keys = ("id", *keys)
            if adjacency:
                # border_px is a mapping per province, which a CSV cell cannot hold
                keys = (*keys, "neighbours", "coastal")
            w.writerow(keys)

            for province_id, info in data.items():
                row = info
                if adjacency:
                    row = {**info, "neighbours": " ".join(info.get("neighbours", []))}
                w.writerow(_get_csv_row_values(keys, row, id_value=province_id, id_key="id"))

def _get_csv_row_values(keys: tuple[str, ...], data: dict[str, Any], id_value: Any, id_key: str = "id") -> list[Any]:
    values = []
    for key in keys:
        if key == id_key:
            values.append(id_value)
        else:
            values.append(data.get(key))
    return values

def _write_json(path: str, data: Any) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)


def _write_yaml(path: str, data: Any) -> None:
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, sort_keys=False)

def _export_svg(path: str, source_image: Image.Image, data: list[ds.RegionMetadata]) -> None:
    """Export an image as an SVG file. Possibly raises exceptions if the export fails."""
    w, h = source_image.size
    drawing = svgwrite.Drawing(path, size=(w, h))

    for region in data:
        # OpenCV uses BGR format
        image = cv2.cvtColor(np.array(source_image), cv2.COLOR_RGB2BGR)
        target_color = np.array([region.B, region.G, region.R], dtype=np.uint8)

        mask = cv2.inRange(image, target_color, target_color)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        for contour in contours:
            points = [(float(pt[0][0]), float(pt[0][1])) for pt in contour]

            color_hex = f"#{region.R:02x}{region.G:02x}{region.B:02x}"
            
            region_id = region.territory_id
            if region.region_level == ds.RegionLevel.PROVINCE:
                region_id = region.province_id

            drawing.add(drawing.polygon(points, fill=color_hex, stroke="none", id=region_id))

    drawing.save()


def export_border_geojson(project: Project, path: str) -> None:
    """Write the province borders as GeoJSON (RFC 7946), one MultiPolygon per province."""
    province_data = project.province_data
    if not province_data:
        LOGGING_SERVICE.loggers.export.send("No province data to export.")
        return

    pmap = project.province_pmap
    if pmap is None:
        pmap = region_pmap_from_image(project.province_image, province_data)

    _export_regions_geojson(project, path, pmap, province_data, lambda meta: {
        "id": meta.province_id,
        "territory": meta.territory_id,
        "terrain": meta.province_terrain,
        "type": meta.province_type.value if meta.province_type else None,
    })


def export_territory_border_geojson(project: Project, path: str) -> None:
    """Write the territory borders as GeoJSON (RFC 7946), one MultiPolygon per territory."""
    territory_data = project.territory_data
    if not territory_data:
        LOGGING_SERVICE.loggers.export.send("No territory data to export.")
        return

    pmap = project.territory_pmap
    if pmap is None:
        pmap = region_pmap_from_image(project.territory_image, territory_data)

    _export_regions_geojson(project, path, pmap, territory_data, lambda meta: {
        "id": meta.territory_id,
        "type": meta.territory_type.value if meta.territory_type else None,
        "provinces": list(meta.province_ids or []),
    })


def _export_regions_geojson(
        project: Project, path: str, pmap: NDArray[Any] | None, regions: list[ds.RegionMetadata],
        properties: Callable[[ds.RegionMetadata], dict[str, Any]],
    ) -> None:
    """Trace each region of a pixel map and write them as a GeoJSON FeatureCollection.

    The outlines follow the pixel edges, so neighbouring regions share exactly
    the same border, every geometry is valid (no self-intersections) and an
    enclosed region (a lake) is a hole in the region around it.

    GeoJSON coordinates are WGS84 longitude/latitude. The project's map
    location (geo_bounds, geo_projection) puts the map where it belongs on
    Earth; without one the map is scaled evenly to fit the globe, north up.
    The collection's "opengs_georeference" member records the map size, edges
    and projection, so pixel positions can be recovered.
    """
    if pmap is None:
        LOGGING_SERVICE.loggers.export.send("No pixel map to trace the borders from.")
        return

    height, width = pmap.shape
    if project.geo_bounds is not None:
        bounds, projection = tuple(project.geo_bounds), project.geo_projection
    else:
        bounds, projection = fit_globe_bounds(width, height), config.GEO_PROJECTION_EQUIRECTANGULAR
    convert = pixel_to_lon_lat(width, height, bounds, projection)

    def to_lon_lat(ring_px: list[tuple[int, int]]) -> list[list[float]]:
        # Pixel rings come out with shells clockwise and holes counterclockwise
        # as seen on screen. North-up shows the same picture, so reverse them
        # for the counterclockwise shells / clockwise holes RFC 7946 asks for.
        xy = np.array(ring_px[::-1], dtype=np.float64)
        lon, lat = convert(xy[:, 0], xy[:, 1])
        ring = np.round(np.column_stack([lon, lat]), 7).tolist()
        ring.append(ring[0])
        return ring

    windows = region_windows(pmap)
    features = []
    for meta in regions:
        window = windows.get(meta._pmap_index)
        if window is None:
            continue
        y0, y1, x0, x1 = window
        mask = pmap[y0:y1, x0:x1] == meta._pmap_index
        polygons = [
            [to_lon_lat([(x + x0, y + y0) for x, y in ring]) for ring in polygon]
            for polygon in _mask_polygons(mask)
        ]
        if not polygons:
            continue
        features.append({
            "type": "Feature",
            "properties": properties(meta),
            "geometry": {"type": "MultiPolygon", "coordinates": polygons},
        })

    collection = {
        "type": "FeatureCollection",
        "opengs_georeference": {
            "width": width, "height": height,
            "bounds": list(bounds), "projection": projection,
            "located": project.geo_bounds is not None,
        },
        "features": features,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(collection, f)


# Edge directions in pixel-corner coordinates (y down), with the pixel the edge
# belongs to on the right-hand side of travel; and that pixel's (row, col)
# offset from the edge's start corner.
_EDGE_DIRS = ((1, 0), (0, 1), (-1, 0), (0, -1))
_EDGE_INSIDE = {(1, 0): (0, 0), (0, 1): (0, -1), (-1, 0): (-1, -1), (0, -1): (-1, 0)}


def _mask_polygons(mask: NDArray[np.bool_]) -> list[list[list[tuple[int, int]]]]:
    """Trace a boolean mask into simple polygons along its pixel edges.

    Returns [[shell, hole, ...], ...] in pixel-corner coordinates (y down),
    rings unclosed and reduced to their corners; shells run clockwise and holes
    counterclockwise on screen. Pixels touching only at a corner are separate
    polygons, and a ring that would touch itself is split into a shell and a
    hole that meet at that corner, so every polygon is valid.
    """
    m = np.pad(mask, 1)
    inner = m[1:-1, 1:-1]
    starts: list[np.ndarray] = []
    dirs: list[int] = []
    # One unit edge per side of an inside pixel that faces an outside pixel.
    for k, (sides, corner) in enumerate((
        (inner & ~m[:-2, 1:-1], (0, 0)),   # top edge, left to right
        (inner & ~m[1:-1, 2:], (1, 0)),    # right edge, downwards
        (inner & ~m[2:, 1:-1], (1, 1)),    # bottom edge, right to left
        (inner & ~m[1:-1, :-2], (0, 1)),   # left edge, upwards
    )):
        r, c = np.nonzero(sides)
        starts.append(np.stack([c + corner[0], r + corner[1]], axis=1))
        dirs.extend([k] * len(r))
    if not dirs:
        return []
    start_xy = np.concatenate(starts)

    outgoing: dict[tuple[int, int], list[int]] = {}
    for i, (x, y) in enumerate(start_xy.tolist()):
        outgoing.setdefault((x, y), []).append(i)

    used = np.zeros(len(dirs), dtype=bool)
    rings: list[list[int]] = []  # each ring as a list of edge indices
    for first in range(len(dirs)):
        if used[first]:
            continue
        path: list[int] = []
        seen: dict[tuple[int, int], int] = {}
        edge = first
        while not used[edge]:
            used[edge] = True
            vertex = tuple(start_xy[edge].tolist())
            if vertex in seen:
                # The walk came back to a corner it already passed: cut that
                # loop off as its own ring so no ring ever touches itself.
                cut = seen[vertex]
                rings.append(path[cut:])
                for e in path[cut:]:
                    seen.pop(tuple(start_xy[e].tolist()), None)
                del path[cut:]
            seen[vertex] = len(path)
            path.append(edge)

            dx, dy = _EDGE_DIRS[dirs[edge]]
            end = (vertex[0] + dx, vertex[1] + dy)
            choices = [e for e in outgoing.get(end, ()) if not used[e]]
            if not choices:
                break
            if len(choices) > 1:
                # A corner where two pixels meet only diagonally: turn right,
                # keeping to the same pixel, so diagonal pixels stay apart.
                right = _EDGE_DIRS.index((-dy, dx))
                choices = [e for e in choices if dirs[e] == right] or choices
            edge = choices[0]
        if path:
            rings.append(path)

    # Each ring belongs to the 4-connected piece of the mask on its inside.
    labels, _ = ndlabel(mask)
    shells: dict[int, list[tuple[int, int]]] = {}
    holes: dict[int, list[list[tuple[int, int]]]] = {}
    for ring in rings:
        e = ring[0]
        x, y = start_xy[e].tolist()
        dr, dc = _EDGE_INSIDE[_EDGE_DIRS[dirs[e]]]
        piece = int(labels[y + dr, x + dc])
        corners = _ring_corners([tuple(start_xy[i].tolist()) for i in ring],
                                [dirs[i] for i in ring])
        area2 = sum(a[0] * b[1] - b[0] * a[1]
                    for a, b in zip(corners, corners[1:] + corners[:1]))
        if area2 > 0 and piece not in shells:
            shells[piece] = corners
        else:
            holes.setdefault(piece, []).append(corners)

    return [[shell, *holes.get(piece, [])] for piece, shell in sorted(shells.items())]


def _ring_corners(vertices: list[tuple[int, int]], dirs: list[int]) -> list[tuple[int, int]]:
    """Keep only the vertices where the ring changes direction."""
    return [v for i, v in enumerate(vertices) if dirs[i] != dirs[i - 1]]

