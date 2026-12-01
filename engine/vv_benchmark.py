"""Verification & Validation (V&V) benchmark suite for OpenSeesPy.

Runs fast (< 0.3s total) elastic verification models against exact analytical
structural mechanics formulas to confirm solver accuracy.
"""

from __future__ import annotations

import math
import time
from typing import Any

import openseespy.opensees as ops


_ERROR_THRESHOLD_PCT = 1.0


def _run_portal_deflection_check() -> dict[str, Any]:
    """Verify elastic portal frame roof deflection against P*L^3/(12*E*I*n_cols)."""
    E = 2.0e11  # Pa
    I = 8.0e-5  # m^4
    A = 1.0e-1  # m^2 (large axial area to isolate flexural deflection)
    L = 3.5     # m (column height)
    P = 50000.0 # N (total lateral load)
    n_cols = 2

    analytical = (P * (L ** 3)) / (12.0 * E * I * n_cols)

    ops.wipe()
    ops.model("basic", "-ndm", 2, "-ndf", 3)

    # Base nodes (fixed)
    ops.node(1, 0.0, 0.0)
    ops.node(2, 6.0, 0.0)
    ops.fix(1, 1, 1, 1)
    ops.fix(2, 1, 1, 1)

    # Roof nodes (rotation restrained to match fixed-fixed column bending)
    ops.node(3, 0.0, L)
    ops.node(4, 6.0, L)
    ops.fix(3, 0, 0, 1)
    ops.fix(4, 0, 0, 1)
    ops.equalDOF(3, 4, 1)

    ops.geomTransf("Linear", 1)
    ops.element("elasticBeamColumn", 1, 1, 3, A, E, I, 1)
    ops.element("elasticBeamColumn", 2, 2, 4, A, E, I, 1)

    ops.timeSeries("Linear", 1)
    ops.pattern("Plain", 1, 1)
    ops.load(3, P, 0.0, 0.0)

    ops.system("BandGeneral")
    ops.numberer("RCM")
    ops.constraints("Transformation")
    ops.integrator("LoadControl", 1.0)
    ops.algorithm("Linear")
    ops.analysis("Static")
    ops.analyze(1)

    opensees_val = float(ops.nodeDisp(3, 1))
    ops.wipe()

    error_pct = abs(opensees_val - analytical) / abs(analytical) * 100.0
    return {
        "name": "Elastic Portal Frame Roof Deflection",
        "analytical": round(analytical, 8),
        "opensees": round(opensees_val, 8),
        "error_pct": round(error_pct, 6),
        "passed": error_pct < _ERROR_THRESHOLD_PCT,
    }


def _run_sdof_period_check() -> dict[str, Any]:
    """Verify elastic SDOF fundamental period T1 against 2*pi*sqrt(m/k)."""
    E = 2.0e11  # Pa
    I = 8.0e-5  # m^4
    A = 1.0e-1  # m^2
    L = 3.5     # m
    m = 25000.0 # kg

    k_exact = 12.0 * E * I / (L ** 3)
    analytical = 2.0 * math.pi * math.sqrt(m / k_exact)

    ops.wipe()
    ops.model("basic", "-ndm", 2, "-ndf", 3)

    ops.node(1, 0.0, 0.0)
    ops.fix(1, 1, 1, 1)

    ops.node(2, 0.0, L)
    # Free in X, restrained in Y and rotZ -> pure lateral SDOF with k = 12EI/L^3
    ops.fix(2, 0, 1, 1)
    ops.mass(2, m, 0.0, 0.0)

    ops.geomTransf("Linear", 1)
    ops.element("elasticBeamColumn", 1, 1, 2, A, E, I, 1)

    eigenvalues = ops.eigen("-fullGenLapack", 1)
    lam1 = float(eigenvalues[0])
    opensees_val = (2.0 * math.pi) / math.sqrt(lam1)
    ops.wipe()

    error_pct = abs(opensees_val - analytical) / abs(analytical) * 100.0
    return {
        "name": "Elastic SDOF Fundamental Period (T1)",
        "analytical": round(analytical, 8),
        "opensees": round(opensees_val, 8),
        "error_pct": round(error_pct, 6),
        "passed": error_pct < _ERROR_THRESHOLD_PCT,
    }


def run_vv_benchmark() -> dict[str, Any]:
    """Run OpenSeesPy V&V benchmarks against exact analytical formulas."""
    t0 = time.perf_counter()
    checks = [
        _run_portal_deflection_check(),
        _run_sdof_period_check(),
    ]
    runtime_ms = (time.perf_counter() - t0) * 1000.0
    max_error_pct = max((c["error_pct"] for c in checks), default=0.0)
    verified = all(c["passed"] for c in checks)
    return {
        "verified": verified,
        "max_error_pct": round(max_error_pct, 6),
        "runtime_ms": round(runtime_ms, 2),
        "checks": checks,
    }
