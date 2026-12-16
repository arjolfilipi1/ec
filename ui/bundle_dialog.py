import copy
import uuid
from typing import Dict, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from core.harness_model import HarnessProjectModel
from database import DatabaseManager


class CoveringEditorDialog(QDialog):
    """Modal window for configuring a bundle protective covering using mm/in offsets (MARGINS, START_LENGTH, END_LENGTH)."""

    OFFSET_MODES = ("MARGINS", "START_LENGTH", "END_LENGTH")

    def __init__(
        self,
        bundle_data: dict,
        node_ref_map: Dict[str, str],
        unit_label: str = "mm",
        existing_covering: Optional[dict] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.bundle_data = bundle_data
        self.node_ref_map = node_ref_map
        self.unit_label = unit_label
        self.existing_covering = existing_covering

        is_edit = existing_covering is not None
        self.setWindowTitle(f"{'Edit' if is_edit else 'Add'} Protective Covering")
        self.setMinimumWidth(400)

        self._init_ui()
        if existing_covering:
            self._load_existing(existing_covering)
        self._on_mode_changed(self.mode_combo.currentText())

    def _init_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()

        # Part Number selector (editable so custom or catalog parts both work)
        self.part_combo = QComboBox()
        self.part_combo.setEditable(True)
        master_coverings = DatabaseManager.get_coverings() or []
        for cov in master_coverings:
            p_num = cov.get("part_number", "")
            desc = cov.get("description", "")
            display = f"{p_num} - {desc}" if desc else p_num
            self.part_combo.addItem(display, p_num)
        form.addRow("Covering Part Number:", self.part_combo)

        # Offset-only Mode selector
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(list(self.OFFSET_MODES))
        self.mode_combo.currentTextChanged.connect(self._on_mode_changed)
        form.addRow("Offset Mode:", self.mode_combo)

        # Anchor Node selector
        self.anchor_combo = QComboBox()
        start_id = self.bundle_data.get("start_node_id", "")
        end_id = self.bundle_data.get("end_node_id", "")
        self.anchor_combo.addItem(f"{self.node_ref_map.get(start_id, start_id)} (Start)", start_id)
        self.anchor_combo.addItem(f"{self.node_ref_map.get(end_id, end_id)} (End)", end_id)
        self.anchor_combo.currentIndexChanged.connect(self._update_preview)
        form.addRow("Anchor Node:", self.anchor_combo)

        max_len = max(10000.0, float(self.bundle_data.get("length_mm", 0.0)))

        # Start Offset (MARGINS, START_LENGTH)
        self.start_offset_label = QLabel(f"Start Offset ({self.unit_label}):")
        self.start_offset_spin = QDoubleSpinBox()
        self.start_offset_spin.setRange(0.0, max_len)
        self.start_offset_spin.setDecimals(1)
        self.start_offset_spin.setSuffix(f" {self.unit_label}")
        self.start_offset_spin.valueChanged.connect(self._update_preview)
        form.addRow(self.start_offset_label, self.start_offset_spin)

        # End Offset (MARGINS, END_LENGTH)
        self.end_offset_label = QLabel(f"End Offset ({self.unit_label}):")
        self.end_offset_spin = QDoubleSpinBox()
        self.end_offset_spin.setRange(0.0, max_len)
        self.end_offset_spin.setDecimals(1)
        self.end_offset_spin.setSuffix(f" {self.unit_label}")
        self.end_offset_spin.valueChanged.connect(self._update_preview)
        form.addRow(self.end_offset_label, self.end_offset_spin)

        # Covering Length (START_LENGTH, END_LENGTH)
        self.length_label = QLabel(f"Covering Length ({self.unit_label}):")
        self.length_spin = QDoubleSpinBox()
        self.length_spin.setRange(0.1, max_len)
        self.length_spin.setDecimals(1)
        self.length_spin.setSuffix(f" {self.unit_label}")
        self.length_spin.setValue(min(50.0, max(1.0, float(self.bundle_data.get("length_mm", 50.0)))))
        self.length_spin.valueChanged.connect(self._update_preview)
        form.addRow(self.length_label, self.length_spin)

        layout.addLayout(form)

        # Live calculated span preview
        self.preview_label = QLabel()
        self.preview_label.setStyleSheet(
            "color: #2c3e50; font-weight: bold; padding: 6px; background: #eef3f7; border-radius: 4px;"
        )
        layout.addWidget(self.preview_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, Qt.Horizontal, self)
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _load_existing(self, cov: dict):
        p_num = str(cov.get("part_number", "")).strip()
        matched_idx = -1
        for i in range(self.part_combo.count()):
            if self.part_combo.itemData(i) == p_num:
                matched_idx = i
                break
        if matched_idx >= 0:
            self.part_combo.setCurrentIndex(matched_idx)
        else:
            self.part_combo.setEditText(p_num)

        mode = str(cov.get("mode", "MARGINS")).upper().strip()

        # Convert legacy RATIO coverings into MARGINS offsets so they can be edited cleanly
        if mode == "RATIO":
            helper = HarnessProjectModel()
            span = helper.resolve_covering_span(self.bundle_data, cov)
            bundle_len = float(self.bundle_data.get("length_mm", 0.0))
            self.mode_combo.setCurrentText("MARGINS")
            self.anchor_combo.setCurrentIndex(0)
            self.start_offset_spin.setValue(span["start_mm"])
            self.end_offset_spin.setValue(max(0.0, round(bundle_len - span["end_mm"], 2)))
            return

        m_idx = self.mode_combo.findText(mode)
        if m_idx >= 0:
            self.mode_combo.setCurrentIndex(m_idx)

        anchor = cov.get("anchor_node_id")
        if anchor:
            for i in range(self.anchor_combo.count()):
                if self.anchor_combo.itemData(i) == anchor:
                    self.anchor_combo.setCurrentIndex(i)
                    break

        self.start_offset_spin.setValue(float(cov.get("start_offset_mm", 0.0)))
        self.end_offset_spin.setValue(float(cov.get("end_offset_mm", 0.0)))
        if cov.get("length_mm") is not None:
            self.length_spin.setValue(float(cov.get("length_mm", 50.0)))

    def _on_mode_changed(self, mode: str):
        mode = mode.upper().strip()
        is_margins = mode == "MARGINS"
        is_start_len = mode == "START_LENGTH"
        is_end_len = mode == "END_LENGTH"

        self.start_offset_label.setVisible(is_margins or is_start_len)
        self.start_offset_spin.setVisible(is_margins or is_start_len)

        self.end_offset_label.setVisible(is_margins or is_end_len)
        self.end_offset_spin.setVisible(is_margins or is_end_len)

        self.length_label.setVisible(is_start_len or is_end_len)
        self.length_spin.setVisible(is_start_len or is_end_len)

        self._update_preview()

    def _resolved_part_number(self) -> str:
        idx = self.part_combo.currentIndex()
        txt = self.part_combo.currentText().strip()
        if idx >= 0 and txt == self.part_combo.itemText(idx):
            data_val = self.part_combo.itemData(idx)
            if data_val:
                return str(data_val).strip()
        return txt.split(" - ")[0].strip()

    def _build_covering_dict(self) -> dict:
        cov_id = (
            self.existing_covering.get("covering_id")
            if self.existing_covering and self.existing_covering.get("covering_id")
            else f"COV-{uuid.uuid4().hex[:4].upper()}"
        )
        mode = self.mode_combo.currentText().upper().strip()
        cov: dict = {
            "covering_id": cov_id,
            "part_number": self._resolved_part_number(),
            "mode": mode,
            "anchor_node_id": self.anchor_combo.currentData(),
        }

        if mode == "MARGINS":
            cov["start_offset_mm"] = round(self.start_offset_spin.value(), 2)
            cov["end_offset_mm"] = round(self.end_offset_spin.value(), 2)
        elif mode == "START_LENGTH":
            cov["start_offset_mm"] = round(self.start_offset_spin.value(), 2)
            cov["length_mm"] = round(self.length_spin.value(), 2)
        elif mode == "END_LENGTH":
            cov["end_offset_mm"] = round(self.end_offset_spin.value(), 2)
            cov["length_mm"] = round(self.length_spin.value(), 2)

        return cov

    def _update_preview(self):
        cov = self._build_covering_dict()
        helper = HarnessProjectModel()
        span = helper.resolve_covering_span(self.bundle_data, cov)
        start_id = self.bundle_data.get("start_node_id", "Start")
        end_id = self.bundle_data.get("end_node_id", "End")
        s_ref = self.node_ref_map.get(start_id, start_id)
        e_ref = self.node_ref_map.get(end_id, end_id)

        self.preview_label.setText(
            f"Resolved ({s_ref} → {e_ref}): {span['start_mm']:.1f} to {span['end_mm']:.1f} {self.unit_label} "
            f"(Length: {span['length_mm']:.1f} {self.unit_label})"
        )

    def _validate_and_accept(self):
        cov = self._build_covering_dict()
        if not cov["part_number"]:
            QMessageBox.warning(self, "Missing Part Number", "Please enter or select a covering part number.")
            return

        bundle_len = float(self.bundle_data.get("length_mm", 0.0))
        if bundle_len > 0:
            helper = HarnessProjectModel()
            span = helper.resolve_covering_span(self.bundle_data, cov)
            if span["start_mm"] < 0 or span["end_mm"] > bundle_len or span["length_mm"] <= 0:
                QMessageBox.warning(
                    self,
                    "Out of Bounds",
                    f"Covering span ({span['start_mm']:.1f} to {span['end_mm']:.1f} {self.unit_label}) "
                    f"must fit within bundle length (0 to {bundle_len:.1f} {self.unit_label}).",
                )
                return

        self.accept()

    def get_covering(self) -> dict:
        return self._build_covering_dict()
class FastenerEditorDialog(QDialog):
    """Modal window for adding or editing a bundle fastener / fixture (CLIP, GROMMET, TIE, LABEL)."""

    def __init__(
        self,
        bundle_data: dict,
        node_ref_map: Dict[str, str],
        unit_label: str = "mm",
        existing_fixture: Optional[dict] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.bundle_data = bundle_data
        self.node_ref_map = node_ref_map
        self.unit_label = unit_label
        self.existing_fixture = existing_fixture

        is_edit = existing_fixture is not None
        self.setWindowTitle(f"{'Edit' if is_edit else 'Add'} Fastener / Fixture")
        self.setMinimumWidth(360)

        self._init_ui()
        if existing_fixture:
            self._load_existing(existing_fixture)

    def _init_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.type_combo = QComboBox()
        self.type_combo.addItems(["CLIP", "GROMMET", "TIE", "LABEL"])
        form.addRow("Fastener Type:", self.type_combo)

        self.part_input = QLineEdit()
        self.part_input.setPlaceholderText("e.g., CLP-1420-BLK")
        form.addRow("Part Number:", self.part_input)

        self.anchor_combo = QComboBox()
        start_id = self.bundle_data.get("start_node_id", "")
        end_id = self.bundle_data.get("end_node_id", "")
        self.anchor_combo.addItem(f"{self.node_ref_map.get(start_id, start_id)} (Start)", start_id)
        self.anchor_combo.addItem(f"{self.node_ref_map.get(end_id, end_id)} (End)", end_id)
        form.addRow("Anchor Node:", self.anchor_combo)

        max_len = max(10000.0, float(self.bundle_data.get("length_mm", 0.0)))
        default_off = round(float(self.bundle_data.get("length_mm", 0.0)) * 0.5, 1)

        self.offset_spin = QDoubleSpinBox()
        self.offset_spin.setRange(0.0, max_len)
        self.offset_spin.setDecimals(1)
        self.offset_spin.setSuffix(f" {self.unit_label}")
        self.offset_spin.setValue(default_off)
        form.addRow(f"Offset ({self.unit_label}):", self.offset_spin)

        self.tol_plus_spin = QDoubleSpinBox()
        self.tol_plus_spin.setRange(0.0, 100.0)
        self.tol_plus_spin.setDecimals(1)
        self.tol_plus_spin.setSuffix(f" {self.unit_label}")
        self.tol_plus_spin.setValue(2.0)
        form.addRow("Tolerance (+):", self.tol_plus_spin)

        self.tol_minus_spin = QDoubleSpinBox()
        self.tol_minus_spin.setRange(0.0, 100.0)
        self.tol_minus_spin.setDecimals(1)
        self.tol_minus_spin.setSuffix(f" {self.unit_label}")
        self.tol_minus_spin.setValue(2.0)
        form.addRow("Tolerance (-):", self.tol_minus_spin)

        self.orientation_combo = QComboBox()
        self.orientation_combo.addItems(list(HarnessProjectModel.VALID_ORIENTATIONS))
        form.addRow("Orientation:", self.orientation_combo)

        self.ref_check = QCheckBox("Reference Dimension Only")
        form.addRow("", self.ref_check)

        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, Qt.Horizontal, self)
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _load_existing(self, fx: dict):
        t_idx = self.type_combo.findText(str(fx.get("fixture_type", "CLIP")).upper())
        if t_idx >= 0:
            self.type_combo.setCurrentIndex(t_idx)

        self.part_input.setText(str(fx.get("part_number", "")))

        anchor = fx.get("anchor_node_id")
        if anchor:
            for i in range(self.anchor_combo.count()):
                if self.anchor_combo.itemData(i) == anchor:
                    self.anchor_combo.setCurrentIndex(i)
                    break

        self.offset_spin.setValue(float(fx.get("offset_mm", 0.0)))
        self.tol_plus_spin.setValue(float(fx.get("tol_plus_mm", 2.0)))
        self.tol_minus_spin.setValue(float(fx.get("tol_minus_mm", 2.0)))

        o_idx = self.orientation_combo.findText(str(fx.get("orientation", "front")).lower())
        if o_idx >= 0:
            self.orientation_combo.setCurrentIndex(o_idx)

        self.ref_check.setChecked(bool(fx.get("is_reference", False)))

    def _validate_and_accept(self):
        bundle_len = float(self.bundle_data.get("length_mm", 0.0))
        if bundle_len > 0 and self.offset_spin.value() > bundle_len:
            QMessageBox.warning(
                self,
                "Offset Out of Bounds",
                f"Fastener offset ({self.offset_spin.value():.1f} {self.unit_label}) cannot exceed "
                f"bundle length ({bundle_len:.1f} {self.unit_label}).",
            )
            return
        self.accept()

    def get_fixture(self) -> dict:
        fix_id = (
            self.existing_fixture.get("fixture_id")
            if self.existing_fixture and self.existing_fixture.get("fixture_id")
            else f"FIX-{uuid.uuid4().hex[:4].upper()}"
        )
        return {
            "fixture_id": fix_id,
            "fixture_type": self.type_combo.currentText().upper().strip(),
            "part_number": self.part_input.text().strip() or "GENERIC-FIX",
            "anchor_node_id": self.anchor_combo.currentData(),
            "offset_mm": round(self.offset_spin.value(), 2),
            "tol_plus_mm": round(self.tol_plus_spin.value(), 2),
            "tol_minus_mm": round(self.tol_minus_spin.value(), 2),
            "orientation": self.orientation_combo.currentText().lower().strip(),
            "is_reference": self.ref_check.isChecked(),
        }


class BundlePropertiesDialog(QDialog):
    """Properties, protective coverings, and fasteners manager dialog for harness bundles."""

    def __init__(self, bundle_data: dict, parent=None, project_model: Optional[HarnessProjectModel] = None):
        super().__init__(parent)
        self.bundle_data = bundle_data
        self.project_model = project_model or getattr(parent, "current_project", None)

        # Work on deep copies until user confirms OK
        self._coverings = copy.deepcopy(bundle_data.get("coverings", []))
        self._fixtures = copy.deepcopy(bundle_data.get("fixtures", []))

        self.setWindowTitle(f"Bundle Properties - {bundle_data.get('bundle_id', 'Bundle')}")
        self.resize(680, 560)

        self._init_ui()

    def _get_unit_label(self) -> str:
        if self.project_model:
            units = str(self.project_model.data.get("units", "MM_AWG")).upper()
            return "in" if units.startswith("INCH") else "mm"
        return "mm"

    def _get_node_ref_map(self) -> Dict[str, str]:
        if self.project_model:
            return {
                n["node_id"]: n.get("ref_designator", n["node_id"])
                for n in self.project_model.data.get("nodes", [])
            }
        start_id = self.bundle_data.get("start_node_id", "Start")
        end_id = self.bundle_data.get("end_node_id", "End")
        return {start_id: start_id, end_id: end_id}

    def _current_bundle_snapshot(self) -> dict:
        snap = dict(self.bundle_data)
        try:
            snap["length_mm"] = float(self.len_input.text())
        except ValueError:
            pass
        return snap

    def _init_ui(self):
        layout = QVBoxLayout(self)
        unit_lbl = self._get_unit_label()
        node_refs = self._get_node_ref_map()

        form_layout = QFormLayout()
        self.id_input = QLineEdit(self.bundle_data.get("bundle_id", ""))
        self.id_input.setReadOnly(True)
        form_layout.addRow("Bundle ID:", self.id_input)

        start_id = self.bundle_data.get("start_node_id", "")
        end_id = self.bundle_data.get("end_node_id", "")
        endpoints_lbl = QLabel(f"{node_refs.get(start_id, start_id)}  →  {node_refs.get(end_id, end_id)}")
        form_layout.addRow("Endpoints:", endpoints_lbl)

        self.len_input = QLineEdit(str(self.bundle_data.get("length_mm", 0.0)))
        self.len_input.textChanged.connect(self._populate_covering_table)
        form_layout.addRow(f"Calculated Length ({unit_lbl}):", self.len_input)

        layout.addLayout(form_layout)

        # 1. Coverings Assignment Group
        cov_group = QGroupBox("Applied Protective Coverings (Sleeving / Tubing / Tape)")
        cov_layout = QVBoxLayout(cov_group)

        self.cov_table = QTableWidget()
        self.cov_table.setColumnCount(5)
        self.cov_table.setHorizontalHeaderLabels(["Part Number", "Description", "Mode", "Anchor", "Span Details"])
        self.cov_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.cov_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.cov_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.cov_table.doubleClicked.connect(self._edit_covering_row)
        cov_layout.addWidget(self.cov_table)

        cov_btn_row = QHBoxLayout()
        self.add_cov_btn = QPushButton("Add Covering...")
        self.add_cov_btn.clicked.connect(self._add_covering_row)
        cov_btn_row.addWidget(self.add_cov_btn)

        self.edit_cov_btn = QPushButton("Edit Selected...")
        self.edit_cov_btn.clicked.connect(self._edit_covering_row)
        cov_btn_row.addWidget(self.edit_cov_btn)

        self.del_cov_btn = QPushButton("Remove Selected")
        self.del_cov_btn.clicked.connect(self._del_covering_row)
        cov_btn_row.addWidget(self.del_cov_btn)

        cov_layout.addLayout(cov_btn_row)
        layout.addWidget(cov_group)

        # 2. Fasteners / Fixtures Assignment Group
        fix_group = QGroupBox("Applied Fasteners & Fixtures (Clips / Grommets / Ties / Labels)")
        fix_layout = QVBoxLayout(fix_group)

        self.fix_table = QTableWidget()
        self.fix_table.setColumnCount(6)
        self.fix_table.setHorizontalHeaderLabels(["Type", "Part Number", "Anchor", "Offset", "Tolerance", "Orientation"])
        self.fix_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.fix_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.fix_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.fix_table.doubleClicked.connect(self._edit_fixture_row)
        fix_layout.addWidget(self.fix_table)

        fix_btn_row = QHBoxLayout()
        self.add_fix_btn = QPushButton("Add Fastener...")
        self.add_fix_btn.clicked.connect(self._add_fixture_row)
        fix_btn_row.addWidget(self.add_fix_btn)

        self.edit_fix_btn = QPushButton("Edit Selected...")
        self.edit_fix_btn.clicked.connect(self._edit_fixture_row)
        fix_btn_row.addWidget(self.edit_fix_btn)

        self.del_fix_btn = QPushButton("Remove Selected")
        self.del_fix_btn.clicked.connect(self._del_fixture_row)
        fix_btn_row.addWidget(self.del_fix_btn)

        fix_layout.addLayout(fix_btn_row)
        layout.addWidget(fix_group)

        self._populate_covering_table()
        self._populate_fixture_table()

        # Dialog Buttons
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, Qt.Horizontal, self)
        buttons.accepted.connect(self.save_data)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _format_covering_span(self, cov: dict) -> str:
        unit = self._get_unit_label()
        mode = str(cov.get("mode", "RATIO")).upper()
        helper = self.project_model or HarnessProjectModel()
        span = helper.resolve_covering_span(self._current_bundle_snapshot(), cov)

        if mode == "RATIO":
            return f"{int(round(cov.get('start_ratio', 0.0) * 100))}% – {int(round(cov.get('end_ratio', 1.0) * 100))}%"
        if mode == "MARGINS":
            return (
                f"Margins: {cov.get('start_offset_mm', 0.0):g} / {cov.get('end_offset_mm', 0.0):g} {unit} "
                f"({span['start_mm']:g}–{span['end_mm']:g} {unit})"
            )
        if mode == "START_LENGTH":
            return (
                f"+{cov.get('start_offset_mm', 0.0):g} {unit}, L={cov.get('length_mm', 0.0):g} {unit} "
                f"({span['start_mm']:g}–{span['end_mm']:g} {unit})"
            )
        if mode == "END_LENGTH":
            return (
                f"-{cov.get('end_offset_mm', 0.0):g} {unit}, L={cov.get('length_mm', 0.0):g} {unit} "
                f"({span['start_mm']:g}–{span['end_mm']:g} {unit})"
            )
        return f"{span['start_mm']:g} – {span['end_mm']:g} {unit}"

    def _populate_covering_table(self):
        master_coverings = {c["part_number"]: c for c in (DatabaseManager.get_coverings() or [])}
        node_refs = self._get_node_ref_map()

        self.cov_table.setRowCount(len(self._coverings))
        for row, cov in enumerate(self._coverings):
            p_num = cov.get("part_number", "")
            master_info = master_coverings.get(p_num, {})
            desc = master_info.get("description", "Custom Covering")
            mode = str(cov.get("mode", "RATIO")).upper()
            anchor_id = cov.get("anchor_node_id")
            anchor_str = "-" if mode == "RATIO" or not anchor_id else node_refs.get(anchor_id, anchor_id)

            self.cov_table.setItem(row, 0, QTableWidgetItem(p_num))
            self.cov_table.setItem(row, 1, QTableWidgetItem(desc))
            self.cov_table.setItem(row, 2, QTableWidgetItem(mode))
            self.cov_table.setItem(row, 3, QTableWidgetItem(anchor_str))
            self.cov_table.setItem(row, 4, QTableWidgetItem(self._format_covering_span(cov)))

    def _populate_fixture_table(self):
        node_refs = self._get_node_ref_map()
        unit = self._get_unit_label()

        self.fix_table.setRowCount(len(self._fixtures))
        for row, fx in enumerate(self._fixtures):
            ftype = str(fx.get("fixture_type", "CLIP")).upper()
            p_num = str(fx.get("part_number", ""))
            anchor_id = fx.get("anchor_node_id", "")
            anchor_str = node_refs.get(anchor_id, anchor_id)
            offset_val = float(fx.get("offset_mm", 0.0))
            is_ref = bool(fx.get("is_reference", False))
            offset_str = f"({offset_val:g} {unit})" if is_ref else f"{offset_val:g} {unit}"

            tol_p = float(fx.get("tol_plus_mm", 2.0))
            tol_m = float(fx.get("tol_minus_mm", 2.0))
            tol_str = "REF" if is_ref else (f"±{tol_p:g}" if abs(tol_p - tol_m) < 1e-6 else f"+{tol_p:g}/-{tol_m:g}")
            orient_str = str(fx.get("orientation", "front")).capitalize()

            self.fix_table.setItem(row, 0, QTableWidgetItem(ftype))
            self.fix_table.setItem(row, 1, QTableWidgetItem(p_num))
            self.fix_table.setItem(row, 2, QTableWidgetItem(anchor_str))
            self.fix_table.setItem(row, 3, QTableWidgetItem(offset_str))
            self.fix_table.setItem(row, 4, QTableWidgetItem(tol_str))
            self.fix_table.setItem(row, 5, QTableWidgetItem(orient_str))

    # --- Covering Actions ---

    def _add_covering_row(self):
        dlg = CoveringEditorDialog(
            self._current_bundle_snapshot(),
            self._get_node_ref_map(),
            unit_label=self._get_unit_label(),
            parent=self,
        )
        if dlg.exec_() == QDialog.Accepted:
            self._coverings.append(dlg.get_covering())
            self._populate_covering_table()

    def _edit_covering_row(self):
        row = self.cov_table.currentRow()
        if row < 0 or row >= len(self._coverings):
            return
        dlg = CoveringEditorDialog(
            self._current_bundle_snapshot(),
            self._get_node_ref_map(),
            unit_label=self._get_unit_label(),
            existing_covering=self._coverings[row],
            parent=self,
        )
        if dlg.exec_() == QDialog.Accepted:
            self._coverings[row] = dlg.get_covering()
            self._populate_covering_table()

    def _del_covering_row(self):
        selected_rows = sorted(set(item.row() for item in self.cov_table.selectedItems()), reverse=True)
        for row in selected_rows:
            if 0 <= row < len(self._coverings):
                self._coverings.pop(row)
        self._populate_covering_table()

    # --- Fastener / Fixture Actions ---

    def _add_fixture_row(self):
        dlg = FastenerEditorDialog(
            self._current_bundle_snapshot(),
            self._get_node_ref_map(),
            unit_label=self._get_unit_label(),
            parent=self,
        )
        if dlg.exec_() == QDialog.Accepted:
            self._fixtures.append(dlg.get_fixture())
            self._populate_fixture_table()

    def _edit_fixture_row(self):
        row = self.fix_table.currentRow()
        if row < 0 or row >= len(self._fixtures):
            return
        dlg = FastenerEditorDialog(
            self._current_bundle_snapshot(),
            self._get_node_ref_map(),
            unit_label=self._get_unit_label(),
            existing_fixture=self._fixtures[row],
            parent=self,
        )
        if dlg.exec_() == QDialog.Accepted:
            self._fixtures[row] = dlg.get_fixture()
            self._populate_fixture_table()

    def _del_fixture_row(self):
        selected_rows = sorted(set(item.row() for item in self.fix_table.selectedItems()), reverse=True)
        for row in selected_rows:
            if 0 <= row < len(self._fixtures):
                self._fixtures.pop(row)
        self._populate_fixture_table()

    def save_data(self):
        try:
            self.bundle_data["length_mm"] = float(self.len_input.text())
        except ValueError:
            QMessageBox.warning(self, "Invalid Length", "Please enter a valid numeric bundle length.")
            return

        self.bundle_data["coverings"] = copy.deepcopy(self._coverings)
        self.bundle_data["fixtures"] = copy.deepcopy(self._fixtures)
        self.accept()