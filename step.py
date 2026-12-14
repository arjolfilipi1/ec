import os
import sys
import math
import tempfile
import numpy as np
import ezdxf

from PyQt5.QtCore import Qt, QThread, pyqtSignal, QMimeData, QUrl
from PyQt5.QtGui import QPixmap, QImage, QDrag
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QFileDialog, QGridLayout, QGroupBox,
    QCheckBox, QProgressBar, QMessageBox, QSizePolicy, QLineEdit,
    QDoubleSpinBox, QComboBox
)

# OpenCascade (OCP) imports for STEP reading, Transforms, Bounding Box & HLR
from OCP.STEPControl import STEPControl_Reader
from OCP.IFSelect import IFSelect_RetDone
from OCP.gp import gp_Pnt, gp_Dir, gp_Ax1, gp_Ax2, gp_Vec, gp_Trsf
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from OCP.TopExp import TopExp_Explorer
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopoDS import TopoDS, TopoDS_Edge
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_UniformDeflection
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib

# Matplotlib (offscreen backend for GUI preview)
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_agg import FigureCanvasAgg


# Define the 6 standard orthographic projection directions: (View Dir, Right/X Dir)
VIEWS = {
    "Front (+Y)":  (gp_Dir(0, 1, 0),  gp_Dir(1, 0, 0)),
    "Back (-Y)":   (gp_Dir(0, -1, 0), gp_Dir(-1, 0, 0)),
    "Top (+Z)":    (gp_Dir(0, 0, 1),  gp_Dir(1, 0, 0)),
    "Bottom (-Z)": (gp_Dir(0, 0, -1), gp_Dir(1, 0, 0)),
    "Right (+X)":  (gp_Dir(1, 0, 0),  gp_Dir(0, -1, 0)),
    "Left (-X)":   (gp_Dir(-1, 0, 0), gp_Dir(0, 1, 0)),
}

# DXF $INSUNITS codes: 4 = Millimeters, 1 = Inches, 6 = Meters
DXF_UNITS = {
    "Millimeters (mm)": (4, 1),  # ($INSUNITS=4, $MEASUREMENT=1 metric)
    "Inches (in)":      (1, 0),  # ($INSUNITS=1, $MEASUREMENT=0 imperial)
    "Meters (m)":       (6, 1),  # ($INSUNITS=6, $MEASUREMENT=1 metric)
}


def create_configured_dxf(insunits=4, measurement=1):
    """Creates a new R2010 DXF with explicit insertion units so DraftSight scales 1:1."""
    doc = ezdxf.new(dxfversion="R2010")
    doc.header["$INSUNITS"] = insunits
    doc.header["$MEASUREMENT"] = measurement
    doc.header["$LUNITS"] = 2  # Decimal units

    if "DASHED" not in doc.linetypes:
        doc.linetypes.add("DASHED", pattern=[0.5, 0.25, -0.25])

    doc.layers.add(name="VISIBLE", color=7, linetype="CONTINUOUS")
    doc.layers.add(name="HIDDEN", color=8, linetype="DASHED")
    return doc


def get_shape_bbox_limits(shape):
    """Safely extracts (xmin, ymin, zmin, xmax, ymax, zmax) across all OCP versions."""
    bbox = Bnd_Box()
    if hasattr(BRepBndLib, "Add_s"):
        BRepBndLib.Add_s(shape, bbox)
    else:
        BRepBndLib.Add(shape, bbox)

    p_min = bbox.CornerMin()
    p_max = bbox.CornerMax()
    return (
        p_min.X(), p_min.Y(), p_min.Z(),
        p_max.X(), p_max.Y(), p_max.Z()
    )


def compute_default_bottom_center(shape):
    """Returns (cx, cy, min_z) representing the center of the bottom (-Z) bounding face."""
    xmin, ymin, zmin, xmax, ymax, _ = get_shape_bbox_limits(shape)
    cx = (xmin + xmax) / 2.0
    cy = (ymin + ymax) / 2.0
    return np.array([cx, cy, zmin], dtype=float)


