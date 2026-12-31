from io import BytesIO
import json
import os
from typing import Any
import numpy as np
from opengs_maptool.controllers.progress_controller import NULL_PROGRESS, ProgressController
from opengs_maptool.models.project import Project
import opengs_maptool.config as config
from opengs_maptool.utils import is_between, is_int
import opengs_maptool.logic.datastructure as ds
from opengs_maptool.logic.georef import validate_geo_bounds
from opengs_maptool.logic.utils import restore_province_maps
from PIL import Image
import zipfile

# Images in the order they are stored: (project attribute, file name).
_MAP_IMAGES = (
    ("land_image", "land.png"),
    ("boundary_image", "boundary.png"),
    ("density_image", "density.png"),
    ("terrain_image", "terrain.png"),
    ("territory_image", "territory.png"),
    ("province_image", "province.png"),
)

class ProjectService:
    """Create, load, and save Project instances using the GSMAP/ZIP format."""

    def create(self) -> Project:
        """
        Create a new empty project.
        """
        project = Project()
        return project


    def load(self, path: str, progress_controller: ProgressController = NULL_PROGRESS) -> Project:
        """
        Load a project saved to disk (GSMAP file or ZIP)

        @param path: The file path
        """
        # Weights are milliseconds measured on the bundled example project.
        images_phase = progress_controller.add_phase(step_weight=300, msg="Loading images")
        data_phase = progress_controller.add_phase(step_weight=140, msg="Loading map data")
        restore_phase = progress_controller.add_phase(step_weight=170, msg="Rebuilding province map")

        with zipfile.ZipFile(path, "r") as zip:
            details = json.loads(zip.read("project.json"))

            # Load project's main details
            project = Project(
                name=details['name'],
                editor_version=details['editor_version'],
                description=details.get('description'),
                author=details.get('author')
            )
            project.file_path = path

            # Load map images
            with progress_controller.execute_phase(images_phase) as images_progress:
                for attribute, filename in images_progress.track_iteration(_MAP_IMAGES):
                    setattr(project, attribute, self._load_image_from_zip(zip, filename))

            with progress_controller.execute_phase(data_phase):
                # Load data
                territory_data_json = self._load_data_from_zip(zip, "territory_data.json")
                province_data_json = self._load_data_from_zip(zip, "province_data.json")

                if territory_data_json is not None:
                    project.territory_data = [ds.RegionMetadata.deserialize_from_full_json(m) for m in territory_data_json]
                else:
                    project.territory_data = None

                if province_data_json is not None:
                    project.province_data = [ds.RegionMetadata.deserialize_from_full_json(m) for m in province_data_json]
                else:
                    project.province_data = None

                # Load metadata
                project.territory_pmap = self._load_territory_pmap_from_zip(zip)
                project.cached_masks = self._load_cached_masks_from_zip(zip)

                # Load settings (if exists)
                self._load_settings_from_zip(zip, project)

            # Not stored in the file: rebuild the province map and border graph
            # (after the settings, which carry the ocean colour it needs).
            with progress_controller.execute_phase(restore_phase):
                restore_province_maps(project)

            return project


    def _load_settings_from_zip(self, zip: zipfile.ZipFile, project: Project) -> None | dict[str, Any]:
        """
        Private method for loading settings from a GSMAP or ZIP file.

        @param zip: The GSMAP or ZIP file
        @param project: The project to load settings into
        """
        if zipfile.Path(zip, "settings.json").exists():
            settings = json.loads(zip.read("settings.json"))

            # Land settings
            project.land_color = tuple(settings.get("land_color", config.DEFAULT_LAND_COLOR))
            project.ocean_color = tuple(settings.get("ocean_color", config.DEFAULT_OCEAN_COLOR))
            project.lake_color = tuple(settings.get("lake_color", config.DEFAULT_LAKE_COLOR))

            # Density settings
            project.territory_exclude_ocean = bool(settings.get("territory_exclude_ocean", False))
            project.province_exclude_ocean = bool(settings.get("province_exclude_ocean", False))

            # Terrain settings
            if settings.get("land_terrains"):
                project.land_terrains = {k: tuple(v) for k, v in settings.get("land_terrains").items()}

            if settings.get("naval_terrains"):
                project.naval_terrains = {k: tuple(v) for k, v in settings.get("naval_terrains").items()}

            if settings.get("lake_terrains"):
                project.lake_terrains = {k: tuple(v) for k, v in settings.get("lake_terrains").items()}

            # Territory settings
            land_territory_density = settings.get("land_territory_density")
            if is_int(land_territory_density) and is_between(land_territory_density, config.LAND_TERRITORIES_MIN, config.LAND_TERRITORIES_MAX):
                project.land_territory_density = land_territory_density

            oceanic_territory_density = settings.get("oceanic_territory_density")
            if is_int(oceanic_territory_density) and is_between(oceanic_territory_density, config.OCEAN_TERRITORIES_MIN, config.OCEAN_TERRITORIES_MAX):
                project.oceanic_territory_density = oceanic_territory_density

            territory_density_strength = settings.get("territory_density_strength")
            if is_int(territory_density_strength) and is_between(territory_density_strength, config.DENSITY_STRENGTH_MIN, config.DENSITY_STRENGTH_MAX):
                project.territory_density_strength = territory_density_strength

            territory_jagged_land_amplitude = settings.get("territory_jagged_land_amplitude")
            if is_int(territory_jagged_land_amplitude) and is_between(territory_jagged_land_amplitude, config.JAGGED_BORDER_LAND_AMPLITUDE_MIN, config.JAGGED_BORDER_LAND_AMPLITUDE_MAX):
                project.territory_jagged_land_amplitude = territory_jagged_land_amplitude

            territory_jagged_ocean_amplitude = settings.get("territory_jagged_ocean_amplitude")
            if is_int(territory_jagged_ocean_amplitude) and is_between(territory_jagged_ocean_amplitude, config.JAGGED_BORDER_OCEAN_AMPLITUDE_MIN, config.JAGGED_BORDER_OCEAN_AMPLITUDE_MAX):
                project.territory_jagged_ocean_amplitude = territory_jagged_ocean_amplitude

            # Province settings
            land_province_density = settings.get("land_province_density")
            if is_int(land_province_density) and is_between(land_province_density, config.LAND_PROVINCES_MIN, config.LAND_PROVINCES_MAX):
                project.land_province_density = land_province_density

            oceanic_province_density = settings.get("oceanic_province_density")
            if is_int(oceanic_province_density) and is_between(oceanic_province_density, config.OCEAN_PROVINCES_MIN, config.OCEAN_PROVINCES_MAX):
                project.oceanic_province_density = oceanic_province_density

            province_density_strength = settings.get("province_density_strength")
            if is_int(province_density_strength) and is_between(province_density_strength, config.DENSITY_STRENGTH_MIN, config.DENSITY_STRENGTH_MAX):
                project.province_density_strength = province_density_strength

            min_province_px = settings.get("min_province_px")
            if is_int(min_province_px) and is_between(min_province_px, config.MIN_PROVINCE_PX_MIN, config.MIN_PROVINCE_PX_MAX):
                project.min_province_px = min_province_px

            province_jagged_land_amplitude = settings.get("province_jagged_land_amplitude")
            if is_int(province_jagged_land_amplitude) and is_between(province_jagged_land_amplitude, config.JAGGED_BORDER_LAND_AMPLITUDE_MIN, config.JAGGED_BORDER_LAND_AMPLITUDE_MAX):
                project.province_jagged_land_amplitude = province_jagged_land_amplitude

            province_jagged_ocean_amplitude = settings.get("province_jagged_ocean_amplitude")
            if is_int(province_jagged_ocean_amplitude) and is_between(province_jagged_ocean_amplitude, config.JAGGED_BORDER_OCEAN_AMPLITUDE_MIN, config.JAGGED_BORDER_OCEAN_AMPLITUDE_MAX):
                project.province_jagged_ocean_amplitude = province_jagged_ocean_amplitude

            # Other settings
            style = settings.get("jagged_style")
            if style in config.JAGGED_STYLE_LABELS:
                project.jagged_style = style

            shape_style = settings.get("shape_style")
            if shape_style in config.SHAPE_STYLE_LABELS:
                project.shape_style = shape_style

            growth = settings.get("region_growth")
            if growth in config.REGION_GROWTH_LABELS:
                project.region_growth = growth

            projection = settings.get("geo_projection")
            if projection in config.GEO_PROJECTION_LABELS:
                project.geo_projection = projection
            
            bounds = settings.get("geo_bounds")
            if (isinstance(bounds, list) and len(bounds) == 4
                    and all(isinstance(v, (int, float)) for v in bounds)):
                bounds = tuple(float(v) for v in bounds)
                if validate_geo_bounds(bounds, project.geo_projection) is None:
                    project.geo_bounds = bounds


    def save(self, project: Project, path: str, progress_controller: ProgressController = NULL_PROGRESS) -> None:
        """
        Save a project to disk (GSMAP file or ZIP)

        @param path: The file path
        """
        # Written next to the target and swapped in once complete, so a failed or
        # cancelled save never damages the existing file.
        target = os.path.realpath(path)
        temporary_path = target + ".tmp"
        try:
            self._write(project, temporary_path, progress_controller)
            os.replace(temporary_path, target)
        except BaseException: # includes TaskCancelledInterrupt
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
            raise

        project.file_path = path
        # Update dirty indicator, project controller should send update signals after this
        project.modified = False


    def _write(self, project: Project, path: str, progress_controller: ProgressController) -> None:
        # Weights are milliseconds measured on the bundled example project.
        images_phase = progress_controller.add_phase(step_weight=800, msg="Saving images")
        data_phase = progress_controller.add_phase(step_weight=300, msg="Saving map data")

        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zip:
            # Save the project's main details
            details = {
                "name": project.name,
                "editor_version": project.editor_version,
                "description": project.description,
                "author": project.author
            }

            zip.writestr("project.json", json.dumps(details, indent=4))

            # Save map images
            with progress_controller.execute_phase(images_phase) as images_progress:
                for attribute, filename in images_progress.track_iteration(_MAP_IMAGES):
                    self._save_image_in_zip(zip, getattr(project, attribute), filename)

            with progress_controller.execute_phase(data_phase):
                # Save map data
                if project.territory_data is not None:
                    territory_data_json = [m.serialize_full_json() for m in project.territory_data]
                    self._save_data_in_zip(zip, territory_data_json, "territory_data.json")


                if project.province_data is not None:
                    province_data_json = [m.serialize_full_json() for m in project.province_data]
                    self._save_data_in_zip(zip, province_data_json, "province_data.json")

                # Save metadata
                self._save_territory_pmap_in_zip(zip, project.territory_pmap)
                self._save_cached_masks_in_zip(zip, project.cached_masks)

                # Save settings
                settings = {
                    # Land settings
                    "land_color": project.land_color,
                    "ocean_color": project.ocean_color,
                    "lake_color": project.lake_color,

                    # Density settings
                    "territory_exclude_ocean": project.territory_exclude_ocean,
                    "province_exclude_ocean": project.province_exclude_ocean,

                    # Terrain settings
                    "land_terrains": {k: list(v) for k, v in project.land_terrains.items()},
                    "naval_terrains": {k: list(v) for k, v in project.naval_terrains.items()},
                    "lake_terrains": {k: list(v) for k, v in project.lake_terrains.items()},

                    # Territory settings
                    "land_territory_density": project.land_territory_density,
                    "oceanic_territory_density": project.oceanic_territory_density,
                    "territory_density_strength": project.territory_density_strength,
                    "territory_jagged_land_amplitude": project.territory_jagged_land_amplitude,
                    "territory_jagged_ocean_amplitude": project.territory_jagged_ocean_amplitude,

                    # Province settings
                    "land_province_density": project.land_province_density,
                    "oceanic_province_density": project.oceanic_province_density,
                    "province_density_strength": project.province_density_strength,
                    "min_province_px": project.min_province_px,
                    "province_jagged_land_amplitude": project.province_jagged_land_amplitude,
                    "province_jagged_ocean_amplitude": project.province_jagged_ocean_amplitude,

                    # Other settings
                    "jagged_style": project.jagged_style,
                    "shape_style": project.shape_style,
                    "region_growth": project.region_growth,
                    "geo_bounds": list(project.geo_bounds) if project.geo_bounds else None,
                    "geo_projection": project.geo_projection,
                }

                zip.writestr("settings.json", json.dumps(settings, indent=4))


    def _load_image_from_zip(self, zip: zipfile.ZipFile, filename: str) -> Image:
        """
        Private method for loading an image contained in a GSMAP or ZIP file

        @param zip: The GSMAP or ZIP file
        @param filename: The image name (example: land.png)
        """
        try:
            image_data = zip.read("images/" + filename)

        except KeyError:
            return None

        return Image.open(BytesIO(image_data)).copy()


    def _load_data_from_zip(self, zip: zipfile.ZipFile, filename: str) -> list[dict[str, Any]] | None:
        """
        Private method for loading a JSON file contained in a GSMAP or ZIP file

        @param zip: The GSMAP or ZIP file
        @param filename: The JSON file name (example: territory_data.json)
        """
        try:
            json_data = zip.read("data/" + filename)

        except KeyError:
            return None

        return json.load(
            BytesIO(json_data)
        )


    def _load_territory_pmap_from_zip(self, zip: zipfile.ZipFile) -> ds.RegionPixelMap | None:
        """
        Private method to load 'territory_pmap.npy' file contained in a GSMAP or ZIP file

        @param zip: The GSMAP or ZIP file
        """
        try:
            territory_pmap_data = zip.read("metadata/territory_pmap.npy")

        except KeyError:
            return None

        return np.load(BytesIO(territory_pmap_data))


    def _load_cached_masks_from_zip(self, zip: zipfile.ZipFile) -> ds.Masks | None:
        """
        Private method to load 'cached_masks.npz' file contained in a GSMAP or ZIP file

        @param zip: The GSMAP or ZIP file
        """
        try:
            cached_masks_data = zip.read("metadata/cached_masks.npz")
            extracted_cached_masks = np.load(BytesIO(cached_masks_data))

        except KeyError:
            return None

        return ds.Masks.deserialize_from_json(
            {key: extracted_cached_masks[key] for key in extracted_cached_masks.files}
        )


    def _save_image_in_zip(self, zip: zipfile.ZipFile, image: Image.Image, filename: str) -> None:
        """
        Private method for saving an image to a GSMAP or ZIP file.

        @param zip: The GSMAP or ZIP file
        @param image: The image
        @param filename: The image name (example: density.png)
        """
        if image == None:
            return

        buffer = BytesIO()

        image.save(buffer, format="PNG")
        zip.writestr("images/" + filename, buffer.getvalue())


    def _save_data_in_zip(self, zip: zipfile.ZipFile, data: list[dict[str, Any]], filename: str) -> None:
        """
        Private method for saving data (list of dictionary) in JSON format to a GSMAP or ZIP file.

        @param zip: The GSMAP or ZIP file
        @param image: The data
        @param filename: The file name (example: province_data.json)
        """
        zip.writestr("data/" + filename, json.dumps(data, indent=4))


    def _save_territory_pmap_in_zip(self, zip: zipfile.ZipFile, territory_pmap: ds.RegionPixelMap | None) -> None:
        """
        Private method for saving 'territory_pmap.npy' file to a GSMAP or ZIP file.

        @param zip: The GSMAP or ZIP file
        @param territory_pmap: The territory pmap
        """
        if territory_pmap is not None:
            buffer = BytesIO()

            np.save(buffer, territory_pmap)
            zip.writestr("metadata/territory_pmap.npy", buffer.getvalue())


    def _save_cached_masks_in_zip(self, zip: zipfile.ZipFile, cached_masks: ds.Masks | None) -> None:
        """
        Private method for saving 'cached_masks.npz' file to a GSMAP or ZIP file.

        @param zip: The GSMAP or ZIP file
        @param cached_masks: The cached masks
        """
        if cached_masks is not None:
            buffer = BytesIO()

            np.savez(buffer, **cached_masks.serialize_to_json())
            zip.writestr("metadata/cached_masks.npz", buffer.getvalue())
