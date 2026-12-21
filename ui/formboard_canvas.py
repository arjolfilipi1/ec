import bisect
import math
from copy import deepcopy
from typing import Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import QPointF, Qt,QRectF, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainterPath, QPainterPathStroker, QPen,QBrush
from PyQt5.QtWidgets import (QApplication, QGraphicsItem, QGraphicsEllipseItem, QGraphicsPathItem,QMenu,QInputDialog,QGraphicsEllipseItem,
    QGraphicsItemGroup,QGraphicsLineItem,    QGraphicsSimpleTextItem,QStyle)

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


Wp = Tuple[float, float, float]   # waypoint x, y, bend radius (scene units)


# ------------------------------------------------------------------ waypoint geometry
def bend_info(p_prev: Point, p_curr: Point, p_next: Point, radius: float) -> Optional[dict]:
    """Circular fillet at p_curr. Mirrors HarnessProjectModel.get_bundle_fb_polyline_length,
    including clamping the tangent length to half of the shorter adjacent leg."""
    if radius <= 0.0:
        return None
    v1x, v1y = p_prev[0] - p_curr[0], p_prev[1] - p_curr[1]
    v2x, v2y = p_next[0] - p_curr[0], p_next[1] - p_curr[1]
    l1, l2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
    if l1 == 0.0 or l2 == 0.0:
        return None
    cos_a = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (l1 * l2)))
    interior = math.acos(cos_a)
    defl = math.pi - interior
    if defl <= 1e-4 or interior <= 1e-4:
        return None
    r = radius
    tangent = r * math.tan(defl / 2.0)
    max_t = min(l1, l2) * 0.5
    if tangent > max_t:
        r = max_t / math.tan(defl / 2.0)
        tangent = max_t
    u1 = (v1x / l1, v1y / l1)
    u2 = (v2x / l2, v2y / l2)
    t1 = (p_curr[0] + u1[0] * tangent, p_curr[1] + u1[1] * tangent)
    t2 = (p_curr[0] + u2[0] * tangent, p_curr[1] + u2[1] * tangent)
    bx, by = u1[0] + u2[0], u1[1] + u2[1]
    bl = math.hypot(bx, by)
    if bl < 1e-9:
        return None
    dist_c = r / math.sin(interior / 2.0)
    center = (p_curr[0] + bx / bl * dist_c, p_curr[1] + by / bl * dist_c)
    a0 = math.atan2(t1[1] - center[1], t1[0] - center[0])
    a1 = math.atan2(t2[1] - center[1], t2[0] - center[0])
    sweep = (a1 - a0 + math.pi) % (2.0 * math.pi) - math.pi
    return {"tangent": tangent, "radius": r, "arc": r * defl, "t1": t1, "t2": t2,
            "center": center, "a0": a0, "sweep": sweep}


def folded_length(points: List[Point], radii: List[float]) -> float:
    """Length of the bundle path: straight legs, with each rounded bend replacing 2*tangent by its arc.
    radii[i] belongs to interior vertex points[i + 1]."""
    total = 0.0
    for i in range(len(points) - 1):
        total += math.hypot(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1])
    for i, r in enumerate(radii):
        info = bend_info(points[i], points[i + 1], points[i + 2], r)
        if info is not None:
            total += info["arc"] - 2.0 * info["tangent"]
    return total
def compute_min_bend_radius(bundle_data: dict, default_diameter_mm: float = 8.0) -> float:
    """Estimates the minimum allowed bend radius (mm) from bundle diameter and coverings."""
    # Use explicit diameter if stored on the bundle, otherwise fall back to a sensible default
    dia_mm = float(
        bundle_data.get("outer_diameter_mm")
        or bundle_data.get("diameter_mm")
        or default_diameter_mm
    )

    # Industry rule-of-thumb multipliers relative to outer diameter
    multiplier = 2.0  # bare / taped bundle
    for cov in bundle_data.get("coverings", []):
        part = (cov.get("part_number") or cov.get("covering_part_number") or "").upper()
        if "CORR" in part:
            multiplier = max(multiplier, 3.0)
        elif "SLV" in part or "PVC" in part:
            multiplier = max(multiplier, 2.5)

    # Allow an explicit per-bundle override if present in the model
    if bundle_data.get("min_bend_radius_mm") is not None:
        return float(bundle_data["min_bend_radius_mm"])

    return round(dia_mm * multiplier, 1)

def sample_path(points: List[Point], radii: List[float], arc_step: float = 3.0) -> List[Point]:
    """Polyline approximation of the rounded path (arcs sampled every ~arc_step units)."""
    out: List[Point] = [points[0]]
    for i in range(1, len(points) - 1):
        info = bend_info(points[i - 1], points[i], points[i + 1], radii[i - 1])
        if info is None:
            out.append(points[i])
            continue
        out.append(info["t1"])
        n = max(2, int(math.ceil(abs(info["sweep"]) * info["radius"] / arc_step)))
        cx, cy = info["center"]
        for k in range(1, n):
            a = info["a0"] + info["sweep"] * k / n
            out.append((cx + info["radius"] * math.cos(a), cy + info["radius"] * math.sin(a)))
        out.append(info["t2"])
    out.append(points[-1])
    dedup = [out[0]]
    for p in out[1:]:
        if math.hypot(p[0] - dedup[-1][0], p[1] - dedup[-1][1]) > 1e-9:
            dedup.append(p)
    return dedup if len(dedup) >= 2 else [out[0], out[-1]]


def cumulative_lengths(pts: List[Point]) -> List[float]:
    cum = [0.0]
    for i in range(len(pts) - 1):
        cum.append(cum[-1] + math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]))
    return cum


def locate_on_path(pts: List[Point], cum: List[float], dist: float) -> Tuple[Point, float]:
    """Point and tangent angle (radians) at `dist` along the path."""
    total = cum[-1]
    if total <= 1e-9:
        return pts[0], 0.0
    d = max(0.0, min(total, dist))
    i = max(0, min(len(pts) - 2, bisect.bisect_right(cum, d) - 1))
    seg = cum[i + 1] - cum[i]
    t = (d - cum[i]) / seg if seg > 1e-12 else 0.0
    x = pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t
    y = pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t
    return (x, y), math.atan2(pts[i + 1][1] - pts[i][1], pts[i + 1][0] - pts[i][0])


def sub_path(pts: List[Point], cum: List[float], d0: float, d1: float) -> List[Point]:
    """The part of the path between distances d0 and d1."""
    out = [locate_on_path(pts, cum, d0)[0]]
    for i, c in enumerate(cum):
        if d0 < c < d1:
            out.append(pts[i])
    out.append(locate_on_path(pts, cum, d1)[0])
    return out


def nearest_on_polyline(pts: List[Point], p: Point) -> Tuple[int, Point, float, float]:
    """(segment index, closest point, distance along polyline, distance from p) of the nearest point."""
    cum = cumulative_lengths(pts)
    best = None
    for i in range(len(pts) - 1):
        ax, ay = pts[i]
        bx, by = pts[i + 1]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = 0.0 if seg2 < 1e-12 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / seg2))
        qx, qy = ax + dx * t, ay + dy * t
        dist = math.hypot(p[0] - qx, p[1] - qy)
        if best is None or dist < best[3]:
            best = (i, (qx, qy), cum[i] + t * math.sqrt(seg2), dist)
    return best