def rotate_3d_shape(shape, rx_deg, ry_deg, rz_deg):
    """
    Rotates a TopoDS_Shape around its 3D bounding-box center by (rx, ry, rz) degrees
    in X -> Y -> Z order, returning a new rotated TopoDS_Shape.
    """
    if abs(rx_deg) < 1e-6 and abs(ry_deg) < 1e-6 and abs(rz_deg) < 1e-6:
        return shape

    xmin, ymin, zmin, xmax, ymax, zmax = get_shape_bbox_limits(shape)
    pivot = gp_Pnt(
        (xmin + xmax) / 2.0,
        (ymin + ymax) / 2.0,
        (zmin + zmax) / 2.0,
    )

    trsf_total = gp_Trsf()

    if abs(rx_deg) >= 1e-6:
        tx = gp_Trsf()
        tx.SetRotation(gp_Ax1(pivot, gp_Dir(1, 0, 0)), math.radians(rx_deg))
        trsf_total.Multiply(tx)

    if abs(ry_deg) >= 1e-6:
        ty = gp_Trsf()
        ty.SetRotation(gp_Ax1(pivot, gp_Dir(0, 1, 0)), math.radians(ry_deg))
        trsf_total.Multiply(ty)

    if abs(rz_deg) >= 1e-6:
        tz = gp_Trsf()
        tz.SetRotation(gp_Ax1(pivot, gp_Dir(0, 0, 1)), math.radians(rz_deg))
        trsf_total.Multiply(tz)

    transformer = BRepBuilderAPI_Transform(shape, trsf_total, True)
    return transformer.Shape()


def project_3d_point_to_view(pt_3d, view_dir, x_dir):
    """
    Projects a 3D point onto the 2D coordinate plane defined by OpenCascade's
    HLRAlgo_Projector(gp_Ax2((0,0,0), view_dir, x_dir)).
    """
    ax2 = gp_Ax2(gp_Pnt(0, 0, 0), view_dir, x_dir)
    vx = ax2.XDirection()
    vy = ax2.YDirection()
    p_vec = gp_Vec(pt_3d[0], pt_3d[1], pt_3d[2])

    u = p_vec.Dot(gp_Vec(vx))
    v = p_vec.Dot(gp_Vec(vy))
    return np.array([u, -v], dtype=float)


def discretize_compound(compound, deflection=0.05):
    """Converts an OpenCascade TopoDS_Compound of 2D edges into lists of (x, y) polylines."""
    polylines = []
    if compound.IsNull():
        return polylines

    explorer = TopExp_Explorer(compound, TopAbs_EDGE)
    while explorer.More():
        raw_shape = explorer.Current()
        if hasattr(TopoDS, "Edge_s"):
            edge = TopoDS.Edge_s(raw_shape)
        elif hasattr(TopoDS, "Edge"):
            edge = TopoDS.Edge(raw_shape)
        else:
            edge = TopoDS_Edge(raw_shape)

        try:
            curve = BRepAdaptor_Curve(edge)
            discretizer = GCPnts_UniformDeflection(curve, deflection)
            if discretizer.IsDone() and discretizer.NbPoints() > 1:
                pts = []
                for i in range(1, discretizer.NbPoints() + 1):
                    p = discretizer.Value(i)
                    pts.append((p.X(), p.Y()))
                polylines.append(np.array(pts))
        except Exception:
            pass
        explorer.Next()
    return polylines


def compute_projection(shape, view_dir, x_dir):
    """Runs OpenCascade Hidden Line Removal (HLR) at world origin (0,0,0)."""
    ax2 = gp_Ax2(gp_Pnt(0, 0, 0), view_dir, x_dir)
    projector = HLRAlgo_Projector(ax2)

    hlr = HLRBRep_Algo()
    hlr.Add(shape)
    hlr.Projector(projector)
    hlr.Update()
    hlr.Hide()

    hlr_shapes = HLRBRep_HLRToShape(hlr)

    visible_lines = []
    for getter in [hlr_shapes.VCompound, hlr_shapes.OutLineVCompound]:
        visible_lines.extend(discretize_compound(getter()))

    hidden_lines = []
    for getter in [hlr_shapes.HCompound, hlr_shapes.OutLineHCompound]:
        hidden_lines.extend(discretize_compound(getter()))

    return visible_lines, hidden_lines


def shift_lines_to_origin(lines, origin_2d):
    """Shifts a list of 2D polylines so `origin_2d` becomes (0, 0)."""
    return [pts - origin_2d for pts in lines]


def export_view_to_dxf(filepath, visible_lines, hidden_lines, include_hidden=True, insunits=4, measurement=1):
    """Writes visible and hidden 2D polylines into a 1:1 unit-configured R2010 DXF file."""
    doc = create_configured_dxf(insunits=insunits, measurement=measurement)
    msp = doc.modelspace()
    doc.layers.add(name="ORIGIN", color=1, linetype="CONTINUOUS")

    msp.add_point((0, 0), dxfattribs={"layer": "ORIGIN"})

    for pts in visible_lines:
        if len(pts) >= 2:
            msp.add_lwpolyline(pts.tolist(), dxfattribs={"layer": "VISIBLE"})

    if include_hidden:
        for pts in hidden_lines:
            if len(pts) >= 2:
                msp.add_lwpolyline(pts.tolist(), dxfattribs={"layer": "HIDDEN"})

    doc.saveas(filepath)


