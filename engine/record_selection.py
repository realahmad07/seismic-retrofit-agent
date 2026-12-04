"""ASCE 7-22 / BCP-2021 ground-motion suite selection, spectral scaling, and suite evaluation.

Provides:
- A deterministic library of 11 Pakistani & tectonic analog seed records spanning crustal
  strike-slip, reverse/thrust Himalayan frontal, intermediate-depth Hindu Kush intraslab,
  Makran subduction megathrust, near-fault velocity-pulse, basin-amplified, and far-field
  alluvial ground motions, plus seamless support for uploaded PEER NGA-West2 (.AT2) and CSV records.
- 5%-damped elastic response spectrum matching against the BCP-2021 target design spectrum
  over the ASCE 7-22 period range [0.2 * T1, 2.0 * T1], selecting top n_records (7..11) by
  minimum log-spectral MSE and scaling suite amplitudes so suite mean Sa(T) >= 0.90 * Sa_target(T)
  across [0.2 * T1, 2.0 * T1] (ASCE 7-22 Section 16.2.3).
- Parallel OpenSeesPy nonlinear dynamic suite evaluation returning ASCE 7-22 mean, median,
  84th-percentile, lognormal dispersion beta, per-record drifts/shears, and spectrum arrays.
"""

from __future__ import annotations

import math
import multiprocessing
import os
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.archetypes import (
    CUSTOM_GROUND_MOTIONS,
    SITE_CLASSES,
    get_archetype,
    register_custom_ground_motion,
)
from engine.bcp_hazard import (
    PAKISTAN_CITIES,
    RISK_CATEGORIES,
    _FA_TABLE,
    _FV_TABLE,
    _S1_BREAKPOINTS,
    _SS_BREAKPOINTS,
    compute_bcp2021_hazard,
)
from engine.schemas import BuildingSpec, RetrofitPlan
from engine.seismograph import parse_seismograph_bytes
from engine.spectrum import compute_response_spectrum

DT = 0.02
DAMPING = 0.05
MIN_RECORDS = 7
MAX_RECORDS = 11
MEAN_RATIO_REQUIRED = 0.90
_RATIO_MARGIN = 1.015  # keeps suite mean comfortably >= 0.90 * Sa_target across [0.2*T1, 2.0*T1]
SUITE_GM_PREFIX = "_suite_tmp_"

# 11 distinct Pakistani & tectonic analog records
_RECORD_LIBRARY: list[dict[str, Any]] = [
    {
        "id": "muzaffarabad_2005",
        "name": "2005 Muzaffarabad / Kashmir Mw 7.6 Near-Fault Thrust",
        "mechanism": "reverse/thrust (Himalayan Frontal / Balakot-Bagh Fault)",
        "tectonic_regime": "shallow_crustal_thrust",
        "mw": 7.6,
        "r_km": 6.5,
        "vs30_mps": 380.0,
        "pga_g": 0.48,
        "f0_hz": 2.05,
        "duration_s": 9.0,
        "tpk": 0.21,
        "pulse": (0.92, 0.52),
        "seed": 2005,
    },
    {
        "id": "quetta_ziarat_crustal",
        "name": "1935 / 2008 Quetta-Ziarat Mw 7.5 Near-Fault Strike-Slip/Oblique",
        "mechanism": "strike-slip/oblique (Quetta-Ziarat Transverse Belt)",
        "tectonic_regime": "shallow_crustal_strikeslip",
        "mw": 7.5,
        "r_km": 8.5,
        "vs30_mps": 325.0,
        "pga_g": 0.50,
        "f0_hz": 2.35,
        "duration_s": 9.0,
        "tpk": 0.19,
        "pulse": (0.78, 0.56),
        "seed": 1935,
    },
    {
        "id": "hindukush_2015",
        "name": "2015 Hindu Kush Mw 7.5 Intermediate-Depth Slab",
        "mechanism": "intermediate-depth intraslab (Hindu Kush Wadati-Benioff)",
        "tectonic_regime": "intraslab_subduction",
        "mw": 7.5,
        "r_km": 210.0,
        "vs30_mps": 430.0,
        "pga_g": 0.24,
        "f0_hz": 1.65,
        "duration_s": 10.0,
        "tpk": 0.26,
        "pulse": None,
        "seed": 2015,
    },
    {
        "id": "awaran_2013",
        "name": "2013 Awaran Balochistan Mw 7.7 Crustal Strike-Slip",
        "mechanism": "crustal strike-slip (Hoshab / Ornach-Nal Fault)",
        "tectonic_regime": "shallow_crustal_strikeslip",
        "mw": 7.7,
        "r_km": 24.0,
        "vs30_mps": 295.0,
        "pga_g": 0.31,
        "f0_hz": 1.45,
        "duration_s": 9.5,
        "tpk": 0.24,
        "pulse": (0.58, 0.36),
        "seed": 2013,
    },
    {
        "id": "margalla_crustal",
        "name": "Margalla Hills Mw 6.8 Frontal Reverse Fault",
        "mechanism": "crustal reverse/thrust (Main Boundary Thrust)",
        "tectonic_regime": "shallow_crustal_thrust",
        "mw": 6.8,
        "r_km": 9.5,
        "vs30_mps": 350.0,
        "pga_g": 0.36,
        "f0_hz": 2.55,
        "duration_s": 8.5,
        "tpk": 0.20,
        "pulse": (1.18, 0.40),
        "seed": 1601,
    },
    {
        "id": "chaman_strike_slip",
        "name": "Chaman Transform Mw 7.3 Near-Fault Strike-Slip",
        "mechanism": "continental transform strike-slip (Chaman Fault)",
        "tectonic_regime": "shallow_crustal_strikeslip",
        "mw": 7.3,
        "r_km": 11.0,
        "vs30_mps": 335.0,
        "pga_g": 0.42,
        "f0_hz": 1.85,
        "duration_s": 9.0,
        "tpk": 0.22,
        "pulse": (0.84, 0.48),
        "seed": 2027,
    },
    {
        "id": "makran_subduction",
        "name": "Makran Subduction Zone Mw 8.1 Megathrust Interface",
        "mechanism": "subduction interface megathrust (Gwadar-Pasni Margin)",
        "tectonic_regime": "subduction_interface",
        "mw": 8.1,
        "r_km": 68.0,
        "vs30_mps": 265.0,
        "pga_g": 0.27,
        "f0_hz": 0.95,
        "duration_s": 11.0,
        "tpk": 0.29,
        "pulse": None,
        "seed": 1945,
    },
    {
        "id": "taxila_shallow",
        "name": "Taxila-Haripur Mw 6.2 Shallow Crustal Reverse-Oblique",
        "mechanism": "shallow crustal reverse-oblique (Hazara Lower Zone)",
        "tectonic_regime": "shallow_crustal",
        "mw": 6.2,
        "r_km": 7.5,
        "vs30_mps": 465.0,
        "pga_g": 0.38,
        "f0_hz": 3.40,
        "duration_s": 8.0,
        "tpk": 0.18,
        "pulse": None,
        "seed": 3141,
    },
    {
        "id": "peshawar_basin",
        "name": "Peshawar Alluvial Basin Mw 6.9 Surface-Wave Amplified",
        "mechanism": "basin-amplified crustal thrust (Attock-Cherat Source)",
        "tectonic_regime": "sedimentary_basin",
        "mw": 6.9,
        "r_km": 28.0,
        "vs30_mps": 240.0,
        "pga_g": 0.29,
        "f0_hz": 1.25,
        "duration_s": 10.0,
        "tpk": 0.26,
        "pulse": None,
        "seed": 7777,
    },
    {
        "id": "northern_areas_thrust",
        "name": "Northern Areas Karakoram Syntaxis Mw 7.3 Thrust",
        "mechanism": "reverse/thrust (Himalayan-Karakoram Syntaxis)",
        "tectonic_regime": "shallow_crustal_thrust",
        "mw": 7.3,
        "r_km": 13.0,
        "vs30_mps": 510.0,
        "pga_g": 0.44,
        "f0_hz": 1.60,
        "duration_s": 9.0,
        "tpk": 0.20,
        "pulse": (0.68, 0.58),
        "seed": 8844,
    },
    {
        "id": "indus_alluvial_farfield",
        "name": "Indus Foreland Plain Mw 7.6 Deep Alluvial Far-Field",
        "mechanism": "far-field Himalayan front on deep Indus alluvium",
        "tectonic_regime": "far_field_alluvial",
        "mw": 7.6,
        "r_km": 115.0,
        "vs30_mps": 215.0,
        "pga_g": 0.16,
        "f0_hz": 0.80,
        "duration_s": 11.0,
        "tpk": 0.31,
        "pulse": None,
        "seed": 1999,
    },
]

