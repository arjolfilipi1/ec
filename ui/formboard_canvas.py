import math
from copy import deepcopy
from typing import Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import QPointF, Qt,QRectF, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainterPath, QPen,QBrush
from PyQt5.QtWidgets import (QApplication, QGraphicsItem, QGraphicsEllipseItem, QGraphicsPathItem,QMenu,QInputDialog,QGraphicsEllipseItem,
    QGraphicsItemGroup,QGraphicsLineItem,    QGraphicsSimpleTextItem,)

from commands.harness_commands import MergeCommand
from ui.cad_canvas import HarnessCADCanvas, NodeGraphicsItem, JunctionGraphicsItem, BundleGraphicsItem

Point = Tuple[float, float]

class _RotationOverlayItem(QGraphicsItemGroup):
    """Non-interactive pivot arc, reference rays, and live angle readout during junction rotation."""

    def __init__(self, pivot_x: float, pivot_y: float, radius: float = 56.0):
        super().__init__()
        self.pivot = QPointF(pivot_x, pivot_y)
        self.radius = max(36.0, float(radius))
        self.setZValue(500)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)

        ray_pen = QPen(QColor(41, 128, 185, 160), 1.4, Qt.DashLine)
        ray_pen.setCosmetic(True)
        arc_pen = QPen(QColor(21, 101, 192, 220), 2.2, Qt.SolidLine)
        arc_pen.setCosmetic(True)

        self.start_ray = QGraphicsLineItem()
        self.start_ray.setPen(ray_pen)
        self.cur_ray = QGraphicsLineItem()
        self.cur_ray.setPen(ray_pen)

        self.arc_item = QGraphicsPathItem()
        self.arc_item.setPen(arc_pen)
        self.arc_item.setBrush(QBrush(QColor(41, 128, 185, 35)))

        self.label = QGraphicsSimpleTextItem()
        self.label.setFont(QFont("Segoe UI", 9, QFont.Bold))
        self.label.setBrush(QBrush(QColor(21, 101, 192)))

        for child in (self.arc_item, self.start_ray, self.cur_ray, self.label):
            self.addToGroup(child)

    def update_angle(self, start_angle_rad: float, delta_deg: float):
        px, py = self.pivot.x(), self.pivot.y()
        r = self.radius
        end_rad = start_angle_rad + math.radians(delta_deg)

        # Reference ray (start) and current ray
        self.start_ray.setLine(px, py, px + r * math.cos(start_angle_rad), py + r * math.sin(start_angle_rad))
        self.cur_ray.setLine(px, py, px + r * math.cos(end_rad), py + r * math.sin(end_rad))

        # Qt arc angles are CCW with +Y up, while scene angles have +Y down -> negate both
        rect = QRectF(px - r, py - r, 2.0 * r, 2.0 * r)
        path = QPainterPath()
        if abs(delta_deg) > 1e-3:
            path.moveTo(px, py)
            path.arcTo(rect, -math.degrees(start_angle_rad), -delta_deg)
            path.closeSubpath()
        self.arc_item.setPath(path)

        # Place label just outside the arc midpoint
        mid_rad = start_angle_rad + math.radians(delta_deg * 0.5)
        self.label.setText(f"{delta_deg:+.1f}°")
        b = self.label.boundingRect()
        lx = px + (r + 14.0) * math.cos(mid_rad) - b.width() / 2.0
        ly = py + (r + 14.0) * math.sin(mid_rad) - b.height() / 2.0
        self.label.setPos(lx, ly)
class FormboardNodeItem(NodeGraphicsItem):
    """Connector item whose drag position is resolved by the canvas so branch lengths stay 1:1."""

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene() and self.canvas_ref:
            value = self.canvas_ref.constrain_drag_position(self.node_id, value)
        elif change == QGraphicsItem.ItemPositionHasChanged and self.scene() and self.canvas_ref:
            self.canvas_ref.on_node_moved()
        # Skip NodeGraphicsItem.itemChange: it applies the CAD angle snap that this canvas replaces.
        return QGraphicsPathItem.itemChange(self, change, value)


class FormboardJunctionItem(JunctionGraphicsItem):
    """Junction item for the formboard: length-constrained drag, and no merge-on-drag.

    The base merge logic compares against schematic position_2d coordinates, which are
    unrelated to formboard positions, so merging is disabled here.
    """
    def contextMenuEvent(self, event):
        if not self.canvas_ref or not self.canvas_ref.current_project:
            return

        menu = QMenu()
        rot_menu = menu.addMenu("Rotate Lighter Branch")
        act_p90 = rot_menu.addAction("Rotate +90°")
        act_m90 = rot_menu.addAction("Rotate -90°")
        act_180 = rot_menu.addAction("Flip 180°")
        act_custom = rot_menu.addAction("Custom Angle...")

        chosen = menu.exec_(event.screenPos())
        if not chosen:
            return

        angle = None
        if chosen == act_p90:
            angle = 90.0
        elif chosen == act_m90:
            angle = -90.0
        elif chosen == act_180:
            angle = 180.0
        elif chosen == act_custom:
            val, ok = QInputDialog.getDouble(
                self.canvas_ref,
                "Rotate Lighter Branch",
                "Angle (degrees):",
                value=45.0,
                min=-360.0,
                max=360.0,
                decimals=1,
            )
            if ok:
                angle = val

        if angle is not None:
            self.canvas_ref.rotate_junction_lighter_branch(self.node_id, angle)
        event.accept()
    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene() and self.canvas_ref:
            value = self.canvas_ref.constrain_drag_position(self.node_id, value)
        elif change == QGraphicsItem.ItemPositionHasChanged and self.scene() and self.canvas_ref:
            self.canvas_ref.on_node_moved()
        return QGraphicsEllipseItem.itemChange(self, change, value)

    def _check_merge_targets(self):
        return

    def _execute_merge(self):
        return


