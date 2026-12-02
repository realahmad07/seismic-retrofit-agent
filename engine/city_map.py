"""Tier 1 City-Scale Digital Twin: Pakistani Urban Presets, Overpass OSM Ingestion,
Fast BCP-2021 SDOF + Knapsack Triage, and Tier 1 -> Tier 2 BuildingSpec Synthesis.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Literal

from engine.bcp_hazard import PAKISTAN_CITIES, _FA_TABLE, _FV_TABLE, _S1_BREAKPOINTS, _SS_BREAKPOINTS, compute_bcp2021_hazard
from engine.fragility import _lognormal_exceedance_prob
from engine.schemas import BuildingSpec

USD_TO_PKR = 276.4
OVERPASS_INTERPRETER_URL = "https://overpass-api.de/api/interpreter"

FacadeStyle = Literal[
    "modern_glass",
    "university_campus",
    "soft_story_plaza",
    "civic_clinic",
    "residential_block",
]

# Approximate WGS84 coordinates (lat, lon) for all 20 cities in engine.bcp_hazard.PAKISTAN_CITIES
PAKISTAN_CITY_COORDS: dict[str, tuple[float, float]] = {
    "muzaffarabad": (34.3700, 73.4711),
    "quetta": (30.1978, 67.0097),
    "chitral": (35.8518, 71.7864),
    "gilgit": (35.9208, 74.3144),
    "skardu": (35.2971, 75.6333),
    "swat": (34.7717, 72.3600),
    "abbottabad": (34.1463, 73.2117),
    "mirpur": (33.1484, 73.7518),
    "islamabad": (33.6844, 73.0479),
    "rawalpindi": (33.5651, 73.0169),
    "peshawar": (34.0151, 71.5249),
    "gujrat": (32.5731, 74.0750),
    "sialkot": (32.4945, 74.5229),
    "karachi": (24.8607, 67.0011),
    "gwadar": (25.1264, 62.3225),
    "lahore": (31.5204, 74.3587),
    "faisalabad": (31.4504, 73.1350),
    "multan": (30.1575, 71.5249),
    "hyderabad": (25.3960, 68.3578),
    "bahawalpur": (29.3544, 71.6911),
}


# ---------------------------------------------------------------------------
# Geometric & Coordinate Projection Utilities
# ---------------------------------------------------------------------------
def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 points."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def nearest_pakistan_city(lat: float, lon: float) -> str:
    """Map any (lat, lon) coordinate to the nearest city_id in PAKISTAN_CITIES."""
    best_city = "islamabad"
    best_dist = float("inf")
    for city_id, (clat, clon) in PAKISTAN_CITY_COORDS.items():
        if city_id not in PAKISTAN_CITIES:
            continue
        d = _haversine_km(lat, lon, clat, clon)
        if d < best_dist:
            best_dist = d
            best_city = city_id
    return best_city


def _wgs84_to_local_m(
    lat: float, lon: float, origin_lat: float, origin_lon: float
) -> list[float]:
    """Project WGS84 (lat, lon) to local metric XZ coordinates (East=+X, North=-Z)."""
    cos_lat = max(0.1, math.cos(math.radians(origin_lat)))
    x = (lon - origin_lon) * 111320.0 * cos_lat
    z = -(lat - origin_lat) * 111320.0
    return [round(x, 2), round(z, 2)]


def _polygon_area_m2(pts: list[list[float]]) -> float:
    """Compute unsigned polygon area in m^2 via Shoelace formula."""
    n = len(pts)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n):
        x1, z1 = pts[i]
        x2, z2 = pts[(i + 1) % n]
        acc += x1 * z2 - x2 * z1
    return abs(acc) * 0.5


def _polygon_centroid_m(pts: list[list[float]]) -> list[float]:
    """Compute polygon centroid [x, z] in local meters."""
    n = len(pts)
    if n == 0:
        return [0.0, 0.0]
    if n < 3:
        return [
            round(sum(p[0] for p in pts) / n, 2),
            round(sum(p[1] for p in pts) / n, 2),
        ]
    signed_area = 0.0
    cx = 0.0
    cz = 0.0
    for i in range(n):
        x0, z0 = pts[i]
        x1, z1 = pts[(i + 1) % n]
        cross = x0 * z1 - x1 * z0
        signed_area += cross
        cx += (x0 + x1) * cross
        cz += (z0 + z1) * cross
    if abs(signed_area) < 1e-6:
        return [
            round(sum(p[0] for p in pts) / n, 2),
            round(sum(p[1] for p in pts) / n, 2),
        ]
    factor = 1.0 / (3.0 * signed_area)
    return [round(cx * factor, 2), round(cz * factor, 2)]


def _transform_poly(
    local_pts: list[tuple[float, float]],
    cx: float,
    cz: float,
    rot_deg: float = 0.0,
) -> list[list[float]]:
    """Rotate and translate local polygon vertices around (cx, cz)."""
    rad = math.radians(rot_deg)
    c, s = math.cos(rad), math.sin(rad)
    out: list[list[float]] = []
    for lx, lz in local_pts:
        rx = lx * c - lz * s + cx
        rz = lx * s + lz * c + cz
        out.append([round(rx, 2), round(rz, 2)])
    return out


# ---------------------------------------------------------------------------
# Authentic Non-Box Architectural Polygon Builders (all >= 5 vertices)
# ---------------------------------------------------------------------------
def _poly_u_shape(
    cx: float,
    cz: float,
    w: float,
    d: float,
    wing_w: float | None = None,
    notch_d: float | None = None,
    rot_deg: float = 0.0,
) -> list[list[float]]:
    """8-vertex U-shaped courtyard building footprint."""
    hw, hd = w * 0.5, d * 0.5
    ww = wing_w if wing_w is not None else w * 0.28
    nd = notch_d if notch_d is not None else d * 0.55
    pts = [
        (-hw, -hd),
        (hw, -hd),
        (hw, hd),
        (hw - ww, hd),
        (hw - ww, hd - nd),
        (-hw + ww, hd - nd),
        (-hw + ww, hd),
        (-hw, hd),
    ]
    return _transform_poly(pts, cx, cz, rot_deg)


def _poly_l_shape(
    cx: float,
    cz: float,
    w: float,
    d: float,
    wing_w: float | None = None,
    wing_d: float | None = None,
    rot_deg: float = 0.0,
) -> list[list[float]]:
    """6-vertex L-shaped architectural wing footprint."""
    hw, hd = w * 0.5, d * 0.5
    ww = wing_w if wing_w is not None else w * 0.44
    wd = wing_d if wing_d is not None else d * 0.44
    pts = [
        (-hw, -hd),
        (hw, -hd),
        (hw, -hd + wd),
        (-hw + ww, -hd + wd),
        (-hw + ww, hd),
        (-hw, hd),
    ]
    return _transform_poly(pts, cx, cz, rot_deg)


def _poly_t_shape(
    cx: float,
    cz: float,
    w: float,
    d: float,
    stem_w: float | None = None,
    cap_d: float | None = None,
    rot_deg: float = 0.0,
) -> list[list[float]]:
    """8-vertex T-shaped civic/library footprint."""
    hw, hd = w * 0.5, d * 0.5
    sw = stem_w if stem_w is not None else w * 0.42
    cd = cap_d if cap_d is not None else d * 0.42
    hsw = sw * 0.5
    pts = [
        (-hw, -hd),
        (hw, -hd),
        (hw, -hd + cd),
        (hsw, -hd + cd),
        (hsw, hd),
        (-hsw, hd),
        (-hsw, -hd + cd),
        (-hw, -hd + cd),
    ]
    return _transform_poly(pts, cx, cz, rot_deg)


def _poly_h_shape(
    cx: float,
    cz: float,
    w: float,
    d: float,
    wing_w: float | None = None,
    bar_d: float | None = None,
    rot_deg: float = 0.0,
) -> list[list[float]]:
    """12-vertex H-shaped double-courtyard building footprint."""
    hw, hd = w * 0.5, d * 0.5
    ww = wing_w if wing_w is not None else w * 0.28
    hbd = (bar_d if bar_d is not None else d * 0.34) * 0.5
    pts = [
        (-hw, -hd),
        (-hw + ww, -hd),
        (-hw + ww, -hbd),
        (hw - ww, -hbd),
        (hw - ww, -hd),
        (hw, -hd),
        (hw, hd),
        (hw - ww, hd),
        (hw - ww, hbd),
        (-hw + ww, hbd),
        (-hw + ww, hd),
        (-hw, hd),
    ]
    return _transform_poly(pts, cx, cz, rot_deg)


def _poly_stepped(
    cx: float,
    cz: float,
    w: float,
    d: float,
    rot_deg: float = 0.0,
) -> list[list[float]]:
    """8-vertex terraced/stepped tower or plaza footprint."""
    hw, hd = w * 0.5, d * 0.5
    sx, sz = w * 0.22, d * 0.24
    pts = [
        (-hw, -hd),
        (hw - sx, -hd),
        (hw - sx, -hd + sz),
        (hw, -hd + sz),
        (hw, hd),
        (-hw + sx, hd),
        (-hw + sx, hd - sz),
        (-hw, hd - sz),
    ]
    return _transform_poly(pts, cx, cz, rot_deg)


def _poly_chamfer_rect(
    cx: float,
    cz: float,
    w: float,
    d: float,
    chamfer: float | None = None,
    rot_deg: float = 0.0,
) -> list[list[float]]:
    """8-vertex chamfered-corner architectural footprint."""
    hw, hd = w * 0.5, d * 0.5
    c = chamfer if chamfer is not None else min(w, d) * 0.20
    pts = [
        (-hw + c, -hd),
        (hw - c, -hd),
        (hw, -hd + c),
        (hw, hd - c),
        (hw - c, hd),
        (-hw + c, hd),
        (-hw, hd - c),
        (-hw, -hd + c),
    ]
    return _transform_poly(pts, cx, cz, rot_deg)


def _poly_notched(
    cx: float,
    cz: float,
    w: float,
    d: float,
    rot_deg: float = 0.0,
) -> list[list[float]]:
    """8-vertex recessed-entryway commercial/residential footprint."""
    hw, hd = w * 0.5, d * 0.5
    nw, nd = w * 0.34, d * 0.24
    pts = [
        (-hw, -hd),
        (hw, -hd),
        (hw, hd),
        (nw * 0.5, hd),
        (nw * 0.5, hd - nd),
        (-nw * 0.5, hd - nd),
        (-nw * 0.5, hd),
        (-hw, hd),
    ]
    return _transform_poly(pts, cx, cz, rot_deg)


def _poly_pent_corner(
    cx: float,
    cz: float,
    w: float,
    d: float,
    rot_deg: float = 0.0,
) -> list[list[float]]:
    """5-vertex corner-splayed urban plot footprint."""
    hw, hd = w * 0.5, d * 0.5
    cut = min(w, d) * 0.30
    pts = [
        (-hw, -hd),
        (hw - cut, -hd),
        (hw, -hd + cut),
        (hw, hd),
        (-hw, hd),
    ]
    return _transform_poly(pts, cx, cz, rot_deg)


# ---------------------------------------------------------------------------
# Building & Urban Preset Construction Helpers
# ---------------------------------------------------------------------------
_SHAPE_CELL_MASKS: dict[str, list[list[int]]] = {
    "L-Shape": [[1, 1, 0], [1, 1, 0], [1, 1, 1]],
    "U-Shape": [[1, 1, 1], [1, 0, 1], [1, 0, 1]],
    "T-Shape": [[1, 1, 1], [0, 1, 0], [0, 1, 0]],
    "Stepped": [[1, 1, 0], [1, 1, 1], [0, 1, 1]],
    "H-Shape": [[1, 0, 1], [1, 1, 1], [1, 0, 1]],
    "Rect": [[1, 1], [1, 1]],
}


def _polygon_from_cell_mask(
    cell_mask: list[list[int]],
    bay_w: float,
    bay_d: float,
    cx: float,
    cz: float,
    rot_deg: float = 0.0,
) -> list[list[float]]:
    """Trace the exact outer 2D polygon of an occupied cell_mask scaled by (bay_w, bay_d)."""
    ny = len(cell_mask)
    nx = len(cell_mask[0]) if ny > 0 else 0
    active = {
        (iy, ix)
        for iy in range(ny)
        for ix in range(nx)
        if int(cell_mask[iy][ix]) != 0
    }
    if not active:
        return _transform_poly(
            [(-bay_w, -bay_d), (bay_w, -bay_d), (bay_w, bay_d), (-bay_w, bay_d)],
            cx,
            cz,
            rot_deg,
        )

    adj: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for iy, ix in active:
        edges: list[tuple[tuple[int, int], tuple[int, int]]] = []
        if (iy - 1, ix) not in active:
            edges.append(((ix, iy), (ix + 1, iy)))
        if (iy, ix + 1) not in active:
            edges.append(((ix + 1, iy), (ix + 1, iy + 1)))
        if (iy + 1, ix) not in active:
            edges.append(((ix + 1, iy + 1), (ix, iy + 1)))
        if (iy, ix - 1) not in active:
            edges.append(((ix, iy + 1), (ix, iy)))
        for u, v in edges:
            adj.setdefault(u, []).append(v)

    start = min(adj.keys(), key=lambda p: (p[1], p[0]))
    loop: list[tuple[int, int]] = [start]
    curr = start
    prev: tuple[int, int] | None = None
    max_steps = (nx + 1) * (ny + 1) * 4 + 16
    for _ in range(max_steps):
        cands = adj.get(curr, [])
        if not cands:
            break
        if len(cands) == 1 or prev is None:
            nxt = cands[0]
        else:
            dx_in, dy_in = curr[0] - prev[0], curr[1] - prev[1]
            # Prefer clockwise right-turn to keep outer boundary simple at diagonal touches
            nxt = min(
                cands,
                key=lambda p: (
                    (dx_in * (p[1] - curr[1]) - dy_in * (p[0] - curr[0])) <= 0,
                    p,
                ),
            )
        adj[curr].remove(nxt)
        if nxt == start:
            break
        loop.append(nxt)
        prev = curr
        curr = nxt

    # Remove collinear midpoints along straight grid edges
    simplified: list[tuple[int, int]] = []
    n_pts = len(loop)
    for i in range(n_pts):
        p0 = loop[(i - 1) % n_pts]
        p1 = loop[i]
        p2 = loop[(i + 1) % n_pts]
        if (p1[0] - p0[0]) * (p2[1] - p1[1]) - (p1[1] - p0[1]) * (p2[0] - p1[0]) != 0:
            simplified.append(p1)

    pts_src = simplified if len(simplified) >= 3 else loop
    local_pts = [
        ((gx - nx * 0.5) * float(bay_w), (gy - ny * 0.5) * float(bay_d))
        for gx, gy in pts_src
    ]
    return _transform_poly(local_pts, cx, cz, rot_deg)


def _compute_story_heights(
    stories: int,
    facade_style: str,
    has_open_ground_floor: bool,
    target_height_m: float | None = None,
) -> list[float]:
    """Return exact story_heights list of length `stories` summing exactly to height_m."""
    n = max(1, int(stories))
    ground_h = 4.0 if has_open_ground_floor else 3.5
    upper_h = 3.35 if facade_style in ("modern_glass", "university_campus") else 3.15
    if target_height_m is None:
        return [round(ground_h, 2)] + [round(upper_h, 2)] * (n - 1)

    total = round(max(3.0 * n, float(target_height_m)), 2)
    if n == 1:
        return [total]

    g_h = round(min(max(ground_h, total / n), total - 2.8 * (n - 1)), 2)
    u_h = round((total - g_h) / (n - 1), 2)
    heights = [g_h] + [u_h] * (n - 1)
    diff = round(total - sum(heights), 2)
    if abs(diff) > 1e-6:
        heights[-1] = round(heights[-1] + diff, 2)
    return heights


def _point_in_polygon(px: float, pz: float, poly: list[list[float]]) -> bool:
    """Ray-casting point-in-polygon test in 2D (x, z)."""
    inside = False
    n = len(poly)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, zi = float(poly[i][0]), float(poly[i][1])
        xj, zj = float(poly[j][0]), float(poly[j][1])
        if ((zi > pz) != (zj > pz)) and (
            px < (xj - xi) * (pz - zi) / ((zj - zi) if abs(zj - zi) > 1e-12 else 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def _infer_footprint_shape(footprint_m: list[list[float]]) -> str:
    """Infer architectural footprint shape ('Rect', 'L-Shape', 'U-Shape', 'T-Shape', 'Stepped', 'H-Shape')."""
    if not footprint_m or len(footprint_m) < 5:
        return "Rect"

    xs = [float(p[0]) for p in footprint_m]
    zs = [float(p[1]) for p in footprint_m]
    min_x, max_x = min(xs), max(xs)
    min_z, max_z = min(zs), max(zs)
    dx = max_x - min_x
    dz = max_z - min_z
    if dx <= 1e-3 or dz <= 1e-3:
        return "Rect"

    occ = [
        [
            1
            if _point_in_polygon(
                min_x + ((ix + 0.5) / 3.0) * dx,
                min_z + ((iy + 0.5) / 3.0) * dz,
                footprint_m,
            )
            else 0
            for ix in range(3)
        ]
        for iy in range(3)
    ]
    total = sum(sum(row) for row in occ)
    if total >= 9 or total == 0:
        return "Rect"

    if (occ[0][1] == 0 and occ[2][1] == 0) or (occ[1][0] == 0 and occ[1][2] == 0):
        return "H-Shape"

    if (
        (occ[2][1] == 0 and occ[2][0] == 1 and occ[2][2] == 1)
        or (occ[0][1] == 0 and occ[0][0] == 1 and occ[0][2] == 1)
        or (occ[1][0] == 0 and occ[0][0] == 1 and occ[2][0] == 1)
        or (occ[1][2] == 0 and occ[0][2] == 1 and occ[2][2] == 1)
    ):
        return "U-Shape"

    if (occ[0][0] == 0 and occ[2][2] == 0 and occ[0][2] == 1 and occ[2][0] == 1) or (
        occ[0][2] == 0 and occ[2][0] == 0 and occ[0][0] == 1 and occ[2][2] == 1
    ):
        return "Stepped"

    if (
        (occ[2][0] == 0 and occ[2][2] == 0 and occ[2][1] == 1)
        or (occ[0][0] == 0 and occ[0][2] == 0 and occ[0][1] == 1)
        or (occ[0][0] == 0 and occ[2][0] == 0 and occ[1][0] == 1)
        or (occ[0][2] == 0 and occ[2][2] == 0 and occ[1][2] == 1)
    ):
        return "T-Shape"

    if len(footprint_m) >= 10:
        return "H-Shape"
    return "L-Shape"


def _estimate_polygon_rotation_rad(footprint_m: list[list[float]]) -> float:
    """Estimate dominant orientation angle (radians) of a polygon from its longest edge."""
    if len(footprint_m) < 2:
        return 0.0
    best_len = 0.0
    best_ang = 0.0
    n = len(footprint_m)
    for i in range(n):
        x1, z1 = float(footprint_m[i][0]), float(footprint_m[i][1])
        x2, z2 = float(footprint_m[(i + 1) % n][0]), float(footprint_m[(i + 1) % n][1])
        seg_len = math.hypot(x2 - x1, z2 - z1)
        if seg_len > best_len:
            best_len = seg_len
            ang = math.atan2(z2 - z1, x2 - x1)
            # Fold to [-pi/4, pi/4] relative to cardinal axes
            while ang > math.pi * 0.25:
                ang -= math.pi * 0.5
            while ang < -math.pi * 0.25:
                ang += math.pi * 0.5
            best_ang = ang
    return round(best_ang, 6)


def _make_building(
    bid: str,
    name: str,
    category: str,
    stories: int,
    footprint_m: list[list[float]],
    occupants: int,
    facade_style: FacadeStyle,
    has_open_ground_floor: bool = False,
    landmark: bool = False,
    solar_rooftop: bool = False,
    height_m: float | None = None,
    priority_weight: float | None = None,
    footprint_shape: str | None = None,
    preset_id: str | None = None,
    cell_mask: list[list[int]] | None = None,
    bay_w: float | None = None,
    bay_d: float | None = None,
    story_heights: list[float] | None = None,
    rotation_rad: float | None = None,
) -> dict[str, Any]:
    """Build a standardized Tier 1 building dictionary with Single-Source-of-Truth geometry."""
    area_m2 = round(_polygon_area_m2(footprint_m), 1)
    centroid_m = _polygon_centroid_m(footprint_m)

    if story_heights is not None and len(story_heights) > 0:
        resolved_story_heights = [round(float(h), 2) for h in story_heights]
        resolved_stories = len(resolved_story_heights)
    else:
        resolved_stories = max(1, int(stories))
        resolved_story_heights = _compute_story_heights(
            resolved_stories, facade_style, has_open_ground_floor, height_m
        )
    resolved_height = round(sum(resolved_story_heights), 2)

    resolved_shape = footprint_shape or _infer_footprint_shape(footprint_m)
    if cell_mask is not None:
        resolved_mask = [[int(v) for v in row] for row in cell_mask]
    else:
        canonical = _SHAPE_CELL_MASKS.get(resolved_shape, _SHAPE_CELL_MASKS["Rect"])
        resolved_mask = [list(row) for row in canonical]

    ny = max(1, len(resolved_mask))
    nx = max(1, len(resolved_mask[0]) if resolved_mask else 2)
    if bay_w is not None and bay_d is not None:
        resolved_bw = round(float(bay_w), 2)
        resolved_bd = round(float(bay_d), 2)
    else:
        xs = [float(p[0]) for p in footprint_m] or [0.0, 12.0]
        zs = [float(p[1]) for p in footprint_m] or [0.0, 10.0]
        resolved_bw = round(max(3.5, (max(xs) - min(xs)) / nx), 2)
        resolved_bd = round(max(3.5, (max(zs) - min(zs)) / ny), 2)

    resolved_rot = (
        round(float(rotation_rad), 6)
        if rotation_rad is not None
        else _estimate_polygon_rotation_rad(footprint_m)
    )

    if priority_weight is None:
        if "clinic" in category.lower() or "hospital" in category.lower() or "medical" in category.lower():
            priority_weight = 1.75
        elif "school" in category.lower() or "university" in category.lower() or "library" in category.lower() or "aerospace" in category.lower():
            priority_weight = 1.60
        elif "auditorium" in category.lower() or "mosque" in category.lower() or landmark:
            priority_weight = 1.50
        elif has_open_ground_floor:
            priority_weight = 1.25
        else:
            priority_weight = 1.05

    return {
        "id": bid,
        "name": name,
        "category": category,
        "stories": int(resolved_stories),
        "story_heights": resolved_story_heights,
        "height_m": resolved_height,
        "occupants": int(occupants),
        "has_open_ground_floor": bool(has_open_ground_floor),
        "soft_story": bool(has_open_ground_floor),
        "facade_style": facade_style,
        "footprint_shape": resolved_shape,
        "cell_mask": resolved_mask,
        "bay_w": resolved_bw,
        "bay_d": resolved_bd,
        "rotation_rad": resolved_rot,
        "preset_id": preset_id,
        "landmark": bool(landmark),
        "solar_rooftop": bool(solar_rooftop),
        "footprint_m": footprint_m,
        "centroid_m": centroid_m,
        "area_m2": area_m2,
        "priority_weight": round(float(priority_weight), 2),
    }


def _make_grid_building(
    bid: str,
    name: str,
    category: str,
    stories: int,
    cx: float,
    cz: float,
    w: float,
    d: float,
    footprint_shape: str,
    facade_style: FacadeStyle,
    occupants: int,
    has_open_ground_floor: bool = False,
    landmark: bool = False,
    solar_rooftop: bool = False,
    height_m: float | None = None,
    priority_weight: float | None = None,
    rot_deg: float = 0.0,
    preset_id: str | None = None,
) -> dict[str, Any]:
    """Construct a Single-Source-of-Truth building whose footprint_m matches cell_mask * (bay_w, bay_d)."""
    shape_key = footprint_shape if footprint_shape in _SHAPE_CELL_MASKS else "Rect"
    mask = [list(row) for row in _SHAPE_CELL_MASKS[shape_key]]
    ny = len(mask)
    nx = len(mask[0])
    bay_w = round(max(3.5, float(w) / nx), 2)
    bay_d = round(max(3.5, float(d) / ny), 2)
    footprint_m = _polygon_from_cell_mask(mask, bay_w, bay_d, cx, cz, rot_deg=rot_deg)
    return _make_building(
        bid=bid,
        name=name,
        category=category,
        stories=stories,
        footprint_m=footprint_m,
        occupants=occupants,
        facade_style=facade_style,
        has_open_ground_floor=has_open_ground_floor,
        landmark=landmark,
        solar_rooftop=solar_rooftop,
        height_m=height_m,
        priority_weight=priority_weight,
        footprint_shape=shape_key,
        preset_id=preset_id,
        cell_mask=mask,
        bay_w=bay_w,
        bay_d=bay_d,
        rotation_rad=math.radians(rot_deg),
    )


def _populate_neighborhood_ring(
    prefix: str,
    slots: list[tuple[float, float, float, float, float, str]],
    templates: list[tuple[str, str, int, FacadeStyle, bool, bool, int]],
    existing_count: int,
) -> list[dict[str, Any]]:
    """Fill non-overlapping urban block slots with varied cell-mask-matched buildings."""
    out: list[dict[str, Any]] = []
    shape_cycle = ["L-Shape", "U-Shape", "Rect", "Stepped", "T-Shape", "H-Shape"]
    for idx, (cx, cz, w, d, rot_deg, suffix) in enumerate(slots):
        tpl = templates[idx % len(templates)]
        name_fmt, category, stories, style, soft, solar, occ_base = tpl
        shape_name = shape_cycle[(idx + existing_count) % len(shape_cycle)]
        bldg = _make_grid_building(
            bid=f"{prefix}_blk_{idx + 1:02d}",
            name=name_fmt.format(num=idx + 1, suffix=suffix),
            category=category,
            stories=stories,
            cx=cx,
            cz=cz,
            w=w,
            d=d,
            footprint_shape=shape_name,
            facade_style=style,
            occupants=max(24, int(occ_base)),
            has_open_ground_floor=soft,
            landmark=False,
            solar_rooftop=solar,
            rot_deg=rot_deg,
        )
        bldg["occupants"] = max(24, int(round(occ_base + (bldg["area_m2"] / 220.0) * stories * 9.0)))
        out.append(bldg)
    return out


# ---------------------------------------------------------------------------
# Automated Zero-Overlap & Non-Clipping Geometry Audit
# ---------------------------------------------------------------------------
def _poly_bbox(poly: list[list[float]]) -> tuple[float, float, float, float]:
    xs = [float(p[0]) for p in poly]
    zs = [float(p[1]) for p in poly]
    return min(xs), max(xs), min(zs), max(zs)


def _on_segment(p: list[float], q: list[float], r: list[float]) -> bool:
    return (
        min(p[0], r[0]) - 1e-9 <= q[0] <= max(p[0], r[0]) + 1e-9
        and min(p[1], r[1]) - 1e-9 <= q[1] <= max(p[1], r[1]) + 1e-9
    )


def _orient(p: list[float], q: list[float], r: list[float]) -> int:
    val = (q[1] - p[1]) * (r[0] - q[0]) - (q[0] - p[0]) * (r[1] - q[1])
    if abs(val) < 1e-9:
        return 0
    return 1 if val > 0 else 2


def _segments_intersect(p1: list[float], q1: list[float], p2: list[float], q2: list[float]) -> bool:
    o1 = _orient(p1, q1, p2)
    o2 = _orient(p1, q1, q2)
    o3 = _orient(p2, q2, p1)
    o4 = _orient(p2, q2, q1)
    if o1 != o2 and o3 != o4:
        return True
    if o1 == 0 and _on_segment(p1, p2, q1):
        return True
    if o2 == 0 and _on_segment(p1, q2, q1):
        return True
    if o3 == 0 and _on_segment(p2, p1, q2):
        return True
    if o4 == 0 and _on_segment(p2, q1, q2):
        return True
    return False


def _point_to_segment_dist(px: float, pz: float, ax: float, az: float, bx: float, bz: float) -> float:
    dx = bx - ax
    dz = bz - az
    len2 = dx * dx + dz * dz
    if len2 <= 1e-12:
        return math.hypot(px - ax, pz - az)
    t = max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / len2))
    return math.hypot(px - (ax + t * dx), pz - (az + t * dz))


def _polygon_clearance_m(poly_a: list[list[float]], poly_b: list[list[float]]) -> float:
    """Exact minimum 2D Euclidean clearance (m) between two polygons; 0.0 if overlapping/nested."""
    if len(poly_a) < 3 or len(poly_b) < 3:
        return float("inf")

    min_ax, max_ax, min_az, max_az = _poly_bbox(poly_a)
    min_bx, max_bx, min_bz, max_bz = _poly_bbox(poly_b)
    dx_gap = max(0.0, max(min_ax - max_bx, min_bx - max_ax))
    dz_gap = max(0.0, max(min_az - max_bz, min_bz - max_az))
    aabb_dist = math.hypot(dx_gap, dz_gap)
    if aabb_dist >= 3.5:
        return aabb_dist

    na, nb = len(poly_a), len(poly_b)
    for i in range(na):
        a1, a2 = poly_a[i], poly_a[(i + 1) % na]
        for j in range(nb):
            if _segments_intersect(a1, a2, poly_b[j], poly_b[(j + 1) % nb]):
                return 0.0

    if _point_in_polygon(poly_a[0][0], poly_a[0][1], poly_b) or _point_in_polygon(
        poly_b[0][0], poly_b[0][1], poly_a
    ):
        return 0.0

    best = float("inf")
    for p in poly_a:
        for j in range(nb):
            b1, b2 = poly_b[j], poly_b[(j + 1) % nb]
            d = _point_to_segment_dist(p[0], p[1], b1[0], b1[1], b2[0], b2[1])
            if d < best:
                best = d
    for p in poly_b:
        for i in range(na):
            a1, a2 = poly_a[i], poly_a[(i + 1) % na]
            d = _point_to_segment_dist(p[0], p[1], a1[0], a1[1], a2[0], a2[1])
            if d < best:
                best = d
    return best


def _polygon_road_violation(
    poly: list[list[float]],
    roads: list[dict[str, Any]],
    setback_m: float = 2.05,
) -> tuple[float, float, float]:
    """Return (worst_deficit_m, push_ux, push_uz) against all road polylines."""
    if len(poly) < 3 or not roads:
        return 0.0, 0.0, 0.0

    min_px, max_px, min_pz, max_pz = _poly_bbox(poly)
    pcx, pcz = _polygon_centroid_m(poly)
    np_len = len(poly)
    worst_deficit = 0.0
    push_x, push_z = 0.0, 0.0

    for road in roads:
        pts = road.get("points_m") or []
        req_dist = float(road.get("width_m", 12.0)) * 0.5 + setback_m
        for k in range(len(pts) - 1):
            ax, az = float(pts[k][0]), float(pts[k][1])
            bx, bz = float(pts[k + 1][0]), float(pts[k + 1][1])
            if (
                max(ax, bx) + req_dist < min_px
                or min(ax, bx) - req_dist > max_px
                or max(az, bz) + req_dist < min_pz
                or min(az, bz) - req_dist > max_pz
            ):
                continue

            min_d = float("inf")
            seg_a = [ax, az]
            seg_b = [bx, bz]
            for i in range(np_len):
                if _segments_intersect(poly[i], poly[(i + 1) % np_len], seg_a, seg_b):
                    min_d = 0.0
                    break
            if min_d > 0.0 and (
                _point_in_polygon(ax, az, poly) or _point_in_polygon(bx, bz, poly)
            ):
                min_d = 0.0
            if min_d > 0.0:
                for p in poly:
                    min_d = min(min_d, _point_to_segment_dist(p[0], p[1], ax, az, bx, bz))
                for i in range(np_len):
                    p1, p2 = poly[i], poly[(i + 1) % np_len]
                    min_d = min(
                        min_d,
                        _point_to_segment_dist(ax, az, p1[0], p1[1], p2[0], p2[1]),
                        _point_to_segment_dist(bx, bz, p1[0], p1[1], p2[0], p2[1]),
                    )

            deficit = req_dist - min_d
            if deficit > worst_deficit:
                worst_deficit = deficit
                dx, dz = bx - ax, bz - az
                slen = math.hypot(dx, dz) or 1.0
                t = max(0.0, min(1.0, ((pcx - ax) * dx + (pcz - az) * dz) / (slen * slen)))
                qx, qz = ax + t * dx, az + t * dz
                vx, vz = pcx - qx, pcz - qz
                vlen = math.hypot(vx, vz)
                if vlen > 1e-6:
                    push_x, push_z = vx / vlen, vz / vlen
                else:
                    push_x, push_z = -dz / slen, dx / slen

    return worst_deficit, push_x, push_z


def sanitize_city_layout(
    buildings: list[dict[str, Any]],
    roads: list[dict[str, Any]],
    min_building_sep_m: float = 3.05,
    min_road_setback_m: float = 2.05,
) -> list[dict[str, Any]]:
    """Deterministically audit and repair a city layout so every building has >= 3.0m
    separation from every other building and >= 2.0m setback from road half-widths.
    """
    if not buildings:
        return []

    indexed = [(idx, dict(b)) for idx, b in enumerate(buildings)]
    # Place landmarks first so hero buildings stay anchored in place
    ordered = sorted(
        indexed,
        key=lambda item: (0 if item[1].get("landmark") else 1, item[0]),
    )

    accepted: list[tuple[int, dict[str, Any]]] = []
    accepted_polys: list[tuple[list[list[float]], tuple[float, float, float, float]]] = []

    def _is_valid(poly: list[list[float]]) -> bool:
        deficit, _, _ = _polygon_road_violation(poly, roads, setback_m=min_road_setback_m)
        if deficit > 0.0:
            return False
        bbox = _poly_bbox(poly)
        for other_poly, ob in accepted_polys:
            dx_gap = max(0.0, max(bbox[0] - ob[1], ob[0] - bbox[1]))
            dz_gap = max(0.0, max(bbox[2] - ob[3], ob[2] - bbox[3]))
            if math.hypot(dx_gap, dz_gap) >= min_building_sep_m:
                continue
            if _polygon_clearance_m(poly, other_poly) < min_building_sep_m:
                return False
        return True

    compass = [
        (1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0),
        (0.7071, 0.7071), (-0.7071, 0.7071), (0.7071, -0.7071), (-0.7071, -0.7071),
    ]

    for orig_idx, b in ordered:
        orig_poly = [[float(p[0]), float(p[1])] for p in (b.get("footprint_m") or [])]
        if len(orig_poly) < 3:
            continue

        if _is_valid(orig_poly):
            accepted.append((orig_idx, b))
            accepted_polys.append((orig_poly, _poly_bbox(orig_poly)))
            continue

        # Build deterministic shift candidates: first push out of road/building conflict, then spiral search
        candidates: list[tuple[float, float]] = []
        r_def, rx, rz = _polygon_road_violation(orig_poly, roads, setback_m=min_road_setback_m)
        if r_def > 0.0:
            for extra in (0.5, 2.0, 4.0, 7.0):
                d = r_def + extra
                candidates.append((rx * d, rz * d))

        bcx, bcz = _polygon_centroid_m(orig_poly)
        for other_poly, _ in accepted_polys:
            if _polygon_clearance_m(orig_poly, other_poly) < min_building_sep_m:
                ocx, ocz = _polygon_centroid_m(other_poly)
                vx, vz = bcx - ocx, bcz - ocz
                vlen = math.hypot(vx, vz) or 1.0
                for step in (3.5, 6.5, 10.0, 14.0):
                    candidates.append(((vx / vlen) * step, (vz / vlen) * step))
                break

        for dist in (2.5, 4.5, 7.0, 10.0, 14.0, 19.0, 25.0):
            for ux, uz in compass:
                candidates.append((ux * dist, uz * dist))

        placed = False
        for dx, dz in candidates:
            shifted = [[round(p[0] + dx, 2), round(p[1] + dz, 2)] for p in orig_poly]
            if _is_valid(shifted):
                b["footprint_m"] = shifted
                b["centroid_m"] = _polygon_centroid_m(shifted)
                b["area_m2"] = round(_polygon_area_m2(shifted), 1)
                accepted.append((orig_idx, b))
                accepted_polys.append((shifted, _poly_bbox(shifted)))
                placed = True
                break

        if not placed:
            # Unresolvable overlap or road-bound artifact -> prune deterministically
            continue

    accepted.sort(key=lambda item: item[0])
    return [b for _, b in accepted]


# ---------------------------------------------------------------------------
# Six Authentic Pakistani Presets (38–48 non-box buildings each)
# ---------------------------------------------------------------------------
def _build_air_uni_kharian() -> dict[str, Any]:
    """Preset 1: Air University Kharian Campus · Baharwal Rd, Panjan Kasana (open rural campus)."""
    roads = [
        {"id": "r_baharwal", "name": "Baharwal Road", "width_m": 16.0, "points_m": [[-270.0, 98.0], [270.0, 98.0]]},
        {"id": "r_spine", "name": "Air University Entrance Avenue", "width_m": 13.0, "points_m": [[0.0, -235.0], [0.0, 230.0]]},
        {"id": "r_crescent", "name": "Academic Loop Road", "width_m": 10.0, "points_m": [[-195.0, -88.0], [195.0, -88.0]]},
        {"id": "r_west_srv", "name": "West Campus Service Road", "width_m": 9.0, "points_m": [[-172.0, -220.0], [-172.0, 215.0]]},
        {"id": "r_east_srv", "name": "NASTP Campus Access Road", "width_m": 9.0, "points_m": [[172.0, -220.0], [172.0, 215.0]]},
        {"id": "r_panjan_link", "name": "Panjan Kasana Village Link", "width_m": 8.0, "points_m": [[-260.0, 200.0], [260.0, 200.0]]},
    ]
    parks = [
        {"id": "pk_quad", "name": "Central Campus Quad Lawn", "kind": "lawn", "polygon_m": [[-56.0, -74.0], [-14.0, -74.0], [-14.0, -14.0], [-56.0, -14.0]]},
        {"id": "pk_sports", "name": "University Sports Oval", "kind": "lawn", "polygon_m": [[20.0, -206.0], [136.0, -206.0], [136.0, -116.0], [20.0, -116.0]]},
        {"id": "pk_greenbelt", "name": "Baharwal Rd Rural Greenbelt", "kind": "greenbelt", "polygon_m": [[-255.0, 78.0], [255.0, 78.0], [255.0, 86.0], [-255.0, 86.0]]},
        {"id": "pk_rural_west", "name": "Panjan Kasana Agricultural Green (West)", "kind": "lawn", "polygon_m": [[-255.0, -195.0], [-192.0, -195.0], [-192.0, -108.0], [-255.0, -108.0]]},
        {"id": "pk_rural_east", "name": "Panjan Kasana Agricultural Green (East)", "kind": "lawn", "polygon_m": [[192.0, -195.0], [255.0, -195.0], [255.0, -108.0], [192.0, -108.0]]},
        {"id": "pk_parking_main", "name": "Main Campus Visitor Parking", "kind": "plaza", "polygon_m": [[-136.0, 50.0], [-56.0, 50.0], [-56.0, 74.0], [-136.0, 74.0]]},
        {"id": "pk_parking_nastp", "name": "NASTP & Auditorium Parking Area", "kind": "plaza", "polygon_m": [[56.0, 50.0], [136.0, 50.0], [136.0, 74.0], [56.0, 74.0]]},
    ]
    buildings = [
        _make_grid_building(
            "au_main_academic",
            "Air University Main Academic Block",
            "University Academic",
            stories=3,
            cx=-96.0,
            cz=-40.0,
            w=39.0,
            d=30.0,
            footprint_shape="U-Shape",
            facade_style="university_campus",
            occupants=420,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            height_m=11.4,
            priority_weight=1.75,
        ),
        _make_grid_building(
            "au_nastp_block",
            "NASTP Kharian Block",
            "Aerospace & Tech Campus",
            stories=4,
            cx=66.0,
            cz=-42.0,
            w=36.0,
            d=30.0,
            footprint_shape="Stepped",
            facade_style="modern_glass",
            occupants=280,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            height_m=14.8,
            priority_weight=1.70,
        ),
        _make_grid_building(
            "au_auditorium",
            "AU Auditorium",
            "University Assembly",
            stories=2,
            cx=62.0,
            cz=24.0,
            w=32.0,
            d=24.0,
            footprint_shape="Rect",
            facade_style="university_campus",
            occupants=320,
            has_open_ground_floor=True,
            landmark=True,
            solar_rooftop=False,
            height_m=9.2,
            priority_weight=1.65,
        ),
        _make_grid_building(
            "au_mosque",
            "Prayer Hall / Mosque",
            "Civic / Mosque",
            stories=2,
            cx=128.0,
            cz=-44.0,
            w=22.0,
            d=20.0,
            footprint_shape="Rect",
            facade_style="civic_clinic",
            occupants=220,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=False,
            height_m=8.4,
            priority_weight=1.55,
        ),
        _make_grid_building(
            "au_admin_wing",
            "Campus Admin & Registrar Wing",
            "University Admin",
            stories=3,
            cx=-96.0,
            cz=22.0,
            w=30.0,
            d=24.0,
            footprint_shape="L-Shape",
            facade_style="university_campus",
            occupants=175,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            height_m=10.8,
            priority_weight=1.60,
        ),
        _make_grid_building(
            "au_eng_cs_wing",
            "Engineering & Avionics Wing",
            "University Engineering",
            stories=4,
            cx=-138.0,
            cz=-42.0,
            w=30.0,
            d=26.0,
            footprint_shape="L-Shape",
            facade_style="university_campus",
            occupants=240,
            has_open_ground_floor=True,
            landmark=False,
            solar_rooftop=True,
            height_m=14.4,
            priority_weight=1.65,
        ),
        _make_grid_building(
            "au_central_library",
            "Central Library & Digital Archive",
            "University Library",
            stories=3,
            cx=-42.0,
            cz=22.0,
            w=28.5,
            d=24.0,
            footprint_shape="T-Shape",
            facade_style="university_campus",
            occupants=190,
            has_open_ground_floor=False,
            landmark=False,
            solar_rooftop=True,
            height_m=10.8,
            priority_weight=1.55,
        ),
        _make_grid_building(
            "au_hostel_a",
            "Men's Hostel Wing A",
            "Residential Hostel",
            stories=3,
            cx=-108.0,
            cz=-154.0,
            w=36.0,
            d=27.0,
            footprint_shape="H-Shape",
            facade_style="residential_block",
            occupants=195,
            has_open_ground_floor=False,
            landmark=False,
            solar_rooftop=True,
        ),
        _make_grid_building(
            "au_hostel_b",
            "Women's Hostel Wing B",
            "Residential Hostel",
            stories=3,
            cx=-42.0,
            cz=-154.0,
            w=30.0,
            d=27.0,
            footprint_shape="U-Shape",
            facade_style="residential_block",
            occupants=180,
            has_open_ground_floor=False,
            landmark=False,
            solar_rooftop=True,
            rot_deg=180.0,
        ),
        _make_grid_building(
            "au_hostel_faculty",
            "Faculty Hostel & Guest Wing",
            "Residential Hostel",
            stories=2,
            cx=-138.0,
            cz=22.0,
            w=24.0,
            d=21.0,
            footprint_shape="L-Shape",
            facade_style="residential_block",
            occupants=85,
            has_open_ground_floor=False,
            landmark=False,
            solar_rooftop=True,
        ),
        _make_grid_building(
            "au_cafeteria",
            "Student Cafeteria & Commons",
            "Campus Dining",
            stories=2,
            cx=128.0,
            cz=22.0,
            w=24.0,
            d=21.0,
            footprint_shape="Rect",
            facade_style="university_campus",
            occupants=145,
            has_open_ground_floor=True,
            landmark=False,
            solar_rooftop=False,
        ),
        _make_grid_building(
            "au_medical_unit",
            "Campus Medical Dispensary",
            "Essential Clinic",
            stories=2,
            cx=214.0,
            cz=-44.0,
            w=24.0,
            d=21.0,
            footprint_shape="T-Shape",
            facade_style="civic_clinic",
            occupants=75,
            has_open_ground_floor=False,
            landmark=False,
            solar_rooftop=True,
            priority_weight=1.75,
        ),
        _make_grid_building(
            "au_aerospace_lab",
            "Aerospace Structures & Propulsion Lab",
            "University Lab",
            stories=2,
            cx=214.0,
            cz=22.0,
            w=28.0,
            d=22.0,
            footprint_shape="Rect",
            facade_style="university_campus",
            occupants=110,
            has_open_ground_floor=False,
            landmark=False,
            solar_rooftop=True,
        ),
        _make_grid_building(
            "au_gatehouse",
            "Baharwal Rd Main Gatehouse",
            "Campus Security",
            stories=2,
            cx=-24.0,
            cz=68.0,
            w=18.0,
            d=14.0,
            footprint_shape="Rect",
            facade_style="civic_clinic",
            occupants=32,
            has_open_ground_floor=False,
            landmark=False,
            solar_rooftop=False,
        ),
    ]

    # Spaced open-campus research annexes & Panjan Kasana rural village structures (NO crowded city plazas/apartments)
    slots = [
        # West Campus & Panjan Kasana rural frontage
        (-216.0, -48.0, 26.0, 20.0, 0.0, "West Campus"),
        (-216.0, 24.0, 26.0, 20.0, 0.0, "West Campus"),
        (-216.0, 146.0, 26.0, 20.0, 4.0, "Panjan Kasana"),
        (-216.0, 232.0, 24.0, 18.0, -3.0, "Panjan Kasana"),
        # South of Baharwal Road (open rural village clusters with wide green spacing)
        (-128.0, 146.0, 24.0, 18.0, 0.0, "Baharwal South"),
        (-54.0, 146.0, 26.0, 20.0, 0.0, "Baharwal South"),
        (54.0, 146.0, 26.0, 20.0, 0.0, "Baharwal South"),
        (128.0, 146.0, 24.0, 18.0, 0.0, "Baharwal South"),
        (-128.0, 232.0, 24.0, 18.0, 0.0, "Panjan Kasana"),
        (-54.0, 232.0, 24.0, 18.0, 0.0, "Panjan Kasana"),
        (54.0, 232.0, 24.0, 18.0, 0.0, "Panjan Kasana"),
        (128.0, 232.0, 24.0, 18.0, 0.0, "Panjan Kasana"),
        # East NASTP / Rural margin
        (216.0, 146.0, 26.0, 20.0, -4.0, "East Rural"),
        (216.0, 232.0, 24.0, 18.0, 3.0, "East Rural"),
        # North campus perimeter (spaced around hostels & sports oval)
        (-128.0, -214.0, 26.0, 20.0, 0.0, "North Campus"),
        (-54.0, -214.0, 26.0, 20.0, 0.0, "North Campus"),
        (-128.0, -114.0, 24.0, 18.0, 0.0, "Academic North"),
        (128.0, -114.0, 24.0, 18.0, 0.0, "NASTP North"),
    ]
    templates = [
        ("Panjan Kasana Rural Homestead #{num}", "Residential Block", 3, "residential_block", False, False, 42),
        ("Campus Research Annex #{num}", "University Lab", 3, "university_campus", False, True, 75),
        ("Faculty Quarters Wing #{num}", "Residential Block", 3, "residential_block", True, True, 58),
        ("NASTP Innovation Hangar #{num}", "Aerospace & Tech Campus", 3, "modern_glass", False, True, 90),
        ("Kharian Rural Health Post #{num}", "Essential Clinic", 2, "civic_clinic", False, True, 48),
        ("Campus Utility & Solar Pavilion #{num}", "University Lab", 2, "university_campus", False, True, 36),
    ]
    buildings.extend(_populate_neighborhood_ring("au", slots, templates, len(buildings)))

    return {
        "id": "air_uni_kharian",
        "title": "Air University Kharian Campus",
        "subtitle": "Baharwal Rd, Panjan Kasana · Open Rural Campus & NASTP Aerospace Corridor",
        "lat": 32.7647,
        "lon": 73.9063,
        "city_id": "gujrat",
        "default_site_class": "D",
        "default_pga_g": 0.34,
        "default_ground_motion_id": "islamabad_margalla_z3",
        "landmark_title": "Air University Main Academic Block",
        "road_names": [r["name"] for r in roads[:4]],
        "parks_m": parks,
        "roads_m": roads,
        "buildings": buildings,
        "source_mode": "curated_preset",
    }


def _build_google_pakistan_isb() -> dict[str, Any]:
    """Preset 2: Google Pakistan Office Hub · Blue Area Islamabad (~44 buildings)."""
    roads = [
        {"id": "r_jinnah", "name": "Jinnah Avenue", "width_m": 22.0, "points_m": [[-250.0, 0.0], [250.0, 0.0]]},
        {"id": "r_fazal", "name": "Fazal-e-Haq Road", "width_m": 14.0, "points_m": [[-250.0, 96.0], [250.0, 96.0]]},
        {"id": "r_ataturk", "name": "Ataturk Avenue", "width_m": 16.0, "points_m": [[0.0, -230.0], [0.0, 230.0]]},
        {"id": "r_blue_srv", "name": "Blue Area Service Rd", "width_m": 11.0, "points_m": [[-250.0, -96.0], [250.0, -96.0]]},
        {"id": "r_f6_link", "name": "F-6 Sector Link", "width_m": 10.0, "points_m": [[-136.0, -220.0], [-136.0, 220.0]]},
        {"id": "r_g6_link", "name": "G-6 Sector Link", "width_m": 10.0, "points_m": [[136.0, -220.0], [136.0, 220.0]]},
    ]
    parks = [
        {"id": "pk_jinnah_belt", "name": "Jinnah Avenue Greenbelt", "kind": "greenbelt", "polygon_m": [[-240.0, -16.0], [240.0, -16.0], [240.0, -8.0], [-240.0, -8.0]]},
        {"id": "pk_f6_park", "name": "F-6 Margalla Pocket Park", "kind": "lawn", "polygon_m": [[-116.0, -195.0], [-22.0, -195.0], [-22.0, -124.0], [-116.0, -124.0]]},
        {"id": "pk_g6_plaza", "name": "Blue Area Civic Plaza", "kind": "plaza", "polygon_m": [[22.0, 122.0], [116.0, 122.0], [116.0, 186.0], [22.0, 186.0]]},
    ]
    buildings = [
        _make_grid_building(
            "gpk_office_hub",
            "Google Pakistan Office Hub",
            "Tech Office Hub",
            stories=5,
            cx=-68.0,
            cz=-52.0,
            w=48.0,
            d=39.0,
            footprint_shape="Stepped",
            facade_style="modern_glass",
            occupants=320,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            height_m=20.0,
            priority_weight=1.70,
        ),
        _make_grid_building(
            "gpk_tech_annex",
            "Tech & Innovation Annex",
            "Tech Campus",
            stories=5,
            cx=68.0,
            cz=-52.0,
            w=42.0,
            d=36.0,
            footprint_shape="L-Shape",
            facade_style="modern_glass",
            occupants=220,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            height_m=19.8,
            priority_weight=1.55,
        ),
        _make_grid_building(
            "gpk_metro_plaza",
            "Blue Area Metro Bus Plaza",
            "Commercial Soft-Story",
            stories=4,
            cx=-68.0,
            cz=48.0,
            w=45.0,
            d=36.0,
            footprint_shape="U-Shape",
            facade_style="soft_story_plaza",
            occupants=245,
            has_open_ground_floor=True,
            landmark=True,
            solar_rooftop=False,
            height_m=15.6,
            priority_weight=1.60,
        ),
        _make_grid_building(
            "gpk_jinnah_tower_1",
            "Jinnah Avenue Corporate Tower",
            "Commercial High-Rise",
            stories=5,
            cx=68.0,
            cz=48.0,
            w=36.0,
            d=32.0,
            footprint_shape="Rect",
            facade_style="modern_glass",
            occupants=290,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            height_m=20.4,
        ),
        _make_grid_building(
            "gpk_polyclinic",
            "Blue Area Emergency Polyclinic",
            "Essential Clinic",
            stories=3,
            cx=68.0,
            cz=-152.0,
            w=36.0,
            d=30.0,
            footprint_shape="T-Shape",
            facade_style="civic_clinic",
            occupants=165,
            has_open_ground_floor=False,
            landmark=False,
            solar_rooftop=True,
            priority_weight=1.75,
        ),
    ]

    slots = [
        # Along Jinnah Ave & Blue Area north/south blocks
        (-192.0, -52.0, 34.0, 28.0, 0.0, "Jinnah West"),
        (-192.0, 48.0, 34.0, 28.0, 0.0, "Fazal West"),
        (192.0, -52.0, 34.0, 28.0, 0.0, "Jinnah East"),
        (192.0, 48.0, 34.0, 28.0, 0.0, "Fazal East"),
        (-28.0, -52.0, 22.0, 28.0, 0.0, "Blue Area"),
        (28.0, -52.0, 22.0, 28.0, 0.0, "Blue Area"),
        (-28.0, 48.0, 22.0, 28.0, 0.0, "Blue Area"),
        (28.0, 48.0, 22.0, 28.0, 0.0, "Blue Area"),
        (-112.0, -52.0, 22.0, 28.0, 0.0, "Blue Area"),
        (112.0, -52.0, 22.0, 28.0, 0.0, "Blue Area"),
        (-112.0, 48.0, 22.0, 28.0, 0.0, "Blue Area"),
        (112.0, 48.0, 22.0, 28.0, 0.0, "Blue Area"),
        # F-6 North Residential / Diplomatic sector (z < -115)
        (-192.0, -134.0, 30.0, 24.0, 0.0, "F-6"),
        (-192.0, -176.0, 30.0, 24.0, 0.0, "F-6"),
        (-192.0, -216.0, 28.0, 20.0, 0.0, "F-6"),
        (-112.0, -216.0, 26.0, 18.0, 0.0, "F-6"),
        (-68.0, -216.0, 28.0, 18.0, 0.0, "F-6"),
        (-26.0, -216.0, 24.0, 18.0, 0.0, "F-6"),
        (26.0, -142.0, 24.0, 22.0, 0.0, "F-6"),
        (110.0, -142.0, 24.0, 22.0, 0.0, "F-6"),
        (32.0, -202.0, 30.0, 22.0, 0.0, "F-6"),
        (92.0, -202.0, 30.0, 22.0, 0.0, "F-6"),
        (192.0, -134.0, 30.0, 24.0, 0.0, "F-6 East"),
        (192.0, -176.0, 30.0, 24.0, 0.0, "F-6 East"),
        (192.0, -216.0, 28.0, 20.0, 0.0, "F-6 East"),
        # G-6 South Blocks (z > 115)
        (-192.0, 134.0, 30.0, 24.0, 0.0, "G-6"),
        (-192.0, 176.0, 30.0, 24.0, 0.0, "G-6"),
        (-192.0, 216.0, 28.0, 20.0, 0.0, "G-6"),
        (-106.0, 138.0, 28.0, 24.0, 0.0, "G-6"),
        (-48.0, 138.0, 30.0, 24.0, 0.0, "G-6"),
        (-106.0, 188.0, 28.0, 24.0, 0.0, "G-6"),
        (-48.0, 188.0, 30.0, 24.0, 0.0, "G-6"),
        (46.0, 214.0, 30.0, 20.0, 0.0, "G-6"),
        (98.0, 214.0, 30.0, 20.0, 0.0, "G-6"),
        (192.0, 134.0, 30.0, 24.0, 0.0, "G-6 East"),
        (192.0, 176.0, 30.0, 24.0, 0.0, "G-6 East"),
        (192.0, 216.0, 28.0, 20.0, 0.0, "G-6 East"),
        (-240.0, -52.0, 24.0, 26.0, 0.0, "West Edge"),
        (240.0, 48.0, 24.0, 26.0, 0.0, "East Edge"),
    ]
    templates = [
        ("Jinnah Ave Tower #{num}", "Commercial Office", 5, "modern_glass", False, True, 120),
        ("Blue Area Retail Plaza #{num}", "Commercial Soft-Story", 4, "soft_story_plaza", True, False, 95),
        ("Sector {suffix} Apartments #{num}", "Residential Block", 4, "residential_block", False, False, 72),
        ("Fazal-e-Haq Trade Center #{num}", "Commercial Soft-Story", 5, "soft_story_plaza", True, False, 110),
        ("Islamabad Tech Hub #{num}", "Tech Office", 5, "modern_glass", False, True, 105),
        ("Civic Diagnostic Wing #{num}", "Essential Clinic", 3, "civic_clinic", False, True, 65),
    ]
    buildings.extend(_populate_neighborhood_ring("gpk", slots, templates, len(buildings)))

    return {
        "id": "google_pakistan_isb",
        "title": "Google Pakistan Office Hub · Blue Area Islamabad",
        "subtitle": "Jinnah Avenue Corridor · F-6 / G-6 Commercial & Tech Hub",
        "lat": 33.7138,
        "lon": 73.0630,
        "city_id": "islamabad",
        "default_site_class": "C",
        "default_pga_g": 0.42,
        "default_ground_motion_id": "islamabad_margalla_z3",
        "landmark_title": "Google Pakistan Office Hub",
        "road_names": [r["name"] for r in roads[:4]],
        "parks_m": parks,
        "roads_m": roads,
        "buildings": buildings,
        "source_mode": "curated_preset",
    }


def _build_liberty_lahore() -> dict[str, Any]:
    """Preset 3: Liberty Market Gulberg III Lahore (~48 buildings)."""
    roads = [
        {"id": "r_main_blvd", "name": "Main Boulevard Gulberg", "width_m": 20.0, "points_m": [[-250.0, -110.0], [250.0, -110.0]]},
        {"id": "r_noor_jehan", "name": "Noor Jehan Road", "width_m": 14.0, "points_m": [[-250.0, 110.0], [250.0, 110.0]]},
        {"id": "r_liberty_ring", "name": "Liberty Inner Ring", "width_m": 13.0, "points_m": [[0.0, -230.0], [0.0, 230.0]]},
        {"id": "r_mm_alam", "name": "MM Alam Link Road", "width_m": 14.0, "points_m": [[-132.0, -230.0], [-132.0, 230.0]]},
        {"id": "r_gulberg_e", "name": "Gulberg III East Street", "width_m": 12.0, "points_m": [[132.0, -230.0], [132.0, 230.0]]},
        {"id": "r_center_cross", "name": "Liberty Market Spine", "width_m": 12.0, "points_m": [[-250.0, 0.0], [250.0, 0.0]]},
    ]
    parks = [
        {"id": "pk_chowk", "name": "Liberty Chowk Central Lawn", "kind": "plaza", "polygon_m": [[-34.0, -34.0], [34.0, -34.0], [34.0, 34.0], [-34.0, 34.0]]},
        {"id": "pk_gulberg_belt", "name": "Main Blvd Greenbelt", "kind": "greenbelt", "polygon_m": [[-240.0, -96.0], [240.0, -96.0], [240.0, -88.0], [-240.0, -88.0]]},
        {"id": "pk_dblock", "name": "Gulberg III Park", "kind": "lawn", "polygon_m": [[24.0, 130.0], [112.0, 130.0], [112.0, 192.0], [24.0, 192.0]]},
    ]
    buildings = [
        _make_grid_building(
            "lib_main_plaza",
            "Liberty Market Commercial Plaza",
            "Commercial Soft-Story",
            stories=4,
            cx=-76.0,
            cz=-48.0,
            w=42.0,
            d=33.0,
            footprint_shape="U-Shape",
            facade_style="soft_story_plaza",
            occupants=310,
            has_open_ground_floor=True,
            landmark=True,
            solar_rooftop=False,
            height_m=15.6,
            priority_weight=1.65,
        ),
        _make_grid_building(
            "lib_gulberg_clinic",
            "Gulberg III Diagnostic Clinic",
            "Essential Clinic",
            stories=3,
            cx=76.0,
            cz=-48.0,
            w=36.0,
            d=27.0,
            footprint_shape="T-Shape",
            facade_style="civic_clinic",
            occupants=165,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            priority_weight=1.75,
        ),
        _make_grid_building(
            "lib_corp_center",
            "Main Blvd Corporate Tower",
            "Commercial Office",
            stories=5,
            cx=-76.0,
            cz=52.0,
            w=39.0,
            d=33.0,
            footprint_shape="Stepped",
            facade_style="modern_glass",
            occupants=275,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
        ),
        _make_grid_building(
            "lib_dupatta_arcade",
            "Dupatta Gali Heritage Arcade",
            "Commercial Soft-Story",
            stories=3,
            cx=76.0,
            cz=52.0,
            w=39.0,
            d=30.0,
            footprint_shape="L-Shape",
            facade_style="soft_story_plaza",
            occupants=230,
            has_open_ground_floor=True,
            landmark=False,
            solar_rooftop=False,
        ),
    ]

    slots = [
        (-190.0, -160.0, 30.0, 24.0, 0.0, "MM Alam"),
        (-190.0, -198.0, 28.0, 20.0, 0.0, "MM Alam"),
        (-102.0, -160.0, 28.0, 24.0, 0.0, "Main Blvd"),
        (-46.0, -160.0, 30.0, 24.0, 0.0, "Main Blvd"),
        (-102.0, -202.0, 28.0, 20.0, 0.0, "Gulberg II"),
        (-46.0, -202.0, 28.0, 20.0, 0.0, "Gulberg II"),
        (46.0, -160.0, 30.0, 24.0, 0.0, "Main Blvd"),
        (102.0, -160.0, 28.0, 24.0, 0.0, "Main Blvd"),
        (46.0, -202.0, 28.0, 20.0, 0.0, "Gulberg II"),
        (102.0, -202.0, 28.0, 20.0, 0.0, "Gulberg II"),
        (190.0, -160.0, 32.0, 24.0, 0.0, "Main Blvd"),
        (190.0, -202.0, 28.0, 20.0, 0.0, "Gulberg II"),
        # Mid north & south bands
        (-190.0, -48.0, 32.0, 26.0, 0.0, "MM Alam"),
        (-190.0, 52.0, 32.0, 26.0, 0.0, "MM Alam"),
        (190.0, -48.0, 32.0, 26.0, 0.0, "Gulberg East"),
        (190.0, 52.0, 32.0, 26.0, 0.0, "Gulberg East"),
        (-28.0, -68.0, 20.0, 18.0, 0.0, "Chowk"),
        (28.0, -68.0, 20.0, 18.0, 0.0, "Chowk"),
        (-28.0, 68.0, 20.0, 18.0, 0.0, "Chowk"),
        (28.0, 68.0, 20.0, 18.0, 0.0, "Chowk"),
        (-112.0, -48.0, 18.0, 26.0, 0.0, "Liberty Inner"),
        (112.0, -48.0, 18.0, 26.0, 0.0, "Liberty Inner"),
        (-112.0, 52.0, 18.0, 26.0, 0.0, "Liberty Inner"),
        (112.0, 52.0, 18.0, 26.0, 0.0, "Liberty Inner"),
        # South of Noor Jehan Rd
        (-190.0, 152.0, 30.0, 24.0, 0.0, "Noor Jehan"),
        (-190.0, 196.0, 28.0, 22.0, 0.0, "D-Block"),
        (-102.0, 152.0, 28.0, 24.0, 0.0, "Noor Jehan"),
        (-46.0, 152.0, 30.0, 24.0, 0.0, "Noor Jehan"),
        (-102.0, 198.0, 28.0, 22.0, 0.0, "D-Block"),
        (-46.0, 198.0, 30.0, 22.0, 0.0, "D-Block"),
        (46.0, 214.0, 30.0, 18.0, 0.0, "D-Block"),
        (100.0, 214.0, 28.0, 18.0, 0.0, "D-Block"),
        (190.0, 152.0, 30.0, 24.0, 0.0, "Noor Jehan"),
        (190.0, 198.0, 28.0, 22.0, 0.0, "D-Block"),
        # Outer edge plots
        (-236.0, -160.0, 22.0, 24.0, 0.0, "MM Alam"),
        (-236.0, -48.0, 22.0, 24.0, 0.0, "MM Alam"),
        (-236.0, 52.0, 22.0, 24.0, 0.0, "MM Alam"),
        (-236.0, 152.0, 22.0, 24.0, 0.0, "Noor Jehan"),
        (236.0, -160.0, 22.0, 24.0, 0.0, "Gulberg East"),
        (236.0, -48.0, 22.0, 24.0, 0.0, "Gulberg East"),
        (236.0, 52.0, 22.0, 24.0, 0.0, "Gulberg East"),
        (236.0, 152.0, 22.0, 24.0, 0.0, "Gulberg East"),
        (-190.0, -76.0, 24.0, 14.0, 0.0, "Blvd Corner"),
        (190.0, -76.0, 24.0, 14.0, 0.0, "Blvd Corner"),
    ]
    templates = [
        ("Liberty Retail Arcade #{num}", "Commercial Soft-Story", 4, "soft_story_plaza", True, False, 105),
        ("Gulberg Commercial Plaza #{num}", "Commercial Soft-Story", 3, "soft_story_plaza", True, False, 88),
        ("D-Block Residential Flats #{num}", "Residential Block", 3, "residential_block", False, False, 65),
        ("MM Alam Corporate Suite #{num}", "Commercial Office", 5, "modern_glass", False, True, 115),
        ("Lahore Civic Clinic #{num}", "Essential Clinic", 2, "civic_clinic", False, True, 70),
        ("Gulberg Mixed Corner #{num}", "Commercial Soft-Story", 3, "soft_story_plaza", True, False, 80),
    ]
    buildings.extend(_populate_neighborhood_ring("lib", slots, templates, len(buildings)))

    return {
        "id": "liberty_lahore",
        "title": "Liberty Market · Gulberg III Lahore",
        "subtitle": "Soft Alluvial Clay (Site Class E) · High-Density Soft-Story Plazas",
        "lat": 31.5112,
        "lon": 74.3422,
        "city_id": "lahore",
        "default_site_class": "E",
        "default_pga_g": 0.38,
        "default_ground_motion_id": "islamabad_margalla_z3",
        "landmark_title": "Liberty Market Commercial Plaza",
        "road_names": [r["name"] for r in roads[:4]],
        "parks_m": parks,
        "roads_m": roads,
        "buildings": buildings,
        "source_mode": "curated_preset",
    }


def _build_g10_islamabad() -> dict[str, Any]:
    """Preset 4: Sector G-10 Markaz Islamabad (~46 buildings)."""
    roads = [
        {"id": "r_ibn", "name": "Ibn-e-Sina Road", "width_m": 18.0, "points_m": [[-250.0, -104.0], [250.0, -104.0]]},
        {"id": "r_bela", "name": "Bela Road", "width_m": 14.0, "points_m": [[-250.0, 104.0], [250.0, 104.0]]},
        {"id": "r_srinagar", "name": "Srinagar Highway Frontage", "width_m": 16.0, "points_m": [[0.0, -230.0], [0.0, 230.0]]},
        {"id": "r_markaz_w", "name": "G-10 Markaz West Loop", "width_m": 11.0, "points_m": [[-130.0, -220.0], [-130.0, 220.0]]},
        {"id": "r_markaz_e", "name": "G-10 Markaz East Loop", "width_m": 11.0, "points_m": [[130.0, -220.0], [130.0, 220.0]]},
    ]
    parks = [
        {"id": "pk_g10_central", "name": "G-10 Sector Central Park", "kind": "lawn", "polygon_m": [[-110.0, 126.0], [-20.0, 126.0], [-20.0, 198.0], [-110.0, 198.0]]},
        {"id": "pk_g10_belt", "name": "Ibn-e-Sina Greenbelt", "kind": "greenbelt", "polygon_m": [[-240.0, -88.0], [240.0, -88.0], [240.0, -80.0], [-240.0, -80.0]]},
        {"id": "pk_g10_courtyard", "name": "Markaz Pedestrian Plaza", "kind": "plaza", "polygon_m": [[-24.0, -24.0], [24.0, -24.0], [24.0, 24.0], [-24.0, 24.0]]},
    ]
    buildings = [
        _make_grid_building(
            "g10_markaz_hub",
            "G-10 Markaz Central Arcade",
            "Commercial Soft-Story",
            stories=4,
            cx=-74.0,
            cz=-34.0,
            w=42.0,
            d=33.0,
            footprint_shape="U-Shape",
            facade_style="soft_story_plaza",
            occupants=285,
            has_open_ground_floor=True,
            landmark=True,
            solar_rooftop=False,
            height_m=15.4,
            priority_weight=1.60,
        ),
        _make_grid_building(
            "g10_model_college",
            "Islamabad Model College G-10",
            "Public School",
            stories=3,
            cx=72.0,
            cz=-34.0,
            w=45.0,
            d=33.0,
            footprint_shape="U-Shape",
            facade_style="university_campus",
            occupants=340,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            priority_weight=1.70,
            rot_deg=180.0,
        ),
        _make_grid_building(
            "g10_federal_clinic",
            "G-10 Federal Polyclinic",
            "Essential Clinic",
            stories=3,
            cx=74.0,
            cz=48.0,
            w=36.0,
            d=30.0,
            footprint_shape="L-Shape",
            facade_style="civic_clinic",
            occupants=155,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            priority_weight=1.75,
        ),
        _make_grid_building(
            "g10_it_center",
            "G-10 IT & Banking Complex",
            "Commercial Office",
            stories=5,
            cx=-74.0,
            cz=48.0,
            w=36.0,
            d=30.0,
            footprint_shape="Stepped",
            facade_style="modern_glass",
            occupants=215,
            has_open_ground_floor=False,
            landmark=False,
            solar_rooftop=True,
        ),
    ]

    slots = [
        (-190.0, -150.0, 30.0, 24.0, 0.0, "G-10/3"),
        (-190.0, -196.0, 30.0, 22.0, 0.0, "G-10/3"),
        (-102.0, -150.0, 28.0, 24.0, 0.0, "G-10/3"),
        (-46.0, -150.0, 28.0, 24.0, 0.0, "G-10/3"),
        (-102.0, -196.0, 28.0, 22.0, 0.0, "G-10/3"),
        (-46.0, -196.0, 28.0, 22.0, 0.0, "G-10/3"),
        (46.0, -150.0, 28.0, 24.0, 0.0, "G-10/4"),
        (102.0, -150.0, 28.0, 24.0, 0.0, "G-10/4"),
        (46.0, -196.0, 28.0, 22.0, 0.0, "G-10/4"),
        (102.0, -196.0, 28.0, 22.0, 0.0, "G-10/4"),
        (190.0, -150.0, 30.0, 24.0, 0.0, "G-10/4"),
        (190.0, -196.0, 30.0, 22.0, 0.0, "G-10/4"),
        # Markaz belt
        (-190.0, -34.0, 32.0, 26.0, 0.0, "Markaz West"),
        (-190.0, 14.0, 30.0, 22.0, 0.0, "Markaz West"),
        (-190.0, 58.0, 32.0, 24.0, 0.0, "Markaz West"),
        (190.0, -34.0, 32.0, 26.0, 0.0, "Markaz East"),
        (190.0, 14.0, 30.0, 22.0, 0.0, "Markaz East"),
        (190.0, 58.0, 32.0, 24.0, 0.0, "Markaz East"),
        (-28.0, -56.0, 20.0, 18.0, 0.0, "Markaz"),
        (28.0, -56.0, 20.0, 18.0, 0.0, "Markaz"),
        (-28.0, 56.0, 20.0, 18.0, 0.0, "Markaz"),
        (28.0, 56.0, 20.0, 18.0, 0.0, "Markaz"),
        (-110.0, -48.0, 18.0, 22.0, 0.0, "Markaz"),
        (110.0, -48.0, 18.0, 22.0, 0.0, "Markaz"),
        (-110.0, 52.0, 18.0, 22.0, 0.0, "Markaz"),
        (110.0, 52.0, 18.0, 22.0, 0.0, "Markaz"),
        # South of Bela Rd
        (-190.0, 148.0, 30.0, 24.0, 0.0, "G-10/1"),
        (-190.0, 196.0, 30.0, 22.0, 0.0, "G-10/1"),
        (46.0, 148.0, 28.0, 24.0, 0.0, "G-10/2"),
        (102.0, 148.0, 28.0, 24.0, 0.0, "G-10/2"),
        (46.0, 196.0, 28.0, 22.0, 0.0, "G-10/2"),
        (102.0, 196.0, 28.0, 22.0, 0.0, "G-10/2"),
        (190.0, 148.0, 30.0, 24.0, 0.0, "G-10/2"),
        (190.0, 196.0, 30.0, 22.0, 0.0, "G-10/2"),
        (-236.0, -150.0, 22.0, 24.0, 0.0, "G-10/3"),
        (-236.0, -34.0, 22.0, 24.0, 0.0, "Markaz"),
        (-236.0, 58.0, 22.0, 24.0, 0.0, "Markaz"),
        (-236.0, 148.0, 22.0, 24.0, 0.0, "G-10/1"),
        (236.0, -150.0, 22.0, 24.0, 0.0, "G-10/4"),
        (236.0, -34.0, 22.0, 24.0, 0.0, "Markaz"),
        (236.0, 58.0, 22.0, 24.0, 0.0, "Markaz"),
        (236.0, 148.0, 22.0, 24.0, 0.0, "G-10/2"),
    ]
    templates = [
        ("G-10 Residential Block #{num}", "Residential Block", 4, "residential_block", True, False, 92),
        ("Markaz Commercial Plaza #{num}", "Commercial Soft-Story", 4, "soft_story_plaza", True, False, 102),
        ("Sector {suffix} Flats #{num}", "Residential Block", 4, "residential_block", False, False, 76),
        ("G-10 Community Clinic #{num}", "Essential Clinic", 2, "civic_clinic", False, True, 64),
        ("G-10 Corporate Annex #{num}", "Commercial Office", 5, "modern_glass", False, True, 110),
        ("Markaz Trade Arcade #{num}", "Commercial Soft-Story", 3, "soft_story_plaza", True, False, 84),
    ]
    buildings.extend(_populate_neighborhood_ring("g10", slots, templates, len(buildings)))

    return {
        "id": "g10_islamabad",
        "title": "Sector G-10 Markaz · Islamabad",
        "subtitle": "CDA Grid Commercial Markaz & 4-Story Residential Flats",
        "lat": 33.6776,
        "lon": 73.0155,
        "city_id": "islamabad",
        "default_site_class": "C",
        "default_pga_g": 0.42,
        "default_ground_motion_id": "islamabad_margalla_z3",
        "landmark_title": "G-10 Markaz Central Arcade",
        "road_names": [r["name"] for r in roads[:4]],
        "parks_m": parks,
        "roads_m": roads,
        "buildings": buildings,
        "source_mode": "curated_preset",
    }


def _build_upper_adda_mzf() -> dict[str, Any]:
    """Preset 5: Upper Adda Muzaffarabad (~44 buildings)."""
    roads = [
        {"id": "r_bank", "name": "Bank Road", "width_m": 14.0, "points_m": [[-240.0, 0.0], [240.0, 0.0]]},
        {"id": "r_neelum", "name": "Neelum Valley Road", "width_m": 16.0, "points_m": [[-110.0, -220.0], [-110.0, 220.0]]},
        {"id": "r_cmh", "name": "CMH Link Road", "width_m": 13.0, "points_m": [[110.0, -220.0], [110.0, 220.0]]},
        {"id": "r_bazaar", "name": "Upper Adda Bazaar Rd", "width_m": 11.0, "points_m": [[-240.0, -108.0], [240.0, -108.0]]},
        {"id": "r_plate", "name": "Plate Terrace Road", "width_m": 11.0, "points_m": [[-240.0, 108.0], [240.0, 108.0]]},
    ]
    parks = [
        {"id": "pk_neelum", "name": "Neelum Riverside Promenade", "kind": "greenbelt", "polygon_m": [[-240.0, -210.0], [-136.0, -210.0], [-136.0, -130.0], [-240.0, -130.0]]},
        {"id": "pk_mzf_lawn", "name": "Upper Adda Civic Lawn", "kind": "lawn", "polygon_m": [[-84.0, 128.0], [84.0, 128.0], [84.0, 182.0], [-84.0, 182.0]]},
    ]
    buildings = [
        _make_grid_building(
            "mzf_public_school",
            "Muzaffarabad Public High School",
            "Public School",
            stories=2,
            cx=-38.0,
            cz=-48.0,
            w=42.0,
            d=30.0,
            footprint_shape="U-Shape",
            facade_style="university_campus",
            occupants=290,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            height_m=7.4,
            priority_weight=1.75,
        ),
        _make_grid_building(
            "mzf_transit_plaza",
            "Upper Adda Transit Plaza",
            "Commercial Soft-Story",
            stories=3,
            cx=42.0,
            cz=-48.0,
            w=39.0,
            d=30.0,
            footprint_shape="L-Shape",
            facade_style="soft_story_plaza",
            occupants=220,
            has_open_ground_floor=True,
            landmark=True,
            solar_rooftop=False,
            height_m=11.4,
            priority_weight=1.60,
        ),
        _make_grid_building(
            "mzf_district_clinic",
            "Upper Adda Emergency Clinic",
            "Essential Clinic",
            stories=2,
            cx=-38.0,
            cz=50.0,
            w=36.0,
            d=27.0,
            footprint_shape="T-Shape",
            facade_style="civic_clinic",
            occupants=145,
            has_open_ground_floor=True,
            landmark=True,
            solar_rooftop=True,
            height_m=7.6,
            priority_weight=1.80,
        ),
        _make_grid_building(
            "mzf_bank_rd_arcade",
            "Bank Road Commercial Center",
            "Commercial Soft-Story",
            stories=4,
            cx=44.0,
            cz=50.0,
            w=36.0,
            d=27.0,
            footprint_shape="Stepped",
            facade_style="soft_story_plaza",
            occupants=185,
            has_open_ground_floor=True,
            landmark=False,
            solar_rooftop=False,
        ),
    ]

    slots = [
        (-182.0, -50.0, 30.0, 24.0, 4.0, "Neelum Bank"),
        (-182.0, 50.0, 30.0, 24.0, -3.0, "Neelum Bank"),
        (-182.0, 148.0, 28.0, 24.0, 3.0, "Plate"),
        (-182.0, 198.0, 28.0, 22.0, 0.0, "Plate"),
        (178.0, -50.0, 30.0, 24.0, -4.0, "CMH Rd"),
        (178.0, 50.0, 30.0, 24.0, 3.0, "CMH Rd"),
        (178.0, 148.0, 28.0, 24.0, 0.0, "CMH Terrace"),
        (178.0, 198.0, 28.0, 22.0, 0.0, "CMH Terrace"),
        (-74.0, -148.0, 26.0, 22.0, 0.0, "Bazaar"),
        (-24.0, -148.0, 26.0, 22.0, 0.0, "Bazaar"),
        (26.0, -148.0, 26.0, 22.0, 0.0, "Bazaar"),
        (76.0, -148.0, 26.0, 22.0, 0.0, "Bazaar"),
        (-74.0, -196.0, 26.0, 20.0, 0.0, "Upper Ridge"),
        (-24.0, -196.0, 26.0, 20.0, 0.0, "Upper Ridge"),
        (26.0, -196.0, 26.0, 20.0, 0.0, "Upper Ridge"),
        (76.0, -196.0, 26.0, 20.0, 0.0, "Upper Ridge"),
        (154.0, -148.0, 28.0, 22.0, 5.0, "Domel"),
        (206.0, -148.0, 26.0, 22.0, 0.0, "Domel"),
        (154.0, -196.0, 28.0, 20.0, -4.0, "Domel"),
        (206.0, -196.0, 26.0, 20.0, 0.0, "Domel"),
        (-74.0, 208.0, 26.0, 18.0, 0.0, "Plate South"),
        (-24.0, 208.0, 26.0, 18.0, 0.0, "Plate South"),
        (26.0, 208.0, 26.0, 18.0, 0.0, "Plate South"),
        (76.0, 208.0, 26.0, 18.0, 0.0, "Plate South"),
        (-228.0, -50.0, 22.0, 22.0, 6.0, "Riverbank"),
        (-228.0, 50.0, 22.0, 22.0, -5.0, "Riverbank"),
        (-228.0, 148.0, 22.0, 22.0, 4.0, "Riverbank"),
        (228.0, -50.0, 22.0, 22.0, -5.0, "Hillside"),
        (228.0, 50.0, 22.0, 22.0, 4.0, "Hillside"),
        (228.0, 148.0, 22.0, 22.0, 0.0, "Hillside"),
        (-82.0, -48.0, 18.0, 24.0, 0.0, "Adda Core"),
        (82.0, -48.0, 18.0, 24.0, 0.0, "Adda Core"),
        (-82.0, 50.0, 18.0, 24.0, 0.0, "Adda Core"),
        (82.0, 50.0, 18.0, 24.0, 0.0, "Adda Core"),
        (-82.0, -86.0, 24.0, 14.0, 0.0, "Bazaar Front"),
        (82.0, -86.0, 24.0, 14.0, 0.0, "Bazaar Front"),
        (-82.0, 86.0, 24.0, 14.0, 0.0, "Plate Front"),
        (82.0, 86.0, 24.0, 14.0, 0.0, "Plate Front"),
        (0.0, -86.0, 22.0, 14.0, 0.0, "Adda Square"),
        (0.0, 86.0, 22.0, 14.0, 0.0, "Adda Square"),
    ]
    templates = [
        ("Bank Road Shops #{num}", "Commercial Soft-Story", 3, "soft_story_plaza", True, False, 78),
        ("{suffix} Masonry Residence #{num}", "Residential Block", 2, "residential_block", False, False, 48),
        ("Upper Adda Hostel #{num}", "Residential Block", 3, "residential_block", True, False, 82),
        ("Neelum Valley Clinic #{num}", "Essential Clinic", 2, "civic_clinic", False, True, 60),
        ("AJK Civic Office #{num}", "Public School", 2, "university_campus", False, True, 72),
        ("Bazaar Corner Plaza #{num}", "Commercial Soft-Story", 3, "soft_story_plaza", True, False, 85),
    ]
    buildings.extend(_populate_neighborhood_ring("mzf", slots, templates, len(buildings)))

    return {
        "id": "upper_adda_mzf",
        "title": "Upper Adda · Muzaffarabad",
        "subtitle": "Zone 4 Main Boundary Thrust · High-Seismicity Valley Corridor",
        "lat": 34.3700,
        "lon": 73.4711,
        "city_id": "muzaffarabad",
        "default_site_class": "C",
        "default_pga_g": 0.52,
        "default_ground_motion_id": "muzaffarabad_2005_z4",
        "landmark_title": "Muzaffarabad Public High School",
        "road_names": [r["name"] for r in roads[:4]],
        "parks_m": parks,
        "roads_m": roads,
        "buildings": buildings,
        "source_mode": "curated_preset",
    }


def _build_jinnah_rd_quetta() -> dict[str, Any]:
    """Preset 6: Jinnah Road Quetta (~44 buildings)."""
    roads = [
        {"id": "r_jinnah_qta", "name": "Jinnah Road", "width_m": 18.0, "points_m": [[0.0, -230.0], [0.0, 230.0]]},
        {"id": "r_zarghoon", "name": "Zarghoon Road", "width_m": 18.0, "points_m": [[-250.0, 0.0], [250.0, 0.0]]},
        {"id": "r_iqbal", "name": "Shahrah-e-Iqbal", "width_m": 14.0, "points_m": [[-250.0, -108.0], [250.0, -108.0]]},
        {"id": "r_liaquat", "name": "Liaquat Bazaar Road", "width_m": 12.0, "points_m": [[-250.0, 108.0], [250.0, 108.0]]},
        {"id": "r_west_qta", "name": "Prince Road", "width_m": 12.0, "points_m": [[-128.0, -220.0], [-128.0, 220.0]]},
        {"id": "r_east_qta", "name": "Hali Road", "width_m": 12.0, "points_m": [[128.0, -220.0], [128.0, 220.0]]},
    ]
    parks = [
        {"id": "pk_qta_jinnah", "name": "Jinnah Civic Park", "kind": "lawn", "polygon_m": [[22.0, -88.0], [104.0, -88.0], [104.0, -24.0], [22.0, -24.0]]},
        {"id": "pk_qta_belt", "name": "Zarghoon Rd Greenbelt", "kind": "greenbelt", "polygon_m": [[-240.0, 14.0], [240.0, 14.0], [240.0, 22.0], [-240.0, 22.0]]},
    ]
    buildings = [
        _make_grid_building(
            "qta_emergency_clinic",
            "Quetta Emergency Health Clinic",
            "Essential Clinic",
            stories=2,
            cx=-64.0,
            cz=-54.0,
            w=42.0,
            d=33.0,
            footprint_shape="L-Shape",
            facade_style="civic_clinic",
            occupants=160,
            has_open_ground_floor=True,
            landmark=True,
            solar_rooftop=True,
            height_m=7.8,
            priority_weight=1.80,
        ),
        _make_grid_building(
            "qta_science_annex",
            "Quetta Science & Engineering College",
            "University Academic",
            stories=3,
            cx=64.0,
            cz=58.0,
            w=45.0,
            d=33.0,
            footprint_shape="U-Shape",
            facade_style="university_campus",
            occupants=280,
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
            height_m=11.4,
            priority_weight=1.70,
        ),
        _make_grid_building(
            "qta_jinnah_arcade",
            "Jinnah Road Commercial Arcade",
            "Commercial Soft-Story",
            stories=4,
            cx=-64.0,
            cz=58.0,
            w=39.0,
            d=30.0,
            footprint_shape="Stepped",
            facade_style="soft_story_plaza",
            occupants=240,
            has_open_ground_floor=True,
            landmark=True,
            solar_rooftop=False,
            height_m=15.0,
            priority_weight=1.60,
        ),
        _make_grid_building(
            "qta_secretariat_wing",
            "Zarghoon Civic Secretariat",
            "Civic Office",
            stories=3,
            cx=-64.0,
            cz=-154.0,
            w=42.0,
            d=30.0,
            footprint_shape="T-Shape",
            facade_style="civic_clinic",
            occupants=205,
            has_open_ground_floor=False,
            landmark=False,
            solar_rooftop=True,
        ),
    ]

    slots = [
        (-186.0, -54.0, 30.0, 24.0, 0.0, "Prince Rd"),
        (-186.0, 58.0, 30.0, 24.0, 0.0, "Prince Rd"),
        (-186.0, -154.0, 30.0, 24.0, 0.0, "Iqbal Rd"),
        (-186.0, -200.0, 28.0, 20.0, 0.0, "Iqbal North"),
        (-186.0, 152.0, 30.0, 24.0, 0.0, "Liaquat Bazaar"),
        (-186.0, 200.0, 28.0, 20.0, 0.0, "Liaquat South"),
        (186.0, -54.0, 30.0, 24.0, 0.0, "Hali Rd"),
        (186.0, 58.0, 30.0, 24.0, 0.0, "Hali Rd"),
        (186.0, -154.0, 30.0, 24.0, 0.0, "Hali North"),
        (186.0, -200.0, 28.0, 20.0, 0.0, "Hali North"),
        (186.0, 152.0, 30.0, 24.0, 0.0, "Hali South"),
        (186.0, 200.0, 28.0, 20.0, 0.0, "Hali South"),
        (-102.0, -198.0, 26.0, 20.0, 0.0, "Iqbal"),
        (-36.0, -198.0, 26.0, 20.0, 0.0, "Iqbal"),
        (36.0, -154.0, 28.0, 24.0, 0.0, "Jinnah North"),
        (94.0, -154.0, 28.0, 24.0, 0.0, "Jinnah North"),
        (36.0, -198.0, 28.0, 20.0, 0.0, "Jinnah North"),
        (94.0, -198.0, 28.0, 20.0, 0.0, "Jinnah North"),
        (-96.0, 152.0, 26.0, 24.0, 0.0, "Liaquat"),
        (-36.0, 152.0, 28.0, 24.0, 0.0, "Liaquat"),
        (-96.0, 200.0, 26.0, 20.0, 0.0, "Liaquat"),
        (-36.0, 200.0, 28.0, 20.0, 0.0, "Liaquat"),
        (36.0, 152.0, 28.0, 24.0, 0.0, "Jinnah South"),
        (94.0, 152.0, 28.0, 24.0, 0.0, "Jinnah South"),
        (36.0, 200.0, 28.0, 20.0, 0.0, "Jinnah South"),
        (94.0, 200.0, 28.0, 20.0, 0.0, "Jinnah South"),
        (-28.0, -54.0, 18.0, 24.0, 0.0, "Jinnah Core"),
        (-102.0, -54.0, 18.0, 24.0, 0.0, "Prince Core"),
        (-28.0, 58.0, 18.0, 24.0, 0.0, "Jinnah Core"),
        (-102.0, 58.0, 18.0, 24.0, 0.0, "Prince Core"),
        (28.0, 58.0, 18.0, 24.0, 0.0, "Jinnah Core"),
        (104.0, 58.0, 18.0, 24.0, 0.0, "Hali Core"),
        (-232.0, -54.0, 22.0, 22.0, 0.0, "West Quetta"),
        (-232.0, 58.0, 22.0, 22.0, 0.0, "West Quetta"),
        (-232.0, 152.0, 22.0, 22.0, 0.0, "West Quetta"),
        (232.0, -54.0, 22.0, 22.0, 0.0, "Cantt Margin"),
        (232.0, 58.0, 22.0, 22.0, 0.0, "Cantt Margin"),
        (232.0, 152.0, 22.0, 22.0, 0.0, "Cantt Margin"),
        (64.0, -10.0, 24.0, 12.0, 0.0, "Park Edge"),
        (-64.0, -90.0, 24.0, 14.0, 0.0, "Iqbal Front"),
    ]
    templates = [
        ("Jinnah Road Plaza #{num}", "Commercial Soft-Story", 3, "soft_story_plaza", True, False, 88),
        ("{suffix} Confined Block #{num}", "Residential Block", 2, "residential_block", False, False, 52),
        ("Liaquat Bazaar Arcade #{num}", "Commercial Soft-Story", 4, "soft_story_plaza", True, False, 96),
        ("Quetta Medical Wing #{num}", "Essential Clinic", 2, "civic_clinic", False, True, 68),
        ("Zarghoon Trade Center #{num}", "Commercial Office", 4, "modern_glass", False, True, 105),
        ("Balochistan College Annex #{num}", "Public School", 3, "university_campus", False, True, 90),
    ]
    buildings.extend(_populate_neighborhood_ring("qta", slots, templates, len(buildings)))

    return {
        "id": "jinnah_rd_quetta",
        "title": "Jinnah Road · Quetta",
        "subtitle": "Chaman Fault Zone 4 · Emergency Clinics & Historic Bazaar Core",
        "lat": 30.1978,
        "lon": 67.0097,
        "city_id": "quetta",
        "default_site_class": "D",
        "default_pga_g": 0.50,
        "default_ground_motion_id": "quetta_chaman_z4",
        "landmark_title": "Quetta Emergency Health Clinic",
        "road_names": [r["name"] for r in roads[:4]],
        "parks_m": parks,
        "roads_m": roads,
        "buildings": buildings,
        "source_mode": "curated_preset",
    }


CITY_MAP_PRESETS: dict[str, dict[str, Any]] = {
    "air_uni_kharian": _build_air_uni_kharian(),
    "google_pakistan_isb": _build_google_pakistan_isb(),
    "liberty_lahore": _build_liberty_lahore(),
    "g10_islamabad": _build_g10_islamabad(),
    "upper_adda_mzf": _build_upper_adda_mzf(),
    "jinnah_rd_quetta": _build_jinnah_rd_quetta(),
}
for _preset_id, _preset_data in CITY_MAP_PRESETS.items():
    _preset_data["buildings"] = sanitize_city_layout(
        _preset_data["buildings"], _preset_data["roads_m"]
    )
    for _bldg in _preset_data["buildings"]:
        _bldg["preset_id"] = _preset_id


def list_city_map_presets() -> list[dict[str, Any]]:
    """Return lightweight metadata for all 6 curated Pakistani city map presets."""
    items: list[dict[str, Any]] = []
    for preset_id, p in CITY_MAP_PRESETS.items():
        items.append(
            {
                "id": preset_id,
                "title": p["title"],
                "subtitle": p["subtitle"],
                "lat": p["lat"],
                "lon": p["lon"],
                "city_id": p["city_id"],
                "default_site_class": p["default_site_class"],
                "default_pga_g": p["default_pga_g"],
                "default_ground_motion_id": p["default_ground_motion_id"],
                "landmark_title": p["landmark_title"],
                "road_names": p["road_names"],
                "building_count": len(p["buildings"]),
            }
        )
    return items


def get_city_map_preset(preset_id: str) -> dict[str, Any]:
    """Return a deep-enough copy of a preset by ID, raising KeyError if unknown."""
    key = preset_id.strip()
    if key not in CITY_MAP_PRESETS:
        raise KeyError(
            f"Unknown city map preset '{preset_id}'. Available: {sorted(CITY_MAP_PRESETS)}"
        )
    p = CITY_MAP_PRESETS[key]
    return {
        **p,
        "parks_m": [dict(pk) for pk in p["parks_m"]],
        "roads_m": [dict(rd) for rd in p["roads_m"]],
        "buildings": [dict(b) for b in p["buildings"]],
    }


# ---------------------------------------------------------------------------
# Live Overpass OSM Ingestion + Deterministic Offline Procedural Fallback
# ---------------------------------------------------------------------------
def _classify_osm_tags(tags: dict[str, Any], area_m2: float) -> dict[str, Any]:
    """Infer stories, category, facade_style, soft-story flag, and occupants from OSM tags."""
    raw_levels = tags.get("building:levels") or tags.get("levels")
    stories: int | None = None
    if raw_levels is not None:
        try:
            stories = max(1, min(10, int(round(float(str(raw_levels).split(";")[0].strip())))))
        except ValueError:
            stories = None

    raw_height = tags.get("height")
    height_m: float | None = None
    if raw_height is not None:
        try:
            cleaned = str(raw_height).lower().replace("m", "").strip().split(";")[0]
            height_m = max(3.5, min(42.0, float(cleaned)))
            if stories is None:
                stories = max(1, min(10, int(round(height_m / 3.3))))
        except ValueError:
            height_m = None

    b_tag = str(tags.get("building", "yes")).lower()
    amenity = str(tags.get("amenity", "")).lower()
    shop = str(tags.get("shop", "")).lower()
    office = str(tags.get("office", "")).lower()
    name = str(tags.get("name") or tags.get("name:en") or "").strip()

    if amenity in ("hospital", "clinic", "doctors", "pharmacy") or b_tag in ("hospital", "clinic", "healthcare") or "hospital" in name.lower() or "clinic" in name.lower():
        category = "Essential Clinic"
        facade_style: FacadeStyle = "civic_clinic"
        default_stories = 3
        has_open_ground = False
        occ_density = 0.08
        landmark = True
    elif amenity in ("university", "college", "school", "library") or b_tag in ("university", "school", "college"):
        category = "University / School"
        facade_style = "university_campus"
        default_stories = 3
        has_open_ground = False
        occ_density = 0.11
        landmark = True
    elif office or b_tag in ("office", "tower") or "tech" in name.lower() or "google" in name.lower():
        category = "Tech / Corporate Office"
        facade_style = "modern_glass"
        default_stories = 5
        has_open_ground = False
        occ_density = 0.07
        landmark = bool(name)
    elif b_tag in ("commercial", "retail", "supermarket", "mall") or shop:
        category = "Commercial Soft-Story"
        facade_style = "soft_story_plaza"
        default_stories = 3
        has_open_ground = True
        occ_density = 0.08
        landmark = False
    else:
        category = "Residential Block"
        facade_style = "residential_block"
        default_stories = 2 if area_m2 < 260.0 else 3
        has_open_ground = default_stories >= 3 and area_m2 >= 320.0
        occ_density = 0.055
        landmark = False

    final_stories = stories if stories is not None else default_stories
    occupants = max(18, int(round(area_m2 * final_stories * occ_density)))

    return {
        "name": name,
        "category": category,
        "stories": final_stories,
        "height_m": height_m,
        "facade_style": facade_style,
        "has_open_ground_floor": has_open_ground,
        "occupants": occupants,
        "landmark": landmark,
        "solar_rooftop": facade_style in ("modern_glass", "university_campus", "civic_clinic"),
    }


def _generate_procedural_fallback(
    lat: float,
    lon: float,
    city_id: str,
    radius_m: int,
) -> dict[str, Any]:
    """Generate a deterministic, non-box Pakistani neighborhood seeded from (lat, lon)."""
    city_info = PAKISTAN_CITIES[city_id]
    seed_bytes = hashlib.sha256(f"{lat:.4f},{lon:.4f}".encode("utf-8")).digest()
    seed_int = int.from_bytes(seed_bytes[:8], "big")
    rng = random.Random(seed_int)

    hazard = compute_bcp2021_hazard(
        city_id=city_id,
        site_class=str(city_info["default_site_class"]),
        risk_category="II",
    )
    default_pga = float(hazard["design_pga_g"])

    span = min(220.0, max(160.0, radius_m * 0.78))
    roads = [
        {"id": "osm_fb_main_ew", "name": f"{city_info['name']} Main Boulevard", "width_m": 16.0, "points_m": [[-span, 0.0], [span, 0.0]]},
        {"id": "osm_fb_main_ns", "name": "Markaz Spine Road", "width_m": 14.0, "points_m": [[0.0, -span], [0.0, span]]},
        {"id": "osm_fb_n", "name": "North Sector Road", "width_m": 10.0, "points_m": [[-span, -104.0], [span, -104.0]]},
        {"id": "osm_fb_s", "name": "South Bazaar Lane", "width_m": 10.0, "points_m": [[-span, 104.0], [span, 104.0]]},
    ]
    parks = [
        {"id": "osm_fb_park", "name": f"{city_info['name']} Civic Green", "kind": "lawn", "polygon_m": [[20.0, 22.0], [92.0, 22.0], [92.0, 84.0], [20.0, 84.0]]},
        {"id": "osm_fb_belt", "name": "Boulevard Median Greenbelt", "kind": "greenbelt", "polygon_m": [[-span + 10, -13.0], [span - 10, -13.0], [span - 10, -7.0], [-span + 10, -7.0]]},
    ]

    buildings: list[dict[str, Any]] = [
        _make_building(
            "osm_fb_landmark_1",
            f"{city_info['name']} Civic & Education Complex",
            "University / Civic",
            stories=3,
            footprint_m=_poly_u_shape(-58.0, -52.0, 44.0, 32.0),
            occupants=260,
            facade_style="university_campus",
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
        ),
        _make_building(
            "osm_fb_landmark_2",
            f"{city_info['name']} Markaz Commercial Hub",
            "Commercial Soft-Story",
            stories=4,
            footprint_m=_poly_l_shape(58.0, -52.0, 42.0, 32.0),
            occupants=225,
            facade_style="soft_story_plaza",
            has_open_ground_floor=True,
            landmark=True,
            solar_rooftop=False,
        ),
        _make_building(
            "osm_fb_clinic",
            f"{city_info['name']} Emergency Health Unit",
            "Essential Clinic",
            stories=2,
            footprint_m=_poly_t_shape(-58.0, 52.0, 36.0, 28.0),
            occupants=140,
            facade_style="civic_clinic",
            has_open_ground_floor=False,
            landmark=True,
            solar_rooftop=True,
        ),
    ]

    shape_fns = [_poly_l_shape, _poly_notched, _poly_chamfer_rect, _poly_stepped, _poly_pent_corner]
    styles: list[tuple[str, FacadeStyle, bool, int]] = [
        ("Commercial Soft-Story", "soft_story_plaza", True, 4),
        ("Residential Block", "residential_block", False, 3),
        ("Tech / Office", "modern_glass", False, 5),
        ("Essential Clinic", "civic_clinic", False, 2),
        ("Public School", "university_campus", False, 3),
    ]
    grid_centers = [
        (-165.0, -52.0), (-115.0, -52.0), (118.0, -52.0), (168.0, -52.0),
        (-165.0, 52.0), (-115.0, 52.0), (132.0, 52.0), (178.0, 52.0),
        (-165.0, -152.0), (-110.0, -152.0), (-55.0, -152.0), (55.0, -152.0), (110.0, -152.0), (165.0, -152.0),
        (-165.0, -195.0), (-110.0, -195.0), (-55.0, -195.0), (55.0, -195.0), (110.0, -195.0), (165.0, -195.0),
        (-165.0, 152.0), (-110.0, 152.0), (-55.0, 152.0), (55.0, 152.0), (110.0, 152.0), (165.0, 152.0),
        (-165.0, 195.0), (-110.0, 195.0), (-55.0, 195.0), (55.0, 195.0), (110.0, 195.0), (165.0, 195.0),
    ]
    for idx, (cx, cz) in enumerate(grid_centers):
        cat, style, soft, st = styles[(idx + rng.randint(0, 2)) % len(styles)]
        w = rng.uniform(22.0, 32.0)
        d = rng.uniform(18.0, 25.0)
        rot = rng.choice([0.0, 0.0, 90.0, -4.0, 4.0])
        poly = shape_fns[idx % len(shape_fns)](cx, cz, w, d, rot_deg=rot)
        area = _polygon_area_m2(poly)
        occ = max(25, int(round(area * st * 0.065)))
        buildings.append(
            _make_building(
                bid=f"osm_fb_bldg_{idx + 1:02d}",
                name=f"{city_info['name']} Sector Block #{idx + 1}",
                category=cat,
                stories=st,
                footprint_m=poly,
                occupants=occ,
                facade_style=style,
                has_open_ground_floor=soft,
                landmark=False,
                solar_rooftop=(style == "modern_glass"),
            )
        )

    buildings = sanitize_city_layout(buildings, roads)
    return {
        "id": f"osm_{lat:.4f}_{lon:.4f}",
        "title": f"{city_info['name']} Neighborhood ({lat:.4f}, {lon:.4f})",
        "subtitle": f"Deterministic Pakistani Urban Twin · Nearest BCP-2021 City: {city_info['name']}",
        "lat": float(lat),
        "lon": float(lon),
        "city_id": city_id,
        "default_site_class": str(city_info["default_site_class"]),
        "default_pga_g": default_pga,
        "default_ground_motion_id": str(city_info["default_ground_motion_id"]),
        "landmark_title": buildings[0]["name"] if buildings else city_info["name"],
        "road_names": [r["name"] for r in roads],
        "parks_m": parks,
        "roads_m": roads,
        "buildings": buildings,
        "source_mode": "offline_synthetic_fallback",
    }


_AIR_UNI_OSM_CACHE: dict[int, dict[str, Any]] = {}


def fetch_osm_neighborhood(
    lat: float,
    lon: float,
    radius_m: int = 280,
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    """Fetch OpenStreetMap buildings/roads/parks via Overpass API, falling back cleanly if offline or sparse."""
    lat = float(lat)
    lon = float(lon)
    radius_m = max(100, min(600, int(radius_m)))
    city_id = nearest_pakistan_city(lat, lon)
    city_info = PAKISTAN_CITIES[city_id]
    hazard = compute_bcp2021_hazard(
        city_id=city_id,
        site_class=str(city_info["default_site_class"]),
        risk_category="II",
    )
    default_pga = float(hazard["design_pga_g"])

    query = (
        f"[out:json][timeout:{max(2, int(timeout_s))}];"
        "("
        f'way["building"](around:{radius_m},{lat},{lon});'
        f'way["highway"](around:{radius_m},{lat},{lon});'
        f'way["leisure"~"park|garden|pitch"](around:{radius_m},{lat},{lon});'
        ");"
        "(._;>;);"
        "out body;"
    )
    body = urllib.parse.urlencode({"data": query}).encode("utf-8")
    req = urllib.request.Request(
        OVERPASS_INTERPRETER_URL,
        data=body,
        headers={"User-Agent": "SeismicGuard-Tier1-CityMap/1.0"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
            raw = resp.read().decode("utf-8")
        payload = json.loads(raw)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return _generate_procedural_fallback(lat, lon, city_id, radius_m)

    elements = payload.get("elements") or []
    nodes: dict[int, tuple[float, float]] = {}
    ways: list[dict[str, Any]] = []
    for el in elements:
        if el.get("type") == "node" and "lat" in el and "lon" in el:
            nodes[int(el["id"])] = (float(el["lat"]), float(el["lon"]))
        elif el.get("type") == "way":
            ways.append(el)

    buildings: list[dict[str, Any]] = []
    roads: list[dict[str, Any]] = []
    parks: list[dict[str, Any]] = []
    road_names_seen: list[str] = []

    for w in ways:
        tags = w.get("tags") or {}
        nds = w.get("nodes") or []
        coords = [
            _wgs84_to_local_m(nodes[nid][0], nodes[nid][1], lat, lon)
            for nid in nds
            if int(nid) in nodes
        ]
        if len(coords) < 2:
            continue

        if "building" in tags:
            # Strip closing duplicate point if present
            if len(coords) >= 4 and coords[0] == coords[-1]:
                coords = coords[:-1]
            if len(coords) < 3:
                continue
            area = _polygon_area_m2(coords)
            if area < 28.0:
                continue
            meta = _classify_osm_tags(tags, area)
            b_idx = len(buildings) + 1
            b_name = meta["name"] or f"OSM {meta['category']} #{b_idx}"
            buildings.append(
                _make_building(
                    bid=f"osm_{w['id']}",
                    name=b_name,
                    category=meta["category"],
                    stories=meta["stories"],
                    height_m=meta["height_m"],
                    footprint_m=coords,
                    occupants=meta["occupants"],
                    facade_style=meta["facade_style"],
                    has_open_ground_floor=meta["has_open_ground_floor"],
                    landmark=meta["landmark"],
                    solar_rooftop=meta["solar_rooftop"],
                )
            )
        elif "highway" in tags:
            hw_type = str(tags.get("highway", ""))
            if hw_type in ("footway", "path", "steps", "cycleway"):
                continue
            r_name = str(tags.get("name") or f"{hw_type.replace('_', ' ').title()} Road")
            if r_name not in road_names_seen:
                road_names_seen.append(r_name)
            width = 16.0 if hw_type in ("primary", "trunk", "secondary") else 10.0
            roads.append(
                {
                    "id": f"osm_road_{w['id']}",
                    "name": r_name,
                    "width_m": width,
                    "points_m": coords,
                }
            )
        elif tags.get("leisure") in ("park", "garden", "pitch"):
            if len(coords) >= 4 and coords[0] == coords[-1]:
                coords = coords[:-1]
            if len(coords) >= 3:
                parks.append(
                    {
                        "id": f"osm_park_{w['id']}",
                        "name": str(tags.get("name") or "Urban Green Space"),
                        "kind": "lawn",
                        "polygon_m": coords,
                    }
                )

    if len(buildings) < 5:
        return _generate_procedural_fallback(lat, lon, city_id, radius_m)

    # Cap to 55 largest/most prominent buildings after zero-overlap sanitization
    buildings.sort(key=lambda b: (1 if b["landmark"] else 0, b["area_m2"] * b["stories"]), reverse=True)
    buildings = sanitize_city_layout(buildings[:80], roads)[:55]
    if not buildings:
        return _generate_procedural_fallback(lat, lon, city_id, radius_m)
    if not any(b["landmark"] for b in buildings):
        buildings[0]["landmark"] = True

    landmark_title = next((b["name"] for b in buildings if b["landmark"]), buildings[0]["name"])
    return {
        "id": f"osm_{lat:.4f}_{lon:.4f}",
        "title": f"Live OSM · {city_info['name']} ({lat:.4f}, {lon:.4f})",
        "subtitle": f"Overpass API ({len(buildings)} footprints) · Nearest BCP-2021 City: {city_info['name']}",
        "lat": lat,
        "lon": lon,
        "city_id": city_id,
        "default_site_class": str(city_info["default_site_class"]),
        "default_pga_g": default_pga,
        "default_ground_motion_id": str(city_info["default_ground_motion_id"]),
        "landmark_title": landmark_title,
        "road_names": road_names_seen[:6] or [f"{city_info['name']} Local Grid"],
        "parks_m": parks,
        "roads_m": roads,
        "buildings": buildings,
        "source_mode": "live_overpass_osm",
    }


def fetch_air_uni_kharian_osm(
    radius_m: int = 420,
    timeout_s: float = 8.0,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Optional/cached Overpass OSM fetch centered on Air University Kharian (Baharwal Rd, Panjan Kasana)."""
    r_clean = max(200, min(600, int(radius_m)))
    if use_cache and r_clean in _AIR_UNI_OSM_CACHE:
        cached = _AIR_UNI_OSM_CACHE[r_clean]
        return {
            **cached,
            "parks_m": [dict(pk) for pk in cached.get("parks_m", [])],
            "roads_m": [dict(rd) for rd in cached.get("roads_m", [])],
            "buildings": [dict(b) for b in cached.get("buildings", [])],
        }

    osm_scene = fetch_osm_neighborhood(32.7647, 73.9063, radius_m=r_clean, timeout_s=timeout_s)
    if osm_scene.get("source_mode") == "live_overpass_osm" and len(osm_scene.get("buildings", [])) >= 3:
        sanitized_bldgs = sanitize_city_layout(osm_scene["buildings"], osm_scene.get("roads_m", []))
        for b in sanitized_bldgs:
            b["preset_id"] = "air_uni_kharian"
        result = {
            **osm_scene,
            "id": "air_uni_kharian",
            "title": "Air University Kharian Campus · Live OSM",
            "subtitle": f"Baharwal Rd, Panjan Kasana · Overpass OSM ({len(sanitized_bldgs)} footprints, r={r_clean}m)",
            "buildings": sanitized_bldgs,
            "source_mode": "live_overpass_osm",
        }
        if use_cache:
            _AIR_UNI_OSM_CACHE[r_clean] = result
        return result

    return get_city_map_preset("air_uni_kharian")


