"""Generate valid IFC4 structural sample models for SeismicGuard OpenBIM ingestion."""

from __future__ import annotations

from pathlib import Path

import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.context
import ifcopenshell.api.geometry
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.unit
import numpy as np


def _placement_matrix(origin: tuple[float, float, float], x_axis=(1.0, 0.0, 0.0), z_axis=(0.0, 0.0, 1.0)) -> np.ndarray:
    """Build a 4x4 homogeneous transform matrix from origin, local X axis, and local Z axis."""
    x = np.asarray(x_axis, dtype=float)
    x /= np.linalg.norm(x)
    z = np.asarray(z_axis, dtype=float)
    z /= np.linalg.norm(z)
    y = np.cross(z, x)
    y /= np.linalg.norm(y)
    mat = np.eye(4, dtype=float)
    mat[:3, 0] = x
    mat[:3, 1] = y
    mat[:3, 2] = z
    mat[:3, 3] = np.asarray(origin, dtype=float)
    return mat


def _rect_extrusion_rep(
    model: ifcopenshell.file,
    body_ctx: ifcopenshell.entity_instance,
    x_dim: float,
    y_dim: float,
    depth: float,
    profile_name: str,
) -> ifcopenshell.entity_instance:
    """Create an IfcProductDefinitionShape using an IfcRectangleProfileDef extruded along +Z."""
    profile = model.createIfcRectangleProfileDef("AREA", profile_name, None, float(x_dim), float(y_dim))
    solid_pos = model.createIfcAxis2Placement3D(
        model.createIfcCartesianPoint((0.0, 0.0, 0.0)),
        model.createIfcDirection((0.0, 0.0, 1.0)),
        model.createIfcDirection((1.0, 0.0, 0.0)),
    )
    solid = model.createIfcExtrudedAreaSolid(
        profile,
        solid_pos,
        model.createIfcDirection((0.0, 0.0, 1.0)),
        float(depth),
    )
    shape_rep = model.createIfcShapeRepresentation(body_ctx, "Body", "SweptSolid", [solid])
    return model.createIfcProductDefinitionShape(None, None, [shape_rep])


