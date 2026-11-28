"""Thread-safe in-memory RunStore separating compact LLM metrics from heavy 3D Three.js telemetry."""

from __future__ import annotations

import threading
from typing import Any
from uuid import uuid4


class RunStore:
    """In-memory thread-safe repository of simulation runs keyed by run_id."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.runs: dict[str, dict[str, Any]] = {}

    def save_run(
        self,
        *,
        session_id: str,
        iteration: int,
        label: str,
        building_spec: dict[str, Any],
        ground_motion_id: str,
        braces: list[dict[str, Any]],
        summary: dict[str, Any],
        telemetry: dict[str, Any],
        run_id: str | None = None,
    ) -> str:
        """Persist a simulation run and return its run_id."""
        with self._lock:
            resolved_id = run_id or f"run_{iteration}_{uuid4().hex[:8]}"
            self.runs[resolved_id] = {
                "run_id": resolved_id,
                "session_id": session_id,
                "iteration": iteration,
                "label": label,
                "building_spec": building_spec,
                "ground_motion_id": ground_motion_id,
                "braces": braces,
                "summary": summary,
                "telemetry": telemetry,
            }
            return resolved_id

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        """Retrieve a full simulation run (including 3D telemetry) by run_id."""
        with self._lock:
            return self.runs.get(run_id)

    def list_session_runs(self, session_id: str) -> list[dict[str, Any]]:
        """List all runs recorded for session_id sorted by iteration ascending."""
        with self._lock:
            matches = [r for r in self.runs.values() if r["session_id"] == session_id]
            matches.sort(key=lambda r: r["iteration"])
            return matches

    def get_best_passing_run(self, session_id: str) -> dict[str, Any] | None:
        """Return the lowest-cost (then lowest-drift) BCP-2021 compliant run in session_id."""
        passing = [
            r
            for r in self.list_session_runs(session_id)
            if r.get("summary", {}).get("passes_code") is True
        ]
        if not passing:
            return None
        return min(
            passing,
            key=lambda r: (
                float(r["summary"].get("estimated_retrofit_cost_usd", float("inf"))),
                float(r["summary"].get("max_drift_pct", float("inf"))),
                int(r["iteration"]),
            ),
        )


run_store = RunStore()