# ---------------------------------------------------------------------------
# Tier 1 Fast SDOF + BCP-2021 Fragility + Density Knapsack Triage (< 10 ms)
# ---------------------------------------------------------------------------
_FACADE_VULNERABILITY: dict[str, tuple[float, float]] = {
    # (median_collapse_capacity_g, drift_vulnerability_multiplier)
    "modern_glass": (0.86, 0.72),
    "university_campus": (0.64, 0.95),
    "civic_clinic": (0.60, 0.98),
    "residential_block": (0.52, 1.10),
    "soft_story_plaza": (0.40, 1.38),
}


def evaluate_city_triage(
    buildings: list[dict[str, Any]],
    pga_g: float,
    site_class: str,
    budget_usd: float,
) -> dict[str, Any]:
    """Evaluate Tier 1 SDOF drift, BCP-2021 soil amplification, lognormal collapse fragility,
    and value-density knapsack retrofit allocation in < 10 ms.
    """
    t_start = time.perf_counter()

    pga_g = max(0.05, min(1.20, float(pga_g)))
    sc = (site_class or "D").strip().upper()
    if sc not in _FA_TABLE:
        sc = "D"
    budget_usd = max(0.0, float(budget_usd))

    # BCP-2021 site amplification factors Fa and Fv interpolated from effective Ss/S1
    ss_eff = max(0.25, min(1.50, pga_g * 2.5))
    s1_eff = max(0.10, min(0.60, pga_g * 1.0))
    fa = float(_interp_1d(ss_eff, _SS_BREAKPOINTS, _FA_TABLE[sc]))
    fv = float(_interp_1d(s1_eff, _S1_BREAKPOINTS, _FV_TABLE[sc]))

    # Effective SDS & SD1 scaled by current pga_g slider (so both PGA and Site Class respond smoothly)
    sds_eff = (2.0 / 3.0) * fa * (pga_g * 2.5)
    sd1_eff = (2.0 / 3.0) * fv * (pga_g * 1.0)
    ts_s = (sd1_eff / sds_eff) if sds_eff > 1e-6 else 0.5
    t0_s = 0.2 * ts_s
    site_amp = 0.55 * (fa / 1.15) + 0.45 * (fv / 1.45)

    evaluated: list[dict[str, Any]] = []
    for raw in buildings:
        b = dict(raw)
        stories = max(1, int(b.get("stories", 3)))
        height_m = max(3.2, float(b.get("height_m") or stories * 3.4))
        area_m2 = float(b.get("area_m2") or _polygon_area_m2(b.get("footprint_m") or []) or 240.0)
        occupants = max(1, int(b.get("occupants", 50)))
        has_open_ground = bool(b.get("has_open_ground_floor", b.get("soft_story", False)))
        facade_style = str(b.get("facade_style") or "residential_block")
        priority_weight = float(b.get("priority_weight", 1.15))

        theta_base, style_mult = _FACADE_VULNERABILITY.get(facade_style, (0.54, 1.05))
        if has_open_ground:
            theta_base *= 0.78
            soft_mult = 1.52
        else:
            soft_mult = 1.0

        # Height / stiffness adjustment to median collapse capacity
        theta_col_base = max(0.24, theta_base * (1.0 - 0.03 * max(0, stories - 2)))
        theta_col_retro = theta_col_base * 2.15

        # Approximate RC frame fundamental period T1 (ASCE 7 / BCP-2021 §12.8.2)
        t1 = 0.075 * (height_m ** 0.75)
        if t1 < t0_s and t0_s > 0.0:
            sa_g = sds_eff * (0.4 + 0.6 * (t1 / t0_s))
        elif t1 <= ts_s:
            sa_g = sds_eff
        else:
            sa_g = min(sds_eff, sd1_eff / max(t1, 0.1))

        # Elastic spectral displacement (m) -> equivalent inelastic peak interstory drift %
        sd_m = sa_g * 9.81 * (t1 / (2.0 * math.pi)) ** 2
        mode_concentration = 1.28 + 0.06 * max(0, stories - 2)
        est_drift_pct = (sd_m / height_m) * 100.0 * mode_concentration * style_mult * soft_mult * 1.45
        est_drift_pct = round(max(0.12, min(8.50, est_drift_pct)), 2)

        effective_pga = pga_g * site_amp
        p_col_base = _lognormal_exceedance_prob(effective_pga, theta_col_base, beta=0.40) * 100.0
        p_col_retro = _lognormal_exceedance_prob(effective_pga, theta_col_retro, beta=0.40) * 100.0
        p_ls_base = _lognormal_exceedance_prob(effective_pga, theta_col_base * 0.68, beta=0.40) * 100.0
        p_ls_retro = _lognormal_exceedance_prob(effective_pga, theta_col_retro * 0.68, beta=0.40) * 100.0

        # Calibrated retrofit cost in Pakistani construction market (USD)
        eff_area = min(1400.0, max(120.0, area_m2))
        cost_usd = 3200.0 + stories * 1750.0 + eff_area * 5.8 + (2400.0 if has_open_ground else 0.0)
        retrofit_cost_usd = round(cost_usd, 2)
        retrofit_cost_pkr = round(retrofit_cost_usd * USD_TO_PKR, 2)

        floor_area_m2 = eff_area * stories
        replacement_value_usd = floor_area_m2 * 450.0
        loss_base = replacement_value_usd * (
            (p_col_base / 100.0) * 1.0 + max(0.0, (p_ls_base - p_col_base) / 100.0) * 0.30
        )
        loss_retro = replacement_value_usd * (
            (p_col_retro / 100.0) * 1.0 + max(0.0, (p_ls_retro - p_col_retro) / 100.0) * 0.30
        )
        loss_avoided_usd = round(max(0.0, loss_base - loss_retro), 2)
        lives_saved = round(
            occupants * max(0.0, p_col_base - p_col_retro) / 100.0 * 0.35,
            2,
        )
        roi_multiple = round(loss_avoided_usd / max(retrofit_cost_usd, 1.0), 2)

        if est_drift_pct >= 2.0 or p_col_base >= 15.0:
            baseline_status = "critical"
        elif est_drift_pct >= 1.0 or p_col_base >= 5.0:
            baseline_status = "moderate"
        else:
            baseline_status = "safe"

        utility_score = lives_saved * 15000.0 * priority_weight + loss_avoided_usd
        b.update(
            {
                "area_m2": round(area_m2, 1),
                "est_drift_pct": est_drift_pct,
                "collapse_prob_pct": round(p_col_base, 2),
                "retrofit_collapse_prob_pct": round(p_col_retro, 2),
                "baseline_status": baseline_status,
                "status": baseline_status,
                "funded": False,
                "decision": "DEFER",
                "lives_saved": lives_saved,
                "lives_protected": lives_saved,
                "loss_avoided_usd": loss_avoided_usd,
                "retrofit_cost_usd": retrofit_cost_usd,
                "retrofit_cost_pkr": retrofit_cost_pkr,
                "roi_multiple": roi_multiple,
                "_knapsack_utility": utility_score,
                "_knapsack_density": utility_score / max(retrofit_cost_usd, 1.0),
            }
        )
        evaluated.append(b)

    # Value-density greedy knapsack + 1-item replacement refinement (< 0.5 ms)
    n = len(evaluated)
    order = sorted(
        range(n),
        key=lambda i: (
            2 if evaluated[i]["baseline_status"] == "critical" else (1 if evaluated[i]["baseline_status"] == "moderate" else 0),
            evaluated[i]["_knapsack_density"],
            evaluated[i]["_knapsack_utility"],
        ),
        reverse=True,
    )

    selected: set[int] = set()
    spent = 0.0
    for idx in order:
        cost = evaluated[idx]["retrofit_cost_usd"]
        if evaluated[idx]["_knapsack_utility"] <= 0.0:
            continue
        if spent + cost <= budget_usd + 1e-6:
            selected.add(idx)
            spent += cost

    # Quick single-swap refinement to improve budget utilization if any deferred item beats a selected item
    best_utility = sum(evaluated[i]["_knapsack_utility"] for i in selected)
    for add_idx in order:
        if add_idx in selected:
            continue
        add_cost = evaluated[add_idx]["retrofit_cost_usd"]
        add_util = evaluated[add_idx]["_knapsack_utility"]
        if spent + add_cost <= budget_usd + 1e-6 and add_util > 0.0:
            selected.add(add_idx)
            spent += add_cost
            best_utility += add_util
            continue
        for rem_idx in list(selected):
            new_spent = spent - evaluated[rem_idx]["retrofit_cost_usd"] + add_cost
            new_util = best_utility - evaluated[rem_idx]["_knapsack_utility"] + add_util
            if new_spent <= budget_usd + 1e-6 and new_util > best_utility + 1e-6:
                selected.remove(rem_idx)
                selected.add(add_idx)
                spent = new_spent
                best_utility = new_util
                break

    for i, b in enumerate(evaluated):
        b.pop("_knapsack_utility", None)
        b.pop("_knapsack_density", None)
        if i in selected:
            b["funded"] = True
            b["decision"] = "FUND"
            b["status"] = "funded"

    funded = [b for b in evaluated if b["funded"]]
    critical_count = sum(1 for b in evaluated if b["status"] == "critical")
    moderate_count = sum(1 for b in evaluated if b["status"] == "moderate")
    safe_count = sum(1 for b in evaluated if b["status"] == "safe")
    pre_funding_critical_count = sum(1 for b in evaluated if b["baseline_status"] == "critical")

    total_occ = sum(int(b.get("occupants", 0)) for b in evaluated)
    if total_occ > 0:
        risk_before = sum(b["collapse_prob_pct"] * int(b["occupants"]) for b in evaluated) / total_occ
        risk_after = sum(
            (b["retrofit_collapse_prob_pct"] if b["funded"] else b["collapse_prob_pct"]) * int(b["occupants"])
            for b in evaluated
        ) / total_occ
    elif n > 0:
        risk_before = sum(b["collapse_prob_pct"] for b in evaluated) / n
        risk_after = sum(
            (b["retrofit_collapse_prob_pct"] if b["funded"] else b["collapse_prob_pct"])
            for b in evaluated
        ) / n
    else:
        risk_before = 0.0
        risk_after = 0.0

    allocated_usd = round(sum(b["retrofit_cost_usd"] for b in funded), 2)
    lives_protected = round(sum(b["lives_saved"] for b in funded), 1)
    loss_avoided_total = round(sum(b["loss_avoided_usd"] for b in funded), 2)
    roi_multiple = round(loss_avoided_total / max(allocated_usd, 1.0), 2) if funded else 0.0
    compute_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

    return {
        "buildings": evaluated,
        "summary": {
            "funded_count": len(funded),
            "critical_count": critical_count,
            "pre_funding_critical_count": pre_funding_critical_count,
            "moderate_count": moderate_count,
            "safe_count": safe_count,
            "total_buildings": n,
            "risk_before_pct": round(risk_before, 2),
            "risk_after_pct": round(risk_after, 2),
            "lives_protected": lives_protected,
            "loss_avoided_usd": loss_avoided_total,
            "loss_avoided_pkr": round(loss_avoided_total * USD_TO_PKR, 2),
            "roi_multiple": roi_multiple,
            "allocated_usd": allocated_usd,
            "allocated_pkr": round(allocated_usd * USD_TO_PKR, 2),
            "budget_usd": round(budget_usd, 2),
            "budget_pkr": round(budget_usd * USD_TO_PKR, 2),
            "compute_ms": compute_ms,
            "usd_to_pkr": USD_TO_PKR,
        },
    }


