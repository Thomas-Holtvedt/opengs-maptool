from math import floor
from typing import Callable
from PIL import Image
from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QImage, QMouseEvent, QPixmap, QPainter, QWheelEvent
from PyQt6.QtWidgets import (
    QGraphicsView,
    QGraphicsScene,
    QGraphicsPixmapItem,
)

class ImageDisplay(QGraphicsView):
    image_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)

        # Graphics scene
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)

        # Image displayed
        self._pixmap_item = QGraphicsPixmapItem()
        self._scene.addItem(self._pixmap_item)

        self._image = None
        # Set while an eyedropper is active, see start_color_picking.
        self._on_color_picked: Callable[[tuple[int, int, int]], None] | None = None
        self._on_picking_stopped: Callable[[], None] | None = None
        self._zoom = 1.0
        self._min_zoom = 0.1
        self._max_zoom = 20.0

        # View appearance
        self.setBackgroundBrush(Qt.GlobalColor.darkGray)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        # Behavior
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_image(self, image: Image.Image | None):
        """Sets the image to display"""
        if image is None:
            self._image = None
            self._pixmap_item.setPixmap(QPixmap())
            self._scene.setSceneRect(0, 0, 0, 0)
            self._zoom = 1.0
            self.resetTransform()
            self.image_changed.emit()
            return

        # A same-sized replacement (e.g. a regenerated map) keeps the camera.
        keep_view = self._image is not None and self._image.size == image.size

        if image.mode != "RGBA":
            image = image.convert("RGBA")

        self._image = image

        qimage = QImage(
            self._image.tobytes("raw", "RGBA"),
            self._image.width,
            self._image.height,
            self._image.width * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()

        pixmap = QPixmap.fromImage(qimage)
        
        self._pixmap_item.setPixmap(pixmap)
        self._scene.setSceneRect(self._pixmap_item.boundingRect())

        if not keep_view:
            self._fit_image()

        self.image_changed.emit()

    def start_color_picking(
            self, on_picked: Callable[[tuple[int, int, int]], None],
            on_stopped: Callable[[], None],
        ) -> None:
        """Make left clicks report the color of the clicked pixel instead of panning.

        Stays active until stop_color_picking is called or another picker takes
        over; on_stopped is called in both cases.
        """
        self.stop_color_picking()
        self._on_color_picked = on_picked
        self._on_picking_stopped = on_stopped
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.viewport().setCursor(Qt.CursorShape.CrossCursor)

    def stop_color_picking(self) -> None:
        if self._on_color_picked is None:
            return

        on_stopped = self._on_picking_stopped
        self._on_color_picked = None
        self._on_picking_stopped = None
        self.viewport().unsetCursor()
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        on_stopped()

    def _color_at(self, position: QPoint) -> tuple[int, int, int] | None:
        """Color of the image pixel at a viewport position, None outside the image.

        Read from the image itself, not the screen, so zoom and smoothing do
        not affect it.
        """
        if self._image is None:
            return None

        point = self.mapToScene(position)
        x, y = floor(point.x()), floor(point.y())
        if not (0 <= x < self._image.width and 0 <= y < self._image.height):
            return None
        return self._image.getpixel((x, y))[:3]

    def mousePressEvent(self, event: QMouseEvent):
        if self._on_color_picked is not None and event.button() == Qt.MouseButton.LeftButton:
            color = self._color_at(event.position().toPoint())
            if color is not None:
                self._on_color_picked(color)
            event.accept()
            return

        super().mousePressEvent(event)

    def wheelEvent(self, event: QWheelEvent):
        """Zoom in and out using the scroll wheel"""

        if self._image is None:
            event.ignore()
            return

        delta = event.angleDelta().y()
        
        if delta > 0:
            self.zoom_in()
        elif delta < 0:
            self.zoom_out()

        event.accept()

    def _fit_image(self):
        """Fit the image to the view"""
        if self._image is None:
            return

        self.resetTransform()
        self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
        
        self._zoom = self.transform().m11()

    def _apply_zoom(self, factor):
        if self._image is None:
            return

        new_zoom = self._zoom * factor

        if not self._min_zoom <= new_zoom <= self._max_zoom:
            return

        self.scale(factor, factor)
        self._zoom = new_zoom

    def zoom_in(self):
        self._apply_zoom(1.15)

    def zoom_out(self):
        self._apply_zoom(1 / 1.15)

    def reset_zoom(self):
        """Reset the zoom to the default level (fit to view)"""
        self._fit_image()

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        """Reset zoom on double click"""
        if self._on_color_picked is not None:
            # Two quick picks, not a request to reset the zoom.
            self.mousePressEvent(event)
            return

        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_zoom()
            event.accept()
            return

        super().mouseDoubleClickEvent(event)

    def get_image(self) -> Image.Image | None:
        """Returns the current image being displayed"""
        return self._image
    