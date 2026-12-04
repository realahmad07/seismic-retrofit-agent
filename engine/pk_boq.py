"""Pakistani Provincial CSR / MRS (2025–2026) Bill of Quantities & PEC Tender Generator.

Covers five statutory Schedule of Rates jurisdictions in PKR:
- Punjab: Finance Dept / C&W Market Rate System (MRS 2025–2026), PRA Sales Tax on Services
- KP: C&W Composite Schedule of Rates (CSR 2025–2026), KPRA Sales Tax on Services
- Sindh: C&W Schedule of Rates (2025–2026), SRB Sindh Sales Tax on Services
- Balochistan: C&W Composite Schedule of Rates (2025–2026), BRA Balochistan Sales Tax
- Federal: Pakistan Public Works Department (Pak PWD 2025–2026), FBR/ICT Sales Tax

Generates itemized CSI/CSR quantities across all baseline and advanced seismic retrofit
technologies (excavation, shoring, concrete chipping, epoxy dowels, micro-concrete RC
jacketing, Grade-60 rebar, A36/A572 steel braces, BRBs, fluid viscous dampers, LRB base
isolators, CFRP/GFRP wraps, steel plate jackets, RC infill shear walls, ferrocement
mesh+mortar, footing enlargement & micropiles), PEC constructor category (`C6`..`C1`/`CA`),
and PEC/PPRA-compliant Tender Notice & Bid Schedule in Markdown, HTML, and JSON.
"""

from __future__ import annotations

import html
import math
from typing import Any

from engine.schemas import BuildingSpec, RetrofitPlan, SimulationResult


# ---------------------------------------------------------------------------
# Provincial Schedule Metadata, Regional Cost Multipliers & Tax Regimes (2025–2026)
# ---------------------------------------------------------------------------
PROVINCIAL_SCHEDULES: dict[str, dict[str, Any]] = {
    "Punjab": {
        "province_key": "Punjab",
        "schedule_title": "Government of the Punjab — Finance Dept / C&W Market Rate System (MRS Bi-Annual 2025–2026)",
        "code_prefix": "MRS",
        "material_mult": 1.00,
        "labor_mult": 1.00,
        "tax_authority": "PRA (Punjab Revenue Authority)",
        "sales_tax_pct": 16.0,
        "escalation_pct": 5.0,
        "ppra_reference": "Punjab Procurement Rules 2014 — Rule 38(2)(a) Single Stage Two Envelope",
        "procuring_agency_default": "Communication & Works (C&W) Department, Govt. of the Punjab",
    },
    "KP": {
        "province_key": "KP",
        "schedule_title": "Government of Khyber Pakhtunkhwa — C&W Composite Schedule of Rates (CSR 2025–2026)",
        "code_prefix": "KP-CSR",
        "material_mult": 1.04,
        "labor_mult": 0.96,
        "tax_authority": "KPRA (Khyber Pakhtunkhwa Revenue Authority)",
        "sales_tax_pct": 15.0,
        "escalation_pct": 6.0,
        "ppra_reference": "KPPRA Procurement Rules 2014 — Rule 6(2)(b) Single Stage Two Envelope",
        "procuring_agency_default": "Communication & Works (C&W) Department, Govt. of Khyber Pakhtunkhwa",
    },
    "Sindh": {
        "province_key": "Sindh",
        "schedule_title": "Government of Sindh — Works & Services Schedule of Rates (CSR 2025–2026)",
        "code_prefix": "GOS-CSR",
        "material_mult": 1.03,
        "labor_mult": 1.08,
        "tax_authority": "SRB (Sindh Revenue Board)",
        "sales_tax_pct": 13.0,
        "escalation_pct": 5.0,
        "ppra_reference": "SPPRA Rules 2010 — Rule 46(2) Single Stage Two Envelope",
        "procuring_agency_default": "Works & Services Department, Government of Sindh",
    },
    "Balochistan": {
        "province_key": "Balochistan",
        "schedule_title": "Government of Balochistan — C&W Composite Schedule of Rates (CSR 2025–2026)",
        "code_prefix": "GOB-CSR",
        "material_mult": 1.12,
        "labor_mult": 1.05,
        "tax_authority": "BRA (Balochistan Revenue Authority)",
        "sales_tax_pct": 15.0,
        "escalation_pct": 7.5,
        "ppra_reference": "BPPRA Procurement Rules 2014 — Rule 41(b) Single Stage Two Envelope",
        "procuring_agency_default": "Communication, Works, Physical Planning & Housing Dept, Balochistan",
    },
    "Federal": {
        "province_key": "Federal",
        "schedule_title": "Pakistan Public Works Department (Pak PWD) Schedule of Rates (2025–2026)",
        "code_prefix": "PWD",
        "material_mult": 1.05,
        "labor_mult": 1.10,
        "tax_authority": "FBR / ICT (Islamabad Capital Territory Revenue)",
        "sales_tax_pct": 15.0,
        "escalation_pct": 5.0,
        "ppra_reference": "Federal PPRA Public Procurement Rules 2004 — Rule 36(b) Single Stage Two Envelope",
        "procuring_agency_default": "Pakistan Public Works Department (Pak PWD), Islamabad",
    },
}

