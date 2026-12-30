from __future__ import annotations
from threading import Event
from typing import TYPE_CHECKING, Callable
from PyQt6.QtCore import Qt, QThreadPool

if TYPE_CHECKING:
    from opengs_maptool.context import ApplicationContext

from opengs_maptool.controllers.task_controller import ThreadSlotOccupiedError, ThreadTask
from opengs_maptool.services.command_core import register_command
from opengs_maptool.models.command_response import CommandResponse
from opengs_maptool.models.message import MessageType
from opengs_maptool.services.parser_service import CommandArgSpec

@register_command(
    "project.new",
    args=[CommandArgSpec("force", arg_type=bool, default=False, description="Ignore unsaved changes if enabled and create a new project.")],
)
def cmd_project_new(context: ApplicationContext, force: bool = False) -> CommandResponse:
    """Creates a new project."""
    if (not force) and context.project_controller.is_project_modified():
        return CommandResponse(
            "The current project has unsaved changes. Please save (command: project.save) or add the option --force to discard unsaved changes.",
            MessageType.ERROR
        )

    context.project_controller.create_project()
    return CommandResponse("New project created", MessageType.NORMAL)

@register_command(
    "project.open",
    args=[
        CommandArgSpec("path", arg_type=str, description="The path to the project file to open."),
        CommandArgSpec("force", arg_type=bool, default=False, description="Ignore unsaved changes if enabled and open the project file."),
    ],
    examples=['project.open "my-project.gsmap"', 'project.open "my-project.gsmap" --force'],
)
def cmd_project_open(context: ApplicationContext, path: str, force: bool = False) -> CommandResponse:
    """ Opens an existing project file."""
    if (not force) and context.project_controller.is_project_modified():
        return CommandResponse(
            "The current project has unsaved changes. Please save (command: project.save) or add the option --force to discard unsaved changes.",
            MessageType.ERROR
        )

    return _run_file_task(context.project_controller.start_loading, path, "Project was opened")

@register_command(
    "project.save",
    args=[CommandArgSpec("path", arg_type=str, default="", description="The path to save the project file to.")],
)
def cmd_project_save(context: ApplicationContext, path: str) -> CommandResponse:
    """Saves the current project to a target path if supplied or the already set path."""
    if path == "":
        path = context.project.file_path
        if path is None:
            return CommandResponse(
                "The current project has never been saved. Please provide a file path argument [--path PATH] the first time.",
                MessageType.ERROR
            )

    return _run_file_task(context.project_controller.start_saving, path, "Project was saved")

def _run_file_task(start: Callable[..., None], path: str, success_message: str) -> CommandResponse:
    """Start loading or saving a project and wait for the outcome.

    Commands run in a background thread, so waiting does not block the UI.
    """
    finished = Event()
    response = CommandResponse("The task was cancelled.", MessageType.ERROR)

    def on_success(_result) -> None:
        nonlocal response
        response = CommandResponse(success_message, MessageType.NORMAL)
        finished.set()

    def on_error(error: BaseException) -> None:
        nonlocal response
        response = CommandResponse(str(error), MessageType.ERROR)
        finished.set()

    def connect_signals(task: ThreadTask) -> None:
        # Direct: this thread is blocked below and could not process queued signals.
        direct = Qt.ConnectionType.DirectConnection
        task.signals.task_successful.connect(on_success, direct)
        task.signals.task_error.connect(on_error, direct)
        task.signals.task_cancelled.connect(finished.set, direct)

    try:
        start(path, connect_signals)
    except ThreadSlotOccupiedError as error:
        return CommandResponse(str(error), MessageType.ERROR)

    # Lend this thread's place in the pool to the task, which could otherwise
    # never start on a machine with a single CPU core.
    thread_pool = QThreadPool.globalInstance()
    thread_pool.releaseThread()
    try:
        finished.wait()
    finally:
        thread_pool.reserveThread()
    return response

@register_command(
    "project.name.set",
    args=[CommandArgSpec("name", arg_type=str, description="The new name for the project.")],
)
def cmd_project_name_set(context: ApplicationContext, name: str) -> CommandResponse:
    """Sets the name in metadata of the current project."""
    from opengs_maptool.services.command_service import wrap_in_single_quotes
    context.project_controller.set_project_name(name)
    return CommandResponse(f"Project name set to {wrap_in_single_quotes(name)}", MessageType.NORMAL)

@register_command(
    "project.description.set",
    args=[CommandArgSpec("description", arg_type=str, description="The new description for the project.")],
)
def cmd_project_description_set(context: ApplicationContext, description: str) -> CommandResponse:
    """Sets the description in metadata of the current project."""
    from opengs_maptool.services.command_service import wrap_in_single_quotes
    context.project_controller.set_project_description(description)
    return CommandResponse(f"Project description set to {wrap_in_single_quotes(description)}", MessageType.NORMAL)

@register_command(
    "project.author.set",
    args=[CommandArgSpec("author", arg_type=str, description="The new author for the project.")],
)
def cmd_project_author_set(context: ApplicationContext, author: str) -> CommandResponse:
    """Sets the author in metadata of the current project."""
    from opengs_maptool.services.command_service import wrap_in_single_quotes
    context.project_controller.set_project_author(author)
    return CommandResponse(f"Project author set to {wrap_in_single_quotes(author)}", MessageType.NORMAL)


@register_command(
    "project.location.set",
    args=[
        CommandArgSpec("west", arg_type=float, description="Longitude of the map's left edge, in degrees (east is positive)."),
        CommandArgSpec("south", arg_type=float, description="Latitude of the map's bottom edge, in degrees (north is positive)."),
        CommandArgSpec("east", arg_type=float, description="Longitude of the map's right edge, in degrees."),
        CommandArgSpec("north", arg_type=float, description="Latitude of the map's top edge, in degrees."),
        CommandArgSpec(
            "projection", arg_type=str, default="equirectangular",
            choices=["equirectangular", "mercator"],
            description="How the map image is projected: equirectangular (latitude/longitude grid) or mercator (Web Mercator).",
        ),
    ],
    examples=["project.location.set 6.6 36.6 18.5 47.1", "project.location.set -9.5 35.9 3.3 43.8 --projection mercator"],
)
def cmd_project_location_set(
        context: ApplicationContext, west: float, south: float, east: float, north: float,
        projection: str = "equirectangular",
    ) -> CommandResponse:
    """Sets where the map lies on Earth, so the GeoJSON exports line up with real maps."""
    from opengs_maptool.logic.georef import validate_geo_bounds

    bounds = (west, south, east, north)
    error = validate_geo_bounds(bounds, projection)
    if error:
        return CommandResponse(error, MessageType.ERROR)
    try:
        # Clear first so switching projection never trips over the old bounds.
        context.project_controller.set_geo_bounds(None)
        context.project_controller.set_geo_projection(projection)
        context.project_controller.set_geo_bounds(bounds)
    except ValueError as error:
        return CommandResponse(str(error), MessageType.ERROR)
    return CommandResponse(
        f"Map location set to west {west}, south {south}, east {east}, north {north} ({projection}).",
        MessageType.NORMAL,
    )


@register_command("project.location.clear", args=[])
def cmd_project_location_clear(context: ApplicationContext) -> CommandResponse:
    """Forgets the map location; the GeoJSON exports then fit the map to the whole globe."""
    context.project_controller.set_geo_bounds(None)
    return CommandResponse("Map location cleared.", MessageType.NORMAL)
