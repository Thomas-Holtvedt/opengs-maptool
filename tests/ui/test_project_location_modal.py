import os

# Must be set before any QApplication is constructed.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

import opengs_maptool.config as config
from opengs_maptool.app import App
from opengs_maptool.ui.modals.project_details_modal import ProjectDetailsModal


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    if existing is not None:
        yield existing
        return
    yield App()


@pytest.fixture
def window(app):
    from opengs_maptool.ui.main_window import MainWindow
    return MainWindow(app)


def test_dialog_sets_the_map_location(window):
    controller = window._context.project_controller
    modal = ProjectDetailsModal(window, controller)
    assert not modal._location_enabled.isChecked()
    assert not modal._location_inputs["north"].isEnabled()

    modal._location_enabled.setChecked(True)
    for key, value in zip(("west", "south", "east", "north"), (6.6, 36.6, 18.5, 47.1)):
        modal._location_inputs[key].setValue(value)
    modal._projection_input.setCurrentIndex(
        modal._projection_input.findData(config.GEO_PROJECTION_MERCATOR)
    )
    modal._on_save()

    project = controller.get_project()
    assert project.geo_bounds == pytest.approx((6.6, 36.6, 18.5, 47.1))
    assert project.geo_projection == config.GEO_PROJECTION_MERCATOR

    reopened = ProjectDetailsModal(window, controller)
    assert reopened._location_enabled.isChecked()
    assert reopened._location_inputs["east"].value() == pytest.approx(18.5)


def test_dialog_keeps_bad_bounds_out(window, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox

    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    controller = window._context.project_controller
    before = controller.get_project().geo_bounds
    modal = ProjectDetailsModal(window, controller)
    modal._location_enabled.setChecked(True)
    modal._location_inputs["west"].setValue(20)
    modal._location_inputs["east"].setValue(10)

    modal._on_save()

    assert warnings, "the user is told what is wrong"
    assert controller.get_project().geo_bounds == before, "nothing is changed"
