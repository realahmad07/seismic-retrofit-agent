"""Persistent SQLite-backed async background job queue for heavy seismic workloads (#14).

Supports:
- `submit_job(job_type, payload, owner_id=None) -> job_id`
- Live progress `%`, status polling (`PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`),
  cancellation, and result persistence across process restarts in `data/seismicguard.db`.
- Job types: `uq_monte_carlo`, `record_suite`, `nsga2_optimize`, `ida_fragility`, `district_triage`.
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable
from uuid import uuid4

from agent.store import RunStore, run_store
from engine.archetypes import get_archetype
from engine.schemas import BuildingSpec, RetrofitConstraints, RetrofitPlan

SUPPORTED_JOB_TYPES: tuple[str, ...] = (
    "uq_monte_carlo",
    "record_suite",
    "nsga2_optimize",
    "ida_fragility",
    "district_triage",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_building_and_plan(payload: dict[str, Any], store: RunStore) -> tuple[BuildingSpec, RetrofitPlan | None, dict[str, Any]]:
    """Resolve BuildingSpec & optional RetrofitPlan from session_id/run_id, building_spec, or archetype_id."""
    meta: dict[str, Any] = {}
    session_id = payload.get("session_id")
    run_id = payload.get("run_id")
    run_rec: dict[str, Any] | None = None

    if run_id:
        run_rec = store.get_run(str(run_id))
    elif session_id:
        runs = store.list_session_runs(str(session_id))
        if runs:
            run_rec = store.get_best_passing_run(str(session_id)) or runs[-1]

    if payload.get("building_spec"):
        b_raw = payload["building_spec"]
        building = b_raw if isinstance(b_raw, BuildingSpec) else BuildingSpec.model_validate(b_raw)
    elif run_rec is not None:
        building = BuildingSpec.model_validate(run_rec["building_spec"])
    else:
        arch_id = str(payload.get("archetype_id") or "lahore_soft_story_3f")
        building = get_archetype(arch_id)

    plan: RetrofitPlan | None = None
    if payload.get("retrofit_plan") is not None:
        p_raw = payload["retrofit_plan"]
        plan = p_raw if isinstance(p_raw, RetrofitPlan) else RetrofitPlan.model_validate(p_raw)
    elif run_rec is not None and int(run_rec.get("iteration", 0)) > 0:
        plan_src = run_rec.get("plan") or {
            "braces": run_rec.get("braces") or [],
            "dampers": run_rec.get("dampers") or [],
            "jackets": run_rec.get("jackets") or [],
            "base_isolation": run_rec.get("base_isolation"),
        }
        plan = RetrofitPlan.model_validate(plan_src)

    if run_rec is not None:
        meta["ground_motion_id"] = run_rec.get("ground_motion_id")
        meta["site_class"] = (run_rec.get("summary") or {}).get("site_class")
        meta["cost_usd"] = float((run_rec.get("summary") or {}).get("estimated_retrofit_cost_usd", 0.0))
    return building, plan, meta


ProgressCallback = Callable[[float, str], None]
CancelChecker = Callable[[], bool]


def _normalize_sim_site_class(site_class: str | None) -> str:
    sc = (site_class or "D").strip().upper()
    return "B" if sc == "A" else sc


def _run_uq_job(payload: dict[str, Any], store: RunStore, progress: ProgressCallback, is_cancelled: CancelChecker) -> dict[str, Any]:
    from engine.uncertainty import run_uncertainty_quantification

    progress(12.0, "Preparing LHS uncertainty parameters")
    building, plan, meta = _resolve_building_and_plan(payload, store)
    if is_cancelled():
        raise InterruptedError("Job cancelled before simulation.")
    progress(30.0, "Running OpenSeesPy Latin Hypercube samples")
    res = run_uncertainty_quantification(
        building_spec=building,
        ground_motion_id=str(payload.get("ground_motion_id") or meta.get("ground_motion_id") or "muzaffarabad_2005_z4"),
        retrofit_plan=plan,
        n_samples=int(payload.get("n_samples", 12)),
        site_class=_normalize_sim_site_class(str(payload.get("site_class") or meta.get("site_class") or "D")),
        city_id=payload.get("city_id"),
        seed=int(payload.get("seed", 42)),
        parallel=bool(payload.get("parallel", False)),
    )
    progress(95.0, "Finalizing percentiles and tornado sensitivities")
    return res


def _run_record_suite_job(payload: dict[str, Any], store: RunStore, progress: ProgressCallback, is_cancelled: CancelChecker) -> dict[str, Any]:
    from engine.record_selection import run_suite_evaluation, select_and_scale_suite

    progress(15.0, "Selecting and scaling BCP-2021 ground motion suite")
    building, plan, meta = _resolve_building_and_plan(payload, store)
    if is_cancelled():
        raise InterruptedError("Job cancelled before suite run.")
    city_id = str(payload.get("city_id") or "islamabad")
    site_class = str(payload.get("site_class") or meta.get("site_class") or "D")
    risk_category = str(payload.get("risk_category") or "II")
    n_records = int(payload.get("n_records", 7))
    if payload.get("evaluate", True):
        progress(35.0, f"Evaluating {n_records} scaled ground motions in OpenSeesPy")
        res = run_suite_evaluation(
            building_spec=building,
            retrofit_plan=plan,
            city_id=city_id,
            site_class=site_class,
            risk_category=risk_category,
            n_records=n_records,
            parallel=bool(payload.get("parallel", False)),
        )
    else:
        res = select_and_scale_suite(
            building_spec=building,
            city_id=city_id,
            site_class=site_class,
            risk_category=risk_category,
            n_records=n_records,
        )
    progress(95.0, "Aggregating ASCE 7-22 suite statistics")
    return res


def _run_nsga2_job(payload: dict[str, Any], store: RunStore, progress: ProgressCallback, is_cancelled: CancelChecker) -> dict[str, Any]:
    from agent.optimizer import optimize_retrofit_design

    progress(15.0, "Initializing NSGA-II + GP surrogate population")
    building, _plan, meta = _resolve_building_and_plan(payload, store)
    if is_cancelled():
        raise InterruptedError("Job cancelled before optimization.")
    constraints = RetrofitConstraints(
        forbid_story1_braces=bool(payload.get("forbid_story1_braces", False)),
        max_budget_usd=payload.get("max_budget_usd"),
        max_base_shear_ratio=payload.get("max_base_shear_ratio"),
        target_drift_pct=float(payload.get("target_drift_pct", 2.0)),
    )
    progress(35.0, "Evolving Pareto-optimal multi-tech retrofit designs")
    res = optimize_retrofit_design(
        building_spec=building,
        ground_motion_id=str(payload.get("ground_motion_id") or meta.get("ground_motion_id") or "muzaffarabad_2005_z4"),
        constraints=constraints,
        site_class=_normalize_sim_site_class(str(payload.get("site_class") or meta.get("site_class") or "D")),
        city_id=payload.get("city_id"),
        pop_size=int(payload.get("pop_size", 6)),
        generations=int(payload.get("generations", 2)),
        seed=int(payload.get("seed", 42)),
    )
    progress(95.0, "Ranking non-dominated Pareto archive")
    return res


def _run_fragility_job(payload: dict[str, Any], store: RunStore, progress: ProgressCallback, is_cancelled: CancelChecker) -> dict[str, Any]:
    from engine.fragility import run_parallel_fragility_analysis

    progress(15.0, "Setting up Incremental Dynamic Analysis (IDA) fragility stripe")
    building, plan, meta = _resolve_building_and_plan(payload, store)
    if is_cancelled():
        raise InterruptedError("Job cancelled before IDA run.")
    progress(35.0, "Running OpenSeesPy collapse fragility stripes")
    res = run_parallel_fragility_analysis(
        building,
        plan or RetrofitPlan(),
        str(payload.get("ground_motion_id") or meta.get("ground_motion_id") or "muzaffarabad_2005_z4"),
        site_class=_normalize_sim_site_class(str(payload.get("site_class") or meta.get("site_class") or "D")),
        retrofit_cost_usd=float(payload.get("retrofit_cost_usd", meta.get("cost_usd", 0.0))),
    )
    if payload.get("session_id"):
        store.save_session_fragility(str(payload["session_id"]), res)
    progress(95.0, "Persisting fragility curves and ROI metrics")
    return res


def _run_district_triage_job(payload: dict[str, Any], store: RunStore, progress: ProgressCallback, is_cancelled: CancelChecker) -> dict[str, Any]:
    from engine.portfolio import run_municipal_portfolio_triage

    progress(15.0, "Evaluating district building inventory")
    if is_cancelled():
        raise InterruptedError("Job cancelled before portfolio triage.")
    progress(40.0, "Running OpenSeesPy portfolio simulations and 0/1 Knapsack")
    res = run_municipal_portfolio_triage(
        budget_usd=float(payload.get("budget_usd", 25000.0)),
        ground_motion_id=str(payload.get("ground_motion_id") or "muzaffarabad_2005_z4"),
        objective=str(payload.get("objective") or "lives_and_value"),
        forbid_story1_braces=bool(payload.get("forbid_story1_braces", False)),
    )
    store.save_portfolio(res)
    progress(95.0, "Persisting municipal triage portfolio")
    return res


_DEFAULT_HANDLERS: dict[str, Callable[[dict[str, Any], RunStore, ProgressCallback, CancelChecker], dict[str, Any]]] = {
    "uq_monte_carlo": _run_uq_job,
    "record_suite": _run_record_suite_job,
    "nsga2_optimize": _run_nsga2_job,
    "ida_fragility": _run_fragility_job,
    "district_triage": _run_district_triage_job,
}


class JobQueue:
    """SQLite-backed asynchronous background job queue with ThreadPoolExecutor workers."""

    def __init__(
        self,
        store: RunStore | None = None,
        max_workers: int = 2,
    ) -> None:
        self._store = store or run_store
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(max_workers=max(1, int(max_workers)), thread_name_prefix="sg-job")
        self._futures: dict[str, Future[Any]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._handlers: dict[str, Callable[..., dict[str, Any]]] = dict(_DEFAULT_HANDLERS)

    def register_handler(
        self,
        job_type: str,
        handler: Callable[[dict[str, Any], RunStore, ProgressCallback, CancelChecker], dict[str, Any]],
    ) -> None:
        """Register a custom job handler (useful for extensions and fast unit tests)."""
        with self._lock:
            self._handlers[job_type] = handler

    def _update_row(
        self,
        job_id: str,
        *,
        status: str | None = None,
        progress_pct: float | None = None,
        message: str | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        cancel_requested: int | None = None,
    ) -> None:
        sets: list[str] = ["updated_at = ?"]
        vals: list[Any] = [_utc_now_iso()]
        if status is not None:
            sets.append("status = ?")
            vals.append(status)
        if progress_pct is not None:
            sets.append("progress_pct = ?")
            vals.append(round(float(max(0.0, min(100.0, progress_pct))), 2))
        if message is not None:
            sets.append("message = ?")
            vals.append(str(message))
        if result is not None:
            sets.append("result_json = ?")
            vals.append(json.dumps(result, default=str))
        if error is not None:
            sets.append("error = ?")
            vals.append(str(error))
        if cancel_requested is not None:
            sets.append("cancel_requested = ?")
            vals.append(int(cancel_requested))
        vals.append(job_id)
        self._store.sql_exec(f"UPDATE jobs SET {', '.join(sets)} WHERE job_id = ?", tuple(vals))

    def _is_cancelled(self, job_id: str) -> bool:
        ev = self._cancel_events.get(job_id)
        if ev is not None and ev.is_set():
            return True
        row = self._store.sql_one("SELECT cancel_requested, status FROM jobs WHERE job_id = ?", (job_id,))
        return bool(row and (row.get("cancel_requested") or row.get("status") == "CANCELLED"))

    def _execute(self, job_id: str, job_type: str, payload: dict[str, Any]) -> None:
        if self._is_cancelled(job_id):
            self._update_row(job_id, status="CANCELLED", message="Cancelled before start.")
            return
        self._update_row(job_id, status="RUNNING", progress_pct=5.0, message=f"Running {job_type}")

        def _progress(pct: float, msg: str = "") -> None:
            if not self._is_cancelled(job_id):
                self._update_row(job_id, progress_pct=pct, message=msg)

        try:
            handler = self._handlers[job_type]
            result = handler(payload, self._store, _progress, lambda: self._is_cancelled(job_id))
            if self._is_cancelled(job_id):
                self._update_row(job_id, status="CANCELLED", message="Cancelled by user.")
                return
            self._update_row(
                job_id,
                status="COMPLETED",
                progress_pct=100.0,
                message="Completed successfully",
                result=result,
            )
        except InterruptedError as exc:
            self._update_row(job_id, status="CANCELLED", message=str(exc) or "Cancelled.")
        except Exception as exc:
            self._update_row(
                job_id,
                status="FAILED",
                message=f"Failed: {exc}",
                error=str(exc),
            )

    def submit_job(
        self,
        job_type: str,
        payload: dict[str, Any] | None = None,
        owner_id: str | None = None,
    ) -> str:
        """Persist a new job row as PENDING and enqueue execution on the worker pool."""
        jtype = (job_type or "").strip()
        if jtype not in self._handlers:
            raise ValueError(
                f"Unsupported job_type '{job_type}'. Supported: {sorted(self._handlers.keys())}"
            )
        job_id = f"job_{uuid4().hex[:12]}"
        now = _utc_now_iso()
        clean_payload = dict(payload or {})
        self._store.sql_exec(
            "INSERT INTO jobs (job_id, job_type, owner_id, status, progress_pct, message, payload_json, "
            "result_json, error, cancel_requested, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                job_id,
                jtype,
                owner_id,
                "PENDING",
                0.0,
                "Queued",
                json.dumps(clean_payload, default=str),
                None,
                None,
                0,
                now,
                now,
            ),
        )
        with self._lock:
            self._cancel_events[job_id] = threading.Event()
            fut = self._executor.submit(self._execute, job_id, jtype, clean_payload)
            self._futures[job_id] = fut
        return job_id

    @staticmethod
    def _format_row(row: dict[str, Any], include_result: bool = True) -> dict[str, Any]:
        payload = {}
        try:
            payload = json.loads(row.get("payload_json") or "{}")
        except Exception:
            payload = {}
        result = None
        if include_result and row.get("result_json"):
            try:
                result = json.loads(row["result_json"])
            except Exception:
                result = None
        return {
            "job_id": row["job_id"],
            "job_type": row["job_type"],
            "owner_id": row.get("owner_id"),
            "status": row["status"],
            "progress_pct": float(row.get("progress_pct", 0.0)),
            "message": row.get("message") or "",
            "payload": payload,
            "result": result,
            "error": row.get("error"),
            "cancel_requested": bool(row.get("cancel_requested", 0)),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self._store.sql_one("SELECT * FROM jobs WHERE job_id = ?", (job_id,))
        return self._format_row(row, include_result=True) if row is not None else None

    def list_jobs(self, limit: int = 50, owner_id: str | None = None) -> list[dict[str, Any]]:
        if owner_id:
            rows = self._store.sql_all(
                "SELECT * FROM jobs WHERE owner_id = ? ORDER BY created_at DESC LIMIT ?",
                (owner_id, int(limit)),
            )
        else:
            rows = self._store.sql_all(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            )
        return [self._format_row(r, include_result=False) for r in rows]

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        row = self._store.sql_one("SELECT * FROM jobs WHERE job_id = ?", (job_id,))
        if row is None:
            return None
        with self._lock:
            ev = self._cancel_events.get(job_id)
            if ev is not None:
                ev.set()
            fut = self._futures.get(job_id)
            if fut is not None:
                fut.cancel()
        if row["status"] in ("PENDING", "RUNNING"):
            self._update_row(
                job_id,
                status="CANCELLED",
                message="Cancelled by request",
                cancel_requested=1,
            )
        return self.get_job(job_id)

    def wait_for_job(self, job_id: str, timeout_s: float = 30.0) -> dict[str, Any] | None:
        """Block until job reaches a terminal state or timeout expires (helper for tests/scripts)."""
        deadline = time.monotonic() + float(timeout_s)
        while time.monotonic() < deadline:
            job = self.get_job(job_id)
            if job is None or job["status"] in ("COMPLETED", "FAILED", "CANCELLED"):
                return job
            time.sleep(0.05)
        return self.get_job(job_id)


job_queue = JobQueue(run_store, max_workers=2)


def submit_job(
    job_type: str,
    payload: dict[str, Any] | None = None,
    owner_id: str | None = None,
) -> str:
    """Module-level convenience wrapper for `job_queue.submit_job`."""
    return job_queue.submit_job(job_type=job_type, payload=payload, owner_id=owner_id)
