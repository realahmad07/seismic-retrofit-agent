"""Pre-built Pakistani building archetypes and deterministic synthetic ground motions."""

from __future__ import annotations

from typing import Literal

import numpy as np

from engine.schemas import BuildingSpec, GroundMotionSpec

SiteClass = Literal["B", "C", "D", "E"]

SITE_CLASSES: dict[str, dict[str, float | str]] = {
    "B": {
        "Fa": 1.00,
        "Fv": 1.00,
        "freq_shift": 1.25,
        "amp_scale": 0.78,
        "label": "Class B · Rock",
    },
    "C": {
        "Fa": 1.15,
        "Fv": 1.35,
        "freq_shift": 1.05,
        "amp_scale": 0.90,
        "label": "Class C · Dense Soil",
    },
    "D": {
        "Fa": 1.25,
        "Fv": 1.65,
        "freq_shift": 0.92,
        "amp_scale": 1.00,
        "label": "Class D · Stiff Soil",
    },
    "E": {
        "Fa": 1.45,
        "Fv": 2.15,
        "freq_shift": 0.72,
        "amp_scale": 1.28,
        "label": "Class E · Soft Alluvial Clay",
    },
}

lahore_soft_story_3f = BuildingSpec(
    id="lahore_soft_story_3f",
    name="Lahore Soft-Story Commercial Plaza (3F)",
    description=(
        "3-story, 2x1 bay reinforced concrete commercial plaza with an open ground-floor "
        "parking/shopfront (4.0m ground height, soft_story_factor=0.55) vulnerable to "
        "first-story collapse mechanisms under Zone 4 shaking."
    ),
    x_bays=[5.0, 5.0],
    y_bays=[5.0],
    story_heights=[4.0, 3.2, 3.2],
    col_size_m=0.42,
    beam_w_m=0.30,
    beam_h_m=0.50,
    soft_story_factor=0.55,
    floor_mass_per_node_t=13.0,
    concrete_fc_kpa=21000.0,
    rebar_fy_kpa=415000.0,
)

islamabad_midrise_4f = BuildingSpec(
    id="islamabad_midrise_4f",
    name="Islamabad Mid-Rise Apartment Block (4F)",
    description=(
        "4-story, 2x2 bay reinforced concrete residential apartment block (4.5m bays, "
        "3.2m uniform stories, moderate ground-level openness soft_story_factor=0.75)."
    ),
    x_bays=[4.5, 4.5],
    y_bays=[4.5, 4.5],
    story_heights=[3.2, 3.2, 3.2, 3.2],
    col_size_m=0.42,
    beam_w_m=0.30,
    beam_h_m=0.48,
    soft_story_factor=0.75,
    floor_mass_per_node_t=13.5,
    concrete_fc_kpa=24000.0,
    rebar_fy_kpa=415000.0,
)

kashmir_masonry_2f = BuildingSpec(
    id="kashmir_masonry_2f",
    name="Kashmir Confined RC / Masonry Frame (2F)",
    description=(
        "2-story, 2x1 bay low-strength confined RC/masonry building with low-grade "
        "concrete (16 MPa) and slim 0.28m columns situated in Seismic Zone 4."
    ),
    x_bays=[4.0, 4.0],
    y_bays=[4.0],
    story_heights=[3.0, 3.0],
    col_size_m=0.28,
    beam_w_m=0.25,
    beam_h_m=0.38,
    soft_story_factor=1.0,
    floor_mass_per_node_t=12.0,
    concrete_fc_kpa=16000.0,
    rebar_fy_kpa=300000.0,
)

ARCHETYPES: dict[str, BuildingSpec] = {
    "lahore_soft_story_3f": lahore_soft_story_3f,
    "islamabad_midrise_4f": islamabad_midrise_4f,
    "kashmir_masonry_2f": kashmir_masonry_2f,
}

muzaffarabad_2005_z4 = GroundMotionSpec(
    id="muzaffarabad_2005_z4",
    name="Muzaffarabad 2005-like Zone 4 Record",
    pga_g=0.45,
    dt=0.02,
    duration_s=8.0,
    dominant_freq_hz=2.0,
    seed=2005,
)

