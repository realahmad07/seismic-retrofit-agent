"""Discrete-continuous multi-objective retrofit optimizer: NSGA-II + GP/RBF surrogate acquisition."""

from __future__ import annotations

import hashlib
import json
import math
import threading
from typing import Any

import numpy as np

from engine.archetypes import GROUND_MOTIONS, SITE_CLASSES, get_archetype, get_ground_motion
from engine.schemas import (
    BaseIsolationSpec,
    BraceSpec,
    BuildingSpec,
    ColumnJacketSpec,
    DamperSpec,
    GroundMotionSpec,
    RetrofitConstraints,
    RetrofitPlan,
)
from engine.solver import resolve_active_topology, run_simulation

_OPENSEES_LOCK = threading.RLock()

BRACE_PATTERNS: tuple[str, ...] = ("DIAGONAL", "X_BRACE", "CHEVRON")
# Diagonal mounting connects dampers directly to rigid-diaphragm floor nodes (avoids midspan Maxwell instability).
DAMPER_PATTERNS: tuple[str, ...] = ("DIAGONAL",)
BEARING_TYPES: tuple[str, ...] = ("LEAD_RUBBER", "FRICTION_PENDULUM")

_GM_ALIASES: dict[str, str] = {
    "muzaffarabad_2005": "muzaffarabad_2005_z4",
    "islamabad_margalla": "islamabad_margalla_z3",
    "quetta_chaman": "quetta_chaman_z4",
}


def _resolve_ground_motion(ground_motion_id: str) -> GroundMotionSpec:
    """Resolve ground motion ID with clean alias fallback (e.g. 'muzaffarabad_2005' -> 'muzaffarabad_2005_z4')."""
    gm_key = (ground_motion_id or "muzaffarabad_2005_z4").strip()
    try:
        return get_ground_motion(gm_key)
    except KeyError:
        if gm_key in _GM_ALIASES:
            return get_ground_motion(_GM_ALIASES[gm_key])
        for candidate in sorted(GROUND_MOTIONS.keys()):
            if candidate.startswith(gm_key) or gm_key.startswith(candidate):
                return get_ground_motion(candidate)
        raise


