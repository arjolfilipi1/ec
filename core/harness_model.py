import copy
import json
import math
import uuid
from collections import deque
from typing import Any, Dict, List, Optional, Tuple


class HarnessProjectModel:
    """Manages the hierarchical in-memory representation of a harness project,
    supporting dual coordinates, composite cables, coverings, fixtures, and topology routing."""

    VALID_ORIENTATIONS = ("front", "left", "right", "up", "down")
    VALID_COVERING_MODES = ("RATIO", "MARGINS", "START_LENGTH", "END_LENGTH")
    DEFAULT_TOLERANCE_TABLE = [
        {"index": 0, "min": 0.0, "max": 100.0, "upper": 3.0, "lower": 3.0},
        {"index": 1, "min": 100.0, "max": 9999.0, "upper": 5.0, "lower": 5.0},
    ]

    def __init__(self, project_data: Optional[dict] = None):
        if project_data:
            self.data = project_data
            self.data.setdefault("project_id", "")
            self.data.setdefault("project_name", "New Harness Project")
            self.data.setdefault("revision", "A")
            self.data.setdefault("units", "MM_AWG")
            if not isinstance(self.data.get("tolerances"), list):
                self.data["tolerances"] = copy.deepcopy(self.DEFAULT_TOLERANCE_TABLE)
            self.data.setdefault("reference_pdf", None)
            self.data.setdefault("nodes", [])
            self.data.setdefault("bundles", [])
            self.data.setdefault("twisted_pairs", [])
            self.data.setdefault("wires", [])
            self.data.setdefault("cables", [])

            # Migrate legacy node keys if present
            for node in self.data["nodes"]:
                if "formboard_position_2d" in node and "position_fb" not in node:
                    node["position_fb"] = node.pop("formboard_position_2d")
                node.setdefault("position_fb", copy.deepcopy(node.get("position_2d", {"x": 0.0, "y": 0.0})))
                node.setdefault("orientation", "front")
                node.setdefault("rotation", 0.0)
                node.setdefault("auto_rotate", True)
                node.setdefault("dxf_path", "")
                node.setdefault("dxf_scale", 1.0)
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
                "cables": [],
            }

    @property
    def project_id(self) -> str:
        return self.data.get("project_id", "")

    @property
    def project_name(self) -> str:
        return self.data.get("project_name", "")

    # ------------------------------------------------------------------
    # NODES (CONNECTORS & JUNCTIONS)
    # ------------------------------------------------------------------

    def add_node(
        self,
        node_id: str,
        part_number: str,
        ref_designator: str,
        x: float,
        y: float,
        fb_x: Optional[float] = None,
        fb_y: Optional[float] = None,
        pins: Optional[List[dict]] = None,
        is_junction: bool = False,
        orientation: str = "front",
        dxf_path: str = "",
        dxf_scale: float = 1.0,
        rotation: float = 0.0,
        auto_rotate: bool = True,
        table_offset_x: float = 50.0,
        table_offset_y: float = -40.0,
    ) -> dict:
        """Adds a connector or splice junction node with persistent symbol, orientation, rotation, and table layout."""
        norm_orientation = orientation.lower().strip() if orientation else "front"
        if norm_orientation not in self.VALID_ORIENTATIONS:
            raise ValueError(
                f"Invalid orientation '{orientation}'. Must be one of {self.VALID_ORIENTATIONS}."
            )

        node = {
            "node_id": node_id,
            "part_number": part_number,
            "ref_designator": ref_designator,
            "is_junction": bool(is_junction),
            "orientation": norm_orientation,
            "position_2d": {"x": float(x), "y": float(y)},
            "position_fb": {
                "x": float(fb_x) if fb_x is not None else float(x),
                "y": float(fb_y) if fb_y is not None else float(y),
            },
            "dxf_path": str(dxf_path or ""),
            "dxf_scale": float(dxf_scale),
            "rotation": round(float(rotation) % 360.0, 2),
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
        """Persists a connector's 2D rotation angle (and optionally toggles auto-orientation to bundle)."""
        node = self.get_node(node_id)
        if not node or node.get("is_junction", False):
            return False
        node["rotation"] = round(float(rotation) % 360.0, 2)
        if auto_rotate is not None:
            node["auto_rotate"] = bool(auto_rotate)
        return True

    def set_node_orientation(self, node_id: str, orientation: str) -> bool:
        """Sets the connector installation orientation ('front', 'left', 'right', 'up', 'down')."""
        norm_orientation = orientation.lower().strip()
        if norm_orientation not in self.VALID_ORIENTATIONS:
            raise ValueError(
                f"Invalid orientation '{orientation}'. Must be one of {self.VALID_ORIENTATIONS}."
            )
        node = self.get_node(node_id)
        if not node:
            return False
        node["orientation"] = norm_orientation
        return True

    def cycle_node_orientation(self, node_id: str) -> Optional[str]:
        """Cycles a node through VALID_ORIENTATIONS and returns the new orientation."""
        node = self.get_node(node_id)
        if not node:
            return None
        current = node.get("orientation", "front")
        idx = self.VALID_ORIENTATIONS.index(current) if current in self.VALID_ORIENTATIONS else -1
        next_orientation = self.VALID_ORIENTATIONS[(idx + 1) % len(self.VALID_ORIENTATIONS)]
        node["orientation"] = next_orientation
        return next_orientation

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
        node = self.get_node(node_id)
        if node:
            key = "position_fb" if is_formboard else "position_2d"
            node[key]["x"] = float(x)
            node[key]["y"] = float(y)

    def remove_node(self, node_id: str):
        """Removes a node, cascading deletions to connected bundles and orphaned wires/cables."""
        self.data["nodes"] = [n for n in self.data.get("nodes", []) if n["node_id"] != node_id]

        removed_bundles = set()
        active_bundles = []
        for b in self.data.get("bundles", []):
            if b["start_node_id"] == node_id or b["end_node_id"] == node_id:
                removed_bundles.add(b["bundle_id"])
            else:
                active_bundles.append(b)
        self.data["bundles"] = active_bundles

        for collection_key in ("wires", "cables"):
            active_items = []
            for item in self.data.get(collection_key, []):
                has_ep = any(ep.get("node_id") == node_id for ep in item.get("endpoints", []))
                traverses_rem = any(b_id in removed_bundles for b_id in item.get("routed_bundle_ids", []))
                if not has_ep and not traverses_rem:
                    active_items.append(item)
            self.data[collection_key] = active_items

        # Clean up any twisted pairs whose wires were removed
        valid_wire_ids = {w["wire_id"] for w in self.data.get("wires", [])}
        surviving_pairs = []
        orphaned_partner_ids = set()
        for tp in self.data.get("twisted_pairs", []):
            w_ids = tp.get("wire_ids", [])
            if all(wid in valid_wire_ids for wid in w_ids):
                surviving_pairs.append(tp)
            else:
                orphaned_partner_ids.update(wid for wid in w_ids if wid in valid_wire_ids)
        self.data["twisted_pairs"] = surviving_pairs
        for w in self.data.get("wires", []):
            if w["wire_id"] in orphaned_partner_ids:
                w.pop("twisted_pair_id", None)

    def promote_leaf_junctions_to_connectors(self, node_ids: Optional[List[str]] = None) -> List[str]:
        """Converts any junction node with only 1 connected bundle into a connector node."""
        bundles = self.data.get("bundles", [])
        nodes = self.data.get("nodes", [])

        degree_map: Dict[str, int] = {}
        for b in bundles:
            s_id = b.get("start_node_id")
            e_id = b.get("end_node_id")
            if s_id:
                degree_map[s_id] = degree_map.get(s_id, 0) + 1
            if e_id:
                degree_map[e_id] = degree_map.get(e_id, 0) + 1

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
                if not node.get("part_number") or node.get("part_number") in ("JUNCTION", "SPLICE", "SPLICE-Z-JUNCTION"):
                    node["part_number"] = "CONN-TBD"
                if not node.get("ref_designator") or str(node.get("ref_designator", "")).startswith(("J", "Z")):
                    node["ref_designator"] = new_ref

                node.setdefault("orientation", "front")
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

    # ------------------------------------------------------------------
    # BUNDLES, COVERINGS & FIXTURES
    # ------------------------------------------------------------------

    def add_bundle(
        self,
        bundle_id: str,
        start_node_id: str,
        end_node_id: str,
        length_mm: float = 0.0,
        coverings: Optional[list] = None,
        fixtures: Optional[list] = None,
    ) -> dict:
        """Adds a physical bundle segment with support for protective coverings and point fixtures."""
        bundle = {
            "bundle_id": bundle_id,
            "start_node_id": start_node_id,
            "end_node_id": end_node_id,
            "length_mm": float(length_mm),
            "coverings": coverings or [],
            "fixtures": fixtures or [],
        }
        self.data.setdefault("bundles", []).append(bundle)
        return bundle

    def add_bundle_covering(
        self,
        bundle_id: str,
        part_number: str,
        covering_id: Optional[str] = None,
        mode: str = "RATIO",
        anchor_node_id: Optional[str] = None,
        start_offset_mm: Optional[float] = None,
        end_offset_mm: Optional[float] = None,
        length_mm: Optional[float] = None,
        start_ratio: float = 0.0,
        end_ratio: float = 1.0,
    ) -> dict:
        """
        Adds a protective covering to a bundle using one of four modes:
          - 'RATIO': uses start_ratio and end_ratio in [0.0, 1.0]
          - 'MARGINS': uses start_offset_mm (from anchor) and end_offset_mm (from opposite end)
          - 'START_LENGTH': uses start_offset_mm (from anchor) and length_mm
          - 'END_LENGTH': uses end_offset_mm (from opposite end) and length_mm
        """
        bundle = next((b for b in self.data.get("bundles", []) if b["bundle_id"] == bundle_id), None)
        if not bundle:
            raise ValueError(f"Bundle '{bundle_id}' does not exist.")

        norm_mode = mode.upper().strip()
        if norm_mode not in self.VALID_COVERING_MODES:
            raise ValueError(f"Invalid covering mode '{mode}'. Must be one of {self.VALID_COVERING_MODES}.")

        cov_id = covering_id or f"COV-{uuid.uuid4().hex[:4].upper()}"
        covering: dict = {
            "covering_id": cov_id,
            "part_number": part_number,
            "mode": norm_mode,
        }

        if norm_mode == "RATIO":
            covering["start_ratio"] = float(start_ratio)
            covering["end_ratio"] = float(end_ratio)
        else:
            anchor = anchor_node_id or bundle["start_node_id"]
            if anchor not in (bundle["start_node_id"], bundle["end_node_id"]):
                raise ValueError(
                    f"anchor_node_id '{anchor}' must be either start_node_id "
                    f"('{bundle['start_node_id']}') or end_node_id ('{bundle['end_node_id']}')."
                )
            covering["anchor_node_id"] = anchor

            if norm_mode == "MARGINS":
                if start_offset_mm is None or end_offset_mm is None:
                    raise ValueError("Mode 'MARGINS' requires both start_offset_mm and end_offset_mm.")
                covering["start_offset_mm"] = float(start_offset_mm)
                covering["end_offset_mm"] = float(end_offset_mm)

            elif norm_mode == "START_LENGTH":
                if start_offset_mm is None or length_mm is None:
                    raise ValueError("Mode 'START_LENGTH' requires both start_offset_mm and length_mm.")
                covering["start_offset_mm"] = float(start_offset_mm)
                covering["length_mm"] = float(length_mm)

            elif norm_mode == "END_LENGTH":
                if end_offset_mm is None or length_mm is None:
                    raise ValueError("Mode 'END_LENGTH' requires both end_offset_mm and length_mm.")
                covering["end_offset_mm"] = float(end_offset_mm)
                covering["length_mm"] = float(length_mm)

        bundle.setdefault("coverings", []).append(covering)
        return covering

    def remove_bundle_covering(self, bundle_id: str, covering_id: str) -> bool:
        """Removes a covering by covering_id from a bundle."""
        bundle = next((b for b in self.data.get("bundles", []) if b["bundle_id"] == bundle_id), None)
        if not bundle:
            return False
        orig_len = len(bundle.get("coverings", []))
        bundle["coverings"] = [c for c in bundle.get("coverings", []) if c.get("covering_id") != covering_id]
        return len(bundle["coverings"]) < orig_len

    def resolve_covering_span(self, bundle: dict, covering: dict) -> dict:
        """
        Resolves any covering mode into coordinates along bundle['start_node_id'] -> bundle['end_node_id']:
          Returns {'start_mm': float, 'end_mm': float, 'length_mm': float, 'start_ratio': float, 'end_ratio': float}.
        """
        L = float(bundle.get("length_mm", 0.0))
        mode = covering.get("mode", "RATIO").upper()

        if mode == "RATIO" or L <= 0.0:
            s_r = float(covering.get("start_ratio", 0.0))
            e_r = float(covering.get("end_ratio", 1.0))
            s_mm = round(L * s_r, 2)
            e_mm = round(L * e_r, 2)
            return {
                "start_mm": s_mm,
                "end_mm": e_mm,
                "length_mm": round(max(0.0, e_mm - s_mm), 2),
                "start_ratio": round(s_r, 4),
                "end_ratio": round(e_r, 4),
            }

        if mode == "MARGINS":
            d1 = float(covering.get("start_offset_mm", 0.0))
            d2 = L - float(covering.get("end_offset_mm", 0.0))
        elif mode == "START_LENGTH":
            d1 = float(covering.get("start_offset_mm", 0.0))
            d2 = d1 + float(covering.get("length_mm", 0.0))
        elif mode == "END_LENGTH":
            d2 = L - float(covering.get("end_offset_mm", 0.0))
            d1 = d2 - float(covering.get("length_mm", 0.0))
        else:
            d1, d2 = 0.0, L

        anchor = covering.get("anchor_node_id", bundle["start_node_id"])
        if anchor == bundle["end_node_id"]:
            s_mm, e_mm = L - d2, L - d1
        else:
            s_mm, e_mm = d1, d2

        s_mm = round(s_mm, 2)
        e_mm = round(e_mm, 2)
        return {
            "start_mm": s_mm,
            "end_mm": e_mm,
            "length_mm": round(max(0.0, e_mm - s_mm), 2),
            "start_ratio": round(s_mm / L, 4) if L > 0 else 0.0,
            "end_ratio": round(e_mm / L, 4) if L > 0 else 0.0,
        }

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
        is_reference: bool = False,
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
            "is_reference": bool(is_reference),
        }
        bundle.setdefault("fixtures", []).append(fixture)
        return fixture

    def update_bundle_fixture(
        self,
        bundle_id: str,
        fixture_id: str,
        offset_mm: Optional[float] = None,
        anchor_node_id: Optional[str] = None,
        tol_plus_mm: Optional[float] = None,
        tol_minus_mm: Optional[float] = None,
        orientation: Optional[str] = None,
        is_reference: Optional[bool] = None,
    ) -> Optional[dict]:
        """Updates the position, anchor end, tolerances, or orientation of an existing fixture on a bundle."""
        bundle = next((b for b in self.data.get("bundles", []) if b["bundle_id"] == bundle_id), None)
        if not bundle:
            raise ValueError(f"Bundle '{bundle_id}' does not exist.")

        fixture = next((f for f in bundle.get("fixtures", []) if f.get("fixture_id") == fixture_id), None)
        if not fixture:
            return None

        if anchor_node_id is not None:
            if anchor_node_id not in (bundle["start_node_id"], bundle["end_node_id"]):
                raise ValueError(
                    f"anchor_node_id '{anchor_node_id}' must be either start_node_id "
                    f"('{bundle['start_node_id']}') or end_node_id ('{bundle['end_node_id']}')."
                )
            fixture["anchor_node_id"] = anchor_node_id

        if offset_mm is not None:
            fixture["offset_mm"] = round(float(offset_mm), 2)
        if tol_plus_mm is not None:
            fixture["tol_plus_mm"] = float(tol_plus_mm)
        if tol_minus_mm is not None:
            fixture["tol_minus_mm"] = float(tol_minus_mm)
        if orientation is not None:
            norm_orientation = orientation.lower().strip()
            if norm_orientation not in self.VALID_ORIENTATIONS:
                raise ValueError(
                    f"Invalid orientation '{orientation}'. Must be one of {self.VALID_ORIENTATIONS}."
                )
            fixture["orientation"] = norm_orientation
        if is_reference is not None:
            fixture["is_reference"] = bool(is_reference)

        return fixture

    def remove_bundle_fixture(self, bundle_id: str, fixture_id: str) -> bool:
        """Removes a fixture by ID from a bundle."""
        bundle = next((b for b in self.data.get("bundles", []) if b["bundle_id"] == bundle_id), None)
        if not bundle:
            return False
        orig_len = len(bundle.get("fixtures", []))
        bundle["fixtures"] = [f for f in bundle.get("fixtures", []) if f.get("fixture_id") != fixture_id]
        return len(bundle["fixtures"]) < orig_len

    # ------------------------------------------------------------------
    # TOPOLOGY MUTATIONS (SPLITS & MERGES)
    # ------------------------------------------------------------------

    def _compute_split_ratio(self, start_node_id: str, end_node_id: str, split_x: float, split_y: float) -> float:
        """Computes the normalized projection ratio t in [0.0, 1.0] of (split_x, split_y) along a bundle."""
        start_n = self.get_node(start_node_id)
        end_n = self.get_node(end_node_id)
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

    def _split_coverings(
        self,
        bundle: dict,
        mid_node_id: str,
        t: float,
        len_1: float,
        len_2: float,
    ) -> Tuple[List[dict], List[dict]]:
        """Splits both ratio-based and millimeter-anchored coverings across two sub-bundles."""
        cov_1: List[dict] = []
        cov_2: List[dict] = []
        start_id = bundle["start_node_id"]
        end_id = bundle["end_node_id"]

        for cov in bundle.get("coverings", []):
            mode = cov.get("mode", "RATIO").upper()

            if mode == "RATIO":
                s = cov.get("start_ratio", 0.0)
                e = cov.get("end_ratio", 1.0)
                if t > 0.0 and s < t:
                    c1 = copy.deepcopy(cov)
                    c1["start_ratio"] = round(s / t, 4)
                    c1["end_ratio"] = round(min(e, t) / t, 4)
                    if c1["end_ratio"] > c1["start_ratio"]:
                        cov_1.append(c1)
                if t < 1.0 and e > t:
                    c2 = copy.deepcopy(cov)
                    c2["start_ratio"] = round((max(s, t) - t) / (1.0 - t), 4)
                    c2["end_ratio"] = round((e - t) / (1.0 - t), 4)
                    if c2["end_ratio"] > c2["start_ratio"]:
                        cov_2.append(c2)
                continue

            span = self.resolve_covering_span(bundle, cov)
            s_mm, e_mm = span["start_mm"], span["end_mm"]

            if len_1 > 0.0 and s_mm < len_1 and e_mm > 0.0:
                seg1_s = max(0.0, s_mm)
                seg1_e = min(len_1, e_mm)
                if seg1_e > seg1_s:
                    c1 = {
                        "covering_id": cov.get("covering_id", f"COV-{uuid.uuid4().hex[:4].upper()}"),
                        "part_number": cov["part_number"],
                        "mode": "MARGINS" if mode == "MARGINS" else "START_LENGTH",
                        "anchor_node_id": start_id,
                        "start_offset_mm": round(seg1_s, 1),
                    }
                    if c1["mode"] == "MARGINS":
                        c1["end_offset_mm"] = round(len_1 - seg1_e, 1)
                    else:
                        c1["length_mm"] = round(seg1_e - seg1_s, 1)
                    cov_1.append(c1)

            if len_2 > 0.0 and e_mm > len_1 and s_mm < (len_1 + len_2):
                seg2_s = max(0.0, s_mm - len_1)
                seg2_e = min(len_2, e_mm - len_1)
                if seg2_e > seg2_s:
                    c2 = {
                        "covering_id": (
                            f"COV-{uuid.uuid4().hex[:4].upper()}"
                            if s_mm < len_1
                            else cov.get("covering_id", f"COV-{uuid.uuid4().hex[:4].upper()}")
                        ),
                        "part_number": cov["part_number"],
                        "mode": (
                            "MARGINS"
                            if mode == "MARGINS"
                            else ("END_LENGTH" if mode == "END_LENGTH" else "START_LENGTH")
                        ),
                        "anchor_node_id": mid_node_id,
                    }
                    if c2["mode"] == "MARGINS":
                        c2["start_offset_mm"] = round(seg2_s, 1)
                        c2["end_offset_mm"] = round(len_2 - seg2_e, 1)
                    elif c2["mode"] == "END_LENGTH":
                        c2["end_offset_mm"] = round(len_2 - seg2_e, 1)
                        c2["length_mm"] = round(seg2_e - seg2_s, 1)
                    else:
                        c2["start_offset_mm"] = round(seg2_s, 1)
                        c2["length_mm"] = round(seg2_e - seg2_s, 1)
                    cov_2.append(c2)

        return cov_1, cov_2

    def _split_fixtures(
        self,
        fixtures: List[dict],
        start_node_id: str,
        end_node_id: str,
        mid_node_id: str,
        len_1: float,
        len_2: float,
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
                fix_1.append(f_copy)

        return fix_1, fix_2

    def _replace_bundle_in_routes(
        self,
        old_bundle_id: str,
        b1_id: str,
        b2_id: str,
        start_node_id: str,
        end_node_id: str,
    ):
        """Updates routed_bundle_ids on wires and cables when old_bundle_id splits into [b1_id, b2_id]."""
        bundle_lookup = {b["bundle_id"]: b for b in self.data.get("bundles", [])}

        for collection_key in ("wires", "cables"):
            for item in self.data.get(collection_key, []):
                routed = item.get("routed_bundle_ids", [])
                if old_bundle_id not in routed:
                    continue

                idx = routed.index(old_bundle_id)
                is_reversed = False

                if idx > 0:
                    prev_b = bundle_lookup.get(routed[idx - 1])
                    if prev_b and end_node_id in (prev_b["start_node_id"], prev_b["end_node_id"]):
                        is_reversed = True
                elif len(routed) > idx + 1:
                    next_b = bundle_lookup.get(routed[idx + 1])
                    if next_b and start_node_id in (next_b["start_node_id"], next_b["end_node_id"]):
                        is_reversed = True
                else:
                    eps = item.get("endpoints", [])
                    if eps and eps[0].get("node_id") == end_node_id:
                        is_reversed = True

                routed[idx : idx + 1] = [b2_id, b1_id] if is_reversed else [b1_id, b2_id]

    def break_bundle(self, bundle_id: str, junction_ref: str, junction_x: float, junction_y: float) -> Optional[str]:
        """Inserts a Z-junction node, splitting an existing bundle proportionally while preserving coverings & fixtures."""
        bundle_to_break = next((b for b in self.data.get("bundles", []) if b["bundle_id"] == bundle_id), None)
        if not bundle_to_break:
            return None

        start_node_id = bundle_to_break["start_node_id"]
        end_node_id = bundle_to_break["end_node_id"]
        total_length = bundle_to_break.get("length_mm", 0.0)

        t = self._compute_split_ratio(start_node_id, end_node_id, junction_x, junction_y)
        len_1 = round(total_length * t, 1)
        len_2 = round(total_length - len_1, 1)

        junction_node_id = (
            f"node_z_{uuid.uuid4().hex[:4].upper()}"
            if not junction_ref.lower().startswith("node_")
            else junction_ref
        )

        cov_1, cov_2 = self._split_coverings(bundle_to_break, junction_node_id, t, len_1, len_2)
        fix_1, fix_2 = self._split_fixtures(
            bundle_to_break.get("fixtures", []), start_node_id, end_node_id, junction_node_id, len_1, len_2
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
            is_junction=True,
        )

        self.data["bundles"] = [b for b in self.data["bundles"] if b["bundle_id"] != bundle_id]

        b1_id = f"BUN-{uuid.uuid4().hex[:4].upper()}"
        b2_id = f"BUN-{uuid.uuid4().hex[:4].upper()}"

        self.add_bundle(b1_id, start_node_id, junction_node_id, len_1, coverings=cov_1, fixtures=fix_1)
        self.add_bundle(b2_id, junction_node_id, end_node_id, len_2, coverings=cov_2, fixtures=fix_2)
        self._replace_bundle_in_routes(bundle_id, b1_id, b2_id, start_node_id, end_node_id)

        return junction_node_id

    def merge_node_into_bundle(self, node_id: str, bundle_id: str, drop_x: float, drop_y: float):
        """Snaps an existing node onto a bundle segment, splitting length, coverings, and fixtures proportionally."""
        bundle_to_break = next((b for b in self.data.get("bundles", []) if b["bundle_id"] == bundle_id), None)
        if not bundle_to_break:
            return

        start_node_id = bundle_to_break["start_node_id"]
        end_node_id = bundle_to_break["end_node_id"]
        if node_id in (start_node_id, end_node_id):
            return

        total_length = bundle_to_break.get("length_mm", 0.0)
        t = self._compute_split_ratio(start_node_id, end_node_id, drop_x, drop_y)
        len_1 = round(total_length * t, 1)
        len_2 = round(total_length - len_1, 1)

        cov_1, cov_2 = self._split_coverings(bundle_to_break, node_id, t, len_1, len_2)
        fix_1, fix_2 = self._split_fixtures(
            bundle_to_break.get("fixtures", []), start_node_id, end_node_id, node_id, len_1, len_2
        )

        self.update_node_position(node_id, drop_x, drop_y, is_formboard=False)
        self.update_node_position(node_id, drop_x, drop_y, is_formboard=True)

        self.data["bundles"] = [b for b in self.data["bundles"] if b["bundle_id"] != bundle_id]

        b1_id = f"BUN-{uuid.uuid4().hex[:4].upper()}"
        b2_id = f"BUN-{uuid.uuid4().hex[:4].upper()}"

        self.add_bundle(b1_id, start_node_id, node_id, len_1, coverings=cov_1, fixtures=fix_1)
        self.add_bundle(b2_id, node_id, end_node_id, len_2, coverings=cov_2, fixtures=fix_2)
        self._replace_bundle_in_routes(bundle_id, b1_id, b2_id, start_node_id, end_node_id)

    def merge_nodes(self, source_id: str, target_id: str):
        """Merges source_id into target_id, collapsing self-loops and recalculating affected wire/cable routes."""
        if source_id == target_id:
            return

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
            for cov in b.get("coverings", []):
                if cov.get("anchor_node_id") == source_id:
                    cov["anchor_node_id"] = target_id

            if b["start_node_id"] == b["end_node_id"]:
                collapsed_bundle_ids.add(b["bundle_id"])
            else:
                surviving_bundles.append(b)

        self.data["bundles"] = surviving_bundles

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
                    item["routed_bundle_ids"] = [bid for bid in routed if bid not in collapsed_bundle_ids]

                if (touched_merge or had_collapsed) and len(endpoints) >= 2:
                    ep_a = endpoints[0].get("node_id")
                    ep_b = endpoints[-1].get("node_id")
                    if ep_a and ep_b:
                        if ep_a == ep_b:
                            item["routed_bundle_ids"] = []
                        elif not item["routed_bundle_ids"]:
                            item["routed_bundle_ids"] = self.find_bundle_path(ep_a, ep_b)

        self.data["nodes"] = [n for n in self.data.get("nodes", []) if n["node_id"] != source_id]

    # ------------------------------------------------------------------
    # WIRES, TWISTED PAIRS & CABLES
    # ------------------------------------------------------------------

    def add_wire(
        self,
        wire_id: str,
        signal_name: str,
        gauge: float,
        color: str,
        stripe_color: str = "",
        endpoints: Optional[list] = None,
        outer_diameter_mm: float = 1.6,
        routed_bundle_ids: Optional[List[str]] = None,
        extra_length_mm: float = 0.0,
    ) -> dict:
        """Adds an electrical wire with gauge, diameter, color properties, endpoints, and routing fields."""
        wire = {
            "wire_id": wire_id,
            "signal_name": signal_name,
            "gauge": gauge,
            "color": color,
            "stripe_color": stripe_color,
            "outer_diameter_mm": float(outer_diameter_mm),
            "wire_part_number": f"WIRE-{gauge}-{color}",
            "endpoints": endpoints or [],
            "routed_bundle_ids": routed_bundle_ids or [],
            "extra_length_mm": float(extra_length_mm),
            "is_highlighted": False,
        }
        self.data.setdefault("wires", []).append(wire)
        return wire

    def add_wire_object(self, wire_data: dict) -> dict:
        """Adds a pre-constructed single-core electrical conductor dictionary."""
        wire_data.setdefault("routed_bundle_ids", [])
        wire_data.setdefault("extra_length_mm", 0.0)
        wire_data.setdefault("is_highlighted", False)
        self.data.setdefault("wires", []).append(wire_data)
        return wire_data

    def remove_wire(self, wire_id: str):
        self.data["wires"] = [w for w in self.data.get("wires", []) if w["wire_id"] != wire_id]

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

    def add_cable(
        self,
        cable_id: str,
        signal_name: str,
        part_number: str,
        cable_type: str,
        endpoints: List[dict],
        routed_bundle_ids: List[str],
        conductors: List[dict],
        has_shield: bool = True,
        drain_wire_connected: bool = True,
    ) -> dict:
        """Adds a composite cable (twisted pair / shielded) routed through bundles."""
        cable = {
            "cable_id": cable_id,
            "signal_name": signal_name,
            "part_number": part_number,
            "cable_type": cable_type,
            "endpoints": endpoints,
            "routed_bundle_ids": routed_bundle_ids,
            "has_shield": has_shield,
            "drain_wire_connected": drain_wire_connected,
            "conductors": conductors,
            "is_highlighted": False,
        }
        self.data.setdefault("cables", []).append(cable)
        return cable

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
        sync_routing: bool = True,
    ) -> dict:
        """Pairs two existing wires into a twisted pair and optionally synchronizes their bundle route."""
        if wire_id_1 == wire_id_2:
            raise ValueError("A twisted pair requires two distinct wire IDs.")

        w1 = next((w for w in self.data.get("wires", []) if w["wire_id"] == wire_id_1), None)
        w2 = next((w for w in self.data.get("wires", []) if w["wire_id"] == wire_id_2), None)
        if not w1 or not w2:
            raise ValueError(f"Both wires ('{wire_id_1}', '{wire_id_2}') must exist in project wires.")

        if sync_routing and w1.get("routed_bundle_ids"):
            w2["routed_bundle_ids"] = list(w1["routed_bundle_ids"])

        w1["twisted_pair_id"] = pair_id
        w2["twisted_pair_id"] = pair_id

        pair = {
            "pair_id": pair_id,
            "signal_group": signal_group,
            "wire_ids": [wire_id_1, wire_id_2],
            "twist_pitch_mm": float(twist_pitch_mm),
            "untwisted_start_mm": float(untwisted_start_mm),
            "untwisted_end_mm": float(untwisted_end_mm),
            "twist_takeup_factor": float(twist_takeup_factor),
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

    def highlight_wires_in_bundle(self, bundle_id: Optional[str], clear_others: bool = True) -> List[str]:
        """Sets `is_highlighted = True` for all wires (and cables) routed through `bundle_id`."""
        highlighted_ids: List[str] = []

        for wire in self.data.get("wires", []):
            is_in_bundle = bool(bundle_id) and (bundle_id in wire.get("routed_bundle_ids", []))
            if is_in_bundle:
                wire["is_highlighted"] = True
                highlighted_ids.append(wire["wire_id"])
            elif clear_others:
                wire["is_highlighted"] = False

        for cable in self.data.get("cables", []):
            is_in_bundle = bool(bundle_id) and (bundle_id in cable.get("routed_bundle_ids", []))
            if is_in_bundle:
                cable["is_highlighted"] = True
            elif clear_others:
                cable["is_highlighted"] = False

        return highlighted_ids

    def calculate_wire_length(self, wire_id: str) -> float:
        """Calculates total wire cut length including bundle lengths, twist take-up, and insertion depths."""
        wire = next((w for w in self.data.get("wires", []) if w["wire_id"] == wire_id), None)
        if not wire:
            return 0.0

        bundle_map = {b["bundle_id"]: b["length_mm"] for b in self.data.get("bundles", [])}
        total_bundle_length = sum(bundle_map.get(b_id, 0.0) for b_id in wire.get("routed_bundle_ids", []))
        extra_length = wire.get("extra_length_mm", 0.0)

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

    # ------------------------------------------------------------------
    # ROUTING & GEOMETRY DELEGATES
    # ------------------------------------------------------------------

    def find_bundle_path(self, start_node_id: str, end_node_id: str) -> list:
        """Finds the ordered sequence of bundle IDs connecting two nodes via BFS."""
        try:
            from core.routing_engine import HarnessRoutingEngine
            return HarnessRoutingEngine.find_bundle_path(self.data, start_node_id, end_node_id)
        except ImportError:
            if not start_node_id or not end_node_id or start_node_id == end_node_id:
                return []
            graph: Dict[str, List[Tuple[str, str]]] = {}
            for bundle in self.data.get("bundles", []):
                b_id = bundle["bundle_id"]
                u, v = bundle["start_node_id"], bundle["end_node_id"]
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
        try:
            from core.routing_engine import HarnessRoutingEngine
            return HarnessRoutingEngine.find_nearest_bundle_segment(self.data, node_id)
        except ImportError:
            target_node = self.get_node(node_id)
            if not target_node:
                return None
            p_pos = target_node.get("position_2d", {"x": 0.0, "y": 0.0})
            px, py = p_pos.get("x", 0.0), p_pos.get("y", 0.0)
            node_map = {n["node_id"]: n for n in self.data.get("nodes", [])}
            nearest_data = None
            min_dist = float("inf")
            for bundle in self.data.get("bundles", []):
                start_n = node_map.get(bundle.get("start_node_id"))
                end_n = node_map.get(bundle.get("end_node_id"))
                if not start_n or not end_n:
                    continue
                ax = start_n.get("position_2d", {}).get("x", 0.0)
                ay = start_n.get("position_2d", {}).get("y", 0.0)
                bx = end_n.get("position_2d", {}).get("x", 0.0)
                by = end_n.get("position_2d", {}).get("y", 0.0)
                ab_x, ab_y = bx - ax, by - ay
                ab_len_sq = ab_x ** 2 + ab_y ** 2
                if ab_len_sq == 0:
                    cx, cy = ax, ay
                else:
                    t = max(0.0, min(1.0, ((px - ax) * ab_x + (py - ay) * ab_y) / ab_len_sq))
                    cx, cy = ax + t * ab_x, ay + t * ab_y
                dist = math.hypot(px - cx, py - cy)
                if dist < min_dist:
                    min_dist = dist
                    nearest_data = {
                        "bundle": bundle,
                        "projection": {"x": round(cx, 1), "y": round(cy, 1)},
                        "distance": dist,
                    }
            return nearest_data

    # ------------------------------------------------------------------
    # REFERENCE PDF & TOLERANCE TABLE
    # ------------------------------------------------------------------

    def set_reference_pdf(
        self,
        file_path: str,
        page_index: int = 0,
        x: float = 0.0,
        y: float = 0.0,
        scale: float = 1.0,
        opacity: float = 0.5,
        visible: bool = True,
    ) -> dict:
        """Sets or replaces the harness-wide reference PDF underlay configuration."""
        if page_index < 0:
            raise ValueError("page_index must be >= 0.")
        if scale <= 0:
            raise ValueError("scale must be > 0.")

        self.data["reference_pdf"] = {
            "file_path": file_path,
            "page_index": int(page_index),
            "x": float(x),
            "y": float(y),
            "scale": float(scale),
            "opacity": max(0.0, min(1.0, float(opacity))),
            "visible": bool(visible),
        }
        return self.data["reference_pdf"]

    def update_reference_pdf(
        self,
        page_index: Optional[int] = None,
        x: Optional[float] = None,
        y: Optional[float] = None,
        scale: Optional[float] = None,
        opacity: Optional[float] = None,
        visible: Optional[bool] = None,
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
                "lower": float(rule["lower"]),
            })

        self.data["tolerances"] = normalized
        return normalized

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

        return rules[-1] if rules else None

    # ------------------------------------------------------------------
    # SERIALIZATION
    # ------------------------------------------------------------------

    def to_json(self) -> str:
        return json.dumps(self.data, indent=2)