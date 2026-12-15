from PyQt5.QtCore import QPointF
from ui.cad_canvas import HarnessCADCanvas, NodeGraphicsItem, JunctionGraphicsItem, BundleGraphicsItem


class FormboardCADCanvas(HarnessCADCanvas):
    """1:1 Formboard / Nailboard view reading formboard_position_2d from HarnessProjectModel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        # Example: enable orthogonal snap by default on a 1:1 nailboard
        self.ortho_snap = True

    def load_topology(self, current_project):
        """Loads nodes using formboard_position_2d while sharing bundles, lengths, and fixtures."""
        self.current_project = current_project
        self.scene.clear()
        self.node_items.clear()
        self.bundle_items.clear()
        self.wire_items.clear()
        self.table_items.clear()

        data = current_project.data
        node_map = {n["node_id"]: n for n in data.get("nodes", [])}

        # 1. Place connectors & junctions at formboard_position_2d
        for node in data.get("nodes", []):
            fb_pos = node.get("formboard_position_2d") or node.get("position_2d", {"x": 0, "y": 0})
            x, y = fb_pos["x"], fb_pos["y"]
            n_id = node["node_id"]
            label_str = f"{node.get('ref_designator')}\n{node.get('part_number')}"

            if node.get("is_junction", False):
                item = JunctionGraphicsItem(n_id, x, y, 45, label_str, self)
            else:
                item = NodeGraphicsItem(n_id, x, y, 90, 60, label_str, self)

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