def _canonical_plan_hash(plan: RetrofitPlan) -> str:
    """Compute a deterministic SHA-256 hash of a RetrofitPlan so duplicate genomes cost 0ms."""
    braces_norm = sorted(
        (
            int(b.story),
            str(b.axis),
            int(b.bay_index),
            int(b.grid_line),
            str(b.pattern),
            round(float(b.area_cm2), 2),
        )
        for b in plan.braces
    )
    dampers_norm = sorted(
        (
            int(d.story),
            str(d.axis),
            int(d.bay_index),
            int(d.grid_line),
            str(d.pattern),
            round(float(d.damping_coeff_kns_m), 1),
        )
        for d in plan.dampers
    )
    jackets_norm = sorted(
        (
            int(j.story),
            round(float(j.added_thickness_m), 3),
            round(float(j.concrete_fc_kpa), 0),
        )
        for j in plan.jackets
    )
    iso_norm = None
    if plan.base_isolation is not None and plan.base_isolation.enabled:
        iso_norm = (
            str(plan.base_isolation.bearing_type),
            round(float(plan.base_isolation.target_period_s), 2),
            round(float(plan.base_isolation.yield_strength_ratio), 3),
        )
    payload = {
        "braces": braces_norm,
        "dampers": dampers_norm,
        "jackets": jackets_norm,
        "base_isolation": iso_norm,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _build_symmetric_bay_groups(building: BuildingSpec) -> dict[str, list[list[tuple[int, int]]]]:
    """Group active X and Y bays into symmetry-preserving pairs/sets about the plan center to minimize torsion.

    Returns dict with keys:
      - 'perim_x': list of symmetric bay groups, each a list of (bay_index, grid_line)
      - 'perim_y': list of symmetric bay groups, each a list of (bay_index, grid_line)
      - 'inter_x': list of symmetric interior bay groups, each a list of (bay_index, grid_line)
      - 'inter_y': list of symmetric interior bay groups, each a list of (bay_index, grid_line)
    """
    topo = resolve_active_topology(building)
    xs = [0.0]
    for dx in building.x_bays:
        xs.append(xs[-1] + float(dx))
    ys = [0.0]
    for dy in building.y_bays:
        ys.append(ys[-1] + float(dy))

    active_nodes = topo["active_grid_nodes"]
    node_xs = [xs[ix] for ix, _ in active_nodes]
    node_ys = [ys[iy] for _, iy in active_nodes]
    cx = 0.5 * (min(node_xs) + max(node_xs))
    cy = 0.5 * (min(node_ys) + max(node_ys))

    def _pair_bays(
        bays: list[tuple[int, int]],
        coord_fn: Any,
    ) -> list[list[tuple[int, int]]]:
        if not bays:
            return []
        remaining = list(bays)
        groups: list[list[tuple[int, int]]] = []
        # Sort extremal-first (furthest from center of mass gives highest torsional lever arm)
        remaining.sort(
            key=lambda item: -(
                (coord_fn(item)[0] - cx) ** 2 + (coord_fn(item)[1] - cy) ** 2
            )
        )
        while remaining:
            first = remaining.pop(0)
            if not remaining:
                groups.append([first])
                break
            fx, fy = coord_fn(first)
            target_x, target_y = 2.0 * cx - fx, 2.0 * cy - fy
            best_idx = min(
                range(len(remaining)),
                key=lambda idx: (
                    (coord_fn(remaining[idx])[0] - target_x) ** 2
                    + (coord_fn(remaining[idx])[1] - target_y) ** 2
                ),
            )
            partner = remaining.pop(best_idx)
            groups.append([first, partner])
        return groups

    # Note: active_x_bays keys are (grid_line_y, bay_index_x)
    raw_perim_x = [(ix, iy) for (iy, ix), is_p in sorted(topo["active_x_bays"].items()) if is_p]
    raw_inter_x = [(ix, iy) for (iy, ix), is_p in sorted(topo["active_x_bays"].items()) if not is_p]
    if not raw_perim_x:
        raw_perim_x = [(ix, iy) for (iy, ix) in sorted(topo["active_x_bays"].keys())]
        raw_inter_x = []

    # active_y_bays keys are (grid_line_x, bay_index_y)
    raw_perim_y = [(iy, ix) for (ix, iy), is_p in sorted(topo["active_y_bays"].items()) if is_p]
    raw_inter_y = [(iy, ix) for (ix, iy), is_p in sorted(topo["active_y_bays"].items()) if not is_p]
    if not raw_perim_y:
        raw_perim_y = [(iy, ix) for (ix, iy) in sorted(topo["active_y_bays"].keys())]
        raw_inter_y = []

    x_coord = lambda item: (0.5 * (xs[item[0]] + xs[item[0] + 1]), ys[item[1]])
    y_coord = lambda item: (xs[item[1]], 0.5 * (ys[item[0]] + ys[item[0] + 1]))

    return {
        "perim_x": _pair_bays(raw_perim_x, x_coord),
        "perim_y": _pair_bays(raw_perim_y, y_coord),
        "inter_x": _pair_bays(raw_inter_x, x_coord),
        "inter_y": _pair_bays(raw_inter_y, y_coord),
    }


class GaussianProcessSurrogate:
    """Pure-NumPy Gaussian Process (RBF / Squared-Exponential Kernel) surrogate with Expected Improvement."""

    def __init__(
        self,
        length_scale: float = 0.45,
        signal_var: float = 1.0,
        noise_var: float = 1e-3,
    ) -> None:
        self.length_scale = float(length_scale)
        self.signal_var = float(signal_var)
        self.noise_var = float(noise_var)
        self._x_train: np.ndarray | None = None
        self._y_mean: float = 0.0
        self._y_std: float = 1.0
        self._alpha: np.ndarray | None = None
        self._k_inv: np.ndarray | None = None

    def _rbf_kernel(self, x1: np.ndarray, x2: np.ndarray) -> np.ndarray:
        diff = x1[:, None, :] - x2[None, :, :]
        sq_dist = np.sum(diff * diff, axis=-1) / max(float(x1.shape[1]), 1.0)
        return self.signal_var * np.exp(-0.5 * sq_dist / (self.length_scale**2))

    def fit(self, x_train: np.ndarray, y_train: np.ndarray) -> None:
        x_arr = np.asarray(x_train, dtype=float)
        y_arr = np.asarray(y_train, dtype=float).ravel()
        if x_arr.ndim == 1:
            x_arr = x_arr[None, :]
        self._x_train = x_arr.copy()
        self._y_mean = float(np.mean(y_arr)) if y_arr.size > 0 else 0.0
        std = float(np.std(y_arr)) if y_arr.size > 1 else 1.0
        self._y_std = std if std > 1e-8 else 1.0
        y_norm = (y_arr - self._y_mean) / self._y_std

        n = x_arr.shape[0]
        k_mat = self._rbf_kernel(x_arr, x_arr) + (self.noise_var * np.eye(n, dtype=float))
        self._k_inv = np.linalg.pinv(k_mat)
        self._alpha = self._k_inv @ y_norm

    def predict(self, x_cand: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return posterior (mean, std) in original y units for candidate matrix x_cand."""
        x_arr = np.asarray(x_cand, dtype=float)
        if x_arr.ndim == 1:
            x_arr = x_arr[None, :]
        if self._x_train is None or self._alpha is None or self._k_inv is None:
            return np.zeros(x_arr.shape[0], dtype=float), np.ones(x_arr.shape[0], dtype=float)

        k_star = self._rbf_kernel(x_arr, self._x_train)
        mu_norm = k_star @ self._alpha
        var_norm = np.maximum(
            1e-9,
            self.signal_var - np.sum((k_star @ self._k_inv) * k_star, axis=1),
        )
        mu = self._y_mean + self._y_std * mu_norm
        sigma = self._y_std * np.sqrt(var_norm)
        return mu, sigma

    def expected_improvement(
        self,
        x_cand: np.ndarray,
        y_best: float,
        xi: float = 0.01,
    ) -> np.ndarray:
        """Compute Bayesian Expected Improvement (EI) for minimization below y_best."""
        mu, sigma = self.predict(x_cand)
        ei = np.zeros_like(mu)
        inv_sqrt2 = 1.0 / math.sqrt(2.0)
        inv_sqrt2pi = 1.0 / math.sqrt(2.0 * math.pi)
        for i in range(len(mu)):
            s = float(sigma[i])
            if s <= 1e-12:
                ei[i] = max(0.0, float(y_best - mu[i] - xi))
                continue
            imp = float(y_best - mu[i] - xi)
            z = imp / s
            cdf_z = 0.5 * (1.0 + math.erf(z * inv_sqrt2))
            pdf_z = inv_sqrt2pi * math.exp(-0.5 * min(z * z, 100.0))
            ei[i] = max(0.0, imp * cdf_z + s * pdf_z)
        return ei


class _GenomeCodec:
    """Encodes/decodes discrete-continuous structural retrofit genomes with symmetry & constraint repair.

    Genome layout (length = 4 * n_stories + 9):
      [0 .. 4*n_stories - 1]: per-story 4 genes:
        - story_perim_x_mode in {0: none, 1: sym_brace, 2: sym_damper}
        - story_perim_y_mode in {0: none, 1: sym_brace, 2: sym_damper}
        - story_inter_mode   in {0: none, 1: sym_brace, 2: sym_damper}
        - story_jacket_flag  in {0, 1}
      [4*n_stories + 0]: bay_density in [0.0, 1.0] (fraction of symmetric bay pairs activated)
      [4*n_stories + 1]: brace_area_cm2 in [15.0, 60.0]
      [4*n_stories + 2]: brace_pattern_idx in {0, 1, 2}
      [4*n_stories + 3]: damper_coeff_kns_m in [300.0, 1800.0]
      [4*n_stories + 4]: damper_pattern_idx in {0, 1}
      [4*n_stories + 5]: jacket_thickness_m in [0.08, 0.20]
      [4*n_stories + 6]: use_base_isolation in {0, 1}
      [4*n_stories + 7]: isolation_period_s in [1.8, 3.0]
      [4*n_stories + 8]: isolation_bearing_idx in {0, 1}
    """

    def __init__(self, building: BuildingSpec, constraints: RetrofitConstraints) -> None:
        self.building = building
        self.constraints = constraints
        self.n_stories = len(building.story_heights)
        self.sym_groups = _build_symmetric_bay_groups(building)
        self.base_idx = 4 * self.n_stories
        self.dim = self.base_idx + 9

        lo = np.zeros(self.dim, dtype=float)
        hi = np.ones(self.dim, dtype=float)
        is_int = np.zeros(self.dim, dtype=bool)
        for s in range(self.n_stories):
            idx = 4 * s
            hi[idx : idx + 3] = 2.0
            hi[idx + 3] = 1.0
            is_int[idx : idx + 4] = True

        b = self.base_idx
        lo[b + 0], hi[b + 0], is_int[b + 0] = 0.0, 1.0, False   # bay_density
        lo[b + 1], hi[b + 1], is_int[b + 1] = 15.0, 60.0, False  # brace_area_cm2
        lo[b + 2], hi[b + 2], is_int[b + 2] = 0.0, 2.0, True     # brace_pattern_idx
        lo[b + 3], hi[b + 3], is_int[b + 3] = 300.0, 1800.0, False  # damper_coeff_kns_m
        lo[b + 4], hi[b + 4], is_int[b + 4] = 0.0, float(len(DAMPER_PATTERNS) - 1), True  # damper_pattern_idx
        lo[b + 5], hi[b + 5], is_int[b + 5] = 0.08, 0.20, False  # jacket_thickness_m
        lo[b + 6], hi[b + 6], is_int[b + 6] = 0.0, 1.0, True     # use_base_isolation
        lo[b + 7], hi[b + 7], is_int[b + 7] = 1.8, 3.0, False    # isolation_period_s
        lo[b + 8], hi[b + 8], is_int[b + 8] = 0.0, 1.0, True     # isolation_bearing_idx

        self.lo = lo
        self.hi = hi
        self.is_int = is_int

    def repair(self, g: np.ndarray) -> np.ndarray:
        out = np.clip(np.asarray(g, dtype=float).copy(), self.lo, self.hi)
        out[self.is_int] = np.round(out[self.is_int])

        # Enforce forbid_story1_braces architectural rule directly in genome space
        if self.constraints.forbid_story1_braces and self.n_stories >= 1:
            for k in (0, 1, 2):
                if int(out[k]) == 1:
                    out[k] = 2.0  # convert forbidden Story 1 brace into viscous damper

        # Ensure non-empty retrofit plan (at least one story action or base isolation)
        b = self.base_idx
        has_any = int(out[b + 6]) == 1 or any(int(out[i]) > 0 for i in range(self.base_idx))
        if not has_any:
            if self.constraints.forbid_story1_braces:
                out[0] = 2.0
                out[1] = 2.0
                out[3] = 1.0
            else:
                out[0] = 1.0
                out[1] = 1.0
        return out

    def normalize(self, g: np.ndarray) -> np.ndarray:
        span = np.maximum(self.hi - self.lo, 1e-9)
        return (np.asarray(g, dtype=float) - self.lo) / span

    def decode(self, g: np.ndarray) -> RetrofitPlan:
        g_rep = self.repair(g)
        b = self.base_idx
        density = float(g_rep[b + 0])
        brace_area = round(float(g_rep[b + 1]), 2)
        brace_pattern = BRACE_PATTERNS[int(g_rep[b + 2])]
        damper_cd = round(float(g_rep[b + 3]), 1)
        damper_pattern = DAMPER_PATTERNS[int(g_rep[b + 4])]
        jacket_t = round(float(g_rep[b + 5]), 3)
        use_iso = int(g_rep[b + 6]) == 1
        iso_t = round(float(g_rep[b + 7]), 2)
        iso_bearing = BEARING_TYPES[int(g_rep[b + 8])]

        braces: list[BraceSpec] = []
        dampers: list[DamperSpec] = []
        jackets: list[ColumnJacketSpec] = []

        def _select_groups(groups: list[list[tuple[int, int]]]) -> list[tuple[int, int]]:
            if not groups:
                return []
            k = max(1, int(math.ceil(density * len(groups))))
            chosen: list[tuple[int, int]] = []
            for grp in groups[:k]:
                chosen.extend(grp)
            return chosen

        for s_idx in range(self.n_stories):
            story_num = s_idx + 1
            px_mode = int(g_rep[4 * s_idx + 0])
            py_mode = int(g_rep[4 * s_idx + 1])
            in_mode = int(g_rep[4 * s_idx + 2])
            jk_flag = int(g_rep[4 * s_idx + 3])

            if jk_flag == 1:
                jackets.append(
                    ColumnJacketSpec(
                        story=story_num,
                        added_thickness_m=jacket_t,
                        concrete_fc_kpa=32000.0,
                        rebar_ratio_boost=1.6,
                    )
                )

            x_targets: list[tuple[tuple[int, int], int]] = []
            if px_mode > 0:
                for bay_item in _select_groups(self.sym_groups["perim_x"]):
                    x_targets.append((bay_item, px_mode))
            if in_mode > 0 and self.sym_groups["inter_x"]:
                for bay_item in _select_groups(self.sym_groups["inter_x"]):
                    x_targets.append((bay_item, in_mode))

            seen_x: set[tuple[int, int]] = set()
            for (bay_ix, grid_iy), mode in x_targets:
                if (bay_ix, grid_iy) in seen_x:
                    continue
                seen_x.add((bay_ix, grid_iy))
                if mode == 1 and not (self.constraints.forbid_story1_braces and story_num == 1):
                    braces.append(
                        BraceSpec(
                            story=story_num,
                            axis="X",
                            bay_index=bay_ix,
                            grid_line=grid_iy,
                            pattern=brace_pattern,  # type: ignore[arg-type]
                            area_cm2=brace_area,
                        )
                    )
                elif mode == 2:
                    dampers.append(
                        DamperSpec(
                            story=story_num,
                            axis="X",
                            bay_index=bay_ix,
                            grid_line=grid_iy,
                            pattern=damper_pattern,  # type: ignore[arg-type]
                            damping_coeff_kns_m=damper_cd,
                        )
                    )

            y_targets: list[tuple[tuple[int, int], int]] = []
            if py_mode > 0:
                for bay_item in _select_groups(self.sym_groups["perim_y"]):
                    y_targets.append((bay_item, py_mode))
            if in_mode > 0 and self.sym_groups["inter_y"]:
                for bay_item in _select_groups(self.sym_groups["inter_y"]):
                    y_targets.append((bay_item, in_mode))

            seen_y: set[tuple[int, int]] = set()
            for (bay_iy, grid_ix), mode in y_targets:
                if (bay_iy, grid_ix) in seen_y:
                    continue
                seen_y.add((bay_iy, grid_ix))
                if mode == 1 and not (self.constraints.forbid_story1_braces and story_num == 1):
                    braces.append(
                        BraceSpec(
                            story=story_num,
                            axis="Y",
                            bay_index=bay_iy,
                            grid_line=grid_ix,
                            pattern=brace_pattern,  # type: ignore[arg-type]
                            area_cm2=brace_area,
                        )
                    )
                elif mode == 2:
                    dampers.append(
                        DamperSpec(
                            story=story_num,
                            axis="Y",
                            bay_index=bay_iy,
                            grid_line=grid_ix,
                            pattern=damper_pattern,  # type: ignore[arg-type]
                            damping_coeff_kns_m=damper_cd,
                        )
                    )

        iso_spec = (
            BaseIsolationSpec(
                enabled=True,
                bearing_type=iso_bearing,  # type: ignore[arg-type]
                target_period_s=iso_t,
            )
            if use_iso
            else None
        )
        return RetrofitPlan(
            braces=braces,
            dampers=dampers,
            jackets=jackets,
            base_isolation=iso_spec,
        )

    def encode_plan(self, plan: RetrofitPlan) -> np.ndarray:
        """Project an arbitrary warm-start RetrofitPlan into genome coordinates."""
        g = np.zeros(self.dim, dtype=float)
        b = self.base_idx
        g[b + 0] = 0.65
        g[b + 1] = 25.0
        g[b + 2] = 0.0
        g[b + 3] = 750.0
        g[b + 4] = 0.0
        g[b + 5] = 0.12
        g[b + 6] = 0.0
        g[b + 7] = 2.2
        g[b + 8] = 0.0

        if plan.braces:
            g[b + 1] = float(np.mean([br.area_cm2 for br in plan.braces]))
            pat = plan.braces[0].pattern
            g[b + 2] = float(BRACE_PATTERNS.index(pat)) if pat in BRACE_PATTERNS else 0.0
            for br in plan.braces:
                s_idx = min(max(br.story - 1, 0), self.n_stories - 1)
                g[4 * s_idx + (0 if br.axis == "X" else 1)] = 1.0

        if plan.dampers:
            g[b + 3] = float(np.mean([dm.damping_coeff_kns_m for dm in plan.dampers]))
            dpat = plan.dampers[0].pattern
            g[b + 4] = float(DAMPER_PATTERNS.index(dpat)) if dpat in DAMPER_PATTERNS else 0.0
            for dm in plan.dampers:
                s_idx = min(max(dm.story - 1, 0), self.n_stories - 1)
                g[4 * s_idx + (0 if dm.axis == "X" else 1)] = 2.0

        if plan.jackets:
            g[b + 5] = float(np.mean([jk.added_thickness_m for jk in plan.jackets]))
            for jk in plan.jackets:
                s_idx = min(max(jk.story - 1, 0), self.n_stories - 1)
                g[4 * s_idx + 3] = 1.0

        if plan.base_isolation is not None and plan.base_isolation.enabled:
            g[b + 6] = 1.0
            g[b + 7] = float(plan.base_isolation.target_period_s)
            bt = plan.base_isolation.bearing_type
            g[b + 8] = float(BEARING_TYPES.index(bt)) if bt in BEARING_TYPES else 0.0

        return self.repair(g)

    def initial_population(
        self,
        pop_size: int,
        rng: np.random.Generator,
        warm_starts: list[RetrofitPlan] | None = None,
    ) -> list[tuple[np.ndarray, RetrofitPlan | None]]:
        """Create diverse Generation-0 seeds combining warm starts, engineering priors, and LHS exploration."""
        seeds: list[tuple[np.ndarray, RetrofitPlan | None]] = []
        if warm_starts:
            for wp in warm_starts[:pop_size]:
                seeds.append((self.encode_plan(wp), wp))

        b = self.base_idx
        forbid_s1 = self.constraints.forbid_story1_braces

        # Seed A: Economical symmetric diagonal steel braces
        ga = np.zeros(self.dim, dtype=float)
        for s in range(self.n_stories):
            if s == 0 and forbid_s1:
                ga[4 * s + 3] = 1.0  # S1 jacket
            elif s <= min(1, self.n_stories - 1):
                ga[4 * s + 0] = 1.0
                ga[4 * s + 1] = 1.0
        ga[b + 0], ga[b + 1], ga[b + 2], ga[b + 3], ga[b + 5], ga[b + 7] = 0.45, 22.0, 0.0, 650.0, 0.10, 2.2
        seeds.append((self.repair(ga), None))

        # Seed B: Open-bay Story 1 RC Jacket + Viscous Fluid Dampers
        gb = np.zeros(self.dim, dtype=float)
        gb[3] = 1.0
        for s in range(min(2, self.n_stories)):
            gb[4 * s + 0] = 2.0
            gb[4 * s + 1] = 2.0
        gb[b + 0], gb[b + 1], gb[b + 3], gb[b + 4], gb[b + 5], gb[b + 7] = 0.55, 25.0, 850.0, 0.0, 0.12, 2.2
        seeds.append((self.repair(gb), None))

        # Seed C: Lead-Rubber Base Isolation (T=2.3s) for Immediate Occupancy & low shear
        gc = np.zeros(self.dim, dtype=float)
        gc[b + 0], gc[b + 1], gc[b + 3], gc[b + 5], gc[b + 6], gc[b + 7], gc[b + 8] = (
            0.40,
            20.0,
            600.0,
            0.10,
            1.0,
            2.35,
            0.0,
        )
        seeds.append((self.repair(gc), None))

        # Seed D: High-stiffness symmetric X-braces across all stories
        gd = np.zeros(self.dim, dtype=float)
        for s in range(self.n_stories):
            gd[4 * s + 0] = 2.0 if (s == 0 and forbid_s1) else 1.0
            gd[4 * s + 1] = 2.0 if (s == 0 and forbid_s1) else 1.0
        gd[b + 0], gd[b + 1], gd[b + 2], gd[b + 3], gd[b + 5], gd[b + 7] = 0.85, 42.0, 1.0, 1100.0, 0.14, 2.2
        seeds.append((self.repair(gd), None))

        # Seed E: Base Isolation + Story 1 RC Jacket (ultra-resilient hospital grade)
        ge = gc.copy()
        ge[3] = 1.0
        ge[b + 5] = 0.12
        ge[b + 7] = 2.65
        seeds.append((self.repair(ge), None))

        # Fill remainder with Latin Hypercube Samples across the full discrete-continuous box
        n_rem = max(0, pop_size - len(seeds))
        if n_rem > 0:
            lhs = np.zeros((n_rem, self.dim), dtype=float)
            for j in range(self.dim):
                perm = rng.permutation(n_rem)
                u = (perm + rng.random(n_rem)) / float(n_rem)
                lhs[:, j] = self.lo[j] + u * (self.hi[j] - self.lo[j])
            for row in lhs:
                seeds.append((self.repair(row), None))

        return seeds[:pop_size]

    def crossover_and_mutate(
        self,
        p1: np.ndarray,
        p2: np.ndarray,
        rng: np.random.Generator,
        mut_rate: float = 0.22,
    ) -> np.ndarray:
        child = np.zeros(self.dim, dtype=float)
        for j in range(self.dim):
            if self.is_int[j]:
                child[j] = p1[j] if rng.random() < 0.5 else p2[j]
            else:
                alpha = float(rng.uniform(-0.15, 1.15))
                child[j] = alpha * p1[j] + (1.0 - alpha) * p2[j]

            if rng.random() < mut_rate:
                if self.is_int[j]:
                    child[j] = float(rng.integers(int(self.lo[j]), int(self.hi[j]) + 1))
                else:
                    sigma = 0.18 * (self.hi[j] - self.lo[j])
                    child[j] += float(rng.normal(0.0, sigma))

        return self.repair(child)


def _describe_plan(plan: RetrofitPlan) -> str:
    parts: list[str] = []
    if plan.base_isolation is not None and plan.base_isolation.enabled:
        parts.append(
            f"{plan.base_isolation.bearing_type} Isolation (T={plan.base_isolation.target_period_s:.2f}s)"
        )
    if plan.braces:
        avg_a = float(np.mean([b.area_cm2 for b in plan.braces]))
        parts.append(f"{len(plan.braces)} {plan.braces[0].pattern} Braces ({avg_a:.0f}cm2)")
    if plan.dampers:
        avg_c = float(np.mean([d.damping_coeff_kns_m for d in plan.dampers]))
        parts.append(f"{len(plan.dampers)} Viscous Dampers ({avg_c:.0f}kNs/m)")
    if plan.jackets:
        stories = ",".join(f"S{j.story}" for j in sorted(plan.jackets, key=lambda x: x.story))
        parts.append(f"RC Jacket ({stories}, +{plan.jackets[0].added_thickness_m*100:.0f}cm)")
    return " + ".join(parts) if parts else "Unretrofitted"


def _constrained_dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Deb's NSGA-II constrained-domination check across (cost_usd, max_drift_pct, embodied_carbon_kg_co2e)."""
    cv_a = float(a["constraint_violation"])
    cv_b = float(b["constraint_violation"])
    feas_a = cv_a <= 1e-9
    feas_b = cv_b <= 1e-9
    if feas_a and not feas_b:
        return True
    if not feas_a and feas_b:
        return False
    if not feas_a and not feas_b:
        return cv_a < cv_b - 1e-12

    fa = (
        float(a["cost_usd"]),
        float(a["max_drift_pct"]),
        float(a["embodied_carbon_kg_co2e"]),
    )
    fb = (
        float(b["cost_usd"]),
        float(b["max_drift_pct"]),
        float(b["embodied_carbon_kg_co2e"]),
    )
    no_worse = fa[0] <= fb[0] + 1e-9 and fa[1] <= fb[1] + 1e-9 and fa[2] <= fb[2] + 1e-9
    strictly_better = fa[0] < fb[0] - 1e-9 or fa[1] < fb[1] - 1e-9 or fa[2] < fb[2] - 1e-9
    return no_worse and strictly_better


def fast_non_dominated_sort(pop: list[dict[str, Any]]) -> list[list[int]]:
    """Standard O(M * N^2) NSGA-II fast non-dominated sorting."""
    n = len(pop)
    dominated_set: list[list[int]] = [[] for _ in range(n)]
    dom_count = [0] * n
    fronts: list[list[int]] = [[]]

    for p in range(n):
        for q in range(n):
            if p == q:
                continue
            if _constrained_dominates(pop[p], pop[q]):
                dominated_set[p].append(q)
            elif _constrained_dominates(pop[q], pop[p]):
                dom_count[p] += 1
        if dom_count[p] == 0:
            pop[p]["rank"] = 0
            fronts[0].append(p)

    i = 0
    while i < len(fronts) and fronts[i]:
        next_front: list[int] = []
        for p in fronts[i]:
            for q in dominated_set[p]:
                dom_count[q] -= 1
                if dom_count[q] == 0:
                    pop[q]["rank"] = i + 1
                    next_front.append(q)
        if next_front:
            fronts.append(next_front)
        i += 1
    return fronts


def assign_crowding_distance(pop: list[dict[str, Any]], front_indices: list[int]) -> None:
    """Assign 3-objective NSGA-II crowding distance on a single non-dominated front."""
    k = len(front_indices)
    if k == 0:
        return
    if k <= 2:
        for idx in front_indices:
            pop[idx]["_crowding_sort"] = float("inf")
            pop[idx]["crowding_distance"] = 1.0e6
        return

    dist = {idx: 0.0 for idx in front_indices}
    obj_keys = ("cost_usd", "max_drift_pct", "embodied_carbon_kg_co2e")

    for key in obj_keys:
        ordered = sorted(front_indices, key=lambda idx: float(pop[idx][key]))
        f_min = float(pop[ordered[0]][key])
        f_max = float(pop[ordered[-1]][key])
        dist[ordered[0]] = float("inf")
        dist[ordered[-1]] = float("inf")
        span = f_max - f_min
        if span <= 1e-12:
            continue
        for pos in range(1, k - 1):
            if math.isinf(dist[ordered[pos]]):
                continue
            prev_v = float(pop[ordered[pos - 1]][key])
            next_v = float(pop[ordered[pos + 1]][key])
            dist[ordered[pos]] += (next_v - prev_v) / span

    for idx in front_indices:
        d_val = dist[idx]
        pop[idx]["_crowding_sort"] = d_val
        pop[idx]["crowding_distance"] = 1.0e6 if math.isinf(d_val) else round(float(d_val), 4)


def _tournament_select(
    pop: list[dict[str, Any]],
    rng: np.random.Generator,
) -> dict[str, Any]:
    i1, i2 = int(rng.integers(0, len(pop))), int(rng.integers(0, len(pop)))
    a, b = pop[i1], pop[i2]
    if int(a["rank"]) < int(b["rank"]):
        return a
    if int(b["rank"]) < int(a["rank"]):
        return b
    return a if float(a.get("_crowding_sort", 0.0)) >= float(b.get("_crowding_sort", 0.0)) else b


def _export_solution(item: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in item.items()
        if not k.startswith("_")
    }


def optimize_retrofit_design(
    building_spec: BuildingSpec | dict[str, Any] | str,
    ground_motion_id: str = "muzaffarabad_2005",
    constraints: RetrofitConstraints | dict[str, Any] | None = None,
    site_class: str = "D",
    city_id: str | None = None,
    pop_size: int = 8,
    generations: int = 3,
    seed: int = 42,
    llm_warm_starts: list[RetrofitPlan | dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run NSGA-II + GP/RBF surrogate-assisted multi-objective retrofit optimization on OpenSeesPy."""
    if isinstance(building_spec, str):
        building = get_archetype(building_spec.strip())
    elif isinstance(building_spec, BuildingSpec):
        building = building_spec
    else:
        building = BuildingSpec.model_validate(building_spec)
    resolved_constraints = (
        constraints
        if isinstance(constraints, RetrofitConstraints)
        else (
            RetrofitConstraints.model_validate(constraints)
            if isinstance(constraints, dict)
            else RetrofitConstraints()
        )
    )
    gm = _resolve_ground_motion(ground_motion_id)
    sc = (site_class or "D").strip().upper()
    sim_sc = sc if sc in SITE_CLASSES else "B"
    rng = np.random.default_rng(int(seed))
    pop_size = max(4, int(pop_size))
    generations = max(1, int(generations))

    evaluations_count = 0
    cache_hits = 0
    surrogate_screened_count = 0
    plan_cache: dict[str, dict[str, Any]] = {}

    # 1. Baseline OpenSeesPy evaluation
    with _OPENSEES_LOCK:
        base_res = run_simulation(
            building,
            gm,
            bidirectional=True,
            site_class=sim_sc,
            city_id=city_id,
            record_telemetry=False,
        )
    evaluations_count += 1
    baseline_shear_kn = max(float(base_res.peak_base_shear_kn), 1e-6)
    baseline_summary = {
        "max_drift_pct": round(float(base_res.max_drift_pct), 4),
        "peak_base_shear_kn": round(float(base_res.peak_base_shear_kn), 2),
        "max_torsion_ratio": round(float(base_res.max_torsion_ratio), 4),
        "T1_sec": round(float(base_res.T1_sec), 4),
        "cost_usd": 0.0,
        "embodied_carbon_kg_co2e": 0.0,
        "passes_code": bool(
            base_res.converged and base_res.max_drift_pct <= resolved_constraints.target_drift_pct
        ),
    }

    codec = _GenomeCodec(building, resolved_constraints)
    gp_History_X: list[np.ndarray] = []
    gp_History_Obj: list[tuple[float, float, float, float]] = []

    def _evaluate_candidate(genome: np.ndarray, explicit_plan: RetrofitPlan | None = None) -> dict[str, Any]:
        nonlocal evaluations_count, cache_hits
        plan = explicit_plan if explicit_plan is not None else codec.decode(genome)
        p_hash = _canonical_plan_hash(plan)
        if p_hash in plan_cache:
            cache_hits += 1
            cached_copy = dict(plan_cache[p_hash])
            cached_copy["_genome"] = genome.copy()
            return cached_copy

        with _OPENSEES_LOCK:
            res = run_simulation(
                building,
                gm,
                retrofit_plan=plan,
                bidirectional=True,
                site_class=sim_sc,
                city_id=city_id,
                record_telemetry=False,
            )
        evaluations_count += 1

        cost_usd = round(float(res.estimated_retrofit_cost_usd), 2)
        drift_pct = round(float(res.max_drift_pct), 4)
        carbon_kg = round(float(res.embodied_carbon_kg_co2e), 2)
        shear_kn = round(float(res.peak_base_shear_kn), 2)
        shear_ratio = round(shear_kn / baseline_shear_kn, 4)

        cv = 0.0
        if not res.converged:
            cv += 50.0
        if resolved_constraints.forbid_story1_braces and any(b.story == 1 for b in plan.braces):
            cv += 10.0
        target_d = float(resolved_constraints.target_drift_pct)
        if drift_pct > target_d:
            cv += (drift_pct - target_d) / max(target_d, 0.1)
        if resolved_constraints.max_budget_usd is not None and cost_usd > resolved_constraints.max_budget_usd:
            cv += (cost_usd - resolved_constraints.max_budget_usd) / max(
                float(resolved_constraints.max_budget_usd), 1.0
            )
        if (
            resolved_constraints.max_base_shear_ratio is not None
            and shear_ratio > resolved_constraints.max_base_shear_ratio
        ):
            cv += (shear_ratio - resolved_constraints.max_base_shear_ratio) / max(
                float(resolved_constraints.max_base_shear_ratio), 0.1
            )

        feasible = bool(res.converged and cv <= 1e-9)
        passes_target = bool(res.converged and drift_pct <= target_d)

        entry = {
            "plan_hash": p_hash,
            "plan": plan.model_dump(),
            "tech_summary": _describe_plan(plan),
            "objectives": {
                "cost_usd": cost_usd,
                "max_drift_pct": drift_pct,
                "embodied_carbon_kg_co2e": carbon_kg,
            },
            "cost_usd": cost_usd,
            "max_drift_pct": drift_pct,
            "embodied_carbon_kg_co2e": carbon_kg,
            "peak_base_shear_kn": shear_kn,
            "base_shear_ratio": shear_ratio,
            "max_torsion_ratio": round(float(res.max_torsion_ratio), 4),
            "T1_sec": round(float(res.T1_sec), 4),
            "converged": bool(res.converged),
            "passes_code": passes_target,
            "feasible": feasible,
            "constraint_violation": round(float(cv), 5),
            "rank": 0,
            "crowding_distance": 0.0,
            "_crowding_sort": 0.0,
            "_genome": genome.copy(),
        }
        plan_cache[p_hash] = dict(entry)
        gp_History_X.append(codec.normalize(genome))
        gp_History_Obj.append((cost_usd, drift_pct, carbon_kg, cv))
        return entry

    parsed_warm: list[RetrofitPlan] = []
    if llm_warm_starts:
        for item in llm_warm_starts:
            parsed_warm.append(
                item if isinstance(item, RetrofitPlan) else RetrofitPlan.model_validate(item)
            )

    init_seeds = codec.initial_population(pop_size=pop_size, rng=rng, warm_starts=parsed_warm)
    population: list[dict[str, Any]] = [
        _evaluate_candidate(g, wp) for g, wp in init_seeds
    ]

    fronts = fast_non_dominated_sort(population)
    for f in fronts:
        assign_crowding_distance(population, f)

    generations_history: list[dict[str, Any]] = []

    def _record_gen_stats(gen_idx: int, screened: int, mean_ei: float) -> None:
        f0 = [population[i] for i in fronts[0]] if fronts else []
        feas = [p for p in population if p["feasible"]]
        cheapest_feas = min((p["cost_usd"] for p in feas), default=None)
        lowest_d = min((p["max_drift_pct"] for p in population), default=baseline_summary["max_drift_pct"])
        # Normalized hypervolume proxy w.r.t. reference point (cost=80000, drift=max(4.0, base*1.2), carbon=25000)
        ref_cost, ref_drift, ref_carb = 80000.0, max(4.0, baseline_summary["max_drift_pct"] * 1.2), 25000.0
        hv_pts = [
            max(0.0, 1.0 - p["cost_usd"] / ref_cost)
            * max(0.0, 1.0 - p["max_drift_pct"] / ref_drift)
            * max(0.0, 1.0 - p["embodied_carbon_kg_co2e"] / ref_carb)
            for p in feas
        ]
        generations_history.append(
            {
                "generation": gen_idx,
                "pareto_front_size": len(f0),
                "feasible_count": len(feas),
                "best_cost_passing_usd": cheapest_feas,
                "lowest_drift_pct": round(float(lowest_d), 4),
                "hypervolume_proxy": round(float(max(hv_pts, default=0.0)), 4),
                "surrogate_candidates_screened": screened,
                "surrogate_mean_ei": round(float(mean_ei), 5),
                "evaluations_so_far": evaluations_count,
                "cache_hits_so_far": cache_hits,
            }
        )

    _record_gen_stats(0, 0, 0.0)

    # 2. Evolutionary + Surrogate-Assisted Generations
    surrogate = GaussianProcessSurrogate(length_scale=0.45, signal_var=1.0, noise_var=1e-3)
    pool_multiplier = 3

    for gen in range(1, generations + 1):
        pool_size = pop_size * pool_multiplier
        cand_genomes: list[np.ndarray] = []
        novel_indices: list[int] = []

        for idx_c in range(pool_size):
            p1 = _tournament_select(population, rng)
            p2 = _tournament_select(population, rng)
            child_g = codec.crossover_and_mutate(
                p1["_genome"],
                p2["_genome"],
                rng=rng,
                mut_rate=0.25 if gen < generations else 0.18,
            )
            cand_genomes.append(child_g)
            c_hash = _canonical_plan_hash(codec.decode(child_g))
            if c_hash in plan_cache:
                cache_hits += 1
            else:
                novel_indices.append(idx_c)

        surrogate_screened_count += len(cand_genomes)
        mean_ei_gen = 0.0

        # Pre-screen candidate pool via ParEGO-style GP Expected Improvement across 3 objectives + CV penalty
        if len(gp_History_X) >= 3 and len(novel_indices) > pop_size:
            x_hist = np.vstack(gp_History_X)
            raw_obj = np.asarray(gp_History_Obj, dtype=float)
            c_scale = max(float(np.ptp(raw_obj[:, 0])), 1000.0)
            d_scale = max(float(np.ptp(raw_obj[:, 1])), 0.25)
            e_scale = max(float(np.ptp(raw_obj[:, 2])), 250.0)
            c_min, d_min, e_min = float(np.min(raw_obj[:, 0])), float(np.min(raw_obj[:, 1])), float(np.min(raw_obj[:, 2]))

            x_cand_norm = np.vstack([codec.normalize(cand_genomes[i]) for i in novel_indices])
            ei_accum = np.zeros(len(novel_indices), dtype=float)

            # Evaluate EI across 3 diverse Pareto weight vectors: cost-focused, balanced, drift-focused
            weight_sets = ((0.60, 0.25, 0.15), (0.35, 0.45, 0.20), (0.15, 0.75, 0.10))
            for wc, wd, we in weight_sets:
                y_scalar = (
                    wc * (raw_obj[:, 0] - c_min) / c_scale
                    + wd * (raw_obj[:, 1] - d_min) / d_scale
                    + we * (raw_obj[:, 2] - e_min) / e_scale
                    + 2.5 * raw_obj[:, 3]
                )
                surrogate.fit(x_hist, y_scalar)
                y_best = float(np.min(y_scalar))
                ei_vec = surrogate.expected_improvement(x_cand_norm, y_best=y_best, xi=0.01)
                ei_accum += ei_vec / float(len(weight_sets))

            ranked_local = np.argsort(-ei_accum)[:pop_size]
            mean_ei_gen = float(np.mean(ei_accum[ranked_local])) if ranked_local.size > 0 else 0.0
            selected_genomes = [cand_genomes[novel_indices[int(r)]] for r in ranked_local]
        else:
            chosen_idx = novel_indices[:pop_size]
            if len(chosen_idx) < pop_size:
                extras = [i for i in range(pool_size) if i not in chosen_idx][: pop_size - len(chosen_idx)]
                chosen_idx.extend(extras)
            selected_genomes = [cand_genomes[i] for i in chosen_idx]

        offspring = [_evaluate_candidate(g) for g in selected_genomes]

        # Elitist (mu + lambda) NSGA-II survival with deduplication by plan_hash
        combined_by_hash: dict[str, dict[str, Any]] = {}
        for ind in population + offspring:
            combined_by_hash[ind["plan_hash"]] = ind
        combined = list(combined_by_hash.values())

        comb_fronts = fast_non_dominated_sort(combined)
        next_pop: list[dict[str, Any]] = []
        for f_idx_list in comb_fronts:
            assign_crowding_distance(combined, f_idx_list)
            if len(next_pop) + len(f_idx_list) <= pop_size:
                next_pop.extend(combined[i] for i in f_idx_list)
            else:
                needed = pop_size - len(next_pop)
                sorted_f = sorted(
                    f_idx_list,
                    key=lambda idx: float(combined[idx].get("_crowding_sort", 0.0)),
                    reverse=True,
                )
                next_pop.extend(combined[i] for i in sorted_f[:needed])
                break

        population = next_pop
        fronts = fast_non_dominated_sort(population)
        for f in fronts:
            assign_crowding_distance(population, f)
        _record_gen_stats(gen, len(cand_genomes), mean_ei_gen)

    # 3. Extract global non-dominated archive across all unique evaluated designs in plan_cache
    all_evaluated = [dict(v) for v in plan_cache.values()]
    archive_fronts = fast_non_dominated_sort(all_evaluated)
    for f in archive_fronts:
        assign_crowding_distance(all_evaluated, f)

    pareto_raw = [all_evaluated[i] for i in archive_fronts[0]] if archive_fronts else []
    pareto_raw.sort(key=lambda x: (float(x["cost_usd"]), float(x["max_drift_pct"])))
    pareto_solutions = [_export_solution(item) for item in pareto_raw]

    feasible_all = [item for item in all_evaluated if item["feasible"]]
    best_cheapest_passing = (
        _export_solution(
            min(
                feasible_all,
                key=lambda x: (float(x["cost_usd"]), float(x["max_drift_pct"])),
            )
        )
        if feasible_all
        else None
    )

    drift_pool = feasible_all if feasible_all else [x for x in all_evaluated if x["converged"]] or all_evaluated
    best_lowest_drift = (
        _export_solution(
            min(
                drift_pool,
                key=lambda x: (float(x["max_drift_pct"]), float(x["cost_usd"])),
            )
        )
        if drift_pool
        else None
    )

    balanced_pool = [p for p in pareto_raw if p["feasible"]] or pareto_raw
    if balanced_pool:
        c_vals = [float(p["cost_usd"]) for p in balanced_pool]
        d_vals = [float(p["max_drift_pct"]) for p in balanced_pool]
        e_vals = [float(p["embodied_carbon_kg_co2e"]) for p in balanced_pool]
        c_lo, c_span = min(c_vals), max(max(c_vals) - min(c_vals), 1.0)
        d_lo, d_span = min(d_vals), max(max(d_vals) - min(d_vals), 0.01)
        e_lo, e_span = min(e_vals), max(max(e_vals) - min(e_vals), 1.0)
        best_balanced = _export_solution(
            min(
                balanced_pool,
                key=lambda p: math.sqrt(
                    0.35 * (((float(p["cost_usd"]) - c_lo) / c_span) ** 2)
                    + 0.45 * (((float(p["max_drift_pct"]) - d_lo) / d_span) ** 2)
                    + 0.20 * (((float(p["embodied_carbon_kg_co2e"]) - e_lo) / e_span) ** 2)
                ),
            )
        )
    else:
        best_balanced = None

    return {
        "building_id": building.id or building.name,
        "ground_motion_id": gm.id,
        "site_class": sc,
        "city_id": city_id,
        "constraints": resolved_constraints.model_dump(),
        "baseline": baseline_summary,
        "pareto_solutions": pareto_solutions,
        "best_balanced": best_balanced,
        "best_cheapest_passing": best_cheapest_passing,
        "best_lowest_drift": best_lowest_drift,
        "generations_history": generations_history,
        "evaluations_count": evaluations_count,
        "cache_hits": cache_hits,
        "surrogate_screened_count": surrogate_screened_count,
    }
