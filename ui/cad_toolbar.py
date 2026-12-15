import math
from PyQt5.QtWidgets import QToolBar, QAction, QWidget, QSizePolicy, QLabel
from PyQt5.QtCore import Qt, QPointF
from PyQt5.QtGui import QIcon, QPixmap, QPainter, QPen, QColor, QPolygonF


class CadIconFactory:
    """Generates crisp, DPI-aware vector QIcons with Normal (inactive) and On (active) states."""

    @staticmethod
    def _build_state_icon(draw_fn, size: int = 18) -> QIcon:
        icon = QIcon()
        # Inactive state: muted light-gray stroke
        pm_off = QPixmap(size, size)
        pm_off.fill(Qt.transparent)
        p_off = QPainter(pm_off)
        p_off.setRenderHint(QPainter.Antialiasing)
        draw_fn(p_off, size, QColor("#cfd6de"), active=False)
        p_off.end()
        icon.addPixmap(pm_off, QIcon.Normal, QIcon.Off)

        # Active (checked) state: bright white/cyan stroke
        pm_on = QPixmap(size, size)
        pm_on.fill(Qt.transparent)
        p_on = QPainter(pm_on)
        p_on.setRenderHint(QPainter.Antialiasing)
        draw_fn(p_on, size, QColor("#ffffff"), active=True)
        p_on.end()
        icon.addPixmap(pm_on, QIcon.Normal, QIcon.On)
        return icon

    @classmethod
    def grid_icon(cls) -> QIcon:
        def draw(painter: QPainter, s: int, color: QColor, active: bool):
            pen = QPen(color, 1.4)
            painter.setPen(pen)
            for pos in (4, 9, 14):
                painter.drawLine(pos, 2, pos, s - 2)
                painter.drawLine(2, pos, s - 2, pos)
        return cls._build_state_icon(draw)

    @classmethod
    def ortho_snap_icon(cls) -> QIcon:
        def draw(painter: QPainter, s: int, color: QColor, active: bool):
            pen = QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            # Right-angle L-bracket + corner square
            painter.drawLine(4, 3, 4, 14)
            painter.drawLine(4, 14, 15, 14)
            painter.setPen(QPen(QColor("#5dade2") if active else color, 1.2))
            painter.drawRect(4, 9, 5, 5)
        return cls._build_state_icon(draw)

    @classmethod
    def angle_snap_icon(cls) -> QIcon:
        def draw(painter: QPainter, s: int, color: QColor, active: bool):
            pen = QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap)
            painter.setPen(pen)
            origin = QPointF(3, 14)
            # Base horizontal ray & 45-degree polar ray
            painter.drawLine(origin, QPointF(15, 14))
            painter.drawLine(origin, QPointF(13, 4))
            # Polar arc
            arc_pen = QPen(QColor("#5dade2") if active else color, 1.3)
            painter.setPen(arc_pen)
            painter.drawArc(-5, 6, 16, 16, 0 * 16, 45 * 16)
        return cls._build_state_icon(draw)

    @classmethod
    def draw_branch_icon(cls) -> QIcon:
        def draw(painter: QPainter, s: int, color: QColor, active: bool):
            pen = QPen(color, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            p1, p2, p3 = QPointF(3, 14), QPointF(9, 8), QPointF(15, 4)
            painter.drawLine(p1, p2)
            painter.drawLine(p2, p3)
            # Vertex nodes
            painter.setBrush(QColor("#2ecc71") if active else color)
            for pt in (p1, p2, p3):
                painter.drawEllipse(pt, 2.0, 2.0)
        return cls._build_state_icon(draw)


class CadDraftingToolbar(QToolBar):
    """AutoCAD-style bottom drafting toolbar bound two-way to HarnessCADCanvas."""

    def __init__(self, canvas, parent=None):
        super().__init__("CAD Drafting Controls", parent)
        self.canvas = canvas
        self.setObjectName("CadDraftingToolbar")
        self.setMovable(False)
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)

        self.setStyleSheet("""
            QToolBar {
                background-color: #2b3036;
                border-top: 1px solid #1e2226;
                spacing: 6px;
                padding: 4px 8px;
            }
            QToolButton {
                color: #cfd6de;
                background-color: #363c44;
                border: 1px solid #454d57;
                border-radius: 3px;
                padding: 4px 10px;
                font-family: "Segoe UI";
                font-size: 9pt;
                font-weight: bold;
            }
            QToolButton:hover {
                background-color: #424952;
                border-color: #5c6673;
            }
            QToolButton:checked {
                color: #ffffff;
                background-color: #1f78b4;
                border: 1px solid #3498db;
            }
        """)

        # 1. Show/Hide Grid (F7)
        self.grid_action = QAction(CadIconFactory.grid_icon(), "Grid [F7]", self)
        self.grid_action.setCheckable(True)
        self.grid_action.setChecked(self.canvas.show_grid)
        self.grid_action.setShortcut("F7")
        self.grid_action.setToolTip("Show or hide background engineering grid (F7)")
        self.grid_action.toggled.connect(self.canvas.set_grid_visible)
        self.canvas.gridToggled.connect(self.grid_action.setChecked)
        self.addAction(self.grid_action)

        # 2. Ortho Snap 90° (F8)
        self.ortho_snap_action = QAction(CadIconFactory.ortho_snap_icon(), "Ortho [F8]", self)
        self.ortho_snap_action.setCheckable(True)
        self.ortho_snap_action.setChecked(self.canvas.ortho_snap)
        self.ortho_snap_action.setShortcut("F8")
        self.ortho_snap_action.setToolTip("Constrain branch drawing to 90° orthogonal angles (F8)")
        self.ortho_snap_action.toggled.connect(self._on_ortho_toggled)
        self.canvas.orthoSnapToggled.connect(self.ortho_snap_action.setChecked)
        self.addAction(self.ortho_snap_action)

        # 3. Polar / Angle Snap 15° (F10)
        self.angle_snap_action = QAction(CadIconFactory.angle_snap_icon(), "Angle Snap [F10]", self)
        self.angle_snap_action.setCheckable(True)
        self.angle_snap_action.setChecked(self.canvas.snap_angles)
        self.angle_snap_action.setShortcut("F10")
        self.angle_snap_action.setToolTip("Toggle 15° magnetic branch angle snapping (F10)")
        self.angle_snap_action.toggled.connect(self._on_angle_snap_toggled)
        self.canvas.angleSnapToggled.connect(self.angle_snap_action.setChecked)
        self.addAction(self.angle_snap_action)

        self.addSeparator()

        # 4. Polyline Branch Draw Mode (D)
        self.draw_mode_action = QAction(CadIconFactory.draw_branch_icon(), "Draw Branch [D]", self)
        self.draw_mode_action.setCheckable(True)
        self.draw_mode_action.setChecked(self.canvas.polyline_draw_mode)
        self.draw_mode_action.setShortcut("D")
        self.draw_mode_action.setToolTip("Interactive polyline branch drawing mode (D | Enter to finish, Esc to cancel)")
        self.draw_mode_action.toggled.connect(self.canvas.set_polyline_draw_mode)
        self.canvas.polylineDrawModeToggled.connect(self.draw_mode_action.setChecked)
        self.addAction(self.draw_mode_action)
        
        # --- Far-Right AutoCAD Coordinate & Zoom Readout ---
        spacer = QWidget(self)
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.addWidget(spacer)

        readout_style = """
            QLabel {
                color: #e6ecf2;
                background-color: #21252b;
                border: 1px solid #3c434d;
                border-radius: 3px;
                padding: 3px 10px;
                font-family: "Consolas", "Segoe UI", monospace;
                font-size: 9pt;
            }
        """

        self.coord_label = QLabel("X:    0.0   Y:    0.0 mm", self)
        self.coord_label.setMinimumWidth(195)
        self.coord_label.setAlignment(Qt.AlignCenter)
        self.coord_label.setStyleSheet(readout_style)
        self.coord_label.setToolTip("Cursor scene coordinates (mm)")
        self.addWidget(self.coord_label)

        self.zoom_label = QLabel("Zoom: 100%", self)
        self.zoom_label.setMinimumWidth(95)
        self.zoom_label.setAlignment(Qt.AlignCenter)
        self.zoom_label.setStyleSheet(readout_style)
        self.zoom_label.setToolTip("Current viewport zoom level (Double-click to reset to 100%)")
        self.zoom_label.mouseDoubleClickEvent = lambda _ev: self._reset_canvas_zoom()
        self.addWidget(self.zoom_label)

        # Wire canvas telemetry signals
        self.canvas.cursorMoved.connect(self.update_coordinates)
        self.canvas.zoomChanged.connect(self.update_zoom)
        self.update_zoom(self.canvas.transform().m11() * 100.0)
    def update_coordinates(self, x: float, y: float):
        self.coord_label.setText(f"X: {x:7.1f}   Y: {y:7.1f} mm")

    def update_zoom(self, zoom_percent: float):
        self.zoom_label.setText(f"Zoom: {zoom_percent:.0f}%")

    def _reset_canvas_zoom(self):
        if hasattr(self.canvas, "reset_zoom"):
            self.canvas.reset_zoom()
        else:
            self.canvas.resetTransform()
            self.update_zoom(100.0)
    def _on_ortho_toggled(self, enabled: bool):
        """Enables Ortho Snap and turns off Polar Angle Snap to mirror AutoCAD F8/F10 behavior."""
        self.canvas.set_ortho_snap_enabled(enabled)
        if enabled and self.canvas.snap_angles:
            self.canvas.set_angle_snap_enabled(False)

    def _on_angle_snap_toggled(self, enabled: bool):
        """Enables Polar Angle Snap and turns off Ortho Snap when toggled on."""
        self.canvas.set_angle_snap_enabled(enabled)
        if enabled and self.canvas.ortho_snap:
            self.canvas.set_ortho_snap_enabled(False)
    def bind_canvas(self, canvas):
        """Rebinds toolbar toggles and telemetry readouts to whichever QGraphicsView tab is active."""
        if self.canvas is not None:
            for sig, slot in (
                (self.canvas.gridToggled, self.grid_action.setChecked),
                (self.canvas.orthoSnapToggled, self.ortho_snap_action.setChecked),
                (self.canvas.angleSnapToggled, self.angle_snap_action.setChecked),
                (self.canvas.polylineDrawModeToggled, self.draw_mode_action.setChecked),
                (self.canvas.cursorMoved, self.update_coordinates),
                (self.canvas.zoomChanged, self.update_zoom),
            ):
                try:
                    sig.disconnect(slot)
                except TypeError:
                    pass

        self.canvas = canvas
        self.grid_action.setChecked(canvas.show_grid)
        self.ortho_snap_action.setChecked(canvas.ortho_snap)
        self.angle_snap_action.setChecked(canvas.snap_angles)
        self.draw_mode_action.setChecked(canvas.polyline_draw_mode)
        self.update_zoom(canvas.transform().m11() * 100.0)

        canvas.gridToggled.connect(self.grid_action.setChecked)
        canvas.orthoSnapToggled.connect(self.ortho_snap_action.setChecked)
        canvas.angleSnapToggled.connect(self.angle_snap_action.setChecked)
        canvas.polylineDrawModeToggled.connect(self.draw_mode_action.setChecked)
        canvas.cursorMoved.connect(self.update_coordinates)
        canvas.zoomChanged.connect(self.update_zoom)