_PROVINCE_ALIASES: dict[str, str] = {
    "punjab": "Punjab",
    "lahore": "Punjab",
    "rawalpindi": "Punjab",
    "kp": "KP",
    "kpk": "KP",
    "khyber pakhtunkhwa": "KP",
    "peshawar": "KP",
    "abbottabad": "KP",
    "swat": "KP",
    "chitral": "KP",
    "ajk": "KP",
    "azad jammu & kashmir": "KP",
    "gilgit-baltistan": "KP",
    "sindh": "Sindh",
    "karachi": "Sindh",
    "hyderabad": "Sindh",
    "balochistan": "Balochistan",
    "quetta": "Balochistan",
    "gwadar": "Balochistan",
    "federal": "Federal",
    "pak pwd": "Federal",
    "pwd": "Federal",
    "islamabad": "Federal",
    "ict": "Federal",
    "islamabad capital territory": "Federal",
}


# ---------------------------------------------------------------------------
# Base 2025–2026 CSR / MRS Composite Rate Items (Punjab Reference Baseline in PKR)
# Units strictly from: "cum", "kg", "sqm", "rmt", "no."
# ---------------------------------------------------------------------------
BASE_CSR_ITEMS: dict[str, dict[str, Any]] = {
    "EXCAVATION": {
        "code_suffix": "03-01",
        "csi_code": "31 23 16",
        "category": "Earthwork & Foundations",
        "description": "Earthwork excavation in foundation trenches around existing footings in ordinary/hard soil including timbering, dewatering & disposal within 100m lead.",
        "unit": "cum",
        "material_pkr": 180.0,
        "labor_pkr": 940.0,
    },
    "SHORING": {
        "code_suffix": "04-08",
        "csi_code": "01 54 23",
        "category": "Preliminaries & Shoring",
        "description": "Providing, erecting & maintaining heavy-duty adjustable steel tubular shoring/propping & working scaffolding for unloading RC columns/beams during seismic jacketing.",
        "unit": "sqm",
        "material_pkr": 980.0,
        "labor_pkr": 720.0,
    },
    "CHIPPING_PREP": {
        "code_suffix": "04-19",
        "csi_code": "03 01 30",
        "category": "Concrete & Jacketing",
        "description": "Chipping, mechanical bush-hammering/scarifying existing RC cover to 6mm amplitude, wire-brushing, air-jet cleaning & epoxy bonding agent application.",
        "unit": "sqm",
        "material_pkr": 640.0,
        "labor_pkr": 890.0,
    },
    "EPOXY_DOWEL": {
        "code_suffix": "06-34",
        "csi_code": "03 15 19",
        "category": "Concrete & Jacketing",
        "description": "Rotary percussion drilling 20mm dia holes (200mm embedment), compressed-air cleaning & chemical anchoring Grade-60 dowel/shear-connector bar using ASTM C881 structural epoxy.",
        "unit": "no.",
        "material_pkr": 1150.0,
        "labor_pkr": 480.0,
    },
    "MICRO_CONCRETE": {
        "code_suffix": "06-07",
        "csi_code": "03 37 16",
        "category": "Concrete & Jacketing",
        "description": "Pouring high-strength non-shrink self-compacting micro-concrete (f'c >= 32 MPa at 28 days) in thin RC column/beam jackets including watertight steel formwork & 14-day curing.",
        "unit": "cum",
        "material_pkr": 46500.0,
        "labor_pkr": 14500.0,
    },
    "RC_STRUCT_CONCRETE": {
        "code_suffix": "06-05",
        "csi_code": "03 30 00",
        "category": "Concrete & Jacketing",
        "description": "Reinforced cement concrete (f'c = 28 MPa, 1:1.5:3 nominal mix with superplasticizer) in infill RC shear walls, isolation mats & enlarged footings including shuttering & vibration.",
        "unit": "cum",
        "material_pkr": 29800.0,
        "labor_pkr": 9200.0,
    },
    "REBAR_GRADE60": {
        "code_suffix": "06-12",
        "csi_code": "03 21 00",
        "category": "Reinforcing & Structural Steel",
        "description": "Supplying, cutting, bending, seismic 135-degree hook fabrication & binding Deformed Grade-60 (fy = 415 MPa, ASTM A615) reinforcement bars including 16-SWG annealed binding wire.",
        "unit": "kg",
        "material_pkr": 282.0,
        "labor_pkr": 46.0,
    },
    "STEEL_BRACES": {
        "code_suffix": "25-04",
        "csi_code": "05 12 23",
        "category": "Reinforcing & Structural Steel",
        "description": "Fabrication, AWS D1.1 ultrasonic-tested full-penetration gusset welding, sandblasting, zinc-rich epoxy priming & erection of ASTM A36 / A572 Gr-50 concentric steel braces.",
        "unit": "kg",
        "material_pkr": 445.0,
        "labor_pkr": 135.0,
    },
    "STEEL_PLATE_JACKET": {
        "code_suffix": "25-11",
        "csi_code": "05 12 00",
        "category": "Reinforcing & Structural Steel",
        "description": "Supply, fabrication & full-penetration corner welding of ASTM A36 structural steel column jacket plates, collar angles/battens & pressurized non-shrink cementitious annulus grouting.",
        "unit": "kg",
        "material_pkr": 430.0,
        "labor_pkr": 155.0,
    },
    "BRB_UNIT": {
        "code_suffix": "25-19",
        "csi_code": "05 12 13",
        "category": "Seismic Control Devices",
        "description": "Supply, factory qualification testing (AISC 341) & bay installation of Buckling-Restrained Brace (BRB) ductile steel core + mortar-filled steel casing assembly with pinned gussets.",
        "unit": "no.",
        "material_pkr": 740000.0,
        "labor_pkr": 115000.0,
    },
    "VISCOUS_DAMPER": {
        "code_suffix": "25-22",
        "csi_code": "13 48 53",
        "category": "Seismic Control Devices",
        "description": "Supply & installation of nonlinear/linear Fluid Viscous Damper (FVD) unit complete with spherical clevis bearings, mounting brackets & heavy steel extender strut.",
        "unit": "no.",
        "material_pkr": 890000.0,
        "labor_pkr": 130000.0,
    },
    "LRB_ISOLATOR": {
        "code_suffix": "25-28",
        "csi_code": "13 48 23",
        "category": "Seismic Control Devices",
        "description": "Supply, synchronized hydraulic column jacking, load transfer & installation of elastomeric Lead-Rubber / Friction-Pendulum Seismic Base Isolation Bearing (ASCE 7 Ch. 17 tested).",
        "unit": "no.",
        "material_pkr": 620000.0,
        "labor_pkr": 145000.0,
    },
    "CFRP_WRAP": {
        "code_suffix": "06-41A",
        "csi_code": "03 01 30.71",
        "category": "Composites & Masonry Strengthening",
        "description": "Supply & wet-layup application of unidirectional high-strength Carbon Fiber Reinforced Polymer (CFRP, >=3800 MPa) fabric confinement wrap incl. corner rounding, epoxy primer/saturant & firecoat.",
        "unit": "sqm",
        "material_pkr": 14800.0,
        "labor_pkr": 3600.0,
    },
    "GFRP_WRAP": {
        "code_suffix": "06-41B",
        "csi_code": "03 01 30.71",
        "category": "Composites & Masonry Strengthening",
        "description": "Supply & wet-layup application of E-Glass Fiber Reinforced Polymer (GFRP) fabric confinement wrap incl. corner chamfering, two-part structural epoxy saturant & protective plaster.",
        "unit": "sqm",
        "material_pkr": 7600.0,
        "labor_pkr": 2800.0,
    },
    "FERROCEMENT": {
        "code_suffix": "09-18",
        "csi_code": "04 01 20",
        "category": "Composites & Masonry Strengthening",
        "description": "Seismic ferrocement jacketing of brick masonry walls using galvanized welded wire mesh (BWG-16, 12x12mm), through-wall shear ties & 25mm high-strength 1:2 cement-sand mortar (30 MPa).",
        "unit": "sqm",
        "material_pkr": 2350.0,
        "labor_pkr": 1450.0,
    },
    "MICROPILES": {
        "code_suffix": "07-29",
        "csi_code": "31 63 33",
        "category": "Earthwork & Foundations",
        "description": "Rotary drilling, flushing, placing central high-yield threadbar & pressure-grouting 175mm dia foundation underpinning micropiles under restricted headroom.",
        "unit": "rmt",
        "material_pkr": 8900.0,
        "labor_pkr": 4600.0,
    },
    "ARCH_REINSTATEMENT": {
        "code_suffix": "13-09",
        "csi_code": "09 24 00",
        "category": "Architectural Reinstatement",
        "description": "Architectural making-good of disturbed structural bays including 1:4 cement-sand plaster, tile skirting reinstatement & two coats weather-resistant acrylic emulsion paint.",
        "unit": "sqm",
        "material_pkr": 1150.0,
        "labor_pkr": 920.0,
    },
}


