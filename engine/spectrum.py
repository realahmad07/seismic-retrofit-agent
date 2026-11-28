"""Vectorized Newmark-beta elastic response spectrum computation."""

from __future__ import annotations

import numpy as np


def compute_response_spectrum(
    acc_g: np.ndarray,
    dt: float,
    periods_s: list[float] | None = None,
    damping: float = 0.05,
) -> dict:
    """Compute 5%-damped elastic pseudo-acceleration response spectrum (in g) via Newmark-beta."""
    if periods_s is None:
        periods = np.linspace(0.05, 2.50, 35)
    else:
        periods = np.asarray(periods_s, dtype=float)

    acc = np.asarray(acc_g, dtype=float)
    if acc.size < 2 or periods.size == 0 or dt <= 0.0:
        return {
            "periods_s": [round(float(p), 4) for p in periods],
            "sa_g": [0.0 for _ in periods],
            "peak_sa_g": 0.0,
            "predominant_period_s": float(periods[0]) if periods.size > 0 else 0.0,
        }

    # Average-acceleration Newmark-beta constants (beta=0.25, gamma=0.5)
    beta = 0.25
    gamma = 0.5
    a0 = 1.0 / (beta * dt * dt)
    a1 = gamma / (beta * dt)
    a2 = 1.0 / (beta * dt)

    omega = 2.0 * np.pi / np.maximum(periods, 1e-4)
    k = omega * omega
    c = 2.0 * damping * omega
    k_eff = k + a0 + a1 * c

    u = np.zeros_like(periods)
    v = np.zeros_like(periods)
    a = np.full_like(periods, -acc[0])
    max_u = np.zeros_like(periods)

    half_dt = 0.5 * dt
    for i in range(1, acc.size):
        p_eff = -acc[i] + (a0 * u + a2 * v + a) + c * (a1 * u + v)
        u_new = p_eff / k_eff
        a_new = a0 * (u_new - u) - a2 * v - a
        v_new = v + half_dt * (a + a_new)
        u, v, a = u_new, v_new, a_new
        abs_u = np.abs(u)
        max_u = np.maximum(max_u, abs_u)

    sa = k * max_u
    peak_idx = int(np.argmax(sa))
    return {
        "periods_s": [round(float(p), 4) for p in periods],
        "sa_g": [round(float(val), 5) for val in sa],
        "peak_sa_g": round(float(sa[peak_idx]), 5),
        "predominant_period_s": round(float(periods[peak_idx]), 4),
    }


def interpolate_sa(spectrum: dict, period_s: float) -> float:
    """Linearly interpolate spectral acceleration Sa(T) in g from a computed spectrum dict."""
    periods = spectrum.get("periods_s") or []
    sa_g = spectrum.get("sa_g") or []
    if not periods or not sa_g:
        return 0.0
    return float(np.interp(float(period_s), periods, sa_g))