def generate_sample_ifc(output_path: str = "samples/lahore_plaza_3f.ifc") -> str:
    """Write a valid IFC4 3-story 2x1 bay soft-story RC plaza model to output_path."""
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    model = ifcopenshell.api.project.create_file(version="IFC4")
    project = ifcopenshell.api.root.create_entity(model, ifc_class="IfcProject", name="SeismicGuard_Lahore_Plaza_3F")
    ifcopenshell.api.unit.assign_unit(model, length={"is_metric": True, "raw": "METERS"})

    model_ctx = ifcopenshell.api.context.add_context(model, context_type="Model")
    body_ctx = ifcopenshell.api.context.add_context(
        model,
        context_type="Model",
        context_identifier="Body",
        target_view="MODEL_VIEW",
        parent=model_ctx,
    )

    site = ifcopenshell.api.root.create_entity(model, ifc_class="IfcSite", name="Lahore Commercial Site")
    building = ifcopenshell.api.root.create_entity(
        model,
        ifc_class="IfcBuilding",
        name="Lahore Soft-Story Commercial Plaza (3F)",
    )
    ifcopenshell.api.aggregate.assign_object(model, products=[site], relating_object=project)
    ifcopenshell.api.aggregate.assign_object(model, products=[building], relating_object=site)

    # Custom SeismicGuard material & seismic weight metadata attached to IfcBuilding
    pset = ifcopenshell.api.pset.add_pset(model, product=building, name="Pset_SeismicGuardMaterial")
    ifcopenshell.api.pset.edit_pset(
        model,
        pset=pset,
        properties={
            "ConcreteFcKPa": 21000.0,
            "RebarFyKPa": 415000.0,
            "FloorMassPerNodeT": 15.0,
        },
    )

    # Structural grid: 2x1 bays (5.0m x 5.0m), 3 stories (4.0m ground + 3.2m + 3.2m = 10.4m roof)
    x_grid = [0.0, 5.0, 10.0]
    y_grid = [0.0, 5.0]
    elevations = [0.0, 4.0, 7.2]
    story_heights = [4.0, 3.2, 3.2]

    storeys: list[ifcopenshell.entity_instance] = []
    for idx, (elev, h) in enumerate(zip(elevations, story_heights), start=1):
        storey = ifcopenshell.api.root.create_entity(
            model,
            ifc_class="IfcBuildingStorey",
            name=f"Storey_{idx}",
        )
        storey.Elevation = float(elev)
        ifcopenshell.api.aggregate.assign_object(model, products=[storey], relating_object=building)
        ifcopenshell.api.geometry.edit_object_placement(
            model,
            product=storey,
            matrix=_placement_matrix((0.0, 0.0, elev)),
            is_si=True,
        )
        storeys.append(storey)

    # Shared beam profile representation specs (0.30m width x 0.45m depth, 5.0m span)
    beam_w, beam_h = 0.30, 0.45

    for story_idx, (storey, elev, h) in enumerate(zip(storeys, elevations, story_heights), start=1):
        # Soft-story vulnerability: smaller 0.30x0.30m columns on Story 1 vs 0.35x0.35m upper columns
        col_dim = 0.30 if story_idx == 1 else 0.35
        col_rep = _rect_extrusion_rep(
            model,
            body_ctx,
            x_dim=col_dim,
            y_dim=col_dim,
            depth=h,
            profile_name=f"RC_Col_{int(col_dim * 1000)}x{int(col_dim * 1000)}",
        )

        created_elements: list[ifcopenshell.entity_instance] = []

        # Place IfcColumn at every structural grid intersection
        for iy, y in enumerate(y_grid):
            for ix, x in enumerate(x_grid):
                col = ifcopenshell.api.root.create_entity(
                    model,
                    ifc_class="IfcColumn",
                    name=f"Col_S{story_idx}_X{ix}_Y{iy}",
                )
                col.Representation = col_rep
                created_elements.append(col)
                ifcopenshell.api.spatial.assign_container(model, products=[col], relating_structure=storey)
                ifcopenshell.api.geometry.edit_object_placement(
                    model,
                    product=col,
                    matrix=_placement_matrix((x, y, elev)),
                    is_si=True,
                )

        # Place IfcBeam framing the floor/roof at top of the storey (z_top = elev + h)
        z_top = elev + h
        # X-direction beams (extruded along +X: local Z = (1,0,0), local X = (0,-1,0) so local Y = (0,0,1) vertical depth)
        for iy, y in enumerate(y_grid):
            for ix in range(len(x_grid) - 1):
                x1, x2 = x_grid[ix], x_grid[ix + 1]
                span = x2 - x1
                beam_x = ifcopenshell.api.root.create_entity(
                    model,
                    ifc_class="IfcBeam",
                    name=f"BeamX_S{story_idx}_B{ix}_Y{iy}",
                )
                beam_x.Representation = _rect_extrusion_rep(
                    model,
                    body_ctx,
                    x_dim=beam_w,
                    y_dim=beam_h,
                    depth=span,
                    profile_name=f"RC_Beam_{int(beam_w * 1000)}x{int(beam_h * 1000)}",
                )
                created_elements.append(beam_x)
                ifcopenshell.api.spatial.assign_container(model, products=[beam_x], relating_structure=storey)
                ifcopenshell.api.geometry.edit_object_placement(
                    model,
                    product=beam_x,
                    matrix=_placement_matrix((x1, y, z_top), x_axis=(0.0, -1.0, 0.0), z_axis=(1.0, 0.0, 0.0)),
                    is_si=True,
                )

        # Y-direction beams (extruded along +Y: local Z = (0,1,0), local X = (1,0,0) so local Y = (0,0,1) vertical depth)
        for ix, x in enumerate(x_grid):
            for iy in range(len(y_grid) - 1):
                y1, y2 = y_grid[iy], y_grid[iy + 1]
                span = y2 - y1
                beam_y = ifcopenshell.api.root.create_entity(
                    model,
                    ifc_class="IfcBeam",
                    name=f"BeamY_S{story_idx}_B{iy}_X{ix}",
                )
                beam_y.Representation = _rect_extrusion_rep(
                    model,
                    body_ctx,
                    x_dim=beam_w,
                    y_dim=beam_h,
                    depth=span,
                    profile_name=f"RC_Beam_{int(beam_w * 1000)}x{int(beam_h * 1000)}",
                )
                created_elements.append(beam_y)
                ifcopenshell.api.spatial.assign_container(model, products=[beam_y], relating_structure=storey)
                ifcopenshell.api.geometry.edit_object_placement(
                    model,
                    product=beam_y,
                    matrix=_placement_matrix((x, y1, z_top), x_axis=(1.0, 0.0, 0.0), z_axis=(0.0, 1.0, 0.0)),
                    is_si=True,
                )

    model.write(str(out_file))
    return str(out_file)
