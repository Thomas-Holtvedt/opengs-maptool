"""Loading and saving projects in the background, with real threads."""
import io
import os
import threading
import time

# Must be set before any QApplication is constructed.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from opengs_maptool.app import App
from opengs_maptool.context import ApplicationContext
from opengs_maptool.controllers.task_controller import ThreadTaskSlot
from opengs_maptool.models.message import MessageType
from opengs_maptool.services.project_service import ProjectService
from opengs_maptool.services.terminal_progress_service import TerminalProgressService
from opengs_maptool.ui.modals.error_modal import ErrorModal
from opengs_maptool.ui.modals.save_modal import SaveModal
from opengs_maptool.ui.notifications.task_toast_widget import TaskToastWidget

RED, BLUE = (255, 0, 0), (0, 0, 255)


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or App()


@pytest.fixture
def window(app):
    from opengs_maptool.ui.main_window import MainWindow

    previous_context = app.context
    app.context = ApplicationContext()
    window = MainWindow(app)
    window.show()
    yield window
    _wait_idle(window)
    window._context.project.modified = False
    window.close()
    app.context = previous_context


@pytest.fixture
def blocked_images(monkeypatch):
    """Hold saving at its first image until the returned event is set."""
    reached, release = threading.Event(), threading.Event()
    original = ProjectService._save_image_in_zip

    def blocked(self, *args):
        reached.set()
        assert release.wait(10)
        original(self, *args)

    monkeypatch.setattr(ProjectService, "_save_image_in_zip", blocked)
    yield reached, release
    release.set()


