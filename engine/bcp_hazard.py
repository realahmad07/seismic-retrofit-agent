"""BCP-2021 (Section 1613 / ASCE 7-16) seismic hazard parameters and design spectrum."""

from __future__ import annotations

import numpy as np


RISK_CATEGORIES: dict[str, dict[str, float | str]] = {
    "II": {
        "importance_factor": 1.00,
        "allowable_drift_pct": 2.0,
        "label": "Risk Category II — Standard Occupancy (Residential / Commercial)",
    },
    "III": {
        "importance_factor": 1.25,
        "allowable_drift_pct": 1.5,
        "label": "Risk Category III — High Occupancy / Schools / Assembly",
    },
    "IV": {
        "importance_factor": 1.50,
        "allowable_drift_pct": 1.0,
        "label": "Risk Category IV — Essential Facilities (Hospitals / Emergency)",
    },
}


PAKISTAN_CITIES: dict[str, dict[str, str | float]] = {
    "muzaffarabad": {
        "id": "muzaffarabad",
        "name": "Muzaffarabad",
        "province": "Azad Jammu & Kashmir",
        "ss_g": 1.65,
        "s1_g": 0.68,
        "default_site_class": "D",
        "default_ground_motion_id": "muzaffarabad_2005_z4",
        "seismic_zone_note": "Zone 4 / Very High Hazard (Main Boundary Thrust)",
    },
    "quetta": {
        "id": "quetta",
        "name": "Quetta",
        "province": "Balochistan",
        "ss_g": 1.55,
        "s1_g": 0.64,
        "default_site_class": "D",
        "default_ground_motion_id": "quetta_chaman_z4",
        "seismic_zone_note": "Zone 4 / Very High Hazard (Chaman Fault System)",
    },
    "chitral": {
        "id": "chitral",
        "name": "Chitral",
        "province": "Khyber Pakhtunkhwa",
        "ss_g": 1.50,
        "s1_g": 0.60,
        "default_site_class": "C",
        "default_ground_motion_id": "muzaffarabad_2005_z4",
        "seismic_zone_note": "Zone 4 / Very High Hazard (Hindu Kush Seismic Belt)",
    },
    "gilgit": {
        "id": "gilgit",
        "name": "Gilgit",
        "province": "Gilgit-Baltistan",
        "ss_g": 1.40,
        "s1_g": 0.56,
        "default_site_class": "C",
        "default_ground_motion_id": "muzaffarabad_2005_z4",
        "seismic_zone_note": "Zone 4 / High Hazard (Karakoram Thrust)",
    },
    "skardu": {
        "id": "skardu",
        "name": "Skardu",
        "province": "Gilgit-Baltistan",
        "ss_g": 1.35,
        "s1_g": 0.54,
        "default_site_class": "C",
        "default_ground_motion_id": "muzaffarabad_2005_z4",
        "seismic_zone_note": "Zone 4 / High Hazard (Himalayan-Karakoram Syntaxis)",
    },
    "swat": {
        "id": "swat",
        "name": "Swat (Mingora)",
        "province": "Khyber Pakhtunkhwa",
        "ss_g": 1.30,
        "s1_g": 0.52,
        "default_site_class": "D",
        "default_ground_motion_id": "muzaffarabad_2005_z4",
        "seismic_zone_note": "Zone 3-4 / High Hazard (Swat-Malakand Thrust)",
    },
    "abbottabad": {
        "id": "abbottabad",
        "name": "Abbottabad",
        "province": "Khyber Pakhtunkhwa",
        "ss_g": 1.25,
        "s1_g": 0.50,
        "default_site_class": "D",
        "default_ground_motion_id": "muzaffarabad_2005_z4",
        "seismic_zone_note": "Zone 3 / High Hazard (Hazara-Kashmir Syntaxis)",
    },
    "mirpur": {
        "id": "mirpur",
        "name": "Mirpur",
        "province": "Azad Jammu & Kashmir",
        "ss_g": 1.20,
        "s1_g": 0.48,
        "default_site_class": "D",
        "default_ground_motion_id": "muzaffarabad_2005_z4",
        "seismic_zone_note": "Zone 3 / High Hazard (Salt Range / Jhelum Fault)",
    },
    "islamabad": {
        "id": "islamabad",
        "name": "Islamabad",
        "province": "Islamabad Capital Territory",
        "ss_g": 1.15,
        "s1_g": 0.45,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 2B-3 / Moderate-to-High Hazard (Margalla Hills Fault)",
    },
    "rawalpindi": {
        "id": "rawalpindi",
        "name": "Rawalpindi",
        "province": "Punjab",
        "ss_g": 1.10,
        "s1_g": 0.43,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 2B-3 / Moderate-to-High Hazard (Potwar Plateau)",
    },
    "peshawar": {
        "id": "peshawar",
        "name": "Peshawar",
        "province": "Khyber Pakhtunkhwa",
        "ss_g": 1.05,
        "s1_g": 0.42,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 2B-3 / Moderate-to-High Hazard (Peshawar Basin)",
    },
    "gujrat": {
        "id": "gujrat",
        "name": "Gujrat",
        "province": "Punjab",
        "ss_g": 0.85,
        "s1_g": 0.34,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 2B / Moderate Hazard (Upper Punjab Foreland)",
    },
    "sialkot": {
        "id": "sialkot",
        "name": "Sialkot",
        "province": "Punjab",
        "ss_g": 0.80,
        "s1_g": 0.32,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 2B / Moderate Hazard (Chenab-Ravi Plains)",
    },
    "karachi": {
        "id": "karachi",
        "name": "Karachi",
        "province": "Sindh",
        "ss_g": 0.75,
        "s1_g": 0.30,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 2B / Moderate Hazard (Ornach-Nal / Makran Margin)",
    },
    "gwadar": {
        "id": "gwadar",
        "name": "Gwadar",
        "province": "Balochistan",
        "ss_g": 0.95,
        "s1_g": 0.38,
        "default_site_class": "D",
        "default_ground_motion_id": "quetta_chaman_z4",
        "seismic_zone_note": "Zone 3 / High Hazard (Makran Subduction Zone)",
    },
    "lahore": {
        "id": "lahore",
        "name": "Lahore",
        "province": "Punjab",
        "ss_g": 0.60,
        "s1_g": 0.24,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 2A / Low-to-Moderate Hazard (Indus Alluvial Plain)",
    },
    "faisalabad": {
        "id": "faisalabad",
        "name": "Faisalabad",
        "province": "Punjab",
        "ss_g": 0.50,
        "s1_g": 0.20,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 2A / Low-to-Moderate Hazard (Central Punjab)",
    },
    "multan": {
        "id": "multan",
        "name": "Multan",
        "province": "Punjab",
        "ss_g": 0.45,
        "s1_g": 0.18,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 2A / Low-to-Moderate Hazard (Southern Punjab)",
    },
    "hyderabad": {
        "id": "hyderabad",
        "name": "Hyderabad",
        "province": "Sindh",
        "ss_g": 0.55,
        "s1_g": 0.22,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 2A-2B / Low-to-Moderate Hazard (Lower Indus Basin)",
    },
    "bahawalpur": {
        "id": "bahawalpur",
        "name": "Bahawalpur",
        "province": "Punjab",
        "ss_g": 0.40,
        "s1_g": 0.16,
        "default_site_class": "D",
        "default_ground_motion_id": "islamabad_margalla_z3",
        "seismic_zone_note": "Zone 1-2A / Low Hazard (Cholistan Margin)",
    },
}


