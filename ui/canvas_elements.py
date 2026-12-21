from PyQt5.QtWidgets import (
 QGraphicsRectItem,QGraphicsTextItem, QGraphicsItem,QGraphicsItemGroup,QStyle,QFormLayout, QComboBox, QDoubleSpinBox,
    QCheckBox, QDialogButtonBox, QGraphicsPolygonItem,QApplication,QGraphicsPixmapItem,QDialog,QGraphicsPathItem,QGraphicsEllipseItem,
    QGraphicsLineItem,QMenu,QInputDialog,QLineEdit
 )
from PyQt5.QtCore import Qt, QPointF, QRectF
from PyQt5.QtGui import QPen, QBrush, QColor, QFont, QWheelEvent, QPainter, QPixmap, QTransform, QPolygonF, QPainterPath, QImage
from ui.bundle_dialog import BundlePropertiesDialog
from core.harness_model import HarnessProjectModel
import math
import os
from copy import deepcopy
from database import DatabaseManager
from commands.harness_commands import MergeCommand
import uuid
from typing import Optional
import ezdxf
_DXF_PATH_CACHE = {}  # { (file_path, target_height, scale): QPainterPath }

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
        self.setZValue(-100)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)
        self.setFlag(QGraphicsItem.ItemIsSelectable, False)
        self.setFlag(QGraphicsItem.ItemIsMovable, False)
        self.setTransformationMode(Qt.SmoothTransformation)

    def shape(self) -> QPainterPath:
        return QPainterPath()

    def contains(self, point: QPointF) -> bool:
        return False


class BundlePatternFactory:
    """Generates seamlessly repeating pixmap patterns for harness bundle covering."""

    @staticmethod
    def create_corrugated_pattern(color_hex="#2C3E50", rib_color_hex="#7F8C8D"):
        pixmap = QPixmap(12, 20)
        pixmap.fill(QColor(color_hex))

        painter = QPainter(pixmap)
        painter.setPen(QPen(QColor(rib_color_hex), 2))
        painter.drawLine(3, 0, 3, 20)
        painter.setPen(QPen(QColor("#1A252F"), 2))
        painter.drawLine(9, 0, 9, 20)
        painter.end()

        return QBrush(pixmap)

    @staticmethod
    def create_pvc_pattern(color_hex="#34495E") -> QBrush:
        pixmap = QPixmap(16, 16)
        pixmap.fill(QColor(color_hex))

        painter = QPainter(pixmap)
        painter.setPen(QPen(QColor("#5D6D7E"), 1))
        painter.drawLine(0, 4, 16, 4)
        painter.end()

        return QBrush(pixmap)

    @staticmethod
    def create_tape_pattern(color_hex="#1C2833") -> QBrush:
        pixmap = QPixmap(16, 16)
        pixmap.fill(QColor(color_hex))

        painter = QPainter(pixmap)
        painter.setPen(QPen(QColor("#566573"), 1.5))
        painter.drawLine(0, 16, 16, 0)
        painter.end()

        return QBrush(pixmap)