def _wait_for(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(10)
    return condition()


def _wait_idle(window):
    controller = window._context.project_controller
    assert _wait_for(lambda: not controller.is_file_task_running())


def _image(color):
    return Image.new("RGB", (8, 4), color)


def _project_file(path, color):
    context = ApplicationContext()
    context.project.name = "Stored"
    context.project.land_image = _image(color)
    ProjectService().save(context.project, str(path))
    return str(path)


def _set_project(window, color, path=None):
    window._context.project_controller.set_land_image(_image(color))
    window._context.project.file_path = path


def _stored_color(path):
    return ProjectService().load(str(path)).land_image.getpixel((0, 0))


def test_opening_runs_in_the_background_and_locks_editing(window, tmp_path, monkeypatch):
    path = _project_file(tmp_path / "a.gsmap", RED)
    monkeypatch.setattr("opengs_maptool.ui.main_window.pick_open_project", lambda *_: path)

    window.action_open.trigger()

    assert not window.action_save.isEnabled()
    assert not window._left_panel._scroll.isEnabled()
    assert not window._right_panel.isEnabled()
    _wait_idle(window)
    QApplication.processEvents()
    assert window._context.project.name == "Stored"
    assert not window._context.project.modified
    assert window.windowTitle().startswith("Stored")
    assert window.action_save.isEnabled()
    assert window._left_panel._scroll.isEnabled()
    assert window._right_panel.isEnabled()


def test_failed_opening_keeps_the_current_project(window, tmp_path, monkeypatch):
    path = tmp_path / "broken.gsmap"
    path.write_text("not a zip")
    shown = []
    monkeypatch.setattr(ErrorModal, "exec", lambda self: shown.append(self))
    monkeypatch.setattr("opengs_maptool.ui.main_window.pick_open_project", lambda *_: str(path))
    project = window._context.project

    window.action_open.trigger()
    assert _wait_for(lambda: bool(shown))

    assert window._context.project is project
    assert window.action_open.isEnabled()


def test_edit_during_a_save_stays_unsaved(window, tmp_path, blocked_images):
    reached, release = blocked_images
    path = tmp_path / "a.gsmap"
    _set_project(window, RED, str(path))

    window.action_save.trigger()
    assert _wait_for(reached.is_set)
    window._context.project_controller.set_land_image(_image(BLUE))
    release.set()
    _wait_idle(window)

    assert _stored_color(path) == RED
    assert window._context.project.modified


def test_cancelled_save_keeps_the_existing_file(window, tmp_path, blocked_images):
    reached, release = blocked_images
    path = _project_file_unblocked(tmp_path / "a.gsmap", release)
    release.clear()
    reached.clear()
    _set_project(window, BLUE, path)

    window.action_save.trigger()
    assert _wait_for(reached.is_set)
    assert _wait_for(lambda: window._left_panel.findChildren(TaskToastWidget))
    window._left_panel.findChildren(TaskToastWidget)[-1].close_btn.click()
    release.set()
    _wait_idle(window)

    assert _stored_color(path) == RED
    assert os.listdir(tmp_path) == ["a.gsmap"]
    assert window._context.project.modified


def _project_file_unblocked(path, release):
    release.set()
    return _project_file(path, RED)


def test_closing_waits_for_a_running_save(window, tmp_path, blocked_images):
    reached, release = blocked_images
    path = tmp_path / "a.gsmap"
    _set_project(window, RED, str(path))

    window.action_save.trigger()
    assert _wait_for(reached.is_set)
    threading.Timer(0.3, release.set).start()

    assert window.close()
    assert _stored_color(path) == RED


@pytest.mark.parametrize("save_works", [True, False])
def test_save_on_close_only_closes_once_saved(window, tmp_path, monkeypatch, save_works):
    monkeypatch.setattr(SaveModal, "exec", lambda self: SaveModal.StandardButton.Save)
    monkeypatch.setattr(ErrorModal, "exec", lambda self: 0)
    path = tmp_path / "a.gsmap" if save_works else tmp_path / "missing" / "a.gsmap"
    _set_project(window, RED, str(path))

    assert window.close() is save_works
    assert path.exists() is save_works
    assert window._context.project.modified is not save_works


def test_commands_report_the_outcome(window, tmp_path, monkeypatch):
    monkeypatch.setattr(ErrorModal, "exec", lambda self: 0)
    run = window._context.submit_system_command
    path = str(tmp_path / "a.gsmap")
    _set_project(window, RED)

    assert run(["project.save"]).message_type == MessageType.ERROR # never saved, no path
    assert run(["project.save", "--path", path]).message == "Project was saved"
    window._context.project_controller.set_land_image(_image(BLUE))
    assert run(["project.save"]).message == "Project was saved"
    assert _stored_color(path) == BLUE

    assert run(["project.open", path]).message == "Project was opened"
    response = run(["project.open", str(tmp_path / "missing.gsmap")])
    assert response.message_type == MessageType.ERROR
    assert "Cannot open" in response.message


class _Terminal(io.StringIO):
    def __init__(self, interactive):
        super().__init__()
        self._interactive = interactive

    def isatty(self):
        return self._interactive


@pytest.mark.parametrize("interactive", [True, False])
def test_terminal_bar(window, tmp_path, interactive):
    terminal = _Terminal(interactive)
    service = TerminalProgressService(window._context.task_controller, terminal)
    _set_project(window, RED, str(tmp_path / "a.gsmap"))

    window.action_save.trigger()
    _wait_idle(window)
    QApplication.processEvents()

    output = terminal.getvalue()
    if interactive:
        assert "Saving project: 100%" in output
        assert "completed" in output
        assert service._bars[0].finished
    else:
        assert output == ""


def test_tasks_work_without_stderr(window, tmp_path, monkeypatch):
    """The windowed Windows build has no stderr."""
    monkeypatch.setattr("sys.stderr", None)
    service = TerminalProgressService(window._context.task_controller)
    path = tmp_path / "a.gsmap"
    _set_project(window, RED, str(path))

    window.action_save.trigger()
    _wait_idle(window)

    assert path.exists()
    assert service._bars == []


def test_task_started_from_another_thread_reports_back(window):
    """Console commands start tasks from their own thread, which ends before the task."""
    controller = window._context.task_controller
    release = threading.Event()

    def work(progress_controller):
        with progress_controller.execute_as_only_phase():
            assert release.wait(10)

    starter = threading.Thread(target=lambda: controller.start_task(
        work, "Work", ThreadTaskSlot.change_density_image, True, [], {}, None))
    starter.start()
    starter.join()

    toasts = lambda: window._left_panel.findChildren(TaskToastWidget)
    assert _wait_for(toasts)
    release.set()
    assert _wait_for(
        lambda: not controller.is_thread_slot_occupied(ThreadTaskSlot.change_density_image))
    assert _wait_for(lambda: toasts()[-1].status_label.text() == "Completed")
