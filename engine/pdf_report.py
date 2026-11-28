"""Generate stamped BCP-2021 structural retrofit PDF engineering dossiers using pure ReportLab."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

SLATE_DARK = colors.HexColor("#181C24")
SLATE_INK = colors.HexColor("#111827")
SLATE_MUTED = colors.HexColor("#4B5563")
BORDER_GREY = colors.HexColor("#D4D8E0")
SURFACE_LIGHT = colors.HexColor("#F8F9FB")
COBALT = colors.HexColor("#1D4ED8")
EMERALD_TEXT = colors.HexColor("#047857")
EMERALD_BG = colors.HexColor("#DCFCE7")
VERMILION_TEXT = colors.HexColor("#DC2626")
VERMILION_BG = colors.HexColor("#FEE2E2")
AMBER = colors.HexColor("#D97706")


def _build_story_drift_chart(
    baseline_summary: dict[str, Any] | None,
    winning_summary: dict[str, Any],
) -> Drawing:
    """Create a vector VerticalBarChart comparing Baseline vs Winning per-story drifts with 2.0% limit."""
    width, height = 470, 175
    d = Drawing(width, height)
    d.add(Rect(0, 0, width, height, fillColor=SURFACE_LIGHT, strokeColor=BORDER_GREY, strokeWidth=0.75))
    d.add(String(12, height - 16, "PER-STORY INTERSTORY DRIFT COMPARISON (%) — BCP-2021 LIMIT 2.0%", fontName="Helvetica-Bold", fontSize=8.5, fillColor=SLATE_INK))

    win_drifts = winning_summary.get("story_drifts_pct") or {}
    base_drifts = (baseline_run_drifts := (baseline_summary or {}).get("story_drifts_pct") or {})
    stories = sorted({int(k) for k in list(win_drifts.keys()) + list(base_drifts.keys())}) or [1]

    base_vals = [float(base_drifts.get(s, base_drifts.get(str(s), 0.0))) for s in stories]
    win_vals = [float(win_drifts.get(s, win_drifts.get(str(s), 0.0))) for s in stories]

    max_val = max([2.5] + base_vals + win_vals)
    y_max = round(max_val * 1.15, 1)

    bc = VerticalBarChart()
    bc.x = 46
    bc.y = 26
    bc.width = width - 70
    bc.height = height - 56
    bc.data = [base_vals, win_vals] if baseline_summary else [win_vals]
    bc.categoryAxis.categoryNames = [f"Story {s}" for s in stories]
    bc.categoryAxis.labels.fontName = "Helvetica"
    bc.categoryAxis.labels.fontSize = 8
    bc.valueAxis.valueMin = 0
    bc.valueAxis.valueMax = y_max
    bc.valueAxis.valueStep = max(0.5, round(y_max / 5.0, 1))
    bc.valueAxis.labels.fontName = "Helvetica"
    bc.valueAxis.labels.fontSize = 7.5
    bc.groupSpacing = 12
    bc.barSpacing = 3

    if baseline_summary:
        bc.bars[0].fillColor = VERMILION_TEXT
        bc.bars[0].strokeColor = VERMILION_TEXT
        bc.bars[1].fillColor = COBALT
        bc.bars[1].strokeColor = COBALT
    else:
        bc.bars[0].fillColor = COBALT
        bc.bars[0].strokeColor = COBALT

    d.add(bc)

    # 2.0% BCP-2021 reference dashed line
    limit_val = float(winning_summary.get("code_limit_drift_pct", 2.0))
    if 0 < limit_val <= y_max:
        y_line = bc.y + (limit_val / y_max) * bc.height
        d.add(
            Line(
                bc.x,
                y_line,
                bc.x + bc.width,
                y_line,
                strokeColor=SLATE_INK,
                strokeWidth=1.0,
                strokeDashArray=[4, 3],
            )
        )
        d.add(String(bc.x + bc.width - 68, y_line + 3, f"Limit {limit_val:.1f}%", fontName="Helvetica-Bold", fontSize=7, fillColor=SLATE_INK))

    # Legend
    if baseline_summary:
        d.add(Rect(width - 175, height - 17, 8, 8, fillColor=VERMILION_TEXT, strokeColor=None))
        d.add(String(width - 164, height - 16, "Baseline", fontName="Helvetica", fontSize=7.5, fillColor=SLATE_MUTED))
    d.add(Rect(width - 105, height - 17, 8, 8, fillColor=COBALT, strokeColor=None))
    d.add(String(width - 94, height - 16, "Winning Retrofit", fontName="Helvetica", fontSize=7.5, fillColor=SLATE_MUTED))
    return d


def _build_hysteresis_plot(
    baseline_run: dict[str, Any] | None,
    winning_run: dict[str, Any],
) -> Drawing:
    """Create a vector LinePlot comparing Base Shear (kN) vs Roof Drift (%) hysteresis loops."""
    width, height = 470, 185
    d = Drawing(width, height)
    d.add(Rect(0, 0, width, height, fillColor=SURFACE_LIGHT, strokeColor=BORDER_GREY, strokeWidth=0.75))
    d.add(String(12, height - 16, "BASE SHEAR (kN) vs. ROOF DRIFT (%) HYSTERESIS RESPONSE", fontName="Helvetica-Bold", fontSize=8.5, fillColor=SLATE_INK))

    def _pts(run_obj: dict[str, Any] | None) -> list[tuple[float, float]]:
        if not run_obj:
            return []
        hyst = (run_obj.get("telemetry") or {}).get("hysteresis") or []
        pts = [(float(p["roof_drift_pct"]), float(p["base_shear_kn"])) for p in hyst]
        if len(pts) < 2:
            return [(0.0, 0.0), (0.01, 0.0)]
        return pts

    base_pts = _pts(baseline_run)
    win_pts = _pts(winning_run)
    all_pts = base_pts + win_pts or [(0.0, 0.0), (1.0, 100.0)]

    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    x_bound = max(0.5, max(abs(min(xs)), abs(max(xs))) * 1.15)
    y_bound = max(50.0, max(abs(min(ys)), abs(max(ys))) * 1.15)

    lp = LinePlot()
    lp.x = 52
    lp.y = 26
    lp.width = width - 74
    lp.height = height - 56
    lp.data = [base_pts, win_pts] if base_pts else [win_pts]
    lp.xValueAxis.valueMin = round(-x_bound, 2)
    lp.xValueAxis.valueMax = round(x_bound, 2)
    lp.xValueAxis.labels.fontSize = 7.5
    lp.yValueAxis.valueMin = round(-y_bound, 0)
    lp.yValueAxis.valueMax = round(y_bound, 0)
    lp.yValueAxis.labels.fontSize = 7.5

    if base_pts:
        lp.lines[0].strokeColor = VERMILION_TEXT
        lp.lines[0].strokeWidth = 0.9
        lp.lines[1].strokeColor = COBALT
        lp.lines[1].strokeWidth = 1.4
    else:
        lp.lines[0].strokeColor = COBALT
        lp.lines[0].strokeWidth = 1.4

    d.add(lp)
    if base_pts:
        d.add(Rect(width - 175, height - 17, 8, 8, fillColor=VERMILION_TEXT, strokeColor=None))
        d.add(String(width - 164, height - 16, "Baseline", fontName="Helvetica", fontSize=7.5, fillColor=SLATE_MUTED))
    d.add(Rect(width - 105, height - 17, 8, 8, fillColor=COBALT, strokeColor=None))
    d.add(String(width - 94, height - 16, "Retrofit", fontName="Helvetica", fontSize=7.5, fillColor=SLATE_MUTED))
    return d


def generate_engineering_dossier_pdf(
    session_runs: list[dict[str, Any]],
    winning_run: dict[str, Any],
    baseline_run: dict[str, Any] | None,
    output_path: str,
) -> str:
    """Generate a stamped 2-page Swiss architectural BCP-2021 PDF engineering dossier."""
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        str(out_file),
        pagesize=LETTER,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.55 * inch,
        title="SeismicGuard BCP-2021 Retrofit Engineering Dossier",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "SGTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=13,
        textColor=colors.white,
        leading=16,
    )
    sub_style = ParagraphStyle(
        "SGSub",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        textColor=colors.HexColor("#CBD5E1"),
    )
    section_hdr = ParagraphStyle(
        "SGSection",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=9.5,
        textColor=SLATE_INK,
        spaceBefore=8,
        spaceAfter=4,
    )
    body_sm = ParagraphStyle(
        "SGBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        textColor=SLATE_MUTED,
        leading=12,
    )

    b_spec = winning_run.get("building_spec") or {}
    win_sum = winning_run.get("summary") or {}
    base_sum = (baseline_run or {}).get("summary") or {}
    passes = bool(win_sum.get("passes_code", False))

    stamp_text = "PASS — BCP-2021 LIFE SAFETY" if passes else "FAIL — EXCEEDS CODE LIMIT"
    stamp_fg = EMERALD_TEXT if passes else VERMILION_TEXT
    stamp_bg = EMERALD_BG if passes else VERMILION_BG

    story: list[Any] = []

    # Page 1 Header Banner + Compliance Stamp
    banner = Table(
        [
            [
                Paragraph("SEISMICGUARD · BCP-2021 STRUCTURAL RETROFIT DOSSIER", title_style),
                Paragraph(
                    f"<b>{stamp_text}</b>",
                    ParagraphStyle("Stamp", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8.5, textColor=stamp_fg, alignment=1),
                ),
            ],
            [
                Paragraph(
                    f"Session: {winning_run.get('session_id', '—')}  |  Winning Run: {winning_run.get('run_id', '—')}  |  Ground Motion: {winning_run.get('ground_motion_id', '—')}",
                    sub_style,
                ),
                "",
            ],
        ],
        colWidths=[4.85 * inch, 2.35 * inch],
    )
    banner.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), SLATE_DARK),
                ("BACKGROUND", (1, 0), (1, 0), stamp_bg),
                ("SPAN", (0, 1), (1, 1)),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story.append(banner)
    story.append(Spacer(1, 8))

    # Structure Metadata
    story.append(Paragraph("1. STRUCTURE &amp; OPENBIM SPECIFICATION", section_hdr))
    meta_rows = [
        ["Building Name", str(b_spec.get("name", "—")), "Concrete f'c / Rebar fy", f"{float(b_spec.get('concrete_fc_kpa', 0))/1000:.1f} MPa / {float(b_spec.get('rebar_fy_kpa', 0))/1000:.0f} MPa"],
        ["Plan Bays (X / Y)", f"{b_spec.get('x_bays', [])} / {b_spec.get('y_bays', [])} m", "Column / Beam Section", f"{b_spec.get('col_size_m', 0)}m / {b_spec.get('beam_w_m', 0)}x{b_spec.get('beam_h_m', 0)}m"],
        ["Story Heights (m)", str(b_spec.get("story_heights", [])), "Soft-Story Factor", str(b_spec.get("soft_story_factor", 1.0))],
        ["Selected Strategy", str(winning_run.get("label", "—")), "Source IFC", str(winning_run.get("source_ifc_path") or "Parametric Archetype")],
    ]
    meta_tbl = Table(meta_rows, colWidths=[1.35 * inch, 2.35 * inch, 1.5 * inch, 2.0 * inch])
    meta_tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("BACKGROUND", (0, 0), (0, -1), SURFACE_LIGHT),
                ("BACKGROUND", (2, 0), (2, -1), SURFACE_LIGHT),
                ("TEXTCOLOR", (0, 0), (-1, -1), SLATE_INK),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                ("PADDING", (0, 0), (-1, -1), 4.5),
            ]
        )
    )
    story.append(meta_tbl)
    story.append(Spacer(1, 6))

    # Before vs After Table
    story.append(Paragraph("2. NONLINEAR SEISMIC PERFORMANCE COMPARISON (BEFORE vs. AFTER)", section_hdr))

    def _fmt_num(d: dict[str, Any], key: str, suffix: str = "", prec: int = 2) -> str:
        if not d or key not in d or d[key] is None:
            return "—"
        return f"{float(d[key]):.{prec}f}{suffix}"

    comp_rows = [
        ["Engineering Metric", "Unretrofitted Baseline", "Winning Retrofit", "Delta / Status"],
        ["Fundamental Period T1 (s)", _fmt_num(base_sum, "T1_sec", " s", 3), _fmt_num(win_sum, "T1_sec", " s", 3), "Modal Stiffening"],
        [
            "Peak Interstory Drift (%)",
            _fmt_num(base_sum, "max_drift_pct", "%"),
            _fmt_num(win_sum, "max_drift_pct", "%"),
            f"-{float(base_sum.get('max_drift_pct', 0)) - float(win_sum.get('max_drift_pct', 0)):.2f}%" if base_sum else ("PASS" if passes else "FAIL"),
        ],
        [
            "Max Drift X / Y (%)",
            f"{max((base_sum.get('story_drifts_x_pct') or {1: 0}).values()):.2f}% / {max((base_sum.get('story_drifts_y_pct') or {1: 0}).values()):.2f}%" if base_sum else "—",
            f"{max((win_sum.get('story_drifts_x_pct') or {1: 0}).values()):.2f}% / {max((win_sum.get('story_drifts_y_pct') or {1: 0}).values()):.2f}%",
            "Bi-Directional 100/30",
        ],
        ["Peak Base Shear (kN)", _fmt_num(base_sum, "peak_base_shear_kn", " kN", 1), _fmt_num(win_sum, "peak_base_shear_kn", " kN", 1), "Foundation Demand"],
        ["Torsional Irregularity Ratio", _fmt_num(base_sum, "max_torsion_ratio", "", 3), _fmt_num(win_sum, "max_torsion_ratio", "", 3), "Regular" if float(win_sum.get("max_torsion_ratio", 1.0)) <= 1.2 else "Irregular (>1.20)"],
        ["Plastic Hinges (Count)", str(base_sum.get("plastic_hinges_total", "—")), str(win_sum.get("plastic_hinges_total", "—")), "Inelastic Hinges"],
        ["Estimated Retrofit Cost ($)", "$0.00", f"${float(win_sum.get('estimated_retrofit_cost_usd', 0)):,.2f}", "BOQ Total"],
        ["Embodied Carbon (kg CO2e)", "0.0", f"{float(win_sum.get('embodied_carbon_kg_co2e', 0)):,.1f}", "Cradle-to-Gate"],
    ]
    comp_tbl = Table(comp_rows, colWidths=[2.1 * inch, 1.7 * inch, 1.7 * inch, 1.7 * inch])
    comp_tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, SURFACE_LIGHT]),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                ("PADDING", (0, 0), (-1, -1), 4.5),
            ]
        )
    )
    story.append(comp_tbl)
    story.append(Spacer(1, 8))
    story.append(_build_story_drift_chart(base_sum if baseline_run else None, win_sum))

    # Page 2: BOQ, Red-Team Stress-Test Matrix, and Hysteresis Plot
    story.append(PageBreak())
    story.append(Paragraph("3. ITEMIZED BILL OF QUANTITIES (BOQ) &amp; EMBODIED CARBON", section_hdr))
    boq = winning_run.get("boq") or win_sum.get("boq") or {}
    steel_kg = float(boq.get("steel_kg", win_sum.get("retrofit_steel_mass_kg", 0.0)))
    steel_cost = float(boq.get("steel_cost_usd", steel_kg * 4.5))
    damper_units = int(boq.get("damper_units", win_sum.get("damper_count", 0)))
    damper_cost = float(boq.get("damper_cost_usd", damper_units * 3600.0))
    jacket_m3 = float(boq.get("jacket_concrete_m3", win_sum.get("jacket_concrete_m3", 0.0)))
    jacket_cost = float(boq.get("jacket_cost_usd", jacket_m3 * 680.0))
    total_cost = float(boq.get("total_cost_usd", win_sum.get("estimated_retrofit_cost_usd", 0.0)))
    carbon = float(boq.get("embodied_carbon_kg_co2e", win_sum.get("embodied_carbon_kg_co2e", 0.0)))

    boq_rows = [
        ["Retrofit Technology", "Quantity", "Unit Rate", "Subtotal (USD)", "Embodied Carbon"],
        ["Steel Concentric Braces (Fy 345 MPa)", f"{steel_kg:,.2f} kg", "$4.50 / kg", f"${steel_cost:,.2f}", f"{steel_kg * 1.85:,.1f} kg CO2e"],
        ["Viscous Fluid Dampers (Maxwell)", f"{damper_units} unit(s)", "$3,600.00 / unit", f"${damper_cost:,.2f}", f"{damper_units * 420.0:,.1f} kg CO2e"],
        ["RC Column Jacketing (32 MPa Confined)", f"{jacket_m3:.3f} m3", "$680.00 / m3", f"${jacket_cost:,.2f}", f"{jacket_m3 * 360.0:,.1f} kg CO2e"],
        ["TOTAL RETROFIT PACKAGE", "—", "—", f"${total_cost:,.2f}", f"{carbon:,.1f} kg CO2e"],
    ]
    boq_tbl = Table(boq_rows, colWidths=[2.3 * inch, 1.15 * inch, 1.2 * inch, 1.25 * inch, 1.3 * inch])
    boq_tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("BACKGROUND", (0, -1), (-1, -1), SURFACE_LIGHT),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                ("PADDING", (0, 0), (-1, -1), 4.5),
            ]
        )
    )
    story.append(boq_tbl)
    story.append(Spacer(1, 8))

    # Red-Team Stress-Test Matrix
    story.append(Paragraph("4. ADVERSARIAL RED-TEAM 4-SCENARIO STRESS-TEST MATRIX", section_hdr))
    rt_report = winning_run.get("red_team_report")
    if not rt_report:
        for r in session_runs:
            if r.get("red_team_report"):
                rt_report = r["red_team_report"]
                break

    if rt_report and rt_report.get("scenarios"):
        rt_rows = [["Stress Scenario", "Max Drift (%)", "Torsion Ratio", "Peak Base Shear (kN)", "Verdict"]]
        for sc in rt_report["scenarios"]:
            rt_rows.append(
                [
                    str(sc["name"]),
                    f"{float(sc['max_drift_pct']):.2f}%",
                    f"{float(sc['max_torsion_ratio']):.3f}",
                    f"{float(sc['peak_base_shear_kn']):.1f}",
                    "PASS" if sc["passed"] else "FAIL",
                ]
            )
        rt_tbl = Table(rt_rows, colWidths=[2.3 * inch, 1.15 * inch, 1.15 * inch, 1.45 * inch, 1.15 * inch])
        rt_tbl.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, SURFACE_LIGHT]),
                    ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                    ("PADDING", (0, 0), (-1, -1), 4.5),
                ]
            )
        )
        story.append(rt_tbl)
    else:
        story.append(Paragraph("Red-Team multi-hazard stress test was not recorded for this session.", body_sm))

    story.append(Spacer(1, 8))
    story.append(_build_hysteresis_plot(baseline_run, winning_run))

    doc.build(story)
    return str(out_file)
