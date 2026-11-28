"""Step 1 Smoke Test: Verify OpenSeesPy builds, solves eigenmodes, and runs seismic time-history."""

import math
import openseespy.opensees as ops


def run_smoke_test() -> None:
    ops.wipe()
    ops.model("basic", "-ndm", 2, "-ndf", 3)

    # Geometry (meters): 1 bay (5.0m wide), 2 stories (3.2m each)
    bay_w = 5.0
    h = 3.2
    coords = {
        1: (0.0, 0.0),
        2: (bay_w, 0.0),
        3: (0.0, h),
        4: (bay_w, h),
        5: (0.0, 2 * h),
        6: (bay_w, 2 * h),
    }
    for tag, (x, y) in coords.items():
        ops.node(tag, x, y)

    # Fixed base supports
    ops.fix(1, 1, 1, 1)
    ops.fix(2, 1, 1, 1)

    # Lumped seismic floor mass (tonnes = kN*s^2/m)
    for node_tag in (3, 4, 5, 6):
        ops.mass(node_tag, 15.0, 1e-6, 1e-6)

    # Transformations & concrete section properties (units: kN, m)
    ops.geomTransf("PDelta", 1)
    ops.geomTransf("Linear", 2)

    E = 25e6  # 25 GPa concrete
    A_col, I_col = 0.35 * 0.35, (0.35**4) / 12.0
    A_beam, I_beam = 0.30 * 0.45, (0.30 * (0.45**3)) / 12.0

    # Columns (tags 1..4)
    ops.element("elasticBeamColumn", 1, 1, 3, A_col, E, I_col, 1)
    ops.element("elasticBeamColumn", 2, 2, 4, A_col, E, I_col, 1)
    ops.element("elasticBeamColumn", 3, 3, 5, A_col, E, I_col, 1)
    ops.element("elasticBeamColumn", 4, 4, 6, A_col, E, I_col, 1)

    # Beams (tags 5..6)
    ops.element("elasticBeamColumn", 5, 3, 4, A_beam, E, I_beam, 2)
    ops.element("elasticBeamColumn", 6, 5, 6, A_beam, E, I_beam, 2)

    # 1. Modal check (fundamental period T1)
    lam1 = ops.eigen("-fullGenLapack", 1)[0]
    omega1 = math.sqrt(lam1)
    T1 = 2.0 * math.pi / omega1

    # 2. Synthetic 0.4g damped seismic wave (6 seconds, dt=0.02s)
    dt = 0.02
    n_steps = 300
    g = 9.81
    acc = [
        0.40 * g * math.sin(2.0 * math.pi * 2.2 * (i * dt)) * math.exp(-0.55 * (i * dt))
        for i in range(n_steps)
    ]

    ops.timeSeries("Path", 1, "-dt", dt, "-values", *acc)
    ops.pattern("UniformExcitation", 1, 1, "-accel", 1)

    # 5% Rayleigh stiffness/mass damping on mode 1
    zeta = 0.05
    ops.rayleigh(2.0 * zeta * omega1 * 0.5, 0.0, 0.0, (2.0 * zeta / omega1) * 0.5)

    # Transient solver
    ops.constraints("Plain")
    ops.numberer("RCM")
    ops.system("BandGeneral")
    ops.test("NormDispIncr", 1e-6, 20)
    ops.algorithm("Newton")
    ops.integrator("Newmark", 0.5, 0.25)
    ops.analysis("Transient")

    max_roof_disp = 0.0
    max_story1_drift = 0.0
    max_story2_drift = 0.0

    for _ in range(n_steps):
        ok = ops.analyze(1, dt)
        if ok != 0:
            raise RuntimeError(f"Solver failed to converge (code {ok})")
        u1 = abs(ops.nodeDisp(3, 1))
        u2 = abs(ops.nodeDisp(5, 1))
        max_roof_disp = max(max_roof_disp, u2)
        max_story1_drift = max(max_story1_drift, u1 / h)
        max_story2_drift = max(
            max_story2_drift, abs(ops.nodeDisp(5, 1) - ops.nodeDisp(3, 1)) / h
        )

    print("OpenSeesPy Smoke Test PASSED")
    print(f"  Fundamental Period T1 : {T1:.3f} s")
    print(f"  Peak Roof Disp        : {max_roof_disp * 1000:.1f} mm")
    print(f"  Peak Story 1 Drift    : {max_story1_drift * 100:.2f}%")
    print(f"  Peak Story 2 Drift    : {max_story2_drift * 100:.2f}%")


if __name__ == "__main__":
    run_smoke_test()
