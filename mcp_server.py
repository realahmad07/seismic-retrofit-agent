"""SeismicGuard Model Context Protocol (MCP) Server (#17).

Implements JSON-RPC 2.0 MCP protocol (`initialize`, `notifications/initialized`, `ping`,
`tools/list`, `tools/call`) over BOTH:
  - Stdio transport: `python mcp_server.py` (line-delimited JSON-RPC over stdin/stdout)
  - FastAPI HTTP endpoint: `POST /api/mcp` via `handle_mcp_request(payload)`

Exposes 9 core physics & structural engineering tools with full JSON Schemas:
  1. `simulate_building`
  2. `select_ground_motion_suite`
  3. `run_uncertainty_analysis`
  4. `optimize_retrofit`
  5. `query_building_codes`
  6. `evaluate_fema_p58_losses`
  7. `generate_pakistani_boq`
  8. `atc20_safety_tag`
  9. `calibrate_shm_model`
"""

from __future__ import annotations

import json
import sys
from typing import Any, Callable

from engine.archetypes import get_archetype, get_ground_motion
from engine.schemas import BuildingSpec, RetrofitConstraints, RetrofitPlan
from engine.solver import run_simulation

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {
    "name": "seismicguard-mcp",
    "version": "2.0.0",
    "description": "SeismicGuard 3D OpenSeesPy Nonlinear Seismic Engineering & Retrofit MCP Server",
}


def _coerce_building(args: dict[str, Any]) -> BuildingSpec:
    raw = args.get("building_spec")
    if isinstance(raw, BuildingSpec):
        return raw
    if isinstance(raw, dict):
        return BuildingSpec.model_validate(raw)
    arch_id = str(args.get("archetype_id") or "lahore_soft_story_3f")
    return get_archetype(arch_id)


