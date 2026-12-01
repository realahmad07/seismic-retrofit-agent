"""Deterministic verification suite for Phase 10C: Municipal District Triage & PKR Currency."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

from fastapi.testclient import TestClient

from agent.store import run_store
from app import app

BASE_DIR = Path(__file__).resolve().parent


def _print_triage_table(summary: dict, buildings: list[dict]) -> None:
    print("\n=== Municipal District Triage Table ===")
    header = (
        f"{'Rank':<4} | {'Building':<36} | {'Occ':>4} | {'Drift (B -> A)':<16} | "
        f"{'Collapse Drop':<15} | {'Cost (USD / PKR)':<24} | {'Lives':>6} | {'Decision':<8}"
    )
    print(header)
    print("-" * len(header))
    for b in buildings:
        rank = b.get("rank", "-")
        name = str(b.get("name", ""))[:36]
        occ = int(b.get("occupants", 0))
        d_before = float(b.get("baseline_drift_pct", 0.0))
        d_after = float(b.get("retrofit_drift_pct", 0.0))
        drift_str = f"{d_before:.2f}% -> {d_after:.2f}%"
        c_before = float(b.get("baseline_collapse_prob_pct", 0.0))
        c_after = float(b.get("retrofit_collapse_prob_pct", 0.0))
        drop_str = f"{c_before:.1f}% -> {c_after:.1f}%"
        cost_usd = float(b.get("retrofit_cost_usd", 0.0))
        cost_pkr = float(b.get("retrofit_cost_pkr", 0.0))
        cost_str = f"${cost_usd:,.0f} / Rs.{cost_pkr:,.0f}"
        lives = float(b.get("lives_protected", 0.0))
        decision = str(b.get("decision", ""))
        print(
            f"{rank:<4} | {name:<36} | {occ:>4} | {drift_str:<16} | "
            f"{drop_str:<15} | {cost_str:<24} | {lives:>6.1f} | {decision:<8}"
        )
    print(
        f"\nSummary: Funded {summary['funded_count']}/{summary['total_buildings']} | "
        f"Allocated ${summary['allocated_usd']:,.2f} / ${summary['budget_usd']:,.2f} "
        f"({summary['budget_utilization_pct']:.1f}%) | "
        f"District Collapse Risk: {summary['district_collapse_risk_before_pct']:.1f}% -> "
        f"{summary['district_collapse_risk_after_pct']:.1f}% | "
        f"Lives Protected: {summary['total_lives_protected']:.1f} | "
        f"Portfolio ROI: {summary['portfolio_roi_multiple']:.2f}x\n"
    )


def test_phase10c_portfolio_triage_reallocate_and_pdf() -> None:
    client = TestClient(app)

    # 1. GET /api/portfolio/presets
    r_presets = client.get("/api/portfolio/presets")
    assert r_presets.status_code == 200, r_presets.text
    d_presets = r_presets.json()
    assert d_presets["usd_to_pkr"] == 276.4
    assert len(d_presets["presets"]) == 4

    # 2. POST /api/portfolio/triage
    r_triage = client.post(
        "/api/portfolio/triage",
        json={
            "budget_usd": 15000.0,
            "ground_motion_id": "muzaffarabad_2005_z4",
            "objective": "lives_and_value",
        },
    )
    assert r_triage.status_code == 200, r_triage.text
    d_triage = r_triage.json()
    portfolio_id = d_triage["portfolio_id"]
    summary = d_triage["summary"]
    buildings = d_triage["buildings"]

    assert len(buildings) == 4
    for b in buildings:
        assert float(b["baseline_drift_pct"]) > 0.0
        assert float(b["retrofit_drift_pct"]) > 0.0
        assert float(b["retrofit_drift_pct"]) < float(b["baseline_drift_pct"])

    assert summary["allocated_usd"] <= 15000.0
    assert summary["funded_count"] >= 1
    assert summary["district_collapse_risk_after_pct"] < summary["district_collapse_risk_before_pct"]
    assert summary["total_lives_protected"] > 0
    assert summary["portfolio_roi_multiple"] > 1.0

    # Verify SQLite persistence
    persisted = run_store.get_portfolio(portfolio_id)
    assert persisted is not None
    assert persisted["portfolio_id"] == portfolio_id

    _print_triage_table(summary, buildings)

    # 3. POST /api/portfolio/{id}/reallocate (tight 4500 vs full 45000, < 0.5s each)
    t0 = time.perf_counter()
    r_tight = client.post(
        f"/api/portfolio/{portfolio_id}/reallocate",
        json={"budget_usd": 4500.0, "objective": "lives_and_value"},
    )
    dt_tight = time.perf_counter() - t0
    assert r_tight.status_code == 200, r_tight.text
    assert dt_tight < 0.5, f"Tight reallocate took {dt_tight:.3f}s (>= 0.5s)"
    s_tight = r_tight.json()["summary"]
    assert s_tight["allocated_usd"] <= 4500.0

    t1 = time.perf_counter()
    r_full = client.post(
        f"/api/portfolio/{portfolio_id}/reallocate",
        json={"budget_usd": 45000.0, "objective": "lives_and_value"},
    )
    dt_full = time.perf_counter() - t1
    assert r_full.status_code == 200, r_full.text
    assert dt_full < 0.5, f"Full reallocate took {dt_full:.3f}s (>= 0.5s)"
    s_full = r_full.json()["summary"]
    assert s_full["allocated_usd"] <= 45000.0
    assert s_full["funded_count"] > s_tight["funded_count"]

    # 4. GET /api/portfolio/{id}/export-pdf?currency=PKR
    r_pdf = client.get(f"/api/portfolio/{portfolio_id}/export-pdf?currency=PKR")
    assert r_pdf.status_code == 200, r_pdf.text
    assert r_pdf.headers.get("content-type", "").startswith("application/pdf")
    assert r_pdf.content.startswith(b"%PDF-")
    assert len(r_pdf.content) > 6000, f"PDF too small: {len(r_pdf.content)} bytes"


def test_phase10c_frontend_surface_and_js_syntax() -> None:
    client = TestClient(app)

    r_html = client.get("/")
    assert r_html.status_code == 200, r_html.text
    html = r_html.text
    assert "District Triage" in html
    assert "PKR" in html

    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200, r_js.text
    js = r_js.text
    assert "District Triage" in js or "District" in js
    assert "PKR" in js
    assert "/api/portfolio/triage" in js
    assert "/reallocate" in js

    r_css = client.get("/static/styles.css")
    assert r_css.status_code == 200, r_css.text
    assert "border-radius: 9999px" not in r_css.text

    node_exe = shutil.which("node")
    if node_exe:
        proc = subprocess.run(
            [node_exe, "--check", str(BASE_DIR / "static" / "app.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed:\n{proc.stderr}"