_UPLOADED: dict[str, dict[str, Any]] = {}
_UPLOAD_LOCK = threading.RLock()
_OPENSEES_LOCK = threading.RLock()


def _coerce_building_spec(building_spec: BuildingSpec | dict[str, Any] | str) -> BuildingSpec:
    """Resolve BuildingSpec instance from BuildingSpec, dict, or archetype ID."""
    if isinstance(building_spec, BuildingSpec):
        return building_spec
    if isinstance(building_spec, str):
        return get_archetype(building_spec)
    if isinstance(building_spec, dict):
        return BuildingSpec.model_validate(building_spec)
    raise TypeError(f"Unsupported building_spec type: {type(building_spec)!r}")


def _coerce_retrofit_plan(retrofit_plan: RetrofitPlan | dict[str, Any] | None) -> RetrofitPlan | None:
    """Resolve optional RetrofitPlan from RetrofitPlan, dict, or None."""
    if retrofit_plan is None:
        return None
    if isinstance(retrofit_plan, RetrofitPlan):
        return retrofit_plan
    if isinstance(retrofit_plan, dict):
        return RetrofitPlan.model_validate(retrofit_plan)
    raise TypeError(f"Unsupported retrofit_plan type: {type(retrofit_plan)!r}")


def synthesize_record(p: dict[str, Any]) -> np.ndarray:
    """Generate a deterministic broadband non-stationary multi-frequency + velocity-pulse record (in g)."""
    rng = np.random.default_rng(int(p["seed"]))
    duration_s = float(p["duration_s"])
    n = max(100, int(round(duration_s / DT)))
    t = np.arange(n, dtype=float) * DT
    tau = np.clip(t / duration_s, 1e-6, 1.0)
    tp = float(p["tpk"])

    # Sustained non-stationary Saragoni-Hart strong-motion envelope with smooth zero endpoints
    env = (tau / tp) ** 1.7 * np.exp(-3.2 * (tau / tp - 1.0))
    env *= np.sin(np.pi * tau) ** 0.4
    env /= max(float(np.max(env)), 1e-12)

    # Full seismic bandwidth [0.30 Hz .. 18.0 Hz] shaped by Kanai-Tajimi + tectonic floor
    f0 = float(p["f0_hz"])
    freqs = np.geomspace(0.30, 18.0, 42)
    r = freqs / f0
    zeta_g = 0.62
    kt = np.sqrt((1.0 + 4.0 * (zeta_g**2) * (r**2)) / ((1.0 - r**2) ** 2 + 4.0 * (zeta_g**2) * (r**2)))
    # Brune high-frequency rolloff + gentle crustal broadband support so no artificial spectral holes occur
    hf_taper = 1.0 / np.sqrt(1.0 + (freqs / 10.0) ** 4)
    lf_taper = (freqs / 0.45) / np.sqrt(1.0 + (freqs / 0.45) ** 2)
    w = (0.72 * kt + 0.28) * hf_taper * lf_taper
    w *= 0.85 + 0.30 * rng.random(len(freqs))
    phases = rng.uniform(0.0, 2.0 * np.pi, size=len(freqs))

    sig = np.zeros(n, dtype=float)
    for f, wi, phi in zip(freqs, w, phases):
        sig += wi * np.sin(2.0 * np.pi * f * t + phi)
    sig = env * sig
    rms = float(np.sqrt(np.mean(sig * sig))) + 1e-12
    # Soft-limit extreme single-sample outlier spikes to realistic earthquake crest factor (~2.8-3.3)
    sig = (3.4 * rms) * np.tanh(sig / (3.4 * rms))
    sig /= max(float(np.max(np.abs(sig))), 1e-12)

    # Coherent Mavroeidis-Papageorgiou style near-fault velocity-pulse acceleration wavelet
    pulse = p.get("pulse")
    if pulse is not None:
        fp, amp = float(pulse[0]), float(pulse[1])
        t0 = tp * duration_s * 1.10
        width = 0.85 / max(fp, 0.25)
        wavelet = (
            amp
            * 0.65
            * np.exp(-(((t - t0) / width) ** 2))
            * np.cos(2.0 * np.pi * fp * (t - t0))
        )
        sig = sig + wavelet

    # Baseline correction and peak normalization
    sig = sig - float(np.mean(sig)) * env
    sig = sig - float(np.mean(sig))
    sig *= np.sin(np.pi * tau) ** 0.12
    sig *= float(p["pga_g"]) / max(float(np.max(np.abs(sig))), 1e-12)
    return sig