def _interp_1d(x: float, xp: Any, fp: Any) -> float:
    """Fast linear interpolation over sorted breakpoints without numpy overhead."""
    if x <= xp[0]:
        return float(fp[0])
    if x >= xp[-1]:
        return float(fp[-1])
    for i in range(1, len(xp)):
        if x <= xp[i]:
            t = (x - float(xp[i - 1])) / (float(xp[i]) - float(xp[i - 1]))
            return float(fp[i - 1]) + t * (float(fp[i]) - float(fp[i - 1]))
    return float(fp[-1])


# ---------------------------------------------------------------------------
# Tier 1 -> Tier 2 BuildingSpec Converter (1-to-1 Single Source of Truth)
# ---------------------------------------------------------------------------
def building_footprint_to_spec(building: dict[str, Any]) -> BuildingSpec:
    """Convert any Tier 1 building into an exact 1-to-1 BuildingSpec preserving
    cell_mask, bay_w/bay_d, story_heights, footprint_shape, and facade_style untouched.
    """
    raw_id = str(building.get("id") or "city_building").strip()
    clean_id = "".join(ch if (ch.isalnum() or ch in "_-") else "_" for ch in raw_id)[:48] or "city_building"
    name = str(building.get("name") or f"Tier 2 Twin ({clean_id})").strip()
    category = str(building.get("category") or "Urban Structure")
    facade_style = str(building.get("facade_style") or "residential_block")
    has_open_ground = bool(building.get("has_open_ground_floor", building.get("soft_story", False)))
    occupants = int(building.get("occupants", 80))

    footprint = building.get("footprint_m") or []
    if len(footprint) >= 3:
        xs = [float(p[0]) for p in footprint]
        zs = [float(p[1]) for p in footprint]
        span_x = max(xs) - min(xs)
        span_z = max(zs) - min(zs)
    else:
        span_x, span_z = 12.0, 10.0

    raw_mask = building.get("cell_mask")
    raw_shape = str(building.get("footprint_shape") or "").strip()
    if raw_mask is not None:
        cell_mask: list[list[int]] = [[int(v) for v in row] for row in raw_mask]
        footprint_shape = raw_shape or "Irregular"
    else:
        footprint_shape = (
            raw_shape
            if raw_shape in _SHAPE_CELL_MASKS
            else _infer_footprint_shape(footprint)
        )
        canonical = _SHAPE_CELL_MASKS.get(footprint_shape, _SHAPE_CELL_MASKS["Rect"])
        cell_mask = [list(row) for row in canonical]

    n_by = max(1, len(cell_mask))
    n_bx = max(1, len(cell_mask[0]) if cell_mask else 2)

    raw_bw = building.get("bay_w")
    raw_bd = building.get("bay_d")
    if raw_bw is not None and raw_bd is not None and float(raw_bw) > 0.5 and float(raw_bd) > 0.5:
        bay_x = float(raw_bw)
        bay_y = float(raw_bd)
    else:
        bay_x = round(max(3.5, span_x / n_bx), 2)
        bay_y = round(max(3.5, span_z / n_by), 2)

    x_bays = [bay_x] * n_bx
    y_bays = [bay_y] * n_by

    active_cells_list = [
        (iy, ix)
        for iy in range(n_by)
        for ix in range(n_bx)
        if int(cell_mask[iy][ix]) != 0
    ]
    active_nodes_set: set[tuple[int, int]] = set()
    for iy, ix in active_cells_list:
        active_nodes_set.update(
            [(ix, iy), (ix + 1, iy), (ix + 1, iy + 1), (ix, iy + 1)]
        )
    floor_area = len(active_cells_list) * bay_x * bay_y
    n_nodes = len(active_nodes_set)

    raw_story_heights = building.get("story_heights")
    if isinstance(raw_story_heights, (list, tuple)) and len(raw_story_heights) > 0:
        story_heights = [float(h) for h in raw_story_heights]
        stories = len(story_heights)
    else:
        stories = max(1, int(building.get("stories", 3)))
        raw_h = building.get("height_m")
        story_heights = _compute_story_heights(
            stories,
            facade_style,
            has_open_ground,
            float(raw_h) if raw_h is not None else None,
        )

    if facade_style == "modern_glass":
        col_size = round(min(0.52, 0.38 + 0.025 * stories), 2)
        fc_kpa = 28000.0
        rebar_fy = 420000.0
        soft_factor = 0.85 if has_open_ground else 0.95
    elif facade_style == "university_campus":
        col_size = round(min(0.46, 0.34 + 0.02 * stories), 2)
        fc_kpa = 22000.0
        rebar_fy = 415000.0
        soft_factor = 0.62 if has_open_ground else 0.88
    elif facade_style == "civic_clinic":
        col_size = 0.34
        fc_kpa = 20000.0
        rebar_fy = 415000.0
        soft_factor = 0.65 if has_open_ground else 0.90
    elif facade_style == "soft_story_plaza":
        col_size = 0.38
        fc_kpa = 19500.0
        rebar_fy = 415000.0
        soft_factor = 0.55 if has_open_ground else 0.72
    else:
        col_size = 0.34
        fc_kpa = 18500.0
        rebar_fy = 360000.0
        soft_factor = 0.64 if has_open_ground else 0.85

    mass_per_node = round(max(10.5, min(18.0, (floor_area * 1.15) / max(n_nodes, 4))), 2)

    origin_city_building_id = (
        str(building.get("id")).strip() or None
        if building.get("id") is not None
        else None
    )
    origin_preset_id = (
        str(building.get("preset_id")).strip() or None
        if building.get("preset_id") is not None
        else None
    )

    desc = (
        f"Tier 2 OpenSeesPy Digital Twin synthesized from Tier 1 footprint '{name}' "
        f"({category}, {stories}F, shape={footprint_shape}, facade={facade_style}, occupants={occupants}, "
        f"open_ground_floor={has_open_ground}, footprint_span={span_x:.1f}m x {span_z:.1f}m)."
    )

    return BuildingSpec(
        id=clean_id,
        name=name,
        description=desc,
        x_bays=x_bays,
        y_bays=y_bays,
        story_heights=story_heights,
        col_size_m=col_size,
        beam_w_m=0.30,
        beam_h_m=0.46,
        soft_story_factor=soft_factor,
        floor_mass_per_node_t=mass_per_node,
        concrete_fc_kpa=fc_kpa,
        rebar_fy_kpa=rebar_fy,
        cell_mask=cell_mask,
        footprint_shape=footprint_shape,
        facade_style=facade_style,
        origin_city_building_id=origin_city_building_id,
        origin_preset_id=origin_preset_id,
    )
