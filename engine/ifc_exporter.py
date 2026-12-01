"""Bidirectional OpenBIM IFC4 write-back exporter for SeismicGuard retrofitted structures."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.context
import ifcopenshell.api.geometry
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.unit
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import ifcopenshell.validate
import numpy as np

from engine.schemas import BuildingSpec, RetrofitPlan, SimulationResult


def _orthonormal_matrix(
    p1: tuple[float, float, float], p2: tuple[float, float, float]
) -> tuple[np.ndarray, float]:
    """Return a 4x4 placement matrix with origin at p1, local +Z along (p2-p1), and exact segment length."""
    v1 = np.asarray(p1, dtype=float)
    v2 = np.asarray(p2, dtype=float)
    diff = v2 - v1
    length = float(np.linalg.norm(diff))
    if length < 1e-6:
        raise ValueError("Zero-length retrofit member cannot be exported to IFC.")
    z_axis = diff / length
    ref = (
        np.array([0.0, 0.0, 1.0]) if abs(z_axis[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    )
    x_axis = np.cross(ref, z_axis)
    x_axis /= np.linalg.norm(x_axis)
    y_axis = np.cross(z_axis, x_axis)
    y_axis /= np.linalg.norm(y_axis)

    mat = np.eye(4, dtype=float)
    mat[:3, 0] = x_axis
    mat[:3, 1] = y_axis
    mat[:3, 2] = z_axis
    mat[:3, 3] = v1
    return mat, length


def _build_base_ifc_from_spec(spec: BuildingSpec) -> ifcopenshell.file:
    """Create a valid base IFC4 structural frame model matching BuildingSpec."""
    model = ifcopenshell.api.project.create_file(version="IFC4")
    project = ifcopenshell.api.root.create_entity(
        model, ifc_class="IfcProject", name=spec.id or spec.name
    )
    ifcopenshell.api.unit.assign_unit(
        model, length={"is_metric": True, "raw": "METERS"}
    )

    model_ctx = ifcopenshell.api.context.add_context(model, context_type="Model")
    body_ctx = ifcopenshell.api.context.add_context(
        model,
        context_type="Model",
        context_identifier="Body",
        target_view="MODEL_VIEW",
        parent=model_ctx,
    )

    site = ifcopenshell.api.root.create_entity(
        model, ifc_class="IfcSite", name="SeismicGuard Site"
    )
    building = ifcopenshell.api.root.create_entity(
        model, ifc_class="IfcBuilding", name=spec.name
    )
    ifcopenshell.api.aggregate.assign_object(
        model, products=[site], relating_object=project
    )
    ifcopenshell.api.aggregate.assign_object(
        model, products=[building], relating_object=site
    )

    xs = [0.0]
    for dx in spec.x_bays:
        xs.append(xs[-1] + dx)
    ys = [0.0]
    for dy in spec.y_bays:
        ys.append(ys[-1] + dy)
    zs = [0.0]
    for dz in spec.story_heights:
        zs.append(zs[-1] + dz)

    for s_idx, h in enumerate(spec.story_heights, start=1):
        elev = zs[s_idx - 1]
        storey = ifcopenshell.api.root.create_entity(
            model, ifc_class="IfcBuildingStorey", name=f"Storey_{s_idx}"
        )
        storey.Elevation = float(elev)
        ifcopenshell.api.aggregate.assign_object(
            model, products=[storey], relating_object=building
        )
        mat_st = np.eye(4, dtype=float)
        mat_st[2, 3] = elev
        ifcopenshell.api.geometry.edit_object_placement(
            model, product=storey, matrix=mat_st, is_si=True
        )

        for iy, y in enumerate(ys):
            for ix, x in enumerate(xs):
                col = ifcopenshell.api.root.create_entity(
                    model, ifc_class="IfcColumn", name=f"Col_S{s_idx}_X{ix}_Y{iy}"
                )
                prof = model.createIfcRectangleProfileDef(
                    "AREA", "RC_Col", None, spec.col_size_m, spec.col_size_m
                )
                pos = model.createIfcAxis2Placement3D(
                    model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
                    model.createIfcDirection((0.0, 0.0, 1.0)),
                    model.createIfcDirection((1.0, 0.0, 0.0)),
                )
                solid = model.createIfcExtrudedAreaSolid(
                    prof, pos, model.createIfcDirection((0.0, 0.0, 1.0)), float(h)
                )
                rep = model.createIfcShapeRepresentation(
                    body_ctx, "Body", "SweptSolid", [solid]
                )
                col.Representation = model.createIfcProductDefinitionShape(
                    None, None, [rep]
                )
                ifcopenshell.api.spatial.assign_container(
                    model, products=[col], relating_structure=storey
                )
                mat_c = np.eye(4, dtype=float)
                mat_c[:3, 3] = [x, y, elev]
                ifcopenshell.api.geometry.edit_object_placement(
                    model, product=col, matrix=mat_c, is_si=True
                )

    return model


def _get_or_create_body_context(
    model: ifcopenshell.file,
) -> ifcopenshell.entity_instance:
    for ctx in model.by_type("IfcGeometricRepresentationSubContext"):
        if ctx.ContextIdentifier == "Body":
            return ctx
    model_ctx = next(iter(model.by_type("IfcGeometricRepresentationContext")), None)
    if model_ctx is None:
        model_ctx = ifcopenshell.api.context.add_context(model, context_type="Model")
    return ifcopenshell.api.context.add_context(
        model,
        context_type="Model",
        context_identifier="Body",
        target_view="MODEL_VIEW",
        parent=model_ctx,
    )


def _bay_endpoints(
    xs: list[float],
    ys: list[float],
    zs: list[float],
    story: int,
    axis: str,
    bay_index: int,
    grid_line: int,
    pattern: str,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float]]]:
    z0, z1 = zs[story - 1], zs[story]
    if axis == "X":
        x0, x1 = xs[bay_index], xs[bay_index + 1]
        y = ys[grid_line]
        bl, br, tl, tr = (x0, y, z0), (x1, y, z0), (x0, y, z1), (x1, y, z1)
        mid = (0.5 * (x0 + x1), y, z1)
    else:
        y0, y1 = ys[bay_index], ys[bay_index + 1]
        x = xs[grid_line]
        bl, br, tl, tr = (x, y0, z0), (x, y1, z0), (x, y0, z1), (x, y1, z1)
        mid = (x, 0.5 * (y0 + y1), z1)

    if pattern == "DIAGONAL":
        return [(bl, tr)]
    if pattern == "X_BRACE":
        return [(bl, tr), (br, tl)]
    if pattern == "CHEVRON":
        return [(bl, mid), (br, mid)]
    raise ValueError(f"Unsupported pattern '{pattern}'")


def export_retrofitted_ifc(
    building_spec: BuildingSpec,
    retrofit_plan: RetrofitPlan,
    sim_result: SimulationResult,
    output_path: str,
    source_ifc_path: str | None = None,
) -> dict[str, Any]:
    """Write a schema-validated IFC4 model containing steel braces, dampers, column jackets, and audit psets."""
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    if source_ifc_path and Path(source_ifc_path).is_file():
        model = ifcopenshell.open(str(source_ifc_path))
    else:
        model = _build_base_ifc_from_spec(building_spec)

    unit_scale = float(ifcopenshell.util.unit.calculate_unit_scale(model) or 1.0)
    inv_scale = 1.0 / unit_scale
    body_ctx = _get_or_create_body_context(model)

    building = next(iter(model.by_type("IfcBuilding")), None)
    storeys = sorted(
        model.by_type("IfcBuildingStorey"),
        key=lambda st: float(st.Elevation or 0.0),
    )

    xs = [0.0]
    for dx in building_spec.x_bays:
        xs.append(xs[-1] + dx)
    ys = [0.0]
    for dy in building_spec.y_bays:
        ys.append(ys[-1] + dy)
    zs = [0.0]
    for dz in building_spec.story_heights:
        zs.append(zs[-1] + dz)

    def _storey_for(story_num: int) -> ifcopenshell.entity_instance:
        if 1 <= story_num <= len(storeys):
            return storeys[story_num - 1]
        return storeys[-1]

    # 1. Inject Steel Braces as IfcMember (PredefinedType="BRACE")
    added_brace_members = 0
    for b_idx, brace in enumerate(retrofit_plan.braces):
        storey = _storey_for(brace.story)
        segments = _bay_endpoints(
            xs,
            ys,
            zs,
            brace.story,
            brace.axis,
            brace.bay_index,
            brace.grid_line,
            brace.pattern,
        )
        for seg_idx, (p1, p2) in enumerate(segments):
            mat, length_m = _orthonormal_matrix(p1, p2)
            member = ifcopenshell.api.root.create_entity(
                model,
                ifc_class="IfcMember",
                predefined_type="BRACE",
                name=f"SeismicGuard_Brace_S{brace.story}_{b_idx}_{seg_idx}",
            )
            side = max(0.08, math.sqrt(brace.area_cm2 * 1e-4) * 2.0) * inv_scale
            prof = model.createIfcRectangleProfileDef(
                "AREA", f"SteelBrace_{brace.area_cm2:g}cm2", None, side, side
            )
            pos = model.createIfcAxis2Placement3D(
                model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
                model.createIfcDirection((0.0, 0.0, 1.0)),
                model.createIfcDirection((1.0, 0.0, 0.0)),
            )
            solid = model.createIfcExtrudedAreaSolid(
                prof,
                pos,
                model.createIfcDirection((0.0, 0.0, 1.0)),
                length_m * inv_scale,
            )
            rep = model.createIfcShapeRepresentation(
                body_ctx, "Body", "SweptSolid", [solid]
            )
            member.Representation = model.createIfcProductDefinitionShape(
                None, None, [rep]
            )
            ifcopenshell.api.spatial.assign_container(
                model, products=[member], relating_structure=storey
            )
            ifcopenshell.api.geometry.edit_object_placement(
                model, product=member, matrix=mat, is_si=True
            )

            el_pset = ifcopenshell.api.pset.add_pset(
                model, product=member, name="Pset_SeismicGuardElement"
            )
            ifcopenshell.api.pset.edit_pset(
                model,
                pset=el_pset,
                properties={
                    "RetrofitKind": "STEEL_BRACE",
                    "Pattern": brace.pattern,
                    "AreaCm2": float(brace.area_cm2),
                    "Story": int(brace.story),
                },
            )
            added_brace_members += 1

    # 2. Inject Viscous Fluid Dampers as IfcMember (USERDEFINED / VISCOUS_DAMPER)
    added_damper_members = 0
    for d_idx, damper in enumerate(retrofit_plan.dampers):
        storey = _storey_for(damper.story)
        segments = _bay_endpoints(
            xs,
            ys,
            zs,
            damper.story,
            damper.axis,
            damper.bay_index,
            damper.grid_line,
            damper.pattern,
        )
        for seg_idx, (p1, p2) in enumerate(segments):
            mat, length_m = _orthonormal_matrix(p1, p2)
            member = ifcopenshell.api.root.create_entity(
                model,
                ifc_class="IfcMember",
                predefined_type="USERDEFINED",
                name=f"SeismicGuard_Damper_S{damper.story}_{d_idx}_{seg_idx}",
            )
            member.ObjectType = "VISCOUS_DAMPER"
            prof = model.createIfcCircleProfileDef(
                "AREA", "ViscousDamperCylinder", None, 0.09 * inv_scale
            )
            pos = model.createIfcAxis2Placement3D(
                model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
                model.createIfcDirection((0.0, 0.0, 1.0)),
                model.createIfcDirection((1.0, 0.0, 0.0)),
            )
            solid = model.createIfcExtrudedAreaSolid(
                prof,
                pos,
                model.createIfcDirection((0.0, 0.0, 1.0)),
                length_m * inv_scale,
            )
            rep = model.createIfcShapeRepresentation(
                body_ctx, "Body", "SweptSolid", [solid]
            )
            member.Representation = model.createIfcProductDefinitionShape(
                None, None, [rep]
            )
            ifcopenshell.api.spatial.assign_container(
                model, products=[member], relating_structure=storey
            )
            ifcopenshell.api.geometry.edit_object_placement(
                model, product=member, matrix=mat, is_si=True
            )

            el_pset = ifcopenshell.api.pset.add_pset(
                model, product=member, name="Pset_SeismicGuardElement"
            )
            ifcopenshell.api.pset.edit_pset(
                model,
                pset=el_pset,
                properties={
                    "RetrofitKind": "VISCOUS_DAMPER",
                    "DampingCoeffKNsM": float(damper.damping_coeff_kns_m),
                    "Alpha": float(damper.alpha),
                    "StrutStiffnessKNM": float(damper.strut_stiffness_kn_m),
                    "Story": int(damper.story),
                },
            )
            added_damper_members += 1

    # 3. Update Jacketed Columns on target stories (clean up any orphaned old representations)
    jacketed_columns = 0
    jackets_by_story = {j.story: j for j in retrofit_plan.jackets}
    if jackets_by_story:
        replaced_reps: list[ifcopenshell.entity_instance] = []
        for col in model.by_type("IfcColumn"):
            if col.ObjectPlacement is None:
                continue
            mat_c = ifcopenshell.util.placement.get_local_placement(col.ObjectPlacement)
            z_m = float(mat_c[2, 3]) * unit_scale
            nearest_story = min(range(1, len(zs)), key=lambda s: abs(z_m - zs[s - 1]))
            if nearest_story not in jackets_by_story:
                continue
            jspec = jackets_by_story[nearest_story]
            new_dim = (
                building_spec.col_size_m + 2.0 * jspec.added_thickness_m
            ) * inv_scale
            h_col = building_spec.story_heights[nearest_story - 1] * inv_scale

            if col.Representation is not None:
                replaced_reps.append(col.Representation)

            prof = model.createIfcRectangleProfileDef(
                "AREA", f"RC_Jacket_S{nearest_story}", None, new_dim, new_dim
            )
            pos = model.createIfcAxis2Placement3D(
                model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
                model.createIfcDirection((0.0, 0.0, 1.0)),
                model.createIfcDirection((1.0, 0.0, 0.0)),
            )
            solid = model.createIfcExtrudedAreaSolid(
                prof, pos, model.createIfcDirection((0.0, 0.0, 1.0)), h_col
            )
            rep = model.createIfcShapeRepresentation(
                body_ctx, "Body", "SweptSolid", [solid]
            )
            col.Representation = model.createIfcProductDefinitionShape(
                None, None, [rep]
            )
            jacketed_columns += 1

        seen_rep_ids: set[int] = set()
        for old_rep in replaced_reps:
            if old_rep.id() in seen_rep_ids:
                continue
            seen_rep_ids.add(old_rep.id())
            if not model.get_inverse(old_rep):
                model.remove(old_rep)

    # 3B. Inject Base Isolators at every base column footprint
    added_isolators = 0
    base_iso = getattr(retrofit_plan, "base_isolation", None)
    if base_iso is not None and base_iso.enabled:
        iso_height = float(base_iso.isolator_height_m) * inv_scale
        iso_radius = max(0.25, building_spec.col_size_m * 0.75) * inv_scale
        base_storey = storeys[0]
        for ix, x in enumerate(xs):
            for iy, y in enumerate(ys):
                isolator = ifcopenshell.api.root.create_entity(
                    model,
                    ifc_class="IfcVibrationIsolator",
                    name=f"SeismicGuard_Isolator_X{ix}_Y{iy}",
                )
                isolator.ObjectType = "LEAD_RUBBER_ISOLATOR"
                prof = model.createIfcCircleProfileDef(
                    "AREA", f"LRB_{base_iso.bearing_type}", None, iso_radius
                )
                pos = model.createIfcAxis2Placement3D(
                    model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
                    model.createIfcDirection((0.0, 0.0, 1.0)),
                    model.createIfcDirection((1.0, 0.0, 0.0)),
                )
                solid = model.createIfcExtrudedAreaSolid(
                    prof, pos, model.createIfcDirection((0.0, 0.0, 1.0)), iso_height
                )
                rep = model.createIfcShapeRepresentation(
                    body_ctx, "Body", "SweptSolid", [solid]
                )
                isolator.Representation = model.createIfcProductDefinitionShape(
                    None, None, [rep]
                )
                mat_iso = np.eye(4, dtype=float)
                mat_iso[0, 3] = x * inv_scale
                mat_iso[1, 3] = y * inv_scale
                mat_iso[2, 3] = 0.0
                ifcopenshell.api.geometry.edit_object_placement(
                    model, product=isolator, matrix=mat_iso
                )
                ifcopenshell.api.spatial.assign_container(
                    model, relating_structure=base_storey, products=[isolator]
                )
                added_isolators += 1

    # 4. Attach Pset_SeismicGuardRetrofit summary to IfcBuilding
    if building is not None:
        ret_pset = ifcopenshell.api.pset.add_pset(
            model, product=building, name="Pset_SeismicGuardRetrofit"
        )
        jacketed_stories_str = (
            ",".join(str(s) for s in sorted(jackets_by_story.keys()))
            if jackets_by_story
            else "none"
        )
        ifcopenshell.api.pset.edit_pset(
            model,
            pset=ret_pset,
            properties={
                "BCP2021Compliant": bool(sim_result.passes_code),
                "MaxDriftPct": float(sim_result.max_drift_pct),
                "PeakBaseShearKN": float(sim_result.peak_base_shear_kn),
                "MaxTorsionRatio": float(sim_result.max_torsion_ratio),
                "TotalCostUSD": float(sim_result.estimated_retrofit_cost_usd),
                "EmbodiedCarbonKgCO2e": float(sim_result.embodied_carbon_kg_co2e),
                "BraceCount": int(added_brace_members),
                "DamperCount": int(added_damper_members),
                "JacketedStories": jacketed_stories_str,
                "BaseIsolated": bool(added_isolators > 0),
                "IsolatorCount": int(added_isolators),
                "TargetPeriodS": (
                    float(base_iso.target_period_s)
                    if (base_iso is not None and base_iso.enabled)
                    else 0.0
                ),
            },
        )

    model.write(str(out_file))

    # Schema-validate exported IFC4 model
    reopened = ifcopenshell.open(str(out_file))
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(reopened, logger)

    return {
        "output_path": str(out_file),
        "added_brace_members": added_brace_members,
        "added_damper_members": added_damper_members,
        "jacketed_columns": jacketed_columns,
        "added_isolators": added_isolators,
        "validation_errors": len(logger.statements),
        "file_size_bytes": out_file.stat().st_size,
    }