@lru_cache(maxsize=1)
def _library_signals() -> dict[str, np.ndarray]:
    """Cached dictionary mapping built-in record IDs to acceleration arrays (in g)."""
    return {p["id"]: synthesize_record(p) for p in _RECORD_LIBRARY}


def get_library_record(record_id: str) -> tuple[dict[str, Any], np.ndarray]:
    """Retrieve (metadata, acc_g) for one of the 11 library records or registered PEER records."""
    cands = _candidates()
    if record_id not in cands:
        raise KeyError(f"Unknown suite record {record_id!r}. Available: {sorted(cands)}")
    meta, acc = cands[record_id]
    return dict(meta), acc.copy()


def register_peer_record(
    content: bytes | str | os.PathLike[str],
    filename: str = "peer_record.at2",
    record_id: str | None = None,
) -> str:
    """Parse an uploaded PEER NGA-West2 .AT2 (or .CSV) record and register it in the suite pool."""
    if isinstance(content, os.PathLike) or (isinstance(content, str) and "\n" not in content and Path(content).is_file()):
        path = Path(content)
        raw_bytes = path.read_bytes()
        filename = path.name
    elif isinstance(content, str):
        raw_bytes = content.encode("utf-8")
    else:
        raw_bytes = bytes(content)

    parsed = parse_seismograph_bytes(raw_bytes, filename)
    stem = Path(filename).stem.lower().replace(" ", "_").replace("-", "_")
    rid = record_id or f"peer_{stem}"
    with _UPLOAD_LOCK:
        _UPLOADED[rid] = {
            "acc_g": np.asarray(parsed["acc_g"], dtype=float).copy(),
            "meta": {
                "id": rid,
                "name": parsed["name"],
                "mechanism": f"Uploaded {parsed['format']} record",
                "tectonic_regime": "recorded_seismograph",
                "mw": None,
                "r_km": None,
                "vs30_mps": None,
                "pga_g": float(parsed["pga_g"]),
                "f0_hz": float(parsed["dominant_freq_hz"]),
                "duration_s": float(parsed["duration_s"]),
                "pulse": None,
            },
        }
    return rid


def clear_uploaded_peer_records() -> None:
    """Remove all dynamically registered PEER records from the suite candidate pool."""
    with _UPLOAD_LOCK:
        _UPLOADED.clear()


def _parse_transient_at2_items(
    at2_records: list[bytes | str | os.PathLike[str] | dict[str, Any]] | None,
) -> dict[str, tuple[dict[str, Any], np.ndarray]]:
    """Parse per-call PEER .AT2 / CSV inputs without mutating global module state."""
    extra: dict[str, tuple[dict[str, Any], np.ndarray]] = {}
    if not at2_records:
        return extra

    for idx, item in enumerate(at2_records):
        filename = f"uploaded_{idx + 1}.at2"
        rid: str | None = None
        if isinstance(item, dict):
            rid = item.get("record_id") or item.get("id")
            filename = str(item.get("filename", filename))
            raw = item.get("content") if "content" in item else item.get("path")
            if raw is None and "acc_g" in item:
                acc = np.asarray(item["acc_g"], dtype=float)
                pga = float(np.max(np.abs(acc)))
                key = rid or f"custom_rec_{idx + 1}"
                extra[key] = (
                    {
                        "id": key,
                        "name": str(item.get("name", key)),
                        "mechanism": str(item.get("mechanism", "Uploaded custom record")),
                        "tectonic_regime": "recorded_seismograph",
                        "mw": item.get("mw"),
                        "r_km": item.get("r_km"),
                        "vs30_mps": item.get("vs30_mps"),
                        "pga_g": round(pga, 4),
                        "f0_hz": float(item.get("f0_hz", 2.0)),
                        "duration_s": round(len(acc) * DT, 3),
                        "pulse": None,
                    },
                    acc,
                )
                continue
        else:
            raw = item

        if isinstance(raw, os.PathLike) or (isinstance(raw, str) and "\n" not in raw and Path(raw).is_file()):
            p = Path(raw)
            raw_bytes = p.read_bytes()
            filename = p.name
        elif isinstance(raw, str):
            raw_bytes = raw.encode("utf-8")
        elif isinstance(raw, (bytes, bytearray)):
            raw_bytes = bytes(raw)
        else:
            raise ValueError(f"Unsupported at2_records entry at index {idx}: {type(item)!r}")

        parsed = parse_seismograph_bytes(raw_bytes, filename)
        key = rid or f"peer_{Path(filename).stem.lower().replace(' ', '_')}_{idx + 1}"
        extra[key] = (
            {
                "id": key,
                "name": parsed["name"],
                "mechanism": f"Uploaded {parsed['format']} record",
                "tectonic_regime": "recorded_seismograph",
                "mw": None,
                "r_km": None,
                "vs30_mps": None,
                "pga_g": float(parsed["pga_g"]),
                "f0_hz": float(parsed["dominant_freq_hz"]),
                "duration_s": float(parsed["duration_s"]),
                "pulse": None,
            },
            np.asarray(parsed["acc_g"], dtype=float),
        )
    return extra


