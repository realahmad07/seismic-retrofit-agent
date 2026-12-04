"""Column shear and beam-column joint capacity models (ASCE 41-17 Ch.10 / ACI 318-19 / ACI 440.2R).

Units: kN, m, kPa on the API surface; MPa / mm used internally for code equations.
"""

from __future__ import annotations

import math
from typing import Any

# Typical non-conforming (pre-code) tie detailing assumed for existing Pakistani RC frames
DEFAULT_TIE_SPACING_M = 0.25
DEFAULT_TIE_DIAMETER_MM = 8.0
DEFAULT_TIE_LEGS = 2
TIE_FYT_CAP_MPA = 300.0
# Joint transverse reinforcement is generally absent in pre-code frames (ASCE 41 Table 10-8 "non-conforming")
NONCONFORMING_JOINT_FACTOR = 0.6


def ductility_degradation_k(mu: float, conforming: bool = False) -> float:
    """ASCE 41-17 Eq. 10-3 shear strength degradation factor k_nl(mu).

    k = 1.0 for mu <= 2, linearly decreasing to 0.7 at mu >= 6.
    """
    mu = max(float(mu), 0.0)
    if mu <= 2.0:
        return 1.0
    if mu >= 6.0:
        return 0.7
    return 1.0 - 0.3 * (mu - 2.0) / 4.0


def tie_alpha(spacing_m: float, d_m: float) -> float:
    """ASCE 41 alpha: 1 for s <= d/2, 0 for s >= d, linear between."""
    if spacing_m <= 0.5 * d_m:
        return 1.0
    if spacing_m >= d_m:
        return 0.0
    return 1.0 - (spacing_m - 0.5 * d_m) / (0.5 * d_m)


def frp_shear_contribution_kn(
    layers: int,
    thickness_mm: float,
    modulus_gpa: float,
    d_m: float,
    strength_mpa: float | None = None,
) -> float:
    """ACI 440.2R-17 Vf = Afv * ffe * dfv / sf for continuous full wraps (wf/sf = 1).

    Effective strain limited to 0.004 (ACI 440.2R Eq. 11.4a for fully wrapped members) and 0.75*eps_fu.
    """
    if layers <= 0:
        return 0.0
    ef_mpa = modulus_gpa * 1000.0
    eps_fu = (strength_mpa / ef_mpa) if strength_mpa else 0.015
    eps_fe = min(0.004, 0.75 * eps_fu)
    ffe = ef_mpa * eps_fe
    afv_per_mm = 2.0 * layers * thickness_mm  # mm^2 per mm of height
    vf_n = afv_per_mm * ffe * (d_m * 1000.0)
    return 0.95 * vf_n / 1000.0  # psi_f = 0.95


def steel_jacket_shear_kn(plate_t_mm: float, fy_mpa: float, dim_m: float) -> float:
    """Two plates parallel to the shear direction carry shear at 0.6 fy (AISC G2)."""
    return 0.6 * fy_mpa * (2.0 * plate_t_mm) * (dim_m * 1000.0) / 1000.0


def column_shear_capacity(
    fc_kpa: float,
    width_m: float,
    depth_m: float,
    height_m: float,
    axial_kn: float,
    fy_kpa: float = 300000.0,
    tie_spacing_m: float = DEFAULT_TIE_SPACING_M,
    tie_diameter_mm: float = DEFAULT_TIE_DIAMETER_MM,
    tie_legs: int = DEFAULT_TIE_LEGS,
    mu_demand: float = 0.0,
    vf_kn: float = 0.0,
    v_steel_jacket_kn: float = 0.0,
) -> dict[str, Any]:
    """ASCE 41-17 Eq. 10-3 column shear strength Vn = k*(Vs + Vc) + Vf + Vsj  (kN).

    Vc = lambda * 0.5*sqrt(f'c)/(M/Vd) * sqrt(1 + Nu/(0.5 sqrt(f'c) Ag)) * 0.8 Ag      [MPa, mm^2 -> N]
    Vs = alpha * Av * fyt * d / s
    M/Vd clamped to [2, 4].  Axial compression increases Vc; tension (axial<=0) is ignored.
    """
    fc_mpa = max(fc_kpa, 1000.0) / 1000.0
    sqrt_fc = math.sqrt(fc_mpa)
    b_mm = width_m * 1000.0
    h_mm = depth_m * 1000.0
    ag = b_mm * h_mm
    d_m = 0.88 * depth_m
    m_vd = min(4.0, max(2.0, 0.5 * height_m / max(d_m, 1e-6)))
    n_n = min(max(float(axial_kn), 0.0) * 1000.0, 0.70 * fc_mpa * ag)
    axial_term = math.sqrt(1.0 + n_n / (0.5 * sqrt_fc * ag))
    vc_kn = (0.5 * sqrt_fc / m_vd) * axial_term * 0.8 * ag / 1000.0

    av_mm2 = tie_legs * math.pi * (tie_diameter_mm**2) / 4.0
    fyt_mpa = min(fy_kpa / 1000.0, TIE_FYT_CAP_MPA)
    alpha = tie_alpha(tie_spacing_m, d_m)
    vs_kn = alpha * av_mm2 * fyt_mpa * (d_m * 1000.0) / (tie_spacing_m * 1000.0) / 1000.0

    k = ductility_degradation_k(mu_demand)
    vn_kn = k * (vc_kn + vs_kn) + vf_kn + v_steel_jacket_kn
    phi_shear = 0.75
    # ACI 318-19 22.5.5.1 cross-check (Vc only, informational)
    aci_vc_kn = (
        0.17 * (1.0 + n_n / (14.0 * ag)) * sqrt_fc * b_mm * (d_m * 1000.0) / 1000.0
    )
    return {
        "Vc_kn": vc_kn,
        "Vs_kn": vs_kn,
        "Vf_kn": vf_kn,
        "Vsj_kn": v_steel_jacket_kn,
        "k": k,
        "alpha": alpha,
        "Vn_kn": vn_kn,
        "phi_Vn_kn": phi_shear * vn_kn,
        "Vc_aci_kn": aci_vc_kn,
        "Vn_undegraded_kn": vc_kn + vs_kn + vf_kn + v_steel_jacket_kn,
    }


