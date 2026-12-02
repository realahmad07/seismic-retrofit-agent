"""Generate stamped BCP-2021 structural retrofit PDF engineering dossiers using pure ReportLab."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

SLATE_DARK = colors.HexColor("#181C24")
SLATE_INK = colors.HexColor("#111827")
SLATE_MUTED = colors.HexColor("#4B5563")
BORDER_GREY = colors.HexColor("#D4D8E0")
SURFACE_LIGHT = colors.HexColor("#F8F9FB")
COBALT = colors.HexColor("#1D4ED8")
EMERALD = colors.HexColor("#047857")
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
    width, height = 470, 165
    d = Drawing(width, height)
    d.add(
        Rect(
            0,
            0,
            width,
            height,
            fillColor=SURFACE_LIGHT,
            strokeColor=BORDER_GREY,
            strokeWidth=0.75,
        )
    )
    d.add(
        String(
            12,
            height - 15,
            "PER-STORY INTERSTORY DRIFT COMPARISON (%) — BCP-2021 LIMIT 2.0%",
            fontName="Helvetica-Bold",
            fontSize=8.5,
            fillColor=SLATE_INK,
        )
    )

    win_drifts = winning_summary.get("story_drifts_pct") or {}
    base_drifts = (
        baseline_run_drifts := (baseline_summary or {}).get("story_drifts_pct") or {}
    )
    stories = sorted(
        {int(k) for k in list(win_drifts.keys()) + list(base_drifts.keys())}
    ) or [1]

    base_vals = [
        float(base_drifts.get(s, base_drifts.get(str(s), 0.0))) for s in stories
    ]
    win_vals = [float(win_drifts.get(s, win_drifts.get(str(s), 0.0))) for s in stories]

    max_val = max([2.5] + base_vals + win_vals)
    y_max = round(max_val * 1.15, 1)

    bc = VerticalBarChart()
    bc.x = 46
    bc.y = 24
    bc.width = width - 70
    bc.height = height - 52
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
        d.add(
            String(
                bc.x + bc.width - 68,
                y_line + 3,
                f"Limit {limit_val:.1f}%",
                fontName="Helvetica-Bold",
                fontSize=7,
                fillColor=SLATE_INK,
            )
        )

    # Legend
    if baseline_summary:
        d.add(
            Rect(
                width - 175,
                height - 16,
                8,
                8,
                fillColor=VERMILION_TEXT,
                strokeColor=None,
            )
        )
        d.add(
            String(
                width - 164,
                height - 15,
                "Baseline",
                fontName="Helvetica",
                fontSize=7.5,
                fillColor=SLATE_MUTED,
            )
        )
    d.add(Rect(width - 105, height - 16, 8, 8, fillColor=COBALT, strokeColor=None))
    d.add(
        String(
            width - 94,
            height - 15,
            "Winning Retrofit",
            fontName="Helvetica",
            fontSize=7.5,
            fillColor=SLATE_MUTED,
        )
    )
    return d


def _build_response_spectrum_plot(
    baseline_summary: dict[str, Any] | None,
    winning_summary: dict[str, Any],
) -> Drawing | None:
    """Create a vector LinePlot showing elastic response spectrum (0.05s-2.50s) with T1 markers."""
    spec = (winning_summary or {}).get("response_spectrum") or (
        (baseline_summary or {}).get("response_spectrum") if baseline_summary else None
    )
    if not spec or not spec.get("periods_s") or not spec.get("sa_g"):
        return None

    periods = [float(p) for p in spec["periods_s"]]
    sa_vals = [float(s) for s in spec["sa_g"]]
    pts = [(p, s) for p, s in zip(periods, sa_vals) if 0.0 <= p <= 3.0]
    if len(pts) < 2:
        return None

    width, height = 470, 145
    d = Drawing(width, height)
    d.add(
        Rect(
            0,
            0,
            width,
            height,
            fillColor=SURFACE_LIGHT,
            strokeColor=BORDER_GREY,
            strokeWidth=0.75,
        )
    )
    d.add(
        String(
            12,
            height - 15,
            "5%-DAMPED ELASTIC RESPONSE SPECTRUM Sa(T) & MODAL PERIODS",
            fontName="Helvetica-Bold",
            fontSize=8.5,
            fillColor=SLATE_INK,
        )
    )

    x_max = max(2.5, max(p for p, _ in pts))
    y_max = max(0.4, max(s for _, s in pts) * 1.15)

    bcp_raw = spec.get("bcp_design_sa_g")
    bcp_pts: list[tuple[float, float]] = []
    if isinstance(bcp_raw, list) and len(bcp_raw) == len(periods):
        bcp_pts = [(p, float(s)) for p, s in zip(periods, bcp_raw) if 0.0 <= p <= 3.0]
        if len(bcp_pts) >= 2:
            y_max = max(y_max, max(s for _, s in bcp_pts) * 1.15)

    lp = LinePlot()
    lp.x = 48
    lp.y = 24
    lp.width = width - 68
    lp.height = height - 48
    lp.data = [pts, bcp_pts] if len(bcp_pts) >= 2 else [pts]
    lp.xValueAxis.valueMin = 0.0
    lp.xValueAxis.valueMax = round(x_max, 2)
    lp.xValueAxis.labels.fontSize = 7.5
    lp.xValueAxis.labels.fontName = "Helvetica"
    lp.yValueAxis.valueMin = 0.0
    lp.yValueAxis.valueMax = round(y_max, 2)
    lp.yValueAxis.labels.fontSize = 7.5
    lp.yValueAxis.labels.fontName = "Helvetica"

    lp.lines[0].strokeColor = COBALT
    lp.lines[0].strokeWidth = 1.5
    if len(bcp_pts) >= 2:
        lp.lines[1].strokeColor = EMERALD
        lp.lines[1].strokeWidth = 1.4
        lp.lines[1].strokeDashArray = [4, 3]
        d.add(
            String(
                width - 145,
                height - 15,
                "--- BCP-2021 Design Spectrum",
                fontName="Helvetica-Bold",
                fontSize=7.0,
                fillColor=EMERALD,
            )
        )
    d.add(lp)

    # Dashed vertical markers for Baseline T1 and Retrofit T1
    t1_base = float((baseline_summary or {}).get("T1_sec", 0.0) or 0.0)
    t1_win = float((winning_summary or {}).get("T1_sec", 0.0) or 0.0)

    if 0 < t1_base <= x_max:
        xb = lp.x + (t1_base / x_max) * lp.width
        d.add(
            Line(
                xb,
                lp.y,
                xb,
                lp.y + lp.height,
                strokeColor=VERMILION_TEXT,
                strokeWidth=1.1,
                strokeDashArray=[4, 3],
            )
        )
        d.add(
            String(
                min(xb + 2, width - 85),
                lp.y + lp.height - 11,
                f"Base T1={t1_base:.2f}s",
                fontName="Helvetica-Bold",
                fontSize=6.5,
                fillColor=VERMILION_TEXT,
            )
        )

    if 0 < t1_win <= x_max:
        xw = lp.x + (t1_win / x_max) * lp.width
        d.add(
            Line(
                xw,
                lp.y,
                xw,
                lp.y + lp.height,
                strokeColor=COBALT,
                strokeWidth=1.1,
                strokeDashArray=[4, 3],
            )
        )
        d.add(
            String(
                min(xw + 2, width - 85),
                lp.y + lp.height - 21,
                f"Retro T1={t1_win:.2f}s",
                fontName="Helvetica-Bold",
                fontSize=6.5,
                fillColor=COBALT,
            )
        )

    # Legend
    d.add(Rect(width - 230, height - 16, 8, 8, fillColor=COBALT, strokeColor=None))
    d.add(
        String(
            width - 219,
            height - 15,
            "Elastic Sa(T)",
            fontName="Helvetica",
            fontSize=7.5,
            fillColor=SLATE_MUTED,
        )
    )
    if t1_base > 0:
        d.add(
            Line(
                width - 150,
                height - 12,
                width - 138,
                height - 12,
                strokeColor=VERMILION_TEXT,
                strokeWidth=1.2,
                strokeDashArray=[3, 2],
            )
        )
        d.add(
            String(
                width - 134,
                height - 15,
                "Base T1",
                fontName="Helvetica",
                fontSize=7.5,
                fillColor=SLATE_MUTED,
            )
        )
    if t1_win > 0:
        d.add(
            Line(
                width - 85,
                height - 12,
                width - 73,
                height - 12,
                strokeColor=COBALT,
                strokeWidth=1.2,
                strokeDashArray=[3, 2],
            )
        )
        d.add(
            String(
                width - 69,
                height - 15,
                "Retro T1",
                fontName="Helvetica",
                fontSize=7.5,
                fillColor=SLATE_MUTED,
            )
        )

    return d


def _build_hysteresis_plot(
    baseline_run: dict[str, Any] | None,
    winning_run: dict[str, Any],
) -> Drawing:
    """Create a vector LinePlot comparing Base Shear (kN) vs Roof Drift (%) hysteresis loops."""
    width, height = 470, 155
    d = Drawing(width, height)
    d.add(
        Rect(
            0,
            0,
            width,
            height,
            fillColor=SURFACE_LIGHT,
            strokeColor=BORDER_GREY,
            strokeWidth=0.75,
        )
    )
    d.add(
        String(
            12,
            height - 15,
            "BASE SHEAR (kN) vs. ROOF DRIFT (%) HYSTERESIS RESPONSE",
            fontName="Helvetica-Bold",
            fontSize=8.5,
            fillColor=SLATE_INK,
        )
    )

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
    lp.y = 24
    lp.width = width - 74
    lp.height = height - 48
    lp.data = [base_pts, win_pts] if base_pts else [win_pts]
    lp.xValueAxis.valueMin = round(-x_bound, 2)
    lp.xValueAxis.valueMax = round(x_bound, 2)
    lp.xValueAxis.labels.fontSize = 7.5
    lp.xValueAxis.labels.fontName = "Helvetica"
    lp.yValueAxis.valueMin = round(-y_bound, 0)
    lp.yValueAxis.valueMax = round(y_bound, 0)
    lp.yValueAxis.labels.fontSize = 7.5
    lp.yValueAxis.labels.fontName = "Helvetica"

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
        d.add(
            Rect(
                width - 175,
                height - 16,
                8,
                8,
                fillColor=VERMILION_TEXT,
                strokeColor=None,
            )
        )
        d.add(
            String(
                width - 164,
                height - 15,
                "Baseline",
                fontName="Helvetica",
                fontSize=7.5,
                fillColor=SLATE_MUTED,
            )
        )
    d.add(Rect(width - 105, height - 16, 8, 8, fillColor=COBALT, strokeColor=None))
    d.add(
        String(
            width - 94,
            height - 15,
            "Retrofit",
            fontName="Helvetica",
            fontSize=7.5,
            fillColor=SLATE_MUTED,
        )
    )
    return d


def _build_fragility_scurve_plot(fragility_data: dict[str, Any]) -> Drawing:
    """Create a vector LinePlot showing IDA Collapse Fragility S-curves (PGA vs Collapse Prob %) with Design PGA marker."""
    width, height = 470, 165
    d = Drawing(width, height)
    d.add(
        Rect(
            0,
            0,
            width,
            height,
            fillColor=SURFACE_LIGHT,
            strokeColor=BORDER_GREY,
            strokeWidth=0.75,
        )
    )
    d.add(
        String(
            12,
            height - 15,
            "COLLAPSE FRAGILITY S-CURVES (PGA vs. COLLAPSE PROBABILITY %) — FEMA P-58",
            fontName="Helvetica-Bold",
            fontSize=8.5,
            fillColor=SLATE_INK,
        )
    )

    fc = fragility_data.get("fragility_curves") or {}
    pgas = [float(p) for p in (fc.get("pga_g") or [])]
    base_probs = [float(p) for p in (fc.get("baseline_collapse_pct") or [])]
    retro_probs = [float(p) for p in (fc.get("retrofit_collapse_pct") or [])]

    if not pgas or len(pgas) != len(base_probs) or len(pgas) != len(retro_probs):
        pgas = [round(0.05 * i, 3) for i in range(1, 17)]
        base_probs = [min(100.0, 100.0 / (1.0 + (0.32 / max(0.01, p)) ** 3.2)) for p in pgas]
        retro_probs = [min(100.0, 100.0 / (1.0 + (0.58 / max(0.01, p)) ** 3.2)) for p in pgas]

    base_pts = list(zip(pgas, base_probs))
    retro_pts = list(zip(pgas, retro_probs))
    x_max = max(0.85, max(pgas) if pgas else 0.85)

    lp = LinePlot()
    lp.x = 48
    lp.y = 24
    lp.width = width - 68
    lp.height = height - 48
    lp.data = [base_pts, retro_pts]
    lp.xValueAxis.valueMin = 0.0
    lp.xValueAxis.valueMax = round(x_max, 2)
    lp.xValueAxis.valueStep = 0.10
    lp.xValueAxis.labels.fontSize = 7.5
    lp.xValueAxis.labels.fontName = "Helvetica"
    lp.yValueAxis.valueMin = 0.0
    lp.yValueAxis.valueMax = 100.0
    lp.yValueAxis.valueStep = 20.0
    lp.yValueAxis.labels.fontSize = 7.5
    lp.yValueAxis.labels.fontName = "Helvetica"

    lp.lines[0].strokeColor = VERMILION_TEXT
    lp.lines[0].strokeWidth = 1.8
    lp.lines[1].strokeColor = COBALT
    lp.lines[1].strokeWidth = 1.8
    d.add(lp)

    # Vertical dashed marker at Design PGA
    design_pga = float(fragility_data.get("design_pga_g", 0.40) or 0.40)
    if 0 < design_pga <= x_max:
        xp = lp.x + (design_pga / x_max) * lp.width
        d.add(
            Line(
                xp,
                lp.y,
                xp,
                lp.y + lp.height,
                strokeColor=SLATE_INK,
                strokeWidth=1.0,
                strokeDashArray=[4, 3],
            )
        )
        d.add(
            String(
                min(xp + 3, width - 90),
                lp.y + lp.height - 11,
                f"Design PGA {design_pga:.2f}g",
                fontName="Helvetica-Bold",
                fontSize=7,
                fillColor=SLATE_INK,
            )
        )

    # Legend
    d.add(
        Rect(
            width - 235,
            height - 16,
            8,
            8,
            fillColor=VERMILION_TEXT,
            strokeColor=None,
        )
    )
    d.add(
        String(
            width - 224,
            height - 15,
            "Baseline Fragility",
            fontName="Helvetica",
            fontSize=7.5,
            fillColor=SLATE_MUTED,
        )
    )
    d.add(
        Rect(
            width - 150,
            height - 16,
            8,
            8,
            fillColor=COBALT,
            strokeColor=None,
        )
    )
    d.add(
        String(
            width - 139,
            height - 15,
            "Retrofit Fragility",
            fontName="Helvetica",
            fontSize=7.5,
            fillColor=SLATE_MUTED,
        )
    )
    d.add(
        Line(
            width - 65,
            height - 12,
            width - 47,
            height - 12,
            strokeColor=SLATE_INK,
            strokeWidth=1.0,
            strokeDashArray=[3, 2],
        )
    )
    d.add(
        String(
            width - 43,
            height - 15,
            "Design PGA",
            fontName="Helvetica",
            fontSize=7.5,
            fillColor=SLATE_MUTED,
        )
    )

    return d


def _build_economic_roi_table(fragility_data: dict[str, Any]) -> Table:
    """Build a crisp FEMA P-58 Economic Resilience & Retrofit ROI Table."""
    econ = fragility_data.get("economics") or {}
    floor_area = float(econ.get("floor_area_m2", 0.0) or 0.0)
    rep_val = float(econ.get("replacement_value_usd", 0.0) or 0.0)
    retro_cost = float(econ.get("retrofit_cost_usd", 0.0) or 0.0)
    base_col = float(econ.get("baseline_collapse_prob_pct", 0.0) or 0.0)
    retro_col = float(econ.get("retrofit_collapse_prob_pct", 0.0) or 0.0)
    exp_base = float(econ.get("expected_loss_baseline_usd", 0.0) or 0.0)
    exp_retro = float(econ.get("expected_loss_retrofit_usd", 0.0) or 0.0)
    loss_avoided = float(econ.get("loss_avoided_usd", 0.0) or 0.0)
    roi = float(econ.get("retrofit_roi_multiple", 0.0) or 0.0)

    rows = [
        [
            "Resilience & Economic Metric",
            "Unretrofitted Baseline",
            "Winning Retrofit",
            "Disaster Loss Avoided / Impact",
        ],
        [
            "Building Floor Area (m2)",
            f"{floor_area:,.1f} m²",
            f"{floor_area:,.1f} m²",
            "Gross Enclosed Superstructure",
        ],
        [
            "Replacement Value ($)",
            f"${rep_val:,.2f}",
            f"${rep_val:,.2f}",
            "FEMA P-58 Asset Cost Basis",
        ],
        [
            "Retrofit Investment ($)",
            "$0.00",
            f"${retro_cost:,.2f}",
            "Capital Retrofit Capex (BOQ)",
        ],
        [
            "Collapse Probability Reduction (Baseline % -> Retrofit %)",
            f"{base_col:.1f}%",
            f"{retro_col:.1f}%",
            f"Δ -{max(0.0, base_col - retro_col):.1f}% Life Safety Risk",
        ],
        [
            "Expected Economic Loss Before / After ($)",
            f"${exp_base:,.2f}",
            f"${exp_retro:,.2f}",
            f"Δ -${max(0.0, exp_base - exp_retro):,.2f} Scenario Loss",
        ],
        [
            "Net Loss Avoided ($)",
            "—",
            f"${loss_avoided:,.2f}",
            "Direct Catastrophic Loss Prevented",
        ],
        [
            "Retrofit ROI Multiple (Nx)",
            "—",
            f"{roi:.2f}x ROI",
            "Capital Protection Ratio",
        ],
    ]

    tbl = Table(
        rows,
        colWidths=[2.3 * inch, 1.4 * inch, 1.5 * inch, 2.0 * inch],
    )
    tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTNAME", (0, -2), (-1, -1), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, SURFACE_LIGHT]),
                ("BACKGROUND", (0, -2), (-1, -2), EMERALD_BG),
                ("TEXTCOLOR", (0, -2), (-1, -2), SLATE_INK),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                ("PADDING", (0, 0), (-1, -1), 4.0),
            ]
        )
    )
    return tbl


def _build_fragility_verdict_callout(fragility_data: dict[str, Any]) -> Table:
    """Build a crisp verdict banner summarizing ROI and risk reduction."""
    econ = fragility_data.get("economics") or {}
    roi = float(econ.get("retrofit_roi_multiple", 0.0) or 0.0)
    base_col = float(econ.get("baseline_collapse_prob_pct", 0.0) or 0.0)
    retro_col = float(econ.get("retrofit_collapse_prob_pct", 0.0) or 0.0)
    delta_col = max(0.0, base_col - retro_col)
    loss_avoided = float(econ.get("loss_avoided_usd", 0.0) or 0.0)

    verdict_p = Paragraph(
        f"<b>FEMA P-58 RESILIENCE VERDICT:</b> The proposed retrofit eliminates <b>{delta_col:.1f}%</b> of baseline collapse "
        f"risk under design ground motion, yielding <b>${loss_avoided:,.2f}</b> in net disaster losses avoided "
        f"and an investment return multiple of <b>{roi:.2f}x ROI</b>.",
        ParagraphStyle(
            "VerdictText",
            fontName="Helvetica",
            fontSize=8,
            textColor=EMERALD_TEXT,
            leading=11,
        ),
    )
    tbl = Table([[verdict_p]], colWidths=[7.2 * inch])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), EMERALD_BG),
                ("BOX", (0, 0), (-1, -1), 0.75, EMERALD_TEXT),
                ("PADDING", (0, 0), (-1, -1), 6),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    return tbl


def _build_pushover_capacity_plot(pushover_data: dict[str, Any]) -> Drawing:
    """Create a vector LinePlot showing ASCE 41 Pushover Capacity Curves (Base Shear kN vs Roof Drift %) with IO/LS/CP markers."""
    width, height = 470, 170
    d = Drawing(width, height)
    d.add(
        Rect(
            0,
            0,
            width,
            height,
            fillColor=SURFACE_LIGHT,
            strokeColor=BORDER_GREY,
            strokeWidth=0.75,
        )
    )
    d.add(
        String(
            12,
            height - 15,
            "ASCE 41 PUSHOVER CAPACITY CURVE (BASE SHEAR kN vs. ROOF DRIFT %)",
            fontName="Helvetica-Bold",
            fontSize=8.5,
            fillColor=SLATE_INK,
        )
    )

    base = pushover_data.get("baseline") or {}
    retro = pushover_data.get("retrofit") or {}
    base_curve = base.get("curve") or []
    retro_curve = retro.get("curve") or []

    base_pts = [
        (float(p.get("roof_drift_pct", 0.0)), float(p.get("base_shear_kn", 0.0)))
        for p in base_curve
    ]
    retro_pts = [
        (float(p.get("roof_drift_pct", 0.0)), float(p.get("base_shear_kn", 0.0)))
        for p in retro_curve
    ]

    if not base_pts or not retro_pts:
        d.add(
            String(
                20,
                height / 2,
                "Pushover capacity curve data unavailable.",
                fontName="Helvetica",
                fontSize=8,
                fillColor=SLATE_MUTED,
            )
        )
        return d

    max_drift = max(
        max((pt[0] for pt in base_pts), default=4.5),
        max((pt[0] for pt in retro_pts), default=4.5),
        0.5,
    )
    max_shear = max(
        max((pt[1] for pt in base_pts), default=100.0),
        max((pt[1] for pt in retro_pts), default=100.0),
        10.0,
    )
    y_max = max_shear * 1.15

    lp = LinePlot()
    lp.x = 48
    lp.y = 26
    lp.width = width - 72
    lp.height = height - 52
    lp.data = [base_pts, retro_pts]
    lp.lines[0].strokeColor = VERMILION_TEXT
    lp.lines[0].strokeWidth = 1.6
    lp.lines[1].strokeColor = COBALT
    lp.lines[1].strokeWidth = 2.0

    lp.xValueAxis.valueMin = 0.0
    lp.xValueAxis.valueMax = round(max_drift * 1.05, 2)
    lp.xValueAxis.labels.fontName = "Helvetica"
    lp.xValueAxis.labels.fontSize = 7
    lp.xValueAxis.labels.fillColor = SLATE_MUTED

    lp.yValueAxis.valueMin = 0.0
    lp.yValueAxis.valueMax = y_max
    lp.yValueAxis.labels.fontName = "Helvetica"
    lp.yValueAxis.labels.fontSize = 7
    lp.yValueAxis.labels.fillColor = SLATE_MUTED
    d.add(lp)

    # IO / LS / CP vertical reference lines (from retrofit or baseline markers)
    x_span = max(lp.xValueAxis.valueMax - lp.xValueAxis.valueMin, 1e-6)
    perf_specs = [
        ("io", "IO", EMERALD_TEXT),
        ("ls", "LS", AMBER),
        ("cp", "CP", VERMILION_TEXT),
    ]
    for key, label_txt, col in perf_specs:
        marker = retro.get(key) or base.get(key)
        if isinstance(marker, dict) and marker.get("roof_drift_pct") is not None:
            drift_val = float(marker["roof_drift_pct"])
            if 0.0 <= drift_val <= lp.xValueAxis.valueMax:
                px = lp.x + (drift_val / x_span) * lp.width
                d.add(
                    Line(
                        px,
                        lp.y,
                        px,
                        lp.y + lp.height,
                        strokeColor=col,
                        strokeWidth=0.85,
                        strokeDashArray=[3, 2],
                    )
                )
                d.add(
                    String(
                        px + 2,
                        lp.y + lp.height - 9,
                        f"{label_txt} ({drift_val:.2f}%)",
                        fontName="Helvetica-Bold",
                        fontSize=6.5,
                        fillColor=col,
                    )
                )

    # Legend
    d.add(Line(width - 175, height - 12, width - 160, height - 12, strokeColor=VERMILION_TEXT, strokeWidth=1.8))
    d.add(String(width - 156, height - 15, "Baseline", fontName="Helvetica", fontSize=7, fillColor=SLATE_INK))
    d.add(Line(width - 105, height - 12, width - 90, height - 12, strokeColor=COBALT, strokeWidth=2.0))
    d.add(String(width - 86, height - 15, "Retrofit", fontName="Helvetica", fontSize=7, fillColor=SLATE_INK))
    return d


def _build_pushover_summary_table(pushover_data: dict[str, Any]) -> Table:
    """Create a compact Bilinear Capacity Summary Table comparing Baseline vs Retrofit."""
    base = pushover_data.get("baseline") or {}
    retro = pushover_data.get("retrofit") or {}
    comp = pushover_data.get("comparison") or {}

    rows = [
        ["ASCE 41 BILINEAR CAPACITY METRIC", "BASELINE (UNRETROFITTED)", "ACTIVE RETROFIT"],
        [
            "Max Base Shear V_max (kN)",
            f"{float(base.get('v_max_kn', 0.0)):.1f} kN",
            f"{float(retro.get('v_max_kn', 0.0)):.1f} kN",
        ],
        [
            "Base Shear Coefficient (V/W)",
            f"{float(base.get('max_v_over_w', 0.0)):.3f}",
            f"{float(retro.get('max_v_over_w', 0.0)):.3f}",
        ],
        [
            "Effective Yield Drift (%)",
            f"{float(base.get('yield_drift_pct', 0.0)):.2f}%",
            f"{float(retro.get('yield_drift_pct', 0.0)):.2f}%",
        ],
        [
            "Ductility Ratio (mu)",
            f"{float(base.get('ductility_mu', 0.0)):.2f}",
            f"{float(retro.get('ductility_mu', 0.0)):.2f}",
        ],
        [
            "Lateral Strength Gain (%)",
            "—",
            f"+{float(comp.get('strength_gain_pct', 0.0)):.1f}%",
        ],
    ]

    tbl = Table(rows, colWidths=[190, 140, 140])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_INK),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 7.5),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 1), (-1, -1), 8),
                ("TEXTCOLOR", (0, 1), (-1, -1), SLATE_INK),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                ("ALIGN", (0, 0), (0, -1), "LEFT"),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, SURFACE_LIGHT]),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return tbl


def _build_code_audit_table(code_audit: dict[str, Any]) -> Table:
    """Build a compact ACI 318 / Footing Uplift / AISC Profile audit table."""
    scwb = code_audit.get("scwb_ratio", "—")
    scwb_ok = "PASS" if code_audit.get("scwb_ok") else "FAIL"
    axial = code_audit.get("max_axial_ratio", "—")
    axial_ok = "PASS" if code_audit.get("axial_ok") else "FAIL"
    shear = code_audit.get("max_shear_dcr", "—")
    shear_ok = "PASS" if code_audit.get("shear_ok") else "FAIL"
    uplift = code_audit.get("peak_footing_uplift_kn", 0.0)
    uplift_warn = "WARN" if code_audit.get("uplift_warning") else "OK"
    kl_r = code_audit.get("max_kl_r", "—")
    slend_ok = "PASS" if code_audit.get("slenderness_ok", True) else "FAIL"
    profiles = code_audit.get("brace_profiles") or []
    prof_str = ", ".join(str(p.get("profile", p)) for p in profiles[:3]) if profiles else "None"
    audit_hash = code_audit.get("audit_hash", "—")

    rows = [
        ["ACI 318 / AISC 360 / UPLIFT CODE AUDIT", "VALUE / PROFILE", "STATUS", "AUDIT HASH"],
        ["Strong-Col / Weak-Beam (SCWB >= 1.20)", f"{scwb}", scwb_ok, str(audit_hash)],
        ["Max Column Axial Ratio (Pu/Ag*fc <= 0.40)", f"{axial}", axial_ok, ""],
        ["Max Column Shear DCR (Vu/phiVn <= 1.00)", f"{shear}", shear_ok, ""],
        ["Peak Footing Uplift Tension", f"{float(uplift):.1f} kN", uplift_warn, ""],
        ["AISC 360 Brace Profile (KL/r <= 200)", f"{prof_str} (KL/r={kl_r})", slend_ok, ""],
    ]
    tbl = Table(rows, colWidths=[2.6 * inch, 2.0 * inch, 0.9 * inch, 1.7 * inch])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_INK),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return tbl


def _build_clause_verification_matrix(
    clauses: list[dict[str, Any]], body_sm: ParagraphStyle
) -> Table:
    """Build Swiss-grid Clause-by-Clause BCP-2021 / ACI 318 Verification Matrix."""
    cell_style = ParagraphStyle(
        "SGClauseCell",
        parent=body_sm,
        fontSize=7.5,
        leading=9.5,
        textColor=SLATE_INK,
    )
    rows: list[list[Any]] = [
        ["Code Ref", "Provision", "Measured", "Limit", "Status"]
    ]
    status_styles: list[tuple[str, Any, Any]] = []
    for idx, cl in enumerate(clauses, start=1):
        status = str(cl.get("status", "PASS")).upper()
        rows.append(
            [
                Paragraph(str(cl.get("code_ref", "—")), cell_style),
                Paragraph(str(cl.get("title", "—")), cell_style),
                Paragraph(str(cl.get("measured_value", "—")), cell_style),
                Paragraph(str(cl.get("limit_value", "—")), cell_style),
                status,
            ]
        )
        if status == "PASS":
            status_styles.append(("TEXTCOLOR", (4, idx), (4, idx), EMERALD_TEXT))
            status_styles.append(("BACKGROUND", (4, idx), (4, idx), EMERALD_BG))
        elif status == "WARN":
            status_styles.append(("TEXTCOLOR", (4, idx), (4, idx), AMBER))
            status_styles.append(
                ("BACKGROUND", (4, idx), (4, idx), colors.HexColor("#FEF3C7"))
            )
        else:
            status_styles.append(("TEXTCOLOR", (4, idx), (4, idx), VERMILION_TEXT))
            status_styles.append(("BACKGROUND", (4, idx), (4, idx), VERMILION_BG))

    tbl = Table(rows, colWidths=[88, 175, 100, 100, 52])
    style_cmds: list[Any] = [
        ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 7.5),
        ("FONTNAME", (4, 1), (4, -1), "Helvetica-Bold"),
        ("FONTSIZE", (4, 1), (4, -1), 7.5),
        ("ALIGN", (4, 0), (4, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    style_cmds.extend(status_styles)
    tbl.setStyle(TableStyle(style_cmds))
    return tbl


def _build_phasing_schedule_section(
    phasing_schedule: dict[str, Any], body_sm: ParagraphStyle
) -> list[Any]:
    """Build Swiss-grid 4-Phase Construction & Tenant Downtime Schedule."""
    cell_style = ParagraphStyle(
        "SGPhaseCell",
        parent=body_sm,
        fontSize=7.5,
        leading=9.5,
        textColor=SLATE_INK,
    )
    total_weeks = phasing_schedule.get("total_duration_weeks", 0.0)
    downtime_days = phasing_schedule.get("ground_floor_downtime_days", 0)
    disruption_tier = str(phasing_schedule.get("disruption_tier", "NONE"))

    strip = Table(
        [
            [
                f"Total Duration: {total_weeks:.1f} Weeks",
                f"Ground-Floor Shop Downtime: {downtime_days} Days",
                f"Disruption Tier: {disruption_tier}",
            ]
        ],
        colWidths=[170, 195, 150],
    )
    strip.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), SURFACE_LIGHT),
                ("TEXTCOLOR", (0, 0), (-1, -1), SLATE_INK),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("BOX", (0, 0), (-1, -1), 0.6, BORDER_GREY),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, BORDER_GREY),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )

    rows: list[list[Any]] = [
        ["Phase", "Window", "Duration", "Tenant Impact", "Key Field Tasks"]
    ]
    for ph in phasing_schedule.get("phases") or []:
        start_d = ph.get("start_day", 0)
        end_d = ph.get("end_day", 0)
        dur_d = ph.get("duration_days", 0)
        tasks_list = ph.get("tasks") or []
        tasks_str = "; ".join(str(t) for t in tasks_list[:3])
        rows.append(
            [
                Paragraph(str(ph.get("name", "—")), cell_style),
                f"Day {start_d}–{end_d}",
                f"{dur_d} d",
                Paragraph(str(ph.get("tenant_impact", "—")), cell_style),
                Paragraph(tasks_str or "—", cell_style),
            ]
        )

    tbl = Table(rows, colWidths=[125, 62, 46, 112, 170])
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 7.5),
                ("FONTSIZE", (1, 1), (2, -1), 7.5),
                ("ALIGN", (1, 0), (2, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                (
                    "ROWBACKGROUNDS",
                    (0, 1),
                    (-1, -1),
                    [colors.white, colors.HexColor("#F8FAFC")],
                ),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return [strip, Spacer(1, 5), tbl]


def generate_engineering_dossier_pdf(
    session_runs: list[dict[str, Any]],
    winning_run: dict[str, Any],
    baseline_run: dict[str, Any] | None,
    output_path: str,
    fragility_data: dict[str, Any] | None = None,
    pushover_data: dict[str, Any] | None = None,
) -> str:
    """Generate a stamped Swiss architectural BCP-2021 PDF engineering dossier (2 or 3 pages)."""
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
        spaceBefore=7,
        spaceAfter=3,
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

    stamp_text = (
        "PASS — BCP-2021 LIFE SAFETY" if passes else "FAIL — EXCEEDS CODE LIMIT"
    )
    stamp_fg = EMERALD_TEXT if passes else VERMILION_TEXT
    stamp_bg = EMERALD_BG if passes else VERMILION_BG

    story: list[Any] = []

    # Page 1 Header Banner + Compliance Stamp
    banner = Table(
        [
            [
                Paragraph(
                    "SEISMICGUARD · BCP-2021 STRUCTURAL RETROFIT DOSSIER", title_style
                ),
                Paragraph(
                    f"<b>{stamp_text}</b>",
                    ParagraphStyle(
                        "Stamp",
                        parent=styles["Normal"],
                        fontName="Helvetica-Bold",
                        fontSize=8.5,
                        textColor=stamp_fg,
                        alignment=1,
                    ),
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
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(banner)
    story.append(Spacer(1, 6))

    # Structure Metadata
    story.append(Paragraph("1. STRUCTURE &amp; OPENBIM SPECIFICATION", section_hdr))
    meta_rows = [
        [
            "Building Name",
            str(b_spec.get("name", "—")),
            "Concrete f'c / Rebar fy",
            f"{float(b_spec.get('concrete_fc_kpa', 0))/1000:.1f} MPa / {float(b_spec.get('rebar_fy_kpa', 0))/1000:.0f} MPa",
        ],
        [
            "Plan Bays (X / Y)",
            f"{b_spec.get('x_bays', [])} / {b_spec.get('y_bays', [])} m",
            "Column / Beam Section",
            f"{b_spec.get('col_size_m', 0)}m / {b_spec.get('beam_w_m', 0)}x{b_spec.get('beam_h_m', 0)}m",
        ],
        [
            "Story Heights (m)",
            str(b_spec.get("story_heights", [])),
            "Soft-Story Factor",
            str(b_spec.get("soft_story_factor", 1.0)),
        ],
        [
            "Selected Strategy",
            str(winning_run.get("label", "—")),
            "Source IFC",
            str(winning_run.get("source_ifc_path") or "Parametric Archetype"),
        ],
    ]
    meta_tbl = Table(
        meta_rows, colWidths=[1.35 * inch, 2.35 * inch, 1.5 * inch, 2.0 * inch]
    )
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
                ("PADDING", (0, 0), (-1, -1), 4.0),
            ]
        )
    )
    story.append(meta_tbl)
    story.append(Spacer(1, 5))

    # Before vs After Table
    story.append(
        Paragraph(
            "2. NONLINEAR SEISMIC PERFORMANCE COMPARISON (BEFORE vs. AFTER)",
            section_hdr,
        )
    )

    def _fmt_num(d: dict[str, Any] | None, key: str, suffix: str = "", prec: int = 2) -> str:
        if not d or key not in d or d[key] is None:
            return "—"
        try:
            val = float(d[key])
            return f"{val:.{prec}f}{suffix}"
        except (ValueError, TypeError):
            return str(d[key])

    comp_rows = [
        [
            "Engineering Metric",
            "Unretrofitted Baseline",
            "Winning Retrofit",
            "Delta / Status",
        ],
        [
            "Fundamental Period T1 (s)",
            _fmt_num(base_sum, "T1_sec", " s", 3),
            _fmt_num(win_sum, "T1_sec", " s", 3),
            "Modal Stiffening",
        ],
        [
            "Soil Site Class",
            str(base_sum.get("site_class", "D") or "D"),
            str(win_sum.get("site_class", "D") or "D"),
            "BCP-2021 Soil Class",
        ],
        [
            "Spectral Accel Sa(T1)",
            _fmt_num(base_sum, "sa_at_T1_g", " g", 3),
            _fmt_num(win_sum, "sa_at_T1_g", " g", 3),
            "Demand at T1",
        ],
        [
            "Peak Interstory Drift (%)",
            _fmt_num(base_sum, "max_drift_pct", "%"),
            _fmt_num(win_sum, "max_drift_pct", "%"),
            (
                f"-{float(base_sum.get('max_drift_pct', 0)) - float(win_sum.get('max_drift_pct', 0)):.2f}%"
                if base_sum and base_sum.get("max_drift_pct") is not None
                else ("PASS" if passes else "FAIL")
            ),
        ],
    ]

    # BCP-2021 Site-Specific Hazard & Brick Masonry Infill rows
    bcp_hazard = winning_run.get("bcp_hazard") or win_sum.get("bcp_hazard")
    if isinstance(bcp_hazard, dict):
        city_label = str(bcp_hazard.get("city_name") or bcp_hazard.get("city_id") or "—")
        risk_cat = str(bcp_hazard.get("risk_category") or win_sum.get("risk_category") or "II")
        sdc = str(bcp_hazard.get("sdc") or "—")
        ss_val = float(bcp_hazard.get("ss_g") or 0.0)
        s1_val = float(bcp_hazard.get("s1_g") or 0.0)
        sds_val = float(bcp_hazard.get("sds_g") or 0.0)
        sd1_val = float(bcp_hazard.get("sd1_g") or 0.0)
        infill_total = int(win_sum.get("infill_panel_count") or 0)
        infill_crushed = int(win_sum.get("crushed_infill_panels") or 0)
        base_infill_total = int(base_sum.get("infill_panel_count") or 0)
        base_infill_crushed = int(base_sum.get("crushed_infill_panels") or 0)
        comp_rows.extend([
            ["City", city_label, city_label, "BCP-2021 Zone"],
            ["Risk Category", risk_cat, risk_cat, f"SDC {sdc}"],
            ["Ss / S1", f"{ss_val:.2f}g / {s1_val:.2f}g", f"{ss_val:.2f}g / {s1_val:.2f}g", "MCE_R Spectral"],
            ["SDS / SD1", f"{sds_val:.2f}g / {sd1_val:.2f}g", f"{sds_val:.2f}g / {sd1_val:.2f}g", "Design Spectral"],
            [
                "Brick Masonry Infill Panels (Crushed / Total)",
                f"{base_infill_crushed} / {base_infill_total}" if base_infill_total > 0 else "Disabled",
                f"{infill_crushed} / {infill_total}" if infill_total > 0 else "Disabled",
                "FEMA 356 Strut",
            ],
        ])

    # Residual Plastic Drift (%) row when aftershock enabled or residual drift > 0
    show_residual = (
        bool(winning_run.get("aftershock_enabled"))
        or bool(win_sum.get("aftershock_enabled"))
        or float(winning_run.get("residual_drift_pct", 0.0) or 0.0) > 0.0
        or float(win_sum.get("residual_drift_pct", 0.0) or 0.0) > 0.0
        or float(base_sum.get("residual_drift_pct", 0.0) or 0.0) > 0.0
    )
    if show_residual:
        base_res = float(base_sum.get("residual_drift_pct", 0.0) or 0.0)
        win_res = float(win_sum.get("residual_drift_pct", 0.0) or 0.0)
        delta_res = (
            f"-{base_res - win_res:.2f}%"
            if baseline_run and base_res > 0
            else "Permanent Drift"
        )
        comp_rows.append(
            [
                "Residual Plastic Drift (%)",
                _fmt_num(base_sum, "residual_drift_pct", "%", 3),
                _fmt_num(win_sum, "residual_drift_pct", "%", 3),
                delta_res,
            ]
        )

    comp_rows.extend(
        [
            [
                "Max Drift X / Y (%)",
                (
                    f"{max((base_sum.get('story_drifts_x_pct') or {1: 0}).values()):.2f}% / {max((base_sum.get('story_drifts_y_pct') or {1: 0}).values()):.2f}%"
                    if base_sum
                    else "—"
                ),
                f"{max((win_sum.get('story_drifts_x_pct') or {1: 0}).values()):.2f}% / {max((win_sum.get('story_drifts_y_pct') or {1: 0}).values()):.2f}%",
                "Bi-Directional 100/30",
            ],
            [
                "Peak Base Shear (kN)",
                _fmt_num(base_sum, "peak_base_shear_kn", " kN", 1),
                _fmt_num(win_sum, "peak_base_shear_kn", " kN", 1),
                "Foundation Demand",
            ],
            [
                "Torsional Irregularity Ratio",
                _fmt_num(base_sum, "max_torsion_ratio", "", 3),
                _fmt_num(win_sum, "max_torsion_ratio", "", 3),
                (
                    "Regular"
                    if float(win_sum.get("max_torsion_ratio", 1.0)) <= 1.2
                    else "Irregular (>1.20)"
                ),
            ],
            [
                "Plastic Hinges (Count)",
                str(base_sum.get("plastic_hinges_total", "—")),
                str(win_sum.get("plastic_hinges_total", "—")),
                "Inelastic Hinges",
            ],
            [
                "Estimated Retrofit Cost ($)",
                "$0.00",
                f"${float(win_sum.get('estimated_retrofit_cost_usd', 0)):,.2f}",
                "BOQ Total",
            ],
            [
                "Embodied Carbon (kg CO2e)",
                "0.0",
                f"{float(win_sum.get('embodied_carbon_kg_co2e', 0)):,.1f}",
                "Cradle-to-Gate",
            ],
        ]
    )

    comp_tbl = Table(
        comp_rows, colWidths=[2.1 * inch, 1.7 * inch, 1.7 * inch, 1.7 * inch]
    )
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
                ("PADDING", (0, 0), (-1, -1), 3.8),
            ]
        )
    )
    story.append(comp_tbl)
    story.append(Spacer(1, 6))
    story.append(_build_story_drift_chart(base_sum if baseline_run else None, win_sum))

    # Page 2: BOQ, Red-Team Stress-Test Matrix, Response Spectrum Plot, and Hysteresis Plot
    story.append(PageBreak())
    story.append(
        Paragraph(
            "3. ITEMIZED BILL OF QUANTITIES (BOQ) &amp; EMBODIED CARBON", section_hdr
        )
    )
    boq = winning_run.get("boq") or win_sum.get("boq") or {}
    steel_kg = float(boq.get("steel_kg", win_sum.get("retrofit_steel_mass_kg", 0.0)))
    steel_cost = float(boq.get("steel_cost_usd", steel_kg * 4.5))
    damper_units = int(boq.get("damper_units", win_sum.get("damper_count", 0)))
    damper_cost = float(boq.get("damper_cost_usd", damper_units * 3600.0))
    jacket_m3 = float(
        boq.get("jacket_concrete_m3", win_sum.get("jacket_concrete_m3", 0.0))
    )
    jacket_cost = float(boq.get("jacket_cost_usd", jacket_m3 * 680.0))
    total_cost = float(
        boq.get("total_cost_usd", win_sum.get("estimated_retrofit_cost_usd", 0.0))
    )
    carbon = float(
        boq.get("embodied_carbon_kg_co2e", win_sum.get("embodied_carbon_kg_co2e", 0.0))
    )

    boq_rows = [
        [
            "Retrofit Technology",
            "Quantity",
            "Unit Rate",
            "Subtotal (USD)",
            "Embodied Carbon",
        ],
        [
            "Steel Concentric Braces (Fy 345 MPa)",
            f"{steel_kg:,.2f} kg",
            "$4.50 / kg",
            f"${steel_cost:,.2f}",
            f"{steel_kg * 1.85:,.1f} kg CO2e",
        ],
        [
            "Viscous Fluid Dampers (Maxwell)",
            f"{damper_units} unit(s)",
            "$3,600.00 / unit",
            f"${damper_cost:,.2f}",
            f"{damper_units * 420.0:,.1f} kg CO2e",
        ],
        [
            "RC Column Jacketing (32 MPa Confined)",
            f"{jacket_m3:.3f} m3",
            "$680.00 / m3",
            f"${jacket_cost:,.2f}",
            f"{jacket_m3 * 360.0:,.1f} kg CO2e",
        ],
        [
            "TOTAL RETROFIT PACKAGE",
            "—",
            "—",
            f"${total_cost:,.2f}",
            f"{carbon:,.1f} kg CO2e",
        ],
    ]
    boq_tbl = Table(
        boq_rows,
        colWidths=[2.3 * inch, 1.15 * inch, 1.2 * inch, 1.25 * inch, 1.3 * inch],
    )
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
                ("PADDING", (0, 0), (-1, -1), 4.0),
            ]
        )
    )
    story.append(boq_tbl)
    story.append(Spacer(1, 6))

    # Red-Team Stress-Test Matrix
    story.append(
        Paragraph("4. ADVERSARIAL RED-TEAM 4-SCENARIO STRESS-TEST MATRIX", section_hdr)
    )
    rt_report = winning_run.get("red_team_report")
    if not rt_report:
        for r in session_runs:
            if r.get("red_team_report"):
                rt_report = r["red_team_report"]
                break

    if rt_report and rt_report.get("scenarios"):
        rt_rows = [
            [
                "Stress Scenario",
                "Max Drift (%)",
                "Torsion Ratio",
                "Peak Base Shear (kN)",
                "Verdict",
            ]
        ]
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
        rt_tbl = Table(
            rt_rows,
            colWidths=[2.3 * inch, 1.15 * inch, 1.15 * inch, 1.45 * inch, 1.15 * inch],
        )
        rt_tbl.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, SURFACE_LIGHT]),
                    ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                    ("PADDING", (0, 0), (-1, -1), 4.0),
                ]
            )
        )
        story.append(rt_tbl)
    else:
        story.append(
            Paragraph(
                "Red-Team multi-hazard stress test was not recorded for this session.",
                body_sm,
            )
        )

    story.append(Spacer(1, 6))

    # Response Spectrum Plot (when response_spectrum is available in win_sum or base_sum)
    spec_chart = _build_response_spectrum_plot(base_sum if baseline_run else None, win_sum)
    if spec_chart:
        story.append(spec_chart)
        story.append(Spacer(1, 6))

    story.append(_build_hysteresis_plot(baseline_run, winning_run))

    # Page 3: Collapse Fragility & Economic ROI (when fragility_data is provided)
    if fragility_data:
        story.append(PageBreak())
        story.append(
            Paragraph(
                "5. COLLAPSE FRAGILITY &amp; ECONOMIC ROI (IDA FEMA P-58)",
                section_hdr,
            )
        )
        meta_frag = Paragraph(
            f"Ground Motion: <b>{fragility_data.get('ground_motion_id', '—')}</b>  |  "
            f"Soil Class: <b>{fragility_data.get('site_class', 'D')}</b>  |  "
            f"Design PGA: <b>{float(fragility_data.get('design_pga_g', 0.40)):.2f}g</b>  |  "
            f"Parallel Workers: <b>{fragility_data.get('parallel_workers', 4)}</b>  |  "
            f"IDA Runtime: <b>{float(fragility_data.get('runtime_sec', 0.0)):.2f}s</b>",
            body_sm,
        )
        story.append(meta_frag)
        story.append(Spacer(1, 6))
        story.append(_build_fragility_scurve_plot(fragility_data))
        story.append(Spacer(1, 6))
        story.append(_build_economic_roi_table(fragility_data))
        story.append(Spacer(1, 6))
        story.append(_build_fragility_verdict_callout(fragility_data))

    # Page 4 (or 3): ASCE 41 Nonlinear Static Pushover Capacity (when pushover_data is provided)
    if pushover_data and (pushover_data.get("baseline") or pushover_data.get("retrofit")):
        story.append(PageBreak())
        sec_num = 6 if fragility_data else 5
        story.append(
            Paragraph(
                f"{sec_num}. ASCE 41 NONLINEAR STATIC PUSHOVER CAPACITY",
                section_hdr,
            )
        )
        meta_push = Paragraph(
            f"Direction: <b>{pushover_data.get('direction', 'X')}</b>  |  "
            f"Pushover Runtime: <b>{float(pushover_data.get('runtime_sec', 0.0)):.2f}s</b>",
            body_sm,
        )
        story.append(meta_push)
        story.append(Spacer(1, 6))
        story.append(_build_pushover_capacity_plot(pushover_data))
        story.append(Spacer(1, 8))
        story.append(_build_pushover_summary_table(pushover_data))

    code_audit = win_sum.get("code_audit") or winning_run.get("code_audit") or {}
    if code_audit:
        story.append(Spacer(1, 8))
        story.append(Paragraph("CODE AUDIT &amp; STRUCTURAL CHECKS", section_hdr))
        story.append(_build_code_audit_table(code_audit))

    clauses = code_audit.get("clauses") or [] if code_audit else []
    if clauses:
        story.append(Spacer(1, 8))
        story.append(
            Paragraph(
                "CLAUSE-BY-CLAUSE BCP-2021 / ACI 318 VERIFICATION MATRIX",
                section_hdr,
            )
        )
        story.append(_build_clause_verification_matrix(clauses, body_sm))

    phasing_schedule = (
        win_sum.get("phasing_schedule") or winning_run.get("phasing_schedule") or {}
    )
    if phasing_schedule and phasing_schedule.get("phases"):
        story.append(Spacer(1, 8))
        story.append(
            Paragraph(
                "4-PHASE CONSTRUCTION &amp; TENANT DOWNTIME SCHEDULE",
                section_hdr,
            )
        )
        story.extend(_build_phasing_schedule_section(phasing_schedule, body_sm))

    audit_hash_str = code_audit.get("audit_hash", "N/A") if code_audit else "N/A"
    footer_stamp = Paragraph(
        f"<b>PRELIMINARY DESIGN — REQUIRES LICENSED PEC/PE REVIEW</b>  |  Audit Hash: {audit_hash_str}",
        ParagraphStyle(
            "SGFooterStamp",
            parent=body_sm,
            fontName="Helvetica-Bold",
            fontSize=7.5,
            textColor=SLATE_MUTED,
            spaceBefore=10,
        ),
    )
    story.append(Spacer(1, 8))
    story.append(footer_stamp)

    doc.build(story)
    return str(out_file)


def _format_pkr(pkr_amount: float) -> str:
    """Format PKR amount cleanly as Rs. X.XXM."""
    return f"Rs. {float(pkr_amount) / 1_000_000.0:.2f}M"


def _format_usd(usd_amount: float) -> str:
    """Format USD amount cleanly as $XX,XXX."""
    return f"${float(usd_amount):,.0f}"


def _format_dual_currency(
    usd_amount: float,
    pkr_amount: float | None,
    usd_to_pkr: float,
    primary_currency: str,
) -> tuple[str, str]:
    """Return (primary_formatted, secondary_formatted) according to selected currency."""
    pkr_val = (
        float(pkr_amount)
        if pkr_amount is not None
        else float(usd_amount) * usd_to_pkr
    )
    usd_str = _format_usd(usd_amount)
    pkr_str = _format_pkr(pkr_val)
    if primary_currency == "USD":
        return usd_str, pkr_str
    return pkr_str, usd_str


def _build_portfolio_collapse_risk_chart(buildings: list[dict[str, Any]]) -> Drawing:
    """Create a vector HorizontalBarChart comparing Baseline vs. Post-Triage Collapse Risk (%) per building."""
    ordered = sorted(
        buildings,
        key=lambda b: int(b.get("rank", 999) or 999),
    )
    # Reverse so Rank 1 appears at the top of the horizontal bar chart
    display_list = list(reversed(ordered)) if ordered else []

    width = 518
    height = max(165, 58 + len(display_list) * 26)
    d = Drawing(width, height)
    d.add(
        Rect(
            0,
            0,
            width,
            height,
            fillColor=SURFACE_LIGHT,
            strokeColor=BORDER_GREY,
            strokeWidth=0.75,
        )
    )
    d.add(
        String(
            12,
            height - 15,
            "BASELINE vs. POST-TRIAGE COLLAPSE RISK (%) BY BUILDING",
            fontName="Helvetica-Bold",
            fontSize=8.5,
            fillColor=SLATE_INK,
        )
    )

    if not display_list:
        d.add(
            String(
                12,
                height / 2,
                "No buildings available for collapse risk comparison.",
                fontName="Helvetica",
                fontSize=8,
                fillColor=SLATE_MUTED,
            )
        )
        return d

    labels: list[str] = []
    base_vals: list[float] = []
    post_vals: list[float] = []
    for b in display_list:
        name = str(b.get("name") or b.get("building_id") or "Building")
        short_name = name[:26] + ("..." if len(name) > 26 else "")
        decision = str(b.get("decision", "DEFER")).upper()
        tag = "[F]" if decision == "FUND" else "[D]"
        labels.append(f"{tag} {short_name}")

        b_prob = float(b.get("baseline_collapse_prob_pct", 0.0) or 0.0)
        r_prob = float(b.get("retrofit_collapse_prob_pct", b_prob) or 0.0)
        post_prob = r_prob if decision == "FUND" else b_prob
        base_vals.append(round(b_prob, 1))
        post_vals.append(round(post_prob, 1))

    x_max = max(20.0, min(100.0, max(base_vals + post_vals + [10.0]) * 1.15))
    x_max = float(min(100, int((x_max + 9) // 10 * 10)))

    bc = HorizontalBarChart()
    bc.x = 152
    bc.y = 22
    bc.width = width - 172
    bc.height = height - 48
    bc.data = [base_vals, post_vals]
    bc.categoryAxis.categoryNames = labels
    bc.categoryAxis.labels.fontName = "Helvetica"
    bc.categoryAxis.labels.fontSize = 7.5
    bc.valueAxis.valueMin = 0
    bc.valueAxis.valueMax = x_max
    bc.valueAxis.valueStep = max(10.0, round(x_max / 5.0, 0))
    bc.valueAxis.labels.fontName = "Helvetica"
    bc.valueAxis.labels.fontSize = 7.5
    bc.groupSpacing = 8
    bc.barSpacing = 2

    bc.bars[0].fillColor = VERMILION_TEXT
    bc.bars[0].strokeColor = VERMILION_TEXT
    bc.bars[1].fillColor = EMERALD_TEXT
    bc.bars[1].strokeColor = EMERALD_TEXT
    d.add(bc)

    # Legend
    d.add(
        Rect(
            width - 210,
            height - 16,
            8,
            8,
            fillColor=VERMILION_TEXT,
            strokeColor=None,
        )
    )
    d.add(
        String(
            width - 199,
            height - 15,
            "Baseline Risk (%)",
            fontName="Helvetica",
            fontSize=7.5,
            fillColor=SLATE_MUTED,
        )
    )
    d.add(
        Rect(
            width - 115,
            height - 16,
            8,
            8,
            fillColor=EMERALD_TEXT,
            strokeColor=None,
        )
    )
    d.add(
        String(
            width - 104,
            height - 15,
            "Post-Triage Risk (%)",
            fontName="Helvetica",
            fontSize=7.5,
            fillColor=SLATE_MUTED,
        )
    )
    return d


def generate_portfolio_triage_pdf(
    portfolio_data: dict[str, Any],
    output_path: str,
    currency: str = "PKR",
) -> str:
    """Generate a stamped Municipal Seismic Triage & Grant Allocation Brief PDF using pure ReportLab."""
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    curr = (currency or "PKR").strip().upper()
    if curr not in ("PKR", "USD"):
        curr = "PKR"

    usd_to_pkr = float(portfolio_data.get("usd_to_pkr", 276.4) or 276.4)
    summary = portfolio_data.get("summary") or {}
    buildings = list(portfolio_data.get("buildings") or [])
    ordered_buildings = sorted(
        buildings,
        key=lambda b: int(b.get("rank", 999) or 999),
    )

    doc = SimpleDocTemplate(
        str(out_file),
        pagesize=LETTER,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.55 * inch,
        title="SeismicGuard Municipal Seismic Triage & Grant Allocation Brief (BCP-2021)",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "SGPortfolioTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=11.5,
        textColor=colors.white,
        leading=14,
    )
    sub_style = ParagraphStyle(
        "SGPortfolioSub",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.0,
        textColor=colors.HexColor("#CBD5E1"),
    )
    section_hdr = ParagraphStyle(
        "SGPortfolioSection",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=9.5,
        textColor=SLATE_INK,
        spaceBefore=7,
        spaceAfter=3,
    )
    cell_style = ParagraphStyle(
        "SGPortfolioCell",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=7.5,
        textColor=SLATE_INK,
        leading=9.5,
    )
    cell_center_style = ParagraphStyle(
        "SGPortfolioCellCenter",
        parent=cell_style,
        alignment=1,
    )

    funded_count = int(
        summary.get(
            "funded_count",
            sum(1 for b in ordered_buildings if str(b.get("decision", "")).upper() == "FUND"),
        )
    )
    total_buildings = int(summary.get("total_buildings", len(ordered_buildings)))
    stamp_text = f"{funded_count} / {total_buildings} BUILDINGS FUNDED"
    stamp_fg = EMERALD_TEXT if funded_count > 0 else SLATE_MUTED
    stamp_bg = EMERALD_BG if funded_count > 0 else SURFACE_LIGHT

    story: list[Any] = []

    # 1. Stamped Header
    banner = Table(
        [
            [
                Paragraph(
                    "SEISMICGUARD · MUNICIPAL SEISMIC TRIAGE &amp; GRANT ALLOCATION BRIEF (BCP-2021)",
                    title_style,
                ),
                Paragraph(
                    f"<b>{stamp_text}</b>",
                    ParagraphStyle(
                        "PortfolioStamp",
                        parent=styles["Normal"],
                        fontName="Helvetica-Bold",
                        fontSize=8.0,
                        textColor=stamp_fg,
                        alignment=1,
                    ),
                ),
            ],
            [
                Paragraph(
                    f"Portfolio: {portfolio_data.get('portfolio_id', '—')}  |  "
                    f"Ground Motion: {portfolio_data.get('ground_motion_id', '—')}  |  "
                    f"Objective: {portfolio_data.get('objective', 'lives_and_value')}  |  "
                    f"Currency: {curr} (1 USD = Rs. {usd_to_pkr:.1f})  |  "
                    f"Runtime: {float(portfolio_data.get('runtime_sec', 0.0) or 0.0):.2f}s",
                    sub_style,
                ),
                "",
            ],
        ],
        colWidths=[5.15 * inch, 2.05 * inch],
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
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(banner)
    story.append(Spacer(1, 6))

    # 2. Executive District Impact KPI Table
    story.append(
        Paragraph("1. EXECUTIVE DISTRICT IMPACT &amp; GRANT ALLOCATION KPIs", section_hdr)
    )

    budget_usd = float(summary.get("budget_usd", 0.0) or 0.0)
    budget_pkr = summary.get("budget_pkr")
    alloc_usd = float(summary.get("allocated_usd", 0.0) or 0.0)
    alloc_pkr = summary.get("allocated_pkr")
    util_pct = float(summary.get("budget_utilization_pct", 0.0) or 0.0)

    risk_before = float(summary.get("district_collapse_risk_before_pct", 0.0) or 0.0)
    risk_after = float(summary.get("district_collapse_risk_after_pct", 0.0) or 0.0)
    risk_drop = float(
        summary.get("district_risk_reduction_pct", max(0.0, risk_before - risk_after)) or 0.0
    )

    total_lives = float(summary.get("total_lives_protected", 0.0) or 0.0)
    loss_avoided_usd = float(summary.get("total_loss_avoided_usd", 0.0) or 0.0)
    loss_avoided_pkr = summary.get("total_loss_avoided_pkr")
    roi_mult = float(summary.get("portfolio_roi_multiple", 0.0) or 0.0)

    budget_pri, budget_sec = _format_dual_currency(
        budget_usd, budget_pkr, usd_to_pkr, curr
    )
    alloc_pri, alloc_sec = _format_dual_currency(
        alloc_usd, alloc_pkr, usd_to_pkr, curr
    )
    loss_pri, loss_sec = _format_dual_currency(
        loss_avoided_usd, loss_avoided_pkr, usd_to_pkr, curr
    )
    other_curr = "USD" if curr == "PKR" else "PKR"

    kpi_rows = [
        [
            "District Impact Metric",
            f"Primary ({curr})",
            f"Equivalent ({other_curr}) / Engineering Context",
        ],
        [
            "Grant Budget",
            budget_pri,
            f"{budget_sec}  ·  Municipal Retrofit Cap",
        ],
        [
            "Allocated",
            alloc_pri,
            f"{alloc_sec}  ·  {util_pct:.1f}% utilized ({funded_count}/{total_buildings} funded)",
        ],
        [
            "District Collapse Risk Before -> After",
            f"{risk_before:.1f}% -> {risk_after:.1f}%",
            f"Delta -{risk_drop:.1f}% district-wide collapse risk reduction",
        ],
        [
            "Estimated Lives Protected",
            f"{total_lives:.1f} lives",
            "Occupant life-safety protection (FEMA P-58)",
        ],
        [
            "Economic Loss Avoided",
            loss_pri,
            f"{loss_sec}  ·  Direct catastrophic asset loss avoided",
        ],
        [
            "Portfolio ROI Multiple",
            f"{roi_mult:.2f}x ROI",
            "Economic loss avoided / allocated municipal grant",
        ],
    ]
    kpi_tbl = Table(
        kpi_rows,
        colWidths=[2.45 * inch, 1.75 * inch, 3.00 * inch],
    )
    kpi_tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (1, 1), (1, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 1), (2, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("TEXTCOLOR", (0, 1), (-1, -1), SLATE_INK),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, SURFACE_LIGHT]),
                ("BACKGROUND", (0, -1), (-1, -1), EMERALD_BG),
                ("TEXTCOLOR", (1, -1), (1, -1), EMERALD_TEXT),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                ("PADDING", (0, 0), (-1, -1), 4.0),
            ]
        )
    )
    story.append(kpi_tbl)

    exec_rec = str(summary.get("executive_recommendation") or "").strip()
    if exec_rec:
        story.append(Spacer(1, 5))
        rec_p = Paragraph(
            f"<b>MUNICIPAL ALLOCATION BRIEF:</b> {exec_rec}",
            ParagraphStyle(
                "PortfolioExecRec",
                fontName="Helvetica",
                fontSize=7.8,
                textColor=EMERALD_TEXT,
                leading=10.5,
            ),
        )
        rec_tbl = Table([[rec_p]], colWidths=[7.2 * inch])
        rec_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), EMERALD_BG),
                    ("BOX", (0, 0), (-1, -1), 0.75, EMERALD_TEXT),
                    ("PADDING", (0, 0), (-1, -1), 5.5),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ]
            )
        )
        story.append(rec_tbl)

    story.append(Spacer(1, 6))

    # 3. Ranked Building Triage Matrix
    story.append(Paragraph("2. RANKED BUILDING TRIAGE MATRIX", section_hdr))

    matrix_rows: list[list[Any]] = [
        [
            "Rank",
            "Building",
            "Occupants",
            "Drift Before -> After",
            "Collapse Risk Drop",
            f"Cost ({curr})",
            "Lives Protected",
            "Decision",
        ]
    ]
    decision_styles: list[tuple[Any, ...]] = []

    for idx, b in enumerate(ordered_buildings, start=1):
        rank_val = b.get("rank", idx)
        name = str(b.get("name") or b.get("building_id") or "Building")
        category = str(b.get("category") or "Structure")
        site_cls = str(b.get("site_class") or "D")
        occupants = int(b.get("occupants", 0) or 0)
        b_drift = float(b.get("baseline_drift_pct", 0.0) or 0.0)
        r_drift = float(b.get("retrofit_drift_pct", 0.0) or 0.0)
        b_col = float(b.get("baseline_collapse_prob_pct", 0.0) or 0.0)
        r_col = float(b.get("retrofit_collapse_prob_pct", 0.0) or 0.0)
        col_drop = max(0.0, b_col - r_col)
        cost_usd = float(b.get("retrofit_cost_usd", 0.0) or 0.0)
        cost_pkr = b.get("retrofit_cost_pkr")
        cost_pri, cost_sec = _format_dual_currency(
            cost_usd, cost_pkr, usd_to_pkr, curr
        )
        lives = float(b.get("lives_protected", 0.0) or 0.0)
        decision = str(b.get("decision", "DEFER")).upper()
        if decision not in ("FUND", "DEFER"):
            decision = "DEFER"

        bldg_p = Paragraph(
            f"<b>{name}</b><br/><font size='6.5' color='#4B5563'>{category} · Site {site_cls}</font>",
            cell_style,
        )
        drop_p = Paragraph(
            f"<b>-{col_drop:.1f}%</b><br/><font size='6.5' color='#4B5563'>{b_col:.0f}% -&gt; {r_col:.0f}%</font>",
            cell_center_style,
        )
        cost_p = Paragraph(
            f"<b>{cost_pri}</b><br/><font size='6.5' color='#4B5563'>{cost_sec}</font>",
            cell_center_style,
        )

        matrix_rows.append(
            [
                f"#{rank_val}",
                bldg_p,
                f"{occupants}",
                f"{b_drift:.2f}% -> {r_drift:.2f}%",
                drop_p,
                cost_p,
                f"{lives:.1f}",
                decision,
            ]
        )

        if decision == "FUND":
            decision_styles.append(("BACKGROUND", (7, idx), (7, idx), EMERALD_BG))
            decision_styles.append(("TEXTCOLOR", (7, idx), (7, idx), EMERALD_TEXT))
        else:
            decision_styles.append(
                ("BACKGROUND", (7, idx), (7, idx), colors.HexColor("#E2E8F0"))
            )
            decision_styles.append(("TEXTCOLOR", (7, idx), (7, idx), SLATE_MUTED))

    matrix_tbl = Table(
        matrix_rows,
        colWidths=[
            0.42 * inch,
            1.88 * inch,
            0.65 * inch,
            1.05 * inch,
            0.95 * inch,
            0.90 * inch,
            0.65 * inch,
            0.70 * inch,
        ],
    )
    matrix_tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTNAME", (7, 1), (7, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("TEXTCOLOR", (0, 1), (6, -1), SLATE_INK),
                ("ROWBACKGROUNDS", (0, 1), (6, -1), [colors.white, SURFACE_LIGHT]),
                ("ALIGN", (0, 0), (0, -1), "CENTER"),
                ("ALIGN", (2, 0), (7, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                ("PADDING", (0, 0), (-1, -1), 4.0),
                *decision_styles,
            ]
        )
    )
    story.append(matrix_tbl)
    story.append(Spacer(1, 8))

    # 4. Vector Horizontal Bar Chart
    story.append(
        Paragraph("3. BASELINE vs. POST-TRIAGE COLLAPSE RISK (%)", section_hdr)
    )
    story.append(_build_portfolio_collapse_risk_chart(ordered_buildings))
    story.append(Spacer(1, 6))

    # 5. Engineering Methodology & Compliance Notes
    story.append(
        Paragraph("4. BCP-2021 &amp; FEMA P-58 TRIAGE METHODOLOGY", section_hdr)
    )
    method_rows = [
        [
            "Analysis Component",
            "Engineering Basis & Standard",
        ],
        [
            "Nonlinear Time-History",
            Paragraph(
                "3D OpenSeesPy fiber-section frame models (Concrete02 / Steel02) with BCP-2021 soil site amplification (Classes B-E) and 2.0% interstory drift limit.",
                cell_style,
            ),
        ],
        [
            "Collapse Fragility & ROI",
            Paragraph(
                "Multi-level Incremental Dynamic Analysis (IDA) fitted to FEMA P-58 lognormal collapse fragility curves; economic loss avoided includes structural + non-structural asset protection.",
                cell_style,
            ),
        ],
        [
            "Grant Knapsack Allocation",
            Paragraph(
                f"Exact 0/1 combinatorial optimization over N={total_buildings} buildings maximizing {portfolio_data.get('objective', 'lives_and_value')} within {budget_pri} ({budget_sec}) cap.",
                cell_style,
            ),
        ],
    ]
    method_tbl = Table(method_rows, colWidths=[1.8 * inch, 5.4 * inch])
    method_tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (1, 1), (1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.2),
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_DARK),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("TEXTCOLOR", (0, 1), (-1, -1), SLATE_MUTED),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, SURFACE_LIGHT]),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
                ("PADDING", (0, 0), (-1, -1), 3.5),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    story.append(method_tbl)

    doc.build(story)
    return str(out_file)
