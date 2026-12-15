from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLineEdit,
    QTableWidget, QTableWidgetItem, QDialogButtonBox, QGroupBox,
    QFormLayout, QPushButton, QCheckBox, QTabWidget, QWidget,
    QDoubleSpinBox, QComboBox, QFileDialog
)
from PyQt5.QtCore import Qt


class ConnectorPropertiesDialog(QDialog):
    """Properties and cavity manager dialog synchronized with HarnessProjectModel node fields."""

    VALID_ORIENTATIONS = ("front", "left", "right", "up", "down")

    def __init__(self, node_data: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Node Properties - {node_data.get('ref_designator', 'Node')}")
        self.resize(580, 520)

        self.node_data = node_data
        self._init_ui()
        self._toggle_junction_fields(self.junction_checkbox.isChecked())

    def _init_ui(self):
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()

        # --- Tab 1: General & Geometry ---
        general_tab = QWidget()
        general_layout = QVBoxLayout(general_tab)

        identity_group = QGroupBox("Identity & Type")
        identity_form = QFormLayout(identity_group)

        self.id_input = QLineEdit(self.node_data.get("node_id", ""))
        self.id_input.setReadOnly(True)
        identity_form.addRow("Node ID:", self.id_input)

        self.ref_input = QLineEdit(self.node_data.get("ref_designator", ""))
        identity_form.addRow("Reference Designator:", self.ref_input)

        self.part_input = QLineEdit(self.node_data.get("part_number", ""))
        identity_form.addRow("Part Number:", self.part_input)

        self.junction_checkbox = QCheckBox("Is Splice Junction")
        self.junction_checkbox.setChecked(bool(self.node_data.get("is_junction", False)))
        self.junction_checkbox.toggled.connect(self._toggle_junction_fields)
        identity_form.addRow("Node Type:", self.junction_checkbox)

        general_layout.addWidget(identity_group)

        # Coordinates Group (Schematic 2D & 1:1 Formboard)
        coord_group = QGroupBox("Coordinates")
        coord_form = QFormLayout(coord_group)

        pos_2d = self.node_data.get("position_2d", {"x": 0.0, "y": 0.0})
        pos_fb = self.node_data.get("position_fb", {"x": 0.0, "y": 0.0})

        row_2d = QHBoxLayout()
        self.pos2d_x = self._make_coord_spinbox(pos_2d.get("x", 0.0))
        self.pos2d_y = self._make_coord_spinbox(pos_2d.get("y", 0.0))
        row_2d.addWidget(self.pos2d_x)
        row_2d.addWidget(self.pos2d_y)
        coord_form.addRow("Schematic 2D (X, Y):", row_2d)

        row_fb = QHBoxLayout()
        self.posfb_x = self._make_coord_spinbox(pos_fb.get("x", 0.0))
        self.posfb_y = self._make_coord_spinbox(pos_fb.get("y", 0.0))
        row_fb.addWidget(self.posfb_x)
        row_fb.addWidget(self.posfb_y)
        coord_form.addRow("Formboard 1:1 (X, Y):", row_fb)

        general_layout.addWidget(coord_group)

        # Orientation & Rotation Group
        self.orient_group = QGroupBox("Orientation & Rotation")
        orient_form = QFormLayout(self.orient_group)

        self.orientation_combo = QComboBox()
        self.orientation_combo.addItems(self.VALID_ORIENTATIONS)
        current_orient = str(self.node_data.get("orientation", "front")).lower()
        if current_orient in self.VALID_ORIENTATIONS:
            self.orientation_combo.setCurrentText(current_orient)
        orient_form.addRow("Installation Orientation:", self.orientation_combo)

        rot_row = QHBoxLayout()
        self.rotation_spin = QDoubleSpinBox()
        self.rotation_spin.setRange(0.0, 360.0)
        self.rotation_spin.setDecimals(2)
        self.rotation_spin.setSuffix(" °")
        self.rotation_spin.setValue(float(self.node_data.get("rotation", 0.0)))

        self.auto_rotate_checkbox = QCheckBox("Auto-Rotate to Bundle")
        self.auto_rotate_checkbox.setChecked(bool(self.node_data.get("auto_rotate", True)))
        self.auto_rotate_checkbox.toggled.connect(lambda checked: self.rotation_spin.setEnabled(not checked))
        self.rotation_spin.setEnabled(not self.auto_rotate_checkbox.isChecked())

        rot_row.addWidget(self.rotation_spin)
        rot_row.addWidget(self.auto_rotate_checkbox)
        orient_form.addRow("2D Rotation:", rot_row)

        general_layout.addWidget(self.orient_group)
        general_layout.addStretch()

        # --- Tab 2: Symbol & Pinout Table ---
        display_tab = QWidget()
        display_layout = QVBoxLayout(display_tab)

        self.dxf_group = QGroupBox("DXF Symbol")
        dxf_form = QFormLayout(self.dxf_group)

        dxf_row = QHBoxLayout()
        self.dxf_path_input = QLineEdit(str(self.node_data.get("dxf_path", "")))
        self.browse_dxf_btn = QPushButton("Browse...")
        self.browse_dxf_btn.clicked.connect(self._browse_dxf)
        dxf_row.addWidget(self.dxf_path_input)
        dxf_row.addWidget(self.browse_dxf_btn)
        dxf_form.addRow("DXF File Path:", dxf_row)

        self.dxf_scale_spin = QDoubleSpinBox()
        self.dxf_scale_spin.setRange(0.01, 100.0)
        self.dxf_scale_spin.setDecimals(3)
        self.dxf_scale_spin.setSingleStep(0.1)
        self.dxf_scale_spin.setValue(float(self.node_data.get("dxf_scale", 1.0)))
        dxf_form.addRow("DXF Scale:", self.dxf_scale_spin)

        display_layout.addWidget(self.dxf_group)

        self.table_group = QGroupBox("Pinout Table Layout")
        table_form = QFormLayout(self.table_group)

        table_cfg = self.node_data.get("table_config", {})
        offset_2d = table_cfg.get("offset_2d", {"x": 50.0, "y": -40.0})

        self.table_visible_checkbox = QCheckBox("Show Pinout Table on Drawing")
        self.table_visible_checkbox.setChecked(
            bool(table_cfg.get("visible", not self.node_data.get("is_junction", False)))
        )
        table_form.addRow("Visibility:", self.table_visible_checkbox)

        offset_row = QHBoxLayout()
        self.table_offset_x = self._make_coord_spinbox(offset_2d.get("x", 50.0))
        self.table_offset_y = self._make_coord_spinbox(offset_2d.get("y", -40.0))
        offset_row.addWidget(self.table_offset_x)
        offset_row.addWidget(self.table_offset_y)
        table_form.addRow("Table Offset (X, Y):", offset_row)

        display_layout.addWidget(self.table_group)
        display_layout.addStretch()

        # --- Tab 3: Cavities & Pins ---
        cavities_tab = QWidget()
        cavities_layout = QVBoxLayout(cavities_tab)

        self.pin_group = QGroupBox("Connector Cavities & Pins")
        pin_layout = QVBoxLayout(self.pin_group)

        self.pin_table = QTableWidget()
        self.pin_table.setColumnCount(4)
        self.pin_table.setHorizontalHeaderLabels([
            "Cavity ID", "Pin Number", "Insertion Depth (mm)", "Signal Name"
        ])

        pins = self.node_data.get("pins", [])
        self.pin_table.setRowCount(len(pins))

        for row, pin in enumerate(pins):
            cav_item = QTableWidgetItem(str(pin.get("cavity_id", "")))
            # Preserve connected_wire_id on the item so wire links survive dialog edits
            cav_item.setData(Qt.UserRole, pin.get("connected_wire_id"))
            self.pin_table.setItem(row, 0, cav_item)
            self.pin_table.setItem(row, 1, QTableWidgetItem(str(pin.get("pin_number", ""))))
            self.pin_table.setItem(row, 2, QTableWidgetItem(str(pin.get("insertion_depth_mm", 0.0))))
            self.pin_table.setItem(row, 3, QTableWidgetItem(str(pin.get("signal_name", ""))))

        pin_layout.addWidget(self.pin_table)

        btn_row = QHBoxLayout()
        self.add_row_btn = QPushButton("Add Cavity/Pin")
        self.add_row_btn.clicked.connect(self._add_pin_row)
        btn_row.addWidget(self.add_row_btn)

        self.del_row_btn = QPushButton("Remove Selected Pin")
        self.del_row_btn.clicked.connect(self._del_pin_row)
        btn_row.addWidget(self.del_row_btn)

        pin_layout.addLayout(btn_row)
        cavities_layout.addWidget(self.pin_group)

        # Assemble Tabs
        self.tabs.addTab(general_tab, "General & Geometry")
        self.tabs.addTab(display_tab, "Symbol & Table")
        self.tabs.addTab(cavities_tab, "Cavities & Pins")
        layout.addWidget(self.tabs)

        # Dialog Buttons
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, Qt.Horizontal, self)
        buttons.accepted.connect(self.save_data)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _make_coord_spinbox(value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(-100000.0, 100000.0)
        spin.setDecimals(2)
        spin.setValue(float(value))
        return spin

    def _browse_dxf(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Connector DXF Symbol", self.dxf_path_input.text(), "DXF Files (*.dxf);;All Files (*)"
        )
        if path:
            self.dxf_path_input.setText(path)

    def _toggle_junction_fields(self, is_junction: bool):
        """Disables connector-only fields when the node is marked as a splice junction."""
        is_connector = not is_junction
        self.orient_group.setEnabled(is_connector)
        self.dxf_group.setEnabled(is_connector)
        self.table_visible_checkbox.setEnabled(is_connector)
        if is_junction:
            self.table_visible_checkbox.setChecked(False)

    def _add_pin_row(self):
        row = self.pin_table.rowCount()
        self.pin_table.insertRow(row)
        self.pin_table.setItem(row, 0, QTableWidgetItem(str(row + 1)))
        self.pin_table.setItem(row, 1, QTableWidgetItem(str(row + 1)))
        self.pin_table.setItem(row, 2, QTableWidgetItem("3.0"))
        self.pin_table.setItem(row, 3, QTableWidgetItem(""))

    def _del_pin_row(self):
        selected_rows = set(item.row() for item in self.pin_table.selectedItems())
        for row in sorted(selected_rows, reverse=True):
            self.pin_table.removeRow(row)

    def save_data(self):
        """Persists all node properties and pin assignments back into node_data."""
        is_junction = self.junction_checkbox.isChecked()

        self.node_data["ref_designator"] = self.ref_input.text().strip()
        self.node_data["part_number"] = self.part_input.text().strip()
        self.node_data["is_junction"] = is_junction

        self.node_data["position_2d"] = {
            "x": round(self.pos2d_x.value(), 2),
            "y": round(self.pos2d_y.value(), 2),
        }
        self.node_data["position_fb"] = {
            "x": round(self.posfb_x.value(), 2),
            "y": round(self.posfb_y.value(), 2),
        }

        if not is_junction:
            self.node_data["orientation"] = self.orientation_combo.currentText()
            self.node_data["rotation"] = round(self.rotation_spin.value() % 360.0, 2)
            self.node_data["auto_rotate"] = self.auto_rotate_checkbox.isChecked()
            self.node_data["dxf_path"] = self.dxf_path_input.text().strip()
            self.node_data["dxf_scale"] = round(self.dxf_scale_spin.value(), 4)
        else:
            self.node_data["dxf_path"] = ""
            self.node_data["dxf_scale"] = 1.0

        self.node_data["table_config"] = {
            "visible": False if is_junction else self.table_visible_checkbox.isChecked(),
            "offset_2d": {
                "x": round(self.table_offset_x.value(), 1),
                "y": round(self.table_offset_y.value(), 1),
            },
        }

        updated_pins = []
        for row in range(self.pin_table.rowCount()):
            cav_item = self.pin_table.item(row, 0)
            pin_item = self.pin_table.item(row, 1)
            depth_item = self.pin_table.item(row, 2)
            sig_item = self.pin_table.item(row, 3)

            if cav_item and cav_item.text().strip():
                try:
                    depth = float(depth_item.text()) if depth_item else 0.0
                except ValueError:
                    depth = 0.0

                pin_entry = {
                    "cavity_id": cav_item.text().strip(),
                    "pin_number": pin_item.text().strip() if pin_item else cav_item.text().strip(),
                    "insertion_depth_mm": depth,
                }
                sig_name = sig_item.text().strip() if sig_item else ""
                if sig_name:
                    pin_entry["signal_name"] = sig_name

                connected_wire_id = cav_item.data(Qt.UserRole)
                if connected_wire_id:
                    pin_entry["connected_wire_id"] = connected_wire_id

                updated_pins.append(pin_entry)

        self.node_data["pins"] = updated_pins
        self.accept()