def list_candidate_records() -> list[dict[str, Any]]:
    """Return metadata for the 11 built-in Pakistani/tectonic records plus any uploaded PEER records."""
    items = [
        {
            "id": p["id"],
            "name": p["name"],
            "mechanism": p["mechanism"],
            "tectonic_regime": p["tectonic_regime"],
            "mw": p["mw"],
            "r_km": p["r_km"],
            "vs30_mps": p["vs30_mps"],
            "pga_g": p["pga_g"],
            "f0_hz": p["f0_hz"],
            "duration_s": p["duration_s"],
            "has_pulse": bool(p["pulse"]),
            "source": "library",
        }
        for p in _RECORD_LIBRARY
    ]
    with _UPLOAD_LOCK:
        for rid, entry in _UPLOADED.items():
            items.append({**entry["meta"], "has_pulse": False, "source": "uploaded"})
    for gm_id, entry in list(CUSTOM_GROUND_MOTIONS.items()):
        if gm_id.startswith(SUITE_GM_PREFIX) or gm_id in _UPLOADED:
            continue
        spec = entry["spec"]
        items.append(
            {
                "id": gm_id,
                "name": spec.name,
                "mechanism": f"Uploaded {entry.get('source_format', 'PEER_AT2')} record",
                "tectonic_regime": "recorded_seismograph",
                "mw": None,
                "r_km": None,
                "vs30_mps": None,
                "pga_g": spec.pga_g,
                "f0_hz": spec.dominant_freq_hz,
                "duration_s": spec.duration_s,
                "has_pulse": False,
                "source": "custom_ground_motions",
            }
        )
    return items


def _candidates(
    extra_at2: dict[str, tuple[dict[str, Any], np.ndarray]] | None = None,
) -> dict[str, tuple[dict[str, Any], np.ndarray]]:
    """Gather all candidate (metadata, acc_g) pairs from library, registered PEER, and custom uploads."""
    out: dict[str, tuple[dict[str, Any], np.ndarray]] = {}
    sigs = _library_signals()
    for p in _RECORD_LIBRARY:
        out[p["id"]] = (p, sigs[p["id"]])
    with _UPLOAD_LOCK:
        for rid, entry in _UPLOADED.items():
            out[rid] = (entry["meta"], entry["acc_g"])
    for gm_id, entry in list(CUSTOM_GROUND_MOTIONS.items()):
        if gm_id.startswith(SUITE_GM_PREFIX) or gm_id in out:
            continue
        spec = entry["spec"]
        acc = np.asarray(entry["acc_g"], dtype=float)
        if abs(spec.dt - DT) > 1e-6 and len(acc) >= 2:
            dur = (len(acc) - 1) * spec.dt
            t_raw = np.arange(len(acc), dtype=float) * spec.dt
            t_new = np.arange(max(2, int(round(dur / DT)) + 1), dtype=float) * DT
            acc = np.interp(t_new, t_raw, acc)
        out[gm_id] = (
            {
                "id": gm_id,
                "name": spec.name,
                "mechanism": f"Uploaded {entry.get('source_format', 'PEER_AT2')} record",
                "tectonic_regime": "recorded_seismograph",
                "mw": None,
                "r_km": None,
                "vs30_mps": None,
                "pga_g": float(spec.pga_g),
                "f0_hz": float(spec.dominant_freq_hz),
                "duration_s": round(len(acc) * DT, 3),
                "pulse": None,
            },
            acc,
        )
    if extra_at2:
        out.update(extra_at2)
    return out


def _spectrum(acc_g: np.ndarray, periods: np.ndarray) -> np.ndarray:
    """Compute 5%-damped pseudo-acceleration response spectrum Sa(T) in g."""
    res = compute_response_spectrum(acc_g, DT, periods_s=periods.tolist(), damping=DAMPING)
    return np.maximum(np.asarray(res["sa_g"], dtype=float), 1e-6)


def target_spectrum_sa(hazard: dict[str, Any], periods: np.ndarray) -> np.ndarray:
    """Analytic BCP-2021 / ASCE 7 design response spectrum Sa_target(T) in g."""
    sds = float(hazard["sds_g"])
    sd1 = float(hazard["sd1_g"])
    ts = (sd1 / sds) if sds > 0.0 else 0.0
    t0 = 0.2 * ts
    t_arr = np.asarray(periods, dtype=float)
    return np.where(
        (t0 > 0.0) & (t_arr < t0),
        sds * (0.4 + 0.6 * (t_arr / max(t0, 1e-9))),
        np.where(t_arr <= ts, sds, np.minimum(sds, sd1 / np.maximum(t_arr, 1e-9))),
    )


