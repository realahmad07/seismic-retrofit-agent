"""Parse OpenBIM (.ifc) structural models into SeismicGuard BuildingSpec definitions."""

from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any

import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit

from engine.schemas import BuildingSpec


def _cluster_1d(values: list[float], tol: float = 0.15) -> list[float]:
    """Cluster 1D coordinates within tolerance tol (meters) and return sorted centroids."""
    if not values:
        return []
    sorted_vals = sorted(values)
    clusters: list[list[float]] = [[sorted_vals[0]]]
    for val in sorted_vals[1:]:
        current_mean = sum(clusters[-1]) / len(clusters[-1])
        if abs(val - current_mean) <= tol:
            clusters[-1].append(val)
        else:
            clusters.append([val])
    return [round(sum(c) / len(c), 4) for c in clusters]


def _iter_swept_solids(
    entity: ifcopenshell.entity_instance,
) -> list[ifcopenshell.entity_instance]:
    """Extract IfcExtrudedAreaSolid items from an element or its type representation."""
    solids: list[ifcopenshell.entity_instance] = []

    def _collect_from_rep(rep_holder: ifcopenshell.entity_instance | None) -> None:
        if rep_holder is None:
            return
        reps = (
            getattr(rep_holder, "Representations", None)
            or getattr(rep_holder, "RepresentationMaps", None)
            or []
        )
        for rep in reps:
            mapped_rep = getattr(rep, "MappedRepresentation", None)
            target_rep = mapped_rep if mapped_rep is not None else rep
            for item in getattr(target_rep, "Items", None) or []:
                if item.is_a("IfcExtrudedAreaSolid"):
                    solids.append(item)
                elif item.is_a("IfcMappedItem"):
                    src = item.MappingSource
                    if src and src.MappedRepresentation:
                        for sub in src.MappedRepresentation.Items or []:
                            if sub.is_a("IfcExtrudedAreaSolid"):
                                solids.append(sub)

    _collect_from_rep(getattr(entity, "Representation", None))
    if not solids:
        elem_type = ifcopenshell.util.element.get_type(entity)
        if elem_type is not None:
            _collect_from_rep(elem_type)
    return solids


def _extract_profile_dims(
    entity: ifcopenshell.entity_instance,
    unit_scale: float,
) -> tuple[float | None, float | None, float | None]:
    """Extract (dim_1_m, dim_2_m, extrusion_depth_m) from rectangular or I-shape profiles."""
    for solid in _iter_swept_solids(entity):
        profile = getattr(solid, "SweptArea", None)
        depth_raw = getattr(solid, "Depth", None)
        extrusion_m = float(depth_raw) * unit_scale if depth_raw is not None else None
        if profile is None:
            continue
        if profile.is_a("IfcRectangleProfileDef"):
            w = float(profile.XDim) * unit_scale
            h = float(profile.YDim) * unit_scale
            return w, h, extrusion_m
        if profile.is_a("IfcIShapeProfileDef"):
            w = float(profile.OverallWidth) * unit_scale
            h = float(profile.OverallDepth) * unit_scale
            return w, h, extrusion_m
    return None, None, None


def _read_seismicguard_pset(
    ifc_file: ifcopenshell.file,
    warnings: list[str],
) -> tuple[float, float, float]:
    """Read optional Pset_SeismicGuardMaterial from building, project, or model psets."""
    defaults = {
        "ConcreteFcKPa": 21000.0,
        "RebarFyKPa": 415000.0,
        "FloorMassPerNodeT": 15.0,
    }
    found_props: dict[str, Any] = {}

    for bldg in ifc_file.by_type("IfcBuilding"):
        psets = ifcopenshell.util.element.get_psets(bldg)
        if "Pset_SeismicGuardMaterial" in psets:
            found_props.update(psets["Pset_SeismicGuardMaterial"])
            break

    if not found_props:
        for proj in ifc_file.by_type("IfcProject"):
            psets = ifcopenshell.util.element.get_psets(proj)
            if "Pset_SeismicGuardMaterial" in psets:
                found_props.update(psets["Pset_SeismicGuardMaterial"])
                break

    if not found_props:
        for pset in ifc_file.by_type("IfcPropertySet"):
            if pset.Name == "Pset_SeismicGuardMaterial":
                for prop in pset.HasProperties or []:
                    if (
                        prop.is_a("IfcPropertySingleValue")
                        and prop.NominalValue is not None
                    ):
                        found_props[prop.Name] = prop.NominalValue.wrappedValue
                break

    if not found_props:
        warnings.append(
            "Pset_SeismicGuardMaterial not found; using BCP-2021 defaults "
            "(fc=21000 kPa, fy=415000 kPa, floor_mass_per_node=15.0 t)."
        )
        return (
            defaults["ConcreteFcKPa"],
            defaults["RebarFyKPa"],
            defaults["FloorMassPerNodeT"],
        )

    values: dict[str, float] = {}
    for key, default_val in defaults.items():
        raw = found_props.get(key)
        if raw is None:
            warnings.append(
                f"Property '{key}' missing in Pset_SeismicGuardMaterial; defaulting to {default_val}."
            )
            values[key] = default_val
        else:
            values[key] = float(raw)

    return values["ConcreteFcKPa"], values["RebarFyKPa"], values["FloorMassPerNodeT"]


