"""Soil-structure interaction foundation springs (Gazetas 1991 / NIST GCR 12-917-21).

Units: kN, m, kPa, tonnes, s.  Rigid rectangular footing on a homogeneous elastic half-space.
"""

from __future__ import annotations

import math
from typing import Any

# Shear-wave velocity by site class (m/s), mass density (t/m^3), Poisson ratio, and
# effective-to-small-strain shear modulus ratio G/Gmax at design-level shaking (NIST GCR 12-917-21 Table 2-1).
SITE_SOIL: dict[str, dict[str, float]] = {
    "B": {"vs": 900.0, "rho": 2.2, "nu": 0.25, "g_ratio": 0.95, "q_allow_kpa": 600.0, "q_ult_kpa": 1800.0},
    "C": {"vs": 500.0, "rho": 2.0, "nu": 0.30, "g_ratio": 0.80, "q_allow_kpa": 300.0, "q_ult_kpa": 900.0},
    "D": {"vs": 250.0, "rho": 1.8, "nu": 0.35, "g_ratio": 0.60, "q_allow_kpa": 200.0, "q_ult_kpa": 600.0},
    "E": {"vs": 140.0, "rho": 1.6, "nu": 0.40, "g_ratio": 0.40, "q_allow_kpa": 100.0, "q_ult_kpa": 300.0},
}

MIN_FOOTING_WIDTH_M = 1.2
DEFAULT_FOOTING_DEPTH_M = 0.5
MICROPILE_AXIAL_K_KN_M = 1.5e5
MICROPILE_LATERAL_K_KN_M = 2.0e4


def site_soil(site_class: str) -> dict[str, float]:
    if site_class not in SITE_SOIL:
        raise ValueError(f"Unknown site class '{site_class}'. Available: {sorted(SITE_SOIL)}")
    return SITE_SOIL[site_class]


def auto_footing_width_m(service_axial_kn: float, site_class: str) -> float:
    """Square pad footing width from allowable bearing pressure (min 1.2 m)."""
    q = site_soil(site_class)["q_allow_kpa"]
    return max(MIN_FOOTING_WIDTH_M, math.sqrt(max(service_axial_kn, 1.0) * 1.25 / q))


def bearing_capacity_kpa(site_class: str, width_m: float, depth_m: float, micro_piles: int = 0) -> float:
    """Simplified ultimate bearing pressure with embedment/size gain (kPa); micro-piles add equivalent capacity."""
    s = site_soil(site_class)
    q = s["q_ult_kpa"] * (1.0 + 0.3 * depth_m / max(width_m, 0.5))
    q *= 1.0 + 0.05 * (width_m - 1.2)
    q += micro_piles * 150.0 / max(width_m * width_m, 0.5)  # ~150 kN/pile
    return q


def gazetas_footing_springs(
    site_class: str,
    footing_width_m: float,
    footing_length_m: float | None = None,
    embedment_m: float = DEFAULT_FOOTING_DEPTH_M,
    micro_piles: int = 0,
    degraded: bool = True,
) -> dict[str, Any]:
    """Gazetas (1991) rigid rectangular footing springs and radiation dashpots.

    Returns Kx, Ky, Kz (kN/m), Krx, Kry, Ktz (kN*m/rad), and Cx, Cy, Cz (kN*s/m), Crx, Cry, Ctz (kN*m*s/rad).
    Micro-piles add axial/lateral stiffness (group effect 0.8) and rocking through axial pairs.
    """
    soil = site_soil(site_class)
    nu = soil["nu"]
    rho = soil["rho"]
    vs = soil["vs"]
    gmax = rho * vs * vs  # kPa (t/m^3 * (m/s)^2 = kN/m^2)
    g = gmax * (soil["g_ratio"] if degraded else 1.0)

    b_full = footing_width_m
    l_full = footing_length_m if footing_length_m is not None else footing_width_m
    # Gazetas half-dimensions with L >= B
    half_b = 0.5 * min(b_full, l_full)
    half_l = 0.5 * max(b_full, l_full)
    chi = (4.0 * half_b * half_l) / (4.0 * half_l**2)
    area = 4.0 * half_b * half_l
    ix = (4.0 / 3.0) * half_b * half_l**3
    iy = (4.0 / 3.0) * half_l * half_b**3
    ibz = ix + iy

    kz = (2.0 * g * half_l / (1.0 - nu)) * (0.73 + 1.54 * chi**0.75)
    ky = (2.0 * g * half_l / (2.0 - nu)) * (2.0 + 2.5 * chi**0.85)
    kx = ky - (0.2 / (0.75 - nu)) * g * half_l * (1.0 - half_b / half_l)
    krx = (g / (1.0 - nu)) * ix**0.75 * (half_l / half_b) ** 0.25 * (2.4 + 0.5 * half_b / half_l)
    kry = (2.9 * g / (1.0 - nu)) * iy**0.75 * (half_l / half_b) ** 0.15
    ktz = 3.5 * g * ibz**0.75 * (half_b / half_l) ** 0.4 * (ibz / half_b**4) ** 0.2

    # Embedment correction factors (simplified Gazetas 1991 Table; NIST GCR 12-917-21 Sec. 2.2)
    d_over_b = max(embedment_m, 0.0) / max(half_b, 1e-6)
    eta_z = 1.0 + 0.095 * d_over_b * (1.0 + 1.3 * chi)
    eta_h = 1.0 + 0.21 * math.sqrt(d_over_b)
    eta_r = 1.0 + 0.55 * d_over_b**0.9
    kz *= eta_z
    kx *= eta_h
    ky *= eta_h
    krx *= eta_r
    kry *= eta_r
    ktz *= eta_r

    if micro_piles > 0:
        kz += 0.8 * micro_piles * MICROPILE_AXIAL_K_KN_M * (vs / 250.0) ** 0.5
        kx += 0.8 * micro_piles * MICROPILE_LATERAL_K_KN_M
        ky += 0.8 * micro_piles * MICROPILE_LATERAL_K_KN_M
        # Axial piles at ~0.35*B lever arm resist rocking
        arm = 0.35 * max(b_full, l_full)
        k_pile_ax = 0.8 * MICROPILE_AXIAL_K_KN_M * (vs / 250.0) ** 0.5
        extra_rot = micro_piles * k_pile_ax * arm * arm * 0.5
        krx += extra_rot
        kry += extra_rot

    # Radiation (cone-model) dashpots, Wolf (1994): Lysmer analog with Vla = 3.4 Vs / (pi (1-nu))
    vla = 3.4 * vs / (math.pi * (1.0 - nu))
    cz = rho * vla * area
    cx = rho * vs * area
    cy = cx
    crx = rho * vla * ix * 0.5
    cry = rho * vla * iy * 0.5
    ctz = rho * vs * ibz * 0.5

    return {
        "site_class": site_class,
        "Vs_mps": vs,
        "G_kpa": g,
        "nu": nu,
        "footing_width_m": b_full,
        "footing_length_m": l_full,
        "embedment_m": embedment_m,
        "micro_piles": micro_piles,
        "Kx": kx,
        "Ky": ky,
        "Kz": kz,
        "Krx": krx,
        "Kry": kry,
        "Ktz": ktz,
        "Cx": cx,
        "Cy": cy,
        "Cz": cz,
        "Crx": crx,
        "Cry": cry,
        "Ctz": ctz,
        "bearing_capacity_kpa": bearing_capacity_kpa(site_class, b_full, embedment_m, micro_piles),
    }