# ASCE 7-16 / BCP-2021 Table 1613.2.3(1): Site Coefficient Fa
_SS_BREAKPOINTS = np.array([0.25, 0.50, 0.75, 1.00, 1.25, 1.50], dtype=float)
_FA_TABLE: dict[str, np.ndarray] = {
    "A": np.array([0.8, 0.8, 0.8, 0.8, 0.8, 0.8], dtype=float),
    "B": np.array([0.9, 0.9, 0.9, 0.9, 0.9, 0.9], dtype=float),
    "C": np.array([1.3, 1.3, 1.2, 1.2, 1.2, 1.2], dtype=float),
    "D": np.array([1.6, 1.4, 1.2, 1.1, 1.0, 1.0], dtype=float),
    "E": np.array([2.4, 1.7, 1.3, 1.1, 0.9, 0.8], dtype=float),
}

# ASCE 7-16 / BCP-2021 Table 1613.2.3(2): Site Coefficient Fv
_S1_BREAKPOINTS = np.array([0.10, 0.20, 0.30, 0.40, 0.50, 0.60], dtype=float)
_FV_TABLE: dict[str, np.ndarray] = {
    "A": np.array([0.8, 0.8, 0.8, 0.8, 0.8, 0.8], dtype=float),
    "B": np.array([0.8, 0.8, 0.8, 0.8, 0.8, 0.8], dtype=float),
    "C": np.array([1.5, 1.5, 1.5, 1.5, 1.5, 1.4], dtype=float),
    "D": np.array([2.4, 2.2, 2.0, 1.9, 1.8, 1.7], dtype=float),
    "E": np.array([4.2, 3.3, 2.8, 2.4, 2.2, 2.0], dtype=float),
}


