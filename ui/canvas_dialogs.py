from PyQt5.QtWidgets import QDialog,QFormLayout,QCheckBox,QSpinBox,QDoubleSpinBox,QDialogButtonBox
class ReferencePdfDialog(QDialog):
    """Dialog for adjusting reference PDF underlay scale, position, page, opacity, and visibility."""

    def __init__(self, ref_cfg: dict, page_count: int = 1, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Reference PDF Underlay Settings")
        self.setMinimumWidth(320)

        layout = QFormLayout(self)

        self.visible_check = QCheckBox("Show Reference PDF")
        self.visible_check.setChecked(bool(ref_cfg.get("visible", True)))
        layout.addRow("", self.visible_check)

        self.page_spin = QSpinBox()
        self.page_spin.setRange(1, max(1, page_count))
        self.page_spin.setValue(int(ref_cfg.get("page_index", 0)) + 1)
        layout.addRow("Page:", self.page_spin)

        self.scale_spin = QDoubleSpinBox()
        self.scale_spin.setRange(0.001, 1000.0)
        self.scale_spin.setDecimals(4)
        self.scale_spin.setSingleStep(0.05)
        self.scale_spin.setValue(float(ref_cfg.get("scale", 1.0)))
        layout.addRow("Scale Factor:", self.scale_spin)

        self.x_spin = QDoubleSpinBox()
        self.x_spin.setRange(-100000.0, 100000.0)
        self.x_spin.setDecimals(1)
        self.x_spin.setValue(float(ref_cfg.get("x", 0.0)))
        layout.addRow("Offset X (px):", self.x_spin)

        self.y_spin = QDoubleSpinBox()
        self.y_spin.setRange(-100000.0, 100000.0)
        self.y_spin.setDecimals(1)
        self.y_spin.setValue(float(ref_cfg.get("y", 0.0)))
        layout.addRow("Offset Y (px):", self.y_spin)

        self.opacity_spin = QDoubleSpinBox()
        self.opacity_spin.setRange(0.05, 1.0)
        self.opacity_spin.setDecimals(2)
        self.opacity_spin.setSingleStep(0.05)
        self.opacity_spin.setValue(float(ref_cfg.get("opacity", 0.5)))
        layout.addRow("Opacity:", self.opacity_spin)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def get_values(self) -> dict:
        return {
            "visible": self.visible_check.isChecked(),
            "page_index": self.page_spin.value() - 1,
            "scale": self.scale_spin.value(),
            "x": self.x_spin.value(),
            "y": self.y_spin.value(),
            "opacity": self.opacity_spin.value(),
        }