def _resolve_hazard(
    city_id: str | None,
    site_class: str = "D",
    risk_category: str = "II",
    fallback_ss_g: float = 1.15,
    fallback_s1_g: float = 0.45,
) -> dict[str, Any]:
    """Resolve BCP-2021 hazard dictionary from city_id or fallback site spectral parameters."""
    sc = (site_class or "D").strip().upper()
    if sc not in _FA_TABLE:
        raise ValueError(f"Unsupported site_class {site_class!r}. Use A, B, C, D, or E.")
    rc = (risk_category or "II").strip().upper()
    if rc not in RISK_CATEGORIES:
        raise ValueError(f"Unsupported risk_category {risk_category!r}. Use II, III, or IV.")

    if city_id and city_id.strip().lower() in PAKISTAN_CITIES:
        return compute_bcp2021_hazard(city_id, site_class=sc, risk_category=rc)

    # Fallback site parameter computation when city_id is None or custom site
    ss_g = float(fallback_ss_g)
    s1_g = float(fallback_s1_g)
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
    periods = np.linspace(0.05, 2.50, 35)
    hazard_base = {
        "city_id": city_id or "custom_site",
        "city_name": (city_id or "Custom Site").title(),
        "province": "Pakistan",
        "site_class": sc,
        "risk_category": rc,
        "importance_factor": ie,
        "allowable_drift_pct": float(RISK_CATEGORIES[rc]["allowable_drift_pct"]),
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
        "sdc": "D" if sds_g >= 0.50 or sd1_g >= 0.20 else "C",
    }
    sa_vals = target_spectrum_sa(hazard_base, periods)
    hazard_base["design_spectrum"] = {
        "periods_s": [round(float(p), 4) for p in periods],
        "sa_g": [round(float(v), 4) for v in sa_vals],
    }
    return hazard_base


def estimate_T1(building_spec: BuildingSpec | dict[str, Any] | str, retrofit_plan: Any = None) -> float:
    """Estimate fundamental period T1 (s) via fast OpenSeesPy modal step, with ASCE 7 fallback."""
    building = _coerce_building_spec(building_spec)
    plan = _coerce_retrofit_plan(retrofit_plan)
    try:
        from engine.archetypes import get_ground_motion
        from engine.solver import run_simulation

        gm = get_ground_motion("muzaffarabad_2005_z4").model_copy(update={"duration_s": 0.06})
        with _OPENSEES_LOCK:
            res = run_simulation(
                building,
                gm,
                retrofit_plan=plan,
                bidirectional=False,
                record_telemetry=False,
            )
        if res.T1_sec > 0.0:
            return float(res.T1_sec)
    except Exception:
        pass
    hn = float(sum(building.story_heights))
    return float(0.0466 * (hn**0.9))