islamabad_margalla_z3 = GroundMotionSpec(
    id="islamabad_margalla_z3",
    name="Islamabad Margalla Zone 3 Record",
    pga_g=0.32,
    dt=0.02,
    duration_s=8.0,
    dominant_freq_hz=1.6,
    seed=2015,
)

quetta_chaman_z4 = GroundMotionSpec(
    id="quetta_chaman_z4",
    name="Quetta Chaman Fault Zone 4 Record",
    pga_g=0.50,
    dt=0.02,
    duration_s=8.0,
    dominant_freq_hz=2.4,
    seed=1935,
)

GROUND_MOTIONS: dict[str, GroundMotionSpec] = {
    "muzaffarabad_2005_z4": muzaffarabad_2005_z4,
    "islamabad_margalla_z3": islamabad_margalla_z3,
    "quetta_chaman_z4": quetta_chaman_z4,
}


def get_archetype(archetype_id: str) -> BuildingSpec:
    """Return a pre-built BuildingSpec archetype by ID."""
    if archetype_id not in ARCHETYPES:
        raise KeyError(
            f"Unknown archetype '{archetype_id}'. Available: {sorted(ARCHETYPES)}"
        )
    return ARCHETYPES[archetype_id]


def get_ground_motion(ground_motion_id: str) -> GroundMotionSpec:
    """Return a pre-built GroundMotionSpec by ID."""
    if ground_motion_id not in GROUND_MOTIONS:
        raise KeyError(
            f"Unknown ground motion '{ground_motion_id}'. Available: {sorted(GROUND_MOTIONS)}"
        )
    return GROUND_MOTIONS[ground_motion_id]


def generate_ground_motion(
    spec: GroundMotionSpec,
    site_class: str = "D",
    seed_offset: int = 0,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate a deterministic non-stationary acceleration time-history (times_s, accel_mps2)."""
    if site_class not in SITE_CLASSES:
        raise ValueError(
            f"Unknown site class '{site_class}'. Available: {sorted(SITE_CLASSES)}"
        )
    site = SITE_CLASSES[site_class]
    rng = np.random.default_rng(spec.seed + seed_offset)
    n_steps = max(2, int(round(spec.duration_s / spec.dt)))
    times = np.arange(n_steps, dtype=float) * spec.dt

    # Non-stationary Saragoni-Hart envelope with smooth zero start/end and realistic strong-motion pulse
    tau = np.clip(times / spec.duration_s, 1e-6, 1.0)
    t_peak_norm = 0.22
    envelope = (tau / t_peak_norm) ** 2.0 * np.exp(-4.2 * (tau / t_peak_norm - 1.0))
    envelope *= np.sin(np.pi * tau) ** 0.5
    envelope /= np.max(envelope)

    # Broadband multi-frequency Kanai-Tajimi-weighted spectrum centered near dominant_freq_hz
    if site_class == "D":
        f0 = spec.dominant_freq_hz
    else:
        f0 = spec.dominant_freq_hz * (
            float(site["freq_shift"]) / float(SITE_CLASSES["D"]["freq_shift"])
        )
    freqs = np.linspace(0.35 * f0, 2.6 * f0, 14)
    freq_ratio = freqs / f0
    weights = 1.0 / np.sqrt((1.0 - freq_ratio**2) ** 2 + (0.75 * freq_ratio) ** 2)
    weights *= 0.85 + 0.30 * rng.random(len(freqs))
    phases = rng.uniform(0.0, 2.0 * np.pi, size=len(freqs))

    signal = np.zeros_like(times)
    for freq, w, phi in zip(freqs, weights, phases):
        jitter_hz = rng.uniform(-0.05, 0.05) * f0
        signal += w * np.sin(2.0 * np.pi * (freq + jitter_hz * tau) * times + phi)

    modulated = envelope * signal
    modulated = modulated - np.mean(modulated) * envelope

    peak = float(np.max(np.abs(modulated)))
    if peak <= 0.0:
        raise ValueError(f"Generated ground motion '{spec.id}' has zero peak amplitude")

    accel_g = modulated * (spec.pga_g / peak)
    if site_class != "D":
        accel_g = accel_g * float(site["amp_scale"])
    accel_mps2 = accel_g * 9.81
    return times, accel_mps2
