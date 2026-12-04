"""Step 9A Verification: Site-class soil amplification, response spectrum, aftershock continuity, fast mode, and API."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app import app
from engine.archetypes import lahore_soft_story_3f, muzaffarabad_2005_z4
from engine.schemas import BraceSpec
from engine.solver import run_simulation


def test_soil_amplification_and_spectrum() -> None:
    print("\n=== [1] Soil Amplification & Response Spectrum ===")
    results = {}
    for sc in ("B", "D", "E"):
        results[sc] = run_simulation(
            lahore_soft_story_3f,
            muzaffarabad_2005_z4,
            braces=None,
            site_class=sc,
        )
        spec = results[sc].response_spectrum
        assert (
            len(spec["periods_s"]) == 35
        ), f"Expected 35 spectrum periods for {sc}, got {len(spec['periods_s'])}"
        assert len(spec["sa_g"]) == 35

    assert (
        results["E"].sa_at_T1_g > results["B"].sa_at_T1_g
    ), f"Expected Sa(T1) E ({results['E'].sa_at_T1_g}) > B ({results['B'].sa_at_T1_g})"
    assert (
        results["E"].max_drift_pct > results["B"].max_drift_pct
    ), f"Expected Drift E ({results['E'].max_drift_pct}) > B ({results['B'].max_drift_pct})"

    header = f"| {'Site Class':<10} | {'T1':>6} | {'Sa(T1) g':>9} | {'Peak Drift %':>12} | {'Runtime s':>9} |"
    sep = f"+{'-' * 12}+{'-' * 8}+{'-' * 11}+{'-' * 14}+{'-' * 11}+"
    print(sep)
    print(header)
    print(sep)
    for sc in ("B", "D", "E"):
        r = results[sc]
        print(
            f"| {sc:<10} | {r.T1_sec:>6.3f} | {r.sa_at_T1_g:>9.3f} | {r.max_drift_pct:>11.2f}% | {r.runtime_sec:>9.3f} |"
        )
    print(sep)


def test_mainshock_aftershock_continuity() -> None:
    print("\n=== [2] Mainshock + Aftershock Continuity ===")
    base = run_simulation(
        lahore_soft_story_3f,
        muzaffarabad_2005_z4,
        braces=None,
        aftershock=True,
    )

    retrofit_braces = [
        # Story 1 symmetric perimeter X-braces (X and Y axes)
        BraceSpec(story=1, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=30.0),
        BraceSpec(story=1, axis="X", bay_index=0, grid_line=1, pattern="X_BRACE", area_cm2=30.0),
        BraceSpec(story=1, axis="Y", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=30.0),
        BraceSpec(story=1, axis="Y", bay_index=0, grid_line=2, pattern="X_BRACE", area_cm2=30.0),
        # Story 2 symmetric perimeter X-braces (X and Y axes)
        BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=25.0),
        BraceSpec(story=2, axis="X", bay_index=0, grid_line=1, pattern="X_BRACE", area_cm2=25.0),
        BraceSpec(story=2, axis="Y", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=25.0),
        BraceSpec(story=2, axis="Y", bay_index=0, grid_line=2, pattern="X_BRACE", area_cm2=25.0),
    ]
    ret = run_simulation(
        lahore_soft_story_3f,
        muzaffarabad_2005_z4,
        braces=retrofit_braces,
        aftershock=True,
    )

    assert base.aftershock_enabled is True
    assert ret.aftershock_enabled is True
    assert (
        base.residual_drift_pct > 0.05
    ), f"Expected baseline residual_drift_pct > 0.05%, got {base.residual_drift_pct:.4f}%"

    phases = {f["phase"] for f in base.telemetry["frames"]}
    assert {"mainshock", "settle", "aftershock"}.issubset(
        phases
    ), f"Missing phases in telemetry frames: {phases}"

    assert (
        ret.residual_drift_pct < base.residual_drift_pct
    ), f"Expected retrofitted residual ({ret.residual_drift_pct:.4f}%) < baseline ({base.residual_drift_pct:.4f}%)"

    assert base.runtime_sec < 10.0, f"Baseline aftershock runtime {base.runtime_sec:.3f}s >= 10.0s"
    assert ret.runtime_sec < 10.0, f"Retrofit aftershock runtime {ret.runtime_sec:.3f}s >= 10.0s"

    print(
        f"Baseline (aftershock=True): mainshock={base.mainshock_max_drift_pct:.2f}%, "
        f"residual={base.residual_drift_pct:.3f}%, aftershock={base.aftershock_max_drift_pct:.2f}%, "
        f"frames={len(base.telemetry['frames'])}, phases={sorted(phases)}, runtime={base.runtime_sec:.3f}s"
    )
    print(
        f"Retrofit (Story 1+2 X-brace): mainshock={ret.mainshock_max_drift_pct:.2f}%, "
        f"residual={ret.residual_drift_pct:.3f}%, aftershock={ret.aftershock_max_drift_pct:.2f}%, "
        f"runtime={ret.runtime_sec:.3f}s"
    )


def test_fast_frameless_mode() -> None:
    print("\n=== [3] Fast Frame-Less Mode Check ===")
    full_times: list[float] = []
    fast_times: list[float] = []
    full = None
    fast = None
    for _ in range(3):
        t0 = time.perf_counter()
        full = run_simulation(
            lahore_soft_story_3f,
            muzaffarabad_2005_z4,
            braces=None,
            record_telemetry=True,
        )
        full_times.append(time.perf_counter() - t0)

        t1 = time.perf_counter()
        fast = run_simulation(
            lahore_soft_story_3f,
            muzaffarabad_2005_z4,
            braces=None,
            record_telemetry=False,
        )
        fast_times.append(time.perf_counter() - t1)

    assert full is not None and fast is not None
    full_wall = min(full_times)
    fast_wall = min(fast_times)

    assert (
        abs(fast.max_drift_pct - full.max_drift_pct) < 1e-9
    ), f"Drift mismatch: fast={fast.max_drift_pct}, full={full.max_drift_pct}"
    assert len(full.telemetry["frames"]) > 0
    assert len(fast.telemetry["frames"]) == 0
    assert (
        fast_wall < full_wall or abs(fast_wall - full_wall) < 0.35
    ), f"Expected fast min wall time ({fast_wall:.3f}s) <= full ({full_wall:.3f}s) within jitter margin"

    print(
        f"Full mode: drift={full.max_drift_pct:.4f}%, frames={len(full.telemetry['frames'])}, min_wall={full_wall:.3f}s"
    )
    print(
        f"Fast mode: drift={fast.max_drift_pct:.4f}%, frames={len(fast.telemetry['frames'])}, min_wall={fast_wall:.3f}s"
    )


def test_api_step9a() -> None:
    print("\n=== [4] API Check (GET /api/catalog & POST /api/simulate/quick) ===")
    client = TestClient(app)

    r_cat = client.get("/api/catalog")
    assert r_cat.status_code == 200, f"GET /api/catalog failed: {r_cat.status_code}"
    cat = r_cat.json()
    assert "site_classes" in cat, "Missing site_classes in /api/catalog"
    assert set(cat["site_classes"].keys()) == {"B", "C", "D", "E"}

    r_quick = client.post(
        "/api/simulate/quick",
        json={
            "source_type": "archetype",
            "source_id_or_path": "lahore_soft_story_3f",
            "ground_motion_id": "muzaffarabad_2005_z4",
            "site_class": "E",
            "aftershock": True,
        },
    )
    assert (
        r_quick.status_code == 200
    ), f"POST /api/simulate/quick failed: {r_quick.status_code} {r_quick.text}"
    qdata = r_quick.json()
    base_summary = qdata["runs"][0]["summary"]
    ret_summary = qdata["runs"][1]["summary"]
    assert base_summary["site_class"] == "E"
    assert base_summary["aftershock_enabled"] is True
    assert ret_summary["site_class"] == "E"
    assert ret_summary["aftershock_enabled"] is True
    assert len(base_summary["response_spectrum"]["periods_s"]) == 35
    assert base_summary["sa_at_T1_g"] > 0.0

    print(
        f"GET /api/catalog site_classes={list(cat['site_classes'].keys())} | "
        f"POST /api/simulate/quick (site_class=E, aftershock=True): "
        f"base_drift={base_summary['max_drift_pct']:.2f}% (res={base_summary['residual_drift_pct']:.3f}%), "
        f"ret_drift={ret_summary['max_drift_pct']:.2f}% (res={ret_summary['residual_drift_pct']:.3f}%)"
    )


def main() -> None:
    test_soil_amplification_and_spectrum()
    test_mainshock_aftershock_continuity()
    test_fast_frameless_mode()
    test_api_step9a()
    print("\nALL STEP 9A VERIFICATION ASSERTIONS PASSED!")


if __name__ == "__main__":
    main()