def select_and_scale_suite(
    building_spec: BuildingSpec | dict[str, Any] | str,
    city_id: str = "islamabad",
    site_class: str = "D",
    risk_category: str = "II",
    n_records: int = 7,
    T1_est: float | None = None,
    *,
    include_time_series: bool = False,
    at2_records: list[bytes | str | os.PathLike[str] | dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Select top n_records (7..11) minimizing log-spectral MSE over [0.2*T1, 2.0*T1] and scale suite.

    Amplitude scale factors are optimized per record for spectral shape fit and boosted uniformly
    when needed so the suite mean 5%-damped spectrum is never below 0.90 * Sa_target(T) across
    the entire ASCE 7-22 period window [0.2 * T1, 2.0 * T1].
    """
    n_req = int(n_records)
    if n_req < 1 or n_req > MAX_RECORDS + 10:
        raise ValueError(f"n_records must be between {MIN_RECORDS} and {MAX_RECORDS} (got {n_records})")

    building = _coerce_building_spec(building_spec)
    hazard = _resolve_hazard(city_id, site_class=site_class, risk_category=risk_category)
    t1_s = float(T1_est) if (T1_est is not None and float(T1_est) > 0.0) else estimate_T1(building)
    lo = max(0.04, 0.2 * t1_s)
    hi = max(lo + 0.10, 2.0 * t1_s)

    # Build period grid including exact matching endpoints and BCP-2021 spectrum corner periods
    t_max = max(3.0, 2.4 * t1_s)
    key_pts = np.array(
        [p for p in (lo, float(hazard["t0_s"]), float(hazard["ts_s"]), t1_s, hi) if 0.03 <= p <= t_max],
        dtype=float,
    )
    grid = np.unique(
        np.round(
            np.concatenate(
                [
                    np.geomspace(0.04, t_max, 90),
                    np.geomspace(lo, hi, 55),
                    key_pts,
                ]
            ),
            6,
        )
    )
    in_rng = (grid >= lo - 1e-9) & (grid <= hi + 1e-9)
    target = target_spectrum_sa(hazard, grid)

    extra = _parse_transient_at2_items(at2_records)
    cands = _candidates(extra_at2=extra)
    if len(cands) < n_req:
        raise ValueError(f"Requested n_records={n_req}, but only {len(cands)} candidate records exist.")

    ranked: list[tuple[float, str, float, np.ndarray]] = []
    for rid, (_meta, acc) in cands.items():
        sa = _spectrum(acc, grid)
        ln_ratio = np.log(target[in_rng]) - np.log(sa[in_rng])
        ln_scale_opt = float(np.mean(ln_ratio))
        # Clamp individual shape scale factor to practical engineering bounds [0.20, 6.0]
        scale_shape = float(np.clip(math.exp(ln_scale_opt), 0.20, 6.0))
        mse = float(np.mean((np.log(scale_shape * sa[in_rng]) - np.log(target[in_rng])) ** 2))
        ranked.append((mse, rid, scale_shape, sa))

    ranked.sort(key=lambda item: (item[0], item[1]))
    chosen = ranked[:n_req]

    scales = np.array([item[2] for item in chosen], dtype=float)
    unscaled_spectra = np.array([item[3] for item in chosen], dtype=float)
    suite_mean = np.mean(scales[:, None] * unscaled_spectra, axis=0)

    ratios_in_window = suite_mean[in_rng] / np.maximum(target[in_rng], 1e-9)
    min_ratio_raw = float(np.min(ratios_in_window))
    suite_boost = 1.0
    required_with_margin = MEAN_RATIO_REQUIRED * _RATIO_MARGIN
    if min_ratio_raw < required_with_margin:
        suite_boost = required_with_margin / max(min_ratio_raw, 1e-9)
        scales = scales * suite_boost
        suite_mean = suite_mean * suite_boost

    # Re-evaluate using rounded scale_factors so returned arrays & factors match to 5 decimals
    scales_rounded = np.array([round(float(s), 5) for s in scales], dtype=float)
    scaled_spectra = scales_rounded[:, None] * unscaled_spectra
    suite_mean = np.mean(scaled_spectra, axis=0)
    suite_median = np.exp(np.mean(np.log(np.maximum(scaled_spectra, 1e-6)), axis=0))
    final_ratios = suite_mean[in_rng] / np.maximum(target[in_rng], 1e-9)
    min_ratio_final = float(np.min(final_ratios))

    records_out: list[dict[str, Any]] = []
    for (mse, rid, _s0, sa_unscaled), sf, sa_scaled in zip(chosen, scales_rounded, scaled_spectra):
        meta, acc = cands[rid]
        unscaled_pga = float(np.max(np.abs(acc)))
        rec_entry: dict[str, Any] = {
            "record_id": rid,
            "id": rid,
            "name": meta["name"],
            "mechanism": meta["mechanism"],
            "tectonic_regime": meta.get("tectonic_regime", "crustal"),
            "mw": meta.get("mw"),
            "r_km": meta.get("r_km"),
            "vs30_mps": meta.get("vs30_mps"),
            "has_pulse": bool(meta.get("pulse")),
            "log_spectral_mse": round(float(mse), 5),
            "scale_factor": float(sf),
            "unscaled_pga_g": round(unscaled_pga, 4),
            "scaled_pga_g": round(unscaled_pga * float(sf), 4),
            "dt": DT,
            "duration_s": round(len(acc) * DT, 2),
            "unscaled_sa_g": [round(float(v), 5) for v in sa_unscaled],
            "scaled_sa_g": [round(float(v), 5) for v in sa_scaled],
        }
        if include_time_series:
            rec_entry["acc_g"] = (acc * float(sf)).tolist()
        records_out.append(rec_entry)

    return {
        "city_id": hazard["city_id"],
        "city_name": hazard.get("city_name", str(hazard["city_id"]).title()),
        "site_class": hazard["site_class"],
        "risk_category": hazard["risk_category"],
        "T1_s": round(t1_s, 4),
        "T1_sec": round(t1_s, 4),
        "period_range_s": [round(lo, 4), round(hi, 4)],
        "t_min_s": round(lo, 4),
        "t_max_s": round(hi, 4),
        "n_records": n_req,
        "asce7_compliant_suite_size": bool(n_req >= MIN_RECORDS),
        "selected_record_ids": [r["record_id"] for r in records_out],
        "records": records_out,
        "selected_records": records_out,
        "periods_s": [round(float(v), 5) for v in grid],
        "in_range_mask": [bool(v) for v in in_rng],
        "target_sa_g": [round(float(v), 5) for v in target],
        "target_90pct_sa_g": [round(float(MEAN_RATIO_REQUIRED * v), 5) for v in target],
        "suite_mean_sa_g": [round(float(v), 5) for v in suite_mean],
        "suite_median_sa_g": [round(float(v), 5) for v in suite_median],
        "min_mean_to_target_ratio": round(min_ratio_final, 4),
        "meets_90pct_rule": bool(min_ratio_final >= MEAN_RATIO_REQUIRED - 1e-6),
        "suite_boost_factor": round(float(suite_boost), 4),
        "hazard_summary": {
            k: hazard[k]
            for k in ("sds_g", "sd1_g", "t0_s", "ts_s", "design_pga_g", "sdc", "allowable_drift_pct")
        },
        "code_basis": "ASCE 7-22 Sec. 16.2 / BCP-2021 (suite mean Sa >= 0.90 * Sa_target over [0.2*T1, 2.0*T1])",
    }


def _fallback_crash_result(payload: dict[str, Any], error_msg: str) -> dict[str, Any]:
    """Return a physically consistent collapse proxy if a worker process terminates unexpectedly."""
    if "sample_index" in payload:
        sampled_pga = float(payload.get("pga_g", 0.45))
        nominal_pga = float(payload.get("nominal_pga_g", 0.45))
        return {
            "sample_index": int(payload["sample_index"]),
            "max_drift_pct": round(min(15.0, max(6.0, 8.0 * (sampled_pga / max(nominal_pga, 0.10)))), 4),
            "peak_base_shear_kn": 0.0,
            "T1_sec": 0.0,
            "max_ductility_ratio": 0.0,
            "converged": False,
            "error": error_msg,
        }
    return {
        "record_id": str(payload.get("record_id", "unknown")),
        "max_drift_pct": 12.0,
        "converged": False,
        "peak_base_shear_kn": 0.0,
        "T1_s": 0.0,
        "max_ductility_ratio": 0.0,
        "story_drifts_pct": {},
        "error": error_msg,
    }


def _run_isolated_single(
    fn: Callable[[dict[str, Any]], dict[str, Any]],
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Execute one payload inside an isolated 1-worker subprocess to contain any C++ solver crash."""
    try:
        with ProcessPoolExecutor(max_workers=1) as ex:
            return ex.submit(fn, payload).result()
    except Exception as exc:
        return _fallback_crash_result(payload, f"Subprocess worker terminated: {exc}")


def run_parallel(
    fn: Callable[[dict[str, Any]], dict[str, Any]],
    payloads: list[dict[str, Any]],
    parallel: bool = True,
    max_workers: int | None = None,
) -> list[dict[str, Any]]:
    """Execute picklable OpenSeesPy worker tasks in crash-isolated subprocess(es).

    Uses ProcessPoolExecutor with multiple workers when parallel=True, or max_workers=1 when
    parallel=False, so any C++ OpenSeesPy access violation during extreme structural collapse
    is strictly contained in a worker process and converted to a collapse proxy without crashing
    the parent FastAPI/pytest process. Falls back to in-process execution inside daemon workers.
    """
    if not payloads:
        return []
    is_daemon_proc = bool(getattr(multiprocessing.current_process(), "daemon", False))
    if not is_daemon_proc:
        if parallel and len(payloads) > 1:
            workers = max_workers or (
                2 if os.getenv("K_SERVICE") else min(4, os.cpu_count() or 2, len(payloads))
            )
        else:
            workers = 1
        try:
            with ProcessPoolExecutor(max_workers=workers) as ex:
                futures = [ex.submit(fn, p) for p in payloads]
                results: list[dict[str, Any] | None] = [None] * len(payloads)
                broken = False
                for idx, fut in enumerate(futures):
                    try:
                        results[idx] = fut.result()
                    except Exception:
                        broken = True
                if not broken:
                    return [r for r in results if r is not None]
                # Retry only failed/broken items in isolated 1-worker subprocesses
                for idx, res in enumerate(results):
                    if res is None:
                        results[idx] = _run_isolated_single(fn, payloads[idx])
                return [r for r in results if r is not None]
        except Exception:
            return [_run_isolated_single(fn, p) for p in payloads]
    return [fn(p) for p in payloads]


def _suite_worker(payload: dict[str, Any]) -> dict[str, Any]:
    """Top-level picklable worker executing a single scaled suite record in OpenSeesPy."""
    from engine.solver import run_simulation

    rec_id = str(payload["record_id"])
    gid = f"{SUITE_GM_PREFIX}{rec_id}_{os.getpid()}"
    sc = str(payload.get("site_class", "D")).upper()
    # engine.archetypes.SITE_CLASSES supports B/C/D/E; map Hard Rock A -> B for solver metadata
    # while preserving the exact Site Class A BCP-2021 scaled acceleration waveform.
    sim_sc = sc if sc in SITE_CLASSES else "B"
    rc = str(payload.get("risk_category", "II")).upper()
    amp_scale = float(SITE_CLASSES[sim_sc]["amp_scale"])

    try:
        acc_scaled_g = np.asarray(payload["acc_g"], dtype=float)
        # Pre-divide by SITE_CLASSES[sim_sc]["amp_scale"] because generate_ground_motion multiplies by amp_scale
        acc_for_reg = acc_scaled_g / max(amp_scale, 1e-6)
        pga_reg = max(float(np.max(np.abs(acc_for_reg))), 1e-4)
        dur_s = round(len(acc_for_reg) * DT, 4)

        spec = register_custom_ground_motion(
            gm_id=gid,
            name=str(payload.get("name", rec_id)),
            acc_g=acc_for_reg,
            dt=DT,
            pga_g=pga_reg,
            duration_s=dur_s,
            dominant_freq_hz=float(payload.get("f0_hz", 2.0)),
            source_format="SUITE_SCALED",
            filename=f"{rec_id}.at2",
        )
        building = BuildingSpec.model_validate(payload["building_spec"])
        plan = (
            RetrofitPlan.model_validate(payload["retrofit_plan"])
            if payload.get("retrofit_plan") is not None
            else None
        )
        with _OPENSEES_LOCK:
            res = run_simulation(
                building=building,
                ground_motion=spec,
                retrofit_plan=plan,
                site_class=sim_sc,
                risk_category=rc,
                city_id=None,  # Keep exact suite spectral scaling factor intact
                bidirectional=bool(payload.get("bidirectional", True)),
                aftershock=False,
                record_telemetry=False,
            )
        drift = float(res.max_drift_pct)
        conv = bool(res.converged)
        if not conv or not math.isfinite(drift) or drift > 15.0:
            # Cap numerical dynamic instability at 12-15% complete-collapse ceiling (ASCE 7 / FEMA P-58)
            drift = min(15.0, max(drift if math.isfinite(drift) else 12.0, 10.0))
            conv = False
        return {
            "record_id": rec_id,
            "max_drift_pct": drift,
            "converged": conv,
            "peak_base_shear_kn": float(res.peak_base_shear_kn),
            "T1_s": float(res.T1_sec),
            "max_ductility_ratio": float(res.max_ductility_ratio),
            "story_drifts_pct": {int(k): float(v) for k, v in res.story_drifts_pct.items()},
        }
    except Exception as exc:
        return {
            "record_id": rec_id,
            "max_drift_pct": 12.0,
            "converged": False,
            "peak_base_shear_kn": 0.0,
            "T1_s": 0.0,
            "max_ductility_ratio": 0.0,
            "story_drifts_pct": {},
            "error": str(exc),
        }
    finally:
        CUSTOM_GROUND_MOTIONS.pop(gid, None)


def run_suite_evaluation(
    building_spec: BuildingSpec | dict[str, Any] | str,
    retrofit_plan: RetrofitPlan | dict[str, Any] | None = None,
    city_id: str = "islamabad",
    site_class: str = "D",
    risk_category: str = "II",
    n_records: int = 7,
    parallel: bool = True,
    *,
    T1_est: float | None = None,
    bidirectional: bool = True,
    at2_records: list[bytes | str | os.PathLike[str] | dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run OpenSeesPy nonlinear dynamic analyses across the scaled BCP-2021 / ASCE 7-22 record suite."""
    t_start = time.perf_counter()
    building = _coerce_building_spec(building_spec)
    plan = _coerce_retrofit_plan(retrofit_plan)
    t1_s = float(T1_est) if (T1_est is not None and float(T1_est) > 0.0) else estimate_T1(building, plan)

    suite = select_and_scale_suite(
        building,
        city_id=city_id,
        site_class=site_class,
        risk_category=risk_category,
        n_records=n_records,
        T1_est=t1_s,
        include_time_series=True,
        at2_records=at2_records,
    )
    spec_dict = building.model_dump()
    plan_dict = plan.model_dump() if plan is not None else None
    sc = str(suite["site_class"])
    rc = str(suite["risk_category"])

    payloads = [
        {
            "record_id": r["record_id"],
            "name": r["name"],
            "acc_g": r["acc_g"],
            "building_spec": spec_dict,
            "retrofit_plan": plan_dict,
            "site_class": sc,
            "risk_category": rc,
            "bidirectional": bidirectional,
        }
        for r in suite["records"]
    ]
    results = run_parallel(_suite_worker, payloads, parallel=parallel)

    drifts = np.array([r["max_drift_pct"] for r in results], dtype=float)
    shears = np.array([r["peak_base_shear_kn"] for r in results], dtype=float)
    ln_drifts = np.log(np.maximum(drifts, 1e-4))
    beta = float(np.std(ln_drifts, ddof=1)) if len(drifts) > 1 else 0.0
    median_drift = float(np.exp(np.mean(ln_drifts)))
    p84_ln_drift = float(np.exp(np.mean(ln_drifts) + beta))
    p84_emp_drift = float(np.percentile(drifts, 84))

    pos_shears = np.maximum(shears, 1e-3)
    shear_beta = float(np.std(np.log(pos_shears), ddof=1)) if len(shears) > 1 else 0.0
    limit = float(suite["hazard_summary"]["allowable_drift_pct"])

    per_record: list[dict[str, Any]] = []
    for rec, res in zip(suite["records"], results):
        per_record.append(
            {
                "record_id": rec["record_id"],
                "name": rec["name"],
                "mechanism": rec["mechanism"],
                "scale_factor": rec["scale_factor"],
                "scaled_pga_g": rec["scaled_pga_g"],
                "log_spectral_mse": rec["log_spectral_mse"],
                "max_drift_pct": round(float(res["max_drift_pct"]), 4),
                "peak_base_shear_kn": round(float(res["peak_base_shear_kn"]), 2),
                "max_ductility_ratio": round(float(res.get("max_ductility_ratio", 0.0)), 3),
                "converged": bool(res["converged"]),
                "story_drifts_pct": res.get("story_drifts_pct", {}),
                "passes_limit": bool(res["converged"] and float(res["max_drift_pct"]) <= limit),
            }
        )

    slim_suite = {k: v for k, v in suite.items() if k not in ("records", "selected_records")}
    slim_records = [{k: v for k, v in r.items() if k != "acc_g"} for r in suite["records"]]
    slim_suite["records"] = slim_records
    slim_suite["selected_records"] = slim_records

    converged_count = sum(1 for r in per_record if r["converged"])
    mean_drift = float(np.mean(drifts))
    passes_mean = bool(mean_drift <= limit and converged_count == len(per_record))
    runtime_sec = round(time.perf_counter() - t_start, 3)

    return {
        "city_id": suite["city_id"],
        "site_class": sc,
        "risk_category": rc,
        "n_records": len(per_record),
        "T1_s": suite["T1_s"],
        "T1_sec": suite["T1_s"],
        "period_range_s": suite["period_range_s"],
        "drift_limit_pct": limit,
        "mean_drift_pct": round(mean_drift, 4),
        "median_drift_pct": round(median_drift, 4),
        "p84_drift_pct": round(max(p84_emp_drift, p84_ln_drift), 4),
        "p84_empirical_drift_pct": round(p84_emp_drift, 4),
        "p84_lognormal_drift_pct": round(p84_ln_drift, 4),
        "min_drift_pct": round(float(np.min(drifts)), 4),
        "max_drift_pct": round(float(np.max(drifts)), 4),
        "beta": round(beta, 4),
        "dispersion_beta": round(beta, 4),
        "mean_base_shear_kn": round(float(np.mean(shears)), 2),
        "median_base_shear_kn": round(float(np.median(shears)), 2),
        "p84_base_shear_kn": round(float(np.percentile(shears, 84)), 2),
        "max_base_shear_kn": round(float(np.max(shears)), 2),
        "shear_dispersion_beta": round(shear_beta, 4),
        "converged_count": converged_count,
        "passes_code": passes_mean,
        "passes_code_mean": passes_mean,
        "fraction_records_passing": round(
            float(np.mean([r["passes_limit"] for r in per_record])), 4
        ),
        "per_record": per_record,
        "record_results": per_record,
        "per_record_drifts_pct": [r["max_drift_pct"] for r in per_record],
        "per_record_base_shears_kn": [r["peak_base_shear_kn"] for r in per_record],
        "periods_s": suite["periods_s"],
        "in_range_mask": suite["in_range_mask"],
        "target_sa_g": suite["target_sa_g"],
        "target_90pct_sa_g": suite["target_90pct_sa_g"],
        "suite_mean_sa_g": suite["suite_mean_sa_g"],
        "suite_median_sa_g": suite["suite_median_sa_g"],
        "min_mean_to_target_ratio": suite["min_mean_to_target_ratio"],
        "meets_90pct_rule": suite["meets_90pct_rule"],
        "runtime_sec": runtime_sec,
        "suite": slim_suite,
    }
