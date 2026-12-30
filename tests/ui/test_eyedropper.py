import os

# Must be set before any QApplication is constructed.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QGraphicsView, QPushButton, QTableWidget

from opengs_maptool.app import App
from opengs_maptool.controllers.project_controller import ProjectAttribute
from opengs_maptool.simple_types import TabName
from opengs_maptool.ui.buttons import EyedropperButton

LEFT_COLOR = (10, 20, 30)
RIGHT_COLOR = (200, 100, 50)


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or App()


@pytest.fixture
def window(app):
    from opengs_maptool.context import ApplicationContext
    from opengs_maptool.ui.main_window import MainWindow

    previous_context = app.context
    app.context = ApplicationContext()
    window = MainWindow(app)
    window.show()
    yield window
    window._context.project.modified = False
    window.close()
    app.context = previous_context


def _image():
    image = Image.new("RGB", (40, 20), LEFT_COLOR)
    image.paste(RIGHT_COLOR, (20, 0, 40, 20))
    return image


def _open(window, tab_name):
    window._tabs.setCurrentIndex(window._tab_names_by_index.index(tab_name))
    QApplication.processEvents()
    display = window.get_image_display(tab_name)
    display.reset_zoom()
    return display


def _land(window):
    window._context.project_controller.set_land_image(_image())
    display = _open(window, TabName.LAND)
    buttons = window._left_panel._land_color_buttons
    pipettes = {
        attribute: next(
            p for p in window._left_panel.findChildren(EyedropperButton)
            if p._color_button is button
        )
        for attribute, button in buttons.items()
    }
    return display, buttons, pipettes


def _click(display, x, y, button=Qt.MouseButton.LeftButton):
    QTest.mouseClick(display.viewport(), button, pos=display.mapFromScene(QPointF(x, y)))


def test_picks_until_the_pipette_is_pressed_again(window):
    display, buttons, pipettes = _land(window)
    pipette = pipettes[ProjectAttribute.land_color]
    button = buttons[ProjectAttribute.land_color]

    QTest.mouseClick(pipette, Qt.MouseButton.LeftButton)
    _click(display, 5, 10)
    assert button.color() == window._context.project.land_color == LEFT_COLOR
    assert button.text() == str(LEFT_COLOR)

    _click(display, 30, 10)
    assert button.color() == window._context.project.land_color == RIGHT_COLOR
    assert pipette.isChecked()

    QTest.mouseClick(pipette, Qt.MouseButton.LeftButton)
    assert not pipette.isChecked()
    assert display.dragMode() == QGraphicsView.DragMode.ScrollHandDrag
    _click(display, 5, 10)
    assert button.color() == RIGHT_COLOR


@pytest.mark.parametrize("on_image", [True, False])
def test_right_click_stops_without_picking(window, on_image):
    display, buttons, pipettes = _land(window)
    pipette = pipettes[ProjectAttribute.ocean_color]
    before = buttons[ProjectAttribute.ocean_color].color()

    pipette.click()
    if on_image:
        _click(display, 5, 10, Qt.MouseButton.RightButton)
    else:
        QTest.mouseClick(window._left_panel, Qt.MouseButton.RightButton, pos=QPoint(2, 2))

    assert not pipette.isChecked()
    assert buttons[ProjectAttribute.ocean_color].color() == before


def test_click_outside_the_image_changes_nothing(window):
    display, buttons, pipettes = _land(window)
    pipette = pipettes[ProjectAttribute.lake_color]
    before = buttons[ProjectAttribute.lake_color].color()

    pipette.click()
    _click(display, 20, -3)

    assert pipette.isChecked()
    assert buttons[ProjectAttribute.lake_color].color() == before


def test_only_one_pipette_is_active(window):
    display, buttons, pipettes = _land(window)
    land_before = buttons[ProjectAttribute.land_color].color()

    pipettes[ProjectAttribute.land_color].click()
    pipettes[ProjectAttribute.ocean_color].click()
    _click(display, 5, 10)

    assert not pipettes[ProjectAttribute.land_color].isChecked()
    assert pipettes[ProjectAttribute.ocean_color].isChecked()
    assert buttons[ProjectAttribute.land_color].color() == land_before
    assert buttons[ProjectAttribute.ocean_color].color() == LEFT_COLOR


def test_leaving_the_tab_or_losing_the_image_stops_picking(window):
    _, _, pipettes = _land(window)
    pipette = pipettes[ProjectAttribute.land_color]

    pipette.click()
    _open(window, TabName.BOUNDARY)
    assert not pipette.isChecked()

    _open(window, TabName.LAND)
    pipette.click()
    window._context.project_controller.set_land_image(None)
    assert not pipette.isChecked()
    assert not pipette.isEnabled()


def _terrain_table(window):
    return window._left_panel._tab_pages[TabName.TERRAIN].findChildren(QTableWidget)[0]


def test_picks_colors_for_existing_and_added_terrains(window):
    window._context.project_controller.set_terrain_image(_image())
    display = _open(window, TabName.TERRAIN)
    table = _terrain_table(window)
    next(
        b for b in window._left_panel.findChildren(QPushButton)
        if b.text() == "Add Land Terrain"
    ).click()
    QApplication.processEvents()

    for row, x, expected in ((0, 5, LEFT_COLOR), (table.rowCount() - 1, 30, RIGHT_COLOR)):
        table.cellWidget(row, 2).click()
        _click(display, x, 10)
        assert table.cellWidget(row, 1).color() == expected
        assert window._context.project.land_terrains[table.item(row, 0).text()] == expected


def test_deleting_the_terrain_row_stops_picking(window):
    window._context.project_controller.set_terrain_image(_image())
    display = _open(window, TabName.TERRAIN)
    table = _terrain_table(window)

    table.cellWidget(0, 2).click()
    table.cellWidget(0, 3).findChild(QPushButton).click()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()

    assert display.dragMode() == QGraphicsView.DragMode.ScrollHandDrag
    _click(display, 5, 10)
    assert LEFT_COLOR not in window._context.project.land_terrains.values()