def _normalize_footings(raw_list: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(raw_list, list):
        return out
    for item in raw_list:
        if isinstance(item, dict):
            cleaned = {k: v for k, v in item.items() if k in ("footing_width_m", "footing_depth_m", "micro_piles")}
            out.append(cleaned)
    return out


def _coerce_plan(raw_plan: Any) -> RetrofitPlan | None:
    if raw_plan is None:
        return None
    if isinstance(raw_plan, RetrofitPlan):
        return raw_plan
    if isinstance(raw_plan, dict):
        data = dict(raw_plan)
        if "footing_enlargements" in data:
            data["footing_enlargements"] = _normalize_footings(data["footing_enlargements"])
        return RetrofitPlan.model_validate(data)
    return None


def _resolve_gm(gm_id: str | None):
    key = (gm_id or "muzaffarabad_2005_z4").strip()
    aliases = {
        "muzaffarabad_2005": "muzaffarabad_2005_z4",
        "islamabad_margalla": "islamabad_margalla_z3",
        "quetta_chaman": "quetta_chaman_z4",
    }
    try:
        return get_ground_motion(key)
    except KeyError:
        return get_ground_motion(aliases.get(key, "muzaffarabad_2005_z4"))


# ---------------------------------------------------------------------------
# Tool Implementations
# ---------------------------------------------------------------------------
def _normalize_sim_site_class(site_class: str | None) -> str:
    sc = (site_class or "D").strip().upper()
    return "B" if sc == "A" else sc


def _tool_simulate_building(args: dict[str, Any]) -> dict[str, Any]:
    building = _coerce_building(args)
    gm = _resolve_gm(args.get("ground_motion_id"))
    plan = _coerce_plan(args.get("retrofit_plan"))
    res = run_simulation(
        building,
        gm,
        retrofit_plan=plan,
        bidirectional=bool(args.get("bidirectional", True)),
        site_class=_normalize_sim_site_class(args.get("site_class")),
        aftershock=bool(args.get("aftershock", False)),
        city_id=args.get("city_id"),
        risk_category=str(args.get("risk_category", "II")),
        masonry_infill=bool(args.get("masonry_infill", False)),
        shear_checks_enabled=bool(args.get("shear_checks_enabled", True)),
        ssi_enabled=bool(args.get("ssi_enabled", False)),
        record_telemetry=False,
    )
    out = res.model_dump(exclude={"telemetry"})
    return out


def _tool_select_ground_motion_suite(args: dict[str, Any]) -> dict[str, Any]:
    from engine.record_selection import run_suite_evaluation, select_and_scale_suite

    building = _coerce_building(args)
    city_id = str(args.get("city_id") or "islamabad")
    site_class = str(args.get("site_class") or "D")
    risk_category = str(args.get("risk_category") or "II")
    n_records = int(args.get("n_records", 7))
    if bool(args.get("evaluate", False)):
        plan = _coerce_plan(args.get("retrofit_plan"))
        return run_suite_evaluation(
            building_spec=building,
            retrofit_plan=plan,
            city_id=city_id,
            site_class=site_class,
            risk_category=risk_category,
            n_records=n_records,
            parallel=bool(args.get("parallel", False)),
        )
    return select_and_scale_suite(
        building_spec=building,
        city_id=city_id,
        site_class=site_class,
        risk_category=risk_category,
        n_records=n_records,
        T1_est=args.get("T1_est"),
    )


def _tool_run_uncertainty_analysis(args: dict[str, Any]) -> dict[str, Any]:
    from engine.uncertainty import run_uncertainty_quantification

    building = _coerce_building(args)
    plan = _coerce_plan(args.get("retrofit_plan"))
    return run_uncertainty_quantification(
        building_spec=building,
        ground_motion_id=str(args.get("ground_motion_id") or "muzaffarabad_2005_z4"),
        retrofit_plan=plan,
        n_samples=int(args.get("n_samples", 8)),
        site_class=_normalize_sim_site_class(args.get("site_class")),
        city_id=args.get("city_id"),
        seed=int(args.get("seed", 42)),
        parallel=bool(args.get("parallel", False)),
    )


def _tool_optimize_retrofit(args: dict[str, Any]) -> dict[str, Any]:
    from agent.optimizer import optimize_retrofit_design

    building = _coerce_building(args)
    constraints = RetrofitConstraints(
        forbid_story1_braces=bool(args.get("forbid_story1_braces", False)),
        max_budget_usd=args.get("max_budget_usd"),
        max_base_shear_ratio=args.get("max_base_shear_ratio"),
        target_drift_pct=float(args.get("target_drift_pct", 2.0)),
    )
    return optimize_retrofit_design(
        building_spec=building,
        ground_motion_id=str(args.get("ground_motion_id") or "muzaffarabad_2005_z4"),
        constraints=constraints,
        site_class=_normalize_sim_site_class(args.get("site_class")),
        city_id=args.get("city_id"),
        pop_size=int(args.get("pop_size", 6)),
        generations=int(args.get("generations", 2)),
        seed=int(args.get("seed", 42)),
    )


def _tool_query_building_codes(args: dict[str, Any]) -> dict[str, Any]:
    from agent.code_rag import retrieve_code_clauses

    query = str(args.get("query") or "story drift limit BCP-2021")
    top_k = int(args.get("top_k", 5))
    standard = args.get("standard_filter") or args.get("standard")
    clauses = retrieve_code_clauses(query=query, top_k=top_k, standard_filter=standard)
    return {"query": query, "count": len(clauses), "clauses": clauses}


def _tool_evaluate_fema_p58_losses(args: dict[str, Any]) -> dict[str, Any]:
    from engine.fema_p58 import evaluate_fema_p58

    building = _coerce_building(args)
    gm = _resolve_gm(args.get("ground_motion_id"))
    site_class = _normalize_sim_site_class(args.get("site_class"))
    base_res = args.get("baseline_result")
    if base_res is None:
        base_res = run_simulation(building, gm, site_class=site_class, record_telemetry=False)
    ret_res = args.get("retrofit_result")
    if ret_res is None and args.get("retrofit_plan") is not None:
        plan = _coerce_plan(args.get("retrofit_plan"))
        ret_res = run_simulation(building, gm, retrofit_plan=plan, site_class=site_class, record_telemetry=False)
    return evaluate_fema_p58(
        building_spec=building,
        baseline_result=base_res,
        retrofit_result=ret_res,
        occupancy_type=str(args.get("occupancy_type") or "commercial"),
        pkr_rate=float(args.get("pkr_rate", 278.5)),
    )


def _tool_generate_pakistani_boq(args: dict[str, Any]) -> dict[str, Any]:
    from engine.pk_boq import generate_pakistani_boq

    building = _coerce_building(args)
    plan = _coerce_plan(args.get("retrofit_plan")) or RetrofitPlan()
    return generate_pakistani_boq(
        building_spec=building,
        retrofit_plan=plan,
        simulation_result=args.get("simulation_result"),
        province=str(args.get("province") or "Punjab"),
        pkr_per_usd=float(args.get("pkr_per_usd", 278.5)),
    )


def _tool_atc20_safety_tag(args: dict[str, Any]) -> dict[str, Any]:
    from engine.atc20_vision import evaluate_atc20_inspection

    building = _coerce_building(args) if (args.get("building_spec") or args.get("archetype_id")) else None
    return evaluate_atc20_inspection(
        photo_bytes=None,
        damage_observations=args.get("damage_observations") or {},
        building_spec=building,
        simulation_result=args.get("simulation_result"),
        aftershock_pga_g=float(args.get("aftershock_pga_g", 0.25)),
    )


def _tool_calibrate_shm_model(args: dict[str, Any]) -> dict[str, Any]:
    from engine.shm_calibration import calibrate_building_from_shm, generate_sample_phone_recording

    building = _coerce_building(args)
    target_t1 = args.get("target_T1_s")
    signal_data = args.get("signal_data") or args.get("csv_text")
    if target_t1 is None and signal_data is None:
        sample = generate_sample_phone_recording(
            true_f1_hz=float(args.get("true_f1_hz", 2.35)),
            duration_s=float(args.get("duration_s", 20.0)),
            fs_hz=float(args.get("fs_hz", 100.0)),
        )
        signal_data = sample
    return calibrate_building_from_shm(
        building_spec=building,
        target_T1_s=float(target_t1) if target_t1 is not None else None,
        site_class=_normalize_sim_site_class(args.get("site_class")),
        signal_data=signal_data,
    )


# ---------------------------------------------------------------------------
# MCP Tool Registry with Full JSON Schemas
# ---------------------------------------------------------------------------
MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "simulate_building",
        "description": (
            "Run a 3D nonlinear OpenSeesPy time-history seismic simulation for a building "
            "(by archetype_id or BuildingSpec), with optional multi-tech RetrofitPlan, SSI soil springs, "
            "and ACI 318 / ASCE 41 column shear & beam-column joint checks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "archetype_id": {"type": "string", "default": "lahore_soft_story_3f"},
                "building_spec": {"type": "object", "description": "Optional full BuildingSpec dict"},
                "ground_motion_id": {"type": "string", "default": "muzaffarabad_2005_z4"},
                "retrofit_plan": {"type": "object", "description": "Optional RetrofitPlan dict"},
                "site_class": {"type": "string", "enum": ["B", "C", "D", "E"], "default": "D"},
                "city_id": {"type": "string"},
                "risk_category": {"type": "string", "enum": ["I", "II", "III", "IV"], "default": "II"},
                "aftershock": {"type": "boolean", "default": False},
                "masonry_infill": {"type": "boolean", "default": False},
                "shear_checks_enabled": {"type": "boolean", "default": True},
                "ssi_enabled": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "select_ground_motion_suite",
        "description": (
            "Select and spectrally scale an ASCE 7-22 / BCP-2021 suite of 7-11 ground motions matching "
            "the target design spectrum over [0.2*T1, 2.0*T1] (>= 90% rule), optionally evaluating in OpenSeesPy."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "archetype_id": {"type": "string", "default": "lahore_soft_story_3f"},
                "building_spec": {"type": "object"},
                "retrofit_plan": {"type": "object"},
                "city_id": {"type": "string", "default": "islamabad"},
                "site_class": {"type": "string", "enum": ["B", "C", "D", "E"], "default": "D"},
                "risk_category": {"type": "string", "enum": ["I", "II", "III", "IV"], "default": "II"},
                "n_records": {"type": "integer", "minimum": 7, "maximum": 11, "default": 7},
                "evaluate": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "run_uncertainty_analysis",
        "description": (
            "Run Latin Hypercube / Monte Carlo epistemic & aleatory uncertainty quantification "
            "(f'c, fy, floor mass, stiffness, PGA) returning P16/P50/P84 drifts, exceedance probabilities, "
            "and Sobol/Spearman tornado sensitivity indices."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "archetype_id": {"type": "string", "default": "lahore_soft_story_3f"},
                "building_spec": {"type": "object"},
                "retrofit_plan": {"type": "object"},
                "ground_motion_id": {"type": "string", "default": "muzaffarabad_2005_z4"},
                "n_samples": {"type": "integer", "minimum": 4, "maximum": 200, "default": 8},
                "site_class": {"type": "string", "enum": ["A", "B", "C", "D", "E"], "default": "D"},
                "city_id": {"type": "string"},
                "seed": {"type": "integer", "default": 42},
            },
        },
    },
    {
        "name": "optimize_retrofit",
        "description": (
            "Run NSGA-II + Gaussian Process surrogate-assisted multi-objective retrofit optimization "
            "minimizing cost, interstory drift, and embodied carbon subject to structural constraints."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "archetype_id": {"type": "string", "default": "lahore_soft_story_3f"},
                "building_spec": {"type": "object"},
                "ground_motion_id": {"type": "string", "default": "muzaffarabad_2005_z4"},
                "site_class": {"type": "string", "enum": ["B", "C", "D", "E"], "default": "D"},
                "forbid_story1_braces": {"type": "boolean", "default": False},
                "target_drift_pct": {"type": "number", "default": 2.0},
                "max_budget_usd": {"type": "number"},
                "pop_size": {"type": "integer", "minimum": 4, "maximum": 32, "default": 6},
                "generations": {"type": "integer", "minimum": 1, "maximum": 10, "default": 2},
                "seed": {"type": "integer", "default": 42},
            },
        },
    },
    {
        "name": "query_building_codes",
        "description": (
            "Hybrid BM25 + TF-IDF clause-level retrieval over BCP-2021, ACI 318-19, ASCE 41-17/23, "
            "AISC 341-22, FEMA P-58, and ATC-20 provisions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Engineering or code query"},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
                "standard_filter": {"type": "string", "description": "Optional standard filter e.g. BCP-2021, ACI 318-19"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "evaluate_fema_p58_losses",
        "description": (
            "Compute component-level FEMA P-58 expected repair cost (USD & PKR), EAL, indoor casualties, "
            "and REDi functional recovery downtime days (Baseline vs optional Retrofit)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "archetype_id": {"type": "string", "default": "lahore_soft_story_3f"},
                "building_spec": {"type": "object"},
                "ground_motion_id": {"type": "string", "default": "muzaffarabad_2005_z4"},
                "retrofit_plan": {"type": "object"},
                "occupancy_type": {
                    "type": "string",
                    "enum": ["commercial", "residential", "school", "hospital", "industrial"],
                    "default": "commercial",
                },
                "pkr_rate": {"type": "number", "default": 278.5},
            },
        },
    },
    {
        "name": "generate_pakistani_boq",
        "description": (
            "Generate an itemized Pakistani provincial CSR/MRS 2025-2026 Bill of Quantities in PKR/USD "
            "with PEC licensing category and tender notice for Punjab, KP, Sindh, Balochistan, or Federal PWD."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "archetype_id": {"type": "string", "default": "lahore_soft_story_3f"},
                "building_spec": {"type": "object"},
                "retrofit_plan": {"type": "object"},
                "province": {
                    "type": "string",
                    "enum": ["Punjab", "KP", "Sindh", "Balochistan", "Federal"],
                    "default": "Punjab",
                },
                "pkr_per_usd": {"type": "number", "default": 278.5},
            },
        },
    },
    {
        "name": "atc20_safety_tag",
        "description": (
            "Perform an ATC-20 Post-Earthquake Rapid/Detailed Safety Evaluation returning official "
            "INSPECTED (GREEN), RESTRICTED USE (YELLOW), or UNSAFE (RED) placard, checklist, and urgent actions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "archetype_id": {"type": "string"},
                "building_spec": {"type": "object"},
                "damage_observations": {
                    "type": "object",
                    "properties": {
                        "crack_width_mm": {"type": "number"},
                        "residual_drift_pct": {"type": "number"},
                        "column_spalling": {"type": "boolean"},
                        "rebar_buckling": {"type": "boolean"},
                        "shear_x_cracking": {"type": "boolean"},
                        "settlement_mm": {"type": "number"},
                        "falling_hazard": {"type": "boolean"},
                    },
                },
                "aftershock_pga_g": {"type": "number", "default": 0.25},
            },
        },
    },
    {
        "name": "calibrate_shm_model",
        "description": (
            "Extract modal frequencies (FFT/FDD) from smartphone accelerometer data and calibrate the "
            "OpenSeesPy structural model until |T1_model - T1_measured| / T1_measured < 2%."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "archetype_id": {"type": "string", "default": "lahore_soft_story_3f"},
                "building_spec": {"type": "object"},
                "target_T1_s": {"type": "number", "description": "Measured fundamental period T1 (s)"},
                "csv_text": {"type": "string", "description": "Optional 3-axis accelerometer CSV text"},
                "site_class": {"type": "string", "enum": ["B", "C", "D", "E"], "default": "D"},
            },
        },
    },
]