class WaypointHandleItem(QGraphicsEllipseItem):
    """Draggable marker for one formboard bend (waypoint) of a bundle."""

    RADIUS = 7.0

    def __init__(self, bundle_id: str, index: int, x: float, y: float, canvas_ref):
        super().__init__(-self.RADIUS, -self.RADIUS, 2 * self.RADIUS, 2 * self.RADIUS)
        self.bundle_id = bundle_id
        self.index = index
        self.canvas_ref = canvas_ref
        self._dragging = False
        self._syncing = False
        self.setPos(x, y)
        self.setZValue(50)
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.SizeAllCursor)
        self.setPen(QPen(QColor(211, 84, 0), 2))
        self.setBrush(QBrush(QColor(243, 156, 18)))
        self.setToolTip(f"{bundle_id} bend #{index + 1}")

    def itemChange(self, change, value):
        if not self._syncing and self.scene() and self.canvas_ref:
            if change == QGraphicsItem.ItemPositionChange:
                value = self.canvas_ref.constrain_waypoint_position(self.bundle_id, self.index, value)
            elif change == QGraphicsItem.ItemPositionHasChanged:
                self.canvas_ref.on_waypoint_moved(self.bundle_id)
        return super().itemChange(change, value)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.canvas_ref:
            self._dragging = True
            self.canvas_ref.begin_waypoint_drag(self.bundle_id)
        super().mousePressEvent(event)

    # WaypointHandleItem.mouseReleaseEvent
    def mouseReleaseEvent(self, event):
        was_dragging = event.button() == Qt.LeftButton and self._dragging
        canvas = self.canvas_ref
        if was_dragging:
            self._dragging = False
        super().mouseReleaseEvent(event)
        if was_dragging and canvas:
            canvas._commit_waypoint_drag()
    def contextMenuEvent(self, event):
        if not self.canvas_ref:
            return
        menu = QMenu()
        radius_act = menu.addAction("Bend Radius...")
        remove_act = menu.addAction("Remove Bend")
        chosen = menu.exec_(event.screenPos())
        if chosen == radius_act:
            self.canvas_ref.prompt_waypoint_radius(self.bundle_id, self.index)
        elif chosen == remove_act:
            self.canvas_ref.remove_waypoint(self.bundle_id, self.index)
        event.accept()
    def set_drc_status(self, is_violation: bool, actual_r: float = 0.0, min_r: float = 0.0, unit_lbl: str = "mm"):
        """Updates handle color and tooltip to reflect minimum bend-radius compliance."""
        if is_violation:
            self.setPen(QPen(QColor(192, 57, 43), 2.5))
            self.setBrush(QBrush(QColor(231, 76, 60)))
            self.setToolTip(
                f"{self.bundle_id} bend #{self.index + 1} — "
                f"LOW RADIUS: R={actual_r:.1f} {unit_lbl} (min {min_r:.1f} {unit_lbl})"
            )
        else:
            self.setPen(QPen(QColor(211, 84, 0), 2.0))
            self.setBrush(QBrush(QColor(243, 156, 18)))
            r_txt = f"R={actual_r:.1f} {unit_lbl}" if actual_r > 0 else "sharp corner"
            self.setToolTip(f"{self.bundle_id} bend #{self.index + 1} ({r_txt})")

    

class FormboardBundleItem(BundleGraphicsItem):
    """Bundle drawn through its formboard waypoints, with rounded bends.

    The base item is a straight line. Here the chord is still kept in line() for code that reads it,
    but painting, hit-testing, the length label, fixtures and coverings all follow the bent path.
    """

    HIT_WIDTH = 18.0
    _path = None
    _control: List[Point] = []
    _path_pts: List[Point] = []
    _path_cum: List[float] = [0.0]
    path_length = 0.0
    _ctx_pos = None
    _bend_callouts: List[dict] = []
    def boundingRect(self) -> QRectF:
        if self._path is None:
            return super().boundingRect()
        rect = self._path.boundingRect().adjusted(-28.0, -28.0, 28.0, 28.0)
        if getattr(self, "label_item", None):
            rect = rect.united(self.label_item.mapRectToParent(self.label_item.boundingRect()).adjusted(-4.0, -4.0, 4.0, 4.0))
        return rect

    def shape(self) -> QPainterPath:
        if self._path is None:
            return super().shape()
        stroker = QPainterPathStroker()
        stroker.setWidth(self.HIT_WIDTH)
        stroker.setCapStyle(Qt.RoundCap)
        stroker.setJoinStyle(Qt.RoundJoin)
        return stroker.createStroke(self._path)

    def contextMenuEvent(self, event):
        self._ctx_pos = event.scenePos()      # lets the canvas insert a bend where the user clicked
        super().contextMenuEvent(event)

    def _add_fixture(self, scene_pos):
        """Base code projects the click onto the straight chord; map the click's distance along the bent path instead."""
        if self._path_pts and len(self._path_pts) > 1 and self._path_cum[-1] > 1e-6:
            _i, _q, along, _d = nearest_on_polyline(self._path_pts, (scene_pos.x(), scene_pos.y()))
            t = max(0.0, min(1.0, along / self._path_cum[-1]))
            line = self.line()
            scene_pos = QPointF(line.x1() + (line.x2() - line.x1()) * t, line.y1() + (line.y2() - line.y1()) * t)
        super()._add_fixture(scene_pos)

    # ---------------------------------------------------------------- painting
    def paint(self, painter, option, widget=None):
        option.state &= ~QStyle.State_Selected
        path = self._path
        if path is None:
            return super().paint(painter, option, widget)
        painter.setBrush(Qt.NoBrush)

        if self.isSelected():
            painter.setPen(QPen(QColor(41, 128, 185), 18, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)
        elif self._is_hovered:
            painter.setPen(QPen(QColor(93, 173, 226, 150), 16, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)

        painter.setPen(self.base_pen)
        painter.drawPath(path)

        model = getattr(self.canvas_ref, "current_project", None)
        total = self._path_cum[-1]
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
            pts = sub_path(self._path_pts, self._path_cum, s * total, e * total)
            if len(pts) < 2:
                continue
            sub = QPainterPath(QPointF(*pts[0]))
            for p in pts[1:]:
                sub.lineTo(QPointF(*p))
            painter.setPen(self._get_covering_pen(cov))
            painter.drawPath(sub)
        # 4. Bend radius callouts & minimum-radius warning badges
        if self._bend_callouts:
            unit_lbl = self.canvas_ref._get_length_unit() if self.canvas_ref else "mm"
            painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
            for callout in self._bend_callouts:
                vx, vy = callout["vertex"]
                actual_r = callout["actual_r_mm"]
                min_r = callout["min_r_mm"]
                is_viol = callout["violation"]

                color = QColor(192, 57, 43) if is_viol else QColor(41, 128, 185)
                if callout["center"] is not None:
                    cx, cy = callout["center"]
                    guide_pen = QPen(QColor(color.red(), color.green(), color.blue(), 130), 1.0, Qt.DashLine)
                    guide_pen.setCosmetic(True)
                    painter.setPen(guide_pen)
                    painter.drawLine(QPointF(cx, cy), QPointF(vx, vy))

                    text = (
                        f"R{actual_r:.1f} {unit_lbl} (<{min_r:.1f}!)"
                        if is_viol
                        else f"R{actual_r:.1f} {unit_lbl}"
                    )
                else:
                    text = f"R0 (<{min_r:.1f}!)"

                painter.setPen(QPen(color))
                painter.drawText(QPointF(vx + 10.0, vy - 10.0), text)
    # ---------------------------------------------------------------- geometry
    def update_endpoints(self, p1: QPointF, p2: QPointF, debug_labels: bool = False):
        self.prepareGeometryChange()
        self.setLine(p1.x(), p1.y(), p2.x(), p2.y())
        self.angle_deg = math.degrees(math.atan2(p2.y() - p1.y(), p2.x() - p1.x()))

        wps: List[Wp] = []
        if self.canvas_ref is not None and hasattr(self.canvas_ref, "bundle_waypoints"):
            wps = self.canvas_ref.bundle_waypoints(self.bundle_id)
        self._control = [(p1.x(), p1.y())] + [(w[0], w[1]) for w in wps] + [(p2.x(), p2.y())]
        radii = [w[2] for w in wps]
        self._path_pts = sample_path(self._control, radii)
        self._path_cum = cumulative_lengths(self._path_pts)
        self.path_length = folded_length(self._control, radii)
        k = float(getattr(self.canvas_ref, "scene_units_per_length_unit", 1.0) or 1.0)
        min_r_mm = compute_min_bend_radius(self.bundle_data)
        self._bend_callouts = []

        for i, r_scene in enumerate(radii):
            info = bend_info(self._control[i], self._control[i + 1], self._control[i + 2], r_scene)
            if info is None:
                # Sharp corner (radius == 0) is flagged only if min_r_mm > 0 and it's a real bend
                v1x = self._control[i][0] - self._control[i + 1][0]
                v1y = self._control[i][1] - self._control[i + 1][1]
                v2x = self._control[i + 2][0] - self._control[i + 1][0]
                v2y = self._control[i + 2][1] - self._control[i + 1][1]
                l1, l2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
                is_bent = False
                if l1 > 1e-6 and l2 > 1e-6:
                    cos_a = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (l1 * l2)))
                    defl = math.pi - math.acos(cos_a)
                    is_bent = defl > 0.05  # ~3 degrees
                if is_bent:
                    self._bend_callouts.append({
                        "index": i,
                        "vertex": self._control[i + 1],
                        "center": None,
                        "actual_r_mm": 0.0,
                        "min_r_mm": min_r_mm,
                        "violation": True,
                    })
                continue

            actual_r_mm = info["radius"] / k if k > 0 else info["radius"]
            is_violation = actual_r_mm + 0.05 < min_r_mm
            self._bend_callouts.append({
                "index": i,
                "vertex": self._control[i + 1],
                "center": info["center"],
                "t1": info["t1"],
                "t2": info["t2"],
                "actual_r_mm": actual_r_mm,
                "min_r_mm": min_r_mm,
                "violation": is_violation,
            })
        path = QPainterPath(QPointF(*self._path_pts[0]))
        for p in self._path_pts[1:]:
            path.lineTo(QPointF(*p))
        self._path = path

        self._place_label()
        self._place_fixtures()
        self.update()

    def _place_label(self):
        total = self._path_cum[-1]
        mid, ang = locate_on_path(self._path_pts, self._path_cum, total / 2.0)
        rect = self.label_item.boundingRect()
        self.label_item.setTransformOriginPoint(rect.center())
        if total > 1e-3:
            label_angle = math.degrees(ang)
            if label_angle > 90.0:
                label_angle -= 180.0
            elif label_angle < -90.0:
                label_angle += 180.0
            self.label_item.setRotation(label_angle)
            nx, ny = -math.sin(ang), math.cos(ang)
            self.label_item.setPos(
                mid[0] + nx * 14.0 - rect.width() / 2.0,
                mid[1] + ny * 14.0 - rect.height() / 2.0,
            )
        else:
            self.label_item.setRotation(0.0)
            self.label_item.setPos(mid[0] - rect.width() / 2.0, mid[1] - 14.0 - rect.height() / 2.0)

    def _place_fixtures(self):
        """Fixtures sit at their share of the path length; their dimension callout follows the local tangent."""
        total = self._path_cum[-1]
        total_mm = float(self.bundle_data.get("length_mm", 0.0))
        end_id = self.bundle_data.get("end_node_id")
        placed_rects = []
        tier_step, max_tiers = 20.0, 8
        for f_item in self.fixture_items:
            offset_mm = float(f_item.fixture_data.get("offset_mm", 0.0))
            ratio = max(0.0, min(1.0, offset_mm / total_mm)) if total_mm > 0 else 0.5
            if f_item.fixture_data.get("anchor_node_id") == end_id:
                ratio = 1.0 - ratio
            point, ang = locate_on_path(self._path_pts, self._path_cum, ratio * total)
            span = max(total, 1.0)
            ux, uy = math.cos(ang), math.sin(ang)
            # Virtual straight segment through the fixture, so the base item's maths lands it on the path
            p1v = QPointF(point[0] - ux * ratio * span, point[1] - uy * ratio * span)
            p2v = QPointF(point[0] + ux * (1.0 - ratio) * span, point[1] + uy * (1.0 - ratio) * span)

            tier_offset = 0.0
            f_item.update_transform(p1v, p2v, tier_offset=tier_offset)
            candidate = f_item.get_dimension_scene_rect()
            for _ in range(max_tiers):
                if not any(candidate.intersects(prev) for prev in placed_rects):
                    break
                tier_offset += tier_step
                f_item.update_transform(p1v, p2v, tier_offset=tier_offset)
                candidate = f_item.get_dimension_scene_rect()
            placed_rects.append(candidate)