class FixtureDialog(QDialog):
    """Modal dialog for adding or editing a point fixture (clip, grommet, tie, label) on a bundle."""

    def __init__(
        self,
        bundle_data: dict,
        node_ref_map: dict,
        default_anchor_id: str,
        default_offset_mm: float,
        unit_label: str = "mm",
        existing_fixture: Optional[dict] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.existing_fixture = existing_fixture
        is_edit = existing_fixture is not None
        title_target = existing_fixture.get("fixture_id", "Fixture") if is_edit else bundle_data.get("bundle_id", "Bundle")
        self.setWindowTitle(f"{'Edit' if is_edit else 'Add'} Fixture ({title_target})")
        self.setMinimumWidth(330)

        layout = QFormLayout(self)

        self.type_combo = QComboBox()
        self.type_combo.addItems(["CLIP", "GROMMET", "TIE", "LABEL"])
        if is_edit:
            idx = self.type_combo.findText(str(existing_fixture.get("fixture_type", "CLIP")).upper())
            if idx >= 0:
                self.type_combo.setCurrentIndex(idx)
            self.type_combo.setEnabled(False)  # Fixture type is immutable in update_bundle_fixture
        layout.addRow("Fixture Type:", self.type_combo)

        self.part_input = QLineEdit()
        self.part_input.setPlaceholderText("e.g., CLP-1420-BLK")
        if is_edit:
            self.part_input.setText(str(existing_fixture.get("part_number", "")))
            self.part_input.setEnabled(False)  # Part number is immutable in update_bundle_fixture
        layout.addRow("Part Number:", self.part_input)

        self.anchor_combo = QComboBox()
        start_id = bundle_data.get("start_node_id", "")
        end_id = bundle_data.get("end_node_id", "")
        self.anchor_combo.addItem(f"{node_ref_map.get(start_id, start_id)} (Start)", start_id)
        self.anchor_combo.addItem(f"{node_ref_map.get(end_id, end_id)} (End)", end_id)
        target_anchor = existing_fixture.get("anchor_node_id", default_anchor_id) if is_edit else default_anchor_id
        if target_anchor == end_id:
            self.anchor_combo.setCurrentIndex(1)
        layout.addRow("Anchor Node:", self.anchor_combo)

        max_len = max(10000.0, float(bundle_data.get("length_mm", 0.0)))
        self.offset_spin = QDoubleSpinBox()
        self.offset_spin.setRange(0.0, max_len)
        self.offset_spin.setDecimals(1)
        self.offset_spin.setSuffix(f" {unit_label}")
        self.offset_spin.setValue(
            round(float(existing_fixture.get("offset_mm", default_offset_mm)) if is_edit else default_offset_mm, 1)
        )
        layout.addRow("Offset:", self.offset_spin)

        self.tol_plus_spin = QDoubleSpinBox()
        self.tol_plus_spin.setRange(0.0, 100.0)
        self.tol_plus_spin.setDecimals(1)
        self.tol_plus_spin.setValue(float(existing_fixture.get("tol_plus_mm", 2.0)) if is_edit else 2.0)
        layout.addRow(f"Tolerance (+ {unit_label}):", self.tol_plus_spin)

        self.tol_minus_spin = QDoubleSpinBox()
        self.tol_minus_spin.setRange(0.0, 100.0)
        self.tol_minus_spin.setDecimals(1)
        self.tol_minus_spin.setValue(float(existing_fixture.get("tol_minus_mm", 2.0)) if is_edit else 2.0)
        layout.addRow(f"Tolerance (- {unit_label}):", self.tol_minus_spin)

        self.orientation_combo = QComboBox()
        self.orientation_combo.addItems(list(HarnessProjectModel.VALID_ORIENTATIONS))
        if is_edit:
            o_idx = self.orientation_combo.findText(str(existing_fixture.get("orientation", "front")).lower())
            if o_idx >= 0:
                self.orientation_combo.setCurrentIndex(o_idx)
        layout.addRow("Orientation:", self.orientation_combo)

        self.ref_check = QCheckBox("Reference Dimension Only")
        if is_edit:
            self.ref_check.setChecked(bool(existing_fixture.get("is_reference", False)))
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
    """Renders a point fixture (clip, grommet, tie, label) along a bundle with dimension/tolerance/orientation callouts."""

    def __init__(self, fixture_data: dict, bundle_data: dict, parent_bundle_item: QGraphicsItem):
        super().__init__(parent_bundle_item)
        self.fixture_data = fixture_data
        self.bundle_data = bundle_data

        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setZValue(3)

        dim_pen = QPen(QColor(30, 39, 46), 1.1, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin)
        arrow_brush = QBrush(QColor(30, 39, 46))

        # Fixture symbol styled according to fixture_type
        self.symbol_item = QGraphicsEllipseItem(-6, -6, 12, 12, self)
        self._apply_symbol_style()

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

        # Dimension + tolerance + orientation text
        self.callout_text = QGraphicsTextItem(self)
        self.callout_text.setFont(QFont("Segoe UI", 8, QFont.Bold))
        self.callout_text.setDefaultTextColor(QColor(30, 39, 46))

        self._format_dimension_label()

    def _apply_symbol_style(self):
        ftype = str(self.fixture_data.get("fixture_type", "CLIP")).upper()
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
        else:  # CLIP
            self.symbol_item.setRect(-6, -9, 12, 18)
            self.symbol_item.setBrush(QBrush(QColor(52, 152, 219)))
            self.symbol_item.setPen(QPen(QColor(31, 97, 141), 1.5))

    def _format_dimension_label(self):
        """Formats the nominal offset, tolerance, and non-default orientation (e.g., '25 ±2 [LEFT]')."""
        offset_mm = float(self.fixture_data.get("offset_mm", 0.0))
        tol_p = float(self.fixture_data.get("tol_plus_mm", 2.0))
        tol_m = float(self.fixture_data.get("tol_minus_mm", 2.0))
        is_ref = bool(self.fixture_data.get("is_reference", False))
        orientation = str(self.fixture_data.get("orientation", "front")).lower().strip()

        val_str = f"{offset_mm:g}"
        if is_ref:
            text = f"({val_str})"
        elif abs(tol_p - tol_m) < 1e-6:
            text = f"{val_str} ±{tol_p:g}" if tol_p > 0 else val_str
        else:
            text = f"{val_str} +{tol_p:g}/-{tol_m:g}"

        if orientation and orientation != "front":
            text = f"{text} [{orientation.upper()}]"

        self.callout_text.setPlainText(text)

    @staticmethod
    def _make_arrowhead(tip_x: float, tip_y: float, dir_x: float, length: float = 7.0, half_w: float = 2.0) -> QPolygonF:
        return QPolygonF([
            QPointF(tip_x, tip_y),
            QPointF(tip_x - dir_x * length, tip_y - half_w),
            QPointF(tip_x - dir_x * length, tip_y + half_w),
        ])

    def update_transform(self, p1: QPointF, p2: QPointF, tier_offset: float = 0.0):
        """Positions the fixture and draws CAD witness lines, arrows, and text at the given vertical tier."""
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        px_len = math.hypot(dx, dy)
        if px_len < 1e-5:
            return

        self.prepareGeometryChange()

        total_mm = float(self.bundle_data.get("length_mm", 0.0))
        offset_mm = float(self.fixture_data.get("offset_mm", 0.0))
        anchor_id = self.fixture_data.get("anchor_node_id")
        is_end_anchored = (anchor_id == self.bundle_data.get("end_node_id"))

        ratio = max(0.0, min(1.0, offset_mm / total_mm)) if total_mm > 0 else 0.5
        if is_end_anchored:
            ratio = 1.0 - ratio

        fx = p1.x() + dx * ratio
        fy = p1.y() + dy * ratio
        self.setPos(fx, fy)

        angle_deg = math.degrees(math.atan2(dy, dx))
        self.setRotation(angle_deg)

        anchor_local_x = px_len * (1.0 - ratio) if is_end_anchored else -px_len * ratio
        span_px = abs(anchor_local_x)
        side_sign = -1.0 if anchor_local_x < 0 else 1.0

        dim_y = 26.0 - float(tier_offset)
        overshoot = 5.0
        arrow_len = 7.0
        tail_stub = 10.0

        witness_top = min(6.0, dim_y - 6.0)
        witness_bottom = max(dim_y + overshoot, 6.0)
        self.fixture_witness.setLine(0.0, witness_top, 0.0, witness_bottom)
        self.anchor_witness.setLine(anchor_local_x, min(4.0, dim_y - 6.0), anchor_local_x, witness_bottom)

        text_rect = self.callout_text.boundingRect()
        text_w = text_rect.width()
        text_h = text_rect.height()

        use_external_arrows = span_px < (text_w + arrow_len * 2.5)

        if use_external_arrows:
            self.arrow_fixture.setPolygon(self._make_arrowhead(0.0, dim_y, dir_x=side_sign, length=arrow_len))
            self.arrow_anchor.setPolygon(self._make_arrowhead(anchor_local_x, dim_y, dir_x=-side_sign, length=arrow_len))

            shoulder_len = max(text_w + 8.0, arrow_len + 14.0)
            outer_fixture_x = -side_sign * shoulder_len
            outer_anchor_x = anchor_local_x + side_sign * (arrow_len + tail_stub)

            self.dim_line.setLine(outer_fixture_x, dim_y, outer_anchor_x, dim_y)
            text_center_x = outer_fixture_x + (side_sign * shoulder_len * 0.5)
        else:
            self.arrow_fixture.setPolygon(self._make_arrowhead(0.0, dim_y, dir_x=-side_sign, length=arrow_len))
            self.arrow_anchor.setPolygon(self._make_arrowhead(anchor_local_x, dim_y, dir_x=side_sign, length=arrow_len))

            self.dim_line.setLine(0.0, dim_y, anchor_local_x, dim_y)
            text_center_x = anchor_local_x * 0.5

        self.callout_text.setTransformOriginPoint(text_rect.center())
        norm_angle = angle_deg % 360
        if 90 < norm_angle < 270:
            self.callout_text.setRotation(180.0)
            self.callout_text.setPos(text_center_x - text_w / 2.0, dim_y + 1.0)
        else:
            self.callout_text.setRotation(0.0)
            self.callout_text.setPos(text_center_x - text_w / 2.0, dim_y - text_h + 2.0)

    def get_dimension_scene_rect(self) -> QRectF:
        """Returns the scene-space bounding box of the dimension label and dimension line for overlap checks."""
        label_scene_rect = self.mapRectToScene(self.callout_text.boundingRect().adjusted(-4.0, -2.0, 4.0, 2.0))
        dim_line_rect = self.mapRectToScene(self.dim_line.boundingRect().adjusted(-2.0, -2.0, 2.0, 2.0))
        return label_scene_rect.united(dim_line_rect)

    def contextMenuEvent(self, event):
        menu = QMenu()
        f_id = self.fixture_data.get("fixture_id", "")
        ftype = self.fixture_data.get("fixture_type", "FIXTURE")
        edit_act = menu.addAction(f"Edit {ftype} ({f_id})...")
        remove_act = menu.addAction(f"Remove {ftype} ({f_id})")

        chosen = menu.exec_(event.screenPos())
        parent_bundle = self.parentItem()
        if parent_bundle:
            if chosen == edit_act and hasattr(parent_bundle, "_edit_fixture"):
                parent_bundle._edit_fixture(f_id)
            elif chosen == remove_act and hasattr(parent_bundle, "_remove_fixture"):
                parent_bundle._remove_fixture(f_id)
        event.accept()


class ConnectorTableGraphicsItem(QGraphicsRectItem):
    """Visual table attached to a connector or splice junction node displaying pin/wire mappings and sides."""

    def __init__(self, node_id: str, node_data: dict, canvas_ref=None, project_model=None):
        super().__init__()
        self.node_id = node_id
        self.node_data = node_data
        self.project_model = project_model
        self.canvas_ref = canvas_ref
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setFlag(QGraphicsItem.ItemIsMovable)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)

        self.refresh_layout()

    def refresh_layout(self):
        for child in self.childItems():
            if child.scene():
                child.scene().removeItem(child)

        config = self.node_data.get("table_config", {})
        ref_des = self.node_data.get("ref_designator", "X")
        node_id = self.node_data.get("node_id")
        is_junction = self.node_data.get("is_junction", False)

        columns = config.get("columns", [])
        if not columns:
            if is_junction:
                columns = [
                    {"id": "cavity_id", "label": "Port", "width": 50},
                    {"id": "side", "label": "Side", "width": 70},
                    {"id": "signal", "label": "Signal", "width": 70},
                    {"id": "wire_id", "label": "Wire", "width": 60},
                    {"id": "color", "label": "Color", "width": 45},
                ]
            else:
                columns = [
                    {"id": "cavity", "label": "Cav", "width": 35},
                    {"id": "pin", "label": "Pin", "width": 35},
                    {"id": "signal", "label": "Signal", "width": 70},
                    {"id": "wire_id", "label": "Wire", "width": 60},
                    {"id": "color", "label": "Color", "width": 45},
                ]

        row_data_list = []
        if is_junction:
            node_pos = self.node_data.get("position_2d", {"x": 0, "y": 0})
            jx = node_pos.get("x", 0)

            if self.project_model:
                node_map = {n["node_id"]: n for n in self.project_model.data.get("nodes", [])}

                for w in self.project_model.data.get("wires", []):
                    endpoints = w.get("endpoints", [])
                    is_endpoint = False
                    junction_cavity = "X"

                    for ep in endpoints:
                        if ep.get("node_id") == node_id:
                            is_endpoint = True
                            junction_cavity = ep.get("cavity_id", "X")
                            break

                    if is_endpoint:
                        assigned_side = "Unknown"
                        for ep in endpoints:
                            other_node_id = ep.get("node_id")
                            if other_node_id and other_node_id != node_id and other_node_id in node_map:
                                o_pos = node_map[other_node_id].get("position_2d", {"x": 0, "y": 0})
                                assigned_side = "Left" if o_pos.get("x", 0) < jx else "Right"
                                break

                        row_data_list.append({
                            "cavity_id": junction_cavity,
                            "side": assigned_side,
                            "signal": w.get("signal_name", ""),
                            "wire_id": w.get("wire_id", ""),
                            "color": w.get("color", ""),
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
                    "color": " / ".join([w.get("color", "") for w in connected_wires if w.get("color")]),
                })

        header_text = QGraphicsTextItem(ref_des, self)
        header_text.setDefaultTextColor(QColor(180, 100, 0) if is_junction else QColor(41, 128, 185))
        header_text.setFont(QFont("Segoe UI", 9, QFont.Bold))
        header_text.setPos(-5, -20)

        total_width = sum(col.get("width", 50) for col in columns)
        row_height = 18
        header_height = 22
        total_height = header_height + (len(row_data_list) * row_height)

        self.setRect(0, 0, total_width, total_height)

        current_x = 0
        for col in columns:
            col_width = col.get("width", 50)
            col_label = col.get("label", "")
            lbl = QGraphicsTextItem(col_label, self)
            lbl.setFont(QFont("Segoe UI", 8, QFont.Bold))
            lbl.setDefaultTextColor(QColor(52, 73, 94))
            lbl.setPos(current_x + 2, header_height - 18)
            current_x += col_width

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
        self.default_pen.setCosmetic(True)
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
            self.setBrush(QBrush(Qt.NoBrush))
        else:
            box_path = QPainterPath()
            box_path.addRect(-width / 2.0, -height / 2.0, width, height)
            self.setPath(box_path)
            self.setBrush(self.default_brush)

        self.setPen(self.default_pen)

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

        menu.addSeparator()
        orient_menu = menu.addMenu("Installation Orientation")
        current_orient = str(node.get("orientation", "front")).lower()
        orient_actions = {}
        for orient in model.VALID_ORIENTATIONS:
            act = orient_menu.addAction(orient.capitalize())
            act.setCheckable(True)
            act.setChecked(current_orient == orient)
            orient_actions[act] = orient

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

        elif chosen in orient_actions:
            new_orient = orient_actions[chosen]
            model.set_node_orientation(self.node_id, new_orient)
            desc = f"Set {node.get('ref_designator', self.node_id)} Orientation to {new_orient}"

        new_data = deepcopy(model.data)
        main_win = getattr(self.canvas_ref, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            cmd = MergeCommand(model, old_data, new_data, self.canvas_ref.re_load_topology, description=desc)
            main_win.undo_stack.push(cmd)

        self.canvas_ref.re_load_topology()
        event.accept()

    def shape(self) -> QPainterPath:
        if self.has_dxf:
            hit_path = QPainterPath()
            hit_path.addRect(self.path().boundingRect().adjusted(-4, -4, 4, 4))
            return hit_path
        return super().shape()

    def get_bundle_anchor_pos(self) -> QPointF:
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
        super().__init__(-diameter / 2, -diameter / 2, diameter, diameter)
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

    def contextMenuEvent(self, event):
        if not self.canvas_ref or not self.canvas_ref.current_project:
            return

        model = self.canvas_ref.current_project
        node = model.get_node(self.node_id)
        if not node:
            return

        menu = QMenu()
        orient_menu = menu.addMenu("Installation Orientation")
        current_orient = str(node.get("orientation", "front")).lower()
        orient_actions = {}
        for orient in model.VALID_ORIENTATIONS:
            act = orient_menu.addAction(orient.capitalize())
            act.setCheckable(True)
            act.setChecked(current_orient == orient)
            orient_actions[act] = orient

        chosen = menu.exec_(event.screenPos())
        if not chosen or chosen not in orient_actions:
            return

        old_data = deepcopy(model.data)
        new_orient = orient_actions[chosen]
        model.set_node_orientation(self.node_id, new_orient)

        new_data = deepcopy(model.data)
        main_win = getattr(self.canvas_ref, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            desc = f"Set {node.get('ref_designator', self.node_id)} Orientation to {new_orient}"
            cmd = MergeCommand(model, old_data, new_data, self.canvas_ref.re_load_topology, description=desc)
            main_win.undo_stack.push(cmd)

        self.canvas_ref.re_load_topology()
        event.accept()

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

        try:
            self._execute_merge()
        except RuntimeError:
            return

        try:
            if self.scene():
                self.setPen(self.default_pen)
                self.target_node_id = None
                self.target_bundle_id = None
        except RuntimeError:
            pass

    def _check_merge_targets(self):
        if not self.canvas_ref or not hasattr(self.canvas_ref, "current_project"):
            return

        model = self.canvas_ref.current_project
        data = getattr(model, "data", {})
        pos = self.pos()
        px, py = pos.x(), pos.y()

        threshold = 50
        self.target_node_id = None
        self.target_bundle_id = None
        self.proj_point = None

        node_map = {n["node_id"]: n for n in data.get("nodes", [])}

        for n_id, node in node_map.items():
            if n_id == self.node_id:
                continue
            n_pos = node.get("position_2d", {"x": 0, "y": 0})
            dist = math.sqrt((px - n_pos["x"]) ** 2 + (py - n_pos["y"]) ** 2)
            if dist < threshold:
                self.target_node_id = n_id
                break

        if not self.target_node_id:
            for b in data.get("bundles", []):
                if b.get("start_node_id") == self.node_id or b.get("end_node_id") == self.node_id:
                    continue

                u_n = node_map.get(b.get("start_node_id"))
                v_n = node_map.get(b.get("end_node_id"))
                if not u_n or not v_n:
                    continue

                ux, uy = u_n["position_2d"]["x"], u_n["position_2d"]["y"]
                vx, vy = v_n["position_2d"]["x"], v_n["position_2d"]["y"]

                dx, dy = vx - ux, vy - uy
                len_sq = dx * dx + dy * dy
                if len_sq == 0:
                    continue

                t = max(0.0, min(1.0, ((px - ux) * dx + (py - uy) * dy) / len_sq))
                cx, cy = ux + t * dx, uy + t * dy
                dist = math.sqrt((px - cx) ** 2 + (py - cy) ** 2)

                if dist < threshold:
                    self.target_bundle_id = b.get("bundle_id")
                    self.proj_point = (cx, cy)
                    break

        if self.target_node_id or self.target_bundle_id:
            self.setPen(self.highlight_pen)
        else:
            self.setPen(self.default_pen)

    def _execute_merge(self):
        if not self.canvas_ref or not hasattr(self.canvas_ref, "current_project"):
            return

        model = self.canvas_ref.current_project
        old_data = deepcopy(model.data)
        if self.target_node_id:
            model.merge_nodes(self.node_id, self.target_node_id)
            desc = f"Merge Junction {self.node_id} into {self.target_node_id}"
        elif self.target_bundle_id and self.proj_point:
            model.merge_node_into_bundle(self.node_id, self.target_bundle_id, self.proj_point[0], self.proj_point[1])
            desc = f"Snap Junction {self.node_id} into Bundle {self.target_bundle_id}"
        else:
            return
        new_data = deepcopy(model.data)
        undo_stack = self.canvas_ref.main_window.undo_stack
        command = MergeCommand(model, old_data, new_data, self.canvas_ref.re_load_topology, description=desc)
        undo_stack.push(command)
        if hasattr(self.canvas_ref, "refresh_canvas"):
            self.canvas_ref.refresh_canvas()
        elif hasattr(self.canvas_ref, "update"):
            self.canvas_ref.update()


class BranchLabelItem(QGraphicsTextItem):
    """Length label of a bundle. A child of its BundleGraphicsItem, kept by reference so it can be
    inspected, restyled and made to react (hover) without hunting through the scene."""

    DEFAULT_COLOR = QColor(44, 62, 80)
    MISMATCH_COLOR = QColor(220, 30, 30)
    HOVER_FILL = QColor(255, 214, 0, 90)

    def __init__(self, text: str, bundle_item):
        super().__init__(text, bundle_item)
        self.bundle_item = bundle_item
        self._hovered = False
        self._mismatch = False
        self._declared = None
        self._drawn = None
        self.setFont(QFont("Segoe UI", 8, QFont.Bold))
        self.setDefaultTextColor(self.DEFAULT_COLOR)
        self.setAcceptHoverEvents(True)

    @property
    def bundle_id(self) -> str:
        return self.bundle_item.bundle_id

    @property
    def canvas(self):
        return self.bundle_item.canvas_ref

    @property
    def is_hovered(self) -> bool:
        return self._hovered

    @property
    def is_mismatch(self) -> bool:
        return self._mismatch

    def set_mismatch(self, mismatch: bool):
        mismatch = bool(mismatch)
        if mismatch != self._mismatch:
            self._mismatch = mismatch
            self.setDefaultTextColor(self.MISMATCH_COLOR if mismatch else self.DEFAULT_COLOR)

    def set_length_info(self, declared: float, drawn: float, tolerance: float):
        """Records declared vs drawn length, colors the label red when they differ, updates the tooltip."""
        self._declared, self._drawn = declared, drawn
        self.set_mismatch(declared > 0.0 and abs(drawn - declared) > tolerance)
        if declared > 0.0:
            self.setToolTip(
                f"{self.bundle_id}\nDeclared: {declared:.1f}\nDrawn: {drawn:.1f}\nDifference: {drawn - declared:+.1f}"
            )
        else:
            self.setToolTip(f"{self.bundle_id}\nDrawn: {drawn:.1f}\nNo declared length")

    def debug_info(self) -> str:
        sp = self.scenePos()
        return (
            f"[BranchLabel] bundle={self.bundle_id} text={self.toPlainText()!r} "
            f"scenePos=({sp.x():.1f}, {sp.y():.1f}) declared={self._declared} drawn={self._drawn} "
            f"mismatch={self._mismatch} hovered={self._hovered} visible={self.isVisible()}"
        )

    # ---- hover feedback -------------------------------------------------
    def _set_hovered(self, hovered: bool):
        if hovered == self._hovered:
            return
        self._hovered = hovered
        self.bundle_item.set_hovered(hovered)   # keep the bundle highlighted while its label is hovered
        self.update()
        canvas = self.canvas
        hook = getattr(canvas, "on_branch_label_hovered", None)
        if hook:
            hook(self, hovered)
        if getattr(canvas, "_debug_labels", False):
            print(self.debug_info())
        

    def hoverEnterEvent(self, event):
        self._set_hovered(True)
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._set_hovered(False)
        super().hoverLeaveEvent(event)

    def paint(self, painter, option, widget=None):
        if self._hovered:
            painter.save()
            painter.setPen(Qt.NoPen)
            painter.setBrush(self.HOVER_FILL)
            painter.drawRoundedRect(self.boundingRect(), 3.0, 3.0)
            painter.restore()
        super().paint(painter, option, widget)


class BundleGraphicsItem(QGraphicsLineItem):
    """Custom interactive bundle with branch length + tolerance label, inline editing, and covering rendering."""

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

        self.base_pen = QPen(QColor(127, 140, 141), 8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        self.setPen(self.base_pen)

        # Branch length + project tolerance label
        length = float(self.bundle_data.get("length_mm", 0.0))
        label_str = (
            self.canvas_ref._format_length_with_tolerance(length)
            if self.canvas_ref and hasattr(self.canvas_ref, "_format_length_with_tolerance")
            else f"{length:.1f} mm"
        )
        self.label_item = BranchLabelItem(label_str, self)

        self._rebuild_fixtures()
        self.update_endpoints(start_pos, end_pos)
        self.setAcceptedMouseButtons(Qt.LeftButton | Qt.RightButton)
    def boundingRect(self) -> QRectF:
        rect = super().boundingRect().adjusted(-14.0, -24.0, 14.0, 24.0)
        if hasattr(self, "label_item") and self.label_item:
            rect = rect.united(self.label_item.mapRectToParent(self.label_item.boundingRect()).adjusted(-4.0, -4.0, 4.0, 4.0))
        return rect
    def _close_editor(self):
        if getattr(self, "editor", None) is not None:
            try:
                self.editor.hide()
                if getattr(self.editor, "deleteLater", None) is not None:
                    self.editor.deleteLater()
            except RuntimeError:
                pass
            self.editor = None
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
        for f_item in self.fixture_items:
            if f_item.scene():
                f_item.scene().removeItem(f_item)
        self.fixture_items.clear()

        for fx in self.bundle_data.get("fixtures", []):
            f_item = FixtureGraphicsItem(fx, self.bundle_data, self)
            self.fixture_items.append(f_item)

    def _get_covering_pen(self, cov: dict) -> QPen:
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

        edit_fixture_actions = {}
        remove_fixture_actions = {}
        fixtures = self.bundle_data.get("fixtures", [])
        if fixtures:
            unit_lbl = self.canvas_ref._get_length_unit() if self.canvas_ref else "mm"
            edit_menu = menu.addMenu("Edit Fixture")
            remove_menu = menu.addMenu("Remove Fixture")
            for fx in fixtures:
                f_id = fx.get("fixture_id", "")
                ftype = fx.get("fixture_type", "CLIP")
                part = fx.get("part_number", "")
                off = fx.get("offset_mm", 0.0)
                item_label = f"{ftype}: {part} @ {off:.1f} {unit_lbl} ({f_id})"

                e_act = edit_menu.addAction(item_label)
                edit_fixture_actions[e_act] = f_id

                r_act = remove_menu.addAction(item_label)
                remove_fixture_actions[r_act] = f_id

        # Canvases may append their own actions (e.g. the formboard's length matching).
        extra_actions = {}
        extend_menu = getattr(self.canvas_ref, "extend_bundle_menu", None)
        if extend_menu:
            menu.addSeparator()
            extra_actions = extend_menu(menu, self) or {}

        action = menu.exec_(event.screenPos())

        if action in extra_actions:
            extra_actions[action]()
        elif action == break_action:
            self._break_bundle(event.scenePos())
        elif action == edit_len_action:
            self._edit_length()
        elif action == props_action:
            self._show_properties()
        elif action == highlight_action:
            self._highlight_connections()
        elif action == add_fixture_action:
            self._add_fixture(event.scenePos())
        elif action in edit_fixture_actions:
            self._edit_fixture(edit_fixture_actions[action])
        elif action in remove_fixture_actions:
            self._remove_fixture(remove_fixture_actions[action])

    def _add_fixture(self, scene_pos: QPointF):
        if not self.canvas_ref or not getattr(self.canvas_ref, "current_project", None):
            return

        model = self.canvas_ref.current_project
        line = self.line()
        p1, p2 = line.p1(), line.p2()
        dx, dy = p2.x() - p1.x(), p2.y() - p1.y()
        len_sq = dx * dx + dy * dy

        t = 0.5
        if len_sq > 1e-5:
            t = ((scene_pos.x() - p1.x()) * dx + (scene_pos.y() - p1.y()) * dy) / len_sq
            t = max(0.0, min(1.0, t))

        total_mm = float(self.bundle_data.get("length_mm", 0.0))
        start_id = self.bundle_data.get("start_node_id", "")
        end_id = self.bundle_data.get("end_node_id", "")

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
        unit_lbl = self.canvas_ref._get_length_unit()

        dlg = FixtureDialog(
            self.bundle_data,
            node_ref_map,
            default_anchor,
            default_offset,
            unit_label=unit_lbl,
            parent=self.canvas_ref,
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

    def _edit_fixture(self, fixture_id: str):
        """Opens FixtureDialog for an existing fixture and commits changes via model.update_bundle_fixture()."""
        if not self.canvas_ref or not getattr(self.canvas_ref, "current_project", None):
            return

        model = self.canvas_ref.current_project
        fixture = next(
            (f for f in self.bundle_data.get("fixtures", []) if f.get("fixture_id") == fixture_id),
            None,
        )
        if not fixture:
            return

        node_ref_map = {
            n["node_id"]: n.get("ref_designator", n["node_id"])
            for n in model.data.get("nodes", [])
        }
        unit_lbl = self.canvas_ref._get_length_unit()

        dlg = FixtureDialog(
            self.bundle_data,
            node_ref_map,
            fixture.get("anchor_node_id", self.bundle_data.get("start_node_id", "")),
            float(fixture.get("offset_mm", 0.0)),
            unit_label=unit_lbl,
            existing_fixture=fixture,
            parent=self.canvas_ref,
        )
        if dlg.exec_() != QDialog.Accepted:
            return

        vals = dlg.get_values()
        old_data = deepcopy(model.data)

        try:
            model.update_bundle_fixture(
                bundle_id=self.bundle_id,
                fixture_id=fixture_id,
                offset_mm=vals["offset_mm"],
                anchor_node_id=vals["anchor_node_id"],
                tol_plus_mm=vals["tol_plus_mm"],
                tol_minus_mm=vals["tol_minus_mm"],
                orientation=vals["orientation"],
                is_reference=vals["is_reference"],
            )
        except ValueError as err:
            QMessageBox.warning(self.canvas_ref, "Invalid Fixture", str(err))
            return

        self._push_undo_and_refresh(model, old_data, f"Edit Fixture {fixture_id} on {self.bundle_id}")

    def _remove_fixture(self, fixture_id: str):
        if not self.canvas_ref or not getattr(self.canvas_ref, "current_project", None):
            return

        model = self.canvas_ref.current_project
        old_data = deepcopy(model.data)

        if model.remove_bundle_fixture(self.bundle_id, fixture_id):
            self._push_undo_and_refresh(model, old_data, f"Remove Fixture {fixture_id} from {self.bundle_id}")

    def _push_undo_and_refresh(self, model: HarnessProjectModel, old_data: dict, description: str):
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
        unit_lbl = self.canvas_ref._get_length_unit() if self.canvas_ref else "mm"
        new_len, ok = QInputDialog.getDouble(
            None,
            "Edit Bundle Length",
            f"Length for {self.bundle_id} ({unit_lbl}):",
            value=current_len,
            min=0.0,
            max=10000.0,
            decimals=1,
        )
        if ok:
            self.canvas_ref.bundleLengthEdited.emit(self.bundle_id, new_len)

    def _show_properties(self):
        self.canvas_ref.bundlePropertiesRequested.emit(self.bundle_data)

    def _highlight_connections(self):
        if not self.canvas_ref or not hasattr(self.canvas_ref, "current_project"):
            return

        model = self.canvas_ref.current_project
        wires = model.data.get("wires", [])

        for w in wires:
            routed = w.get("routed_bundle_ids", [])
            w["is_highlighted"] = self.bundle_id in routed

        self.canvas_ref.load_topology(model)

    def update_covering_style(self):
        self.update()

    def paint(self, painter, option, widget=None):
        """Draws selection/hover glow, base uncoated bundle, and resolved covering spans across all covering modes."""
        option.state &= ~QStyle.State_Selected
        line = self.line()
        p1, p2 = line.p1(), line.p2()
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        self.angle_deg = math.degrees(math.atan2(dy, dx))

        # 1. Selection or hover glow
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

        # 3. Partial covering segments resolved for RATIO, MARGINS, START_LENGTH, and END_LENGTH modes
        model = getattr(self.canvas_ref, "current_project", None)
        for cov in self.bundle_data.get("coverings", []):
            if model and hasattr(model, "resolve_covering_span"):
                span = model.resolve_covering_span(self.bundle_data, cov)
                s = max(0.0, min(1.0, float(span.get("start_ratio", 0.0))))
                e = max(0.0, min(1.0, float(span.get("end_ratio", 1.0))))
            else:
                s = max(0.0, min(1.0, float(cov.get("start_ratio", 0.0))))
                e = max(0.0, min(1.0, float(cov.get("end_ratio", 1.0))))

            if e <= s:
                continue

            seg_start = QPointF(p1.x() + dx * s, p1.y() + dy * s)
            seg_end = QPointF(p1.x() + dx * e, p1.y() + dy * e)

            painter.setPen(self._get_covering_pen(cov))
            painter.drawLine(seg_start, seg_end)

    def mouseDoubleClickEvent(self, event):
        if self.canvas_ref and hasattr(self.canvas_ref, "mapFromScene"):
            view_pos = self.canvas_ref.mapFromScene(event.scenePos())
            self._open_inline_editor(self.canvas_ref, view_pos)
        super().mouseDoubleClickEvent(event)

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

    def update_endpoints(self, p1: QPointF, p2: QPointF, debug_labels: bool = False):
        self.prepareGeometryChange()
        self.setLine(p1.x(), p1.y(), p2.x(), p2.y())

        mid_x = (p1.x() + p2.x()) / 2.0
        mid_y = (p1.y() + p2.y()) / 2.0

        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        px_len = math.hypot(dx, dy)

        # Safely handle very short or coincident bundle endpoints
        if px_len > 1e-3:
            self.angle_deg = math.degrees(math.atan2(dy, dx))
            label_angle = self.angle_deg
            if label_angle > 90.0:
                label_angle -= 180.0
            elif label_angle < -90.0:
                label_angle += 180.0

            self.label_item.setRotation(label_angle)

            nx = -dy / px_len
            ny = dx / px_len
            offset_dist = 14.0

            rect = self.label_item.boundingRect()
            self.label_item.setTransformOriginPoint(rect.center())
            self.label_item.setPos(
                mid_x + nx * offset_dist - rect.width() / 2.0,
                mid_y + ny * offset_dist - rect.height() / 2.0,
            )
        else:
            self.angle_deg = 0.0
            self.label_item.setRotation(0.0)
            rect = self.label_item.boundingRect()
            self.label_item.setTransformOriginPoint(rect.center())
            self.label_item.setPos(mid_x - rect.width() / 2.0, mid_y - 14.0 - rect.height() / 2.0)

        debug_enabled = debug_labels or bool(getattr(self.canvas_ref, "_debug_labels", False))
        if debug_enabled:
            print(
                f"[BundleLabelDebug] id={self.bundle_id} text={self.label_item.toPlainText()!r} "
                f"p1=({p1.x():.1f}, {p1.y():.1f}) p2=({p2.x():.1f}, {p2.y():.1f}) "
                f"px_len={px_len:.2f} pos=({self.label_item.pos().x():.1f}, {self.label_item.pos().y():.1f}) "
                f"scenePos=({self.label_item.scenePos().x():.1f}, {self.label_item.scenePos().y():.1f})"
            )

        placed_rects = []
        tier_step = 20.0
        max_tiers = 8

        for f_item in self.fixture_items:
            tier_offset = 0.0
            f_item.update_transform(p1, p2, tier_offset=tier_offset)
            candidate_rect = f_item.get_dimension_scene_rect()

            for _ in range(max_tiers):
                if not any(candidate_rect.intersects(prev) for prev in placed_rects):
                    break
                tier_offset += tier_step
                f_item.update_transform(p1, p2, tier_offset=tier_offset)
                candidate_rect = f_item.get_dimension_scene_rect()

            placed_rects.append(candidate_rect)

        self.update()

    
class WireGraphicsItem(QGraphicsItemGroup):
    """Custom interactive graphics item representing an electrical wire trace with base and stripe colors."""

    def __init__(self, wire_id, color_code, stripe_code, canvas_ref):
        super().__init__()
        self.wire_id = wire_id
        self.canvas_ref = canvas_ref

        self.setFlag(QGraphicsItem.ItemIsSelectable)

        color_map = {c["code"]: c["hex_value"] for c in DatabaseManager.get_colors()}

        base_hex = color_map.get(str(color_code).upper(), "#7F8C8D")
        stripe_hex = color_map.get(str(stripe_code).upper(), "") if stripe_code else ""

        self.base_line = QGraphicsLineItem()
        self.base_line.setPen(QPen(QColor(base_hex), 3, Qt.SolidLine))
        self.addToGroup(self.base_line)

        if stripe_hex:
            self.stripe_line = QGraphicsLineItem()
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