_TOOL_DISPATCH: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "simulate_building": _tool_simulate_building,
    "select_ground_motion_suite": _tool_select_ground_motion_suite,
    "run_uncertainty_analysis": _tool_run_uncertainty_analysis,
    "optimize_retrofit": _tool_optimize_retrofit,
    "query_building_codes": _tool_query_building_codes,
    "evaluate_fema_p58_losses": _tool_evaluate_fema_p58_losses,
    "generate_pakistani_boq": _tool_generate_pakistani_boq,
    "atc20_safety_tag": _tool_atc20_safety_tag,
    "calibrate_shm_model": _tool_calibrate_shm_model,
}


def list_mcp_tools() -> list[dict[str, Any]]:
    """Return the full list of MCP tool descriptors with JSON schemas."""
    return list(MCP_TOOLS)


def call_mcp_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Invoke a registered SeismicGuard MCP tool directly and return its JSON-serializable dict."""
    fn = _TOOL_DISPATCH.get(name)
    if fn is None:
        raise KeyError(f"Unknown MCP tool '{name}'. Available: {sorted(_TOOL_DISPATCH.keys())}")
    return fn(dict(arguments or {}))


def _rpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def handle_mcp_request(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Process a single JSON-RPC 2.0 MCP request dict and return the JSON-RPC response dict.

    Returns None for JSON-RPC notifications (requests without an `id`).
    """
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _rpc_error(payload.get("id") if isinstance(payload, dict) else None, -32600, "Invalid Request: expected jsonrpc='2.0'.")

    req_id = payload.get("id")
    method = str(payload.get("method") or "")
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        return _rpc_error(req_id, -32602, "Invalid params: expected JSON object.")

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": list_mcp_tools()},
        }

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not tool_name:
            return _rpc_error(req_id, -32602, "Missing required parameter 'name'.")
        if tool_name not in _TOOL_DISPATCH:
            return _rpc_error(req_id, -32601, f"Unknown tool '{tool_name}'.")
        try:
            data = call_mcp_tool(tool_name, arguments)
            text_blob = json.dumps(data, default=str)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": text_blob}],
                    "structuredContent": data,
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                    "isError": True,
                },
            }

    return _rpc_error(req_id, -32601, f"Method '{method}' not found.")


def serve_stdio() -> None:
    """Run line-delimited JSON-RPC 2.0 MCP server over stdin/stdout."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = _rpc_error(None, -32700, f"Parse error: {exc}")
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_mcp_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, default=str) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    serve_stdio()