class _DragContext:
    """Everything needed to evaluate branch lengths while one node is dragged."""
    __slots__ = ("node_id", "centers", "nodes", "first_bundle", "targets", "constraints", "wp", "wp_var")

    def __init__(self, node_id, centers, nodes, first_bundle):
        self.node_id = node_id
        self.centers: Dict[str, Point] = centers
        self.nodes: dict = nodes
        self.first_bundle: dict = first_bundle
        self.targets: Dict[str, float] = {}
        self.constraints: List[dict] = []
        self.wp: Dict[str, List[Wp]] = {}                    # bundle_id -> waypoints at the trial layout
        self.wp_var: Optional[Tuple[str, int]] = None        # (bundle_id, index) when a waypoint is the variable

class _FormboardSheetOverlay(QGraphicsItemGroup):
    """Non-interactive board boundary, safe margins, keep-out zones, and optional tile grid."""

    def __init__(self, sheet: dict, safe_bounds: dict):
        super().__init__()
        self.setZValue(-100)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setAcceptHoverEvents(False)

        ox = float(sheet.get("origin_x", 0.0))
        oy = float(sheet.get("origin_y", 0.0))
        w = float(sheet.get("width_mm", 2500.0))
        h = float(sheet.get("height_mm", 600.0))

        board_pen = QPen(QColor(52, 73, 94, 210), 2.0, Qt.SolidLine)
        board_pen.setCosmetic(True)
        board_rect = self.scene_rect_item(QRectF(ox, oy, w, h), board_pen, QColor(248, 250, 252, 90))
        self.addToGroup(board_rect)

        margin_pen = QPen(QColor(41, 128, 185, 160), 1.2, Qt.DashLine)
        margin_pen.setCosmetic(True)
        sb = QRectF(
            safe_bounds["min_x"],
            safe_bounds["min_y"],
            max(0.0, safe_bounds["max_x"] - safe_bounds["min_x"]),
            max(0.0, safe_bounds["max_y"] - safe_bounds["min_y"]),
        )
        self.addToGroup(self.scene_rect_item(sb, margin_pen, QColor(0, 0, 0, 0)))

        # Keep-out zones (mounting holes / title blocks)
        ko_pen = QPen(QColor(192, 57, 43, 210), 1.5, Qt.DashDotLine)
        ko_pen.setCosmetic(True)
        ko_brush = QBrush(QColor(231, 76, 60, 45))
        for ko in sheet.get("keepout_zones", []):
            zt = (ko.get("type") or "").lower()
            label = ko.get("label") or ko.get("zone_id") or ""
            if zt == "circle":
                r = float(ko.get("radius_mm", 0.0))
                cx, cy = float(ko.get("x", 0.0)), float(ko.get("y", 0.0))
                ell = QGraphicsEllipseItem(cx - r, cy - r, 2.0 * r, 2.0 * r)
                ell.setPen(ko_pen)
                ell.setBrush(ko_brush)
                self.addToGroup(ell)
                self._add_label(cx, cy, label)
            elif zt == "rect":
                rx, ry = float(ko.get("x", 0.0)), float(ko.get("y", 0.0))
                rw, rh = float(ko.get("w", 0.0)), float(ko.get("h", 0.0))
                rect_item = self.scene_rect_item(QRectF(rx, ry, rw, rh), ko_pen, ko_brush)
                self.addToGroup(rect_item)
                self._add_label(rx + 6.0, ry + 6.0, label)

        # Optional plotter tile overlay
        tiling = sheet.get("tiling") or {}
        if tiling.get("enabled"):
            tw = float(tiling.get("tile_width_mm", 841.0))
            th = float(tiling.get("tile_height_mm", 594.0))
            ov = float(tiling.get("overlap_mm", 0.0))
            step_x = max(1.0, tw - ov)
            step_y = max(1.0, th - ov)
            tile_pen = QPen(QColor(127, 140, 141, 140), 1.0, Qt.DotLine)
            tile_pen.setCosmetic(True)
            y = oy
            while y < oy + h:
                x = ox
                while x < ox + w:
                    tile_rect = QRectF(x, y, min(tw, ox + w - x), min(th, oy + h - y))
                    self.addToGroup(self.scene_rect_item(tile_rect, tile_pen, QColor(0, 0, 0, 0)))
                    x += step_x
                y += step_y

    @staticmethod
    def scene_rect_item(rect: QRectF, pen: QPen, fill: QColor):
        from PyQt5.QtWidgets import QGraphicsRectItem
        item = QGraphicsRectItem(rect)
        item.setPen(pen)
        item.setBrush(QBrush(fill))
        return item

    def _add_label(self, x: float, y: float, text: str):
        if not text:
            return
        lbl = QGraphicsSimpleTextItem(text)
        lbl.setFont(QFont("Segoe UI", 8, QFont.Bold))
        lbl.setBrush(QBrush(QColor(146, 43, 33)))
        lbl.setPos(x, y)
        self.addToGroup(lbl)