def prepare_view_dxf_for_draftsight(
    view_name, prefix, visible_lines, hidden_lines, include_hidden=True, insunits=4, measurement=1
):
    """
    Saves a 1:1 unit-configured DXF at (0,0) origin and copies a DraftSight command
    macro (-INSERT) that locks X-scale=1, Y-scale=1, Rotation=0 after you click the insertion point.
    """
    clean_view = view_name.split(" ")[0]
    safe_prefix = "".join(c if c.isalnum() or c in "_-" else "_" for c in prefix)
    block_name = f"{safe_prefix}_{clean_view}"

    doc = create_configured_dxf(insunits=insunits, measurement=measurement)
    msp = doc.modelspace()

    for pts in visible_lines:
        if len(pts) >= 2:
            msp.add_lwpolyline(pts.tolist(), dxfattribs={"layer": "VISIBLE"})

    if include_hidden:
        for pts in hidden_lines:
            if len(pts) >= 2:
                msp.add_lwpolyline(pts.tolist(), dxfattribs={"layer": "HIDDEN"})

    temp_dir = tempfile.gettempdir()
    temp_dxf_path = os.path.join(temp_dir, f"{block_name}.dxf")
    doc.saveas(temp_dxf_path)

    # DraftSight command sequence:
    # -INSERT -> file path -> pause for click (\) -> X scale 1 -> Y scale 1 -> Rotation 0
    dxf_forward = temp_dxf_path.replace("\\", "/")
    draftsight_cmd = f'-INSERT\n"{dxf_forward}"\n\\\n1\n1\n0\n'

    mime_data = QMimeData()
    mime_data.setUrls([QUrl.fromLocalFile(temp_dxf_path)])
    mime_data.setText(draftsight_cmd)
    QApplication.clipboard().setMimeData(mime_data)
    return block_name, temp_dxf_path


def render_view_figure(title, visible_lines, hidden_lines, show_hidden=True, dpi=130):
    """
    Renders visible and hidden edge polylines onto a Matplotlib figure with a red origin
    crosshair at (0,0), and returns (fig, (xlim, ylim)) for interactive click mapping.
    """
    fig, ax = plt.subplots(figsize=(4.5, 4.5), dpi=dpi)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    all_x, all_y = [0.0], [0.0]

    if show_hidden:
        for pts in hidden_lines:
            ax.plot(pts[:, 0], pts[:, 1], color="#888888", linestyle="--", linewidth=0.7, alpha=0.75)
            all_x.extend(pts[:, 0])
            all_y.extend(pts[:, 1])

    for pts in visible_lines:
        ax.plot(pts[:, 0], pts[:, 1], color="#111111", linestyle="-", linewidth=1.3)
        all_x.extend(pts[:, 0])
        all_y.extend(pts[:, 1])

    min_x, max_x = min(all_x), max(all_x)
    min_y, max_y = min(all_y), max(all_y)
    cx, cy = (min_x + max_x) / 2.0, (min_y + max_y) / 2.0
    span = max(max_x - min_x, max_y - min_y) * 0.60 or 1.0

    xlim = (cx - span, cx + span)
    ylim = (cy - span, cy + span)
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)

    cross_size = span * 0.06
    ax.plot([-cross_size, cross_size], [0, 0], color="red", linewidth=1.2, zorder=10)
    ax.plot([0, 0], [-cross_size, cross_size], color="red", linewidth=1.2, zorder=10)

    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")
    ax.set_title(title, fontsize=11, fontweight="bold", pad=8, color="#222222")
    fig.subplots_adjust(left=0.05, right=0.95, top=0.88, bottom=0.05)
    return fig, (xlim, ylim)


def figure_to_qpixmap(fig):
    """Converts a Matplotlib Figure into a PyQt5 QPixmap."""
    canvas = FigureCanvasAgg(fig)
    canvas.draw()
    buf = canvas.buffer_rgba()
    w, h = canvas.get_width_height()
    qimg = QImage(buf, w, h, QImage.Format_RGBA8888).copy()
    plt.close(fig)
    return QPixmap.fromImage(qimg)


class ClickablePreviewLabel(QLabel):
    """QLabel that emits normalized (0..1, 0..1) image click coordinates when clicked."""
    clicked_at = pyqtSignal(str, float, float)

    def __init__(self, view_name, parent=None):
        super().__init__(parent)
        self.view_name = view_name

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.pixmap() is not None:
            pw = self.pixmap().width()
            ph = self.pixmap().height()
            if pw > 0 and ph > 0:
                x_offset = (self.width() - pw) / 2.0
                y_offset = (self.height() - ph) / 2.0
                rel_x = (event.x() - x_offset) / pw
                rel_y = (event.y() - y_offset) / ph
                if 0.0 <= rel_x <= 1.0 and 0.0 <= rel_y <= 1.0:
                    self.clicked_at.emit(self.view_name, rel_x, rel_y)
        super().mousePressEvent(event)


