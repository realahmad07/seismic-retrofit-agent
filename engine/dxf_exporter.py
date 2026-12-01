"""AutoCAD R2010 (AC1024) DXF shop drawing exporter for SeismicGuard retrofit plans."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import ezdxf
from ezdxf import units

from engine.schemas import BuildingSpec, RetrofitPlan, SimulationResult

LAYER_SPECS: list[tuple[str, int]] = [
    ("S-GRID", 8),
    ("S-CONCRETE", 7),
    ("S-RETROFIT-STEEL", 5),
    ("S-RETROFIT-DAMPER", 30),
    ("S-RETROFIT-JACKET", 3),
    ("S-RETROFIT-ISOLATOR", 6),
    ("S-DIM", 2),
    ("S-TITLEBLOCK", 7),
]


def _ensure_layers(doc: ezdxf.document.Drawing) -> list[str]:
    """Create all required structural DXF layers with standard ACI colors."""
    created: list[str] = []
    for name, color in LAYER_SPECS:
        if name not in doc.layers:
            doc.layers.add(name, color=color)
        else:
            doc.layers.get(name).color = color
        created.append(name)
    return created


def _add_rect(
    msp: Any,
    x0: float,
    y0: float,
    w: float,
    h: float,
    layer: str,
) -> None:
    """Add a closed 2D rectangle lwpolyline."""
    pts = [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)]
    msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})


def _add_text(
    msp: Any,
    text: str,
    x: float,
    y: float,
    height: float,
    layer: str,
) -> None:
    """Add single-line TEXT entity at (x, y)."""
    msp.add_text(
        text,
        height=height,
        dxfattribs={"layer": layer, "insert": (x, y)},
    )


def _draw_elevation(
    msp: Any,
    building_spec: BuildingSpec,
    retrofit_plan: RetrofitPlan,
    x_coords_mm: list[float],
    z_coords_mm: list[float],
) -> None:
    """Draw View 1: Front Structural Elevation (X-Z Frame, Grid Line 0) in mm."""
    total_x = x_coords_mm[-1]
    total_z = z_coords_mm[-1]
    col_w = building_spec.col_size_m * 1000.0
    beam_h = building_spec.beam_h_m * 1000.0

    # Grid lines along X (vertical) and Z (horizontal)
    grid_ext = 900.0
    bubble_r = 280.0
    for idx, gx in enumerate(x_coords_mm):
        msp.add_line(
            (gx, -grid_ext),
            (gx, total_z + grid_ext),
            dxfattribs={"layer": "S-GRID"},
        )
        msp.add_circle(
            (gx, total_z + grid_ext + bubble_r),
            radius=bubble_r,
            dxfattribs={"layer": "S-GRID"},
        )
        label = chr(ord("A") + (idx % 26))
        _add_text(msp, label, gx - 90.0, total_z + grid_ext + bubble_r - 100.0, 200.0, "S-GRID")

    for s_idx, gz in enumerate(z_coords_mm):
        msp.add_line(
            (-grid_ext, gz),
            (total_x + grid_ext, gz),
            dxfattribs={"layer": "S-GRID"},
        )
        lvl_label = "GL" if s_idx == 0 else f"L{s_idx}"
        _add_text(msp, lvl_label, -grid_ext - 550.0, gz - 90.0, 180.0, "S-GRID")

    # Columns & Beams on S-CONCRETE
    for s_idx in range(len(building_spec.story_heights)):
        z0 = z_coords_mm[s_idx]
        z1 = z_coords_mm[s_idx + 1]
        for gx in x_coords_mm:
            _add_rect(msp, gx - col_w / 2.0, z0, col_w, z1 - z0, "S-CONCRETE")
        for b_idx in range(len(building_spec.x_bays)):
            bx0 = x_coords_mm[b_idx] + col_w / 2.0
            bw = (x_coords_mm[b_idx + 1] - x_coords_mm[b_idx]) - col_w
            if bw > 0:
                _add_rect(msp, bx0, z1 - beam_h, bw, beam_h, "S-CONCRETE")

    # Base isolation pads under ground-floor columns
    if retrofit_plan.base_isolation is not None:
        iso_h = 260.0
        iso_w = col_w * 1.4
        for gx in x_coords_mm:
            _add_rect(msp, gx - iso_w / 2.0, -iso_h, iso_w, iso_h, "S-RETROFIT-ISOLATOR")
            msp.add_line(
                (gx - iso_w / 2.0, -iso_h / 2.0),
                (gx + iso_w / 2.0, -iso_h / 2.0),
                dxfattribs={"layer": "S-RETROFIT-ISOLATOR"},
            )

    # Column jackets (applied to all columns on the target story)
    for jacket in retrofit_plan.jackets:
        if jacket.story < 1 or jacket.story > len(building_spec.story_heights):
            continue
        z0 = z_coords_mm[jacket.story - 1]
        z1 = z_coords_mm[jacket.story]
        pad = max(80.0, jacket.added_thickness_m * 1000.0)
        for gx in x_coords_mm:
            _add_rect(
                msp,
                gx - col_w / 2.0 - pad,
                z0,
                col_w + 2.0 * pad,
                z1 - z0,
                "S-RETROFIT-JACKET",
            )

    # Steel braces (X-axis)
    for brace in retrofit_plan.braces:
        if brace.axis != "X":
            continue
        if brace.story < 1 or brace.story > len(building_spec.story_heights):
            continue
        if brace.bay_index >= len(building_spec.x_bays):
            continue
        x0 = x_coords_mm[brace.bay_index]
        x1 = x_coords_mm[brace.bay_index + 1]
        z0 = z_coords_mm[brace.story - 1]
        z1 = z_coords_mm[brace.story]
        if brace.pattern == "X_BRACE":
            msp.add_line((x0, z0), (x1, z1), dxfattribs={"layer": "S-RETROFIT-STEEL"})
            msp.add_line((x0, z1), (x1, z0), dxfattribs={"layer": "S-RETROFIT-STEEL"})
        elif brace.pattern == "CHEVRON":
            xm = (x0 + x1) / 2.0
            msp.add_line((x0, z0), (xm, z1), dxfattribs={"layer": "S-RETROFIT-STEEL"})
            msp.add_line((x1, z0), (xm, z1), dxfattribs={"layer": "S-RETROFIT-STEEL"})
        else:
            msp.add_line((x0, z0), (x1, z1), dxfattribs={"layer": "S-RETROFIT-STEEL"})

    # Viscous dampers (X-axis)
    for damper in retrofit_plan.dampers:
        if damper.axis != "X":
            continue
        if damper.story < 1 or damper.story > len(building_spec.story_heights):
            continue
        if damper.bay_index >= len(building_spec.x_bays):
            continue
        x0 = x_coords_mm[damper.bay_index]
        x1 = x_coords_mm[damper.bay_index + 1]
        z0 = z_coords_mm[damper.story - 1]
        z1 = z_coords_mm[damper.story]
        xm = (x0 + x1) / 2.0
        zm = (z0 + z1) / 2.0
        msp.add_line((x0, z0), (x1, z1), dxfattribs={"layer": "S-RETROFIT-DAMPER"})
        _add_rect(msp, xm - 220.0, zm - 110.0, 440.0, 220.0, "S-RETROFIT-DAMPER")

    # Elevation dimensions & view title
    dim_y = -grid_ext - 500.0
    msp.add_line((0.0, dim_y), (total_x, dim_y), dxfattribs={"layer": "S-DIM"})
    _add_text(
        msp,
        f"OVERALL WIDTH = {total_x:.0f} mm",
        total_x * 0.35,
        dim_y - 300.0,
        200.0,
        "S-DIM",
    )
    _add_text(
        msp,
        "VIEW 1: FRONT STRUCTURAL ELEVATION (X-Z FRAME, GRID LINE 0)",
        0.0,
        total_z + grid_ext + bubble_r * 2.0 + 350.0,
        240.0,
        "S-DIM",
    )


def _draw_connection_detail(
    msp: Any,
    origin_x: float,
    origin_y: float,
    building_spec: BuildingSpec,
    retrofit_plan: RetrofitPlan,
) -> None:
    """Draw View 2: Typical Retrofit Connection / Section Detail at 5x scale."""
    scale = 5.0
    col_w = building_spec.col_size_m * 1000.0 * scale
    beam_h = building_spec.beam_h_m * 1000.0 * scale

    # Beam-column joint concrete outline
    _add_rect(msp, origin_x, origin_y, col_w, col_w * 2.2, "S-CONCRETE")
    _add_rect(msp, origin_x + col_w, origin_y + col_w * 0.7, col_w * 1.8, beam_h, "S-CONCRETE")

    # Gusset plate + bolts
    gusset_x = origin_x + col_w
    gusset_y = origin_y + col_w * 0.7 + beam_h
    _add_rect(msp, gusset_x, gusset_y, 700.0, 700.0, "S-RETROFIT-STEEL")
    for bx in (gusset_x + 200.0, gusset_x + 480.0):
        for by in (gusset_y + 200.0, gusset_y + 480.0):
            msp.add_circle((bx, by), radius=45.0, dxfattribs={"layer": "S-RETROFIT-STEEL"})

    # Diagonal member line
    msp.add_line(
        (gusset_x + 350.0, gusset_y + 350.0),
        (gusset_x + 1800.0, gusset_y + 1800.0),
        dxfattribs={"layer": "S-RETROFIT-STEEL"},
    )

    if retrofit_plan.dampers:
        _add_rect(msp, gusset_x + 850.0, gusset_y + 850.0, 500.0, 260.0, "S-RETROFIT-DAMPER")

    _add_text(
        msp,
        "VIEW 2: TYPICAL RETROFIT CONNECTION DETAIL (SCALE 5:1)",
        origin_x,
        origin_y + col_w * 2.2 + 600.0,
        240.0,
        "S-DIM",
    )
    _add_text(
        msp,
        "12mm GUSSET PLATE + 4xM20 A325 BOLTS",
        gusset_x,
        gusset_y - 320.0,
        160.0,
        "S-DIM",
    )


def _draw_titleblock_and_boq(
    msp: Any,
    origin_x: float,
    origin_y: float,
    building_spec: BuildingSpec,
    retrofit_plan: RetrofitPlan,
    sim_result: SimulationResult,
) -> None:
    """Draw View 3: Stamped BCP-2021 Title Block & BOQ Schedule."""
    width = 14000.0
    height = 5400.0
    _add_rect(msp, origin_x, origin_y, width, height, "S-TITLEBLOCK")
    msp.add_line(
        (origin_x + 7000.0, origin_y + 1200.0),
        (origin_x + 7000.0, origin_y + height),
        dxfattribs={"layer": "S-TITLEBLOCK"},
    )
    msp.add_line(
        (origin_x, origin_y + 1200.0),
        (origin_x + width, origin_y + 1200.0),
        dxfattribs={"layer": "S-TITLEBLOCK"},
    )

    status = "PASS" if sim_result.passes_code else "FAIL"
    left_lines = [
        "SEISMICGUARD STRUCTURAL SHOP DRAWING",
        f"PROJECT: {building_spec.name}",
        f"CODE: BCP-2021 / ASCE 41  |  STATUS: {status}",
        f"T1: {sim_result.T1_sec:.3f} s  |  MAX DRIFT: {sim_result.max_drift_pct:.2f}%",
        f"BASE SHEAR: {sim_result.peak_base_shear_kn:.1f} kN",
    ]
    for idx, line in enumerate(left_lines):
        _add_text(
            msp,
            line,
            origin_x + 300.0,
            origin_y + height - 650.0 - idx * 650.0,
            220.0,
            "S-TITLEBLOCK",
        )

    right_lines = [
        "BILL OF QUANTITIES (BOQ) SCHEDULE",
        f"STEEL BRACING MASS: {sim_result.retrofit_steel_mass_kg:.1f} kg ({len(retrofit_plan.braces)} braces)",
        f"VISCOUS DAMPERS: {sim_result.damper_count} units",
        f"RC JACKET CONCRETE: {sim_result.jacket_concrete_m3:.2f} m3 ({len(retrofit_plan.jackets)} jackets)",
        f"BASE ISOLATORS: {sim_result.isolator_count} units  |  COST: ${sim_result.estimated_retrofit_cost_usd:,.0f}",
    ]
    for idx, line in enumerate(right_lines):
        _add_text(
            msp,
            line,
            origin_x + 7300.0,
            origin_y + height - 650.0 - idx * 650.0,
            200.0,
            "S-TITLEBLOCK",
        )

    ca = sim_result.code_audit or {}
    scwb = ca.get("scwb_ratio", "N/A")
    axial = ca.get("max_axial_ratio", "N/A")
    shear = ca.get("max_shear_dcr", "N/A")
    uplift = ca.get("peak_footing_uplift_kn", 0.0)
    kl_r = ca.get("max_kl_r", "N/A")
    audit_hash = ca.get("audit_hash", "N/A")
    audit_line = (
        f"ACI 318: SCWB={scwb} | Axial={axial} | ShearDCR={shear} | "
        f"Uplift={float(uplift):.1f}kN | AISC KL/r={kl_r} | HASH={audit_hash}"
    )
    _add_text(
        msp,
        audit_line,
        origin_x + 300.0,
        origin_y + 720.0,
        160.0,
        "S-TITLEBLOCK",
    )
    _add_text(
        msp,
        "PRELIMINARY DESIGN - REQUIRES LICENSED PEC/PE REVIEW",
        origin_x + 300.0,
        origin_y + 260.0,
        180.0,
        "S-TITLEBLOCK",
    )


def export_retrofit_dxf(
    building_spec: BuildingSpec,
    retrofit_plan: RetrofitPlan,
    sim_result: SimulationResult,
    output_path: str,
) -> dict[str, Any]:
    """Export an AutoCAD R2010 (AC1024) DXF shop drawing in mm units and audit it."""
    doc = ezdxf.new("R2010", setup=True)
    doc.units = units.MM
    doc.header["$INSUNITS"] = 4
    layers = _ensure_layers(doc)
    msp = doc.modelspace()

    x_coords_mm: list[float] = [0.0]
    for bay in building_spec.x_bays:
        x_coords_mm.append(x_coords_mm[-1] + bay * 1000.0)

    z_coords_mm: list[float] = [0.0]
    for h in building_spec.story_heights:
        z_coords_mm.append(z_coords_mm[-1] + h * 1000.0)

    _draw_elevation(msp, building_spec, retrofit_plan, x_coords_mm, z_coords_mm)
    detail_x = x_coords_mm[-1] + 4500.0
    _draw_connection_detail(msp, detail_x, 0.0, building_spec, retrofit_plan)
    _draw_titleblock_and_boq(
        msp,
        0.0,
        -6800.0,
        building_spec,
        retrofit_plan,
        sim_result,
    )

    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(str(out_file))

    reopened = ezdxf.readfile(str(out_file))
    auditor = reopened.audit()
    assert len(auditor.errors) == 0, f"DXF audit failed: {auditor.errors}"

    return {
        "output_path": str(out_file),
        "dxf_version": reopened.dxfversion,
        "layers": layers,
        "entity_count": len(reopened.modelspace()),
        "audit_errors": 0,
        "file_size_bytes": out_file.stat().st_size,
    }