class SheetOriginHandleItem(QGraphicsItemGroup):
    """Draggable (origin_x, origin_y) datum handle for moving the formboard sheet."""

    def __init__(self, canvas_ref, x: float, y: float):
        super().__init__()
        self.canvas_ref = canvas_ref
        self._dragging = False
        self._drag_start_scene = QPointF(x, y)
        self._origin_start = QPointF(x, y)

        self.setPos(canvas_ref.pos().x() - x, y)
        self.setZValue(60)
        self.setFlags(
            QGraphicsItem.ItemIsMovable
            | QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.SizeAllCursor)
        self.setToolTip("Drag to move board origin (Shift+release or menu to shift nodes too)")

        pen = QPen(QColor(21, 101, 192), 2.0, Qt.SolidLine)
        pen.setCosmetic(True)

        h_line = QGraphicsLineItem(-18.0, 0.0, 18.0, 0.0)
        v_line = QGraphicsLineItem(0.0, -18.0, 0.0, 18.0)
        h_line.setPen(pen)
        v_line.setPen(pen)

        ring = QGraphicsEllipseItem(-7.0, -7.0, 14.0, 14.0)
        ring.setPen(pen)
        ring.setBrush(QBrush(QColor(255, 255, 255, 210)))

        tag = QGraphicsSimpleTextItem("FB ("+str(x)+","+str(y)+")")
        tag.setFont(QFont("Segoe UI", 8, QFont.Bold))
        tag.setBrush(QBrush(QColor(21, 101, 192)))
        tag.setPos(10.0, -18.0)

        for child in (h_line, v_line, ring, tag):
            self.addToGroup(child)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.canvas_ref:
            self._dragging = True
            self._drag_start_scene = event.scenePos()
            sheet = (self.canvas_ref.current_project.data.get("formboard_sheet") or {})
            sx = float(sheet.get("origin_x", 0.0))
            sy = float(sheet.get("origin_y", 0.0))
            self.canvas_ref._sheet_drag_start_x = sx
            self.canvas_ref._sheet_drag_start_y = sy
            self._origin_start = QPointF(sx, sy)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging and self.canvas_ref:
            delta = event.scenePos() - self._drag_start_scene
            new_origin = self._origin_start + delta
            if self.canvas_ref.ortho_snap and not (QApplication.keyboardModifiers() & Qt.AltModifier):
                grid = float(
                    (self.canvas_ref.current_project.data.get("formboard_sheet") or {}).get("grid_size_mm", 10.0)
                    or 10.0
                )
                if grid > 0:
                    new_origin = QPointF(
                        round(new_origin.x() / grid) * grid,
                        round(new_origin.y() / grid) * grid,
                    )
            self.canvas_ref.preview_sheet_origin(new_origin.x(), new_origin.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            shift_nodes = bool(event.modifiers() & Qt.ShiftModifier)
            self.canvas_ref.commit_sheet_origin(
                self.pos().x(),
                self.pos().y(),
                shift_nodes=shift_nodes,
            )
            event.accept()
            return
        super().mouseReleaseEvent(event)
        
        
class FormboardCADCanvas(HarnessCADCanvas):
    """1:1 Formboard / Nailboard view reading formboard_position_2d from HarnessProjectModel.

    Dragging works like the CAD canvas (selection, undo/redo, persistence) with one rule:
    a node may only be dropped where every branch attached to it measures exactly its
    declared length. The measured length is the drawn bundle line, anchor to anchor, in
    scene units (1 scene unit == 1 declared length unit).
    """

    formboardNodesMoved = pyqtSignal(dict)   # {node_id: {"x": .., "y": ..}} after a committed drag
    dragBlocked = pyqtSignal(str)            # reason a drag could not follow the cursor
    branchLabelHovered = pyqtSignal(str, bool)   # (bundle_id, entered) when the mouse enters/leaves a branch label

    LENGTH_TOLERANCE = 0.1        # a branch counts as 1:1 within one label decimal
    SOLVE_TOLERANCE = 0.01        # solver converges well inside LENGTH_TOLERANCE
    DRAG_CAPTURE_RADIUS = 120.0   # with 2+ branches the valid spots are points; only snap when this close
    LABEL_OK_COLOR = QColor(44, 62, 80)       # same as BundleGraphicsItem's default label color
    LABEL_MISMATCH_COLOR = QColor(220, 30, 30)
    _bend_callouts: List[dict] = []
    def __init__(self, parent=None):
        super().__init__(parent)
        # Example: enable orthogonal snap by default on a 1:1 nailboard
        self.ortho_snap = True
        self.scene_units_per_length_unit = 1.0
        self._fb_drag_snapshot = None
        self._drag_block_notified = False
        self._rotate_state = None
        self._rotate_overlay = None
        self.branch_labels: Dict[str, object] = {}   # bundle_id -> BranchLabelItem, rebuilt on every load
        self.waypoint_items: Dict[Tuple[str, int], WaypointHandleItem] = {}   # (bundle_id, index) -> handle
        self._bundles_by_id: Dict[str, dict] = {}
        self._wp_override: Dict[str, List[Wp]] = {}   # waypoints being moved with a dragged/rotated branch, not yet saved
        self._wp_snapshot = None
        self._wp_drag_bundle: Optional[str] = None
        self._syncing_handles = False
        self._bend_callouts: List[dict] = []
    # ------------------------------------------------------------------ loading
    @staticmethod
    def _fb_position(node: dict) -> dict:
        """Formboard position of a node: the model's `position_fb`, falling back to older keys."""
        return (
            node.get("position_fb")
            or node.get("formboard_position_2d")
            or node.get("position_2d", {"x": 0, "y": 0})
        )

    def _store_fb_position(self, node: dict, x: float, y: float):
        model = self.current_project
        if "position_fb" in node and hasattr(model, "update_node_position"):
            model.update_node_position(node["node_id"], x, y, is_formboard=True)
        else:
            node["position_fb"] = {"x": float(x), "y": float(y)}
        node.pop("formboard_position_2d", None)

    def load_topology(self, current_project):
        """Loads nodes at their formboard positions; bundles are drawn through their bend waypoints."""
        self._clear_rotate_overlay()
        self._cleanup_transient_ui()
        self.current_project = current_project
        self.scene.clear()
        self._sheet_overlay = None
        self.node_items.clear()
        self.bundle_items.clear()
        self.wire_items.clear()
        self.table_items.clear()
        self.branch_labels.clear()
        self.waypoint_items.clear()
        self._wp_override.clear()
        self._wp_drag_bundle = None
        self.underlay_item = None
        data = current_project.data
        node_map = {n["node_id"]: n for n in data.get("nodes", [])}
        self._bundles_by_id = {b["bundle_id"]: b for b in data.get("bundles", [])}

        # 1. Place connectors & junctions at their formboard positions
        for node in data.get("nodes", []):
            fb_pos = self._fb_position(node)
            x, y = fb_pos["x"], fb_pos["y"]
            n_id = node["node_id"]
            label_str = f"{node.get('ref_designator')}\n{node.get('part_number')}"

            if node.get("is_junction", False):
                item = FormboardJunctionItem(n_id, x, y, 45, label_str, self)
            else:
                item = FormboardNodeItem(n_id, x, y, 90, 60, label_str, self)

            self.scene.addItem(item)
            self.node_items[n_id] = item

        # 2. Draw physical bundles (through their waypoints) & fixture dimensions
        for bundle in data.get("bundles", []):
            b_id = bundle["bundle_id"]
            s_n = node_map.get(bundle["start_node_id"])
            e_n = node_map.get(bundle["end_node_id"])
            if s_n and e_n:
                sp_d = self._fb_position(s_n)
                ep_d = self._fb_position(e_n)
                b_item = FormboardBundleItem(
                    b_id, QPointF(sp_d["x"], sp_d["y"]), QPointF(ep_d["x"], ep_d["y"]), bundle, self
                )
                self.scene.addItem(b_item)
                self.bundle_items[b_id] = b_item
                self.branch_labels[b_id] = b_item.label_item

        self._rebuild_waypoint_handles()
        self._rebuild_sheet_overlay()
        self.update_geometries()
    # ------------------------------------------------------ length mismatch label
    def update_geometries(self):
        super().update_geometries()
        self._sync_waypoint_handles()
        self._refresh_length_labels()
        self._refresh_bend_drc()
    def _refresh_length_labels(self):
        """Colors a branch label red when its drawn (folded) length is not 1:1 with the declared length."""
        if not self.current_project:
            return
        for bundle in self.current_project.data.get("bundles", []):
            b_item = self.bundle_items.get(bundle.get("bundle_id"))
            if b_item is None or not hasattr(b_item, "label_item"):
                continue
            declared = float(bundle.get("length_mm", 0.0)) * self.scene_units_per_length_unit
            drawn = getattr(b_item, "path_length", None)
            if drawn is None:
                drawn = b_item.line().length()
            b_item.label_item.set_length_info(declared, drawn, self.LENGTH_TOLERANCE)
    def on_branch_label_hovered(self, label, entered: bool):
        """Called by a BranchLabelItem when the mouse enters or leaves it."""
        self.branchLabelHovered.emit(label.bundle_id, entered)

    def debug_branch_labels(self) -> List[str]:
        """One line per branch label, plus a warning for any label in the scene that is not the registered one."""
        lines = [lbl.debug_info() for lbl in self.branch_labels.values()]
        registered = {id(lbl) for lbl in self.branch_labels.values()}
        for item in self.scene.items():
            if type(item).__name__ == "BranchLabelItem" and id(item) not in registered:
                lines.append("[BranchLabel] UNREGISTERED label in scene: " + item.debug_info())
        return lines

    # ------------------------------------------------------------- waypoints (bends)
    def _model_waypoints(self, bundle: Optional[dict]) -> List[Wp]:
        if not bundle:
            return []
        k = self.scene_units_per_length_unit
        return [
            (float(w.get("x", 0.0)), float(w.get("y", 0.0)), float(w.get("bend_radius_mm", 0.0)) * k)
            for w in bundle.get("fb_waypoints", [])
        ]

    def bundle_waypoints(self, bundle_id: str) -> List[Wp]:
        """Current waypoints of a bundle: unsaved overrides (branch being carried/rotated) win over the model."""
        if bundle_id in self._wp_override:
            return list(self._wp_override[bundle_id])
        return self._model_waypoints(self._bundles_by_id.get(bundle_id))

    def _rebuild_waypoint_handles(self):
        self.waypoint_items.clear()
        for bundle in self.current_project.data.get("bundles", []):
            b_id = bundle["bundle_id"]
            if b_id not in self.bundle_items:
                continue
            for i, (x, y, _r) in enumerate(self._model_waypoints(bundle)):
                handle = WaypointHandleItem(b_id, i, x, y, self)
                self.scene.addItem(handle)
                self.waypoint_items[(b_id, i)] = handle

    def _sync_waypoint_handles(self):
        """Moves handles to the current waypoint positions (e.g. when their branch is carried along)."""
        if self._syncing_handles:
            return
        self._syncing_handles = True
        try:
            for (b_id, i), handle in self.waypoint_items.items():
                if handle._dragging:
                    continue
                wps = self.bundle_waypoints(b_id)
                if i >= len(wps):
                    continue
                x, y, _r = wps[i]
                if abs(handle.pos().x() - x) > 1e-6 or abs(handle.pos().y() - y) > 1e-6:
                    handle._syncing = True
                    try:
                        handle.setPos(x, y)
                    finally:
                        handle._syncing = False
        finally:
            self._syncing_handles = False

    def _store_waypoints(self, waypoints: Optional[Dict[str, List[Wp]]]):
        """Writes waypoint positions (x, y) into the model, keeping each bend's radius."""
        model = self.current_project
        for bundle_id, wps in (waypoints or {}).items():
            bundle = self._bundles_by_id.get(bundle_id) or self._find_bundle(bundle_id)
            if not bundle:
                continue
            stored = bundle.get("fb_waypoints", [])
            for i, (x, y, _r) in enumerate(wps):
                if i >= len(stored):
                    break
                if hasattr(model, "update_bundle_waypoint"):
                    model.update_bundle_waypoint(bundle_id, i, x=round(x, 3), y=round(y, 3))
                else:
                    stored[i]["x"], stored[i]["y"] = round(x, 3), round(y, 3)

    def _apply_model_edit(self, description: str, mutate):
        """Runs mutate(model) as one undoable step and reloads the view."""
        model = self.current_project
        if not model:
            return
        snapshot = deepcopy(model.data)
        mutate(model)
        new_data = deepcopy(model.data)
        main_win = getattr(self, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            main_win.undo_stack.push(
                MergeCommand(model, snapshot, new_data, self.re_load_topology, description=description)
            )
        self.re_load_topology()

    def add_waypoint(self, bundle_id: str, scene_pos: Optional[QPointF]) -> bool:
        """Inserts a bend on the bundle at the point of its path nearest to scene_pos (length unchanged)."""
        b_item = self.bundle_items.get(bundle_id)
        control = getattr(b_item, "_control", None) if b_item is not None else None
        if not control or len(control) < 2 or scene_pos is None:
            return False
        seg, proj, _along, _dist = nearest_on_polyline(control, (scene_pos.x(), scene_pos.y()))
        self._apply_model_edit(
            f"Add Bend to {bundle_id}",
            lambda m: m.add_bundle_waypoint(bundle_id, proj[0], proj[1], 0.0, seg),
        )
        return True

    def remove_waypoint(self, bundle_id: str, index: int):
        self._apply_model_edit(f"Remove Bend from {bundle_id}", lambda m: m.remove_bundle_waypoint(bundle_id, index))

    def clear_waypoints(self, bundle_id: str):
        self._apply_model_edit(f"Straighten {bundle_id}", lambda m: m.clear_bundle_waypoints(bundle_id))

    def set_waypoint_radius(self, bundle_id: str, index: int, radius_mm: float):
        self._apply_model_edit(
            f"Set Bend Radius on {bundle_id}",
            lambda m: m.update_bundle_waypoint(bundle_id, index, bend_radius_mm=radius_mm),
        )

    def prompt_waypoint_radius(self, bundle_id: str, index: int):
        bundle = self._find_bundle(bundle_id)
        stored = (bundle or {}).get("fb_waypoints", [])
        if not (0 <= index < len(stored)):
            return
        val, ok = QInputDialog.getDouble(
            self, "Bend Radius", "Radius (0 = sharp corner):",
            value=float(stored[index].get("bend_radius_mm", 0.0)), min=0.0, max=10000.0, decimals=1,
        )
        if ok:
            self.set_waypoint_radius(bundle_id, index, val)

    # ---- dragging a bend: it may only sit where the folded length is exactly the declared length
    def begin_waypoint_drag(self, bundle_id: str):
        self._wp_snapshot = deepcopy(self.current_project.data)
        self._wp_drag_bundle = bundle_id
        self._drag_block_notified = False

    def _build_waypoint_context(self, bundle_id: str, index: int) -> Optional[_DragContext]:
        bundle = self._find_bundle(bundle_id)
        ctx = self._layout_context()
        wps = ctx.wp.get(bundle_id, [])
        if bundle is None or bundle_id not in ctx.targets or not (0 <= index < len(wps)):
            return None
        ctx.wp_var = (bundle_id, index)
        ctx.constraints = [bundle]

        # A connector's box points along its end leg, so moving the first/last bend swings its anchor
        # and with it the connector's other branches. Keep those 1:1 if they already are.
        affected = []
        if index == 0:
            affected.append(bundle["start_node_id"])
        if index == len(wps) - 1:
            affected.append(bundle["end_node_id"])
        for nid in affected:
            it = self.node_items.get(nid)
            if not (isinstance(it, NodeGraphicsItem) and not it.has_dxf):
                continue
            if ctx.first_bundle.get(nid, {}).get("bundle_id") != bundle_id:
                continue
            for b2 in self.current_project.data.get("bundles", []):
                if b2["bundle_id"] == bundle_id or b2["bundle_id"] not in ctx.targets:
                    continue
                if nid in (b2["start_node_id"], b2["end_node_id"]) and abs(self._bundle_gap(ctx, b2)) <= self.LENGTH_TOLERANCE:
                    ctx.constraints.append(b2)
        return ctx

    def constrain_waypoint_position(self, bundle_id: str, index: int, proposed: QPointF) -> QPointF:
        handle = self.waypoint_items.get((bundle_id, index))
        if handle is None or not self.current_project:
            return proposed
        ctx = self._build_waypoint_context(bundle_id, index)
        if ctx is None:
            return proposed                      # no declared length: nothing to hold 1:1
        solution = self._solve_position(ctx, (proposed.x(), proposed.y()))
        if solution is None:
            self._notify_blocked("Formboard: this bend cannot move here without changing the branch length.")
            return handle.pos()
        sol_pt, blocked_msg = self._constrain_to_sheet(QPointF(solution[0], solution[1]))
        if blocked_msg is not None:
            self._notify_blocked(blocked_msg)
            return handle.pos()
        return sol_pt
        

    def on_waypoint_moved(self, bundle_id: str):
        radii = [w[2] for w in self._model_waypoints(self._bundles_by_id.get(bundle_id))]
        handles = sorted((i, h) for (b, i), h in self.waypoint_items.items() if b == bundle_id)
        self._wp_override[bundle_id] = [
            (h.pos().x(), h.pos().y(), radii[i] if i < len(radii) else 0.0) for i, h in handles
        ]
        self.update_geometries()

    def _commit_waypoint_drag(self):
        bundle_id, self._wp_drag_bundle = self._wp_drag_bundle, None
        snapshot, self._wp_snapshot = self._wp_snapshot, None
        override = self._wp_override.pop(bundle_id, None) if bundle_id else None
        model = self.current_project
        if not bundle_id or override is None or snapshot is None or not model:
            return
        stored = (self._find_bundle(bundle_id) or {}).get("fb_waypoints", [])
        changed = any(
            i < len(stored) and (abs(stored[i]["x"] - x) > 5e-3 or abs(stored[i]["y"] - y) > 5e-3)
            for i, (x, y, _r) in enumerate(override)
        )
        if not changed:
            self.update_geometries()
            return
        self._store_waypoints({bundle_id: override})
        new_data = deepcopy(model.data)
        main_win = getattr(self, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            main_win.undo_stack.push(
                MergeCommand(model, snapshot, new_data, self.re_load_topology, description=f"Move Bend on {bundle_id}")
            )
        self.re_load_topology()

    # ---- bend-aware leg geometry shared by rotation, matching and the solver
    def _leg_neighbour(self, ctx: _DragContext, bundle: dict, node_id: str) -> Optional[Point]:
        """The point the bundle leaves `node_id` towards: its first/last bend, else the far node's centre."""
        wps = ctx.wp.get(bundle["bundle_id"], [])
        s_id, e_id = bundle["start_node_id"], bundle["end_node_id"]
        if node_id == s_id:
            return (wps[0][0], wps[0][1]) if wps else ctx.centers.get(e_id)
        if node_id == e_id:
            return (wps[-1][0], wps[-1][1]) if wps else ctx.centers.get(s_id)
        return None

    def _leg_axis(self, ctx: _DragContext, bundle: dict, end_id: str) -> Point:
        """Unit vector pointing away from the bundle at `end_id`, along its end leg."""
        nb = self._leg_neighbour(ctx, bundle, end_id)
        if nb is None or end_id not in ctx.centers:
            return 1.0, 0.0
        cx, cy = ctx.centers[end_id]
        dx, dy = cx - nb[0], cy - nb[1]
        d = math.hypot(dx, dy)
        return (dx / d, dy / d) if d > 1e-6 else (1.0, 0.0)

    def _shift_internal_waypoints(self, ctx: _DragContext, node_ids: Set[str], vec: Point) -> Dict[str, List[Wp]]:
        """Waypoints of bundles lying wholly inside `node_ids`, translated by vec (also updates ctx.wp)."""
        out: Dict[str, List[Wp]] = {}
        if abs(vec[0]) < 1e-12 and abs(vec[1]) < 1e-12:
            return out
        for b in self.current_project.data.get("bundles", []):
            bid = b["bundle_id"]
            if b["start_node_id"] in node_ids and b["end_node_id"] in node_ids and ctx.wp.get(bid):
                out[bid] = [(x + vec[0], y + vec[1], r) for x, y, r in ctx.wp[bid]]
                ctx.wp[bid] = out[bid]
        return out

    def _update_connector_rotations(self):
        """Like the base routine, but a connector points along its bundle's end leg (toward the first/last bend)."""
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
            connected = [b for b in bundles if n_id in (b.get("start_node_id"), b.get("end_node_id"))]
            if not connected:
                node_item.set_branch_rotation(float(node.get("rotation", 0.0)))
                continue
            b = connected[0]
            wps = self.bundle_waypoints(b["bundle_id"])
            if n_id == b.get("start_node_id"):
                far = (wps[0][0], wps[0][1]) if wps else self._item_xy(b.get("end_node_id"))
            else:
                far = (wps[-1][0], wps[-1][1]) if wps else self._item_xy(b.get("start_node_id"))
            here = self._item_xy(n_id)
            if far is None or here is None:
                continue
            dx, dy = far[0] - here[0], far[1] - here[1]
            if math.hypot(dx, dy) > 1e-3:
                angle = round(math.degrees(math.atan2(dy, dx)) % 360.0, 2)
                node["rotation"] = angle
                node_item.set_branch_rotation(angle)

    def _item_xy(self, node_id: Optional[str]) -> Optional[Point]:
        it = self.node_items.get(node_id)
        return (it.pos().x(), it.pos().y()) if it is not None else None

    # ------------------------------------------------- expand branches to match
    MATCH_WEIGHTS = {"left": (1.0, 0.0), "right": (0.0, 1.0), "both": (0.5, 0.5)}

    def _layout_context(self, centers: Optional[Dict[str, Point]] = None,
                        wps: Optional[Dict[str, List[Wp]]] = None) -> _DragContext:
        """Context for evaluating every bundle at the given (or current) node centres and waypoints."""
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
            bid = b["bundle_id"]
            ctx.wp[bid] = list(wps[bid]) if wps and bid in wps else self.bundle_waypoints(bid)
            s_id, e_id = b.get("start_node_id"), b.get("end_node_id")
            length = float(b.get("length_mm", 0.0)) * self.scene_units_per_length_unit
            if s_id in ctx.centers and e_id in ctx.centers and s_id != e_id and length > 0.0:
                ctx.targets[bid] = length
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

    def _plan_match(self, ctx: _DragContext, bundle: dict, mode: str):
        """Layout change that makes `bundle` exactly 1:1: (node centres, shifted waypoints).
        ({}, {}) if already 1:1, None if it cannot be done.

        The harness is cut at the bundle into two rigid sides. The chosen side(s) slide along the
        bundle's end leg (the whole axis when it has no bends), so every other branch keeps its
        length and angle and the bundle's own bends stay put. ctx is left updated.
        """
        if not self._is_mismatched(ctx, bundle):
            return {}, {}
        sides = self._split_sides(bundle)
        if sides is None:
            return None
        s_id, e_id = bundle["start_node_id"], bundle["end_node_id"]
        start_side, end_side = sides
        if ctx.centers[e_id] < ctx.centers[s_id]:       # order by x, then y
            (left_id, left_side), (right_id, right_side) = (e_id, end_side), (s_id, start_side)
        else:
            (left_id, left_side), (right_id, right_side) = (s_id, start_side), (e_id, end_side)

        has_bends = bool(ctx.wp.get(bundle["bundle_id"]))
        ul = self._leg_axis(ctx, bundle, left_id)
        ur = self._leg_axis(ctx, bundle, right_id)
        wl, wr = self.MATCH_WEIGHTS[mode]
        base = dict(ctx.centers)

        def leg_len(end_id: str) -> float:
            nb = self._leg_neighbour(ctx, bundle, end_id)
            return math.hypot(base[end_id][0] - nb[0], base[end_id][1] - nb[1]) if nb else 0.0

        len_l, len_r = leg_len(left_id), leg_len(right_id)

        def apply(delta: float) -> float:
            for n in left_side:
                ctx.centers[n] = (base[n][0] + ul[0] * wl * delta, base[n][1] + ul[1] * wl * delta)
            for n in right_side:
                ctx.centers[n] = (base[n][0] + ur[0] * wr * delta, base[n][1] + ur[1] * wr * delta)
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

        # Reject if a leg would be pushed through its neighbour (it must stay positive).
        if has_bends:
            too_short = (wl > 0 and len_l + wl * delta < 1e-3) or (wr > 0 and len_r + wr * delta < 1e-3)
        else:
            too_short = len_l + delta * (wl + wr) < 1e-3
        if not ok or too_short:
            ctx.centers.update(base)
            return None

        moved: Dict[str, Point] = {}
        wp_moved: Dict[str, List[Wp]] = {}
        if wl:
            moved.update({n: ctx.centers[n] for n in left_side})
            wp_moved.update(self._shift_internal_waypoints(ctx, left_side, (ul[0] * wl * delta, ul[1] * wl * delta)))
        if wr:
            moved.update({n: ctx.centers[n] for n in right_side})
            wp_moved.update(self._shift_internal_waypoints(ctx, right_side, (ur[0] * wr * delta, ur[1] * wr * delta)))
        return moved, wp_moved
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
        nodes, wps = plan
        if not nodes:
            return True
        self._apply_layout_move(nodes, f"Match {bundle_id} to Declared Length ({mode})", waypoints=wps)
        return True
    def match_all_branches(self, mode: str) -> int:
        """Matches every out-of-length branch in one undo step. Returns how many could not be fixed."""
        if not self.current_project or mode not in self.MATCH_WEIGHTS:
            return 0
        centers = {nid: (it.pos().x(), it.pos().y()) for nid, it in self.node_items.items()}
        wps = {b["bundle_id"]: self.bundle_waypoints(b["bundle_id"]) for b in self.current_project.data.get("bundles", [])}
        moved_all: Dict[str, Point] = {}
        wp_all: Dict[str, List[Wp]] = {}
        failed = 0
        for bundle in self.current_project.data.get("bundles", []):
            ctx = self._layout_context(centers, wps)
            plan = self._plan_match(ctx, bundle, mode)
            if plan is None:
                failed += 1
                continue
            nodes, wp_moved = plan
            if nodes:
                centers.update(nodes)
                wps.update(wp_moved)
                moved_all.update(nodes)
                wp_all.update(wp_moved)
        if moved_all:
            self._apply_layout_move(moved_all, f"Match All Branches to Declared Length ({mode})", waypoints=wp_all)
        if failed:
            self.dragBlocked.emit(f"Formboard: {failed} branch(es) are in loops or cannot reach their declared length.")
        return failed
    def _apply_layout_move(self, positions: Dict[str, Point], description: str,
                           waypoints: Optional[Dict[str, List[Wp]]] = None):
        """Writes new formboard positions (and carried waypoints) as one undoable step."""
        model = self.current_project
        snapshot = deepcopy(model.data)
        node_map = {n["node_id"]: n for n in model.data.get("nodes", [])}
        moved = {}
        for node_id, (x, y) in positions.items():
            if node_id in node_map:
                moved[node_id] = {"x": round(x, 3), "y": round(y, 3)}
                self._store_fb_position(node_map[node_id], moved[node_id]["x"], moved[node_id]["y"])
        self._store_waypoints(waypoints)
        new_data = deepcopy(model.data)
        main_win = getattr(self, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            main_win.undo_stack.push(
                MergeCommand(model, snapshot, new_data, self.re_load_topology, description=description)
            )
        self.re_load_topology()
        self.formboardNodesMoved.emit(moved)
    def extend_bundle_menu(self, menu, b_item):
        """Adds bend and length-matching actions to a bundle's right-click menu (hook used by BundleGraphicsItem)."""
        actions = {}
        bundle_id = b_item.bundle_id
        bundle = self._find_bundle(bundle_id)
        modes = (("Left side", "left"), ("Right side", "right"), ("Both sides", "both"))

        click = getattr(b_item, "_ctx_pos", None)
        add_act = menu.addAction("Add Bend Here")
        add_act.setEnabled(click is not None)
        actions[add_act] = lambda: self.add_waypoint(bundle_id, click)
        if bundle and bundle.get("fb_waypoints"):
            clear_act = menu.addAction("Straighten (Remove All Bends)")
            actions[clear_act] = lambda: self.clear_waypoints(bundle_id)
        menu.addSeparator()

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
        self._wp_drag_bundle = None
        self._wp_snapshot = None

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
        bend_pending = self._wp_drag_bundle is not None
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton and bend_pending:
            self._commit_waypoint_drag()
            return
        if event.button() == Qt.LeftButton and start_positions:
            self._commit_formboard_move(start_positions)

    def _commit_formboard_move(self, start_positions: Dict[str, dict]):
        snapshot, self._fb_drag_snapshot = self._fb_drag_snapshot, None
        carried = dict(self._wp_override)      # bends that rode along with a dragged junction's branch
        self._wp_override.clear()
        model = self.current_project
        if not model or snapshot is None:
            if carried:
                self.update_geometries()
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
            if carried:
                self.update_geometries()
            return

        node_map = {n["node_id"]: n for n in model.data.get("nodes", [])}
        for node_id, pos in moved.items():
            if node_id in node_map:
                self._store_fb_position(node_map[node_id], pos["x"], pos["y"])
        self._store_waypoints(carried)

        new_data = deepcopy(model.data)
        main_win = getattr(self, "main_window", None)
        if main_win and hasattr(main_win, "undo_stack"):
            first = node_map.get(next(iter(moved)), {})
            label = first.get("ref_designator") or next(iter(moved))
            desc = f"Move {label} on Formboard" if len(moved) == 1 else f"Move {len(moved)} Nodes on Formboard"
            main_win.undo_stack.push(
                MergeCommand(model, snapshot, new_data, self.re_load_topology, description=desc)
            )
        elif carried:
            self.update_geometries()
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
                for b_id in part.get("lighter_bundles", []):
                    wps = self.bundle_waypoints(b_id)
                    if wps:
                        self._wp_override[b_id] = [(x + dx, y + dy, r) for x, y, r in wps]
        target, blocked_msg = self._constrain_to_sheet(target)
        if blocked_msg is not None:
            self._notify_blocked(blocked_msg)
            return item.pos()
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
        ctx.wp = {b["bundle_id"]: self.bundle_waypoints(b["bundle_id"]) for b in bundles}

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
        """Mirrors _update_connector_rotations for hypothetical node centres and bends."""
        item = self.node_items[node_id]
        node = ctx.nodes.get(node_id, {})
        fb = ctx.first_bundle.get(node_id)
        if fb is None or not node.get("auto_rotate", True):
            return math.radians(float(node.get("rotation", 0.0)))
        nb = self._leg_neighbour(ctx, fb, node_id)
        if nb is None or node_id not in ctx.centers:
            return math.radians(item.rotation())
        cx, cy = ctx.centers[node_id]
        dx, dy = nb[0] - cx, nb[1] - cy
        if math.hypot(dx, dy) <= 1e-3:
            return math.radians(item.rotation())
        return math.radians(round(math.degrees(math.atan2(dy, dx)) % 360.0, 2))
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
        """Folded drawn length minus declared length for one bundle (0.0 == exactly 1:1)."""
        wps = ctx.wp.get(bundle["bundle_id"], [])
        pts = (
            [self._anchor_at(ctx, bundle["start_node_id"])]
            + [(w[0], w[1]) for w in wps]
            + [self._anchor_at(ctx, bundle["end_node_id"])]
        )
        return folded_length(pts, [w[2] for w in wps]) - ctx.targets[bundle["bundle_id"]]
    # ------------------------------------------------------------------ solver
    def _gaps(self, ctx: _DragContext, x: float, y: float) -> List[float]:
        if ctx.wp_var is not None:
            b_id, idx = ctx.wp_var
            ctx.wp[b_id][idx] = (x, y, ctx.wp[b_id][idx][2])
        else:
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
            pivot = self._leg_neighbour(ctx, b, ctx.node_id)
            if pivot is None:
                continue
            ox, oy = pivot
            gap = self._gaps(ctx, px, py)[ctx.constraints.index(b)]
            circles.append((ox, oy, max(0.0, math.hypot(px - ox, py - oy) - gap)))
            if len(circles) == 2:
                return self._circle_intersections(circles[0], circles[1])
        return []
    def _solve_position(self, ctx: _DragContext, proposed: Point) -> Optional[Point]:
        px, py = proposed
        seeds = [(px, py)]
        if len(ctx.constraints) >= 2 and ctx.wp_var is None:
            seeds += self._intersection_seeds(ctx, px, py)

        solutions = [s for s in (self._refine(ctx, sx, sy) for sx, sy in seeds) if s is not None]
        if not solutions:
            return None
        best = min(solutions, key=lambda s: math.hypot(s[0] - px, s[1] - py))

        if len(ctx.constraints) >= 2:
            # Valid spots are isolated points here: only grab one when the cursor is near it.
            if math.hypot(best[0] - px, best[1] - py) > self.DRAG_CAPTURE_RADIUS:
                return None
        elif ctx.wp_var is None:
            best = self._apply_angle_snap(ctx, best)
        return best
    def _apply_angle_snap(self, ctx: _DragContext, point: Point) -> Point:
        """Single-branch drag: snap the branch direction to the angle step, staying 1:1."""
        if not self.snap_angles:
            return point
        pivot = self._leg_neighbour(ctx, ctx.constraints[0], ctx.node_id)
        if pivot is None:
            return point
        ox, oy = pivot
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
        branch nodes along the bundle's end leg while keeping the anchor branch fixed."""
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
        move_end = other_id                      # the bundle end that travels with the moving nodes
        if other_id in anchor["nodes"]:
            # Bundle spans Anchor <-> Junction: move Junction + all lighter nodes
            moving_nodes.add(junction_node_id)
            move_end = junction_node_id
        elif other_id not in lighter_nodes:
            self.dragBlocked.emit(f"Formboard: cannot isolate lighter branch for {bundle_id}.")
            return False

        ux, uy = self._leg_axis(ctx, bundle, move_end)       # away from the bundle, along its end leg
        nb = self._leg_neighbour(ctx, bundle, move_end)
        mx, my = ctx.centers[move_end]
        leg = math.hypot(mx - nb[0], my - nb[1]) if nb else 0.0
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

        if not ok or leg + delta < 1e-3:
            ctx.centers.update(base)
            self.dragBlocked.emit(f"Formboard: {bundle_id} cannot reach its declared length via lighter branch.")
            return False

        moved = {nid: ctx.centers[nid] for nid in moving_nodes}
        wp_moved = self._shift_internal_waypoints(ctx, moving_nodes, (ux * delta, uy * delta))
        self._apply_layout_move(
            moved, f"Match {bundle_id} (Move Lighter Branch of {junction_node_id})", waypoints=wp_moved
        )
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

        wp_rot: Dict[str, List[Wp]] = {}
        for b_id in part.get("lighter_bundles", []):
            wps = self.bundle_waypoints(b_id)
            if wps:
                wp_rot[b_id] = [
                    (px + (x - px) * cos_a - (y - py) * sin_a, py + (x - px) * sin_a + (y - py) * cos_a, r)
                    for x, y, r in wps
                ]
        self._apply_layout_move(
            moved, f"Rotate Lighter Branch at {junction_node_id} by {angle_deg:g}°", waypoints=wp_rot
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
            "base_wps": {b_id: self.bundle_waypoints(b_id) for b_id in part.get("lighter_bundles", [])},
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

        for b_id, wps in st["base_wps"].items():
            if wps:
                self._wp_override[b_id] = [
                    (px + (x - px) * cos_a - (y - py) * sin_a, py + (x - px) * sin_a + (y - py) * cos_a, r)
                    for x, y, r in wps
                ]

        st["last_delta_deg"] = delta_deg
        if self._rotate_overlay is not None:
            self._rotate_overlay.update_angle(st["start_angle"], delta_deg)
        self.update_geometries()

    def _commit_junction_rotate(self):
        self._clear_rotate_overlay()
        st, self._rotate_state = self._rotate_state, None
        if not st or not self.current_project:
            return

        carried = {b_id: self._wp_override.pop(b_id) for b_id in list(st["base_wps"]) if b_id in self._wp_override}
        delta_deg = st["last_delta_deg"]
        if abs(delta_deg) < 1e-3:
            self.update_geometries()
            return

        model = self.current_project
        node_map = {n["node_id"]: n for n in model.data.get("nodes", [])}
        moved = {}
        for nid in st["base_positions"]:
            it = self.node_items.get(nid)
            if it is None or nid not in node_map:
                continue
            pos = {"x": round(it.pos().x(), 3), "y": round(it.pos().y(), 3)}
            self._store_fb_position(node_map[nid], pos["x"], pos["y"])
            moved[nid] = pos

        if not moved:
            return
        self._store_waypoints(carried)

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
    def _refresh_bend_drc(self):
        """Syncs WaypointHandleItem colors/tooltips with the latest bend-radius DRC status."""
        if not self.current_project:
            return
        unit_lbl = self._get_length_unit() if hasattr(self, "_get_length_unit") else "mm"
        for b_id, b_item in self.bundle_items.items():
            callouts = {c["index"]: c for c in getattr(b_item, "_bend_callouts", [])}
            for (wb_id, idx), handle in self.waypoint_items.items():
                if wb_id != b_id:
                    continue
                c = callouts.get(idx)
                if c:
                    handle.set_drc_status(c["violation"], c["actual_r_mm"], c["min_r_mm"], unit_lbl)
                else:
                    handle.set_drc_status(False, 0.0, 0.0, unit_lbl)

    def check_bend_radius_drc(self) -> List[dict]:
        """Returns a list of all formboard bends that violate their bundle's minimum bend radius."""
        violations = []
        for b_id, b_item in self.bundle_items.items():
            for c in getattr(b_item, "_bend_callouts", []):
                if c["violation"]:
                    violations.append({
                        "bundle_id": b_id,
                        "waypoint_index": c["index"],
                        "actual_radius_mm": round(c["actual_r_mm"], 2),
                        "min_radius_mm": round(c["min_r_mm"], 2),
                    })
        return violations
    def _sheet_config(self) -> Tuple[dict, Optional[dict]]:
        model = self.current_project
        if not model:
            return {}, None
        sheet = model.data.get("formboard_sheet") or {}
        if not sheet.get("visible", True):
            return sheet, None
        bounds = model.get_formboard_safe_bounds() if hasattr(model, "get_formboard_safe_bounds") else None
        return sheet, bounds

    def _rebuild_sheet_overlay(self):
        existing = getattr(self, "_sheet_overlay", None)
        self._sheet_overlay = None
        if existing is not None:
            try:
                scene = existing.scene()
                if scene is not None:
                    scene.removeItem(existing)
            except RuntimeError:
                pass

        sheet, bounds = self._sheet_config()
        if not bounds:
            return
        self._sheet_overlay = _FormboardSheetOverlay(sheet, bounds)
        ox = float(sheet.get("origin_x", 0.0))
        oy = float(sheet.get("origin_y", 0.0))
        self._sheet_overlay_base_origin = (ox, oy)
        self._sheet_overlay = _FormboardSheetOverlay(sheet, bounds)
        self._sheet_origin_handle = SheetOriginHandleItem(self, ox, oy)
        self.scene.addItem(self._sheet_origin_handle)
        self.scene.addItem(self._sheet_overlay)
        
    def _constrain_to_sheet(self, pt: QPointF) -> Tuple[QPointF, Optional[str]]:
        """Applies optional margin clamping and rejects points inside keep-out zones."""
        model = self.current_project
        sheet, bounds = self._sheet_config()
        if not model or not bounds:
            return pt, None

        out = QPointF(pt)
        if sheet.get("snap_to_margin", False):
            out.setX(max(bounds["min_x"], min(bounds["max_x"], out.x())))
            out.setY(max(bounds["min_y"], min(bounds["max_y"], out.y())))

        for ko in sheet.get("keepout_zones", []):
            if model._point_in_keepout(out.x(), out.y(), ko):
                label = ko.get("label") or ko.get("zone_id") or "keep-out zone"
                return pt, f"Formboard: position is inside keep-out zone '{label}'."

        return out, None

    def get_model_drc_issues(self) -> List[dict]:
        """Returns model-level DRC issues (bounds, keep-outs, tolerances, bend lengths)."""
        if not self.current_project or not hasattr(self.current_project, "validate_project"):
            return []
        return self.current_project.validate_project()
    def preview_sheet_origin(self, origin_x: float, origin_y: float):
        """Moves the sheet overlay and origin handle live without mutating the model yet."""
        if not self.current_project:
            return
        ox = float(origin_x)
        oy = float(origin_y)
        if getattr(self, "_sheet_overlay", None) is not None:
            # _FormboardSheetOverlay builds rects at sheet's origin_x/origin_y;
            # rebuild or offset from the initial overlay origin cleanly.
            base_ox = getattr(self, "_sheet_overlay_base_origin", (0.0, 0.0))
            self._sheet_overlay.setPos(ox - base_ox[0], oy - base_ox[1])
        if getattr(self, "_sheet_origin_handle", None) is not None:
            self._sheet_origin_handle.setPos(ox, oy)

    def move_formboard_sheet(self, origin_x: float, origin_y: float, shift_nodes: bool = False):
        """Persists a new formboard origin as one undoable step; optionally shifts nodes & bends."""
        if not self.current_project:
            return
        sheet = self.current_project.data.setdefault("formboard_sheet", {})
        old_x = float(sheet.get("origin_x", 0.0))
        old_y = float(sheet.get("origin_y", 0.0))
        dx, dy = float(origin_x) - old_x, float(origin_y) - old_y

        def mutate(model):
            model.set_formboard_sheet(
                preset_name=sheet.get("preset_name", "CUSTOM"),
                origin_x=round(float(origin_x), 2),
                origin_y=round(float(origin_y), 2),
            )
            if shift_nodes and (abs(dx) > 1e-6 or abs(dy) > 1e-6):
                for node in model.data.get("nodes", []):
                    pos = node.get("position_fb") or node.get("position_2d") or {"x": 0.0, "y": 0.0}
                    self._store_fb_position(node, float(pos.get("x", 0.0)) + dx, float(pos.get("y", 0.0)) + dy)
                for bundle in model.data.get("bundles", []):
                    for wp in bundle.get("fb_waypoints", []):
                        wp["x"] = round(float(wp.get("x", 0.0)) + dx, 2)
                        wp["y"] = round(float(wp.get("y", 0.0)) + dy, 2)

        self._apply_model_edit("Move Formboard Sheet", mutate)

    def commit_sheet_origin(self, origin_x: float, origin_y: float, shift_nodes: bool = False):
        if not self.current_project:
            return
        start_x = float(getattr(self, "_sheet_drag_start_x", 0.0))
        start_y = float(getattr(self, "_sheet_drag_start_y", 0.0))
        sheet = self.current_project.data.setdefault("formboard_sheet", {})
        sheet["origin_x"] = start_x
        sheet["origin_y"] = start_y
        self.move_formboard_sheet(origin_x, origin_y, shift_nodes=shift_nodes)