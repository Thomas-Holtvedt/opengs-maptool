import sys
from pathlib import Path

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from opengs_maptool.context import ApplicationContext
from opengs_maptool.services.terminal_progress_service import TerminalProgressService

# Also valid in the released builds: PyInstaller unpacks the assets to the same
# place relative to this module (see --add-data in release.yml).
ASSETS_DIR = Path(__file__).parent / "assets"

def _load_app_icon() -> QIcon:
    # The .icns has the margin macOS expects around Dock icons.
    filename = "icon.icns" if sys.platform == "darwin" else "icon.ico"
    return QIcon(str(ASSETS_DIR / filename))

def _use_own_taskbar_icon() -> None:
    """Stop Windows from showing the Python icon when running from source."""
    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OpenGS.MapTool")

class App(QApplication):
    def __init__(self):
        _use_own_taskbar_icon()
        super().__init__(sys.argv)
        self.setStyle("Fusion")
        self.setWindowIcon(_load_app_icon())

        self.context = ApplicationContext()
        self._terminal_progress = TerminalProgressService(self.context.task_controller)