def parse_ifc_to_building_spec(ifc_path: str) -> tuple[BuildingSpec, dict[str, Any]]:
    """Parse an IFC4/IFC2X3 structural model into a SeismicGuard BuildingSpec and metadata dict."""
    path = Path(ifc_path)
    if not path.is_file():
        raise FileNotFoundError(f"IFC file not found: {ifc_path}")

    ifc_file = ifcopenshell.open(str(path))
    warnings: list[str] = []

    try:
        unit_scale = float(ifcopenshell.util.unit.calculate_unit_scale(ifc_file))
        if unit_scale <= 0.0:
            raise ValueError("Non-positive unit scale")
    except Exception:
        unit_scale = 1.0
        warnings.append(
            "Could not resolve IFC length unit scale; assuming meters (scale=1.0)."
        )

    columns = ifc_file.by_type("IfcColumn")
    beams = ifc_file.by_type("IfcBeam")
    storeys = ifc_file.by_type("IfcBuildingStorey")

    if not columns:
        raise ValueError(
            f"No IfcColumn entities found in {ifc_path}; cannot infer structural frame grid."
        )

    col_records: list[dict[str, Any]] = []
    missing_col_profiles = 0
    for col in columns:
        if col.ObjectPlacement is None:
            warnings.append(
                f"Column '{col.Name or col.GlobalId}' missing ObjectPlacement; skipped."
            )
            continue
        mat = ifcopenshell.util.placement.get_local_placement(col.ObjectPlacement)
        x_m = float(mat[0, 3]) * unit_scale
        y_m = float(mat[1, 3]) * unit_scale
        z_m = float(mat[2, 3]) * unit_scale

        w_m, d_m, depth_m = _extract_profile_dims(col, unit_scale)
        if w_m is None or d_m is None:
            missing_col_profiles += 1
            w_m, d_m = 0.35, 0.35
        col_records.append(
            {
                "x": x_m,
                "y": y_m,
                "z_base": z_m,
                "w": w_m,
                "d": d_m,
                "area": w_m * d_m,
                "size": 0.5 * (w_m + d_m),
                "height": depth_m,
            }
        )

    if missing_col_profiles:
        warnings.append(
            f"{missing_col_profiles} column(s) lacked rectangular/I-shape profile geometry; defaulted to 0.35x0.35m."
        )

    if not col_records:
        raise ValueError(f"No placed IfcColumn entities found in {ifc_path}.")

    # Extract XY structural grid lines using 0.15m clustering tolerance
    x_grid = _cluster_1d([c["x"] for c in col_records], tol=0.15)
    y_grid = _cluster_1d([c["y"] for c in col_records], tol=0.15)

    x_bays = [round(x_grid[i + 1] - x_grid[i], 4) for i in range(len(x_grid) - 1)]
    y_bays = [round(y_grid[i + 1] - y_grid[i], 4) for i in range(len(y_grid) - 1)]
    if not x_bays:
        warnings.append("Only 1 X-grid line detected; adding default 5.0m X bay.")
        x_bays = [5.0]
    if not y_bays:
        warnings.append("Only 1 Y-grid line detected; adding default 5.0m Y bay.")
        y_bays = [5.0]

    # Resolve story base elevations from IfcBuildingStorey or fallback to column Z-extents
    raw_elevations = [
        float(s.Elevation) * unit_scale
        for s in storeys
        if getattr(s, "Elevation", None) is not None
    ]
    storey_elevs = _cluster_1d(raw_elevations, tol=0.15)

    col_base_clusters = _cluster_1d([c["z_base"] for c in col_records], tol=0.25)
    if len(storey_elevs) < 2 and len(col_base_clusters) >= 2:
        warnings.append(
            "IfcBuildingStorey elevations incomplete; inferred story levels from column Z placements."
        )
        storey_elevs = col_base_clusters

    if not storey_elevs:
        storey_elevs = col_base_clusters or [0.0]

    # Check which storey elevations actually host columns (handles optional empty Roof storey at top)
    story_heights: list[float] = []
    story_base_elevs: list[float] = []
    for idx, elev in enumerate(storey_elevs):
        cols_at_level = [c for c in col_records if abs(c["z_base"] - elev) <= 0.25]
        if idx < len(storey_elevs) - 1:
            next_elev = storey_elevs[idx + 1]
            if next_elev - elev > 0.5:
                story_heights.append(round(next_elev - elev, 4))
                story_base_elevs.append(elev)
        elif cols_at_level:
            # Top storey that has columns extending up to the roof slab
            heights = [
                c["height"]
                for c in cols_at_level
                if c["height"] is not None and c["height"] > 0.5
            ]
            top_h = (
                statistics.median(heights)
                if heights
                else (story_heights[-1] if story_heights else 3.2)
            )
            if not heights:
                warnings.append(
                    f"Top storey column height missing; inferred {top_h:.2f}m."
                )
            story_heights.append(round(float(top_h), 4))
            story_base_elevs.append(elev)

    if not story_heights:
        # Single-storey fallback from column extrusion heights
        heights = [
            c["height"]
            for c in col_records
            if c["height"] is not None and c["height"] > 0.5
        ]
        h0 = statistics.median(heights) if heights else 3.2
        story_heights = [round(float(h0), 4)]
        story_base_elevs = [storey_elevs[0]]
        warnings.append("Single story height inferred from column extrusion depths.")

    # Inspect beam cross-section dimensions
    beam_ws: list[float] = []
    beam_hs: list[float] = []
    missing_beam_profiles = 0
    for beam in beams:
        bw, bh, _ = _extract_profile_dims(beam, unit_scale)
        if bw is None or bh is None:
            missing_beam_profiles += 1
        else:
            beam_ws.append(min(bw, bh))
            beam_hs.append(max(bw, bh))

    if missing_beam_profiles:
        warnings.append(
            f"{missing_beam_profiles} beam(s) lacked rectangular/I-shape profile geometry."
        )
    if beam_ws and beam_hs:
        beam_w_m = round(float(statistics.median(beam_ws)), 4)
        beam_h_m = round(float(statistics.median(beam_hs)), 4)
    else:
        beam_w_m, beam_h_m = 0.30, 0.45
        warnings.append("No beam profiles resolved; defaulted beams to 0.30x0.45m.")

    # Classify columns by story index (1-indexed) to detect soft-story vulnerability
    story1_cols: list[dict[str, Any]] = []
    upper_cols: list[dict[str, Any]] = []
    for c in col_records:
        nearest_idx = min(
            range(len(story_base_elevs)),
            key=lambda i: abs(c["z_base"] - story_base_elevs[i]),
        )
        if nearest_idx == 0:
            story1_cols.append(c)
        else:
            upper_cols.append(c)

    if upper_cols:
        col_size_m = round(float(statistics.median([c["size"] for c in upper_cols])), 4)
    else:
        col_size_m = round(
            float(statistics.median([c["size"] for c in story1_cols])), 4
        )

    a1_avg = statistics.mean([c["area"] for c in story1_cols]) if story1_cols else None
    a_upper_avg = (
        statistics.mean([c["area"] for c in upper_cols]) if upper_cols else None
    )

    h1 = story_heights[0]
    h_upper_avg = statistics.mean(story_heights[1:]) if len(story_heights) > 1 else h1

    tall_ground = len(story_heights) > 1 and h1 > 1.15 * h_upper_avg
    weak_ground_cols = (
        a1_avg is not None and a_upper_avg is not None and a1_avg < 0.99 * a_upper_avg
    )

    if tall_ground or weak_ground_cols:
        area_ratio = min(1.0, a1_avg / a_upper_avg) if (a1_avg and a_upper_avg) else 1.0
        height_ratio = min(1.0, h_upper_avg / h1) if h1 > h_upper_avg else 1.0
        raw_factor = area_ratio * height_ratio
        soft_story_factor = round(min(0.85, max(0.55, raw_factor)), 3)
    else:
        soft_story_factor = 1.0

    fc_kpa, fy_kpa, floor_mass_t = _read_seismicguard_pset(ifc_file, warnings)

    bldg_entities = ifc_file.by_type("IfcBuilding")
    bldg_name = (
        bldg_entities[0].Name if bldg_entities and bldg_entities[0].Name else None
    ) or path.stem

    spec = BuildingSpec(
        id=path.stem,
        name=bldg_name,
        description=(
            f"Ingested from OpenBIM IFC ({ifc_file.schema}): {len(story_heights)}-story, "
            f"{len(x_bays)}x{len(y_bays)} bay RC frame (soft_story_factor={soft_story_factor})."
        ),
        x_bays=x_bays,
        y_bays=y_bays,
        story_heights=story_heights,
        col_size_m=col_size_m,
        beam_w_m=beam_w_m,
        beam_h_m=beam_h_m,
        soft_story_factor=soft_story_factor,
        floor_mass_per_node_t=floor_mass_t,
        concrete_fc_kpa=fc_kpa,
        rebar_fy_kpa=fy_kpa,
    )

    metadata: dict[str, Any] = {
        "ifc_schema": ifc_file.schema,
        "storey_count": len(storeys),
        "column_count": len(columns),
        "beam_count": len(beams),
        "detected_x_grid": x_grid,
        "detected_y_grid": y_grid,
        "detected_soft_story_factor": soft_story_factor,
        "warnings": warnings,
    }
    return spec, metadata