# PEC Constructor Financial Limits (PKR) per Pakistan Engineering Council Bylaws
PEC_CATEGORY_THRESHOLDS: list[tuple[float, str, str]] = [
    (4_000_000.0, "C6", "PEC Category C6 (Limit up to PKR 4.0 Million)"),
    (15_000_000.0, "C5", "PEC Category C5 (Limit up to PKR 15.0 Million)"),
    (45_000_000.0, "C4", "PEC Category C4 (Limit up to PKR 45.0 Million)"),
    (100_000_000.0, "C3", "PEC Category C3 (Limit up to PKR 100.0 Million)"),
    (250_000_000.0, "C2", "PEC Category C2 (Limit up to PKR 250.0 Million)"),
    (600_000_000.0, "C1", "PEC Category C1 (Limit up to PKR 600.0 Million)"),
    (float("inf"), "CA", "PEC Category CA (No Financial Upper Limit)"),
]


def _normalize_province(province: str) -> str:
    key = (province or "Punjab").strip().lower()
    if key in _PROVINCE_ALIASES:
        return _PROVINCE_ALIASES[key]
    raise ValueError(
        f"Unsupported province {province!r}. Supported: {sorted(PROVINCIAL_SCHEDULES.keys())}"
    )


def _to_building(building_spec: BuildingSpec | dict[str, Any]) -> BuildingSpec:
    if isinstance(building_spec, BuildingSpec):
        return building_spec
    return BuildingSpec(**building_spec)


def _extract_plan_dict(retrofit_plan: RetrofitPlan | dict[str, Any] | None) -> dict[str, Any]:
    """Extract all baseline and expanded retrofit lists from either a Pydantic model or raw dict."""
    if retrofit_plan is None:
        return {}
    if isinstance(retrofit_plan, dict):
        raw = dict(retrofit_plan)
    else:
        raw = retrofit_plan.model_dump()
        # Preserve any dynamic attributes if attached
        for extra_k in (
            "frp_wraps",
            "steel_jackets",
            "shear_walls",
            "brbs",
            "ferrocement",
            "ferrocements",
            "footing_enlargements",
            "foundation_enlargements",
        ):
            if extra_k not in raw and hasattr(retrofit_plan, extra_k):
                val = getattr(retrofit_plan, extra_k)
                if val is not None:
                    raw[extra_k] = [
                        v.model_dump() if hasattr(v, "model_dump") else v for v in val
                    ]
    return raw


