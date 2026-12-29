"""Where the map lies on Earth: pixel <-> longitude/latitude for the GeoJSON exports.

A map image has no coordinates of its own. The project can say which longitude
and latitude its edges are at (geo_bounds) and how the image is projected
(geo_projection); without that, exports scale the map evenly to fit the whole
globe so the shapes are at least viewable.
"""
from __future__ import annotations

import math
from typing import Callable

import numpy as np

import opengs_maptool.config as config

GeoBounds = tuple[float, float, float, float]  # west, south, east, north (degrees)


def validate_geo_bounds(bounds: GeoBounds, projection: str) -> str | None:
    """Return why the bounds cannot be used, or None when they are fine."""
    if projection not in config.GEO_PROJECTION_LABELS:
        return f"Unknown projection '{projection}'. Use one of: {', '.join(config.GEO_PROJECTION_LABELS)}."
    west, south, east, north = bounds
    if not all(math.isfinite(v) for v in bounds):
        return "The map edges must be numbers."
    if not (-180 <= west < east <= 180):
        return "West must be smaller than east, both between -180 and 180."
    limit = config.MERCATOR_MAX_LATITUDE if projection == config.GEO_PROJECTION_MERCATOR else 90.0
    if not (-limit <= south < north <= limit):
        return f"South must be smaller than north, both between -{limit:g} and {limit:g}."
    return None


def fit_globe_bounds(width: int, height: int) -> GeoBounds:
    """Bounds for a map without a location: scaled evenly to fit the globe, centred."""
    degrees_per_pixel = min(360.0 / width, 180.0 / height)
    half_w, half_h = width * degrees_per_pixel / 2, height * degrees_per_pixel / 2
    return (-half_w, -half_h, half_w, half_h)


def _mercator_y(lat: float | np.ndarray) -> float | np.ndarray:
    return np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def _mercator_lat(y: float | np.ndarray) -> float | np.ndarray:
    return np.degrees(2 * np.arctan(np.exp(y)) - np.pi / 2)


def pixel_to_lon_lat(
        width: int, height: int, bounds: GeoBounds, projection: str,
    ) -> Callable[[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]:
    """Map pixel-corner coordinates (x right, y down) to longitude/latitude.

    Pixel (0, 0) is the north-west corner of the map and (width, height) the
    south-east one. Longitude is linear across the image in both projections;
    latitude is linear for equirectangular and follows Web Mercator otherwise.
    """
    west, south, east, north = bounds
    lon_per_px = (east - west) / width

    if projection == config.GEO_PROJECTION_MERCATOR:
        y_north, y_south = _mercator_y(north), _mercator_y(south)

        def convert(x, y):
            lon = west + np.asarray(x, dtype=np.float64) * lon_per_px
            merc = y_north - np.asarray(y, dtype=np.float64) / height * (y_north - y_south)
            return lon, _mercator_lat(merc)
    else:
        lat_per_px = (north - south) / height

        def convert(x, y):
            lon = west + np.asarray(x, dtype=np.float64) * lon_per_px
            lat = north - np.asarray(y, dtype=np.float64) * lat_per_px
            return lon, lat

    return convert
