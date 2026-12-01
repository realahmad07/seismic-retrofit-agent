"""AISC steel profile catalog and slenderness/buckling matcher for concentric braces."""

from __future__ import annotations

import math
from typing import Any

STEEL_E_MPA = 200_000.0
DEFAULT_K_FACTOR = 1.0
MAX_SLENDERNESS_KL_R = 200.0

AISC_STEEL_PROFILES: list[dict[str, Any]] = [
    {
        "profile": "HSS 100x100x6",
        "area_cm2": 22.1,
        "r_min_mm": 38.2,
        "mass_kg_m": 17.4,
        "fy_mpa": 345.0,
    },
    {
        "profile": "HSS 125x125x8",
        "area_cm2": 36.6,
        "r_min_mm": 47.6,
        "mass_kg_m": 28.7,
        "fy_mpa": 345.0,
    },
    {
        "profile": "2L 100x100x10",
        "area_cm2": 38.4,
        "r_min_mm": 30.5,
        "mass_kg_m": 30.1,
        "fy_mpa": 250.0,
    },
    {
        "profile": "HSS 150x150x10",
        "area_cm2": 54.9,
        "r_min_mm": 57.1,
        "mass_kg_m": 43.1,
        "fy_mpa": 345.0,
    },
    {
        "profile": "W8x31",
        "area_cm2": 58.9,
        "r_min_mm": 51.3,
        "mass_kg_m": 46.1,
        "fy_mpa": 345.0,
    },
]


def match_aisc_section(area_cm2: float, length_m: float) -> dict[str, Any]:
    """Match a requested brace area (cm^2) and length (m) to an AISC steel profile.

    Computes slenderness ratio KL/r (K=1.0) and AISC 360-16 Chapter E3 flexural
    buckling capacity P_cr_kn.
    """
    sorted_profiles = sorted(AISC_STEEL_PROFILES, key=lambda p: p["area_cm2"])
    selected = next(
        (p for p in sorted_profiles if p["area_cm2"] >= area_cm2),
        sorted_profiles[-1],
    )

    eff_len_mm = max(length_m, 0.1) * 1000.0 * DEFAULT_K_FACTOR
    kl_r = eff_len_mm / float(selected["r_min_mm"])
    fy_mpa = float(selected["fy_mpa"])
    fe_mpa = (math.pi**2 * STEEL_E_MPA) / (kl_r**2)

    if kl_r <= 4.71 * math.sqrt(STEEL_E_MPA / fy_mpa):
        f_cr_mpa = (0.658 ** (fy_mpa / fe_mpa)) * fy_mpa
    else:
        f_cr_mpa = 0.877 * fe_mpa

    # 1 cm^2 = 100 mm^2; MPa * mm^2 = N; divide by 1000 for kN
    p_cr_kn = f_cr_mpa * (float(selected["area_cm2"]) * 100.0) / 1000.0

    return {
        "profile": selected["profile"],
        "area_cm2": float(selected["area_cm2"]),
        "r_min_mm": float(selected["r_min_mm"]),
        "mass_kg_m": float(selected["mass_kg_m"]),
        "fy_mpa": fy_mpa,
        "kl_r": round(kl_r, 2),
        "p_cr_kn": round(p_cr_kn, 2),
        "slenderness_ok": kl_r <= MAX_SLENDERNESS_KL_R,
    }