def _resolve_grid_stats(building: BuildingSpec) -> dict[str, Any]:
    nx = len(building.x_bays)
    ny = len(building.y_bays)
    if building.cell_mask is None:
        active_cells = {(iy, ix) for iy in range(ny) for ix in range(nx)}
    else:
        active_cells = {
            (iy, ix)
            for iy in range(min(ny, len(building.cell_mask)))
            for ix in range(min(nx, len(building.cell_mask[iy])))
            if int(building.cell_mask[iy][ix]) != 0
        }
        if not active_cells:
            active_cells = {(0, 0)}

    active_nodes = set()
    for iy, ix in active_cells:
        active_nodes.update(((ix, iy), (ix + 1, iy), (ix + 1, iy + 1), (ix, iy + 1)))

    perim_len = 0.0
    for iy in range(ny + 1):
        for ix in range(nx):
            if ((iy - 1, ix) in active_cells) != ((iy, ix) in active_cells):
                perim_len += building.x_bays[ix]
    for ix in range(nx + 1):
        for iy in range(ny):
            if ((iy, ix - 1) in active_cells) != ((iy, ix) in active_cells):
                perim_len += building.y_bays[iy]

    floor_area = sum(building.x_bays[ix] * building.y_bays[iy] for iy, ix in active_cells)
    return {
        "n_cols": len(active_nodes),
        "perim_len_m": max(12.0, perim_len),
        "floor_area_m2": floor_area,
    }


def _bay_span_m(building: BuildingSpec, axis: str, bay_index: int) -> float:
    if str(axis).upper() == "Y":
        idx = min(max(0, int(bay_index)), len(building.y_bays) - 1)
        return float(building.y_bays[idx])
    idx = min(max(0, int(bay_index)), len(building.x_bays) - 1)
    return float(building.x_bays[idx])


def _story_height_m(building: BuildingSpec, story: int) -> float:
    s_idx = min(max(0, int(story) - 1), len(building.story_heights) - 1)
    return float(building.story_heights[s_idx])


def _determine_pec_license(grand_total_pkr: float, used_keys: set[str]) -> dict[str, Any]:
    cat_code = "CA"
    cat_label = PEC_CATEGORY_THRESHOLDS[-1][2]
    for limit_pkr, code, label in PEC_CATEGORY_THRESHOLDS:
        if grand_total_pkr <= limit_pkr:
            cat_code = code
            cat_label = label
            break

    spec_codes = ["BC01 (Building Construction)", "CE10 (Structural Concrete & General Civil Works)"]
    if used_keys & {"CFRP_WRAP", "GFRP_WRAP", "MICRO_CONCRETE", "EPOXY_DOWEL", "FERROCEMENT"}:
        spec_codes.append("CE09 (Specialized Structural Strengthening, FRP & Epoxy Grouting)")
    if used_keys & {"STEEL_BRACES", "STEEL_PLATE_JACKET", "BRB_UNIT", "VISCOUS_DAMPER"}:
        spec_codes.append("BC02 / CE04 (Structural Steel Fabrication & Seismic Dampers)")
    if "LRB_ISOLATOR" in used_keys:
        spec_codes.append("CE09-ISO (Seismic Base Isolation & Synchronized Structural Jacking)")
    if "MICROPILES" in used_keys:
        spec_codes.append("CE08 (Piling, Micropiling & Deep Foundation Underpinning)")

    return {
        "category_code": cat_code,
        "category_label": cat_label,
        "specialization_codes": spec_codes,
    }


def _render_tender_markdown(
    building: BuildingSpec,
    sched: dict[str, Any],
    items: list[dict[str, Any]],
    summary: dict[str, Any],
    pec_info: dict[str, Any],
) -> str:
    lines = [
        f"# NOTICE INVITING TENDER (NIT) & BILL OF QUANTITIES",
        f"**Procuring Agency:** {sched['procuring_agency_default']}  ",
        f"**Project Title:** Seismic Retrofitting & Structural Strengthening of {building.name}  ",
        f"**Applicable Schedule:** {sched['schedule_title']}  ",
        f"**Procurement Method:** {sched['ppra_reference']}  ",
        f"**Mandatory PEC Category:** **{pec_info['category_label']}**  ",
        f"**Required PEC Specializations:** {', '.join(pec_info['specialization_codes'])}  ",
        f"**Bid Security (2% CDR/Bank Guarantee):** PKR {summary['bid_security_2pct_pkr']:,.0f}  ",
        f"**Completion Period:** {summary['estimated_completion_days']} Calendar Days  ",
        "",
        "## Schedule of Quantities (CSR / MRS Itemized Bid Schedule)",
        "",
        "| S.No | CSR / MRS Code | CSI Div | Description of Item | Unit | Qty | Material (PKR) | Labor (PKR) | Composite Rate (PKR) | Amount (PKR) |",
        "|---:|:---|:---|:---|:---|---:|---:|---:|---:|---:|",
    ]
    for idx, it in enumerate(items, start=1):
        lines.append(
            f"| {idx} | `{it['item_code']}` | `{it['csi_code']}` | {it['description']} | "
            f"{it['unit']} | {it['quantity']:,.2f} | {it['material_rate_pkr']:,.0f} | "
            f"{it['labor_rate_pkr']:,.0f} | {it['composite_rate_pkr']:,.0f} | **{it['total_amount_pkr']:,.0f}** |"
        )

    lines.extend(
        [
            "",
            "## Financial Abstract of Cost",
            f"- **Prime Cost (Direct Material + Direct Labor):** PKR {summary['prime_cost_pkr']:,.0f}",
            f"- **Contractor's Overhead & Profit ({summary['contractor_overhead_profit_pct']:.1f}%):** PKR {summary['contractor_overhead_profit_pkr']:,.0f}",
            f"- **Price Escalation & Physical Contingency ({summary['escalation_contingency_pct']:.1f}%):** PKR {summary['escalation_contingency_pkr']:,.0f}",
            f"- **Subtotal (Excluding Provincial Tax):** PKR {summary['subtotal_before_tax_pkr']:,.0f}",
            f"- **{sched['tax_authority']} Sales Tax ({summary['sales_tax_pct']:.1f}%):** PKR {summary['sales_tax_pkr']:,.0f}",
            f"- **GRAND TOTAL ENGINEER'S ESTIMATE:** **PKR {summary['grand_total_pkr']:,.0f}** (USD {summary['grand_total_usd']:,.2f} @ {summary['pkr_per_usd']} PKR/USD)",
        ]
    )
    return "\n".join(lines)


