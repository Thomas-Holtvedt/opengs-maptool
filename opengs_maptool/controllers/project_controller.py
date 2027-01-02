from __future__ import annotations
from typing import TYPE_CHECKING, Any, Callable
if TYPE_CHECKING:
    from opengs_maptool.context import ApplicationContext

import copy
from enum import Enum, auto
from PyQt6.QtCore import QObject, pyqtSignal
from opengs_maptool.controllers.progress_controller import NULL_PROGRESS, ProgressController
from opengs_maptool.controllers.task_controller import ThreadSlotOccupiedError, ThreadTask, ThreadTaskSlot
from opengs_maptool.models.project import Project
from opengs_maptool.services.project_service import ProjectService
from opengs_maptool.logic import datastructure as ds
import opengs_maptool.config as config


class ProjectAttribute(Enum):
    """
    Enum representing the various attributes of a project.
    The attribute names have to match the project attributes exactly.
    """
    # Project description
    name = auto()
    editor_version = auto()
    description = auto()
    author = auto()

    # Images of the maps
    land_image = auto()
    boundary_image = auto()
    density_image = auto()
    terrain_image = auto()
    territory_image = auto()
    province_image = auto()

    # Data of the maps
    territory_data = auto()
    province_data = auto()

    # Metadata of the maps
    territory_pmap = auto()
    cached_masks = auto()

    # Project settings
    land_color = auto()
    ocean_color = auto()
    lake_color = auto()

    # Generation options
    land_territory_density = auto()
    oceanic_territory_density = auto()
    territory_density_strength = auto()
    territory_jagged_land_amplitude = auto()
    territory_jagged_ocean_amplitude = auto()
    territory_exclude_ocean = auto()

    land_province_density = auto()
    oceanic_province_density = auto()
    province_density_strength = auto()
    province_jagged_land_amplitude = auto()
    min_province_px = auto()
    geo_bounds = auto()
    geo_projection = auto()
    jagged_style = auto()
    shape_style = auto()
    region_growth = auto()
    province_jagged_ocean_amplitude = auto()
    province_exclude_ocean = auto()

class ProjectFileError(Exception):
    """Raised when a project file cannot be opened."""

def _snapshot(project: Project) -> Project:
    """Copy what can be changed in place while the project is being saved.

    Images and pixel maps are only ever replaced as a whole, so they are shared.
    """
    snapshot = copy.copy(project)
    for attribute in ("land_terrains", "naval_terrains", "lake_terrains"):
        setattr(snapshot, attribute, dict(getattr(project, attribute)))
    # Province generation assigns new province_ids lists to the territories.
    for attribute in ("territory_data", "province_data"):
        data = getattr(project, attribute)
        if data is not None:
            setattr(snapshot, attribute, [copy.copy(region) for region in data])
    return snapshot

