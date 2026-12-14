from PyQt5.QtWidgets import (QGraphicsView, QGraphicsScene, QGraphicsRectItem, QGraphicsTextItem, QGraphicsItem,
                                QGraphicsLineItem,QGraphicsEllipseItem,QGraphicsItemGroup,QStyle,QLineEdit,
                                 QMenu, QInputDialog, QMessageBox,QDialog,QFormLayout, QComboBox, QDoubleSpinBox, 
                                 QCheckBox, QDialogButtonBox,QGraphicsPolygonItem,QGraphicsPathItem,QApplication,
                                 QGraphicsPixmapItem , QFileDialog)
from PyQt5.QtCore import Qt, QPointF, pyqtSignal,QPoint,QRectF
from PyQt5.QtGui import QPen, QBrush, QColor, QFont, QWheelEvent, QPainter,QPixmap,QTransform,QPolygonF,QPainterPath,QImage
from core.harness_model import HarnessProjectModel
import math
import pymupdf  # PyMuPDF
import os
from copy import deepcopy
from database import DatabaseManager
from commands.harness_commands import MergeCommand
from ui.bundle_dialog import BundlePropertiesDialog
import uuid
from typing import Optional
from ui.canvas_dialogs import ReferencePdfDialog

_DXF_PATH_CACHE = {}  # { (file_path, scale): QPainterPath }
import ezdxf

def load_dxf_symbol_path(
    dxf_path: str,
    target_height: Optional[float] = None,
    dxf_scale: float = 1.0,
) -> Optional[QPainterPath]:
    """Parses a 2D DXF file into a QPainterPath anchored at (0,0) and scaled to target_height."""
    if not dxf_path or not os.path.exists(dxf_path):
        return None

    cache_key = (
        os.path.abspath(dxf_path),
        round(float(target_height), 3) if target_height is not None else None,
        float(dxf_scale),
    )
    if cache_key in _DXF_PATH_CACHE:
        return _DXF_PATH_CACHE[cache_key]

    try:
        doc = ezdxf.readfile(dxf_path)
        msp = doc.modelspace()
    except Exception as exc:
        print(f"Failed to load DXF '{dxf_path}': {exc}")
        return None

    path = QPainterPath()

    def to_qt(x: float, y: float) -> QPointF:
        # DXF +Y is up; Qt scene +Y is down
        return QPointF(x, -y)

    def add_entity(e):
        etype = e.dxftype()
        if etype == "LINE":
            p1 = to_qt(e.dxf.start.x, e.dxf.start.y)
            p2 = to_qt(e.dxf.end.x, e.dxf.end.y)
            path.moveTo(p1)
            path.lineTo(p2)

        elif etype in ("LWPOLYLINE", "POLYLINE"):
            pts = list(e.flattening(distance=0.25)) if hasattr(e, "flattening") else []
            if not pts and etype == "LWPOLYLINE":
                pts = [(p[0], p[1]) for p in e.get_points("xy")]
            if pts:
                path.moveTo(to_qt(pts[0][0], pts[0][1]))
                for pt in pts[1:]:
                    path.lineTo(to_qt(pt[0], pt[1]))
                if getattr(e, "closed", False) or getattr(e, "is_closed", False):
                    path.closeSubpath()

        elif etype == "CIRCLE":
            cx, cy = e.dxf.center.x, e.dxf.center.y
            r = float(e.dxf.radius)
            path.addEllipse(to_qt(cx, cy), r, r)

        elif etype == "ARC":
            cx, cy = e.dxf.center.x, e.dxf.center.y
            r = float(e.dxf.radius)
            center = to_qt(cx, cy)
            rect = QRectF(center.x() - r, center.y() - r, 2 * r, 2 * r)
            start_deg = float(e.dxf.start_angle)
            end_deg = float(e.dxf.end_angle)
            sweep_deg = (end_deg - start_deg) % 360.0
            if sweep_deg == 0.0 and end_deg != start_deg:
                sweep_deg = 360.0
            path.arcMoveTo(rect, start_deg)
            path.arcTo(rect, start_deg, sweep_deg)

        elif etype in ("ELLIPSE", "SPLINE"):
            pts = list(e.flattening(distance=0.25))
            if pts:
                path.moveTo(to_qt(pts[0][0], pts[0][1]))
                for pt in pts[1:]:
                    path.lineTo(to_qt(pt[0], pt[1]))

        elif etype == "INSERT":
            for sub_e in e.virtual_entities():
                add_entity(sub_e)

    for entity in msp:
        add_entity(entity)

    # Normalize height to target_height (keeping (0, 0) fixed at the wire-entry origin)
    raw_bounds = path.boundingRect()
    raw_h = raw_bounds.height()
    if raw_h > 1e-6:
        if target_height is not None and target_height > 0:
            scale_factor = (float(target_height) / raw_h) * float(dxf_scale)
        else:
            scale_factor = float(dxf_scale)

        if abs(scale_factor - 1.0) > 1e-6:
            transform = QTransform()
            transform.scale(scale_factor, scale_factor)
            path = transform.map(path)

    _DXF_PATH_CACHE[cache_key] = path
    return path

class ReferencePdfUnderlayItem(QGraphicsPixmapItem):
    """Non-interactive AutoCAD-style PDF underlay rendered behind all harness elements."""

    def __init__(self, pixmap: QPixmap):
        super().__init__(pixmap)
        self.setZValue(-100)  # Always render behind grid overlays, bundles, wires, and nodes
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)
        self.setFlag(QGraphicsItem.ItemIsSelectable, False)
        self.setFlag(QGraphicsItem.ItemIsMovable, False)
        self.setTransformationMode(Qt.SmoothTransformation)

    def shape(self) -> QPainterPath:
        # Empty hit-test shape ensures view.itemAt() ignores the underlay completely
        return QPainterPath()

    def contains(self, point: QPointF) -> bool:
        return False
        
class BundlePatternFactory:
    """Generates seamlessly repeating pixmap patterns for harness bundle covering"""

    @staticmethod
    def create_corrugated_pattern(color_hex="#2C3E50", rib_color_hex="#7F8C8D"):
        """Generates a ribbed/corrugated texture pixmap.""" 
        pixmap = QPixmap(12, 20) 
        pixmap.fill(QColor(color_hex))

        painter = QPainter(pixmap)
        # Draw ribbed highlights/shadows 
        painter.setPen(QPen(QColor(rib_color_hex), 2)) 
        painter.drawLine(3, 0, 3, 20) 
        painter.setPen(QPen(QColor("#1A252F"), 2)) 
        painter.drawLine(9, 0, 9, 20)
        painter.end()

        return QBrush(pixmap)

    @staticmethod
    def create_pvc_pattern(color_hex="#34495E") -> QBrush:
        """Generates a smooth PVC sleeving texture."""
        pixmap = QPixmap(16, 16) 
        pixmap.fill(QColor(color_hex))

        painter = QPainter(pixmap)
        # Subtle longitudinal sheen lines 
        painter.setPen(QPen(QColor("#5D6D7E"), 1)) 
        painter.drawLine(0, 4, 16, 4) 
        painter.end()

        return QBrush(pixmap)

    @staticmethod
    def create_tape_pattern(color_hex="#1C2833") -> QBrush:
        """Generates a diagonal spiraled tape wrap texture.""" 
        pixmap = QPixmap(16, 16) 
        pixmap.fill(QColor(color_hex))

        painter = QPainter(pixmap) 
        painter.setPen(QPen(QColor("#566573"), 1.5)) 
        # Spiral wrap lines
        painter.drawLine(0, 16, 16, 0)
        painter.end()

        return QBrush(pixmap)