class DraggableBlockButton(QPushButton):
    """
    Drag directly into DraftSight's canvas (with 1:1 $INSUNITS set), or click to copy
    the -INSERT command macro (auto-setting scale=1, rotation=0) for DraftSight's command bar.
    """
    def __init__(self, text, prepare_dxf_callback, parent=None):
        super().__init__(text, parent)
        self.prepare_dxf_callback = prepare_dxf_callback
        self._drag_start_pos = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_start_pos = event.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.LeftButton) or self._drag_start_pos is None:
            return
        if (event.pos() - self._drag_start_pos).manhattanLength() < QApplication.startDragDistance():
            return

        _, temp_dxf_path = self.prepare_dxf_callback()
        drag = QDrag(self)
        mime_data = QMimeData()
        mime_data.setUrls([QUrl.fromLocalFile(temp_dxf_path)])
        drag.setMimeData(mime_data)
        drag.exec_(Qt.CopyAction)


class ProjectionWorker(QThread):
    """
    Background worker thread: reads STEP (if not already loaded), rotates the 3D shape
    by (rx, ry, rz), and runs Hidden Line Removal for all 6 orthographic views.
    """
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(object, dict, object)
    error = pyqtSignal(str)

    def __init__(self, step_path=None, base_shape=None, rotation_deg=(0.0, 0.0, 0.0)):
        super().__init__()
        self.step_path = step_path
        self.base_shape = base_shape
        self.rotation_deg = rotation_deg

    def run(self):
        try:
            shape = self.base_shape
            if shape is None:
                self.progress.emit(10, "Reading STEP file...")
                reader = STEPControl_Reader()
                status = reader.ReadFile(self.step_path)
                if status != IFSelect_RetDone:
                    self.error.emit("Failed to read STEP file. Ensure it is a valid .stp/.step file.")
                    return

                reader.TransferRoots()
                shape = reader.OneShape()
                if shape.IsNull():
                    self.error.emit("No valid 3D geometry found in the STEP file.")
                    return

            rx, ry, rz = self.rotation_deg
            if abs(rx) >= 1e-6 or abs(ry) >= 1e-6 or abs(rz) >= 1e-6:
                self.progress.emit(15, f"Rotating 3D object ({rx:.1f}°, {ry:.1f}°, {rz:.1f}°)...")
                active_shape = rotate_3d_shape(shape, rx, ry, rz)
            else:
                active_shape = shape

            default_origin_3d = compute_default_bottom_center(active_shape)

            results = {}
            total = len(VIEWS)
            for idx, (name, (v_dir, x_dir)) in enumerate(VIEWS.items(), start=1):
                pct = 20 + int((idx / total) * 78)
                self.progress.emit(pct, f"Projecting {name} view...")
                vis, hid = compute_projection(active_shape, v_dir, x_dir)
                results[name] = (vis, hid)

            self.progress.emit(100, "Done!")
            self.finished.emit(shape, results, default_origin_3d)

        except Exception as e:
            self.error.emit(f"Error processing STEP file:\n{str(e)}")


class StepProjectorApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("STEP 6-View Orthographic DXF Projector")
        self.resize(1340, 920)

        self.current_file = None
        self.base_shape = None
        self.raw_projection_data = {}
        self.shifted_projection_data = {}
        self.default_origin_3d = np.array([0.0, 0.0, 0.0])
        self.current_origin_3d = np.array([0.0, 0.0, 0.0])
        self.selecting_origin_mode = False

        self.view_labels = {}
        self.copy_buttons = {}
        self.view_plot_bounds = {}

        self._init_ui()

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        # --- Row 1: File Load, Units & Origin Controls ---
        toolbar1 = QHBoxLayout()

        self.btn_load = QPushButton("Open STEP File (.stp / .step)")
        self.btn_load.setMinimumHeight(34)
        self.btn_load.setStyleSheet("font-weight: bold; padding: 0 12px;")
        self.btn_load.clicked.connect(self.open_step_file)
        toolbar1.addWidget(self.btn_load)

        lbl_units = QLabel("DXF Units:")
        lbl_units.setStyleSheet("font-weight: bold;")
        toolbar1.addWidget(lbl_units)

        self.cmb_units = QComboBox()
        self.cmb_units.addItems(list(DXF_UNITS.keys()))
        self.cmb_units.setCurrentText("Millimeters (mm)")
        self.cmb_units.setMinimumHeight(32)
        toolbar1.addWidget(self.cmb_units)

        self.btn_pick_origin = QPushButton("Select Bottom / Origin on Screen")
        self.btn_pick_origin.setMinimumHeight(34)
        self.btn_pick_origin.setCheckable(True)
        self.btn_pick_origin.setEnabled(False)
        self.btn_pick_origin.clicked.connect(self.toggle_pick_origin_mode)
        toolbar1.addWidget(self.btn_pick_origin)

        self.btn_reset_origin = QPushButton("Reset to Bottom Center")
        self.btn_reset_origin.setMinimumHeight(34)
        self.btn_reset_origin.setEnabled(False)
        self.btn_reset_origin.clicked.connect(self.reset_to_default_origin)
        toolbar1.addWidget(self.btn_reset_origin)

        self.chk_hidden = QCheckBox("Include Hidden Lines")
        self.chk_hidden.setChecked(False)
        self.chk_hidden.stateChanged.connect(self.refresh_previews)
        toolbar1.addWidget(self.chk_hidden)

        toolbar1.addStretch()
        main_layout.addLayout(toolbar1)

        # --- Row 2: 3D Object Rotation Controls (Rx, Ry, Rz) ---
        rot_group = QGroupBox("3D Object Rotation (Applied to All 6 Projections Together)")
        rot_group.setStyleSheet("QGroupBox { font-weight: bold; }")
        rot_layout = QHBoxLayout(rot_group)

        self.spin_rx = self._create_angle_spinbox()
        self.spin_ry = self._create_angle_spinbox()
        self.spin_rz = self._create_angle_spinbox()

        for axis_name, spin in [("X (°):", self.spin_rx), ("Y (°):", self.spin_ry), ("Z (°):", self.spin_rz)]:
            lbl = QLabel(axis_name)
            lbl.setStyleSheet("font-weight: bold;")
            rot_layout.addWidget(lbl)
            rot_layout.addWidget(spin)

            btn_minus = QPushButton("-90°")
            btn_minus.setMaximumWidth(46)
            btn_minus.clicked.connect(lambda _, s=spin: self._nudge_angle(s, -90.0))
            rot_layout.addWidget(btn_minus)

            btn_plus = QPushButton("+90°")
            btn_plus.setMaximumWidth(46)
            btn_plus.clicked.connect(lambda _, s=spin: self._nudge_angle(s, 90.0))
            rot_layout.addWidget(btn_plus)

            rot_layout.addSpacing(12)

        self.btn_apply_rot = QPushButton("Apply Rotation")
        self.btn_apply_rot.setMinimumHeight(30)
        self.btn_apply_rot.setStyleSheet("font-weight: bold; background-color: #eef7ee; padding: 0 12px;")
        self.btn_apply_rot.clicked.connect(self.apply_rotation)
        rot_layout.addWidget(self.btn_apply_rot)

        self.btn_reset_rot = QPushButton("Reset Rotation (0°)")
        self.btn_reset_rot.setMinimumHeight(30)
        self.btn_reset_rot.clicked.connect(self.reset_rotation)
        rot_layout.addWidget(self.btn_reset_rot)

        rot_layout.addStretch()
        self.rot_group = rot_group
        self.rot_group.setEnabled(False)
        main_layout.addWidget(rot_group)

        # --- Row 3: Save File Prefix & Export Buttons ---
        toolbar3 = QHBoxLayout()

        lbl_name = QLabel("Save File Prefix:")
        lbl_name.setStyleSheet("font-weight: bold;")
        toolbar3.addWidget(lbl_name)

        self.txt_save_prefix = QLineEdit()
        self.txt_save_prefix.setPlaceholderText("Enter output base filename...")
        self.txt_save_prefix.setMinimumHeight(32)
        self.txt_save_prefix.setMaximumWidth(280)
        self.txt_save_prefix.setEnabled(False)
        toolbar3.addWidget(self.txt_save_prefix)

        toolbar3.addStretch()

        self.btn_save_dxf = QPushButton("Save 6 DXFs (CAD)")
        self.btn_save_dxf.setMinimumHeight(34)
        self.btn_save_dxf.setStyleSheet("font-weight: bold; background-color: #e6f2ff; padding: 0 12px;")
        self.btn_save_dxf.setEnabled(False)
        self.btn_save_dxf.clicked.connect(self.save_all_dxfs)
        toolbar3.addWidget(self.btn_save_dxf)

        self.btn_save_combined_dxf = QPushButton("Save Combined DXF")
        self.btn_save_combined_dxf.setMinimumHeight(34)
        self.btn_save_combined_dxf.setEnabled(False)
        self.btn_save_combined_dxf.clicked.connect(self.save_combined_dxf)
        toolbar3.addWidget(self.btn_save_combined_dxf)

        self.btn_save_png = QPushButton("Save 6 PNGs")
        self.btn_save_png.setMinimumHeight(34)
        self.btn_save_png.setEnabled(False)
        self.btn_save_png.clicked.connect(lambda: self.save_all_images("png"))
        toolbar3.addWidget(self.btn_save_png)

        main_layout.addLayout(toolbar3)

        # --- Row 4: Status & Origin Readout Bar ---
        status_layout = QHBoxLayout()
        self.lbl_status = QLabel(
            "Drag any 'Drag / Copy Block' button into DraftSight (press Enter 3x for 1:1 scale & 0°), "
            "or click it and Ctrl+V into DraftSight's Command Bar."
        )
        self.lbl_status.setStyleSheet("color: #333333;")
        status_layout.addWidget(self.lbl_status)

        status_layout.addStretch()

        self.lbl_origin = QLabel("3D Origin: (0.00, 0.00, 0.00)")
        self.lbl_origin.setStyleSheet("font-family: monospace; color: #b00020; font-weight: bold;")
        status_layout.addWidget(self.lbl_origin)

        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(220)
        self.progress_bar.setVisible(False)
        status_layout.addWidget(self.progress_bar)
        main_layout.addLayout(status_layout)

        # --- 2x3 Projection Grid ---
        grid_widget = QWidget()
        grid_layout = QGridLayout(grid_widget)
        grid_layout.setSpacing(12)

        positions = [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2)]
        for (view_name, _), (row, col) in zip(VIEWS.items(), positions):
            box = QGroupBox(view_name)
            box.setStyleSheet("QGroupBox { font-weight: bold; }")
            box_layout = QVBoxLayout(box)

            img_label = ClickablePreviewLabel(view_name)
            img_label.setText("No Preview")
            img_label.setAlignment(Qt.AlignCenter)
            img_label.setStyleSheet("background-color: white; border: 1px solid #cccccc;")
            img_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            img_label.setMinimumSize(240, 210)
            img_label.clicked_at.connect(self.on_preview_clicked)
            box_layout.addWidget(img_label)

            btn_copy = DraggableBlockButton(
                "Drag to DraftSight (or Click for Cmd)",
                prepare_dxf_callback=lambda vn=view_name: self._prepare_view_block_dxf(vn)
            )
            btn_copy.setEnabled(False)
            btn_copy.clicked.connect(lambda _, vn=view_name: self.copy_single_view_block(vn))
            box_layout.addWidget(btn_copy)

            grid_layout.addWidget(box, row, col)
            self.view_labels[view_name] = img_label
            self.copy_buttons[view_name] = btn_copy

        main_layout.addWidget(grid_widget, stretch=1)

    def _create_angle_spinbox(self):
        spin = QDoubleSpinBox()
        spin.setRange(-360.0, 360.0)
        spin.setSingleStep(15.0)
        spin.setDecimals(1)
        spin.setValue(0.0)
        spin.setMinimumWidth(75)
        return spin

    def _nudge_angle(self, spinbox, delta):
        new_val = (spinbox.value() + delta) % 360.0
        if new_val > 180.0:
            new_val -= 360.0
        spinbox.setValue(new_val)
        self.apply_rotation()

    def _get_rotation_tuple(self):
        return (self.spin_rx.value(), self.spin_ry.value(), self.spin_rz.value())

    def _get_selected_dxf_units(self):
        return DXF_UNITS[self.cmb_units.currentText()]

    def open_step_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select STEP File",
            "",
            "STEP Files (*.stp *.step *.STP *.STEP);;All Files (*)"
        )
        if not path:
            return

        self.current_file = path
        self.base_shape = None
        self.spin_rx.setValue(0.0)
        self.spin_ry.setValue(0.0)
        self.spin_rz.setValue(0.0)

        default_prefix = os.path.splitext(os.path.basename(path))[0]
        self.txt_save_prefix.setText(default_prefix)

        self._run_projection_worker(step_path=path, base_shape=None)

    def apply_rotation(self):
        if self.base_shape is None:
            return
        self._run_projection_worker(step_path=None, base_shape=self.base_shape)

    def reset_rotation(self):
        self.spin_rx.setValue(0.0)
        self.spin_ry.setValue(0.0)
        self.spin_rz.setValue(0.0)
        self.apply_rotation()

    def _run_projection_worker(self, step_path=None, base_shape=None):
        self.set_controls_enabled(False)
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)

        self.worker = ProjectionWorker(
            step_path=step_path,
            base_shape=base_shape,
            rotation_deg=self._get_rotation_tuple()
        )
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(self.on_finished)
        self.worker.error.connect(self.on_error)
        self.worker.start()

    def on_progress(self, val, text):
        self.progress_bar.setValue(val)
        self.lbl_status.setText(text)

    def on_finished(self, base_shape, results, default_origin_3d):
        self.base_shape = base_shape
        self.raw_projection_data = results
        self.default_origin_3d = default_origin_3d
        self.current_origin_3d = default_origin_3d.copy()

        self.progress_bar.setVisible(False)
        self.set_controls_enabled(True)

        rx, ry, rz = self._get_rotation_tuple()
        self.lbl_status.setText(
            f"Loaded: {os.path.basename(self.current_file)} | "
            f"Rotation: ({rx:.1f}°, {ry:.1f}°, {rz:.1f}°) | Origin: Bottom (-Z) Center."
        )
        self.recompute_shifted_projections()

    def on_error(self, msg):
        self.progress_bar.setVisible(False)
        self.set_controls_enabled(True)
        self.lbl_status.setText("Error processing file.")
        QMessageBox.critical(self, "STEP Processing Error", msg)

    def set_controls_enabled(self, enabled):
        self.btn_load.setEnabled(enabled)
        has_data = enabled and bool(self.raw_projection_data)
        self.rot_group.setEnabled(has_data)
        self.btn_pick_origin.setEnabled(has_data)
        self.btn_reset_origin.setEnabled(has_data)
        self.txt_save_prefix.setEnabled(has_data)
        self.btn_save_dxf.setEnabled(has_data)
        self.btn_save_combined_dxf.setEnabled(has_data)
        self.btn_save_png.setEnabled(has_data)
        for btn in self.copy_buttons.values():
            btn.setEnabled(has_data)

    def toggle_pick_origin_mode(self, checked):
        self.selecting_origin_mode = checked
        cursor = Qt.CrossCursor if checked else Qt.ArrowCursor
        for lbl in self.view_labels.values():
            lbl.setCursor(cursor)
        if checked:
            self.lbl_status.setText(
                "CLICK ON ANY VIEW PREVIEW to set the new Bottom / Origin (0, 0) point..."
            )
            self.btn_pick_origin.setStyleSheet("font-weight: bold; background-color: #ffe0e0;")
        else:
            self.lbl_status.setText("Origin selection mode exited.")
            self.btn_pick_origin.setStyleSheet("")

    def reset_to_default_origin(self):
        self.current_origin_3d = self.default_origin_3d.copy()
        if self.btn_pick_origin.isChecked():
            self.btn_pick_origin.setChecked(False)
            self.toggle_pick_origin_mode(False)
        self.lbl_status.setText("Origin reset to default Bottom (-Z) Center.")
        self.recompute_shifted_projections()

    def on_preview_clicked(self, view_name, rel_x, rel_y):
        """Converts a screen click inside a projection preview into an updated 3D origin."""
        if not self.selecting_origin_mode or view_name not in self.view_plot_bounds:
            return

        (xmin, xmax), (ymin, ymax) = self.view_plot_bounds[view_name]
        nx = np.clip((rel_x - 0.05) / 0.90, 0.0, 1.0)
        ny = np.clip((rel_y - 0.12) / 0.83, 0.0, 1.0)

        clicked_u = xmin + nx * (xmax - xmin)
        clicked_v = ymax - ny * (ymax - ymin)

        view_dir, x_dir = VIEWS[view_name]
        ax2 = gp_Ax2(gp_Pnt(0, 0, 0), view_dir, x_dir)
        vx = ax2.XDirection()
        vy = ax2.YDirection()

        delta_3d = (
            clicked_u * np.array([vx.X(), vx.Y(), vx.Z()])
            - clicked_v * np.array([vy.X(), vy.Y(), vy.Z()])
        )
        self.current_origin_3d = self.current_origin_3d + delta_3d

        self.btn_pick_origin.setChecked(False)
        self.toggle_pick_origin_mode(False)
        self.lbl_status.setText(f"Updated origin from {view_name} click.")
        self.recompute_shifted_projections()

    def recompute_shifted_projections(self):
        if not self.raw_projection_data:
            return

        ox, oy, oz = self.current_origin_3d
        self.lbl_origin.setText(f"3D Origin: ({ox:.2f}, {oy:.2f}, {oz:.2f})")

        self.shifted_projection_data = {}
        for view_name, (vis, hid) in self.raw_projection_data.items():
            v_dir, x_dir = VIEWS[view_name]
            origin_2d = project_3d_point_to_view(self.current_origin_3d, v_dir, x_dir)
            self.shifted_projection_data[view_name] = (
                shift_lines_to_origin(vis, origin_2d),
                shift_lines_to_origin(hid, origin_2d),
            )

        self.refresh_previews()

    def refresh_previews(self):
        if not self.shifted_projection_data:
            return
        show_hidden = self.chk_hidden.isChecked()
        for view_name, (vis, hid) in self.shifted_projection_data.items():
            fig, bounds = render_view_figure(view_name, vis, hid, show_hidden=show_hidden, dpi=130)
            self.view_plot_bounds[view_name] = bounds
            pixmap = figure_to_qpixmap(fig)
            lbl = self.view_labels[view_name]
            scaled = pixmap.scaled(lbl.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            lbl.setPixmap(scaled)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh_previews()

    def _get_clean_save_prefix(self):
        prefix = self.txt_save_prefix.text().strip()
        if not prefix and self.current_file:
            prefix = os.path.splitext(os.path.basename(self.current_file))[0]
        return prefix or "projection"

    def _prepare_view_block_dxf(self, view_name):
        vis, hid = self.shifted_projection_data[view_name]
        prefix = self._get_clean_save_prefix()
        include_hidden = self.chk_hidden.isChecked()
        insunits, measurement = self._get_selected_dxf_units()
        return prepare_view_dxf_for_draftsight(
            view_name, prefix, vis, hid,
            include_hidden=include_hidden,
            insunits=insunits,
            measurement=measurement
        )

    def copy_single_view_block(self, view_name):
        if view_name not in self.shifted_projection_data:
            return
        block_name, _ = self._prepare_view_block_dxf(view_name)
        self.lbl_status.setText(
            f"Copied '{block_name}' command! Click DraftSight's Command Window (bottom) & press Ctrl+V "
            f"(auto-sets scale=1, rotation=0)."
        )

    def save_all_dxfs(self):
        """Saves 6 separate DXF files using the chosen Save File Prefix and DXF units."""
        if not self.shifted_projection_data:
            return
        out_dir = QFileDialog.getExistingDirectory(self, "Select Output Folder for DXF Files")
        if not out_dir:
            return

        prefix = self._get_clean_save_prefix()
        include_hidden = self.chk_hidden.isChecked()
        insunits, measurement = self._get_selected_dxf_units()
        saved_files = []

        for view_name, (vis, hid) in self.shifted_projection_data.items():
            clean_view = view_name.split(" ")[0].lower()
            filename = f"{prefix}_{clean_view}.dxf"
            out_path = os.path.join(out_dir, filename)
            export_view_to_dxf(
                out_path, vis, hid,
                include_hidden=include_hidden,
                insunits=insunits,
                measurement=measurement
            )
            saved_files.append(filename)

        QMessageBox.information(
            self,
            "DXF Export Complete",
            f"Saved 6 DXF files ({self.cmb_units.currentText()}) to:\n{out_dir}\n\n" + "\n".join(saved_files)
        )

    def save_combined_dxf(self):
        """Saves all 6 views arranged in a 2x3 grid inside a single DXF file."""
        if not self.shifted_projection_data:
            return
        prefix = self._get_clean_save_prefix()
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Combined 6-View DXF",
            f"{prefix}_6views.dxf",
            "DXF Drawing (*.dxf)"
        )
        if not out_path:
            return

        include_hidden = self.chk_hidden.isChecked()
        insunits, measurement = self._get_selected_dxf_units()
        doc = create_configured_dxf(insunits=insunits, measurement=measurement)
        msp = doc.modelspace()
        doc.layers.add(name="LABELS", color=3, linetype="CONTINUOUS")

        max_span = 10.0
        for view_name, (vis, hid) in self.shifted_projection_data.items():
            all_pts = [p for line in (vis + hid) for p in line]
            if all_pts:
                arr = np.array(all_pts)
                span = max(arr.max(axis=0) - arr.min(axis=0))
                max_span = max(max_span, span)

        spacing = max_span * 1.4
        positions = [(0, 1), (1, 1), (2, 1), (0, 0), (1, 0), (2, 0)]

        for (view_name, (vis, hid)), (col, row) in zip(self.shifted_projection_data.items(), positions):
            offset = np.array([col * spacing, row * spacing])

            for pts in vis:
                if len(pts) >= 2:
                    msp.add_lwpolyline((pts + offset).tolist(), dxfattribs={"layer": "VISIBLE"})

            if include_hidden:
                for pts in hid:
                    if len(pts) >= 2:
                        msp.add_lwpolyline((pts + offset).tolist(), dxfattribs={"layer": "HIDDEN"})

            label_pos = (col * spacing, row * spacing - max_span * 0.65)
            msp.add_text(
                view_name,
                dxfattribs={"layer": "LABELS", "height": max_span * 0.05}
            ).set_placement(label_pos)

        doc.saveas(out_path)
        QMessageBox.information(self, "Saved", f"Combined 6-view DXF saved to:\n{out_path}")

    def save_all_images(self, ext="png"):
        if not self.shifted_projection_data:
            return
        out_dir = QFileDialog.getExistingDirectory(self, "Select Output Folder")
        if not out_dir:
            return

        prefix = self._get_clean_save_prefix()
        show_hidden = self.chk_hidden.isChecked()

        for view_name, (vis, hid) in self.shifted_projection_data.items():
            clean_view = view_name.split(" ")[0].lower()
            out_path = os.path.join(out_dir, f"{prefix}_{clean_view}.{ext}")
            fig, _ = render_view_figure(view_name, vis, hid, show_hidden=show_hidden, dpi=300)
            fig.savefig(out_path, format=ext, bbox_inches="tight", facecolor="white")
            plt.close(fig)

        QMessageBox.information(self, "Export Complete", f"Saved 6 {ext.upper()} files to:\n{out_dir}")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = StepProjectorApp()
    window.show()
    sys.exit(app.exec_())