def joint_shear_capacity(
    fc_kpa: float,
    col_dim_m: float,
    beam_w_m: float,
    position: str = "interior",
    confined: bool = False,
) -> float:
    """ACI 318-19 18.8.4.1 / ASCE 41 joint shear Vn = gamma * sqrt(f'c) * b_j * h_c  (kN).

    gamma (SI, MPa^0.5): 1.7 interior, 1.2 exterior (edge), 1.0 corner.  Non-conforming joints (no joint ties)
    are reduced by NONCONFORMING_JOINT_FACTOR (ASCE 41-17 Table 10-8).
    """
    gammas = {"interior": 1.7, "edge": 1.2, "exterior": 1.2, "corner": 1.0}
    gamma = gammas.get(position, 1.2)
    if not confined:
        gamma *= NONCONFORMING_JOINT_FACTOR
    sqrt_fc = math.sqrt(max(fc_kpa, 1000.0) / 1000.0)
    h_c = col_dim_m * 1000.0
    eff_bj_m = 0.5 * (beam_w_m + col_dim_m) if beam_w_m < col_dim_m else col_dim_m
    b_j = min(col_dim_m, eff_bj_m) * 1000.0
    return gamma * sqrt_fc * b_j * h_c / 1000.0


def joint_shear_demand(
    col_shear_kn: float, story_height_m: float, beam_depth_m: float
) -> float:
    """Joint horizontal shear from equilibrium: Vj = V_col*h/jd - V_col (jd = 0.9*h_beam)."""
    jd = max(0.9 * beam_depth_m, 1e-3)
    return max(col_shear_kn * story_height_m / jd - col_shear_kn, 0.0)


def joint_position(ix: int, iy: int, active_nodes: set[tuple[int, int]]) -> str:
    """Classify a grid joint by the number of active orthogonal neighbours."""
    n = sum(
        1
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
        if (ix + dx, iy + dy) in active_nodes
    )
    if n >= 4:
        return "interior"
    if n == 3:
        return "edge"
    return "corner"


def lam_teng_frp_confinement(
    fc_mpa: float,
    dim_m: float,
    layers: int,
    thickness_mm: float,
    modulus_gpa: float,
    strength_mpa: float,
    rebar_ratio: float = 0.02,
    corner_radius_ratio: float = 0.1,
) -> dict[str, float]:
    """Lam & Teng (2003) FRP-confined concrete for square sections.

    Returns f'cc (MPa), strain-capacity multiplier (eps_cu_frp / eps_cu_unconfined), lateral pressure fl (MPa).
    """
    if layers <= 0:
        return {"fcc_mpa": fc_mpa, "ecu_ratio": 1.0, "fl_mpa": 0.0, "ka": 0.0, "eps_fe": 0.0}
    ef = modulus_gpa * 1000.0
    eps_fu = strength_mpa / ef
    eps_fe = 0.55 * eps_fu  # kappa_eps = 0.55 (Lam & Teng 2003)
    d_diag = math.sqrt(2.0) * dim_m * 1000.0
    fl = 2.0 * layers * thickness_mm * ef * eps_fe / d_diag
    r = corner_radius_ratio
    ratio = (1.0 - 2.0 * r) ** 2
    ae_ac = (1.0 - (2.0 * ratio) / 3.0 - rebar_ratio) / (1.0 - rebar_ratio)
    ka = max(ae_ac, 0.1)
    fcc = fc_mpa * (1.0 + 3.3 * ka * fl / fc_mpa)
    eps_co = 0.002
    ecu_ratio = (1.75 + 12.0 * ka * (fl / fc_mpa) * (eps_fe / eps_co) ** 0.45) / 1.75
    return {
        "fcc_mpa": fcc,
        "ecu_ratio": ecu_ratio,
        "fl_mpa": fl,
        "ka": ka,
        "eps_fe": eps_fe,
    }


def steel_jacket_confinement(
    fc_mpa: float, dim_m: float, plate_t_mm: float, fy_mpa: float
) -> dict[str, float]:
    """Passive confinement from an encasing steel plate jacket (effectiveness 0.5)."""
    d_mm = dim_m * 1000.0
    fl = 0.5 * 2.0 * plate_t_mm * fy_mpa / d_mm * 0.5
    fcc = fc_mpa * (1.0 + 3.3 * fl / fc_mpa)
    return {"fcc_mpa": fcc, "ecu_ratio": 1.0 + 6.0 * fl / fc_mpa, "fl_mpa": fl}