class ProjectController(QObject):
    """Coordinate project lifecycle actions between UI context and project service."""

    project_was_modified = pyqtSignal(ProjectAttribute)

    def __init__(self, context: ApplicationContext, project_service: ProjectService):
        super().__init__()
        self._context = context
        self._project_service = project_service


    def create_project(self) -> Project:
        # TODO: fix bug: last save path is not reset after new project creation
        project = self._project_service.create()
        self._context.project = project
        for attribute in ProjectAttribute:
            self._notify_project_modified(attribute)
        return project


    def load_project(self, path: str, progress_controller: ProgressController = NULL_PROGRESS) -> Project:
        try:
            project = self._project_service.load(path, progress_controller)
        except Exception as error:
            raise ProjectFileError(f"Cannot open this file, possibly because of an incompatible format: {error}") from error
        self._context.project = project
        for attribute in ProjectAttribute:
            self._notify_project_modified(attribute, set_modified=False) # don't accidentally mark as modified
        return project


    def save_project(self, path: str, progress_controller: ProgressController = NULL_PROGRESS) -> None:
        project = self._context.project
        was_modified = project.modified
        # The project can be edited while it is being saved. Reset the flag before
        # copying, so an edit from here on counts as an unsaved change.
        project.modified = False
        try:
            self._project_service.save(_snapshot(project), path, progress_controller)
        except BaseException: # includes TaskCancelledInterrupt
            project.modified = project.modified or was_modified
            raise
        project.file_path = path


    def start_loading(self, path: str, before_start_callback: Callable[[ThreadTask], None] | None = None) -> None:
        """
        Load a project in a background task. The current project stays until loading succeeded.
        Raises:
            ThreadSlotOccupiedError: If a project is already being loaded or saved.
        """
        self._start_file_task(
            self.load_project, "Opening project", ThreadTaskSlot.load_project, path, before_start_callback)


    def start_saving(self, path: str, before_start_callback: Callable[[ThreadTask], None] | None = None) -> None:
        """
        Save the current project in a background task.
        Raises:
            ThreadSlotOccupiedError: If a project is already being loaded or saved.
        """
        self._start_file_task(
            self.save_project, "Saving project", ThreadTaskSlot.save_project, path, before_start_callback)


    def is_file_task_running(self) -> bool:
        """True while a project is being loaded or saved."""
        return any(
            self._context.task_controller.is_thread_slot_occupied(slot)
            for slot in (ThreadTaskSlot.load_project, ThreadTaskSlot.save_project)
        )


    def _start_file_task(
            self, function: Callable[..., Any], title: str, slot: ThreadTaskSlot, path: str,
            before_start_callback: Callable[[ThreadTask], None] | None,
        ) -> None:
        if self.is_file_task_running():
            raise ThreadSlotOccupiedError("A project is already being opened or saved.")
        self._context.task_controller.start_task(
            function=function,
            title=title,
            slot=slot,
            provide_progress_controller=True,
            pos_args=[path],
            kw_args={},
            before_start_callback=before_start_callback,
        )


    def get_project(self) -> Project:
        return self._context.project


    def is_project_modified(self) -> bool:
        return self._context.project.modified


    def _notify_project_modified(self, attribute: ProjectAttribute, set_modified: bool = True) -> None:
        if set_modified:
            self._context.project.modified = True
        self.project_was_modified.emit(attribute)


    # --- Project metadata setters ------------------------------------

    def set_project_name(self, name: str) -> None:
        if name != self._context.project.name:
            self._context.project.name = name
            self._notify_project_modified(ProjectAttribute.name)


    def set_editor_version(self, version: str) -> None:
        if version != self._context.project.editor_version:
            self._context.project.editor_version = version
            self._notify_project_modified(ProjectAttribute.editor_version)


    def set_project_description(self, description: str | None) -> None:
        if (description or None) != (self._context.project.description or None):
            self._context.project.description = description or None
            self._notify_project_modified(ProjectAttribute.description)


    def set_project_author(self, author: str | None) -> None:
        if (author or None) != (self._context.project.author or None):
            self._context.project.author = author or None
            self._notify_project_modified(ProjectAttribute.author)


    # --- Image setters -------------------------------------------------

    def set_land_image(self, image: ds.LandImage | None) -> None:
        self._context.project.land_image = image
        self._notify_project_modified(ProjectAttribute.land_image)

    def set_boundary_image(self, image: ds.BoundaryImage | None) -> None:
        self._context.project.boundary_image = image
        self._notify_project_modified(ProjectAttribute.boundary_image)

    def set_density_image(self, image: ds.DensityImage | None) -> None:
        self._context.project.density_image = image
        self._notify_project_modified(ProjectAttribute.density_image)

    def set_terrain_image(self, image: ds.TerrainImage | None) -> None:
        self._context.project.terrain_image = image
        self._notify_project_modified(ProjectAttribute.terrain_image)

    def set_territory_image(self, image: ds.TerritoryImage | None) -> None:
        self._context.project.territory_image = image
        self._notify_project_modified(ProjectAttribute.territory_image)

    def set_province_image(self, image: ds.ProvinceImage | None) -> None:
        self._context.project.province_image = image
        self._notify_project_modified(ProjectAttribute.province_image)


    # --- Data setters --------------------------------------------------

    def set_territory_data(self, data: list[ds.RegionMetadata] | None) -> None:
        self._context.project.territory_data = data
        self._notify_project_modified(ProjectAttribute.territory_data)

    def set_province_data(self, data: list[ds.RegionMetadata] | None) -> None:
        self._context.project.province_data = data
        self._notify_project_modified(ProjectAttribute.province_data)


    # --- Map metadata setters ------------------------------------------

    def set_territory_pmap(self, pmap: ds.RegionPixelMap | None) -> None:
        self._context.project.territory_pmap = pmap
        self._notify_project_modified(ProjectAttribute.territory_pmap)

    def set_cached_masks(self, masks: ds.Masks | None) -> None:
        self._context.project.cached_masks = masks
        self._notify_project_modified(ProjectAttribute.cached_masks)

    # --- Project settings -----------------------------------------------

    def set_land_color(self, color: ds.ColorTuple) -> None:
        if color != self._context.project.land_color:
            self._context.project.land_color = color
            self._notify_project_modified(ProjectAttribute.land_color)

    def set_ocean_color(self, color: ds.ColorTuple) -> None:
        if color != self._context.project.ocean_color:
            self._context.project.ocean_color = color
            self._notify_project_modified(ProjectAttribute.ocean_color)

    def set_lake_color(self, color: ds.ColorTuple) -> None:
        if color != self._context.project.lake_color:
            self._context.project.lake_color = color
            self._notify_project_modified(ProjectAttribute.lake_color)


    # --- Color setters --------------------------------------------------

    def set_land_color(self, color: ds.ColorTuple) -> None:
        if color != self._context.project.land_color:
            self._context.project.land_color = color
            self._notify_project_modified(ProjectAttribute.land_color)

    def set_ocean_color(self, color: ds.ColorTuple) -> None:
        if color != self._context.project.ocean_color:
            self._context.project.ocean_color = color
            self._notify_project_modified(ProjectAttribute.ocean_color)

    def set_lake_color(self, color: ds.ColorTuple) -> None:
        if color != self._context.project.lake_color:
            self._context.project.lake_color = color
            self._notify_project_modified(ProjectAttribute.lake_color)


    # --- Territory generation option setters ----------------------------

    def set_land_territory_density(self, value: int | float) -> None:
        if value != self._context.project.land_territory_density:
            self._context.project.land_territory_density = value
            self._notify_project_modified(ProjectAttribute.land_territory_density)

    def set_oceanic_territory_density(self, value: int | float) -> None:
        if value != self._context.project.oceanic_territory_density:
            self._context.project.oceanic_territory_density = value
            self._notify_project_modified(ProjectAttribute.oceanic_territory_density)

    def set_territory_density_strength(self, value: int | float) -> None:
        if value != self._context.project.territory_density_strength:
            self._context.project.territory_density_strength = value
            self._notify_project_modified(ProjectAttribute.territory_density_strength)

    def set_territory_jagged_land_amplitude(self, value: int | float) -> None:
        if value != self._context.project.territory_jagged_land_amplitude:
            self._context.project.territory_jagged_land_amplitude = value
            self._notify_project_modified(ProjectAttribute.territory_jagged_land_amplitude)

    def set_territory_jagged_ocean_amplitude(self, value: int | float) -> None:
        if value != self._context.project.territory_jagged_ocean_amplitude:
            self._context.project.territory_jagged_ocean_amplitude = value
            self._notify_project_modified(ProjectAttribute.territory_jagged_ocean_amplitude)

    def set_territory_exclude_ocean(self, exclude: bool) -> None:
        if exclude != self._context.project.territory_exclude_ocean:
            self._context.project.territory_exclude_ocean = exclude
            self._notify_project_modified(ProjectAttribute.territory_exclude_ocean)


    # --- Province generation option setters -----------------------------

    def set_land_province_density(self, value: int | float) -> None:
        if value != self._context.project.land_province_density:
            self._context.project.land_province_density = value
            self._notify_project_modified(ProjectAttribute.land_province_density)

    def set_oceanic_province_density(self, value: int | float) -> None:
        if value != self._context.project.oceanic_province_density:
            self._context.project.oceanic_province_density = value
            self._notify_project_modified(ProjectAttribute.oceanic_province_density)

    def set_province_density_strength(self, value: int | float) -> None:
        if value != self._context.project.province_density_strength:
            self._context.project.province_density_strength = value
            self._notify_project_modified(ProjectAttribute.province_density_strength)

    def set_jagged_style(self, value: str) -> None:
        if value not in config.JAGGED_STYLE_LABELS:
            raise ValueError(f"Unknown border style: {value!r}")
        if value != self._context.project.jagged_style:
            self._context.project.jagged_style = value
            self._notify_project_modified(ProjectAttribute.jagged_style)

    def set_shape_style(self, value: str) -> None:
        if value not in config.SHAPE_STYLE_LABELS:
            raise ValueError(f"Unknown shape style: {value!r}")
        if value != self._context.project.shape_style:
            self._context.project.shape_style = value
            self._notify_project_modified(ProjectAttribute.shape_style)

    def set_region_growth(self, value: str) -> None:
        if value not in config.REGION_GROWTH_LABELS:
            raise ValueError(f"Unknown region growth mode: {value!r}")
        if value != self._context.project.region_growth:
            self._context.project.region_growth = value
            self._notify_project_modified(ProjectAttribute.region_growth)

    def set_geo_bounds(self, bounds: tuple[float, float, float, float] | None) -> None:
        """Set where the map lies on Earth as (west, south, east, north), or None.

        Raises ValueError when the bounds do not fit the current projection.
        """
        from opengs_maptool.logic.georef import validate_geo_bounds

        project = self._context.project
        if bounds is not None:
            bounds = tuple(float(v) for v in bounds)
            error = validate_geo_bounds(bounds, project.geo_projection)
            if error:
                raise ValueError(error)
        if bounds != project.geo_bounds:
            project.geo_bounds = bounds
            self._notify_project_modified(ProjectAttribute.geo_bounds)

    def set_geo_projection(self, projection: str) -> None:
        """Set how the map image is projected; raises ValueError if unknown or
        if the current bounds do not fit it (Web Mercator stops near +-85 degrees)."""
        from opengs_maptool.logic.georef import validate_geo_bounds

        project = self._context.project
        if projection not in config.GEO_PROJECTION_LABELS:
            raise ValueError(
                f"Unknown projection '{projection}'. Use one of: {', '.join(config.GEO_PROJECTION_LABELS)}."
            )
        if project.geo_bounds is not None:
            error = validate_geo_bounds(project.geo_bounds, projection)
            if error:
                raise ValueError(error)
        if projection != project.geo_projection:
            project.geo_projection = projection
            self._notify_project_modified(ProjectAttribute.geo_projection)

    def set_min_province_px(self, value: int | float) -> None:
        value = int(value)
        if value != self._context.project.min_province_px:
            self._context.project.min_province_px = value
            self._notify_project_modified(ProjectAttribute.min_province_px)

    def set_province_jagged_land_amplitude(self, value: int | float) -> None:
        if value != self._context.project.province_jagged_land_amplitude:
            self._context.project.province_jagged_land_amplitude = value
            self._notify_project_modified(ProjectAttribute.province_jagged_land_amplitude)

    def set_province_jagged_ocean_amplitude(self, value: int | float) -> None:
        if value != self._context.project.province_jagged_ocean_amplitude:
            self._context.project.province_jagged_ocean_amplitude = value
            self._notify_project_modified(ProjectAttribute.province_jagged_ocean_amplitude)

    def set_province_exclude_ocean(self, exclude: bool) -> None:
        if exclude != self._context.project.province_exclude_ocean:
            self._context.project.province_exclude_ocean = exclude
            self._notify_project_modified(ProjectAttribute.province_exclude_ocean)