class FixtureDialog(QDialog):
    """Modal dialog for configuring a point fixture (clip, grommet, tie, label) on a bundle."""

    def __init__(self, bundle_data: dict, node_ref_map: dict, default_anchor_id: str,
                 default_offset_mm: float, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Add Fixture to {bundle_data.get('bundle_id', 'Bundle')}")
        self.setMinimumWidth(320)

        layout = QFormLayout(self)

        self.type_combo = QComboBox()
        self.type_combo.addItems(["CLIP", "GROMMET", "TIE", "LABEL"])
        layout.addRow("Fixture Type:", self.type_combo)

        self.part_input = QLineEdit()
        self.part_input.setPlaceholderText("e.g., CLP-1420-BLK")
        layout.addRow("Part Number:", self.part_input)

        self.anchor_combo = QComboBox()
        start_id = bundle_data.get("start_node_id", "")
        end_id = bundle_data.get("end_node_id", "")
        self.anchor_combo.addItem(f"{node_ref_map.get(start_id, start_id)} (Start)", start_id)
        self.anchor_combo.addItem(f"{node_ref_map.get(end_id, end_id)} (End)", end_id)
        if default_anchor_id == end_id:
            self.anchor_combo.setCurrentIndex(1)
        layout.addRow("Anchor Node:", self.anchor_combo)

        max_len = max(10000.0, float(bundle_data.get("length_mm", 0.0)))
        self.offset_spin = QDoubleSpinBox()
        self.offset_spin.setRange(0.0, max_len)
        self.offset_spin.setDecimals(1)
        self.offset_spin.setSuffix(" mm")
        self.offset_spin.setValue(round(default_offset_mm, 1))
        layout.addRow("Offset:", self.offset_spin)

        self.tol_plus_spin = QDoubleSpinBox()
        self.tol_plus_spin.setRange(0.0, 100.0)
        self.tol_plus_spin.setDecimals(1)
        self.tol_plus_spin.setValue(2.0)
        layout.addRow("Tolerance (+ mm):", self.tol_plus_spin)

        self.tol_minus_spin = QDoubleSpinBox()
        self.tol_minus_spin.setRange(0.0, 100.0)
        self.tol_minus_spin.setDecimals(1)
        self.tol_minus_spin.setValue(2.0)
        layout.addRow("Tolerance (- mm):", self.tol_minus_spin)

        self.orientation_combo = QComboBox()
        self.orientation_combo.addItems(["front", "left", "right", "up", "down"])
        layout.addRow("Orientation:", self.orientation_combo)

        self.ref_check = QCheckBox("Reference Dimension Only")
        layout.addRow("", self.ref_check)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def get_values(self) -> dict:
        return {
            "fixture_type": self.type_combo.currentText(),
            "part_number": self.part_input.text().strip() or "GENERIC-FIX",
            "anchor_node_id": self.anchor_combo.currentData(),
            "offset_mm": self.offset_spin.value(),
            "tol_plus_mm": self.tol_plus_spin.value(),
            "tol_minus_mm": self.tol_minus_spin.value(),
            "orientation": self.orientation_combo.currentText(),
            "is_reference": self.ref_check.isChecked(),
        }
class FixtureGraphicsItem(QGraphicsItemGroup):
    """Renders a point fixture (clip, grommet, tie, label) along a bundle with dimension/tolerance callouts."""

    def __init__(self, fixture_data: dict, bundle_data: dict, parent_bundle_item: QGraphicsItem):
        super().__init__(parent_bundle_item)
        self.fixture_data = fixture_data
        self.bundle_data = bundle_data

        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setZValue(3)

        dim_pen = QPen(QColor(30, 39, 46), 1.1, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin)
        arrow_brush = QBrush(QColor(30, 39, 46))

        # Placeholder symbol at fixture origin (0, 0) — easy to swap for custom symbols later
        self.symbol_item = QGraphicsEllipseItem(-6, -6, 12, 12, self)
        self.symbol_item.setBrush(QBrush(QColor(255, 255, 255)))
        self.symbol_item.setPen(QPen(QColor(30, 39, 46), 2))

        # Engineering dimension line components (in local coordinates aligned with bundle angle)
        self.fixture_witness = QGraphicsLineItem(self)
        self.anchor_witness = QGraphicsLineItem(self)
        self.dim_line = QGraphicsLineItem(self)
        self.arrow_fixture = QGraphicsPolygonItem(self)
        self.arrow_anchor = QGraphicsPolygonItem(self)

        for line in (self.fixture_witness, self.anchor_witness, self.dim_line):
            line.setPen(dim_pen)
        for arrow in (self.arrow_fixture, self.arrow_anchor):
            arrow.setPen(dim_pen)
            arrow.setBrush(arrow_brush)

        # Dimension + tolerance text
        self.callout_text = QGraphicsTextItem(self)
        self.callout_text.setFont(QFont("Segoe UI", 8, QFont.Bold))
        self.callout_text.setDefaultTextColor(QColor(30, 39, 46))

        self._format_dimension_label()
    def _format_dimension_label(self):
        """Formats the nominal offset and tolerance string (e.g., '25 ±2', '25 +2/-1', or '(25)')."""
        offset_mm = float(self.fixture_data.get("offset_mm", 0.0))
        tol_p = float(self.fixture_data.get("tol_plus_mm", 2.0))
        tol_m = float(self.fixture_data.get("tol_minus_mm", 2.0))
        is_ref = bool(self.fixture_data.get("is_reference", False))

        # Format integer values cleanly (25 instead of 25.0) while preserving decimals if needed
        val_str = f"{offset_mm:g}"
        if is_ref:
            text = f"({val_str})"
        elif abs(tol_p - tol_m) < 1e-6:
            text = f"{val_str} ±{tol_p:g}" if tol_p > 0 else val_str
        else:
            text = f"{val_str} +{tol_p:g}/-{tol_m:g}"

        self.callout_text.setPlainText(text)
    @staticmethod
    def _make_arrowhead(tip_x: float, tip_y: float, dir_x: float, length: float = 7.0, half_w: float = 2.0) -> QPolygonF:
        """Creates a sharp CAD arrowhead polygon pointing along dir_x (-1 or +1) at (tip_x, tip_y)."""
        return QPolygonF([
            QPointF(tip_x, tip_y),
            QPointF(tip_x - dir_x * length, tip_y - half_w),
            QPointF(tip_x - dir_x * length, tip_y + half_w),
        ])

    def update_transform(self, p1: QPointF, p2: QPointF):
        """Positions the fixture and draws CAD witness lines, arrows, and text between anchor and fixture."""
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        px_len = math.hypot(dx, dy)
        if px_len < 1e-5:
            return

        total_mm = float(self.bundle_data.get("length_mm", 0.0))
        offset_mm = float(self.fixture_data.get("offset_mm", 0.0))
        anchor_id = self.fixture_data.get("anchor_node_id")
        is_end_anchored = (anchor_id == self.bundle_data.get("end_node_id"))

        ratio = max(0.0, min(1.0, offset_mm / total_mm)) if total_mm > 0 else 0.5
        if is_end_anchored:
            ratio = 1.0 - ratio

        # Place group origin at the fixture point along the bundle
        fx = p1.x() + dx * ratio
        fy = p1.y() + dy * ratio
        self.setPos(fx, fy)

        # Rotate the whole group to align local +X with p1 -> p2
        angle_deg = math.degrees(math.atan2(dy, dx))
        self.setRotation(angle_deg)

        # Local X coordinate of the anchor datum relative to the fixture (at X = 0)
        # If anchored at p1 (start), anchor is to the left (-px_len * ratio).
        # If anchored at p2 (end), anchor is to the right (+px_len * (1 - ratio)).
        anchor_local_x = px_len * (1.0 - ratio) if is_end_anchored else -px_len * ratio
        span_px = abs(anchor_local_x)
        side_sign = -1.0 if anchor_local_x < 0 else 1.0  # Direction from fixture toward anchor

        # Vertical offsets in local space (+Y is below the bundle when angle_deg == 0)
        dim_y = 26.0
        overshoot = 5.0
        arrow_len = 7.0
        tail_stub = 10.0

        # 1. Witness (extension) lines from bundle edge down past the dimension line
        self.fixture_witness.setLine(0.0, 6.0, 0.0, dim_y + overshoot)
        self.anchor_witness.setLine(anchor_local_x, 4.0, anchor_local_x, dim_y + overshoot)

        text_rect = self.callout_text.boundingRect()
        text_w = text_rect.width()
        text_h = text_rect.height()

        # 2. Arrows & dimension line: external arrows + shoulder when span is tight (like your snip)
        use_external_arrows = span_px < (text_w + arrow_len * 2.5)

        if use_external_arrows:
            # Arrows sit outside the witness lines, pointing inward toward each other
            self.arrow_fixture.setPolygon(self._make_arrowhead(0.0, dim_y, dir_x=side_sign, length=arrow_len))
            self.arrow_anchor.setPolygon(self._make_arrowhead(anchor_local_x, dim_y, dir_x=-side_sign, length=arrow_len))

            # Extend shoulder outward on the fixture side so the label sits cleanly over it
            shoulder_len = max(text_w + 8.0, arrow_len + 14.0)
            outer_fixture_x = -side_sign * shoulder_len
            outer_anchor_x = anchor_local_x + side_sign * (arrow_len + tail_stub)

            self.dim_line.setLine(outer_fixture_x, dim_y, outer_anchor_x, dim_y)
            text_center_x = outer_fixture_x + (side_sign * shoulder_len * 0.5)
        else:
            # Wide span: standard internal arrows pointing outward to the witness lines
            self.arrow_fixture.setPolygon(self._make_arrowhead(0.0, dim_y, dir_x=-side_sign, length=arrow_len))
            self.arrow_anchor.setPolygon(self._make_arrowhead(anchor_local_x, dim_y, dir_x=side_sign, length=arrow_len))

            self.dim_line.setLine(0.0, dim_y, anchor_local_x, dim_y)
            text_center_x = anchor_local_x * 0.5

        # 3. Position text cleanly above the dimension line and keep it upright
        self.callout_text.setTransformOriginPoint(text_rect.center())
        norm_angle = angle_deg % 360
        if 90 < norm_angle < 270:
            # Flip text 180° when bundle runs right-to-left so numbers never render upside down
            self.callout_text.setRotation(180.0)
            self.callout_text.setPos(text_center_x - text_w / 2.0, dim_y + 1.0)
        else:
            self.callout_text.setRotation(0.0)
            self.callout_text.setPos(text_center_x - text_w / 2.0, dim_y - text_h + 2.0)

    def contextMenuEvent(self, event):
        menu = QMenu()
        f_id = self.fixture_data.get("fixture_id", "")
        ftype = self.fixture_data.get("fixture_type", "FIXTURE")
        remove_act = menu.addAction(f"Remove {ftype} ({f_id})")

        if menu.exec_(event.screenPos()) == remove_act:
            parent_bundle = self.parentItem()
            if parent_bundle and hasattr(parent_bundle, "_remove_fixture"):
                parent_bundle._remove_fixture(f_id)
        event.accept()
        
    def _build_visuals(self):
        ftype = self.fixture_data.get("fixture_type", "CLIP").upper()
        part_num = self.fixture_data.get("part_number", "")
        offset_mm = self.fixture_data.get("offset_mm", 0.0)
        tol_p = self.fixture_data.get("tol_plus_mm", 2.0)
        tol_m = self.fixture_data.get("tol_minus_mm", 2.0)
        orientation = self.fixture_data.get("orientation", "front")
        is_ref = self.fixture_data.get("is_reference", False)

        # Style symbol by fixture_type
        if ftype == "GROMMET":
            self.symbol_item.setRect(-7, -11, 14, 22)
            self.symbol_item.setBrush(QBrush(QColor(44, 62, 80)))
            self.symbol_item.setPen(QPen(QColor(230, 126, 34), 2))
        elif ftype == "TIE":
            self.symbol_item.setRect(-2, -9, 4, 18)
            self.symbol_item.setBrush(QBrush(QColor(39, 174, 96)))
            self.symbol_item.setPen(QPen(QColor(30, 132, 73), 1.5))
        elif ftype == "LABEL":
            self.symbol_item.setRect(-10, -7, 20, 14)
            self.symbol_item.setBrush(QBrush(QColor(241, 196, 15)))
            self.symbol_item.setPen(QPen(QColor(183, 149, 11), 1.5))
        else:  # Default: CLIP
            self.symbol_item.setRect(-6, -9, 12, 18)
            self.symbol_item.setBrush(QBrush(QColor(52, 152, 219)))
            self.symbol_item.setPen(QPen(QColor(31, 97, 141), 1.5))

        # Witness tick pointing below the bundle to the dimension callout
        self.marker_line.setLine(0, 9, 0, 22)
        self.marker_line.setPen(QPen(QColor(127, 140, 141), 1, Qt.DashLine))

        dim_str = f"({offset_mm:.1f} mm)" if is_ref else f"{offset_mm:.1f} +{tol_p:.1f}/-{tol_m:.1f}"
        label_lines = [f"[{ftype}] {part_num}", f"{dim_str} ({orientation})"]
        self.callout_text.setPlainText("\n".join(label_lines))

    
        
class ConnectorTableGraphicsItem(QGraphicsRectItem):
    """Visual table attached to a connector or splice junction node displaying pin/wire mappings and sides."""
    
    def __init__(self, node_id: str, node_data: dict,canvas_ref=None, project_model=None):
        super().__init__()
        self.node_id = node_id
        self.node_data = node_data
        self.project_model = project_model
        self.canvas_ref = canvas_ref
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setFlag(QGraphicsItem.ItemIsMovable)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
        
        self.refresh_layout()
    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged and self.scene() and self.canvas_ref:
            self.canvas_ref.on_table_moved(self.node_id, value)
        return super().itemChange(change, value)
    def refresh_layout(self):
        """Redraws table headers and maps wire endpoints/sides to rows with safe fallbacks and geometric left/right splice orientation."""
        for child in self.childItems():
            if child.scene():
                child.scene().removeItem(child)

        config = self.node_data.get("table_config", {})
        ref_des = self.node_data.get("ref_designator", "X")
        part_num = self.node_data.get("part_number", "")
        node_id = self.node_data.get("node_id")
        
        # Explicit boolean check instead of string matching
        is_junction = self.node_data.get("is_junction", False)
        # Define columns based on node type
        columns = config.get("columns", [])
        if not columns:
            if is_junction:
                columns = [
                    {"id": "cavity_id", "label": "Port", "width": 50},
                    {"id": "side", "label": "Side", "width": 70},
                    {"id": "signal", "label": "Signal", "width": 70},
                    {"id": "wire_id", "label": "Wire", "width": 60},
                    {"id": "color", "label": "Color", "width": 45}
                ]
            else:
                columns = [
                    {"id": "cavity", "label": "Cav", "width": 35},
                    {"id": "pin", "label": "Pin", "width": 35},
                    {"id": "signal", "label": "Signal", "width": 70},
                    {"id": "wire_id", "label": "Wire", "width": 60},
                    {"id": "color", "label": "Color", "width": 45}
                ]

        row_data_list = []
        if is_junction:
            node_id = self.node_data.get("node_id")
            node_pos = self.node_data.get("position_2d", {"x": 0, "y": 0})
            jx = node_pos.get("x", 0)

            node_map = {}
            if self.project_model:
                node_map = {n["node_id"]: n for n in self.project_model.data.get("nodes", [])}
                
                for w in self.project_model.data.get("wires", []):
                    endpoints = w.get("endpoints", [])
                    
                    # STRICT CHECK: Only include wires connected directly to this splice endpoint
                    is_endpoint = False
                    junction_cavity = "X"  # Standard default splice cavity designation
                    
                    for ep in endpoints:
                        if ep.get("node_id") == node_id:
                            is_endpoint = True
                            # Retrieve the cavity/pin designation if defined (e.g. "X", "1", "A")
                            junction_cavity = ep.get("cavity_id", "X")
                            break
                    
                    if is_endpoint:
                        # Determine Left or Right side based on the other endpoint node's X position
                        assigned_side = "Unknown"
                        for ep in endpoints:
                            other_node_id = ep.get("node_id")
                            if other_node_id and other_node_id != node_id and other_node_id in node_map:
                                o_pos = node_map[other_node_id].get("position_2d", {"x": 0, "y": 0})
                                assigned_side = "Left" if o_pos.get("x", 0) < jx else "Right"
                                break
                        
                        row_data_list.append({
                            "cavity_id": junction_cavity, # Displays proper cavity/pin designation ("X")
                            "side": assigned_side,
                            "signal": w.get("signal_name", ""),
                            "wire_id": w.get("wire_id", ""),
                            "color": w.get("color", "")
                        })

            if not row_data_list:
                row_data_list = [{"cavity_id": "-", "side": "-", "signal": "No Wires", "wire_id": "-", "color": "-"}]
        else:
            pins = self.node_data.get("pins", [])
            if not pins:
                pins = [{"cavity_id": "1", "pin_number": "1"}, {"cavity_id": "2", "pin_number": "2"}]
            
            wire_map = {}
            if self.project_model:
                for w in self.project_model.data.get("wires", []):
                    for ep in w.get("endpoints", []):
                        if ep.get("node_id") == node_id:
                            wire_map.setdefault(ep.get("cavity_id"), []).append(w)

            for pin in pins:
                cav_id = pin.get("cavity_id", "1")
                pin_num = pin.get("pin_number", cav_id)
                connected_wires = wire_map.get(cav_id, [])
                row_data_list.append({
                    "cavity": cav_id,
                    "pin": pin_num,
                    "signal": " / ".join([w.get("signal_name", "") for w in connected_wires if w.get("signal_name")]),
                    "wire_id": " / ".join([w.get("wire_id", "") for w in connected_wires]),
                    "color": " / ".join([w.get("color", "") for w in connected_wires if w.get("color")])
                })

        # Header Title (Connector / Junction Name)
        header_text = QGraphicsTextItem(ref_des, self)
        header_text.setDefaultTextColor(QColor(180, 100, 0) if is_junction else QColor(41, 128, 185))
        header_text.setFont(QFont("Segoe UI", 9, QFont.Bold))
        header_text.setPos(-5, -20)

        total_width = sum(col.get("width", 50) for col in columns)
        row_height = 18
        header_height = 22
        total_height = header_height + (len(row_data_list) * row_height)
        
        self.setRect(0, 0, total_width, total_height)

        # Draw Column Headers
        current_x = 0
        for col in columns:
            col_width = col.get("width", 50)
            col_label = col.get("label", "")
            lbl = QGraphicsTextItem(col_label, self)
            lbl.setFont(QFont("Segoe UI", 8, QFont.Bold))
            lbl.setDefaultTextColor(QColor(52, 73, 94))
            lbl.setPos(current_x + 2, header_height - 18)
            current_x += col_width

        # Draw Data Rows
        for row_idx, row_item in enumerate(row_data_list):
            y_pos = header_height + (row_idx * row_height)
            current_x = 0
            for col in columns:
                col_id = col.get("id")
                col_width = col.get("width", 50)
                
                val = str(row_item.get(col_id, ""))
                if val:
                    cell_text = QGraphicsTextItem(val, self)
                    cell_text.setFont(QFont("Segoe UI", 8))
                    cell_text.setDefaultTextColor(QColor(44, 62, 80))
                    cell_text.setPos(current_x + 2, y_pos)
                
                current_x += col_width
    def mousePressEvent(self, event):
        self.initial_scene_pos = self.scenePos()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        new_scene_pos = self.scenePos()
        
        if new_scene_pos != self.initial_scene_pos:
            canvas = self.scene().views()[0] if self.scene() and self.scene().views() else None
            if canvas and self.node_id in canvas.node_items:
                node_item = canvas.node_items[self.node_id]
                node_center = node_item.sceneBoundingRect().center()
                
                rel_x = new_scene_pos.x() - node_center.x()
                rel_y = new_scene_pos.y() - node_center.y()
                
                if hasattr(canvas, "tableMoved"):
                    canvas.tableMoved.emit(self.node_id, {"x": round(rel_x, 1), "y": round(rel_y, 1)})
class NodeGraphicsItem(QGraphicsPathItem):
    """Interactive connector node: renders a DXF symbol (anchored at 0,0) if provided, else a standard box."""

    def __init__(
        self,
        node_id,
        x,
        y,
        width,
        height,
        label_text,
        canvas_ref,
        dxf_path: Optional[str] = None,
        dxf_scale: float = 1.0,
    ):
        super().__init__()
        self.node_id = node_id
        self.width = width
        self.height = height
        self.canvas_ref = canvas_ref
        self._is_hovered = False

        self.setFlag(QGraphicsItem.ItemIsMovable)
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)

        self.setPos(x, y)

        self.default_pen = QPen(QColor(52, 73, 94), 2)
        self.default_pen.setCosmetic(True)  # Keeps line weight crisp regardless of DXF scale/zoom
        self.hover_pen = QPen(QColor(41, 128, 185), 3)
        self.hover_pen.setCosmetic(True)
        self.selected_pen = QPen(QColor(21, 101, 192), 3)
        self.selected_pen.setCosmetic(True)

        self.default_brush = QBrush(QColor(255, 255, 255))
        self.hover_brush = QBrush(QColor(235, 245, 251))

        dxf_symbol = (
            load_dxf_symbol_path(dxf_path, target_height=height, dxf_scale=dxf_scale)
            if dxf_path
            else None
        )
        self.has_dxf = dxf_symbol is not None and not dxf_symbol.isEmpty()

        if self.has_dxf:
            self.setPath(dxf_symbol)
            # DXF outlines are open/multi-stroke drawings; don't flood-fill complex paths
            self.setBrush(QBrush(Qt.NoBrush))
        else:
            box_path = QPainterPath()
            box_path.addRect(-width / 2.0, -height / 2.0, width, height)
            self.setPath(box_path)
            self.setBrush(self.default_brush)

        self.setPen(self.default_pen)

        # Position label cleanly relative to the symbol's bounding box
        bounds = self.path().boundingRect()
        self.label = QGraphicsTextItem(label_text, self)
        self.label.setDefaultTextColor(QColor(41, 128, 185))
        self.label.setFont(QFont("Segoe UI", 8, QFont.Bold))
        if self.has_dxf:
            self.label.setPos(bounds.center().x() - 18, bounds.top() - 20)
        else:
            self.label.setPos(-width / 2.0 + 5, -height / 2.0 + 5)

        self._current_angle = 0.0
    def contextMenuEvent(self, event):
        if not self.canvas_ref or not self.canvas_ref.current_project:
            return

        model = self.canvas_ref.current_project
        node = model.get_node(self.node_id)
        if not node:
            return

        menu = QMenu()
        assign_dxf_act = menu.addAction("Assign DXF Symbol...")
        clear_dxf_act = menu.addAction("Reset to Standard Box")
        clear_dxf_act.setEnabled(bool(node.get("dxf_path")))
        menu.addSeparator()
        rotate_90_act = menu.addAction("Rotate +90° (Manual)")
        auto_rot_act = menu.addAction("Auto-Orient to Bundle")
        auto_rot_act.setCheckable(True)
        auto_rot_act.setChecked(bool(node.get("auto_rotate", True)))

        chosen = menu.exec_(event.screenPos())
        if not chosen:
            return

        old_data = deepcopy(model.data)
        desc = "Update Connector"

        if chosen == assign_dxf_act:
            path, _ = QFileDialog.getOpenFileName(
                self.canvas_ref, "Select Connector DXF Symbol", "", "DXF Files (*.dxf)"
            )
            if not path:
                return
            model.set_node_dxf(self.node_id, path, dxf_scale=float(node.get("dxf_scale", 1.0)))
            desc = f"Assign DXF to {node.get('ref_designator', self.node_id)}"

        elif chosen == clear_dxf_act:
            model.set_node_dxf(self.node_id, "", dxf_scale=1.0)
            desc = f"Reset Symbol on {node.get('ref_designator', self.node_id)}"

        elif chosen == rotate_90_act:
            new_rot = (float(node.get("rotation", 0.0)) + 90.0) % 360.0
            model.set_node_rotation(self.node_id, new_rot, auto_rotate=False)
            desc = f"Rotate {node.get('ref_designator', self.node_id)}"

        elif chosen == auto_rot_act:
            model.set_node_rotation(
                self.node_id,
                float(node.get("rotation", 0.0)),
                auto_rotate=auto_rot_act.isChecked(),
            )
            desc = f"Toggle Auto-Orient on {node.get('ref_designator', self.node_id)}"

        new_data = deepcopy(model.data)
        main_win = getattr(self.canvas_ref, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            cmd = MergeCommand(model, old_data, new_data, self.canvas_ref.re_load_topology, description=desc)
            main_win.undo_stack.push(cmd)

        self.canvas_ref.re_load_topology()
        event.accept()
    def shape(self) -> QPainterPath:
        """Uses the full bounding box for DXF symbols so clicking/hovering inside open DXF lines hits reliably."""
        if self.has_dxf:
            hit_path = QPainterPath()
            hit_path.addRect(self.path().boundingRect().adjusted(-4, -4, 4, 4))
            return hit_path
        return super().shape()

    def get_bundle_anchor_pos(self) -> QPointF:
        """Returns the scene position where bundles attach: (0,0) for DXF symbols, right edge for default box."""
        if self.has_dxf:
            return self.mapToScene(QPointF(0.0, 0.0))
        return self.mapToScene(QPointF(self.width / 2.0, 0.0))

    def set_hovered(self, hovered: bool):
        self._is_hovered = bool(hovered)
        self._refresh_style()

    def _refresh_style(self):
        if self.isSelected():
            self.setPen(self.selected_pen)
            if not self.has_dxf:
                self.setBrush(self.hover_brush)
        elif self._is_hovered:
            self.setPen(self.hover_pen)
            if not self.has_dxf:
                self.setBrush(self.hover_brush)
        else:
            self.setPen(self.default_pen)
            if not self.has_dxf:
                self.setBrush(self.default_brush)

    def hoverEnterEvent(self, event):
        self.set_hovered(True)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.set_hovered(False)
        super().hoverLeaveEvent(event)

    def paint(self, painter, option, widget=None):
        # Suppress Qt's default dashed selection marquee; draw our own clean highlight
        is_sel = bool(option.state & QStyle.State_Selected)
        option.state &= ~QStyle.State_Selected

        if self.has_dxf and (is_sel or self._is_hovered):
            glow_color = QColor(41, 128, 185, 45) if is_sel else QColor(93, 173, 226, 30)
            painter.save()
            painter.setPen(QPen(QColor(41, 128, 185, 140), 1, Qt.DashLine))
            painter.setBrush(QBrush(glow_color))
            painter.drawRect(self.path().boundingRect().adjusted(-3, -3, 3, 3))
            painter.restore()

        self.setPen(
            self.selected_pen if is_sel else (self.hover_pen if self._is_hovered else self.default_pen)
        )
        super().paint(painter, option, widget)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene() and self.canvas_ref:
            if not (QApplication.keyboardModifiers() & Qt.AltModifier):
                value = self.canvas_ref.snap_connector_position(self.node_id, value)
            return super().itemChange(change, value)

        if change == QGraphicsItem.ItemPositionHasChanged and self.scene() and self.canvas_ref:
            self.canvas_ref.on_node_moved()

        return super().itemChange(change, value)

    def set_branch_rotation(self, angle: float):
        """Rotates the connector around (0,0) while keeping the label readable within +/- 90 degrees."""
        effective_angle = (angle - 90.0) if self.has_dxf else angle
        self._current_angle = effective_angle
        super().setRotation(effective_angle)

        normalized_angle = effective_angle % 360
        if normalized_angle < 0:
            normalized_angle += 360

        label_correction = 180.0 if (90 < normalized_angle <= 270) else 0.0
        self.label.setRotation(label_correction)

class JunctionGraphicsItem(QGraphicsEllipseItem):
    """Custom interactive circle representing a Z-junction / splice node with merge-on-drag capabilities."""
    def __init__(self, node_id, x, y, diameter, label_text, canvas_ref):
        super().__init__(-diameter/2, -diameter/2, diameter, diameter)
        self.node_id = node_id
        self.canvas_ref = canvas_ref
        self.diameter = diameter
        
        self.setFlag(QGraphicsItem.ItemIsMovable)
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        
        self.setPos(x, y)
        
        self.default_pen = QPen(QColor(211, 84, 0), 2)
        self.hover_pen = QPen(QColor(230, 126, 34), 3)
        self.highlight_pen = QPen(QColor(46, 204, 113), 3, Qt.SolidLine)
        
        self.default_brush = QBrush(QColor(253, 227, 167))
        self.hover_brush = QBrush(QColor(254, 240, 205))
        
        self.setBrush(self.default_brush)
        self.setPen(self.default_pen)
        
        self.label = QGraphicsTextItem(label_text, self)
        self.label.setDefaultTextColor(QColor(180, 100, 0))
        self.label.setFont(QFont("Segoe UI", 8, QFont.Bold))
        self.label.setPos(-diameter / 2, diameter / 2 + 2)

        self.target_node_id = None
        self.target_bundle_id = None
        self.proj_point = None

    def set_hovered(self, hovered: bool):
        if self.target_node_id or self.target_bundle_id:
            return
        self.setPen(self.hover_pen if hovered else self.default_pen)
        self.setBrush(self.hover_brush if hovered else self.default_brush)

    def hoverEnterEvent(self, event):
        self.set_hovered(True)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.set_hovered(False)
        super().hoverLeaveEvent(event)
    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene():
            if self.canvas_ref:
                self.canvas_ref.on_node_moved()
        return super().itemChange(change, value)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._check_merge_targets()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        
        # Execute the merge (which may delete this item during canvas refresh)
        try:
            self._execute_merge()
        except RuntimeError:
            return  # Item was deleted during merge; exit safely

        # Reset visual state only if the item still exists in the scene
        try:
            if self.scene():
                self.setPen(self.default_pen)
                self.target_node_id = None
                self.target_bundle_id = None
        except RuntimeError:
            pass

    def _check_merge_targets(self):
        """Checks proximity to other junction nodes or bundle segments for potential merging."""
        if not self.canvas_ref or not hasattr(self.canvas_ref, "current_project"):
            return

        model = self.canvas_ref.current_project
        data = getattr(model, "data", {})
        pos = self.pos()
        px, py = pos.x(), pos.y()

        threshold = 50  # Proximity radius in pixels
        self.target_node_id = None
        self.target_bundle_id = None
        self.proj_point = None

        node_map = {n["node_id"]: n for n in data.get("nodes", [])}

        # 1. Check proximity to other junction nodes
        for n_id, node in node_map.items():
            if n_id == self.node_id:
                continue
            n_pos = node.get("position_2d", {"x": 0, "y": 0})
            dist = math.sqrt((px - n_pos["x"])**2 + (py - n_pos["y"])**2)
            if dist < threshold:
                self.target_node_id = n_id
                break

        # 2. If no node target, check proximity to bundle segments
        if not self.target_node_id:
            for b in data.get("bundles", []):
                # Exclude bundles that start or end at this junction node
                if b.get("start_node_id") == self.node_id or b.get("end_node_id") == self.node_id:
                    continue

                u_n = node_map.get(b.get("start_node_id"))
                v_n = node_map.get(b.get("end_node_id"))
                if not u_n or not v_n:
                    continue

                ux, uy = u_n["position_2d"]["x"], u_n["position_2d"]["y"]
                vx, vy = v_n["position_2d"]["x"], v_n["position_2d"]["y"]

                # Point-to-segment distance calculation
                dx, dy = vx - ux, vy - uy
                len_sq = dx*dx + dy*dy
                if len_sq == 0:
                    continue

                t = max(0.0, min(1.0, ((px - ux) * dx + (py - uy) * dy) / len_sq))
                cx, cy = ux + t * dx, uy + t * dy
                dist = math.sqrt((px - cx)**2 + (py - cy)**2)

                if dist < threshold:
                    self.target_bundle_id = b.get("bundle_id")
                    self.proj_point = (cx, cy)
                    break

        # Apply visual feedback (Green outline if a target is found)
        if self.target_node_id or self.target_bundle_id:
            self.setPen(self.highlight_pen)
        else:
            self.setPen(self.default_pen)

    def _execute_merge(self):
        """Executes the node-to-node or node-to-bundle merge upon mouse release."""
        if not self.canvas_ref or not hasattr(self.canvas_ref, "current_project"):
            return

        model = self.canvas_ref.current_project
        # 1. Snapshot state before merge
        old_data = deepcopy(model.data)
        # 2. Perform the merge operation
        if self.target_node_id:
            model.merge_nodes(self.node_id, self.target_node_id)
            desc = f"Merge Junction {self.node_id} into {self.target_node_id}"
        elif self.target_bundle_id and self.proj_point:
            model.merge_node_into_bundle(self.node_id, self.target_bundle_id, self.proj_point[0], self.proj_point[1])
            desc = f"Snap Junction {self.node_id} into Bundle {self.target_bundle_id}"
        else:
            return
        # 3. Snapshot state after merge
        new_data = deepcopy(model.data)
        undo_stack=self.canvas_ref.main_window.undo_stack
        command = MergeCommand(model, old_data, new_data, self.canvas_ref.re_load_topology, description=desc)
        undo_stack.push(command)
        # Refresh the canvas display
        if hasattr(self.canvas_ref, "refresh_canvas"):
            self.canvas_ref.refresh_canvas()
        elif hasattr(self.canvas_ref, "update"):
            self.canvas_ref.update()
        
class BundleGraphicsItem(QGraphicsLineItem):
    """Custom interactive bundle with branch length label, inline editing, and pen-based selection highlight."""
    
    def __init__(self, bundle_id, start_pos, end_pos, bundle_data: dict, canvas_ref):
        super().__init__()
        self.bundle_id = bundle_id
        self.bundle_data = bundle_data
        self.canvas_ref = canvas_ref
        self.editor = None
        self.fixture_items = []
        self._is_hovered = False

        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setAcceptHoverEvents(True)
        self.setLine(start_pos.x(), start_pos.y(), end_pos.x(), end_pos.y())

        dx = end_pos.x() - start_pos.x()
        dy = end_pos.y() - start_pos.y()
        self.angle_deg = math.degrees(math.atan2(dy, dx))

        # Base uncoated bundle pen
        self.base_pen = QPen(QColor(127, 140, 141), 8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        self.setPen(self.base_pen)

        # Branch length label
        length = self.bundle_data.get("length_mm", 0.0)
        self.label_item = QGraphicsTextItem(f"{length:.1f} mm", self)
        self.label_item.setFont(QFont("Segoe UI", 8, QFont.Bold))
        self.label_item.setDefaultTextColor(QColor(44, 62, 80))

        self._rebuild_fixtures()
        self.update_endpoints(start_pos, end_pos)
        self.setAcceptedMouseButtons(Qt.LeftButton | Qt.RightButton)
    def set_hovered(self, hovered: bool):
        hovered = bool(hovered)
        if self._is_hovered != hovered:
            self._is_hovered = hovered
            self.update()

    def hoverEnterEvent(self, event):
        self.set_hovered(True)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.set_hovered(False)
        super().hoverLeaveEvent(event)
    def _rebuild_fixtures(self):
        """Creates FixtureGraphicsItem children for all fixtures stored on this bundle."""
        for f_item in self.fixture_items:
            if f_item.scene():
                f_item.scene().removeItem(f_item)
        self.fixture_items.clear()

        for fx in self.bundle_data.get("fixtures", []):
            f_item = FixtureGraphicsItem(fx, self.bundle_data, self)
            self.fixture_items.append(f_item)
    def _get_covering_pen(self, cov: dict) -> QPen:
        """Builds a rotated pattern pen for a single covering dictionary."""
        part_num = (cov.get("part_number") or cov.get("covering_part_number") or "").upper()
        pattern_transform = QTransform().rotate(self.angle_deg)

        if "CORR" in part_num:
            brush = BundlePatternFactory.create_corrugated_pattern()
            brush.setTransform(pattern_transform)
            return QPen(brush, 14, Qt.SolidLine, Qt.FlatCap, Qt.RoundJoin)
        elif "SLV" in part_num or "PVC" in part_num:
            brush = BundlePatternFactory.create_pvc_pattern()
            brush.setTransform(pattern_transform)
            return QPen(brush, 11, Qt.SolidLine, Qt.FlatCap, Qt.RoundJoin)
        elif "TAPE" in part_num:
            brush = BundlePatternFactory.create_tape_pattern()
            brush.setTransform(pattern_transform)
            return QPen(brush, 9, Qt.SolidLine, Qt.FlatCap, Qt.RoundJoin)

        return QPen(QColor(52, 73, 94), 10, Qt.SolidLine, Qt.FlatCap, Qt.RoundJoin)
    
    def contextMenuEvent(self, event):
        """Displays the right-click context menu for bundle and fixture options."""
        menu = QMenu()

        break_action = menu.addAction("Break Bundle")
        edit_len_action = menu.addAction("Edit Length...")
        props_action = menu.addAction("Properties...")
        highlight_action = menu.addAction("Highlight Connections")

        menu.addSeparator()
        add_fixture_action = menu.addAction("Add Fixture Here...")

        # Build dynamic submenu for removing existing fixtures on this bundle
        remove_fixture_actions = {}
        fixtures = self.bundle_data.get("fixtures", [])
        if fixtures:
            remove_menu = menu.addMenu("Remove Fixture")
            for fx in fixtures:
                f_id = fx.get("fixture_id", "")
                ftype = fx.get("fixture_type", "CLIP")
                part = fx.get("part_number", "")
                off = fx.get("offset_mm", 0.0)
                act = remove_menu.addAction(f"{ftype}: {part} @ {off:.1f} mm ({f_id})")
                remove_fixture_actions[act] = f_id

        action = menu.exec_(event.screenPos())

        if action == break_action:
            self._break_bundle(event.scenePos())
        elif action == edit_len_action:
            self._edit_length()
        elif action == props_action:
            self._show_properties()
        elif action == highlight_action:
            self._highlight_connections()
        elif action == add_fixture_action:
            self._add_fixture(event.scenePos())
        elif action in remove_fixture_actions:
            self._remove_fixture(remove_fixture_actions[action])

    def _add_fixture(self, scene_pos: QPointF):
        """Opens FixtureDialog pre-filled with the clicked offset along the bundle and commits to the model."""
        if not self.canvas_ref or not getattr(self.canvas_ref, "current_project", None):
            return

        model = self.canvas_ref.current_project
        line = self.line()
        p1, p2 = line.p1(), line.p2()
        dx, dy = p2.x() - p1.x(), p2.y() - p1.y()
        len_sq = dx * dx + dy * dy

        # Project click point onto bundle segment to compute default mm offset
        t = 0.5
        if len_sq > 1e-5:
            t = ((scene_pos.x() - p1.x()) * dx + (scene_pos.y() - p1.y()) * dy) / len_sq
            t = max(0.0, min(1.0, t))

        total_mm = float(self.bundle_data.get("length_mm", 0.0))
        start_id = self.bundle_data.get("start_node_id", "")
        end_id = self.bundle_data.get("end_node_id", "")

        # Default anchor to whichever endpoint is closer to the click
        if t <= 0.5:
            default_anchor = start_id
            default_offset = total_mm * t
        else:
            default_anchor = end_id
            default_offset = total_mm * (1.0 - t)

        node_ref_map = {
            n["node_id"]: n.get("ref_designator", n["node_id"])
            for n in model.data.get("nodes", [])
        }

        dlg = FixtureDialog(
            self.bundle_data, node_ref_map, default_anchor, default_offset, parent=self.canvas_ref
        )
        if dlg.exec_() != QDialog.Accepted:
            return

        vals = dlg.get_values()
        old_data = deepcopy(model.data)
        fixture_id = f"FIX-{uuid.uuid4().hex[:4].upper()}"

        try:
            model.add_bundle_fixture(
                bundle_id=self.bundle_id,
                fixture_id=fixture_id,
                part_number=vals["part_number"],
                anchor_node_id=vals["anchor_node_id"],
                offset_mm=vals["offset_mm"],
                tol_plus_mm=vals["tol_plus_mm"],
                tol_minus_mm=vals["tol_minus_mm"],
                fixture_type=vals["fixture_type"],
                orientation=vals["orientation"],
                is_reference=vals["is_reference"],
            )
        except ValueError as err:
            QMessageBox.warning(self.canvas_ref, "Invalid Fixture", str(err))
            return

        self._push_undo_and_refresh(model, old_data, f"Add Fixture {fixture_id} to {self.bundle_id}")

    def _remove_fixture(self, fixture_id: str):
        """Removes the specified fixture from the bundle model and pushes an undo command."""
        if not self.canvas_ref or not getattr(self.canvas_ref, "current_project", None):
            return

        model = self.canvas_ref.current_project
        old_data = deepcopy(model.data)

        if model.remove_bundle_fixture(self.bundle_id, fixture_id):
            self._push_undo_and_refresh(model, old_data, f"Remove Fixture {fixture_id} from {self.bundle_id}")

    def _push_undo_and_refresh(self, model: HarnessProjectModel, old_data: dict, description: str):
        """Records model state change on the main window's undo stack and reloads the canvas."""
        new_data = deepcopy(model.data)
        main_win = getattr(self.canvas_ref, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            cmd = MergeCommand(model, old_data, new_data, self.canvas_ref.re_load_topology, description=description)
            main_win.undo_stack.push(cmd)
        self.canvas_ref.re_load_topology()

    def _break_bundle(self, scene_pos: QPointF):
        self.canvas_ref.bundleBreakRequested.emit(self.bundle_id, scene_pos.x(), scene_pos.y())
    def _edit_length(self):
        current_len = self.bundle_data.get("length_mm", 0.0)
        new_len, ok = QInputDialog.getDouble(
            None, "Edit Bundle Length", f"Length for {self.bundle_id} (mm):",
            value=current_len, min=0.0, max=10000.0, decimals=1
        )
        if ok:
            self.canvas_ref.bundleLengthEdited.emit(self.bundle_id, new_len)

    def _show_properties(self):
        self.canvas_ref.bundlePropertiesRequested.emit(self.bundle_data)
            

    def _highlight_connections(self):
        """Highlights all wires whose routed paths traverse this bundle segment."""
        if not self.canvas_ref or not hasattr(self.canvas_ref, "current_project"):
            return
            
        model = self.canvas_ref.current_project
        wires = model.data.get("wires", [])
        
        for w in wires:
            routed = w.get("routed_bundle_ids", [])
            # Toggle highlight on if bundle is in route, off otherwise (or set true for matching)
            if self.bundle_id in routed:
                w["is_highlighted"] = True
            else:
                w["is_highlighted"] = False
                
        self.canvas_ref.load_topology(model)

        # self.canvas_ref.main_window.wires_tab.refresh_wires()


    def update_covering_style(self):
        """Triggers repaint when coverings are modified."""
        self.update()

    def paint(self, painter, option, widget=None):
        """Draws selection/hover glow, base uncoated bundle, and partial covering intervals [start_ratio, end_ratio]."""
        option.state &= ~QStyle.State_Selected
        line = self.line()
        p1, p2 = line.p1(), line.p2()
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        self.angle_deg = math.degrees(math.atan2(dy, dx))

        # 1. Selection or hover glow underneath everything
        if self.isSelected():
            highlight_pen = QPen(QColor(41, 128, 185), 18, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(highlight_pen)
            painter.drawLine(line)
        elif self._is_hovered:
            hover_pen = QPen(QColor(93, 173, 226, 150), 16, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(hover_pen)
            painter.drawLine(line)

        # 2. Full-length base core bundle
        painter.setPen(self.base_pen)
        painter.drawLine(line)

        # 3. Partial covering segments using start_ratio and end_ratio
        for cov in self.bundle_data.get("coverings", []):
            s = max(0.0, min(1.0, float(cov.get("start_ratio", 0.0))))
            e = max(0.0, min(1.0, float(cov.get("end_ratio", 1.0))))
            if e <= s:
                continue

            seg_start = QPointF(p1.x() + dx * s, p1.y() + dy * s)
            seg_end = QPointF(p1.x() + dx * e, p1.y() + dy * e)

            painter.setPen(self._get_covering_pen(cov))
            painter.drawLine(seg_start, seg_end)

    def mouseDoubleClickEvent(self, event):
        """Opens an inline QLineEdit text input right over the canvas to edit branch length."""
        if self.canvas_ref and hasattr(self.canvas_ref, "mapFromScene"):
            # Map the mouse scene position directly to view coordinates
            view_pos = self.canvas_ref.mapFromScene(event.scenePos())
            self._open_inline_editor(self.canvas_ref, view_pos)
        super().mouseDoubleClickEvent(event)

    def _update_label_position(self):
        """Positions the label at the midpoint, offset perpendicularly so it sits cleanly above the bundle."""
        p1 = self.line().p1()
        p2 = self.line().p2()
        mid_x = (p1.x() + p2.x()) / 2
        mid_y = (p1.y() + p2.y()) / 2
        
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        length = math.hypot(dx, dy)
        
        width = self.label_item.document().idealWidth()
        height = self.label_item.document().size().height()
        
        if length > 1e-5:
            # Calculate perpendicular normal vector (nx, ny)
            nx = -dy / length
            ny = dx / length
            
            # Offset distance in pixels above the bundle line
            offset = -16.0
            pos_x = mid_x + (nx * offset) - (width / 2)
            pos_y = mid_y + (ny * offset) - (height / 2)
        else:
            pos_x = mid_x - (width / 2)
            pos_y = mid_y - (height / 2)
            
        self.label_item.setPos(pos_x, pos_y)

    def _open_inline_editor(self, parent_widget, view_pos):
        if self.editor is not None:
            self.editor.deleteLater()
            
        self.editor = QLineEdit(parent_widget)
        current_len = self.bundle_data.get("length_mm", 0.0)
        self.editor.setText(str(current_len))
        self.editor.setGeometry(int(view_pos.x() - 45), int(view_pos.y() - 15), 90, 26)
        self.editor.setStyleSheet("background: white; border: 2px solid #3498db; border-radius: 4px; font-weight: bold;")
        self.editor.show()
        self.editor.setFocus()
        self.editor.selectAll()
        
        def commit_length():
            try:
                new_val = float(self.editor.text().strip())
                self.canvas_ref.bundleLengthEdited.emit(self.bundle_id, new_val)
            except ValueError:
                pass
            if self.editor:
                self.editor.deleteLater()
                self.editor = None
                        
        self.editor.editingFinished.connect(commit_length)
    def update_endpoints(self, p1: QPointF, p2: QPointF):
        """Updates line geometry, label position, partial covering angle, and attached fixtures."""
        self.setLine(p1.x(), p1.y(), p2.x(), p2.y())

        mid_x = (p1.x() + p2.x()) / 2.0
        mid_y = (p1.y() + p2.y()) / 2.0

        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        length = math.hypot(dx, dy)

        if length > 0:
            self.angle_deg = math.degrees(math.atan2(dy, dx))
            label_angle = self.angle_deg
            if label_angle > 90:
                label_angle -= 180
            elif label_angle < -90:
                label_angle += 180

            self.label_item.setRotation(label_angle)

            nx = -dy / length
            ny = dx / length
            offset_dist = 14.0

            self.label_item.setTransformOriginPoint(self.label_item.boundingRect().center())
            self.label_item.setPos(
                mid_x + nx * offset_dist - self.label_item.boundingRect().width() / 2,
                mid_y + ny * offset_dist - self.label_item.boundingRect().height() / 2
            )

        # Reposition all fixtures along the updated bundle vector
        for f_item in self.fixture_items:
            f_item.update_transform(p1, p2)


class WireGraphicsItem(QGraphicsItemGroup):
    """Custom interactive graphics item representing an electrical wire trace with base and stripe colors."""
    def __init__(self, wire_id, color_code, stripe_code, canvas_ref):
        super().__init__()
        self.wire_id = wire_id
        self.canvas_ref = canvas_ref
        
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        
        # Fetch color map from database
        color_map = {c['code']: c['hex_value'] for c in DatabaseManager.get_colors()}
        
        base_hex = color_map.get(str(color_code).upper(), "#7F8C8D")
        stripe_hex = color_map.get(str(stripe_code).upper(), "") if stripe_code else ""

        # Primary base line
        self.base_line = QGraphicsLineItem()
        self.base_line.setPen(QPen(QColor(base_hex), 3, Qt.SolidLine))
        self.addToGroup(self.base_line)

        # Secondary stripe overlay line (if dual-color is specified)
        if stripe_hex:
            self.stripe_line = QGraphicsLineItem()
            # Render stripe as a dashed contrasting center line
            self.stripe_line.setPen(QPen(QColor(stripe_hex), 1.5, Qt.DashLine))
            self.addToGroup(self.stripe_line)
        else:
            self.stripe_line = None

    def update_geometry(self, p1: QPointF, p2: QPointF, offset: float):
        ox1 = p1.x() + offset
        oy1 = p1.y() + offset
        ox2 = p2.x() + offset
        oy2 = p2.y() + offset
        
        self.base_line.setLine(ox1, oy1, ox2, oy2)
        if self.stripe_line:
            self.stripe_line.setLine(ox1, oy1, ox2, oy2)

class HarnessCADCanvas(QGraphicsView):
    """Interactive 2D vector graphics workspace for harness schematic and formboard layout[cite: 1]."""
    # Add these signals to HarnessCADCanvas:
    bundleBreakRequested = pyqtSignal(str, float, float)   # bundle_id, x, y
    bundleLengthEdited = pyqtSignal(str, float)           # bundle_id, new_length
    bundlePropertiesRequested = pyqtSignal(dict)          # bundle_data
    wireHighlightRequested = pyqtSignal(str)              # bundle_id
    nodesMoved = pyqtSignal(dict)
    nodeDeletionRequested = pyqtSignal(str)
    tableMoved = pyqtSignal(str, dict)
    gridToggled = pyqtSignal(bool)
    angleSnapToggled = pyqtSignal(bool)
    polylineDrawModeToggled = pyqtSignal(bool)
    orthoSnapToggled = pyqtSignal(bool)
    branchChainCompleted = pyqtSignal(list)
    addConnectorRequested = pyqtSignal(float, float)
    cursorMoved = pyqtSignal(float, float)   # scene_x, scene_y
    zoomChanged = pyqtSignal(float)          # zoom percentage (e.g., 100.0)
    def __init__(self, parent=None):
        super().__init__(parent)
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self._pan_moved = False
        self._panning = False
        self.show_grid = True
        self.setRenderHints(
            QPainter.Antialiasing | 
            QPainter.TextAntialiasing | 
            QPainter.SmoothPixmapTransform
        )
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setBackgroundBrush(QBrush(QColor(240, 242, 245)))
        # Enable anti-aliasing and smooth rendering
        self.setRenderHint(QPainter.Antialiasing)
        self.snap_angles = True
        self.angle_snap_step = 15.0        # Snap increments: 0, 15, 30, 45, 60, 75, 90...
        self.angle_snap_tolerance = 3.5
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.main_window = parent
        # Panning state variables
        self._panning = False
        self._pan_start_pos = QPoint()
        
        self.current_project = None
        self.node_items = {}
        self.bundle_items = {}
        self.wire_items = {}
        self.table_items = {}  # Added to track table items
        self.active_dragging_nodes = {}
        self.setMouseTracking(True)  # Required so mouseMoveEvent fires without holding a button

        # Polyline branch drawing state
        self.polyline_draw_mode = False
        self.ortho_snap = False
        self._poly_points = []          # List of dicts: {"pos": QPointF, "target_type": str, "target_id": Optional[str]}
        self._poly_segments = []        # Confirmed segments awaiting chain completion
        self._poly_preview_path = None  # QGraphicsPathItem showing committed chain in current session
        self._poly_rubber_line = None   # QGraphicsLineItem from current anchor to cursor
        self._poly_snap_marker = None   # QGraphicsEllipseItem highlighting magnetic snap target
        self._poly_length_editor = None # Active inline QLineEdit during vertex length pause
        self._pending_vertex = None     # Candidate vertex waiting for length_mm confirmation
        self.branchChainCompleted.connect(self._on_branch_chain_completed)
        self.underlay_item = None
        self._cached_pdf_key = None       # (file_path, page_index)
        self._cached_pdf_pixmap = None    # Cached QPixmap so scale/opacity updates are instant
        self._cached_pdf_pages = 1
        self._calibrating_pdf = False
        self._calib_points = []
        self._calib_preview_line = None
        self._dragging_table_snapshot = None
    def _get_item_anchor_pos(self, node_id: str) -> Optional[QPointF]:
        """Returns the side port position for connectors, or center position for junctions."""
        item = self.node_items.get(node_id)
        if not item:
            return None
        if hasattr(item, "get_bundle_anchor_pos"):
            return item.get_bundle_anchor_pos()
        return item.sceneBoundingRect().center()
    def re_load_topology(self):
        self.load_topology(self.current_project)
        self.update()
    def load_topology(self, current_project: HarnessProjectModel):
        self.current_project = current_project
        self.scene.clear()
        self.node_items.clear()
        self.bundle_items.clear()
        self.wire_items.clear()
        self.table_items.clear()
        self.underlay_item = None
        self._render_reference_pdf()
        data = current_project.data
        
        # 1. Create Node, Junction & Attached Table Items
        for node in data.get("nodes", []):
            pos = node.get("position_2d", {"x": 0, "y": 0})
            x, y = pos["x"], pos["y"]
            label_str = f"{node.get('ref_designator')}\n{node.get('part_number')}"
            
            n_id = node["node_id"]
            is_junction = node.get("is_junction", False) # Clean explicit boolean check
            node_map = {n["node_id"]: n for n in data.get("nodes", [])}
            node_angle = 0.0
            if not is_junction:
                connected_bundles = [
                    b for b in data.get("bundles", []) 
                    if b.get("start_node_id") == n_id or b.get("end_node_id") == n_id
                ]
                if connected_bundles:
                    # Take the first connected bundle to determine branch angle
                    b = connected_bundles[0]
                    s_id = b.get("start_node_id")
                    e_id = b.get("end_node_id")
                    
                    if s_id in node_map and e_id in node_map:
                        sp = node_map[s_id].get("position_2d", {"x": 0, "y": 0})
                        ep = node_map[e_id].get("position_2d", {"x": 0, "y": 0})
                        
                        dx = ep["x"] - sp["x"]
                        dy = ep["y"] - sp["y"]
                        
                        # Calculate angle in degrees
                        rad = math.atan2(dy, dx)
                        node_angle = math.degrees(rad)
                        
                        # If this node is the end node of the bundle, point outward (add 180 deg)
                        if e_id == n_id:
                            node_angle += 180.0

            if is_junction:
                node_item = JunctionGraphicsItem(n_id, x, y, 45, label_str, self)
                self.scene.addItem(node_item)
            else:
                node_item = NodeGraphicsItem(
                        node_id=n_id,
                        x=pos["x"],
                        y=pos["y"],
                        width=90,
                        height=60,
                        label_text=label_str,
                        canvas_ref=self,
                        dxf_path=node.get("dxf_path",None),
                        dxf_scale=float(node.get("dxf_scale", 1.0)),
                    )
                saved_rot = float(node.get("rotation", node_angle))
                node_item.set_branch_rotation(saved_rot)
                self.scene.addItem(node_item)
                
            # Table items and positioning logic follows...
            table_config = node.get("table_config", {})
            show_table = table_config.get("visible", True)
            
            if is_junction and current_project:
                wire_count = sum(1 for w in data.get("wires", []) for ep in w.get("endpoints", []) if ep.get("node_id") == n_id)
                if wire_count == 0:
                    show_table = False

            if show_table:
                table_item = ConnectorTableGraphicsItem(n_id, node,canvas_ref=self, project_model=current_project)
                offset = table_config.get("offset_2d", {"x": 50, "y": -40})
                table_item.setPos(x + offset["x"], y + offset["y"])
                self.scene.addItem(table_item)
                self.table_items[n_id] = table_item
                
            self.node_items[n_id] = node_item

        # 2. Create Persistent Bundle Items
        for bundle in data.get("bundles", []):
            
            b_id = bundle["bundle_id"]
            s_id = bundle["start_node_id"]
            e_id = bundle["end_node_id"]
            
            if s_id in node_map and e_id in node_map:
                sp_data = node_map[s_id].get("position_2d", {"x": 0, "y": 0})
                ep_data = node_map[e_id].get("position_2d", {"x": 0, "y": 0})
                
                sp = QPointF(sp_data["x"], sp_data["y"])
                ep = QPointF(ep_data["x"], ep_data["y"])
                
                b_item = BundleGraphicsItem(
                    b_id,
                    sp,
                    ep,
                    bundle,  # Passes the full bundle dictionary so coverings and styling can be read
                    self
                )
                self.scene.addItem(b_item)
                self.bundle_items[b_id] = b_item

        # 3. Create Persistent Wire Trace Items
        for wire in data.get("wires", []):
            w_id = wire["wire_id"]
            base_col = wire.get("color", "BK")
            stripe_col = wire.get("stripe_color", "")
            
            w_item = WireGraphicsItem(w_id, base_col, stripe_col, self)
            self.scene.addItem(w_item)
            self.wire_items[w_id] = w_item

        self.update_geometries()
    def keyPressEvent(self, event):
        """Handles keyboard shortcuts like Delete key on selected connectors/nodes."""
        if self.polyline_draw_mode and self._poly_length_editor is None:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._finish_polyline_chain()
                event.accept()
                return
            elif event.key() == Qt.Key_Escape:
                if self._poly_points:
                    # Cancel current uncompleted chain while staying in polyline mode
                    self._reset_polyline_state()
                else:
                    # Exit polyline mode if already idle
                    self.set_polyline_draw_mode(False)
                event.accept()
                return
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            selected_items = self.scene.selectedItems()
            for item in selected_items:
                if hasattr(item, "node_id"):
                    self.nodeDeletionRequested.emit(item.node_id)
                    event.accept()
                    return
        super().keyPressEvent(event)
        
    def update_geometries(self):
        if not self.current_project or getattr(self, "_updating_geometries", False):
            return

        self._updating_geometries = True
        try:
            # 1. Live-rotate connectors FIRST so get_bundle_anchor_pos() reflects the new angle immediately
            self._update_connector_rotations()

            # 2. Update bundles using the newly rotated connector side ports (and center for junctions)
            for bundle in self.current_project.data.get("bundles", []):
                b_id = bundle["bundle_id"]
                b_item = self.bundle_items.get(b_id)
                if b_item:
                    p1 = self._get_item_anchor_pos(bundle["start_node_id"])
                    p2 = self._get_item_anchor_pos(bundle["end_node_id"])
                    if p1 is not None and p2 is not None:
                        b_item.update_endpoints(p1, p2)

            # 3. Update connector tables to follow their parent nodes
            for node in self.current_project.data.get("nodes", []):
                n_id = node["node_id"]
                node_item = self.node_items.get(n_id)
                table_item = self.table_items.get(n_id)
                if node_item and table_item and not table_item.isSelected():
                    node_center = node_item.pos()
                    offset = node.get("table_config", {}).get("offset_2d", {"x": 50, "y": -40})
                    table_item.setPos(node_center.x() + offset["x"], node_center.y() + offset["y"])

            # 4. Update exposed breakout wire traces along routed[0]
            for wire in self.current_project.data.get("wires", []):
                w_id = wire["wire_id"]
                w_item = self.wire_items.get(w_id)
                if w_item:
                    routed = wire.get("routed_bundle_ids", [])
                    if routed and routed[0] in self.bundle_items:
                        b_item = self.bundle_items[routed[0]]
                        line = b_item.line()
                        p1 = QPointF(line.x1(), line.y1())
                        p2 = QPointF(line.x2(), line.y2())
                        w_item.update_geometry(p1, p2, offset=-4)
        finally:
            self._updating_geometries = False

    def on_node_moved(self):
        self.update_geometries()

    def highlight_entity(self, payload: dict):
        entity_type = payload.get("type")
        entity_id = payload.get("id")

        for item in self.scene.selectedItems():
            item.setSelected(False)

        if entity_type == "node":
            node_item = self.node_items.get(entity_id)
            if node_item:
                node_item.setSelected(True)
                self.centerOn(node_item)

    def _find_table_item_from_hit(self, item):
        """Walks up the parent chain to find a ConnectorTableItem if one was clicked."""
        curr = item
        while curr is not None:
            if (
                hasattr(curr, "node_id")
                and curr.node_id in self.table_items
                and self.table_items[curr.node_id] is curr
            ):
                return curr
            curr = curr.parentItem()
        return None

    def mousePressEvent(self, event):
        # 1. PDF 2-point scale calibration takes top priority when active
        if getattr(self, "_calibrating_pdf", False):
            if event.button() == Qt.LeftButton:
                pt = self.mapToScene(event.pos())
                self._calib_points.append(pt)
                if len(self._calib_points) == 1:
                    self._calib_preview_line = QGraphicsLineItem(pt.x(), pt.y(), pt.x(), pt.y())
                    self._calib_preview_line.setPen(QPen(QColor(231, 76, 60), 2, Qt.DashLine))
                    self._calib_preview_line.setZValue(20)
                    self.scene.addItem(self._calib_preview_line)
                elif len(self._calib_points) >= 2:
                    self._finish_pdf_calibration(self._calib_points[0], self._calib_points[1])
            elif event.button() == Qt.RightButton:
                self._calibrating_pdf = False
                self._calib_points.clear()
                self.unsetCursor()
                if self._calib_preview_line and self._calib_preview_line.scene():
                    self.scene.removeItem(self._calib_preview_line)
                self._calib_preview_line = None
            event.accept()
            return

        # 2. Polyline branch drawing mode
        if self.polyline_draw_mode:
            if self._poly_length_editor is not None:
                self._poly_length_editor.setFocus()
                event.accept()
                return

            if event.button() == Qt.LeftButton:
                scene_pos = self.mapToScene(event.pos())
                anchor = self._poly_points[-1]["pos"] if self._poly_points else None
                target = self._resolve_polyline_target(scene_pos, anchor)

                if not self._poly_points:
                    self._poly_points.append(target)
                    self._update_polyline_visuals(target)
                else:
                    self._open_segment_length_pause(target)

                event.accept()
                return

            elif event.button() == Qt.RightButton:
                if self._poly_segments:
                    self._finish_polyline_chain()
                elif self._poly_points:
                    self._reset_polyline_state()
                else:
                    self.set_polyline_draw_mode(False)
                event.accept()
                return

        # 3. Middle-button pan works anywhere on the canvas
        if event.button() == Qt.MiddleButton:
            self._panning = True
            self._pan_start_pos = event.pos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return

        # 4. Right-click on empty canvas space -> handled in contextMenuEvent
        item = self.itemAt(event.pos())
        if event.button() == Qt.RightButton and item is None:
            event.accept()
            return

        # 5. Identify clicked node/junction or connector table BEFORE super().mousePressEvent starts dragging
        node_item = self._find_node_item_from_hit(item)
        table_item = self._find_table_item_from_hit(item) if not node_item else None
        self._dragging_table_snapshot = None

        if node_item:
            if not (event.modifiers() & Qt.ControlModifier) and not node_item.isSelected():
                for sel in self.scene.selectedItems():
                    if sel != node_item and hasattr(sel, "node_id"):
                        sel.setSelected(False)
                node_item.setSelected(True)

            self.active_dragging_nodes = {}
            for sel in self.scene.selectedItems():
                if hasattr(sel, "node_id") and sel.node_id in self.node_items:
                    center = sel.pos()
                    self.active_dragging_nodes[sel.node_id] = {"x": center.x(), "y": center.y()}
            if node_item.node_id not in self.active_dragging_nodes:
                center = node_item.pos()
                self.active_dragging_nodes[node_item.node_id] = {"x": center.x(), "y": center.y()}

        elif table_item:
            self.active_dragging_nodes = {}
            if self.current_project:
                self._dragging_table_snapshot = deepcopy(self.current_project.data)

        else:
            if not (event.modifiers() & Qt.ControlModifier):
                for sel in self.scene.selectedItems():
                    if hasattr(sel, "node_id"):
                        sel.setSelected(False)
            self.active_dragging_nodes = {}

        # Left-click on empty space falls through to QGraphicsView's RubberBandDrag
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        # 1. End middle-button canvas panning
        if event.button() == Qt.MiddleButton and self._panning:
            self._panning = False
            self.unsetCursor()
            event.accept()
            return

        super().mouseReleaseEvent(event)

        # 2. Commit dragged node/junction positions
        if getattr(self, "active_dragging_nodes", None):
            moved_data = {}
            for node_id, old_pos in self.active_dragging_nodes.items():
                item = self.node_items.get(node_id)
                if item:
                    center = item.pos()
                    new_pos = {"x": round(center.x(), 1), "y": round(center.y(), 1)}

                    if round(old_pos["x"], 1) != new_pos["x"] or round(old_pos["y"], 1) != new_pos["y"]:
                        moved_data[node_id] = new_pos

            self.active_dragging_nodes = {}

            if moved_data:
                self.nodesMoved.emit(moved_data)

        # 3. Commit dragged connector pinout table offset to undo_stack
        if getattr(self, "_dragging_table_snapshot", None) and self.current_project:
            old_data = self._dragging_table_snapshot
            self._dragging_table_snapshot = None
            new_data = deepcopy(self.current_project.data)
            if old_data != new_data:
                main_win = getattr(self, "main_window", None)
                if main_win and hasattr(main_win, "undo_stack"):
                    cmd = MergeCommand(
                        self.current_project,
                        old_data,
                        new_data,
                        self.re_load_topology,
                        description="Move Connector Table",
                    )
                    main_win.undo_stack.push(cmd)

    def mouseReleaseEvent(self, event):
        # 1. End middle-button canvas panning
        if event.button() == Qt.MiddleButton and self._panning:
            self._panning = False
            self.unsetCursor()
            event.accept()
            return

        super().mouseReleaseEvent(event)

        # 2. Commit dragged node positions
        if getattr(self, "active_dragging_nodes", None):
            moved_data = {}
            for node_id, old_pos in self.active_dragging_nodes.items():
                item = self.node_items.get(node_id)
                if item:
                    center = item.pos()
                    new_pos = {"x": round(center.x(), 1), "y": round(center.y(), 1)}

                    if round(old_pos["x"], 1) != new_pos["x"] or round(old_pos["y"], 1) != new_pos["y"]:
                        moved_data[node_id] = new_pos

            self.active_dragging_nodes = {}

            if moved_data:
                self.nodesMoved.emit(moved_data)
    def contextMenuEvent(self, event):
        """Shows a context menu when right-clicking empty canvas space."""
        if self.polyline_draw_mode:
            event.accept()
            return

        item = self.itemAt(event.pos())
        if item is not None:
            # Forward right-clicks on items (like BundleGraphicsItem or FixtureGraphicsItem) to the scene
            super().contextMenuEvent(event)
            return

        menu = QMenu(self)
        add_connector_action = menu.addAction("Add Connector")
        menu.addSeparator()

        pdf_menu = menu.addMenu("Reference PDF")
        import_pdf_action = pdf_menu.addAction("Import PDF Underlay...")
        has_pdf = bool((self.current_project.data.get("reference_pdf") or {}).get("file_path")) if self.current_project else False
        calibrate_pdf_action = pdf_menu.addAction("Calibrate Scale (2 Points)...")
        settings_pdf_action = pdf_menu.addAction("PDF Settings (Scale / Opacity)...")
        remove_pdf_action = pdf_menu.addAction("Remove PDF Underlay")

        calibrate_pdf_action.setEnabled(has_pdf)
        settings_pdf_action.setEnabled(has_pdf)
        remove_pdf_action.setEnabled(has_pdf)

        chosen = menu.exec_(event.globalPos())
        if chosen == add_connector_action:
            scene_pos = self.mapToScene(event.pos())
            self.addConnectorRequested.emit(round(scene_pos.x(), 1), round(scene_pos.y(), 1))
        elif chosen == import_pdf_action:
            self.import_reference_pdf()
        elif chosen == calibrate_pdf_action:
            self.start_pdf_two_point_calibration()
        elif chosen == settings_pdf_action:
            self.configure_reference_pdf()
        elif chosen == remove_pdf_action and self.current_project:
            self.current_project.clear_reference_pdf()
            self._cached_pdf_key = None
            self._render_reference_pdf()

        event.accept()
    def _update_connector_rotations(self):
        """Updates and persists each connector's orientation toward its attached bundle (unless locked)."""
        if not self.current_project:
            return

        bundles = self.current_project.data.get("bundles", [])
        for node in self.current_project.data.get("nodes", []):
            if node.get("is_junction", False):
                continue

            n_id = node["node_id"]
            node_item = self.node_items.get(n_id)
            if not node_item or not hasattr(node_item, "set_branch_rotation"):
                continue

            if not node.get("auto_rotate", True):
                node_item.set_branch_rotation(float(node.get("rotation", 0.0)))
                continue

            connected = [
                b for b in bundles
                if b.get("start_node_id") == n_id or b.get("end_node_id") == n_id
            ]
            if not connected:
                node_item.set_branch_rotation(float(node.get("rotation", 0.0)))
                continue

            b = connected[0]
            s_id = b.get("start_node_id")
            e_id = b.get("end_node_id")
            s_item = self.node_items.get(s_id)
            e_item = self.node_items.get(e_id)
            if s_item and e_item:
                sp = s_item.pos()
                ep = e_item.pos()
                dx = ep.x() - sp.x()
                dy = ep.y() - sp.y()
                if math.hypot(dx, dy) > 1e-3:
                    angle = math.degrees(math.atan2(dy, dx))
                    if e_id == n_id:
                        angle += 180.0
                    angle = round(angle % 360.0, 2)
                    node["rotation"] = angle
                    node_item.set_branch_rotation(angle)
    def draw_highlighted_wires(self, painter: QPainter):
        """Renders highlighted wires directly along their stored routed_bundle_ids."""
        if not self.current_project or not hasattr(self.current_project, "data"):
            return
            
        data = self.current_project.data
        wires = data.get("wires", [])
        
        # Build a quick lookup dictionary for nodes and bundles
        nodes = {n.get("node_id"): n for n in data.get("nodes", [])}
        # Support both 'bundles' or 'branches' key variants depending on your schema
        bundles = {b.get("bundle_id") or b.get("branch_id") or b.get("id"): b for b in data.get("bundles", data.get("branches", []))}
        
        # Filter for currently highlighted wires
        highlighted_wires = [w for w in wires if w.get("is_highlighted", False)]
        if not highlighted_wires:
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        for wire_idx, wire in enumerate(highlighted_wires):
            routed_bundle_ids = wire.get("routed_bundle_ids", [])
            if not routed_bundle_ids:
                continue
                
            color_code = wire.get("color", "BK")
            stripe_code = wire.get("stripe_code", "")
            base_hex = self._get_color_hex(color_code)
            stripe_hex = self._get_color_hex(stripe_code) if stripe_code else None
            
            base_color = QColor(base_hex)
            
            # Make the wire thick enough to stand out over bundles (e.g., width 6)
            pen_width = 6.0
            pen = QPen(base_color, pen_width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            if stripe_hex:
                pen.setStyle(Qt.DashLine)

            for bundle_id in routed_bundle_ids:
                bundle = bundles.get(bundle_id)
                if not bundle:
                    continue
                    
                u = bundle.get("start_node_id") or bundle.get("from_node")
                v = bundle.get("end_node_id") or bundle.get("to_node")
                
                if u not in nodes or v not in nodes:
                    continue
                    
                pt1 = self._get_item_anchor_pos(u) or self._get_node_position(nodes[u])
                pt2 = self._get_item_anchor_pos(v) or self._get_node_position(nodes[v])
                
                offset_vector = self._calculate_parallel_offset(pt1, pt2, wire_idx)
                
                # 1. Draw a contrasting outer halo (e.g., white or dark border) so it stands out against any bundle style
                halo_pen = QPen(QColor(255, 255, 255), pen_width + 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                painter.setPen(halo_pen)
                painter.drawLine(pt1 + offset_vector, pt2 + offset_vector)
                
                # 2. Draw the actual wire on top
                painter.setPen(pen)
                painter.drawLine(pt1 + offset_vector, pt2 + offset_vector)

        painter.restore()

    def _get_node_position(self, node_dict: dict) -> QPointF:
        pos = node_dict.get("position_2d", {})
        x = pos.get("x", node_dict.get("x", 0.0))
        y = pos.get("y", node_dict.get("y", 0.0))
        return QPointF(x, y)

    def _calculate_parallel_offset(self, pt1: QPointF, pt2: QPointF, index: int) -> QPointF:
        if index == 0:
            return QPointF(0, 0)
        
        dx = pt2.x() - pt1.x()
        dy = pt2.y() - pt1.y()
        length = (dx ** 2 + dy ** 2) ** 0.5
        if length == 0:
            return QPointF(0, 0)
            
        nx = -dy / length
        ny = dx / length
        spacing = 3.0
        multiplier = ((index + 1) // 2) * (1 if index % 2 != 0 else -1)
        
        return QPointF(nx * spacing * multiplier, ny * spacing * multiplier)

    def _get_color_hex(self, code: str) -> str:
        try:
            colors = DatabaseManager.get_colors()
            for col in colors:
                print(col.get("code"),code,col.get("code")==code)
                if col.get("code") == code:
                    h = col.get("hex") or col.get("hex_value")
                    if h:
                        print("found ",code)
                        return h
        except Exception as e:
            print(str(e))
            pass
            
        mapping = {
            "BK": "#1a1a1a"
        }
        def_code = mapping.get(code.upper(), "#7F7F7F")
        print("not found",code)
        return def_code
    def drawForeground(self, painter: QPainter, rect):
        """Automatically transformed to Scene coordinates by QGraphicsView."""
        super().drawForeground(painter, rect)
        self.draw_highlighted_wires(painter)
    def wheelEvent(self, event: QWheelEvent):
        zoom_in_factor = 1.15
        zoom_out_factor = 1.0 / zoom_in_factor
        if event.angleDelta().y() > 0:
            self.scale(zoom_in_factor, zoom_in_factor)
        else:
            self.scale(zoom_out_factor, zoom_out_factor)
        self.zoomChanged.emit(self.transform().m11() * 100.0)
    def reset_zoom(self):
        self.resetTransform()
        self.zoomChanged.emit(100.0)
    def drawBackground(self, painter: QPainter, rect):
        """Draws a subtle CAD engineering grid with minor (20px) and major (100px) lines."""
        super().drawBackground(painter, rect)
        if not self.show_grid:
            return
        minor_step = 20
        major_step = 100

        left = int(math.floor(rect.left() / minor_step)) * minor_step
        top = int(math.floor(rect.top() / minor_step)) * minor_step
        right = int(math.ceil(rect.right()))
        bottom = int(math.ceil(rect.bottom()))

        minor_lines = []
        major_lines = []

        for x in range(left, right + minor_step, minor_step):
            line = (x, rect.top(), x, rect.bottom())
            if x % major_step == 0:
                major_lines.append(line)
            else:
                minor_lines.append(line)

        for y in range(top, bottom + minor_step, minor_step):
            line = (rect.left(), y, rect.right(), y)
            if y % major_step == 0:
                major_lines.append(line)
            else:
                minor_lines.append(line)

        painter.save()
        # Use cosmetic pens (width 0) so grid lines remain crisp 1px regardless of zoom level
        minor_pen = QPen(QColor(225, 229, 234), 0)
        major_pen = QPen(QColor(206, 212, 218), 0)

        painter.setPen(minor_pen)
        for x1, y1, x2, y2 in minor_lines:
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        painter.setPen(major_pen)
        for x1, y1, x2, y2 in major_lines:
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        painter.restore()
    
    def set_grid_visible(self, visible: bool):
        """Shows or hides the background CAD grid and refreshes the viewport."""
        visible = bool(visible)
        if self.show_grid != visible:
            self.show_grid = visible
            self.viewport().update()
            self.gridToggled.emit(self.show_grid)

    def toggle_grid(self) -> bool:
        """Toggles background CAD grid visibility and returns the new state."""
        self.set_grid_visible(not self.show_grid)
        return self.show_grid
    def set_angle_snap_enabled(self, enabled: bool):
        """Enables or disables 15-degree magnetic branch angle snapping."""
        enabled = bool(enabled)
        if self.snap_angles != enabled:
            self.snap_angles = enabled
            self.angleSnapToggled.emit(self.snap_angles)

    def toggle_angle_snap(self) -> bool:
        """Toggles 15-degree branch angle snapping and returns the new state."""
        self.set_angle_snap_enabled(not self.snap_angles)
        return self.snap_angles
    def snap_connector_position(self, node_id: str, proposed_pos: QPointF) -> QPointF:
        """Snaps proposed_pos so the attached branch aligns to 15° increments when within tolerance."""
        if not self.snap_angles or not self.current_project:
            return proposed_pos

        bundles = self.current_project.data.get("bundles", [])
        connected = [
            b for b in bundles
            if b.get("start_node_id") == node_id or b.get("end_node_id") == node_id
        ]
        if not connected:
            return proposed_pos

        # Use the primary connected bundle's opposite node as the pivot anchor
        b = connected[0]
        other_id = b["end_node_id"] if b["start_node_id"] == node_id else b["start_node_id"]
        other_item = self.node_items.get(other_id)
        if not other_item:
            return proposed_pos

        # Do not snap if both endpoints are being dragged together in a multi-select
        if other_id in getattr(self, "active_dragging_nodes", {}):
            return proposed_pos

        pivot = other_item.sceneBoundingRect().center()
        dx = proposed_pos.x() - pivot.x()
        dy = proposed_pos.y() - pivot.y()
        dist = math.hypot(dx, dy)
        if dist < 1e-3:
            return proposed_pos

        raw_deg = math.degrees(math.atan2(dy, dx))
        step = self.angle_snap_step
        snapped_deg = round(raw_deg / step) * step

        # Only snap if within the magnetic tolerance window (so free angles are still possible)
        if abs(raw_deg - snapped_deg) <= self.angle_snap_tolerance:
            snapped_rad = math.radians(snapped_deg)
            return QPointF(
                pivot.x() + dist * math.cos(snapped_rad),
                pivot.y() + dist * math.sin(snapped_rad)
            )

        return proposed_pos
    def set_polyline_draw_mode(self, enabled: bool):
        """Enables or disables interactive polyline branch drawing mode."""
        enabled = bool(enabled)
        if self.polyline_draw_mode == enabled:
            return
        self.polyline_draw_mode = enabled
        self._reset_polyline_state()
        if enabled:
            self.setCursor(Qt.CrossCursor)
        else:
            self.unsetCursor()
        self.polylineDrawModeToggled.emit(self.polyline_draw_mode)

    def toggle_polyline_draw_mode(self) -> bool:
        """Toggles polyline branch drawing mode and returns the new state."""
        self.set_polyline_draw_mode(not self.polyline_draw_mode)
        return self.polyline_draw_mode

    def set_ortho_snap_enabled(self, enabled: bool):
        """Enables or disables 90-degree orthogonal snapping during polyline drawing."""
        self.ortho_snap = bool(enabled)
        self.orthoSnapToggled.emit(self.ortho_snap)

    def _reset_polyline_state(self):
        """Removes all temporary rubber-band lines, snap markers, and active inline editors."""
        if self._poly_length_editor is not None:
            self._poly_length_editor.deleteLater()
            self._poly_length_editor = None

        for attr in ("_poly_preview_path", "_poly_rubber_line", "_poly_snap_marker"):
            item = getattr(self, attr, None)
            if item is not None:
                if item.scene():
                    item.scene().removeItem(item)
                setattr(self, attr, None)
        for n_item in self.node_items.values():
            if hasattr(n_item, "set_hovered"):
                n_item.set_hovered(False)
            elif hasattr(n_item, "default_pen"):
                n_item.setPen(n_item.default_pen)
                n_item.setBrush(n_item.default_brush)

        for b_item in self.bundle_items.values():
            if hasattr(b_item, "set_hovered"):
                b_item.set_hovered(False)
        self._poly_points.clear()
        self._poly_segments.clear()
        self._pending_vertex = None
    def _resolve_polyline_target(self, raw_scene_pos: QPointF, anchor_pos: Optional[QPointF] = None) -> dict:
        """
        Resolves the target point for a polyline click/hover:
        1. Direct hit or proximity snap to existing NodeGraphicsItem / JunctionGraphicsItem.
        2. Proximity snap onto existing BundleGraphicsItem segments for mid-bundle T-splits.
        3. Free canvas space constrained by ortho_snap (90°) or angle_snap (15° increments).
        """
        node_snap_radius = 25.0
        bundle_snap_radius = 16.0

        # 1a. Direct hit check: clicking anywhere inside a connector or junction body connects to it
        for n_id, item in self.node_items.items():
            local_pt = item.mapFromScene(raw_scene_pos)
            if item.contains(local_pt):
                pt = self._get_item_anchor_pos(n_id) or item.sceneBoundingRect().center()
                return {
                    "pos": pt,
                    "target_type": "node",
                    "target_id": n_id,
                    "snapped": True
                }

        # 1b. Proximity snap check around node anchor or center
        best_node_id = None
        best_node_pos = None
        best_node_dist = node_snap_radius

        for n_id, item in self.node_items.items():
            anchor_pt = self._get_item_anchor_pos(n_id) or item.sceneBoundingRect().center()
            center_pt = item.sceneBoundingRect().center()
            dist = min(
                math.hypot(raw_scene_pos.x() - anchor_pt.x(), raw_scene_pos.y() - anchor_pt.y()),
                math.hypot(raw_scene_pos.x() - center_pt.x(), raw_scene_pos.y() - center_pt.y())
            )
            if dist < best_node_dist:
                best_node_dist = dist
                best_node_id = n_id
                best_node_pos = anchor_pt

        if best_node_id is not None:
            return {
                "pos": best_node_pos,
                "target_type": "node",
                "target_id": best_node_id,
                "snapped": True
            }

        # Apply angular constraints (ortho_snap takes precedence over angle_snap)
        constrained_pos = QPointF(raw_scene_pos)
        if anchor_pos is not None:
            dx = raw_scene_pos.x() - anchor_pos.x()
            dy = raw_scene_pos.y() - anchor_pos.y()
            dist = math.hypot(dx, dy)
            if dist > 1e-3:
                raw_deg = math.degrees(math.atan2(dy, dx))
                if getattr(self, "ortho_snap", False):
                    snapped_deg = round(raw_deg / 90.0) * 90.0
                    rad = math.radians(snapped_deg)
                    constrained_pos = QPointF(
                        anchor_pos.x() + dist * math.cos(rad),
                        anchor_pos.y() + dist * math.sin(rad)
                    )
                elif getattr(self, "snap_angles", False):
                    step = getattr(self, "angle_snap_step", 15.0)
                    tol = getattr(self, "angle_snap_tolerance", 3.5)
                    snapped_deg = round(raw_deg / step) * step
                    if abs(raw_deg - snapped_deg) <= tol:
                        rad = math.radians(snapped_deg)
                        constrained_pos = QPointF(
                            anchor_pos.x() + dist * math.cos(rad),
                            anchor_pos.y() + dist * math.sin(rad)
                        )

        # 2. Check existing bundle segments for mid-bundle T-junction splitting
        best_bundle_id = None
        best_proj_pos = None
        best_bundle_dist = bundle_snap_radius

        for b_id, b_item in self.bundle_items.items():
            line = b_item.line()
            p1, p2 = line.p1(), line.p2()
            bx, by = p2.x() - p1.x(), p2.y() - p1.y()
            len_sq = bx * bx + by * by
            if len_sq < 1e-5:
                continue

            t = ((constrained_pos.x() - p1.x()) * bx + (constrained_pos.y() - p1.y()) * by) / len_sq
            if 0.03 < t < 0.97:
                proj = QPointF(p1.x() + t * bx, p1.y() + t * by)
                dist = math.hypot(constrained_pos.x() - proj.x(), constrained_pos.y() - proj.y())
                if dist < best_bundle_dist:
                    best_bundle_dist = dist
                    best_bundle_id = b_id
                    best_proj_pos = proj

        if best_bundle_id is not None:
            return {
                "pos": best_proj_pos,
                "target_type": "bundle",
                "target_id": best_bundle_id,
                "snapped": True
            }

        # 3. Free space -> creates a new intermediate junction point
        return {
            "pos": constrained_pos,
            "target_type": "new_junction",
            "target_id": None,
            "snapped": False
        }

    def _update_polyline_visuals(self, cursor_target: Optional[dict] = None):
        """Updates the temporary preview path, rubber-band segment, and snap ring."""
        # Ensure preview graphics items exist in the scene
        if self._poly_preview_path is None:
            self._poly_preview_path = QGraphicsPathItem()
            self._poly_preview_path.setPen(QPen(QColor(41, 128, 185), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            self._poly_preview_path.setZValue(10)
            self.scene.addItem(self._poly_preview_path)

        if self._poly_rubber_line is None:
            self._poly_rubber_line = QGraphicsLineItem()
            self._poly_rubber_line.setPen(QPen(QColor(52, 152, 219), 2.5, Qt.DashLine, Qt.RoundCap))
            self._poly_rubber_line.setZValue(11)
            self.scene.addItem(self._poly_rubber_line)

        if self._poly_snap_marker is None:
            self._poly_snap_marker = QGraphicsEllipseItem(-7, -7, 14, 14)
            self._poly_snap_marker.setPen(QPen(QColor(46, 204, 113), 2.5))
            self._poly_snap_marker.setBrush(QBrush(QColor(46, 204, 113, 60)))
            self._poly_snap_marker.setZValue(12)
            self._poly_snap_marker.hide()
            self.scene.addItem(self._poly_snap_marker)

        # Draw committed vertices in the current polyline chain
        path = QPainterPath()
        if self._poly_points:
            path.moveTo(self._poly_points[0]["pos"])
            for pt_info in self._poly_points[1:]:
                path.lineTo(pt_info["pos"])
        self._poly_preview_path.setPath(path)

        # Draw active rubber-band line from last anchor to cursor (or pending paused vertex)
        if self._poly_points and (cursor_target is not None or self._pending_vertex is not None):
            anchor = self._poly_points[-1]["pos"]
            end_pt = self._pending_vertex["pos"] if self._pending_vertex else cursor_target["pos"]
            self._poly_rubber_line.setLine(anchor.x(), anchor.y(), end_pt.x(), end_pt.y())
            self._poly_rubber_line.show()
        else:
            self._poly_rubber_line.hide()

        # Highlight magnetic snap point when hovering over a node, junction, or bundle
        active_target = self._pending_vertex or cursor_target
        if active_target and active_target.get("snapped"):
            self._poly_snap_marker.setPos(active_target["pos"])
            self._poly_snap_marker.show()
        else:
            self._poly_snap_marker.hide()

    def _open_segment_length_pause(self, target_info: dict):
        """Pauses polyline tracking and opens a lightweight QLineEdit near the clicked vertex for length_mm."""
        if self._poly_length_editor is not None:
            self._poly_length_editor.deleteLater()
            self._poly_length_editor = None

        self._pending_vertex = target_info
        self._update_polyline_visuals()

        anchor = self._poly_points[-1]["pos"]
        end_pt = target_info["pos"]
        default_len = int(round(math.hypot(end_pt.x() - anchor.x(), end_pt.y() - anchor.y())))

        view_pos = self.mapFromScene(end_pt)
        editor = QLineEdit(self)
        editor.setPlaceholderText(f"{default_len} mm")
        editor.setGeometry(int(view_pos.x() + 12), int(view_pos.y() - 14), 95, 26)
        editor.setStyleSheet(
            "background: #ffffff; border: 2px solid #2980b9; border-radius: 4px; "
            "padding: 2px 6px; font-weight: bold; color: #2c3e50;"
        )
        editor.show()
        editor.setFocus()
        self._poly_length_editor = editor

        # Intercept Enter/Return (confirm) and Esc (cancel segment without exiting polyline mode)
        orig_key_press = editor.keyPressEvent

        def editor_key_press(ev):
            if ev.key() in (Qt.Key_Return, Qt.Key_Enter):
                raw_txt = editor.text().strip()
                if not raw_txt:
                    length_val = float(default_len)
                else:
                    try:
                        length_val = float(raw_txt)
                    except ValueError:
                        editor.selectAll()
                        return
                self._commit_pending_segment(length_val)
                ev.accept()
                return
            elif ev.key() == Qt.Key_Escape:
                self._cancel_pending_segment()
                ev.accept()
                return
            orig_key_press(ev)

        editor.keyPressEvent = editor_key_press

    def _commit_pending_segment(self, length_mm: float):
        """Confirms the paused segment with length_mm and resumes rubber-band drawing from the new vertex."""
        if not self._pending_vertex or not self._poly_points:
            return

        start_pt = self._poly_points[-1]
        end_pt = self._pending_vertex

        self._poly_segments.append({
            "start": {
                "x": round(start_pt["pos"].x(), 1),
                "y": round(start_pt["pos"].y(), 1),
                "target_type": start_pt["target_type"],
                "target_id": start_pt["target_id"],
            },
            "end": {
                "x": round(end_pt["pos"].x(), 1),
                "y": round(end_pt["pos"].y(), 1),
                "target_type": end_pt["target_type"],
                "target_id": end_pt["target_id"],
            },
            "length_mm": round(float(length_mm), 1),
        })

        self._poly_points.append(end_pt)
        self._pending_vertex = None

        if self._poly_length_editor is not None:
            self._poly_length_editor.deleteLater()
            self._poly_length_editor = None

        self._update_polyline_visuals()

    def _cancel_pending_segment(self):
        """Cancels only the paused vertex segment and resumes rubber-band tracking from the prior anchor."""
        self._pending_vertex = None
        if self._poly_length_editor is not None:
            self._poly_length_editor.deleteLater()
            self._poly_length_editor = None
        self._update_polyline_visuals()

    def _finish_polyline_chain(self):
        """Completes the polyline chain, cleans up preview items, and emits branchChainCompleted(list)."""
        segments = list(self._poly_segments)
        print("poly finished")
        self._reset_polyline_state()
        if segments:
            self.branchChainCompleted.emit(segments)
    def _on_branch_chain_completed(self, segments: list):
        """Commits a completed polyline chain to HarnessProjectModel with a single undo/redo step."""
        if not segments or not self.current_project:
            return

        model = self.current_project
        old_data = deepcopy(model.data)

        # Cache created/split node IDs by rounded (x, y) so consecutive segments share vertices
        resolved_nodes_by_coord = {}

        # Track auto-incrementing Z-junction designators (Z1, Z2, ...)
        existing_z_nums = []
        for n in model.data.get("nodes", []):
            ref = str(n.get("ref_designator", "")).upper()
            if ref.startswith("Z") and ref[1:].isdigit():
                existing_z_nums.append(int(ref[1:]))
        next_z_idx = (max(existing_z_nums) + 1) if existing_z_nums else 1

        def next_junction_ref() -> str:
            nonlocal next_z_idx
            ref = f"Z{next_z_idx}"
            next_z_idx += 1
            return ref

        def resolve_vertex(pt: dict) -> Optional[str]:
            coord_key = (round(float(pt["x"]), 1), round(float(pt["y"]), 1))
            if coord_key in resolved_nodes_by_coord:
                return resolved_nodes_by_coord[coord_key]

            t_type = pt.get("target_type")
            t_id = pt.get("target_id")

            if t_type == "node" and t_id:
                return t_id

            if t_type == "bundle" and t_id:
                # Split existing bundle at snapped projection point and return the new Z-junction ID
                j_ref = next_junction_ref()
                j_id = model.break_bundle(t_id, j_ref, coord_key[0], coord_key[1])
                if j_id:
                    resolved_nodes_by_coord[coord_key] = j_id
                    return j_id

            # Default / "new_junction": create a standalone intermediate Z-junction node
            j_ref = next_junction_ref()
            j_id = f"node_z_{uuid.uuid4().hex[:4].upper()}"
            model.add_node(
                node_id=j_id,
                part_number="SPLICE-Z-JUNCTION",
                ref_designator=j_ref,
                x=coord_key[0],
                y=coord_key[1],
                fb_x=coord_key[0],
                fb_y=coord_key[1],
                pins=[],
                is_junction=True,
            )
            resolved_nodes_by_coord[coord_key] = j_id
            return j_id

        created_count = 0
        for seg in segments:
            start_node_id = resolve_vertex(seg["start"])
            end_node_id = resolve_vertex(seg["end"])

            if not start_node_id or not end_node_id or start_node_id == end_node_id:
                continue

            bundle_id = f"BUN-{uuid.uuid4().hex[:4].upper()}"
            length_mm = float(seg.get("length_mm", 0.0))
            model.add_bundle(
                bundle_id=bundle_id,
                start_node_id=start_node_id,
                end_node_id=end_node_id,
                length_mm=length_mm,
            )
            created_count += 1

        if created_count == 0:
            return

        new_data = deepcopy(model.data)
        main_win = getattr(self, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            desc = f"Draw Branch Chain ({created_count} segment{'s' if created_count != 1 else ''})"
            cmd = MergeCommand(model, old_data, new_data, self.re_load_topology, description=desc)
            main_win.undo_stack.push(cmd)

        self.re_load_topology()
    def _find_node_item_from_hit(self, item):
        """Walks up the parent chain to find a NodeGraphicsItem or JunctionGraphicsItem."""
        curr = item
        while curr is not None:
            if hasattr(curr, "node_id") and curr.node_id in self.node_items:
                return self.node_items[curr.node_id]
            curr = curr.parentItem()
        return None
    def _render_reference_pdf(self):
        """Loads and displays the project's reference_pdf underlay behind all canvas elements."""
        if self.underlay_item is not None:
            if self.underlay_item.scene():
                self.scene.removeItem(self.underlay_item)
            self.underlay_item = None

        if not self.current_project:
            return

        ref_cfg = self.current_project.data.get("reference_pdf") or {}
        file_path = ref_cfg.get("file_path", "").strip()
        if not file_path or not ref_cfg.get("visible", True):
            return

        if not os.path.exists(file_path):
            return

        page_index = int(ref_cfg.get("page_index", 0))
        cache_key = (file_path, page_index)

        # Rasterize PDF page at 200 DPI (cached so changing scale/opacity doesn't re-parse the PDF)
        if self._cached_pdf_key != cache_key or self._cached_pdf_pixmap is None:
            try:
                doc = pymupdf.open(file_path)
                self._cached_pdf_pages = len(doc)
                safe_page = max(0, min(page_index, len(doc) - 1))
                page = doc.load_page(safe_page)
                zoom = 200.0 / 72.0  # 200 DPI crisp vector rasterization
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=True)
                img = QImage(
                    pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGBA8888
                ).copy()
                doc.close()

                self._cached_pdf_key = cache_key
                self._cached_pdf_pixmap = QPixmap.fromImage(img)
            except Exception as exc:
                print(f"Failed to load reference PDF '{file_path}': {exc}")
                return

        item = ReferencePdfUnderlayItem(self._cached_pdf_pixmap)
        item.setPos(float(ref_cfg.get("x", 0.0)), float(ref_cfg.get("y", 0.0)))
        item.setScale(float(ref_cfg.get("scale", 1.0)))
        item.setOpacity(float(ref_cfg.get("opacity", 0.5)))
        self.scene.addItem(item)
        self.underlay_item = item

    def import_reference_pdf(self):
        """Prompts the user to pick a PDF file and attaches it to the project as an underlay."""
        if not self.current_project:
            return

        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select Reference PDF", "", "PDF Drawings (*.pdf)"
        )
        if not file_path:
            return

        self.current_project.set_reference_pdf(
            file_path=file_path,
            page_index=0,
            x=0.0,
            y=0.0,
            scale=1.0,
            opacity=0.5,
            visible=True
        )
        self._cached_pdf_key = None
        self._render_reference_pdf()

    def configure_reference_pdf(self):
        """Opens the settings dialog to adjust scale, offset, opacity, page, or visibility."""
        if not self.current_project:
            return

        ref_cfg = self.current_project.data.get("reference_pdf") or {}
        if not ref_cfg.get("file_path"):
            self.import_reference_pdf()
            return

        dlg = ReferencePdfDialog(ref_cfg, page_count=self._cached_pdf_pages, parent=self)
        if dlg.exec_() == QDialog.Accepted:
            self.current_project.update_reference_pdf(**dlg.get_values())
            self._render_reference_pdf()

    def start_pdf_two_point_calibration(self):
        """Starts 2-point reference scale calibration (click two known points on the PDF)."""
        if not self.current_project or not self.underlay_item:
            QMessageBox.information(self, "Reference PDF", "Load a visible Reference PDF first.")
            return

        if self.polyline_draw_mode:
            self.set_polyline_draw_mode(False)

        self._calibrating_pdf = True
        self._calib_points.clear()
        self.setCursor(Qt.CrossCursor)

    def _finish_pdf_calibration(self, p1: QPointF, p2: QPointF):
        """Computes new underlay scale from two clicked points and a user-entered real distance."""
        self._calibrating_pdf = False
        self._calib_points.clear()
        self.unsetCursor()
        if self._calib_preview_line and self._calib_preview_line.scene():
            self.scene.removeItem(self._calib_preview_line)
        self._calib_preview_line = None

        measured_px = math.hypot(p2.x() - p1.x(), p2.y() - p1.y())
        if measured_px < 1.0:
            return

        known_mm, ok = QInputDialog.getDouble(
            self,
            "Calibrate Reference PDF Scale",
            f"Measured span: {measured_px:.1f} canvas units.\nEnter actual distance between these two points (mm):",
            value=100.0,
            min=0.1,
            max=100000.0,
            decimals=2
        )
        if not ok:
            return

        ref_cfg = self.current_project.data.get("reference_pdf", {})
        old_scale = float(ref_cfg.get("scale", 1.0))
        new_scale = round(old_scale * (known_mm / measured_px), 5)

        self.current_project.update_reference_pdf(scale=new_scale)
        self._render_reference_pdf()
    def on_table_moved(self, node_id: str, new_table_pos: QPointF):
        """Syncs dragged pinout table offset relative to its parent connector into HarnessProjectModel."""
        if not self.current_project or getattr(self, "_updating_geometries", False):
            return
        node_item = self.node_items.get(node_id)
        if not node_item:
            return
        node_center = node_item.pos()
        dx = new_table_pos.x() - node_center.x()
        dy = new_table_pos.y() - node_center.y()
        self.current_project.set_node_table_offset(node_id, dx, dy)