def _render_tender_html(
    building: BuildingSpec,
    sched: dict[str, Any],
    items: list[dict[str, Any]],
    summary: dict[str, Any],
    pec_info: dict[str, Any],
) -> str:
    rows_html = []
    for idx, it in enumerate(items, start=1):
        rows_html.append(
            "<tr>"
            f"<td>{idx}</td>"
            f"<td><code>{html.escape(it['item_code'])}</code></td>"
            f"<td>{html.escape(it['description'])}</td>"
            f"<td>{html.escape(it['unit'])}</td>"
            f"<td style='text-align:right'>{it['quantity']:,.2f}</td>"
            f"<td style='text-align:right'>{it['composite_rate_pkr']:,.0f}</td>"
            f"<td style='text-align:right'><strong>{it['total_amount_pkr']:,.0f}</strong></td>"
            "</tr>"
        )
    specs_esc = html.escape(", ".join(pec_info["specialization_codes"]))
    return (
        "<div class='pec-tender-document'>"
        f"<h3>Notice Inviting Tender — {html.escape(building.name)}</h3>"
        f"<p><strong>Schedule:</strong> {html.escape(sched['schedule_title'])}<br>"
        f"<strong>PEC Eligibility:</strong> {html.escape(pec_info['category_label'])} ({specs_esc})<br>"
        f"<strong>Bid Security (2%):</strong> PKR {summary['bid_security_2pct_pkr']:,.0f} | "
        f"<strong>Completion:</strong> {summary['estimated_completion_days']} Days</p>"
        "<table class='pec-boq-table' border='1' cellspacing='0' cellpadding='6'>"
        "<thead><tr><th>#</th><th>CSR Code</th><th>Description</th><th>Unit</th>"
        "<th>Qty</th><th>Rate (PKR)</th><th>Amount (PKR)</th></tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody>"
        "<tfoot>"
        f"<tr><td colspan='6' style='text-align:right'>Prime Cost (Material + Labor)</td><td style='text-align:right'>{summary['prime_cost_pkr']:,.0f}</td></tr>"
        f"<tr><td colspan='6' style='text-align:right'>Contractor OH &amp; Profit ({summary['contractor_overhead_profit_pct']:.1f}%)</td><td style='text-align:right'>{summary['contractor_overhead_profit_pkr']:,.0f}</td></tr>"
        f"<tr><td colspan='6' style='text-align:right'>Escalation &amp; Contingency ({summary['escalation_contingency_pct']:.1f}%)</td><td style='text-align:right'>{summary['escalation_contingency_pkr']:,.0f}</td></tr>"
        f"<tr><td colspan='6' style='text-align:right'>{html.escape(sched['tax_authority'])} ({summary['sales_tax_pct']:.1f}%)</td><td style='text-align:right'>{summary['sales_tax_pkr']:,.0f}</td></tr>"
        f"<tr><td colspan='6' style='text-align:right'><strong>Grand Total Engineer's Estimate (PKR)</strong></td><td style='text-align:right'><strong>{summary['grand_total_pkr']:,.0f}</strong></td></tr>"
        "</tfoot></table></div>"
    )


