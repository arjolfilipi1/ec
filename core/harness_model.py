import json
import math
import copy
from collections import deque
from typing import List, Dict, Optional,Tuple, Any
import uuid
class HarnessProjectModel:
    """Manages the hierarchical in-memory representation of a harness project,
    supporting dual coordinates, composite cables, coverings, and topology routing."""
    VALID_ORIENTATIONS = ("front", "left", "right", "up", "down")
    DEFAULT_TOLERANCE_TABLE = [
        {"index": 0, "min": 0.0, "max": 100.0, "upper": 3.0, "lower": 3.0},
        {"index": 1, "min": 100.0, "max": 9999.0, "upper": 5.0, "lower": 5.0}
        ]
    def __init__(self, project_data: Optional[dict] = None):
        if project_data:
            self.data = project_data
            if not isinstance(self.data.get("tolerances"), list):
                self.data["tolerances"] = copy.deepcopy(self.DEFAULT_TOLERANCE_TABLE)
            self.data.setdefault("reference_pdf", None)
        else:
            self.data = {
                "project_id": "",
                "project_name": "New Harness Project",
                "revision": "A",
                "units": "MM_AWG",
                "tolerances": copy.deepcopy(self.DEFAULT_TOLERANCE_TABLE),
                "reference_pdf": None,
                "nodes": [],
                "bundles": [],
                "twisted_pairs": [],
                "wires": [],
                "cables": []
            }

    @property
    def project_id(self) -> str:
        return self.data.get("project_id", "")

    @property
    def project_name(self) -> str:
        return self.data.get("project_name", "")

    def add_node(
        self,
        node_id: str,
        part_number: str,
        ref_designator: str,
        x: float,
        y: float,
        fb_x: float = 0.0,
        fb_y: float = 0.0,
        pins: Optional[List[dict]] = None,
        is_junction: bool = False,
        dxf_path: str = "",
        dxf_scale: float = 1.0,
        rotation: float = 0.0,
        auto_rotate: bool = True,
        table_offset_x: float = 50.0,
        table_offset_y: float = -40.0,
    ) -> dict:
        """Adds a connector or splice junction node with persistent symbol, rotation, and table layout fields."""
        node = {
            "node_id": node_id,
            "part_number": part_number,
            "ref_designator": ref_designator,
            "is_junction": bool(is_junction),
            "position_2d": {"x": float(x), "y": float(y)},
            "position_fb": {"x": float(fb_x), "y": float(fb_y)},
            "dxf_path": str(dxf_path or ""),
            "dxf_scale": float(dxf_scale),
            "rotation": float(rotation),
            "auto_rotate": bool(auto_rotate),
            "table_config": {
                "visible": not bool(is_junction),
                "offset_2d": {"x": float(table_offset_x), "y": float(table_offset_y)},
            },
            "pins": pins if pins is not None else [],
        }
        self.data.setdefault("nodes", []).append(node)
        return node

    def get_node(self, node_id: str) -> Optional[dict]:
        for node in self.data.get("nodes", []):
            if node.get("node_id") == node_id:
                return node
        return None

    def set_node_dxf(self, node_id: str, dxf_path: str, dxf_scale: float = 1.0) -> bool:
        """Sets or clears the DXF symbol path and scale multiplier on a connector node."""
        node = self.get_node(node_id)
        if not node or node.get("is_junction", False):
            return False
        node["dxf_path"] = str(dxf_path or "")
        node["dxf_scale"] = float(dxf_scale)
        return True

    def set_node_rotation(self, node_id: str, rotation: float, auto_rotate: Optional[bool] = None) -> bool:
        """Persists a connector's rotation angle (and optionally toggles auto-orientation to bundle)."""
        node = self.get_node(node_id)
        if not node or node.get("is_junction", False):
            return False
        node["rotation"] = round(float(rotation) % 360.0, 2)
        if auto_rotate is not None:
            node["auto_rotate"] = bool(auto_rotate)
        return True

    def set_node_table_offset(self, node_id: str, offset_x: float, offset_y: float) -> bool:
        """Persists a connector pinout table's 2D offset relative to its parent connector."""
        node = self.get_node(node_id)
        if not node:
            return False
        cfg = node.setdefault("table_config", {"visible": True, "offset_2d": {"x": 50.0, "y": -40.0}})
        cfg["offset_2d"] = {"x": round(float(offset_x), 1), "y": round(float(offset_y), 1)}
        return True

    def update_node_position(self, node_id: str, x: float, y: float, is_formboard: bool = False):
        """Updates either the drawing position or the 1:1 formboard position of a node."""
        for node in self.data.get("nodes", []):
            if node["node_id"] == node_id:
                key = "position_fb" if is_formboard else "position_2d"
                node[key]["x"] = x
                node[key]["y"] = y
                break

    def add_bundle(
        self,
        bundle_id: str,
        start_node_id: str,
        end_node_id: str,
        length_mm: float = 0.0,
        coverings: Optional[list] = None,
        fixtures: Optional[list] = None
    ):
        """Adds a physical bundle segment with support for protective coverings and point fixtures."""
        bundle = {
            "bundle_id": bundle_id,
            "start_node_id": start_node_id,
            "end_node_id": end_node_id,
            "length_mm": length_mm,
            "coverings": coverings or [],
            "fixtures": fixtures or []
        }
        self.data["bundles"].append(bundle)
        return bundle
    def _split_fixtures(
        self,
        fixtures: List[dict],
        start_node_id: str,
        end_node_id: str,
        mid_node_id: str,
        len_1: float,
        len_2: float
    ) -> Tuple[List[dict], List[dict]]:
        """Partitions and re-anchors bundle fixtures when a bundle is split at mid_node_id."""
        fix_1: List[dict] = []
        fix_2: List[dict] = []

        for fx in fixtures:
            f_copy = copy.deepcopy(fx)
            anchor = f_copy.get("anchor_node_id")
            offset = f_copy.get("offset_mm", 0.0)

            if anchor == start_node_id:
                if offset <= len_1:
                    fix_1.append(f_copy)
                else:
                    f_copy["anchor_node_id"] = mid_node_id
                    f_copy["offset_mm"] = round(offset - len_1, 1)
                    fix_2.append(f_copy)
            elif anchor == end_node_id:
                if offset <= len_2:
                    fix_2.append(f_copy)
                else:
                    f_copy["anchor_node_id"] = mid_node_id
                    f_copy["offset_mm"] = round(offset - len_2, 1)
                    fix_1.append(f_copy)
            else:
                # Fallback if anchor was unrecognized: default to first segment
                fix_1.append(f_copy)

        return fix_1, fix_2
    def add_bundle_fixture(
        self,
        bundle_id: str,
        fixture_id: str,
        part_number: str,
        anchor_node_id: str,
        offset_mm: float,
        tol_plus_mm: float = 2.0,
        tol_minus_mm: float = 2.0,
        fixture_type: str = "CLIP",
        orientation: str = "front",
        is_reference: bool = False
    ) -> dict:
        """Attaches a dimensioned fixture (clip, grommet, tie, label) anchored to one end of a bundle."""
        bundle = next((b for b in self.data.get("bundles", []) if b["bundle_id"] == bundle_id), None)
        if not bundle:
            raise ValueError(f"Bundle '{bundle_id}' does not exist.")

        if anchor_node_id not in (bundle["start_node_id"], bundle["end_node_id"]):
            raise ValueError(
                f"anchor_node_id '{anchor_node_id}' must be either start_node_id "
                f"('{bundle['start_node_id']}') or end_node_id ('{bundle['end_node_id']}')."
            )

        norm_orientation = orientation.lower().strip() if orientation else "front"
        if norm_orientation not in self.VALID_ORIENTATIONS:
            raise ValueError(
                f"Invalid orientation '{orientation}'. Must be one of {self.VALID_ORIENTATIONS}."
            )

        fixture = {
            "fixture_id": fixture_id,
            "fixture_type": fixture_type.upper().strip(),
            "part_number": part_number,
            "anchor_node_id": anchor_node_id,
            "offset_mm": float(offset_mm),
            "tol_plus_mm": float(tol_plus_mm),
            "tol_minus_mm": float(tol_minus_mm),
            "orientation": norm_orientation,
            "is_reference": bool(is_reference)
        }
        bundle.setdefault("fixtures", []).append(fixture)
        return fixture

    def remove_bundle_fixture(self, bundle_id: str, fixture_id: str) -> bool:
        """Removes a fixture by ID from a bundle."""
        bundle = next((b for b in self.data.get("bundles", []) if b["bundle_id"] == bundle_id), None)
        if not bundle:
            return False

        orig_len = len(bundle.get("fixtures", []))
        bundle["fixtures"] = [f for f in bundle.get("fixtures", []) if f.get("fixture_id") != fixture_id]
        return len(bundle["fixtures"]) < orig_len
    def add_cable(self, cable_id: str, signal_name: str, part_number: str, 
                  cable_type: str, endpoints: List[dict], routed_bundle_ids: List[str], 
                  conductors: List[dict], has_shield: bool = True, drain_wire_connected: bool = True):
        """Adds a composite cable (twisted pair / shielded) routed through bundles[cite: 1]."""
        cable = {
            "cable_id": cable_id,
            "signal_name": signal_name,
            "part_number": part_number,
            "cable_type": cable_type, # e.g., "TWISTED_PAIR", "SHIELDED_MULTI_CORE"
            "endpoints": endpoints,
            "routed_bundle_ids": routed_bundle_ids,
            "has_shield": has_shield,
            "drain_wire_connected": drain_wire_connected,
            "conductors": conductors # List of inner wires/cores
        }
        self.data.setdefault("cables", []).append(cable)
    def add_wire(self, wire_id: str, signal_name: str, gauge: float, color: str, stripe_color: str = "", endpoints: Optional[list] = None, outer_diameter_mm: float = 1.6):
        """Adds an electrical wire with gauge, diameter, color properties, and endpoints."""
        wire = {
            "wire_id": wire_id,
            "signal_name": signal_name,
            "gauge": gauge,
            "color": color,
            "stripe_color": stripe_color,
            "outer_diameter_mm": outer_diameter_mm,
            "wire_part_number": f"WIRE-{gauge}-{color}",
            "endpoints": endpoints or [],
            "extra_length_mm": 0.0
        }
        self.data["wires"].append(wire)
    def add_wire_object(self, wire_data: dict):
        """Adds a single-core electrical conductor."""
        self.data["wires"].append(wire_data)

    def remove_wire(self, wire_id: str):
        self.data["wires"] = [w for w in self.data["wires"] if w["wire_id"] != wire_id]

        # Dissolve any twisted pair that referenced the deleted wire
        surviving_pairs = []
        orphaned_partner_ids = set()
        for tp in self.data.get("twisted_pairs", []):
            if wire_id in tp.get("wire_ids", []):
                orphaned_partner_ids.update(wid for wid in tp["wire_ids"] if wid != wire_id)
            else:
                surviving_pairs.append(tp)

        self.data["twisted_pairs"] = surviving_pairs
        for w in self.data.get("wires", []):
            if w["wire_id"] in orphaned_partner_ids:
                w.pop("twisted_pair_id", None)

    def remove_node(self, node_id: str):
        """Removes a node, cascading deletions to connected bundles and orphaned wires."""
        # 1. Remove the node itself
        self.data["nodes"] = [n for n in self.data["nodes"] if n["node_id"] != node_id]
        
        # 2. Identify and remove connected bundles
        removed_bundles = []
        active_bundles = []
        for b in self.data["bundles"]:
            if b["start_node_id"] == node_id or b["end_node_id"] == node_id:
                removed_bundles.append(b["bundle_id"])
            else:
                active_bundles.append(b)
        self.data["bundles"] = active_bundles

        # 3. Clean up wires whose endpoints or routed paths touch the removed elements
        active_wires = []
        for w in self.data["wires"]:
            has_ep = any(ep.get("node_id") == node_id for ep in w.get("endpoints", []))
            traverses_rem = any(b_id in removed_bundles for b_id in w.get("routed_bundle_ids", []))
            if not has_ep and not traverses_rem:
                active_wires.append(w)
        self.data["wires"] = active_wires

    def find_bundle_path(self, start_node_id: str, end_node_id: str) -> list:
        """Finds the ordered sequence of bundle IDs connecting two nodes via BFS."""
        if start_node_id == end_node_id:
            return []

        graph = {}
        for bundle in self.data.get("bundles", []):
            b_id = bundle["bundle_id"]
            u = bundle["start_node_id"]
            v = bundle["end_node_id"]
            graph.setdefault(u, []).append((v, b_id))
            graph.setdefault(v, []).append((u, b_id))

        if start_node_id not in graph or end_node_id not in graph:
            return []

        queue = deque([(start_node_id, [])])
        visited = {start_node_id}

        while queue:
            current_node, path = queue.popleft()
            if current_node == end_node_id:
                return path

            for neighbor, bundle_id in graph.get(current_node, []):
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, path + [bundle_id]))

        return []

    def find_nearest_bundle_segment(self, node_id: str) -> Optional[dict]:
        """Finds the nearest physical bundle trunk segment for trunk-snapping branches."""
        target_node = next((n for n in self.data.get("nodes", []) if n["node_id"] == node_id), None)
        if not target_node:
            return None

        p_pos = target_node.get("position_2d", {"x": 0, "y": 0})
        px, py = p_pos["x"], p_pos["y"]
        node_map = {n["node_id"]: n for n in self.data.get("nodes", [])}
        nearest_data = None
        min_dist = float('inf')

        for bundle in self.data.get("bundles", []):
            start_n = node_map.get(bundle["start_node_id"])
            end_n = node_map.get(bundle["end_node_id"])
            if not start_n or not end_n:
                continue

            a = start_n.get("position_2d", {"x": 0, "y": 0})
            b = end_n.get("position_2d", {"x": 0, "y": 0})
            ax, ay = a["x"], a["y"]
            bx, by = b["x"], b["y"]

            ab_x, ab_y = bx - ax, by - ay
            ap_x, ap_y = px - ax, py - ay
            ab_len_sq = ab_x**2 + ab_y**2

            if ab_len_sq == 0:
                continue

            t = max(0.0, min(1.0, (ap_x * ab_x + ap_y * ab_y) / ab_len_sq))
            cx, cy = ax + t * ab_x, ay + t * ab_y
            dist = math.sqrt((px - cx)**2 + (py - cy)**2)

            if dist < min_dist:
                min_dist = dist
                nearest_data = {
                    "bundle": bundle,
                    "projection": {"x": round(cx, 1), "y": round(cy, 1)},
                    "distance": dist
                }

        return nearest_data

    def break_bundle(self, bundle_id: str, junction_ref: str, junction_x: float, junction_y: float) -> Optional[str]:
        """Inserts a Z-junction node, splitting an existing bundle proportionally while preserving coverings."""
        bundle_to_break = next((b for b in self.data.get("bundles", []) if b["bundle_id"] == bundle_id), None)
        if not bundle_to_break:
            return None

        start_node_id = bundle_to_break["start_node_id"]
        end_node_id = bundle_to_break["end_node_id"]
        total_length = bundle_to_break.get("length_mm", 0.0)
        original_coverings = bundle_to_break.get("coverings", [])

        # Compute exact proportional split ratio along the bundle
        t = self._compute_split_ratio(start_node_id, end_node_id, junction_x, junction_y)
        len_1 = round(total_length * t, 1)
        len_2 = round(total_length - len_1, 1)
        cov_1, cov_2 = self._split_coverings(original_coverings, t)

        junction_node_id = (
            f"node_z_{uuid.uuid4().hex[:4].upper()}"
            if not junction_ref.lower().startswith("node_")
            else junction_ref
        )

        self.add_node(
            node_id=junction_node_id,
            part_number="SPLICE-Z-JUNCTION",
            ref_designator=junction_ref,
            x=junction_x,
            y=junction_y,
            fb_x=junction_x,
            fb_y=junction_y,
            pins=[],
            is_junction=True
        )

        self.data["bundles"] = [b for b in self.data["bundles"] if b["bundle_id"] != bundle_id]

        b1_id = f"BUN-{uuid.uuid4().hex[:4].upper()}"
        b2_id = f"BUN-{uuid.uuid4().hex[:4].upper()}"
        original_fixtures = bundle_to_break.get("fixtures", [])
        fix_1, fix_2 = self._split_fixtures(
            original_fixtures, start_node_id, end_node_id, junction_node_id, len_1, len_2
        )
        self.add_bundle(b1_id, start_node_id, junction_node_id, len_1, coverings=cov_1, fixtures=fix_1)
        self.add_bundle(b2_id, junction_node_id, end_node_id, len_2, coverings=cov_2, fixtures=fix_2)
        

        # Update routed paths for wires and cables, respecting traversal direction
        for collection_key in ("wires", "cables"):
            for item in self.data.get(collection_key, []):
                routed = item.get("routed_bundle_ids", [])
                if bundle_id in routed:
                    idx = routed.index(bundle_id)
                    # Determine traversal direction to order [b1_id, b2_id] vs [b2_id, b1_id]
                    is_reversed = False
                    if idx > 0:
                        prev_b = next((b for b in self.data["bundles"] if b["bundle_id"] == routed[idx - 1]), None)
                        if prev_b and end_node_id in (prev_b["start_node_id"], prev_b["end_node_id"]):
                            is_reversed = True
                    elif len(routed) > idx + 1:
                        next_b = next((b for b in self.data["bundles"] if b["bundle_id"] == routed[idx + 1]), None)
                        if next_b and start_node_id in (next_b["start_node_id"], next_b["end_node_id"]):
                            is_reversed = True
                    else:
                        # Single-bundle route: check first endpoint node
                        eps = item.get("endpoints", [])
                        if eps and eps[0].get("node_id") == end_node_id:
                            is_reversed = True

                    routed[idx:idx + 1] = [b2_id, b1_id] if is_reversed else [b1_id, b2_id]

        return junction_node_id

    def calculate_wire_length(self, wire_id: str) -> float:
        """Calculates total wire cut length including bundle lengths, twist take-up, and insertion depths."""
        wire = next((w for w in self.data["wires"] if w["wire_id"] == wire_id), None)
        if not wire:
            return 0.0

        bundle_map = {b["bundle_id"]: b["length_mm"] for b in self.data["bundles"]}
        total_bundle_length = sum(bundle_map.get(b_id, 0.0) for b_id in wire.get("routed_bundle_ids", []))
        extra_length = wire.get("extra_length_mm", 0.0)

        # Apply twist take-up allowance if this wire belongs to a twisted pair
        pair_id = wire.get("twisted_pair_id")
        if pair_id:
            pair = next((tp for tp in self.data.get("twisted_pairs", []) if tp["pair_id"] == pair_id), None)
            if pair:
                untwisted = pair.get("untwisted_start_mm", 0.0) + pair.get("untwisted_end_mm", 0.0)
                twisted_run = max(0.0, total_bundle_length - untwisted)
                takeup_factor = pair.get("twist_takeup_factor", 1.03)
                total_bundle_length = untwisted + (twisted_run * takeup_factor)

        insertion_depth_total = 0.0
        node_map = {n["node_id"]: n for n in self.data.get("nodes", [])}

        for ep in wire.get("endpoints", []):
            node = node_map.get(ep.get("node_id"))
            if node:
                for pin in node.get("pins", []):
                    if pin.get("cavity_id") == ep.get("cavity_id"):
                        insertion_depth_total += pin.get("insertion_depth_mm", 0.0)

        return round(total_bundle_length + insertion_depth_total + extra_length, 1)

    def to_json(self) -> str:
        return json.dumps(self.data, indent=2)
    def merge_nodes(self, source_id: str, target_id: str):
        """Merges source_id into target_id, collapsing self-loops and recalculating affected wire/cable routes."""
        if source_id == target_id:
            return

        # 1. Re-route bundles connected to source_id -> target_id
        collapsed_bundle_ids = set()
        surviving_bundles = []

        for b in self.data.get("bundles", []):
            if b["start_node_id"] == source_id:
                b["start_node_id"] = target_id
            if b["end_node_id"] == source_id:
                b["end_node_id"] = target_id
            for fx in b.get("fixtures", []):
                if fx.get("anchor_node_id") == source_id:
                    fx["anchor_node_id"] = target_id
            # If a bundle bridged source_id and target_id, it is now a zero-length collapsed edge
            if b["start_node_id"] == b["end_node_id"]:
                collapsed_bundle_ids.add(b["bundle_id"])
            else:
                surviving_bundles.append(b)

        self.data["bundles"] = surviving_bundles

        # 2. Update endpoints and repair routed_bundle_ids on wires and cables
        for collection_key in ("wires", "cables"):
            for item in self.data.get(collection_key, []):
                endpoints = item.get("endpoints", [])
                touched_merge = any(ep.get("node_id") in (source_id, target_id) for ep in endpoints)

                for ep in endpoints:
                    if ep.get("node_id") == source_id:
                        ep["node_id"] = target_id

                routed = item.get("routed_bundle_ids", [])
                if not routed:
                    continue

                had_collapsed = any(bid in collapsed_bundle_ids for bid in routed)
                if had_collapsed:
                    # Strip collapsed bundle IDs
                    item["routed_bundle_ids"] = [bid for bid in routed if bid not in collapsed_bundle_ids]

                # If endpoints changed or a bridge bundle collapsed, verify path continuity and re-route if needed
                if (touched_merge or had_collapsed) and len(endpoints) >= 2:
                    ep_a = endpoints[0].get("node_id")
                    ep_b = endpoints[-1].get("node_id")
                    if ep_a and ep_b:
                        if ep_a == ep_b:
                            # Both endpoints collapsed onto the same node
                            item["routed_bundle_ids"] = []
                        elif not item["routed_bundle_ids"]:
                            # Recompute shortest topological path if route became empty
                            item["routed_bundle_ids"] = self.find_bundle_path(ep_a, ep_b)
    def _compute_split_ratio(self, start_node_id: str, end_node_id: str, split_x: float, split_y: float) -> float:
        """Computes the normalized projection ratio t in [0.0, 1.0] of (split_x, split_y) along a bundle."""
        node_map = {n["node_id"]: n for n in self.data.get("nodes", [])}
        start_n = node_map.get(start_node_id)
        end_n = node_map.get(end_node_id)
        if not start_n or not end_n:
            return 0.5

        ax = start_n.get("position_2d", {}).get("x", 0.0)
        ay = start_n.get("position_2d", {}).get("y", 0.0)
        bx = end_n.get("position_2d", {}).get("x", 0.0)
        by = end_n.get("position_2d", {}).get("y", 0.0)

        ab_x, ab_y = bx - ax, by - ay
        ab_len_sq = ab_x ** 2 + ab_y ** 2
        if ab_len_sq == 0:
            return 0.5

        t = ((split_x - ax) * ab_x + (split_y - ay) * ab_y) / ab_len_sq
        return max(0.0, min(1.0, t))

    def _split_coverings(self, coverings: List[dict], t: float) -> Tuple[List[dict], List[dict]]:
        """Splits and re-normalizes bundle coverings at ratio t into (first_half, second_half)."""
        cov_1: List[dict] = []
        cov_2: List[dict] = []

        for cov in coverings:
            s = cov.get("start_ratio", 0.0)
            e = cov.get("end_ratio", 1.0)

            # Overlap with first sub-segment [0.0, t]
            if t > 0.0 and s < t:
                c1 = copy.deepcopy(cov)
                c1["start_ratio"] = round(s / t, 4)
                c1["end_ratio"] = round(min(e, t) / t, 4)
                if c1["end_ratio"] > c1["start_ratio"]:
                    cov_1.append(c1)

            # Overlap with second sub-segment [t, 1.0]
            if t < 1.0 and e > t:
                c2 = copy.deepcopy(cov)
                c2["start_ratio"] = round((max(s, t) - t) / (1.0 - t), 4)
                c2["end_ratio"] = round((e - t) / (1.0 - t), 4)
                if c2["end_ratio"] > c2["start_ratio"]:
                    cov_2.append(c2)

        return cov_1, cov_2
    def merge_node_into_bundle(self, node_id: str, bundle_id: str, drop_x: float, drop_y: float):
        """Snaps an existing node onto a bundle segment, splitting length and coverings proportionally."""
        bundle_to_break = next((b for b in self.data.get("bundles", []) if b["bundle_id"] == bundle_id), None)
        if not bundle_to_break:
            return

        start_node_id = bundle_to_break["start_node_id"]
        end_node_id = bundle_to_break["end_node_id"]

        # Guard against snapping a bundle's own endpoint onto itself
        if node_id in (start_node_id, end_node_id):
            return

        total_length = bundle_to_break.get("length_mm", 0.0)
        original_coverings = bundle_to_break.get("coverings", [])

        # Compute split ratio before moving the node
        t = self._compute_split_ratio(start_node_id, end_node_id, drop_x, drop_y)
        len_1 = round(total_length * t, 1)
        len_2 = round(total_length - len_1, 1)
        cov_1, cov_2 = self._split_coverings(original_coverings, t)

        # Update node position to the projection point
        self.update_node_position(node_id, drop_x, drop_y, is_formboard=False)
        self.update_node_position(node_id, drop_x, drop_y, is_formboard=True)

        self.data["bundles"] = [b for b in self.data["bundles"] if b["bundle_id"] != bundle_id]

        b1_id = f"BUN-{uuid.uuid4().hex[:4].upper()}"
        b2_id = f"BUN-{uuid.uuid4().hex[:4].upper()}"

        original_fixtures = bundle_to_break.get("fixtures", [])
        
        fix_1, fix_2 = self._split_fixtures(
            original_fixtures, start_node_id, end_node_id, node_id, len_1, len_2
        )
        self.add_bundle(b1_id, start_node_id, node_id, len_1, coverings=cov_1, fixtures=fix_1)
        self.add_bundle(b2_id, node_id, end_node_id, len_2, coverings=cov_2, fixtures=fix_2)

        for collection_key in ("wires", "cables"):
            for item in self.data.get(collection_key, []):
                routed = item.get("routed_bundle_ids", [])
                if bundle_id in routed:
                    idx = routed.index(bundle_id)
                    is_reversed = False
                    if idx > 0:
                        prev_b = next((b for b in self.data["bundles"] if b["bundle_id"] == routed[idx - 1]), None)
                        if prev_b and end_node_id in (prev_b["start_node_id"], prev_b["end_node_id"]):
                            is_reversed = True
                    elif len(routed) > idx + 1:
                        next_b = next((b for b in self.data["bundles"] if b["bundle_id"] == routed[idx + 1]), None)
                        if next_b and start_node_id in (next_b["start_node_id"], next_b["end_node_id"]):
                            is_reversed = True
                    else:
                        eps = item.get("endpoints", [])
                        if eps and eps[0].get("node_id") == end_node_id:
                            is_reversed = True

                    routed[idx:idx + 1] = [b2_id, b1_id] if is_reversed else [b1_id, b2_id]
    def highlight_wires_in_bundle(self, bundle_id: Optional[str], clear_others: bool = True) -> List[str]:
        """
        Sets `is_highlighted = True` for all wires (and composite cables) routed through `bundle_id`.
        Pass `bundle_id=None` to clear all wire highlights.
        Returns a list of highlighted wire IDs.
        """
        highlighted_ids: List[str] = []

        for wire in self.data.get("wires", []):
            is_in_bundle = bool(bundle_id) and (bundle_id in wire.get("routed_bundle_ids", []))
            if is_in_bundle:
                wire["is_highlighted"] = True
                highlighted_ids.append(wire["wire_id"])
            elif clear_others:
                wire["is_highlighted"] = False

        # Also update composite cables (and their inner conductors if present)
        for cable in self.data.get("cables", []):
            is_in_bundle = bool(bundle_id) and (bundle_id in cable.get("routed_bundle_ids", []))
            if is_in_bundle:
                cable["is_highlighted"] = True
            elif clear_others:
                cable["is_highlighted"] = False

        return highlighted_ids
    def set_node_orientation(self, node_id: str, orientation: str) -> bool:
        """Sets the connector installation orientation ('front', 'left', 'right', 'up', 'down')."""
        norm_orientation = orientation.lower().strip()
        if norm_orientation not in self.VALID_ORIENTATIONS:
            raise ValueError(
                f"Invalid orientation '{orientation}'. Must be one of {self.VALID_ORIENTATIONS}."
            )

        for node in self.data.get("nodes", []):
            if node["node_id"] == node_id:
                node["orientation"] = norm_orientation
                return True
        return False

    def cycle_node_orientation(self, node_id: str) -> Optional[str]:
        """Cycles a node through VALID_ORIENTATIONS and returns the new orientation."""
        for node in self.data.get("nodes", []):
            if node["node_id"] == node_id:
                current = node.get("orientation", "front")
                idx = self.VALID_ORIENTATIONS.index(current) if current in self.VALID_ORIENTATIONS else -1
                next_orientation = self.VALID_ORIENTATIONS[(idx + 1) % len(self.VALID_ORIENTATIONS)]
                node["orientation"] = next_orientation
                return next_orientation
        return None
    def add_twisted_pair(
        self,
        pair_id: str,
        wire_id_1: str,
        wire_id_2: str,
        signal_group: str = "",
        twist_pitch_mm: float = 20.0,
        untwisted_start_mm: float = 30.0,
        untwisted_end_mm: float = 30.0,
        twist_takeup_factor: float = 1.03,
        sync_routing: bool = True
    ) -> dict:
        """Pairs two existing wires into a twisted pair and optionally synchronizes their bundle route."""
        if wire_id_1 == wire_id_2:
            raise ValueError("A twisted pair requires two distinct wire IDs.")

        w1 = next((w for w in self.data.get("wires", []) if w["wire_id"] == wire_id_1), None)
        w2 = next((w for w in self.data.get("wires", []) if w["wire_id"] == wire_id_2), None)
        if not w1 or not w2:
            raise ValueError(f"Both wires ('{wire_id_1}', '{wire_id_2}') must exist in project wires.")

        # Synchronize routed_bundle_ids if requested and w1 has a route
        if sync_routing and w1.get("routed_bundle_ids"):
            w2["routed_bundle_ids"] = list(w1["routed_bundle_ids"])

        w1["twisted_pair_id"] = pair_id
        w2["twisted_pair_id"] = pair_id

        pair = {
            "pair_id": pair_id,
            "signal_group": signal_group,
            "wire_ids": [wire_id_1, wire_id_2],
            "twist_pitch_mm": twist_pitch_mm,
            "untwisted_start_mm": untwisted_start_mm,
            "untwisted_end_mm": untwisted_end_mm,
            "twist_takeup_factor": twist_takeup_factor
        }
        self.data.setdefault("twisted_pairs", []).append(pair)
        return pair

    def remove_twisted_pair(self, pair_id: str, delete_wires: bool = False):
        """Unpairs two wires (or optionally deletes both underlying wires)."""
        pair = next((tp for tp in self.data.get("twisted_pairs", []) if tp["pair_id"] == pair_id), None)
        if not pair:
            return

        w_ids = set(pair.get("wire_ids", []))
        if delete_wires:
            self.data["wires"] = [w for w in self.data.get("wires", []) if w["wire_id"] not in w_ids]
        else:
            for w in self.data.get("wires", []):
                if w["wire_id"] in w_ids and w.get("twisted_pair_id") == pair_id:
                    w.pop("twisted_pair_id", None)

        self.data["twisted_pairs"] = [
            tp for tp in self.data.get("twisted_pairs", []) if tp["pair_id"] != pair_id
        ]
    def set_reference_pdf(
        self,
        file_path: str,
        page_index: int = 0,
        x: float = 0.0,
        y: float = 0.0,
        scale: float = 1.0,
        opacity: float = 0.5,
        visible: bool = True
    ) -> dict:
        """Sets or replaces the harness-wide reference PDF underlay configuration."""
        if page_index < 0:
            raise ValueError("page_index must be >= 0.")
        if scale <= 0:
            raise ValueError("scale must be > 0.")

        clamped_opacity = max(0.0, min(1.0, float(opacity)))

        self.data["reference_pdf"] = {
            "file_path": file_path,
            "page_index": int(page_index),
            "x": float(x),
            "y": float(y),
            "scale": float(scale),
            "opacity": clamped_opacity,
            "visible": bool(visible)
        }
        return self.data["reference_pdf"]

    def update_reference_pdf(
        self,
        page_index: Optional[int] = None,
        x: Optional[float] = None,
        y: Optional[float] = None,
        scale: Optional[float] = None,
        opacity: Optional[float] = None,
        visible: Optional[bool] = None
    ) -> Optional[dict]:
        """Partially updates transform, page, opacity, or visibility of an existing reference PDF."""
        pdf_cfg = self.data.get("reference_pdf")
        if not pdf_cfg:
            return None

        if page_index is not None:
            if page_index < 0:
                raise ValueError("page_index must be >= 0.")
            pdf_cfg["page_index"] = int(page_index)
        if x is not None:
            pdf_cfg["x"] = float(x)
        if y is not None:
            pdf_cfg["y"] = float(y)
        if scale is not None:
            if scale <= 0:
                raise ValueError("scale must be > 0.")
            pdf_cfg["scale"] = float(scale)
        if opacity is not None:
            pdf_cfg["opacity"] = max(0.0, min(1.0, float(opacity)))
        if visible is not None:
            pdf_cfg["visible"] = bool(visible)

        return pdf_cfg

    def clear_reference_pdf(self):
        """Removes the reference PDF underlay from the project."""
        self.data["reference_pdf"] = None
    def set_tolerance_table(self, rules: List[dict]) -> List[dict]:
        """Replaces the project general length tolerance table and normalizes indices."""
        sorted_rules = sorted(rules, key=lambda r: float(r["min"]))
        normalized = []
        for idx, rule in enumerate(sorted_rules):
            min_val = float(rule["min"])
            max_val = float(rule["max"])
            if max_val <= min_val:
                raise ValueError(f"Tolerance row {idx}: max ({max_val}) must be greater than min ({min_val}).")

            normalized.append({
                "index": idx,
                "min": min_val,
                "max": max_val,
                "upper": float(rule["upper"]),
                "lower": float(rule["lower"])
            })

        self.data["tolerances"] = normalized
        return normalized
        
    def promote_leaf_junctions_to_connectors(self, node_ids: Optional[List[str]] = None) -> List[str]:
        """Converts any junction node with only 1 connected bundle into a connector node."""
        bundles = self.data.get("bundles", [])
        nodes = self.data.get("nodes", [])

        # Count how many bundles attach to each node_id
        degree_map = {}
        for b in bundles:
            s_id = b.get("start_node_id")
            e_id = b.get("end_node_id")
            if s_id:
                degree_map[s_id] = degree_map.get(s_id, 0) + 1
            if e_id:
                degree_map[e_id] = degree_map.get(e_id, 0) + 1

        # Collect existing connector reference designators so generated X# names never collide
        existing_refs = {
            n.get("ref_designator", "")
            for n in nodes
            if not n.get("is_junction", False)
        }
        next_idx = 1
        promoted_ids = []

        for node in nodes:
            n_id = node.get("node_id")
            if node_ids is not None and n_id not in node_ids:
                continue
            if not node.get("is_junction", False):
                continue

            if degree_map.get(n_id, 0) == 1:
                while f"X{next_idx}" in existing_refs:
                    next_idx += 1
                new_ref = f"X{next_idx}"
                existing_refs.add(new_ref)
                next_idx += 1

                node["is_junction"] = False
                if not node.get("part_number") or node.get("part_number") in ("JUNCTION", "SPLICE"):
                    node["part_number"] = "CONN-TBD"
                if not node.get("ref_designator") or str(node.get("ref_designator", "")).startswith(("J", "Z")):
                    node["ref_designator"] = new_ref

                node.setdefault("dxf_path", "")
                node.setdefault("dxf_scale", 1.0)
                node.setdefault("rotation", 0.0)
                node.setdefault("auto_rotate", True)
                node["table_config"] = {
                    "visible": True,
                    "offset_2d": {"x": 50.0, "y": -40.0},
                }
                node.setdefault("pins", [])
                promoted_ids.append(n_id)

        return promoted_ids
        
    def get_tolerance_for_length(self, length_mm: float) -> Optional[dict]:
        """Returns the matching {'index', 'min', 'max', 'upper', 'lower'} rule for a given length in mm."""
        rules = sorted(self.data.get("tolerances", []), key=lambda r: r.get("index", 0))
        for i, rule in enumerate(rules):
            min_v = rule.get("min", 0.0)
            max_v = rule.get("max", 9999.0)
            if i == 0:
                if min_v <= length_mm <= max_v:
                    return rule
            else:
                if min_v < length_mm <= max_v:
                    return rule

        # Fallback to the highest tier if length exceeds the largest max (e.g. > 9999)
        return rules[-1] if rules else None