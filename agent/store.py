"""Thread-safe RunStore backed by local SQLite persistence and optional Cloud Firestore."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunStore:
    """Thread-safe repository of simulation runs with in-memory cache, SQLite persistence, and optional Firestore."""

    def __init__(self, db_path: str = "data/seismicguard.db") -> None:
        self._lock = threading.RLock()
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.runs: dict[str, dict[str, Any]] = {}

        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._load_existing_runs()

        self._firestore_client: Any = None
        self.db_backend: str = "sqlite"
        if os.getenv("USE_FIRESTORE", "").strip() == "1":
            try:
                from google.cloud import firestore  # type: ignore

                self._firestore_client = firestore.Client()
                self.db_backend = "firestore"
            except Exception:
                self._firestore_client = None
                self.db_backend = "sqlite"

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    archetype_id TEXT NOT NULL,
                    ground_motion_id TEXT NOT NULL,
                    best_run_id TEXT,
                    best_drift_pct REAL,
                    best_cost_usd REAL,
                    passes_code INTEGER NOT NULL DEFAULT 0,
                    run_count INTEGER NOT NULL DEFAULT 0,
                    fragility_json TEXT,
                    pushover_json TEXT,
                    city_id TEXT,
                    risk_category TEXT,
                    masonry_infill INTEGER
                )
                """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    iteration INTEGER NOT NULL,
                    label TEXT NOT NULL,
                    building_spec_json TEXT NOT NULL,
                    ground_motion_id TEXT NOT NULL,
                    braces_json TEXT NOT NULL,
                    dampers_json TEXT NOT NULL DEFAULT '[]',
                    jackets_json TEXT NOT NULL DEFAULT '[]',
                    source_ifc_path TEXT,
                    boq_json TEXT NOT NULL DEFAULT '{}',
                    red_team_json TEXT,
                    base_isolation_json TEXT,
                    summary_json TEXT NOT NULL,
                    telemetry_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    bcp_hazard_json TEXT,
                    phasing_json TEXT
                )
                """)
            # Safe schema migration for existing SQLite databases
            existing_session_cols = {
                row["name"]
                for row in cur.execute("PRAGMA table_info(sessions)").fetchall()
            }
            if "fragility_json" not in existing_session_cols:
                cur.execute("ALTER TABLE sessions ADD COLUMN fragility_json TEXT")
            if "pushover_json" not in existing_session_cols:
                cur.execute("ALTER TABLE sessions ADD COLUMN pushover_json TEXT")
            if "city_id" not in existing_session_cols:
                cur.execute("ALTER TABLE sessions ADD COLUMN city_id TEXT")
            if "risk_category" not in existing_session_cols:
                cur.execute("ALTER TABLE sessions ADD COLUMN risk_category TEXT")
            if "masonry_infill" not in existing_session_cols:
                cur.execute("ALTER TABLE sessions ADD COLUMN masonry_infill INTEGER")

            existing_cols = {
                row["name"] for row in cur.execute("PRAGMA table_info(runs)").fetchall()
            }
            migrations = [
                ("dampers_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("jackets_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("source_ifc_path", "TEXT"),
                ("boq_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("red_team_json", "TEXT"),
                ("base_isolation_json", "TEXT"),
                ("bcp_hazard_json", "TEXT"),
                ("phasing_json", "TEXT"),
            ]
            for col_name, col_def in migrations:
                if col_name not in existing_cols:
                    cur.execute(f"ALTER TABLE runs ADD COLUMN {col_name} {col_def}")
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_runs_session_iter ON runs (session_id, iteration)"
            )
            cur.execute("""
                CREATE TABLE IF NOT EXISTS portfolios (
                    portfolio_id TEXT PRIMARY KEY,
                    created_at TEXT,
                    ground_motion_id TEXT,
                    budget_usd REAL,
                    payload_json TEXT
                )
                """)
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_portfolios_created ON portfolios (created_at DESC)"
            )
            self._conn.commit()

    def _row_to_run(self, row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "run_id": row["run_id"],
            "session_id": row["session_id"],
            "iteration": int(row["iteration"]),
            "label": row["label"],
            "building_spec": json.loads(row["building_spec_json"]),
            "ground_motion_id": row["ground_motion_id"],
            "braces": json.loads(row["braces_json"]),
            "dampers": (
                json.loads(row["dampers_json"])
                if "dampers_json" in keys and row["dampers_json"]
                else []
            ),
            "jackets": (
                json.loads(row["jackets_json"])
                if "jackets_json" in keys and row["jackets_json"]
                else []
            ),
            "source_ifc_path": (
                row["source_ifc_path"] if "source_ifc_path" in keys else None
            ),
            "boq": (
                json.loads(row["boq_json"])
                if "boq_json" in keys and row["boq_json"]
                else {}
            ),
            "red_team_report": (
                json.loads(row["red_team_json"])
                if "red_team_json" in keys and row["red_team_json"]
                else None
            ),
            "base_isolation": (
                json.loads(row["base_isolation_json"])
                if "base_isolation_json" in keys and row["base_isolation_json"]
                else None
            ),
            "phasing_schedule": (
                json.loads(row["phasing_json"])
                if "phasing_json" in keys and row["phasing_json"]
                else {}
            ),
            "summary": json.loads(row["summary_json"]),
            "telemetry": json.loads(row["telemetry_json"]),
        }

    def _load_existing_runs(self) -> None:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM runs ORDER BY iteration ASC"
            ).fetchall()
            for row in rows:
                record = self._row_to_run(row)
                self.runs[record["run_id"]] = record

    def _mirror_session_to_firestore(self, session_doc: dict[str, Any]) -> None:
        if self._firestore_client is None:
            return
        try:
            self._firestore_client.collection("seismic_sessions").document(
                session_doc["session_id"]
            ).set(session_doc, merge=True)
        except Exception:
            # Keep local SQLite authoritative if Firestore network/permissions are unavailable.
            pass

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
        dampers: list[dict[str, Any]] | None = None,
        jackets: list[dict[str, Any]] | None = None,
        source_ifc_path: str | None = None,
        boq: dict[str, Any] | None = None,
        red_team_report: dict[str, Any] | None = None,
        base_isolation: dict[str, Any] | None = None,
        phasing_schedule: dict[str, Any] | None = None,
    ) -> str:
        """Persist a simulation run to memory, SQLite, and optional Firestore; return run_id."""
        with self._lock:
            resolved_id = run_id or f"run_{iteration}_{uuid4().hex[:8]}"
            now = _utc_now_iso()
            dampers_list = list(dampers or [])
            jackets_list = list(jackets or [])
            boq_dict = dict(boq or summary.get("boq") or {})
            phasing_dict = dict(phasing_schedule or summary.get("phasing_schedule") or {})
            record = {
                "run_id": resolved_id,
                "session_id": session_id,
                "iteration": iteration,
                "label": label,
                "building_spec": building_spec,
                "ground_motion_id": ground_motion_id,
                "braces": braces,
                "dampers": dampers_list,
                "jackets": jackets_list,
                "source_ifc_path": source_ifc_path,
                "boq": boq_dict,
                "red_team_report": red_team_report,
                "base_isolation": base_isolation,
                "phasing_schedule": phasing_dict,
                "summary": summary,
                "telemetry": telemetry,
            }
            self.runs[resolved_id] = record

            self._conn.execute(
                """
                INSERT OR REPLACE INTO runs (
                    run_id, session_id, iteration, label, building_spec_json,
                    ground_motion_id, braces_json, dampers_json, jackets_json,
                    source_ifc_path, boq_json, red_team_json, base_isolation_json, phasing_json, summary_json, telemetry_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_id,
                    session_id,
                    int(iteration),
                    label,
                    json.dumps(building_spec),
                    ground_motion_id,
                    json.dumps(braces),
                    json.dumps(dampers_list),
                    json.dumps(jackets_list),
                    source_ifc_path,
                    json.dumps(boq_dict),
                    (
                        json.dumps(red_team_report)
                        if red_team_report is not None
                        else None
                    ),
                    (
                        json.dumps(base_isolation)
                        if base_isolation is not None
                        else None
                    ),
                    json.dumps(phasing_dict),
                    json.dumps(summary),
                    json.dumps(telemetry),
                    now,
                ),
            )

            session_runs = self.list_session_runs(session_id)
            best = self.get_best_passing_run(session_id)
            fallback_run = min(
                session_runs,
                key=lambda r: float(r["summary"].get("max_drift_pct", float("inf"))),
            )
            chosen = best or fallback_run
            archetype_id = str(
                building_spec.get("id") or building_spec.get("name") or "custom"
            )

            existing = self._conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            created_at = existing["created_at"] if existing else now
            fragility_json = (
                existing["fragility_json"]
                if existing and "fragility_json" in existing.keys()
                else None
            )

            best_drift = float(chosen["summary"].get("max_drift_pct", 0.0))
            best_cost = float(chosen["summary"].get("estimated_retrofit_cost_usd", 0.0))
            passes_code = 1 if best is not None else 0

            self._conn.execute(
                """
                INSERT OR REPLACE INTO sessions (
                    session_id, created_at, updated_at, archetype_id, ground_motion_id,
                    best_run_id, best_drift_pct, best_cost_usd, passes_code, run_count, fragility_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    created_at,
                    now,
                    archetype_id,
                    ground_motion_id,
                    chosen["run_id"],
                    best_drift,
                    best_cost,
                    passes_code,
                    len(session_runs),
                    fragility_json,
                ),
            )
            self._conn.commit()

            self._mirror_session_to_firestore(
                {
                    "session_id": session_id,
                    "created_at": created_at,
                    "updated_at": now,
                    "archetype_id": archetype_id,
                    "ground_motion_id": ground_motion_id,
                    "best_run_id": chosen["run_id"],
                    "best_drift_pct": best_drift,
                    "best_cost_usd": best_cost,
                    "passes_code": bool(passes_code),
                    "run_count": len(session_runs),
                    "winning_summary": chosen["summary"],
                }
            )
            return resolved_id

    def update_run_red_team(self, run_id: str, report: dict[str, Any]) -> None:
        """Persist the Red-Team adversarial stress-test report for an existing run."""
        with self._lock:
            run = self.get_run(run_id)
            if run is None:
                raise KeyError(f"Run '{run_id}' not found in RunStore.")
            run["red_team_report"] = report
            run["summary"]["red_team_passed"] = bool(report.get("red_team_passed"))
            self._conn.execute(
                "UPDATE runs SET red_team_json = ?, summary_json = ? WHERE run_id = ?",
                (json.dumps(report), json.dumps(run["summary"]), run_id),
            )
            self._conn.commit()

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        """Retrieve a full simulation run (including 3D telemetry) by run_id."""
        with self._lock:
            cached = self.runs.get(run_id)
            if cached is not None:
                return cached
            row = self._conn.execute(
                "SELECT * FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if row is None:
                return None
            record = self._row_to_run(row)
            self.runs[run_id] = record
            return record

    def list_session_runs(self, session_id: str) -> list[dict[str, Any]]:
        """List all runs recorded for session_id sorted by iteration ascending."""
        with self._lock:
            matches = [r for r in self.runs.values() if r["session_id"] == session_id]
            if not matches:
                rows = self._conn.execute(
                    "SELECT * FROM runs WHERE session_id = ? ORDER BY iteration ASC",
                    (session_id,),
                ).fetchall()
                for row in rows:
                    rec = self._row_to_run(row)
                    self.runs[rec["run_id"]] = rec
                    matches.append(rec)
            matches.sort(key=lambda r: int(r["iteration"]))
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

    def save_session_fragility(
        self, session_id: str, fragility_data: dict[str, Any]
    ) -> None:
        """Persist fragility analysis JSON in SQLite sessions table and mirror economics to Firestore."""
        with self._lock:
            now = _utc_now_iso()
            cur = self._conn.execute(
                "UPDATE sessions SET fragility_json = ?, updated_at = ? WHERE session_id = ?",
                (json.dumps(fragility_data), now, session_id),
            )
            if cur.rowcount == 0:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO sessions (
                        session_id, created_at, updated_at, archetype_id, ground_motion_id, fragility_json
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, now, now, "custom", "unknown", json.dumps(fragility_data)),
                )
            self._conn.commit()
            if self._firestore_client is not None:
                try:
                    summary_doc = {
                        "session_id": session_id,
                        "updated_at": now,
                        "fragility_economics": fragility_data.get("economics", {}),
                        "economics": fragility_data.get("economics", {}),
                    }
                    self._firestore_client.collection("seismic_sessions").document(
                        session_id
                    ).set(summary_doc, merge=True)
                except Exception:
                    pass

    def get_session_fragility(self, session_id: str) -> dict[str, Any] | None:
        """Fetch persisted fragility analysis JSON for session_id."""
        with self._lock:
            row = self._conn.execute(
                "SELECT fragility_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is not None and row["fragility_json"] is not None:
                try:
                    return json.loads(row["fragility_json"])
                except Exception:
                    return None
            return None

    def save_session_pushover(
        self, session_id: str, data: dict[str, Any]
    ) -> None:
        """Persist pushover analysis JSON in SQLite sessions table."""
        with self._lock:
            now = _utc_now_iso()
            payload = json.dumps(data)
            cur = self._conn.execute(
                "UPDATE sessions SET pushover_json = ?, updated_at = ? WHERE session_id = ?",
                (payload, now, session_id),
            )
            if cur.rowcount == 0:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO sessions (
                        session_id, created_at, updated_at, archetype_id, ground_motion_id, pushover_json
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, now, now, "custom", "unknown", payload),
                )
            self._conn.commit()

    def get_session_pushover(self, session_id: str) -> dict[str, Any] | None:
        """Fetch persisted pushover analysis JSON for session_id."""
        with self._lock:
            row = self._conn.execute(
                "SELECT pushover_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is not None and row["pushover_json"] is not None:
                try:
                    return json.loads(row["pushover_json"])
                except Exception:
                    return None
            return None

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        """List persisted past audit sessions from SQLite ordered by most recent first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [
                {
                    "session_id": row["session_id"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "archetype_id": row["archetype_id"],
                    "ground_motion_id": row["ground_motion_id"],
                    "best_run_id": row["best_run_id"],
                    "best_drift_pct": row["best_drift_pct"],
                    "best_cost_usd": row["best_cost_usd"],
                    "passes_code": bool(row["passes_code"]),
                    "run_count": int(row["run_count"]),
                }
                for row in rows
            ]

    def get_next_iteration(self, session_id: str) -> int:
        """Return the next sequential iteration number for a session."""
        runs = self.list_session_runs(session_id)
        if not runs:
            return 0
        return max(int(r.get("iteration", 0)) for r in runs) + 1

    def get_session_context(self, session_id: str) -> dict[str, Any] | None:
        """Return resolved session metadata (building_spec, ground_motion_id, site_class, aftershock, source_ifc_path, constraints)."""
        runs = self.list_session_runs(session_id)
        if not runs:
            return None
        baseline = next((r for r in runs if int(r.get("iteration", -1)) == 0), runs[0])
        latest = runs[-1]
        base_summary = baseline.get("summary") or {}
        latest_summary = latest.get("summary") or {}

        site_class = str(
            latest_summary.get("site_class") or base_summary.get("site_class") or "D"
        )
        aftershock = bool(
            latest_summary["aftershock_enabled"]
            if "aftershock_enabled" in latest_summary
            else base_summary.get("aftershock_enabled", False)
        )
        source_ifc_path = baseline.get("source_ifc_path") or latest.get("source_ifc_path")
        constraints = {
            "target_drift_pct": float(base_summary.get("code_limit_drift_pct", 2.0)),
            "max_base_shear_ratio": None,
        }
        return {
            "session_id": session_id,
            "building_spec": baseline["building_spec"],
            "ground_motion_id": latest.get("ground_motion_id")
            or baseline.get("ground_motion_id"),
            "site_class": site_class,
            "aftershock": aftershock,
            "source_ifc_path": source_ifc_path,
            "constraints": constraints,
            "baseline_run": baseline,
            "latest_run": latest,
            "runs": runs,
            "next_iteration": max(int(r.get("iteration", 0)) for r in runs) + 1,
        }

    def save_portfolio(self, data: dict[str, Any]) -> str:
        """Persist a municipal portfolio triage result to SQLite; return portfolio_id."""
        with self._lock:
            portfolio_id = str(data.get("portfolio_id") or f"port_{uuid4().hex[:10]}")
            created_at = str(data.get("created_at") or _utc_now_iso())
            payload = dict(data)
            payload["portfolio_id"] = portfolio_id
            payload["created_at"] = created_at
            ground_motion_id = str(payload.get("ground_motion_id") or "")
            summary = payload.get("summary") or {}
            budget_usd = float(summary.get("budget_usd", payload.get("budget_usd", 0.0)))

            self._conn.execute(
                """
                INSERT OR REPLACE INTO portfolios (
                    portfolio_id, created_at, ground_motion_id, budget_usd, payload_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    portfolio_id,
                    created_at,
                    ground_motion_id,
                    budget_usd,
                    json.dumps(payload),
                ),
            )
            self._conn.commit()
            return portfolio_id

    def get_portfolio(self, portfolio_id: str) -> dict[str, Any] | None:
        """Retrieve a persisted municipal portfolio triage result by portfolio_id."""
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM portfolios WHERE portfolio_id = ?",
                (portfolio_id,),
            ).fetchone()
            if row is None or row["payload_json"] is None:
                return None
            try:
                return json.loads(row["payload_json"])
            except Exception:
                return None

    def list_portfolios(self, limit: int = 20) -> list[dict[str, Any]]:
        """List persisted municipal portfolio triage runs ordered by most recent first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT portfolio_id, created_at, ground_motion_id, budget_usd, payload_json "
                "FROM portfolios ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            results: list[dict[str, Any]] = []
            for row in rows:
                try:
                    payload = json.loads(row["payload_json"]) if row["payload_json"] else {}
                except Exception:
                    payload = {}
                results.append(
                    {
                        "portfolio_id": row["portfolio_id"],
                        "created_at": row["created_at"],
                        "ground_motion_id": row["ground_motion_id"],
                        "budget_usd": float(row["budget_usd"] or 0.0),
                        "objective": payload.get("objective", "lives_and_value"),
                        "summary": payload.get("summary", {}),
                    }
                )
            return results


run_store = RunStore()