def _determine_sdc(sds_g: float, sd1_g: float, s1_g: float, risk_category: str) -> str:
    """Determine Seismic Design Category (A..F) per BCP-2021 / ASCE 7-16."""
    if s1_g >= 0.75:
        return "F" if risk_category == "IV" else "E"

    if risk_category == "IV":
        if sds_g < 0.167:
            sdc_ds = "A"
        elif sds_g < 0.33:
            sdc_ds = "C"
        elif sds_g < 0.50:
            sdc_ds = "D"
        else:
            sdc_ds = "D"

        if sd1_g < 0.067:
            sdc_d1 = "A"
        elif sd1_g < 0.133:
            sdc_d1 = "C"
        elif sd1_g < 0.20:
            sdc_d1 = "D"
        else:
            sdc_d1 = "D"
    else:
        if sds_g < 0.167:
            sdc_ds = "A"
        elif sds_g < 0.33:
            sdc_ds = "B"
        elif sds_g < 0.50:
            sdc_ds = "C"
        else:
            sdc_ds = "D"

        if sd1_g < 0.067:
            sdc_d1 = "A"
        elif sd1_g < 0.133:
            sdc_d1 = "B"
        elif sd1_g < 0.20:
            sdc_d1 = "C"
        else:
            sdc_d1 = "D"

    return max(sdc_ds, sdc_d1)


def compute_bcp2021_hazard(
    city_id: str,
    site_class: str = "D",
    risk_category: str = "II",
) -> dict:
    """Compute BCP-2021 / ASCE 7-16 seismic hazard parameters and design spectrum."""
    city_key = city_id.strip().lower()
    if city_key not in PAKISTAN_CITIES:
        raise ValueError(
            f"Unknown city_id {city_id!r}. Available: {sorted(PAKISTAN_CITIES.keys())}"
        )

    sc = site_class.strip().upper()
    if sc not in _FA_TABLE:
        raise ValueError(f"Unsupported site_class {site_class!r}. Use A, B, C, D, or E.")

    rc = risk_category.strip().upper()
    if rc not in RISK_CATEGORIES:
        raise ValueError(
            f"Unsupported risk_category {risk_category!r}. Use II, III, or IV."
        )

    city = PAKISTAN_CITIES[city_key]
    ss_g = float(city["ss_g"])
    s1_g = float(city["s1_g"])
    ie = float(RISK_CATEGORIES[rc]["importance_factor"])

    fa = float(np.interp(ss_g, _SS_BREAKPOINTS, _FA_TABLE[sc]))
    fv = float(np.interp(s1_g, _S1_BREAKPOINTS, _FV_TABLE[sc]))

    sms_g = fa * ss_g
    sm1_g = fv * s1_g
    sds_g = (2.0 / 3.0) * sms_g
    sd1_g = (2.0 / 3.0) * sm1_g

    ts_s = (sd1_g / sds_g) if sds_g > 0.0 else 0.0
    t0_s = 0.2 * ts_s

    design_pga_g = round(max(0.12, min(0.75, 0.4 * sds_g * ie)), 4)
    sdc = _determine_sdc(sds_g, sd1_g, s1_g, rc)

    periods = np.linspace(0.05, 2.50, 35)
    sa_values: list[float] = []
    for t in periods:
        t_val = float(t)
        if t0_s > 0.0 and t_val < t0_s:
            sa = sds_g * (0.4 + 0.6 * (t_val / t0_s))
        elif t_val <= ts_s:
            sa = sds_g
        else:
            sa = min(sds_g, sd1_g / t_val)
        sa_values.append(round(float(sa), 4))

    return {
        "city_id": city["id"],
        "city_name": city["name"],
        "province": city["province"],
        "site_class": sc,
        "risk_category": rc,
        "importance_factor": ie,
        "allowable_drift_pct": float(RISK_CATEGORIES[rc]["allowable_drift_pct"]),
        "default_ground_motion_id": city["default_ground_motion_id"],
        "seismic_zone_note": city["seismic_zone_note"],
        "ss_g": round(ss_g, 4),
        "s1_g": round(s1_g, 4),
        "fa": round(fa, 4),
        "fv": round(fv, 4),
        "sms_g": round(sms_g, 4),
        "sm1_g": round(sm1_g, 4),
        "sds_g": round(sds_g, 4),
        "sd1_g": round(sd1_g, 4),
        "t0_s": round(t0_s, 4),
        "ts_s": round(ts_s, 4),
        "design_pga_g": design_pga_g,
        "sdc": sdc,
        "design_spectrum": {
            "periods_s": [round(float(p), 4) for p in periods],
            "sa_g": sa_values,
        },
    }
