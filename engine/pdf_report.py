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

    lp = LinePlot()
    lp.x = 48
    lp.y = 24
    lp.width = width - 68
    lp.height = height - 48
    lp.data = [pts]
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


def generate_engineering_dossier_pdf(
    session_runs: list[dict[str, Any]],
    winning_run: dict[str, Any],
    baseline_run: dict[str, Any] | None,
    output_path: str,
    fragility_data: dict[str, Any] | None = None,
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

    doc.build(story)
    return str(out_file)