class _DragContext:
    """Everything needed to evaluate branch lengths while one node is dragged."""
    __slots__ = ("node_id", "centers", "nodes", "first_bundle", "targets", "constraints")

    def __init__(self, node_id, centers, nodes, first_bundle):
        self.node_id = node_id
        self.centers: Dict[str, Point] = centers
        self.nodes: dict = nodes
        self.first_bundle: dict = first_bundle
        self.targets: Dict[str, float] = {}
        self.constraints: List[dict] = []


class FormboardCADCanvas(HarnessCADCanvas):
    """1:1 Formboard / Nailboard view reading formboard_position_2d from HarnessProjectModel.

    Dragging works like the CAD canvas (selection, undo/redo, persistence) with one rule:
    a node may only be dropped where every branch attached to it measures exactly its
    declared length. The measured length is the drawn bundle line, anchor to anchor, in
    scene units (1 scene unit == 1 declared length unit).
    """

    formboardNodesMoved = pyqtSignal(dict)   # {node_id: {"x": .., "y": ..}} after a committed drag
    dragBlocked = pyqtSignal(str)            # reason a drag could not follow the cursor

    LENGTH_TOLERANCE = 0.1        # a branch counts as 1:1 within one label decimal
    SOLVE_TOLERANCE = 0.01        # solver converges well inside LENGTH_TOLERANCE
    DRAG_CAPTURE_RADIUS = 120.0   # with 2+ branches the valid spots are points; only snap when this close
    LABEL_OK_COLOR = QColor(44, 62, 80)       # same as BundleGraphicsItem's default label color
    LABEL_MISMATCH_COLOR = QColor(220, 30, 30)

    def __init__(self, parent=None):
        super().__init__(parent)
        # Example: enable orthogonal snap by default on a 1:1 nailboard
        self.ortho_snap = True
        self.scene_units_per_length_unit = 1.0
        self._fb_drag_snapshot = None
        self._drag_block_notified = False
        self._rotate_state = None
        self._rotate_overlay = None

    # ------------------------------------------------------------------ loading
    def load_topology(self, current_project):
        """Loads nodes using formboard_position_2d while sharing bundles, lengths, and fixtures."""
        self._clear_rotate_overlay()
        self._cleanup_transient_ui()
        self.current_project = current_project
        self.scene.clear()
        self.node_items.clear()
        self.bundle_items.clear()
        self.wire_items.clear()
        self.table_items.clear()
        self.underlay_item = None
        data = current_project.data
        node_map = {n["node_id"]: n for n in data.get("nodes", [])}

        # 1. Place connectors & junctions at formboard_position_2d
        for node in data.get("nodes", []):
            fb_pos = node.get("formboard_position_2d") or node.get("position_2d", {"x": 0, "y": 0})
            x, y = fb_pos["x"], fb_pos["y"]
            n_id = node["node_id"]
            label_str = f"{node.get('ref_designator')}\n{node.get('part_number')}"

            if node.get("is_junction", False):
                item = FormboardJunctionItem(n_id, x, y, 45, label_str, self)
            else:
                item = FormboardNodeItem(n_id, x, y, 90, 60, label_str, self)

            self.scene.addItem(item)
            self.node_items[n_id] = item

        # 2. Draw physical bundles & fixture dimensions between formboard positions
        for bundle in data.get("bundles", []):
            b_id = bundle["bundle_id"]
            s_n = node_map.get(bundle["start_node_id"])
            e_n = node_map.get(bundle["end_node_id"])
            if s_n and e_n:
                sp_d = s_n.get("formboard_position_2d") or s_n.get("position_2d", {"x": 0, "y": 0})
                ep_d = e_n.get("formboard_position_2d") or e_n.get("position_2d", {"x": 0, "y": 0})
                b_item = BundleGraphicsItem(
                    b_id, QPointF(sp_d["x"], sp_d["y"]), QPointF(ep_d["x"], ep_d["y"]), bundle, self
                )
                self.scene.addItem(b_item)
                self.bundle_items[b_id] = b_item

        self.update_geometries()

    # ------------------------------------------------------ length mismatch label
    def update_geometries(self):
        super().update_geometries()
        self._refresh_length_labels()

    def _refresh_length_labels(self):
        """Colors a branch label red when its drawn length is not 1:1 with the declared length."""
        if not self.current_project:
            return
        for bundle in self.current_project.data.get("bundles", []):
            b_item = self.bundle_items.get(bundle.get("bundle_id"))
            if b_item is None or not hasattr(b_item, "label_item"):
                continue
            declared = float(bundle.get("length_mm", 0.0)) * self.scene_units_per_length_unit
            drawn = b_item.line().length()
            mismatch = declared > 0.0 and abs(drawn - declared) > self.LENGTH_TOLERANCE
            b_item.label_item.setDefaultTextColor(
                self.LABEL_MISMATCH_COLOR if mismatch else self.LABEL_OK_COLOR
            )

    # ------------------------------------------------- expand branches to match
    MATCH_WEIGHTS = {"left": (1.0, 0.0), "right": (0.0, 1.0), "both": (0.5, 0.5)}

    def _layout_context(self, centers: Optional[Dict[str, Point]] = None) -> _DragContext:
        """Context for evaluating every bundle at the given (or current) node centres."""
        data = self.current_project.data
        if centers is None:
            centers = {nid: (it.pos().x(), it.pos().y()) for nid, it in self.node_items.items()}
        nodes = {n["node_id"]: n for n in data.get("nodes", [])}
        first_bundle = {}
        for b in data.get("bundles", []):
            for nid in (b.get("start_node_id"), b.get("end_node_id")):
                first_bundle.setdefault(nid, b)
        ctx = _DragContext(None, dict(centers), nodes, first_bundle)
        for b in data.get("bundles", []):
            s_id, e_id = b.get("start_node_id"), b.get("end_node_id")
            length = float(b.get("length_mm", 0.0)) * self.scene_units_per_length_unit
            if s_id in ctx.centers and e_id in ctx.centers and s_id != e_id and length > 0.0:
                ctx.targets[b["bundle_id"]] = length
        return ctx

    def _find_bundle(self, bundle_id: str) -> Optional[dict]:
        for b in self.current_project.data.get("bundles", []):
            if b.get("bundle_id") == bundle_id:
                return b
        return None

    def _split_sides(self, bundle: dict) -> Optional[Tuple[Set[str], Set[str]]]:
        """Nodes hanging off the start / end of `bundle` once it is cut, or None if it sits in a loop."""
        cut_id = bundle["bundle_id"]
        adjacency: Dict[str, Set[str]] = {}
        for b in self.current_project.data.get("bundles", []):
            if b.get("bundle_id") == cut_id:
                continue
            a, c = b.get("start_node_id"), b.get("end_node_id")
            adjacency.setdefault(a, set()).add(c)
            adjacency.setdefault(c, set()).add(a)

        def reach(start: str) -> Set[str]:
            seen, stack = {start}, [start]
            while stack:
                for nxt in adjacency.get(stack.pop(), ()):
                    if nxt not in seen:
                        seen.add(nxt)
                        stack.append(nxt)
            return seen

        start_side = reach(bundle["start_node_id"])
        if bundle["end_node_id"] in start_side:
            return None
        return start_side, reach(bundle["end_node_id"])

    def _is_mismatched(self, ctx: _DragContext, bundle: dict) -> bool:
        return (
            bundle["bundle_id"] in ctx.targets
            and abs(self._bundle_gap(ctx, bundle)) > self.LENGTH_TOLERANCE
        )

    def _plan_match(self, ctx: _DragContext, bundle: dict, mode: str) -> Optional[Dict[str, Point]]:
        """New centres that make `bundle` exactly 1:1; {} if already 1:1, None if it cannot be done.

        The harness is cut at the bundle into two rigid sides. The chosen side(s) slide along the
        bundle axis, so every other branch keeps its length and angle. ctx.centers is left updated.
        """
        if not self._is_mismatched(ctx, bundle):
            return {}
        sides = self._split_sides(bundle)
        if sides is None:
            return None
        s_id, e_id = bundle["start_node_id"], bundle["end_node_id"]
        start_side, end_side = sides
        if ctx.centers[e_id] < ctx.centers[s_id]:       # order by x, then y
            (left_id, left_side), (right_id, right_side) = (e_id, end_side), (s_id, start_side)
        else:
            (left_id, left_side), (right_id, right_side) = (s_id, start_side), (e_id, end_side)

        lx, ly = ctx.centers[left_id]
        rx, ry = ctx.centers[right_id]
        dist = math.hypot(rx - lx, ry - ly)
        ux, uy = ((rx - lx) / dist, (ry - ly) / dist) if dist > 1e-6 else (1.0, 0.0)
        wl, wr = self.MATCH_WEIGHTS[mode]
        base = dict(ctx.centers)

        def apply(delta: float) -> float:
            for n in left_side:
                ctx.centers[n] = (base[n][0] - ux * wl * delta, base[n][1] - uy * wl * delta)
            for n in right_side:
                ctx.centers[n] = (base[n][0] + ux * wr * delta, base[n][1] + uy * wr * delta)
            return self._bundle_gap(ctx, bundle)

        delta, ok = 0.0, False
        for _ in range(30):
            g = apply(delta)
            if abs(g) < self.SOLVE_TOLERANCE:
                ok = True
                break
            slope = (apply(delta + 1e-3) - g) / 1e-3
            if abs(slope) < 1e-6:
                break
            delta -= g / slope
        # Reject if the sides would be pushed through each other (separation must stay positive).
        if not ok or dist + delta * (wl + wr) < 1e-3:
            ctx.centers.update(base)
            return None

        moved = {}
        if wl:
            moved.update({n: ctx.centers[n] for n in left_side})
        if wr:
            moved.update({n: ctx.centers[n] for n in right_side})
        return moved

    def match_branch_length(self, bundle_id: str, mode: str) -> bool:
        """Makes one branch 1:1 by moving its left side, right side or both (mode: left/right/both)."""
        if not self.current_project or mode not in self.MATCH_WEIGHTS:
            return False
        bundle = self._find_bundle(bundle_id)
        if bundle is None:
            return False
        plan = self._plan_match(self._layout_context(), bundle, mode)
        if plan is None:
            self.dragBlocked.emit(f"Formboard: {bundle_id} is part of a loop or cannot reach its declared length.")
            return False
        if not plan:
            return True
        self._apply_layout_move(plan, f"Match {bundle_id} to Declared Length ({mode})")
        return True

    def match_all_branches(self, mode: str) -> int:
        """Matches every out-of-length branch in one undo step. Returns how many could not be fixed."""
        if not self.current_project or mode not in self.MATCH_WEIGHTS:
            return 0
        centers = {nid: (it.pos().x(), it.pos().y()) for nid, it in self.node_items.items()}
        moved_all: Dict[str, Point] = {}
        failed = 0
        for bundle in self.current_project.data.get("bundles", []):
            ctx = self._layout_context(centers)
            plan = self._plan_match(ctx, bundle, mode)
            if plan is None:
                failed += 1
            elif plan:
                centers.update(plan)
                moved_all.update(plan)
        if moved_all:
            self._apply_layout_move(moved_all, f"Match All Branches to Declared Length ({mode})")
        if failed:
            self.dragBlocked.emit(f"Formboard: {failed} branch(es) are in loops or cannot reach their declared length.")
        return failed

    def _apply_layout_move(self, positions: Dict[str, Point], description: str):
        """Writes new formboard positions for several nodes as one undoable step."""
        model = self.current_project
        snapshot = deepcopy(model.data)
        node_map = {n["node_id"]: n for n in model.data.get("nodes", [])}
        moved = {}
        for node_id, (x, y) in positions.items():
            if node_id in node_map:
                moved[node_id] = {"x": round(x, 3), "y": round(y, 3)}
                node_map[node_id]["formboard_position_2d"] = dict(moved[node_id])
        new_data = deepcopy(model.data)
        main_win = getattr(self, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            main_win.undo_stack.push(
                MergeCommand(model, snapshot, new_data, self.re_load_topology, description=description)
            )
        self.re_load_topology()
        self.formboardNodesMoved.emit(moved)

    def extend_bundle_menu(self, menu, b_item):
        """Adds the length-matching actions to a bundle's right-click menu (hook used by BundleGraphicsItem)."""
        actions = {}
        bundle_id = b_item.bundle_id
        bundle = self._find_bundle(bundle_id)
        modes = (("Left side", "left"), ("Right side", "right"), ("Both sides", "both"))

        can_match = False
        if bundle is not None and self.current_project:
            can_match = self._is_mismatched(self._layout_context(), bundle) and self._split_sides(bundle) is not None
        match_menu = menu.addMenu("Match Declared Length")
        for label, mode in modes:
            act = match_menu.addAction(label)
            act.setEnabled(can_match)
            actions[act] = lambda m=mode: self.match_branch_length(bundle_id, m)

        all_menu = menu.addMenu("Match All Branches")
        for label, mode in modes:
            act = all_menu.addAction(label)
            actions[act] = lambda m=mode: self.match_all_branches(m)
        return actions

    # ------------------------------------------------------- drag + persistence
    def mousePressEvent(self, event):
        self._fb_drag_snapshot = None
        self._drag_block_notified = False
        self._rotate_state = None

        if (
            event.button() == Qt.LeftButton
            and self.current_project
            and not self.polyline_draw_mode
            and not self._calibrating_pdf
        ):
            hit_item = self._find_node_item_from_hit(self.itemAt(event.pos()))
            if (
                isinstance(hit_item, FormboardJunctionItem)
                and (event.modifiers() & Qt.ShiftModifier)
            ):
                scene_pos = self.mapToScene(event.pos())
                if self._begin_junction_rotate(hit_item.node_id, scene_pos):
                    event.accept()
                    return
            elif hit_item is not None:
                self._fb_drag_snapshot = deepcopy(self.current_project.data)

        super().mousePressEvent(event)
    def mouseMoveEvent(self, event):
        if self._rotate_state is not None:
            self._update_junction_rotate(self.mapToScene(event.pos()))
            event.accept()
            return
        super().mouseMoveEvent(event)
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._rotate_state is not None:
            self._commit_junction_rotate()
            event.accept()
            return

        start_positions = dict(getattr(self, "active_dragging_nodes", {}) or {})
        self.active_dragging_nodes = {}
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton and start_positions:
            self._commit_formboard_move(start_positions)

    def _commit_formboard_move(self, start_positions: Dict[str, dict]):
        snapshot, self._fb_drag_snapshot = self._fb_drag_snapshot, None
        model = self.current_project
        if not model or snapshot is None:
            return

        # Expand start_positions to include any lighter branch nodes that rode along with a junction
        tracked_ids = set(start_positions.keys())
        for node_id in list(tracked_ids):
            node = model.get_node(node_id)
            if node and node.get("is_junction", False):
                part = model.get_lighter_branch_from_junction(node_id)
                tracked_ids.update(part.get("lighter_nodes", []))

        moved = {}
        for node_id in tracked_ids:
            item = self.node_items.get(node_id)
            if not item:
                continue
            p = item.pos()
            new = {"x": round(p.x(), 3), "y": round(p.y(), 3)}
            old = start_positions.get(node_id)
            if old is None or abs(old["x"] - new["x"]) > 1e-3 or abs(old["y"] - new["y"]) > 1e-3:
                moved[node_id] = new
        if not moved:
            return

        node_map = {n["node_id"]: n for n in model.data.get("nodes", [])}
        for node_id, pos in moved.items():
            if node_id in node_map:
                node_map[node_id]["formboard_position_2d"] = dict(pos)

        new_data = deepcopy(model.data)
        main_win = getattr(self, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            first = node_map.get(next(iter(moved)), {})
            label = first.get("ref_designator") or next(iter(moved))
            desc = f"Move {label} on Formboard" if len(moved) == 1 else f"Move {len(moved)} Nodes on Formboard"
            main_win.undo_stack.push(
                MergeCommand(model, snapshot, new_data, self.re_load_topology, description=desc)
            )
        self.formboardNodesMoved.emit(moved)

    # ------------------------------------------------------------ constraint API
    def constrain_drag_position(self, node_id: str, proposed: QPointF) -> QPointF:
        """Returns the nearest position to `proposed` where every attached branch is 1:1.
        For junctions, only the heavier anchor branch constrains the junction while the
        lighter branch nodes translate rigidly by (dx, dy) without rotating."""
        item = self.node_items.get(node_id)
        if item is None or not self.current_project:
            return proposed

        selected_nodes = [s for s in self.scene.selectedItems() if hasattr(s, "node_id")]
        if len(selected_nodes) > 1 and item in selected_nodes:
            self._notify_blocked("Formboard: move one node at a time so each branch stays at its declared length.")
            return item.pos()

        ctx = self._build_drag_context(node_id)
        if not ctx.constraints:
            if QApplication.keyboardModifiers() & Qt.AltModifier:
                target = proposed
            else:
                target = self.snap_connector_position(node_id, proposed)
        else:
            solution = self._solve_position(ctx, (proposed.x(), proposed.y()))
            if solution is None:
                self._notify_blocked("Formboard: no position satisfies the declared branch lengths here.")
                return item.pos()
            target = QPointF(solution[0], solution[1])

        # Translate lighter branch nodes by the exact same (dx, dy) delta
        node_data = self.current_project.get_node(node_id) or {}
        if node_data.get("is_junction", False):
            dx = target.x() - item.pos().x()
            dy = target.y() - item.pos().y()
            if abs(dx) > 1e-6 or abs(dy) > 1e-6:
                part = self.current_project.get_lighter_branch_from_junction(node_id)
                for l_nid in part.get("lighter_nodes", []):
                    l_item = self.node_items.get(l_nid)
                    if l_item is None:
                        continue
                    old_flags = l_item.flags()
                    l_item.setFlag(QGraphicsItem.ItemSendsGeometryChanges, False)
                    l_item.setPos(l_item.pos().x() + dx, l_item.pos().y() + dy)
                    l_item.setFlags(old_flags)

        return target

    def _notify_blocked(self, message: str):
        if not self._drag_block_notified:
            self._drag_block_notified = True
            self.dragBlocked.emit(message)

    # --------------------------------------------------------- geometry model
    def _build_drag_context(self, node_id: str) -> _DragContext:
        data = self.current_project.data
        bundles = data.get("bundles", [])
        centers = {nid: (it.pos().x(), it.pos().y()) for nid, it in self.node_items.items()}
        nodes = {n["node_id"]: n for n in data.get("nodes", [])}

        # When dragging a junction, ignore its lighter branch bundles so the junction
        # can swing freely around the heavier anchor branch while carrying the lighter side.
        node_data = nodes.get(node_id, {})
        excluded_bundles: Set[str] = set()
        if node_data.get("is_junction", False):
            part = self.current_project.get_lighter_branch_from_junction(node_id)
            excluded_bundles = set(part.get("lighter_bundles", []))

        first_bundle = {}
        for b in bundles:
            for nid in (b.get("start_node_id"), b.get("end_node_id")):
                first_bundle.setdefault(nid, b)

        ctx = _DragContext(node_id, centers, nodes, first_bundle)

        def usable(b):
            s, e = b.get("start_node_id"), b.get("end_node_id")
            length = float(b.get("length_mm", 0.0)) * self.scene_units_per_length_unit
            return s in centers and e in centers and s != e and length > 0.0

        direct = [
            b for b in bundles
            if node_id in (b.get("start_node_id"), b.get("end_node_id"))
            and usable(b)
            and b.get("bundle_id") not in excluded_bundles
        ]
        direct_ids = {b["bundle_id"] for b in direct}

        indirect = []
        for b in bundles:
            if b["bundle_id"] in direct_ids or b["bundle_id"] in excluded_bundles or not usable(b):
                continue
            for end in (b["start_node_id"], b["end_node_id"]):
                fb = first_bundle.get(end)
                it = self.node_items.get(end)
                if (
                    end != node_id and fb is not None
                    and isinstance(it, NodeGraphicsItem) and not it.has_dxf
                    and node_id in (fb.get("start_node_id"), fb.get("end_node_id"))
                ):
                    indirect.append(b)
                    break

        for b in direct + indirect:
            ctx.targets[b["bundle_id"]] = float(b["length_mm"]) * self.scene_units_per_length_unit

        ctx.constraints = list(direct)
        x, y = centers[node_id]
        for b in indirect:
            if abs(self._bundle_gap(ctx, b)) <= self.LENGTH_TOLERANCE:
                ctx.constraints.append(b)
        ctx.centers[node_id] = (x, y)
        return ctx

    def _rotation_rad(self, ctx: _DragContext, node_id: str) -> float:
        """Mirrors _update_connector_rotations for hypothetical node centres."""
        item = self.node_items[node_id]
        node = ctx.nodes.get(node_id, {})
        fb = ctx.first_bundle.get(node_id)
        if fb is None or not node.get("auto_rotate", True):
            return math.radians(float(node.get("rotation", 0.0)))
        s_id, e_id = fb.get("start_node_id"), fb.get("end_node_id")
        if s_id not in ctx.centers or e_id not in ctx.centers:
            return math.radians(item.rotation())
        sx, sy = ctx.centers[s_id]
        ex, ey = ctx.centers[e_id]
        dx, dy = ex - sx, ey - sy
        if math.hypot(dx, dy) <= 1e-3:
            return math.radians(item.rotation())
        angle = math.degrees(math.atan2(dy, dx))
        if e_id == node_id:
            angle += 180.0
        return math.radians(round(angle % 360.0, 2))

    def _anchor_at(self, ctx: _DragContext, node_id: str) -> Point:
        """Where the bundle anchor of node_id sits for the centres held in ctx."""
        cx, cy = ctx.centers[node_id]
        item = self.node_items.get(node_id)
        if not isinstance(item, NodeGraphicsItem) or item.has_dxf:
            return cx, cy
        ang = self._rotation_rad(ctx, node_id)
        half = item.width / 2.0
        return cx + half * math.cos(ang), cy + half * math.sin(ang)

    def _bundle_gap(self, ctx: _DragContext, bundle: dict) -> float:
        """Drawn length minus declared length for one bundle (0.0 == exactly 1:1)."""
        ax, ay = self._anchor_at(ctx, bundle["start_node_id"])
        bx, by = self._anchor_at(ctx, bundle["end_node_id"])
        return math.hypot(bx - ax, by - ay) - ctx.targets[bundle["bundle_id"]]

    # ------------------------------------------------------------------ solver
    def _gaps(self, ctx: _DragContext, x: float, y: float) -> List[float]:
        ctx.centers[ctx.node_id] = (x, y)
        return [self._bundle_gap(ctx, b) for b in ctx.constraints]

    def _jacobian(self, ctx: _DragContext, x: float, y: float) -> List[Point]:
        h = 1e-3
        gxp, gxm = self._gaps(ctx, x + h, y), self._gaps(ctx, x - h, y)
        gyp, gym = self._gaps(ctx, x, y + h), self._gaps(ctx, x, y - h)
        return [((a - b) / (2 * h), (c - d) / (2 * h)) for a, b, c, d in zip(gxp, gxm, gyp, gym)]

    def _refine(self, ctx: _DragContext, x: float, y: float, max_iter: int = 40) -> Optional[Point]:
        """Newton / Gauss-Newton polish onto the point where all constrained gaps are zero."""
        tol = self.SOLVE_TOLERANCE
        for _ in range(max_iter):
            g = self._gaps(ctx, x, y)
            if max(abs(v) for v in g) < tol:
                return x, y
            jac = self._jacobian(ctx, x, y)
            if len(g) == 1:
                jx, jy = jac[0]
                n2 = jx * jx + jy * jy
                if n2 < 1e-12:
                    return None
                dx, dy = -g[0] * jx / n2, -g[0] * jy / n2
            else:
                a = sum(jx * jx for jx, _ in jac)
                b = sum(jx * jy for jx, jy in jac)
                d = sum(jy * jy for _, jy in jac)
                rx = -sum(jx * gi for (jx, _), gi in zip(jac, g))
                ry = -sum(jy * gi for (_, jy), gi in zip(jac, g))
                det = a * d - b * b
                if abs(det) < 1e-9:
                    return None
                dx, dy = (d * rx - b * ry) / det, (a * ry - b * rx) / det
            step = math.hypot(dx, dy)
            if step > 200.0:
                dx, dy = dx * 200.0 / step, dy * 200.0 / step
            x, y = x + dx, y + dy
        g = self._gaps(ctx, x, y)
        return (x, y) if max(abs(v) for v in g) < tol else None

    @staticmethod
    def _circle_intersections(c0: Tuple[float, float, float], c1: Tuple[float, float, float]) -> List[Point]:
        x0, y0, r0 = c0
        x1, y1, r1 = c1
        d = math.hypot(x1 - x0, y1 - y0)
        if d < 1e-9 or d > r0 + r1 or d < abs(r0 - r1):
            return []
        a = (r0 * r0 - r1 * r1 + d * d) / (2 * d)
        h = math.sqrt(max(0.0, r0 * r0 - a * a))
        mx, my = x0 + a * (x1 - x0) / d, y0 + a * (y1 - y0) / d
        ox, oy = h * (y1 - y0) / d, h * (x1 - x0) / d
        return [(mx + ox, my - oy), (mx - ox, my + oy)]

    def _other_end(self, ctx: _DragContext, bundle: dict) -> Optional[str]:
        if bundle["start_node_id"] == ctx.node_id:
            return bundle["end_node_id"]
        if bundle["end_node_id"] == ctx.node_id:
            return bundle["start_node_id"]
        return None

    def _intersection_seeds(self, ctx: _DragContext, px: float, py: float) -> List[Point]:
        """Starting guesses from the circles of the first two directly attached branches."""
        circles = []
        for b in ctx.constraints:
            other = self._other_end(ctx, b)
            if other is None:
                continue
            ox, oy = ctx.centers[other]
            gap = self._gaps(ctx, px, py)[ctx.constraints.index(b)]
            circles.append((ox, oy, max(0.0, math.hypot(px - ox, py - oy) - gap)))
            if len(circles) == 2:
                return self._circle_intersections(circles[0], circles[1])
        return []

    def _solve_position(self, ctx: _DragContext, proposed: Point) -> Optional[Point]:
        px, py = proposed
        seeds = [(px, py)]
        if len(ctx.constraints) >= 2:
            seeds += self._intersection_seeds(ctx, px, py)

        solutions = [s for s in (self._refine(ctx, sx, sy) for sx, sy in seeds) if s is not None]
        if not solutions:
            return None
        best = min(solutions, key=lambda s: math.hypot(s[0] - px, s[1] - py))

        if len(ctx.constraints) >= 2:
            # Valid spots are isolated points here: only grab one when the cursor is near it.
            if math.hypot(best[0] - px, best[1] - py) > self.DRAG_CAPTURE_RADIUS:
                return None
        else:
            best = self._apply_angle_snap(ctx, best)
        return best

    def _apply_angle_snap(self, ctx: _DragContext, point: Point) -> Point:
        """Single-branch drag: snap the branch direction to the angle step, staying 1:1."""
        if not self.snap_angles:
            return point
        other = self._other_end(ctx, ctx.constraints[0])
        if other is None:
            return point
        ox, oy = ctx.centers[other]
        raw = math.degrees(math.atan2(point[1] - oy, point[0] - ox))
        step = self.angle_snap_step
        snapped = round(raw / step) * step
        if abs((raw - snapped + 180.0) % 360.0 - 180.0) > self.angle_snap_tolerance:
            return point
        radius = math.hypot(point[0] - ox, point[1] - oy)
        rad = math.radians(snapped)
        refined = self._refine(ctx, ox + radius * math.cos(rad), oy + radius * math.sin(rad))
        return refined if refined is not None else point
    # ---------------------------------------- lighter-branch junction helpers
    def match_junction_lighter_branch(self, junction_node_id: str, bundle_id: str) -> bool:
        """Matches `bundle_id` to its declared length by sliding the junction's lighter
        branch nodes along the bundle axis while keeping the anchor branch fixed."""
        if not self.current_project:
            return False
        bundle = self._find_bundle(bundle_id)
        if bundle is None or junction_node_id not in (bundle.get("start_node_id"), bundle.get("end_node_id")):
            return False

        ctx = self._layout_context()
        if not self._is_mismatched(ctx, bundle):
            return True

        part = self.current_project.get_lighter_branch_from_junction(junction_node_id)
        anchor = part.get("anchor_branch")
        lighter_nodes = set(part.get("lighter_nodes", []))
        if not anchor or not lighter_nodes:
            self.dragBlocked.emit(f"Formboard: {junction_node_id} has no lighter branch to move.")
            return False

        other_id = (
            bundle["end_node_id"]
            if bundle["start_node_id"] == junction_node_id
            else bundle["start_node_id"]
        )
        # Only move the lighter side if the bundle connects the junction to the anchor branch
        # (or to one of the lighter nodes, in which case we slide just that lighter side).
        moving_nodes = set(lighter_nodes)
        if other_id in anchor["nodes"]:
            # Bundle spans Anchor <-> Junction: move Junction + all lighter nodes
            moving_nodes.add(junction_node_id)
        elif other_id not in lighter_nodes:
            self.dragBlocked.emit(f"Formboard: cannot isolate lighter branch for {bundle_id}.")
            return False

        ax, ay = ctx.centers[other_id]
        jx, jy = ctx.centers[junction_node_id]
        dist = math.hypot(jx - ax, jy - ay)
        ux, uy = ((jx - ax) / dist, (jy - ay) / dist) if dist > 1e-6 else (1.0, 0.0)
        base = dict(ctx.centers)

        def apply(delta: float) -> float:
            for nid in moving_nodes:
                ctx.centers[nid] = (base[nid][0] + ux * delta, base[nid][1] + uy * delta)
            return self._bundle_gap(ctx, bundle)

        delta, ok = 0.0, False
        for _ in range(30):
            g = apply(delta)
            if abs(g) < self.SOLVE_TOLERANCE:
                ok = True
                break
            slope = (apply(delta + 1e-3) - g) / 1e-3
            if abs(slope) < 1e-6:
                break
            delta -= g / slope

        if not ok or dist + delta < 1e-3:
            ctx.centers.update(base)
            self.dragBlocked.emit(f"Formboard: {bundle_id} cannot reach its declared length via lighter branch.")
            return False

        moved = {nid: ctx.centers[nid] for nid in moving_nodes}
        self._apply_layout_move(moved, f"Match {bundle_id} (Move Lighter Branch of {junction_node_id})")
        return True

    def rotate_junction_lighter_branch(self, junction_node_id: str, angle_deg: float) -> bool:
        """Rigidly rotates all lighter branch nodes around `junction_node_id` by `angle_deg`
        (degrees, counter-clockwise in math / clockwise in Qt +Y down scene)."""
        if not self.current_project or abs(angle_deg) < 1e-6:
            return False

        part = self.current_project.get_lighter_branch_from_junction(junction_node_id)
        lighter_nodes = part.get("lighter_nodes", [])
        if not lighter_nodes:
            self.dragBlocked.emit(f"Formboard: {junction_node_id} has no lighter branch to rotate.")
            return False

        j_item = self.node_items.get(junction_node_id)
        if j_item is None:
            return False

        px, py = j_item.pos().x(), j_item.pos().y()
        rad = math.radians(angle_deg)
        cos_a, sin_a = math.cos(rad), math.sin(rad)

        moved: Dict[str, Point] = {}
        for nid in lighter_nodes:
            it = self.node_items.get(nid)
            if it is None:
                continue
            dx = it.pos().x() - px
            dy = it.pos().y() - py
            nx = px + dx * cos_a - dy * sin_a
            ny = py + dx * sin_a + dy * cos_a
            moved[nid] = (nx, ny)

        if not moved:
            return False

        self._apply_layout_move(
            moved, f"Rotate Lighter Branch at {junction_node_id} by {angle_deg:g}°"
        )
        return True
    # ---------------------------------------- live drag-to-rotate for junctions
    def _begin_junction_rotate(self, junction_node_id: str, scene_pos: QPointF) -> bool:
        if not self.current_project:
            return False
        part = self.current_project.get_lighter_branch_from_junction(junction_node_id)
        lighter_nodes = part.get("lighter_nodes", [])
        j_item = self.node_items.get(junction_node_id)
        if not lighter_nodes or j_item is None:
            self._notify_blocked(f"Formboard: {junction_node_id} has no lighter branch to rotate.")
            return False

        px, py = j_item.pos().x(), j_item.pos().y()
        base_positions = {
            nid: (self.node_items[nid].pos().x(), self.node_items[nid].pos().y())
            for nid in lighter_nodes
            if nid in self.node_items
        }
        if not base_positions:
            return False

        start_angle = math.atan2(scene_pos.y() - py, scene_pos.x() - px)
        self._rotate_state = {
            "junction_id": junction_node_id,
            "pivot": (px, py),
            "start_angle": start_angle,
            "base_positions": base_positions,
            "snapshot": deepcopy(self.current_project.data),
            "last_delta_deg": 0.0,
        }

        self._clear_rotate_overlay()
        drag_dist = math.hypot(scene_pos.x() - px, scene_pos.y() - py)
        arc_radius = min(110.0, max(48.0, drag_dist * 0.7))
        self._rotate_overlay = _RotationOverlayItem(px, py, radius=arc_radius)
        self._rotate_overlay.update_angle(start_angle, 0.0)
        self.scene.addItem(self._rotate_overlay)
        return True

    def _update_junction_rotate(self, scene_pos: QPointF):
        st = self._rotate_state
        if not st:
            return
        px, py = st["pivot"]
        cur_angle = math.atan2(scene_pos.y() - py, scene_pos.x() - px)
        delta_deg = math.degrees(cur_angle - st["start_angle"])

        # Normalize to [-180, 180] so the arc always takes the shortest sweep
        delta_deg = (delta_deg + 180.0) % 360.0 - 180.0

        if self.snap_angles and not (QApplication.keyboardModifiers() & Qt.AltModifier):
            step = self.angle_snap_step
            delta_deg = round(delta_deg / step) * step

        rad = math.radians(delta_deg)
        cos_a, sin_a = math.cos(rad), math.sin(rad)

        for nid, (bx, by) in st["base_positions"].items():
            it = self.node_items.get(nid)
            if it is None:
                continue
            dx, dy = bx - px, by - py
            nx = px + dx * cos_a - dy * sin_a
            ny = py + dx * sin_a + dy * cos_a
            old_flags = it.flags()
            it.setFlag(QGraphicsItem.ItemSendsGeometryChanges, False)
            it.setPos(nx, ny)
            it.setFlags(old_flags)

        st["last_delta_deg"] = delta_deg
        if self._rotate_overlay is not None:
            self._rotate_overlay.update_angle(st["start_angle"], delta_deg)
        self.update_geometries()

    def _commit_junction_rotate(self):
        self._clear_rotate_overlay()
        st, self._rotate_state = self._rotate_state, None
        if not st or not self.current_project:
            return

        delta_deg = st["last_delta_deg"]
        if abs(delta_deg) < 1e-3:
            return

        model = self.current_project
        node_map = {n["node_id"]: n for n in model.data.get("nodes", [])}
        moved = {}
        for nid in st["base_positions"]:
            it = self.node_items.get(nid)
            if it is None or nid not in node_map:
                continue
            pos = {"x": round(it.pos().x(), 3), "y": round(it.pos().y(), 3)}
            node_map[nid]["formboard_position_2d"] = dict(pos)
            moved[nid] = pos

        if not moved:
            return

        new_data = deepcopy(model.data)
        main_win = getattr(self, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            desc = f"Rotate Lighter Branch at {st['junction_id']} by {delta_deg:.1f}°"
            main_win.undo_stack.push(
                MergeCommand(model, st["snapshot"], new_data, self.re_load_topology, description=desc)
            )
        self.re_load_topology()
        self.formboardNodesMoved.emit(moved)
    def _clear_rotate_overlay(self):
        if self._rotate_overlay is not None:
            if self._rotate_overlay.scene():
                self._rotate_overlay.scene().removeItem(self._rotate_overlay)
            self._rotate_overlay = None