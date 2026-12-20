from PyQt5.QtWidgets import (
    QGraphicsView, QGraphicsScene,  
    QGraphicsLineItem, QGraphicsEllipseItem,   QLineEdit,
    QMenu, QInputDialog, QMessageBox, QDialog,  QGraphicsPathItem, 
     QFileDialog
)
from PyQt5.QtCore import Qt, QPointF, pyqtSignal, QPoint, QRectF
from PyQt5.QtGui import QPen, QBrush, QColor,  QWheelEvent, QPainter, QPixmap,  QPolygonF, QPainterPath, QImage
from core.harness_model import HarnessProjectModel
import math
import pymupdf  # PyMuPDF
import os
from copy import deepcopy
from database import DatabaseManager
from commands.harness_commands import MergeCommand
import uuid
from typing import Optional
from ui.canvas_dialogs import ReferencePdfDialog
from ui.canvas_elements import ReferencePdfUnderlayItem,ConnectorTableGraphicsItem,NodeGraphicsItem,JunctionGraphicsItem,BundleGraphicsItem,WireGraphicsItem



class HarnessCADCanvas(QGraphicsView):
    """Interactive 2D vector graphics workspace for harness schematic and formboard layout."""

    bundleBreakRequested = pyqtSignal(str, float, float)
    bundleLengthEdited = pyqtSignal(str, float)
    bundlePropertiesRequested = pyqtSignal(dict)
    wireHighlightRequested = pyqtSignal(str)
    nodesMoved = pyqtSignal(dict)
    nodeDeletionRequested = pyqtSignal(str)
    tableMoved = pyqtSignal(str, dict)
    gridToggled = pyqtSignal(bool)
    angleSnapToggled = pyqtSignal(bool)
    polylineDrawModeToggled = pyqtSignal(bool)
    orthoSnapToggled = pyqtSignal(bool)
    branchChainCompleted = pyqtSignal(list)
    addConnectorRequested = pyqtSignal(float, float)
    cursorMoved = pyqtSignal(float, float)
    zoomChanged = pyqtSignal(float)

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
        self.snap_angles = True
        self.angle_snap_step = 15.0
        self.angle_snap_tolerance = 3.5
        self.main_window = parent
        self._pan_start_pos = QPoint()

        self.current_project = None
        self.node_items = {}
        self.bundle_items = {}
        self.wire_items = {}
        self.table_items = {}
        self.active_dragging_nodes = {}
        self.setMouseTracking(True)

        self.polyline_draw_mode = False
        self.ortho_snap = False
        self._poly_points = []
        self._poly_segments = []
        self._poly_preview_path = None
        self._poly_rubber_line = None
        self._poly_snap_marker = None
        self._poly_length_editor = None
        self._pending_vertex = None
        self.branchChainCompleted.connect(self._on_branch_chain_completed)
        self.underlay_item = None
        self._cached_pdf_key = None
        self._cached_pdf_pixmap = None
        self._cached_pdf_pages = 1
        self._calibrating_pdf = False
        self._calib_points = []
        self._calib_preview_line = None
        self._dragging_table_snapshot = None

    def _get_length_unit(self) -> str:
        """Returns the active linear unit suffix ('in' for INCH_AWG, else 'mm') from project units."""
        if not self.current_project:
            return "mm"
        units = str(self.current_project.data.get("units", "MM_AWG")).upper()
        return "in" if units.startswith("INCH") else "mm"

    def _format_length_with_tolerance(self, length_val: float) -> str:
        """Formats bundle length with unit suffix and project tolerance rule (e.g., '250.0 ±5 mm')."""
        unit = self._get_length_unit()
        if not self.current_project or not hasattr(self.current_project, "get_tolerance_for_length"):
            return f"{length_val:.1f} {unit}"

        rule = self.current_project.get_tolerance_for_length(length_val)
        if not rule:
            return f"{length_val:.1f} {unit}"

        upper = float(rule.get("upper", 0.0))
        lower = float(rule.get("lower", 0.0))
        if upper == 0.0 and lower == 0.0:
            return f"{length_val:.1f} {unit}"
        if abs(upper - lower) < 1e-6:
            return f"{length_val:.1f} ±{upper:g} {unit}"
        return f"{length_val:.1f} +{upper:g}/-{lower:g} {unit}"

    def _get_item_anchor_pos(self, node_id: str) -> Optional[QPointF]:
        item = self.node_items.get(node_id)
        if not item:
            return None
        if hasattr(item, "get_bundle_anchor_pos"):
            return item.get_bundle_anchor_pos()
        return item.sceneBoundingRect().center()

    def re_load_topology(self):
        if self.current_project:
            self.load_topology(self.current_project)
        else:
            self._cleanup_transient_ui()
            self.scene.clear()
            self.force_full_refresh()

    def load_topology(self, current_project: HarnessProjectModel):
        self._cleanup_transient_ui()
        self.current_project = current_project
        self.scene.clear()
        self.node_items.clear()
        self.bundle_items.clear()
        self.wire_items.clear()
        self.table_items.clear()
        self.underlay_item = None
        self._render_reference_pdf()
        data = current_project.data
        node_map = {n["node_id"]: n for n in data.get("nodes", [])}

        # 1. Create Node, Junction & Attached Table Items
        for node in data.get("nodes", []):
            pos = node.get("position_2d", {"x": 0, "y": 0})
            x, y = pos["x"], pos["y"]
            orientation = str(node.get("orientation", "front")).lower().strip()
            orient_tag = f" [{orientation.upper()}]" if orientation and orientation != "front" else ""
            label_str = f"{node.get('ref_designator')}{orient_tag}\n{node.get('part_number')}"

            n_id = node["node_id"]
            is_junction = node.get("is_junction", False)
            node_angle = 0.0
            if not is_junction:
                connected_bundles = [
                    b for b in data.get("bundles", [])
                    if b.get("start_node_id") == n_id or b.get("end_node_id") == n_id
                ]
                if connected_bundles:
                    b = connected_bundles[0]
                    s_id = b.get("start_node_id")
                    e_id = b.get("end_node_id")

                    if s_id in node_map and e_id in node_map:
                        sp = node_map[s_id].get("position_2d", {"x": 0, "y": 0})
                        ep = node_map[e_id].get("position_2d", {"x": 0, "y": 0})

                        dx = ep["x"] - sp["x"]
                        dy = ep["y"] - sp["y"]
                        node_angle = math.degrees(math.atan2(dy, dx))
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
                    dxf_path=node.get("dxf_path", None),
                    dxf_scale=float(node.get("dxf_scale", 1.0)),
                )
                saved_rot = float(node.get("rotation", node_angle))
                node_item.set_branch_rotation(saved_rot)
                self.scene.addItem(node_item)

            table_config = node.get("table_config", {})
            show_table = table_config.get("visible", True)

            if is_junction and current_project:
                wire_count = sum(
                    1 for w in data.get("wires", [])
                    for ep in w.get("endpoints", [])
                    if ep.get("node_id") == n_id
                )
                if wire_count == 0:
                    show_table = False

            if show_table:
                table_item = ConnectorTableGraphicsItem(n_id, node, canvas_ref=self, project_model=current_project)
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

                b_item = BundleGraphicsItem(b_id, sp, ep, bundle, self)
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
        self.force_full_refresh()

    def keyPressEvent(self, event):
        if self.polyline_draw_mode and self._poly_length_editor is None:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._finish_polyline_chain()
                event.accept()
                return
            elif event.key() == Qt.Key_Escape:
                if self._poly_points:
                    self._reset_polyline_state()
                else:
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
            self._update_connector_rotations()

            for bundle in self.current_project.data.get("bundles", []):
                b_id = bundle["bundle_id"]
                b_item = self.bundle_items.get(b_id)
                if b_item:
                    p1 = self._get_item_anchor_pos(bundle["start_node_id"])
                    p2 = self._get_item_anchor_pos(bundle["end_node_id"])
                    if p1 is not None and p2 is not None:
                        b_item.update_endpoints(p1, p2)

            for node in self.current_project.data.get("nodes", []):
                n_id = node["node_id"]
                node_item = self.node_items.get(n_id)
                table_item = self.table_items.get(n_id)
                if node_item and table_item and not table_item.isSelected():
                    node_center = node_item.pos()
                    offset = node.get("table_config", {}).get("offset_2d", {"x": 50, "y": -40})
                    table_item.setPos(node_center.x() + offset["x"], node_center.y() + offset["y"])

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

            self.viewport().update()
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

        if event.button() == Qt.MiddleButton:
            self._panning = True
            self._pan_start_pos = event.pos()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return

        item = self.itemAt(event.pos())
        if event.button() == Qt.RightButton and item is None:
            event.accept()
            return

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

        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MiddleButton and self._panning:
            self._panning = False
            self.unsetCursor()
            event.accept()
            return

        super().mouseReleaseEvent(event)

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

    def mouseMoveEvent(self, event):
        if getattr(self, "_calibrating_pdf", False) and len(self._calib_points) == 1 and self._calib_preview_line:
            p1 = self._calib_points[0]
            p2 = self.mapToScene(event.pos())
            self._calib_preview_line.setLine(p1.x(), p1.y(), p2.x(), p2.y())
            event.accept()
            return

        if self.polyline_draw_mode:
            if self._poly_length_editor is None:
                scene_pos = self.mapToScene(event.pos())
                anchor = self._poly_points[-1]["pos"] if self._poly_points else None
                target = self._resolve_polyline_target(scene_pos, anchor)
                self._update_polyline_visuals(target)

                hovered_node_id = target["target_id"] if target.get("target_type") == "node" else None
                for n_id, n_item in self.node_items.items():
                    if hasattr(n_item, "set_hovered"):
                        n_item.set_hovered(n_id == hovered_node_id)
                    elif hasattr(n_item, "hover_pen") and hasattr(n_item, "default_pen"):
                        is_hov = (n_id == hovered_node_id)
                        n_item.setPen(n_item.hover_pen if is_hov else n_item.default_pen)
                        n_item.setBrush(n_item.hover_brush if is_hov else n_item.default_brush)

                hovered_bundle_id = target["target_id"] if target.get("target_type") == "bundle" else None
                for b_id, b_item in self.bundle_items.items():
                    if hasattr(b_item, "set_hovered"):
                        b_item.set_hovered(b_id == hovered_bundle_id)
            event.accept()
            return

        if self._panning:
            delta = event.pos() - self._pan_start_pos
            self._pan_start_pos = event.pos()

            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())

            event.accept()
            return

        scene_pt = self.mapToScene(event.pos())
        self.cursorMoved.emit(round(scene_pt.x(), 1), round(scene_pt.y(), 1))
        super().mouseMoveEvent(event)

    def contextMenuEvent(self, event):
        if self.polyline_draw_mode:
            event.accept()
            return

        item = self.itemAt(event.pos())
        if item is not None:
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

        nodes = {n.get("node_id"): n for n in data.get("nodes", [])}
        bundles = {b.get("bundle_id") or b.get("branch_id") or b.get("id"): b for b in data.get("bundles", data.get("branches", []))}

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
            stripe_code = wire.get("stripe_color", "")
            base_hex = self._get_color_hex(color_code)
            stripe_hex = self._get_color_hex(stripe_code) if stripe_code else None

            base_color = QColor(base_hex)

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

                halo_pen = QPen(QColor(255, 255, 255), pen_width + 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                painter.setPen(halo_pen)
                painter.drawLine(pt1 + offset_vector, pt2 + offset_vector)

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
                if col.get("code") == code:
                    h = col.get("hex") or col.get("hex_value")
                    if h:
                        return h
        except Exception:
            pass

        mapping = {
            "BK": "#1a1a1a"
        }
        return mapping.get(code.upper(), "#7F7F7F")

    def drawForeground(self, painter: QPainter, rect):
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
        visible = bool(visible)
        if self.show_grid != visible:
            self.show_grid = visible
            self.viewport().update()
            self.gridToggled.emit(self.show_grid)

    def toggle_grid(self) -> bool:
        self.set_grid_visible(not self.show_grid)
        return self.show_grid

    def set_angle_snap_enabled(self, enabled: bool):
        enabled = bool(enabled)
        if self.snap_angles != enabled:
            self.snap_angles = enabled
            self.angleSnapToggled.emit(self.snap_angles)

    def toggle_angle_snap(self) -> bool:
        self.set_angle_snap_enabled(not self.snap_angles)
        return self.snap_angles

    def snap_connector_position(self, node_id: str, proposed_pos: QPointF) -> QPointF:
        if not self.snap_angles or not self.current_project:
            return proposed_pos

        bundles = self.current_project.data.get("bundles", [])
        connected = [
            b for b in bundles
            if b.get("start_node_id") == node_id or b.get("end_node_id") == node_id
        ]
        if not connected:
            return proposed_pos

        b = connected[0]
        other_id = b["end_node_id"] if b["start_node_id"] == node_id else b["start_node_id"]
        other_item = self.node_items.get(other_id)
        if not other_item:
            return proposed_pos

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

        if abs(raw_deg - snapped_deg) <= self.angle_snap_tolerance:
            snapped_rad = math.radians(snapped_deg)
            return QPointF(
                pivot.x() + dist * math.cos(snapped_rad),
                pivot.y() + dist * math.sin(snapped_rad)
            )

        return proposed_pos

    def set_polyline_draw_mode(self, enabled: bool):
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
        self.set_polyline_draw_mode(not self.polyline_draw_mode)
        return self.polyline_draw_mode

    def set_ortho_snap_enabled(self, enabled: bool):
        self.ortho_snap = bool(enabled)
        self.orthoSnapToggled.emit(self.ortho_snap)

    def _reset_polyline_state(self):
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
        node_snap_radius = 25.0
        bundle_snap_radius = 16.0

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

        return {
            "pos": constrained_pos,
            "target_type": "new_junction",
            "target_id": None,
            "snapped": False
        }

    def _update_polyline_visuals(self, cursor_target: Optional[dict] = None):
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

        path = QPainterPath()
        if self._poly_points:
            path.moveTo(self._poly_points[0]["pos"])
            for pt_info in self._poly_points[1:]:
                path.lineTo(pt_info["pos"])
        self._poly_preview_path.setPath(path)

        if self._poly_points and (cursor_target is not None or self._pending_vertex is not None):
            anchor = self._poly_points[-1]["pos"]
            end_pt = self._pending_vertex["pos"] if self._pending_vertex else cursor_target["pos"]
            self._poly_rubber_line.setLine(anchor.x(), anchor.y(), end_pt.x(), end_pt.y())
            self._poly_rubber_line.show()
        else:
            self._poly_rubber_line.hide()

        active_target = self._pending_vertex or cursor_target
        if active_target and active_target.get("snapped"):
            self._poly_snap_marker.setPos(active_target["pos"])
            self._poly_snap_marker.show()
        else:
            self._poly_snap_marker.hide()

    def _open_segment_length_pause(self, target_info: dict):
        if self._poly_length_editor is not None:
            self._poly_length_editor.deleteLater()
            self._poly_length_editor = None

        self._pending_vertex = target_info
        self._update_polyline_visuals()

        anchor = self._poly_points[-1]["pos"]
        end_pt = target_info["pos"]
        default_len = int(round(math.hypot(end_pt.x() - anchor.x(), end_pt.y() - anchor.y())))
        unit_lbl = self._get_length_unit()

        view_pos = self.mapFromScene(end_pt)
        editor = QLineEdit(self)
        editor.setPlaceholderText(f"{default_len} {unit_lbl}")
        editor.setGeometry(int(view_pos.x() + 12), int(view_pos.y() - 14), 95, 26)
        editor.setStyleSheet(
            "background: #ffffff; border: 2px solid #2980b9; border-radius: 4px; "
            "padding: 2px 6px; font-weight: bold; color: #2c3e50;"
        )
        editor.show()
        editor.setFocus()
        self._poly_length_editor = editor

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
        self._pending_vertex = None
        if self._poly_length_editor is not None:
            self._poly_length_editor.deleteLater()
            self._poly_length_editor = None
        self._update_polyline_visuals()

    def _finish_polyline_chain(self):
        segments = list(self._poly_segments)
        self._reset_polyline_state()
        if segments:
            self.branchChainCompleted.emit(segments)

    def _on_branch_chain_completed(self, segments: list):
        if not segments or not self.current_project:
            return

        model = self.current_project
        old_data = deepcopy(model.data)
        resolved_nodes_by_coord = {}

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
                j_ref = next_junction_ref()
                j_id = model.break_bundle(t_id, j_ref, coord_key[0], coord_key[1])
                if j_id:
                    resolved_nodes_by_coord[coord_key] = j_id
                    return j_id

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
        model.promote_leaf_junctions_to_connectors()
        new_data = deepcopy(model.data)
        main_win = getattr(self, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            desc = f"Draw Branch Chain ({created_count} segment{'s' if created_count != 1 else ''})"
            cmd = MergeCommand(model, old_data, new_data, self.re_load_topology, description=desc)
            main_win.undo_stack.push(cmd)

        self.re_load_topology()

    def _find_node_item_from_hit(self, item):
        curr = item
        while curr is not None:
            if hasattr(curr, "node_id") and curr.node_id in self.node_items:
                return self.node_items[curr.node_id]
            curr = curr.parentItem()
        return None

    def _render_reference_pdf(self):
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

        if self._cached_pdf_key != cache_key or self._cached_pdf_pixmap is None:
            try:
                doc = pymupdf.open(file_path)
                self._cached_pdf_pages = len(doc)
                safe_page = max(0, min(page_index, len(doc) - 1))
                page = doc.load_page(safe_page)
                zoom = 200.0 / 72.0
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
        if not self.current_project or not self.underlay_item:
            QMessageBox.information(self, "Reference PDF", "Load a visible Reference PDF first.")
            return

        if self.polyline_draw_mode:
            self.set_polyline_draw_mode(False)

        self._calibrating_pdf = True
        self._calib_points.clear()
        self.setCursor(Qt.CrossCursor)

    def _finish_pdf_calibration(self, p1: QPointF, p2: QPointF):
        self._calibrating_pdf = False
        self._calib_points.clear()
        self.unsetCursor()
        if self._calib_preview_line and self._calib_preview_line.scene():
            self.scene.removeItem(self._calib_preview_line)
        self._calib_preview_line = None

        measured_px = math.hypot(p2.x() - p1.x(), p2.y() - p1.y())
        if measured_px < 1.0:
            return

        unit_lbl = self._get_length_unit()
        known_dist, ok = QInputDialog.getDouble(
            self,
            "Calibrate Reference PDF Scale",
            f"Measured span: {measured_px:.1f} canvas units.\nEnter actual distance between these two points ({unit_lbl}):",
            value=100.0,
            min=0.1,
            max=100000.0,
            decimals=2
        )
        if not ok:
            return

        ref_cfg = self.current_project.data.get("reference_pdf", {})
        old_scale = float(ref_cfg.get("scale", 1.0))
        new_scale = round(old_scale * (known_dist / measured_px), 5)

        self.current_project.update_reference_pdf(scale=new_scale)
        self._render_reference_pdf()

    def on_table_moved(self, node_id: str, new_table_pos: QPointF):
        if not self.current_project or getattr(self, "_updating_geometries", False):
            return
        node_item = self.node_items.get(node_id)
        if not node_item:
            return
        node_center = node_item.pos()
        dx = new_table_pos.x() - node_center.x()
        dy = new_table_pos.y() - node_center.y()
        self.current_project.set_node_table_offset(node_id, dx, dy)
    def _cleanup_transient_ui(self):
        """Closes active inline editors and removes temporary overlay items before scene rebuild."""
        for b_item in self.bundle_items.values():
            if hasattr(b_item, "_close_editor"):
                b_item._close_editor()

        if getattr(self, "_calib_preview_line", None) is not None:
            if self._calib_preview_line.scene():
                self._calib_preview_line.scene().removeItem(self._calib_preview_line)
            self._calib_preview_line = None
        self._calib_points.clear()
        self._calibrating_pdf = False

        was_poly_mode = self.polyline_draw_mode
        self._reset_polyline_state()
        self.polyline_draw_mode = was_poly_mode
    
    def force_full_refresh(self):
        """Invalidates scene layers and forces a full viewport repaint."""
        self.scene.invalidate(self.scene.sceneRect(), QGraphicsScene.AllLayers)
        self.viewport().update()
        self.update()   