def generate_pakistani_boq(
    building_spec: BuildingSpec | dict[str, Any],
    retrofit_plan: RetrofitPlan | dict[str, Any] | None = None,
    simulation_result: SimulationResult | dict[str, Any] | None = None,
    province: str = "Punjab",
    pkr_per_usd: float = 278.5,
    contractor_overhead_profit_pct: float = 15.0,
) -> dict[str, Any]:
    """Generate an itemized Pakistani Provincial CSR/MRS Bill of Quantities and PEC Tender Package.

    Accurately quantifies excavation, shoring, concrete chipping, chemical epoxy dowels,
    micro-concrete RC column jacketing, Grade-60 deformed rebar, ASTM A36/A572 concentric steel
    braces, BRBs, viscous dampers, LRB base isolators, CFRP/GFRP wraps, steel plate jackets,
    RC shear walls, ferrocement mesh+mortar, footing enlargements & micropiles.
    """
    if pkr_per_usd <= 0.0:
        raise ValueError("pkr_per_usd must be positive.")

    prov_key = _normalize_province(province)
    sched = PROVINCIAL_SCHEDULES[prov_key]
    bldg = _to_building(building_spec)
    plan = _extract_plan_dict(retrofit_plan)
    grid = _resolve_grid_stats(bldg)

    n_cols = grid["n_cols"]
    c0 = bldg.col_size_m
    accum_qty: dict[str, float] = {}

    def _add_qty(item_key: str, q: float) -> None:
        if q > 1e-6:
            accum_qty[item_key] = accum_qty.get(item_key, 0.0) + float(q)

    # 1. RC Column Jacketing (`jackets`)
    jackets = plan.get("jackets") or []
    for j in jackets:
        story = int(j.get("story", 1))
        t_add = float(j.get("added_thickness_m", 0.10))
        reb_boost = float(j.get("rebar_ratio_boost", 1.5))
        h_s = _story_height_m(bldg, story)
        cj = c0 + 2.0 * t_add
        vol_m3 = ((cj * cj) - (c0 * c0)) * h_s * n_cols

        _add_qty("SHORING", 7.5 * n_cols)
        _add_qty("CHIPPING_PREP", 4.0 * c0 * h_s * n_cols)
        _add_qty("EPOXY_DOWEL", (math.ceil(h_s / 0.30) * 4 + 8) * n_cols)
        _add_qty("MICRO_CONCRETE", vol_m3)
        _add_qty("REBAR_GRADE60", vol_m3 * 195.0 * (reb_boost / 1.5))
        _add_qty("ARCH_REINSTATEMENT", 4.0 * cj * h_s * n_cols * 1.15)
        if story == 1:
            _add_qty("EXCAVATION", 0.85 * n_cols)

    # 2. Concentric Structural Steel Braces (`braces`)
    braces = plan.get("braces") or []
    brace_steel_kg_calc = 0.0
    for br in braces:
        story = int(br.get("story", 1))
        axis = str(br.get("axis", "X"))
        bay_idx = int(br.get("bay_index", 0))
        pattern = str(br.get("pattern", "X_BRACE")).upper()
        area_m2 = float(br.get("area_cm2", 25.0)) * 1e-4
        span_m = _bay_span_m(bldg, axis, bay_idx)
        h_s = _story_height_m(bldg, story)

        if pattern == "DIAGONAL":
            total_len = math.hypot(span_m, h_s)
        elif pattern == "CHEVRON":
            total_len = 2.0 * math.hypot(0.5 * span_m, h_s)
        else:
            total_len = 2.0 * math.hypot(span_m, h_s)

        # Include 15% gusset plate, stiffener & splice allowance
        brace_steel_kg_calc += total_len * area_m2 * 7850.0 * 1.15
        _add_qty("CHIPPING_PREP", 2.4)
        _add_qty("EPOXY_DOWEL", 16.0)
        _add_qty("ARCH_REINSTATEMENT", 4.5)

    if brace_steel_kg_calc > 0.0:
        _add_qty("STEEL_BRACES", brace_steel_kg_calc)

    # 3. Fluid Viscous Dampers (`dampers`)
    dampers = plan.get("dampers") or []
    for dm in dampers:
        pattern = str(dm.get("pattern", "DIAGONAL")).upper()
        units = 2.0 if pattern == "CHEVRON" else 1.0
        _add_qty("VISCOUS_DAMPER", units)
        _add_qty("STEEL_BRACES", 165.0 * units)  # Gusset brackets & extender brace section
        _add_qty("EPOXY_DOWEL", 14.0 * units)
        _add_qty("CHIPPING_PREP", 1.8 * units)
        _add_qty("ARCH_REINSTATEMENT", 3.5 * units)

    # 4. Base Isolation (`base_isolation`)
    base_iso = plan.get("base_isolation")
    if isinstance(base_iso, dict) and base_iso.get("enabled", True):
        _add_qty("LRB_ISOLATOR", float(n_cols))
        _add_qty("EXCAVATION", n_cols * 2.2 * 2.2 * 1.35)
        _add_qty("SHORING", max(30.0, grid["floor_area_m2"] * 0.85))
        pedestal_conc = n_cols * 1.35 + grid["perim_len_m"] * 0.35 * 0.55
        _add_qty("RC_STRUCT_CONCRETE", pedestal_conc)
        _add_qty("REBAR_GRADE60", pedestal_conc * 145.0)
        _add_qty("EPOXY_DOWEL", n_cols * 16.0)

    # 5. CFRP / GFRP Column Confinement Wraps (`frp_wraps`)
    frp_wraps = plan.get("frp_wraps") or []
    for fw in frp_wraps:
        story = int(fw.get("story", 1))
        layers = max(1, int(fw.get("layers", 2)))
        ftype = str(fw.get("fiber_type", "CFRP")).upper()
        h_s = _story_height_m(bldg, story)
        col_surf = 4.0 * c0 * h_s * n_cols
        _add_qty("CHIPPING_PREP", col_surf)
        wrap_key = "GFRP_WRAP" if "GFRP" in ftype else "CFRP_WRAP"
        _add_qty(wrap_key, col_surf * layers * 1.12)  # 12% lap splice
        _add_qty("ARCH_REINSTATEMENT", col_surf)

    # 6. Structural Steel Plate Column Jackets (`steel_jackets`)
    steel_jackets = plan.get("steel_jackets") or []
    for sj in steel_jackets:
        story = int(sj.get("story", 1))
        t_mm = float(sj.get("plate_thickness_mm", 8.0))
        t_m = t_mm / 1000.0
        h_s = _story_height_m(bldg, story)
        col_surf = 4.0 * c0 * h_s * n_cols
        plate_mass_kg = 4.0 * (c0 + t_m) * t_m * h_s * 7850.0 * 1.14 * n_cols
        _add_qty("SHORING", 5.0 * n_cols)
        _add_qty("CHIPPING_PREP", col_surf)
        _add_qty("STEEL_PLATE_JACKET", plate_mass_kg)
        _add_qty("EPOXY_DOWEL", 16.0 * n_cols)
        _add_qty("ARCH_REINSTATEMENT", col_surf)

    # 7. RC Infill Shear Walls (`shear_walls`)
    shear_walls = plan.get("shear_walls") or []
    for sw in shear_walls:
        story = int(sw.get("story", 1))
        axis = str(sw.get("axis", "X"))
        bay_idx = int(sw.get("bay_index", 0))
        thick_m = float(sw.get("thickness_m", 0.20))
        reb_ratio = float(sw.get("rebar_ratio", 0.005))
        span_m = max(1.5, _bay_span_m(bldg, axis, bay_idx) - c0)
        h_s = _story_height_m(bldg, story)
        wall_vol = span_m * h_s * thick_m
        footing_vol = (span_m + 1.0) * 1.4 * 0.65 if story == 1 else 0.0

        if story == 1:
            _add_qty("EXCAVATION", (span_m + 1.4) * 1.8 * 1.5)
        _add_qty("SHORING", span_m * 3.0)
        _add_qty("CHIPPING_PREP", 2.0 * (span_m + h_s) * 0.35)
        _add_qty("EPOXY_DOWEL", math.ceil(2.0 * (span_m + h_s) / 0.25))
        _add_qty("RC_STRUCT_CONCRETE", wall_vol + footing_vol)
        _add_qty(
            "REBAR_GRADE60",
            wall_vol * max(0.005, reb_ratio * 2.1) * 7850.0 + footing_vol * 120.0,
        )
        _add_qty("ARCH_REINSTATEMENT", 2.0 * span_m * h_s)

    # 8. Buckling-Restrained Braces (`brbs`)
    brbs = plan.get("brbs") or []
    for brb in brbs:
        pattern = str(brb.get("pattern", "DIAGONAL")).upper()
        units = 2.0 if pattern == "CHEVRON" else 1.0
        _add_qty("BRB_UNIT", units)
        _add_qty("STEEL_BRACES", 190.0 * units)  # Heavy gussets & stiffeners
        _add_qty("EPOXY_DOWEL", 18.0 * units)
        _add_qty("CHIPPING_PREP", 2.4 * units)
        _add_qty("ARCH_REINSTATEMENT", 4.0 * units)

    # 9. Ferrocement Masonry Strengthening (`ferrocement` / `ferrocements`)
    ferro_list = plan.get("ferrocement") or plan.get("ferrocements") or []
    for fc_item in ferro_list:
        story = int(fc_item.get("story", 1))
        mesh_layers = max(1, int(fc_item.get("mesh_layers", 2)))
        h_s = _story_height_m(bldg, story)
        wall_both_faces_sqm = 2.0 * (0.72 * grid["perim_len_m"] * h_s)
        _add_qty("CHIPPING_PREP", 0.5 * wall_both_faces_sqm)
        _add_qty("FERROCEMENT", wall_both_faces_sqm * (mesh_layers / 2.0))
        _add_qty("EPOXY_DOWEL", 0.5 * wall_both_faces_sqm * 3.0)
        _add_qty("ARCH_REINSTATEMENT", wall_both_faces_sqm)

    # 10. Foundation / Footing Enlargement (`footing_enlargements` / `foundation_enlargements`)
    footings = plan.get("footing_enlargements") or plan.get("foundation_enlargements") or []
    for ft in footings:
        fw_m = float(ft.get("footing_width_m", 2.4))
        fd_m = float(ft.get("footing_depth_m", 0.6))
        mp_count = int(ft.get("micro_piles", 0) or 0)

        exc_vol = n_cols * ((fw_m + 0.6) ** 2) * (fd_m + 0.9)
        exist_vol = (1.35 * 1.35) * 0.45
        added_conc = n_cols * max(0.75, (fw_m * fw_m * fd_m) - exist_vol)

        _add_qty("EXCAVATION", exc_vol)
        _add_qty("SHORING", 4.5 * n_cols)
        _add_qty("CHIPPING_PREP", n_cols * 4.0 * 1.35 * 0.45)
        _add_qty("EPOXY_DOWEL", n_cols * 20.0)
        _add_qty("RC_STRUCT_CONCRETE", added_conc)
        _add_qty("REBAR_GRADE60", added_conc * 125.0)
        if mp_count > 0:
            _add_qty("MICROPILES", n_cols * mp_count * 8.0)

    # Fallback synchronization if retrofit_plan was empty/None but simulation_result has BOQ quantities
    if not accum_qty and simulation_result is not None:
        sim_boq = (
            simulation_result.get("boq", {})
            if isinstance(simulation_result, dict)
            else getattr(simulation_result, "boq", {})
        ) or {}
        if float(sim_boq.get("jacket_concrete_m3", 0.0) or 0.0) > 0.0:
            vol = float(sim_boq["jacket_concrete_m3"])
            _add_qty("SHORING", 7.5 * n_cols)
            _add_qty("CHIPPING_PREP", 4.0 * c0 * _story_height_m(bldg, 1) * n_cols)
            _add_qty("EPOXY_DOWEL", 20.0 * n_cols)
            _add_qty("MICRO_CONCRETE", vol)
            _add_qty("REBAR_GRADE60", vol * 195.0)
        if float(sim_boq.get("steel_kg", 0.0) or 0.0) > 0.0:
            _add_qty("STEEL_BRACES", float(sim_boq["steel_kg"]) * 1.12)
            _add_qty("EPOXY_DOWEL", 32.0)
        if int(sim_boq.get("damper_units", 0) or 0) > 0:
            _add_qty("VISCOUS_DAMPER", float(sim_boq["damper_units"]))
        if int(sim_boq.get("isolator_units", 0) or 0) > 0:
            _add_qty("LRB_ISOLATOR", float(sim_boq["isolator_units"]))

    # Build itemized CSR / MRS table in logical construction sequence
    ordered_keys = [
        "SHORING",
        "EXCAVATION",
        "MICROPILES",
        "CHIPPING_PREP",
        "EPOXY_DOWEL",
        "MICRO_CONCRETE",
        "RC_STRUCT_CONCRETE",
        "REBAR_GRADE60",
        "STEEL_BRACES",
        "STEEL_PLATE_JACKET",
        "BRB_UNIT",
        "VISCOUS_DAMPER",
        "LRB_ISOLATOR",
        "CFRP_WRAP",
        "GFRP_WRAP",
        "FERROCEMENT",
        "ARCH_REINSTATEMENT",
    ]

    mat_mult = float(sched["material_mult"])
    lab_mult = float(sched["labor_mult"])
    prefix = str(sched["code_prefix"])

    line_items: list[dict[str, Any]] = []
    direct_material_pkr = 0.0
    direct_labor_pkr = 0.0
    used_keys: set[str] = set()

    for k in ordered_keys:
        qty = accum_qty.get(k, 0.0)
        if qty <= 1e-6:
            continue
        used_keys.add(k)
        base = BASE_CSR_ITEMS[k]
        mat_rate = round(float(base["material_pkr"]) * mat_mult, 2)
        lab_rate = round(float(base["labor_pkr"]) * lab_mult, 2)
        comp_rate = round(mat_rate + lab_rate, 2)
        qty_r = round(qty, 2) if base["unit"] != "no." else float(int(round(qty)))

        mat_amt = round(qty_r * mat_rate, 2)
        lab_amt = round(qty_r * lab_rate, 2)
        tot_amt = round(qty_r * comp_rate, 2)

        direct_material_pkr += mat_amt
        direct_labor_pkr += lab_amt

        line_items.append(
            {
                "item_key": k,
                "item_code": f"{prefix}-{base['code_suffix']}",
                "csi_code": base["csi_code"],
                "category": base["category"],
                "description": base["description"],
                "unit": base["unit"],
                "quantity": qty_r,
                "material_rate_pkr": mat_rate,
                "labor_rate_pkr": lab_rate,
                "composite_rate_pkr": comp_rate,
                "material_amount_pkr": mat_amt,
                "labor_amount_pkr": lab_amt,
                "total_amount_pkr": tot_amt,
            }
        )

    prime_cost_pkr = round(direct_material_pkr + direct_labor_pkr, 2)
    oh_profit_pkr = round(prime_cost_pkr * (contractor_overhead_profit_pct / 100.0), 2)
    escalation_pct = float(sched["escalation_pct"])
    escalation_pkr = round(prime_cost_pkr * (escalation_pct / 100.0), 2)
    subtotal_before_tax_pkr = round(prime_cost_pkr + oh_profit_pkr + escalation_pkr, 2)

    sales_tax_pct = float(sched["sales_tax_pct"])
    sales_tax_pkr = round(subtotal_before_tax_pkr * (sales_tax_pct / 100.0), 2)
    grand_total_pkr = round(subtotal_before_tax_pkr + sales_tax_pkr, 2)
    grand_total_usd = round(grand_total_pkr / pkr_per_usd, 2)

    bid_security_pkr = round(0.02 * grand_total_pkr, 0)
    est_days = max(30, int(round(25 + (direct_labor_pkr / max(lab_mult * 45000.0, 1.0)))))

    pec_info = _determine_pec_license(grand_total_pkr, used_keys)

    summary = {
        "province": prov_key,
        "schedule_title": sched["schedule_title"],
        "currency": "PKR",
        "pkr_per_usd": pkr_per_usd,
        "line_item_count": len(line_items),
        "direct_material_pkr": round(direct_material_pkr, 2),
        "direct_labor_pkr": round(direct_labor_pkr, 2),
        "prime_cost_pkr": prime_cost_pkr,
        "contractor_overhead_profit_pct": contractor_overhead_profit_pct,
        "contractor_overhead_profit_pkr": oh_profit_pkr,
        "escalation_contingency_pct": escalation_pct,
        "escalation_contingency_pkr": escalation_pkr,
        "subtotal_before_tax_pkr": subtotal_before_tax_pkr,
        "tax_authority": sched["tax_authority"],
        "sales_tax_pct": sales_tax_pct,
        "sales_tax_pkr": sales_tax_pkr,
        "grand_total_pkr": grand_total_pkr,
        "grand_total_usd": grand_total_usd,
        "cost_per_m2_pkr": round(
            grand_total_pkr / max(grid["floor_area_m2"] * len(bldg.story_heights), 1.0), 2
        ),
        "bid_security_2pct_pkr": bid_security_pkr,
        "estimated_completion_days": est_days,
    }

    tender_md = _render_tender_markdown(bldg, sched, line_items, summary, pec_info)
    tender_html = _render_tender_html(bldg, sched, line_items, summary, pec_info)

    tender_summary = {
        "procuring_agency": sched["procuring_agency_default"],
        "ppra_rule": sched["ppra_reference"],
        "bidding_procedure": "Single Stage - Two Envelope (Technical & Financial)",
        "pec_category": pec_info["category_code"],
        "pec_category_label": pec_info["category_label"],
        "pec_specializations": pec_info["specialization_codes"],
        "bid_security_pkr": bid_security_pkr,
        "bid_validity_days": 90,
        "defects_liability_days": 365,
        "completion_period_days": est_days,
    }

    return {
        "building_name": bldg.name,
        "province": prov_key,
        "schedule_title": sched["schedule_title"],
        "pec_licensing": pec_info,
        "items": line_items,
        "summary": summary,
        "tender_summary": tender_summary,
        "tender_notice_markdown": tender_md,
        "tender_notice_html": tender_html,
    }
