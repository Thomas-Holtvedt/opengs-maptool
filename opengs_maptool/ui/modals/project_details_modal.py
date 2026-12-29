from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QGroupBox,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTextEdit,
    QFormLayout,
    QVBoxLayout,
)
import opengs_maptool.config as config
from opengs_maptool.controllers.project_controller import ProjectController


class ProjectDetailsModal(QDialog):
    def __init__(self, parent, project_controller: ProjectController):
        super().__init__(parent)
        self._project_controller = project_controller

        self.setWindowTitle("Project details")
        self.setModal(True)

        self._create_ui()
        self._load_project()


    def _create_ui(self):
        """Create the UI elements for the project details form."""
        self._name_input = QLineEdit()

        self._editor_version_input = QLineEdit()
        self._editor_version_input.setReadOnly(True)

        self._description_input = QTextEdit()
        self._description_input.setFixedHeight(120)

        self._author_input = QLineEdit()

        # Project path (not editable)
        self._path_label = QLabel()
        self._path_label.setWordWrap(True)
        self._path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        form_layout = QFormLayout()
        form_layout.addRow("Name <span style='color: red;'>*</span>", self._name_input)
        form_layout.addRow("Editor version <span style='color: red;'>*</span>", self._editor_version_input)
        form_layout.addRow("Description", self._description_input)
        form_layout.addRow("Author", self._author_input)
        form_layout.addRow("Project path", self._path_label)

        # Map location: where the map lies on Earth, for the GeoJSON exports
        self._location_group = QGroupBox("Map location (for GeoJSON exports)")
        self._location_enabled = QCheckBox("The map shows a real place")
        self._location_enabled.toggled.connect(self._update_location_enabled)
        self._location_inputs = {}
        location_form = QFormLayout()
        location_form.addRow(self._location_enabled)
        for key, label, limit in (
            ("north", "North edge (latitude)", 90.0),
            ("south", "South edge (latitude)", 90.0),
            ("west", "West edge (longitude)", 180.0),
            ("east", "East edge (longitude)", 180.0),
        ):
            spin = QDoubleSpinBox()
            spin.setRange(-limit, limit)
            spin.setDecimals(4)
            spin.setSingleStep(0.1)
            spin.setSuffix(" °")
            self._location_inputs[key] = spin
            location_form.addRow(label, spin)
        self._projection_input = QComboBox()
        for value, label in config.GEO_PROJECTION_LABELS.items():
            self._projection_input.addItem(label, value)
        location_form.addRow("Map projection", self._projection_input)
        hint = QLabel(
            "Degrees, east and north positive. Without a location the exports "
            "stretch the map over the whole globe."
        )
        hint.setWordWrap(True)
        location_form.addRow(hint)
        self._location_group.setLayout(location_form)

        self._button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self._button_box.accepted.connect(self._on_save)
        self._button_box.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form_layout)
        layout.addWidget(self._location_group)
        layout.addWidget(self._button_box)


    def _load_project(self):
        """Load project details into the form fields."""
        project = self._project_controller.get_project()
        self._name_input.setText(project.name)
        self._editor_version_input.setText(project.editor_version)
        self._description_input.setPlainText(project.description or "")
        self._author_input.setText(project.author or "")
        self._path_label.setText(project.file_path or "Not saved yet")

        self._projection_input.setCurrentIndex(
            max(0, self._projection_input.findData(project.geo_projection))
        )
        bounds = project.geo_bounds
        self._location_enabled.setChecked(bounds is not None)
        if bounds is not None:
            for key, value in zip(("west", "south", "east", "north"), bounds):
                self._location_inputs[key].setValue(value)
        self._update_location_enabled()

    def _update_location_enabled(self, *_):
        enabled = self._location_enabled.isChecked()
        for spin in self._location_inputs.values():
            spin.setEnabled(enabled)
        self._projection_input.setEnabled(enabled)


    def _on_save(self):
        """Validate input and save changes to the project."""
        name = self._name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "Validation error", "Project name is required.")
            return

        description = self._description_input.toPlainText().strip() or None
        author = self._author_input.text().strip() or None

        projection = self._projection_input.currentData()
        bounds = None
        if self._location_enabled.isChecked():
            bounds = tuple(
                self._location_inputs[key].value() for key in ("west", "south", "east", "north")
            )
        from opengs_maptool.logic.georef import validate_geo_bounds

        if bounds is not None:
            error = validate_geo_bounds(bounds, projection)
            if error:
                QMessageBox.warning(self, "Validation error", error)
                return
        try:
            self._project_controller.set_geo_bounds(None)
            self._project_controller.set_geo_projection(projection)
            self._project_controller.set_geo_bounds(bounds)
        except ValueError as error:
            QMessageBox.warning(self, "Validation error", str(error))
            return

        self._project_controller.set_project_name(name)
        self._project_controller.set_project_description(description)
        self._project_controller.set_project_author(author)

        self.accept()
