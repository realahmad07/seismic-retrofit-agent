"""Construction phasing and tenant disruption schedule for seismic retrofits."""

from __future__ import annotations

import math
from typing import Any


def compute_construction_phasing(
    building_spec: Any,
    retrofit_plan: Any,
    sim_result: Any = None,
) -> dict[str, Any]:
    """Compute a 4-phase construction schedule and tenant disruption estimate."""
    if retrofit_plan is None:
        return {
            "requires_construction": False,
            "total_duration_days": 0,
            "total_duration_weeks": 0.0,
            "ground_floor_downtime_days": 0,
            "estimated_revenue_loss_usd": 0.0,
            "disruption_tier": "NONE",
            "crew_size_peak": 0,
            "phases": [],
        }

    braces = list(getattr(retrofit_plan, "braces", []) or [])
    dampers = list(getattr(retrofit_plan, "dampers", []) or [])
    jackets = list(getattr(retrofit_plan, "jackets", []) or [])
    base_isolation = getattr(retrofit_plan, "base_isolation", None)
    is_isolated = bool(base_isolation is not None and getattr(base_isolation, "enabled", False))

    n_braces = len(braces)
    n_dampers = len(dampers)
    n_jackets = len(jackets)

    if n_braces == 0 and n_dampers == 0 and n_jackets == 0 and not is_isolated:
        return {
            "requires_construction": False,
            "total_duration_days": 0,
            "total_duration_weeks": 0.0,
            "ground_floor_downtime_days": 0,
            "estimated_revenue_loss_usd": 0.0,
            "disruption_tier": "NONE",
            "crew_size_peak": 0,
            "phases": [],
        }

    stories = max(1, int(getattr(building_spec, "stories", 1)))
    x_bays = list(getattr(building_spec, "x_bays", [4.5]))
    y_bays = list(getattr(building_spec, "y_bays", [4.5]))
    floor_area_m2 = sum(x_bays) * sum(y_bays)

    # Phase durations scaled by scope
    p1_days = 5 + (5 if is_isolated else 0) + min(5, stories)
    p2_days = 4 + math.ceil(n_jackets * 1.5) + (8 if is_isolated else 0)
    p3_days = 3 + math.ceil(n_braces * 1.2) + math.ceil(n_dampers * 1.5) + (6 if is_isolated else 0)
    p4_days = 4 + (2 if (n_braces + n_dampers + n_jackets) > 8 else 0)

    d1_start, d1_end = 1, p1_days
    d2_start, d2_end = d1_end + 1, d1_end + p2_days
    d3_start, d3_end = d2_end + 1, d2_end + p3_days
    d4_start, d4_end = d3_end + 1, d3_end + p4_days

    total_days = d4_end
    total_weeks = round(total_days / 7.0, 1)

    p1_tasks = [
        "Install temporary hydraulic/steel shoring props at active bays",
        "Locate and reroute MEP, gas, and electrical conduits",
    ]
    if is_isolated:
        p1_tasks.append("Excavate perimeter moat and install temporary jacking frames")

    p2_tasks = [
        "Chip cover concrete and epoxy-dowel anchor bolts at column bases",
    ]
    if n_jackets > 0:
        p2_tasks.append(f"Erect formwork and pour {n_jackets} RC column jackets")
    if is_isolated:
        p2_tasks.append("Cast reinforced concrete isolator pedestals")

    p3_tasks = []
    if n_braces > 0:
        p3_tasks.append(f"Erect and torque-bolt {n_braces} structural steel braces")
    if n_dampers > 0:
        p3_tasks.append(f"Install and pin {n_dampers} fluid viscous dampers")
    if is_isolated:
        p3_tasks.append("Jack superstructure and seat LRB/FPS isolation bearings")
    if not p3_tasks:
        p3_tasks.append("Install secondary steel collector plates and gusset connections")

    p4_tasks = [
        "Inject non-shrink high-strength grout at baseplates and gussets",
        "Perform ultrasonic/radiographic NDT weld and anchor pull-out tests",
        "Final PEC/PE structural sign-off and remove temporary shoring",
    ]

    p3_kinds: list[str] = []
    if n_braces > 0:
        p3_kinds.append("brace")
    if n_dampers > 0:
        p3_kinds.append("damper")
    if is_isolated:
        p3_kinds.append("isolator")

    phases = [
        {
            "phase_number": 1,
            "name": "Phase 1 — Temporary Shoring & Utility Relocation",
            "start_day": d1_start,
            "end_day": d1_end,
            "duration_days": p1_days,
            "show_shoring": True,
            "active_member_kinds": ["shoring"],
            "tenant_impact": "Partial ground-floor cordoning; utilities intermittent",
            "tasks": p1_tasks,
        },
        {
            "phase_number": 2,
            "name": "Phase 2 — Foundation Pedestals & RC Column Jacketing",
            "start_day": d2_start,
            "end_day": d2_end,
            "duration_days": p2_days,
            "show_shoring": True,
            "active_member_kinds": ["jacket"] if n_jackets > 0 else ["pedestal"],
            "tenant_impact": "Ground-floor bays closed for concrete curing and jacketing",
            "tasks": p2_tasks,
        },
        {
            "phase_number": 3,
            "name": "Phase 3 — Structural Steel Braces, Viscous Dampers & LRB Seating",
            "start_day": d3_start,
            "end_day": d3_end,
            "duration_days": p3_days,
            "show_shoring": is_isolated,
            "active_member_kinds": p3_kinds,
            "tenant_impact": "Localized bay closures during crane/hoist rigging",
            "tasks": p3_tasks,
        },
        {
            "phase_number": 4,
            "name": "Phase 4 — Non-Shrink Grouting, NDT & PEC/PE Sign-Off",
            "start_day": d4_start,
            "end_day": d4_end,
            "duration_days": p4_days,
            "show_shoring": False,
            "active_member_kinds": [],
            "tenant_impact": "Minimal; final inspection and shoring removal",
            "tasks": p4_tasks,
        },
    ]

    ground_floor_downtime_days = p1_days + p2_days + (p3_days if is_isolated else math.ceil(p3_days * 0.4))
    # Revenue loss estimate: ~$1.50 / m2 / day of ground-floor downtime
    estimated_revenue_loss_usd = round(floor_area_m2 * 1.5 * ground_floor_downtime_days, 2)

    if is_isolated or total_days >= 40 or n_jackets >= 8:
        disruption_tier = "HIGH"
    elif total_days >= 22 or (n_braces + n_dampers + n_jackets) >= 6:
        disruption_tier = "MODERATE"
    else:
        disruption_tier = "LOW"

    crew_size_peak = 6 + min(14, (n_braces + n_dampers + n_jackets) // 2 + (4 if is_isolated else 0))

    return {
        "requires_construction": True,
        "total_duration_days": total_days,
        "total_duration_weeks": total_weeks,
        "ground_floor_downtime_days": ground_floor_downtime_days,
        "estimated_revenue_loss_usd": estimated_revenue_loss_usd,
        "disruption_tier": disruption_tier,
        "crew_size_peak": crew_size_peak,
        "phases": phases,
    }
