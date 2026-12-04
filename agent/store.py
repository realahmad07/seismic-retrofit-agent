"""Thread-safe RunStore backed by local SQLite persistence and optional Cloud Firestore."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import stat
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar
from uuid import uuid4

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = "data/seismicguard.db"
MAX_SEED_COPY_BYTES = 50 * 1024 * 1024  # 50 MB cap to keep /tmp & serverless cold starts safe

_T = TypeVar("_T")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_serverless_env() -> bool:
    """Return True when running in a read-only serverless environment such as Vercel or AWS Lambda."""
    return bool(
        os.environ.get("VERCEL")
        or os.environ.get("VERCEL_ENV")
        or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
    )


def get_fallback_root() -> Path:
    """Return the writable temporary root directory for SeismicGuard runtime artifacts."""
    root = Path(tempfile.gettempdir()) / "seismicguard"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _is_dir_writable(directory: Path) -> bool:
    """Actively probe directory writability by creating and removing a tiny temp file."""
    probe_path: Path | None = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe_path = directory / f".sg_write_probe_{os.getpid()}_{uuid4().hex[:8]}"
        probe_path.write_bytes(b"ok")
        probe_path.unlink(missing_ok=True)
        return True
    except OSError:
        if probe_path is not None:
            try:
                probe_path.unlink(missing_ok=True)
            except OSError:
                pass
        return False


def _is_file_writable(path: Path) -> bool:
    """Actively probe whether an existing file (and any SQLite sidecars) can be opened for writing."""
    if not path.exists():
        return True
    try:
        with open(path, "r+b"):
            pass
    except OSError:
        return False
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(f"{path}{suffix}")
        if sidecar.exists():
            try:
                with open(sidecar, "r+b"):
                    pass
            except OSError:
                return False
    return True


def _ensure_file_writable(path: Path) -> None:
    """Ensure copied DB files do not retain read-only flags (important on Windows & read-only mounts)."""
    try:
        if path.exists():
            mode = path.stat().st_mode
            os.chmod(path, mode | stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def resolve_writable_dir(preferred: str | os.PathLike[str], fallback_subdir: str) -> Path:
    """Return `preferred` when writable (and not serverless), otherwise `<tempdir>/seismicguard/<fallback_subdir>`."""
    if not is_serverless_env():
        pref_path = Path(preferred)
        if _is_dir_writable(pref_path):
            return pref_path
    fallback = get_fallback_root() / fallback_subdir
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _is_readonly_sqlite_error(exc: BaseException) -> bool:
    """Return True if `exc` indicates a read-only or unwritable SQLite database/filesystem."""
    if isinstance(exc, (PermissionError, OSError)):
        return True
    if isinstance(exc, sqlite3.OperationalError):
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "readonly",
                "read-only",
                "attempt to write",
                "unable to open database",
                "cantopen",
                "disk i/o error",
                "permission denied",
            )
        )
    return False


def _probe_sqlite_writable(conn: sqlite3.Connection) -> None:
    """Execute a lightweight write transaction against SQLite to prove page-1 and journal writability."""
    cur = conn.cursor()
    row = cur.execute("PRAGMA user_version").fetchone()
    uv = int(row[0]) if row is not None else 0
    cur.execute(f"PRAGMA user_version = {uv}")
    conn.commit()


def _copy_seed_db_if_applicable(src: Path, dst: Path) -> bool:
    """Copy a small/moderate existing seed DB into writable `dst` if `dst` does not already exist."""
    if dst.exists() and dst.stat().st_size > 0:
        _ensure_file_writable(dst)
        return False
    try:
        if not src.is_file():
            return False
        size = src.stat().st_size
        if size <= 0 or size > MAX_SEED_COPY_BYTES:
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        _ensure_file_writable(dst)
        src_wal = Path(f"{src}-wal")
        if src_wal.is_file() and src_wal.stat().st_size <= MAX_SEED_COPY_BYTES:
            dst_wal = Path(f"{dst}-wal")
            shutil.copyfile(src_wal, dst_wal)
            _ensure_file_writable(dst_wal)
        return True
    except OSError as exc:
        logger.warning("Could not copy seed SQLite DB from %s to %s: %s", src, dst, exc)
        return False


class RunStore:
    """Thread-safe repository of simulation runs with in-memory cache, SQLite persistence, and optional Firestore."""

    def __init__(self, db_path: str | os.PathLike[str] | None = None) -> None:
        self._lock = threading.RLock()
        if db_path is None:
            env_db = os.environ.get("SEISMICGUARD_DB_PATH", "").strip()
            raw_path = env_db or DEFAULT_DB_PATH
            self._is_default_path = not bool(env_db)
        else:
            raw_path = str(db_path)
            self._is_default_path = raw_path.replace("\\", "/") == DEFAULT_DB_PATH

        self._requested_db_path = Path(raw_path)
        self.db_path = self._requested_db_path
        self.fallback_used = False
        self.runs: dict[str, dict[str, Any]] = {}

        self._conn = self._open_initial_connection(raw_path)
        # Lazy-load runs on demand via get_run() / list_session_runs() instead of
        # reading hundreds of MB of telemetry JSON into RAM on every import/startup.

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

    def _compute_fallback_db_path(self, *, force_unique: bool = False) -> Path:
        fallback_dir = get_fallback_root()
        if not force_unique and self._is_default_path:
            return fallback_dir / "seismicguard.db"
        if force_unique:
            return fallback_dir / f"seismicguard_rt_{os.getpid()}_{uuid4().hex[:8]}.db"
        try:
            key = str(self._requested_db_path.resolve())
        except OSError:
            key = str(self._requested_db_path)
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]
        stem = self._requested_db_path.stem or "seismicguard"
        return fallback_dir / f"{stem}_{digest}.db"

    def _open_verified_connection(self, target: Path) -> sqlite3.Connection:
        """Open SQLite at `target`, initialize schema, and verify write access."""
        if str(target) != ":memory:":
            if not _is_dir_writable(target.parent):
                raise PermissionError(f"SQLite directory is not writable: {target.parent}")
            if not _is_file_writable(target):
                raise PermissionError(f"SQLite database file is not writable: {target}")
        conn = sqlite3.connect(str(target), check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            self._init_schema_on(conn)
            _probe_sqlite_writable(conn)
            return conn
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            raise

    def _open_initial_connection(self, raw_path: str) -> sqlite3.Connection:
        if raw_path == ":memory:":
            self.db_path = Path(":memory:")
            return self._open_verified_connection(self.db_path)

        requested = Path(raw_path)
        prefer_fallback = self._is_default_path and is_serverless_env()

        if not prefer_fallback:
            try:
                conn = self._open_verified_connection(requested)
                self.db_path = requested
                self.fallback_used = False
                return conn
            except Exception as exc:
                if not _is_readonly_sqlite_error(exc):
                    raise
                logger.warning(
                    "SQLite DB path '%s' is not writable (%s); falling back to temporary writable storage.",
                    requested,
                    exc,
                )

        # Fallback 1: writable directory under <tempdir>/seismicguard
        try:
            fallback_path = self._compute_fallback_db_path(force_unique=False)
            _copy_seed_db_if_applicable(requested, fallback_path)
            conn = self._open_verified_connection(fallback_path)
            self.db_path = fallback_path
            self.fallback_used = True
            return conn
        except Exception as exc:
            logger.warning(
                "Fallback SQLite path under tempdir failed (%s); falling back to in-memory SQLite.",
                exc,
            )

        # Fallback 2: ultimate in-memory SQLite database
        mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
        mem_conn.row_factory = sqlite3.Row
        if requested.is_file():
            try:
                if 0 < requested.stat().st_size <= MAX_SEED_COPY_BYTES:
                    ro_uri = f"file:{requested.resolve().as_posix()}?mode=ro&immutable=1"
                    src_conn = sqlite3.connect(ro_uri, uri=True)
                    try:
                        src_conn.backup(mem_conn)
                    finally:
                        src_conn.close()
            except Exception:
                pass
        self._init_schema_on(mem_conn)
        self.db_path = Path(":memory:")
        self.fallback_used = True
        return mem_conn

    def _migrate_to_writable_fallback(self, reason: str = "") -> None:
        """Transparently migrate a read-only/broken SQLite connection to a writable fallback DB."""
        with self._lock:
            old_conn = self._conn
            old_path = self.db_path
            old_size_ok = True
            if str(old_path) != ":memory:":
                try:
                    if old_path.is_file() and old_path.stat().st_size > MAX_SEED_COPY_BYTES:
                        old_size_ok = False
                except OSError:
                    old_size_ok = True

            # Try temp-directory SQLite file first
            try:
                candidate = self._compute_fallback_db_path(force_unique=False)
                same_as_old = False
                if str(old_path) != ":memory:":
                    try:
                        same_as_old = candidate.resolve() == old_path.resolve()
                    except OSError:
                        same_as_old = str(candidate) == str(old_path)
                if same_as_old or not _is_file_writable(candidate):
                    candidate = self._compute_fallback_db_path(force_unique=True)

                if not _is_dir_writable(candidate.parent):
                    raise PermissionError(f"Fallback dir not writable: {candidate.parent}")

                new_conn = sqlite3.connect(str(candidate), check_same_thread=False, timeout=30.0)
                new_conn.row_factory = sqlite3.Row
                try:
                    if old_size_ok:
                        try:
                            old_conn.backup(new_conn)
                        except Exception:
                            pass
                    self._init_schema_on(new_conn)
                    _probe_sqlite_writable(new_conn)
                except Exception:
                    try:
                        new_conn.close()
                    except Exception:
                        pass
                    raise

                self._conn = new_conn
                self.db_path = candidate
                self.fallback_used = True
                logger.warning(
                    "Migrated SQLite RunStore from '%s' to writable fallback '%s' (reason: %s)",
                    old_path,
                    candidate,
                    reason,
                )
                try:
                    old_conn.close()
                except Exception:
                    pass
                return
            except Exception as disk_exc:
                logger.warning(
                    "Disk fallback migration failed (%s); migrating RunStore to ':memory:'.",
                    disk_exc,
                )

            # Ultimate fallback: in-memory SQLite
            mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
            mem_conn.row_factory = sqlite3.Row
            if old_size_ok:
                try:
                    old_conn.backup(mem_conn)
                except Exception:
                    pass
            self._init_schema_on(mem_conn)
            self._conn = mem_conn
            self.db_path = Path(":memory:")
            self.fallback_used = True
            try:
                old_conn.close()
            except Exception:
                pass

    def _run_write(self, op: Callable[[], _T]) -> _T:
        """Execute a SQLite write under lock; transparently migrate and retry once on readonly errors."""
        with self._lock:
            try:
                return op()
            except Exception as exc:
                if not _is_readonly_sqlite_error(exc):
                    raise
                try:
                    self._conn.rollback()
                except Exception:
                    pass
                self._migrate_to_writable_fallback(reason=str(exc))
                return op()

    def _init_schema(self) -> None:
        with self._lock:
            self._init_schema_on(self._conn)

    def _init_schema_on(self, conn: sqlite3.Connection) -> None:
        with self._lock:
            cur = conn.cursor()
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
            if "negotiation_json" not in existing_session_cols:
                cur.execute("ALTER TABLE sessions ADD COLUMN negotiation_json TEXT")
            if "constraints_json" not in existing_session_cols:
                cur.execute("ALTER TABLE sessions ADD COLUMN constraints_json TEXT")
            if "winning_run_id" not in existing_session_cols:
                cur.execute("ALTER TABLE sessions ADD COLUMN winning_run_id TEXT")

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
                ("retrofit_plan_json", "TEXT"),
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
            cur.execute("""
                CREATE TABLE IF NOT EXISTS agent_memory (
                    memory_id TEXT PRIMARY KEY,
                    created_at TEXT,
                    session_id TEXT,
                    footprint_shape TEXT,
                    stories INTEGER,
                    site_class TEXT,
                    city_id TEXT,
                    has_soft_story INTEGER,
                    forbid_story1_braces INTEGER,
                    winning_tech TEXT,
                    max_drift_pct REAL,
                    cost_usd REAL,
                    lesson_text TEXT,
                    payload_json TEXT
                )
                """)
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_created ON agent_memory (created_at DESC)"
            )
            self._init_platform_schema(cur)
            conn.commit()

    def _init_platform_schema(self, cur: sqlite3.Cursor) -> None:
        """Platform tables: users, design versions, PEC reviews, background jobs, ADK sessions."""
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL,
                pec_license TEXT,
                pw_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS design_versions (
                version_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                version_number INTEGER NOT NULL,
                run_id TEXT,
                label TEXT,
                notes TEXT,
                author_id TEXT,
                author_name TEXT,
                snapshot_json TEXT NOT NULL,
                snapshot_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """)
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_versions_session ON design_versions (session_id, version_number)"
        )
        cur.execute("""
            CREATE TABLE IF NOT EXISTS design_reviews (
                review_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                run_id TEXT,
                version_id TEXT,
                status TEXT NOT NULL,
                submitted_by TEXT,
                submitted_by_name TEXT,
                submit_comments TEXT,
                reviewer_id TEXT,
                reviewer_name TEXT,
                pec_license TEXT,
                review_comments TEXT,
                signature_sha256 TEXT,
                created_at TEXT NOT NULL,
                decided_at TEXT
            )
            """)
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_reviews_session ON design_reviews (session_id, created_at)"
        )
        cur.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                job_type TEXT NOT NULL,
                owner_id TEXT,
                status TEXT NOT NULL,
                progress_pct REAL NOT NULL DEFAULT 0,
                message TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                result_json TEXT,
                error TEXT,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """)
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs (created_at DESC)"
        )
        cur.execute("""
            CREATE TABLE IF NOT EXISTS adk_sessions (
                app_name TEXT NOT NULL,
                user_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                session_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (app_name, user_id, session_id)
            )
            """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS adk_scoped_state (
                scope TEXT NOT NULL,
                app_name TEXT NOT NULL,
                user_id TEXT NOT NULL DEFAULT '',
                state_json TEXT NOT NULL DEFAULT '{}',
                PRIMARY KEY (scope, app_name, user_id)
            )
            """)

    # ------------------------------------------------------------------
    # Generic platform SQL helpers (used by auth_rbac, job_queue, session service)
    # ------------------------------------------------------------------
    def sql_exec(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        def _op() -> int:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return int(cur.rowcount)

        return self._run_write(_op)

    def sql_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None

    def sql_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    # ---- users ----
    def insert_user(self, rec: dict[str, Any]) -> None:
        self.sql_exec(
            "INSERT INTO users (user_id, email, full_name, role, pec_license, pw_hash, salt, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rec["user_id"], rec["email"], rec["full_name"], rec["role"],
                rec.get("pec_license"), rec["pw_hash"], rec["salt"],
                rec.get("created_at") or _utc_now_iso(),
            ),
        )

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        return self.sql_one("SELECT * FROM users WHERE email = ?", (email.strip().lower(),))

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        return self.sql_one("SELECT * FROM users WHERE user_id = ?", (user_id,))

    # ---- design versions ----
    def add_design_version(self, rec: dict[str, Any]) -> dict[str, Any]:
        version_id = rec.get("version_id") or f"ver_{uuid4().hex[:10]}"
        created = _utc_now_iso()

        def _op() -> None:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(version_number), 0) AS n FROM design_versions WHERE session_id = ?",
                (rec["session_id"],),
            ).fetchone()
            number = int(row["n"]) + 1
            self._conn.execute(
                "INSERT INTO design_versions (version_id, session_id, version_number, run_id, label, notes, "
                "author_id, author_name, snapshot_json, snapshot_hash, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    version_id, rec["session_id"], number, rec.get("run_id"), rec.get("label"),
                    rec.get("notes"), rec.get("author_id"), rec.get("author_name"),
                    rec["snapshot_json"], rec["snapshot_hash"], created,
                ),
            )
            self._conn.commit()

        self._run_write(_op)
        return self.sql_one("SELECT * FROM design_versions WHERE version_id = ?", (version_id,)) or {}

    def list_design_versions(self, session_id: str) -> list[dict[str, Any]]:
        return self.sql_all(
            "SELECT * FROM design_versions WHERE session_id = ? ORDER BY version_number ASC",
            (session_id,),
        )

    def get_design_version(self, session_id: str, ref: str) -> dict[str, Any] | None:
        row = self.sql_one(
            "SELECT * FROM design_versions WHERE session_id = ? AND version_id = ?",
            (session_id, str(ref)),
        )
        if row is None and str(ref).isdigit():
            row = self.sql_one(
                "SELECT * FROM design_versions WHERE session_id = ? AND version_number = ?",
                (session_id, int(ref)),
            )
        return row

    # ---- reviews ----
    def insert_review(self, rec: dict[str, Any]) -> dict[str, Any]:
        review_id = rec.get("review_id") or f"rev_{uuid4().hex[:10]}"
        self.sql_exec(
            "INSERT INTO design_reviews (review_id, session_id, run_id, version_id, status, submitted_by, "
            "submitted_by_name, submit_comments, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                review_id, rec["session_id"], rec.get("run_id"), rec.get("version_id"),
                rec.get("status", "PENDING_REVIEW"), rec.get("submitted_by"),
                rec.get("submitted_by_name"), rec.get("submit_comments"), _utc_now_iso(),
            ),
        )
        return self.sql_one("SELECT * FROM design_reviews WHERE review_id = ?", (review_id,)) or {}

    def decide_review(self, review_id: str, rec: dict[str, Any]) -> dict[str, Any]:
        self.sql_exec(
            "UPDATE design_reviews SET status=?, reviewer_id=?, reviewer_name=?, pec_license=?, "
            "review_comments=?, signature_sha256=?, decided_at=? WHERE review_id=?",
            (
                rec["status"], rec.get("reviewer_id"), rec.get("reviewer_name"),
                rec.get("pec_license"), rec.get("review_comments"),
                rec.get("signature_sha256"), _utc_now_iso(), review_id,
            ),
        )
        return self.sql_one("SELECT * FROM design_reviews WHERE review_id = ?", (review_id,)) or {}

    def latest_review(self, session_id: str) -> dict[str, Any] | None:
        return self.sql_one(
            "SELECT * FROM design_reviews WHERE session_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (session_id,),
        )

    def list_reviews(self, session_id: str) -> list[dict[str, Any]]:
        return self.sql_all(
            "SELECT * FROM design_reviews WHERE session_id = ? ORDER BY created_at ASC, rowid ASC",
            (session_id,),
        )

    def _row_to_run(self, row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        braces = json.loads(row["braces_json"])
        dampers = (
            json.loads(row["dampers_json"])
            if "dampers_json" in keys and row["dampers_json"]
            else []
        )
        jackets = (
            json.loads(row["jackets_json"])
            if "jackets_json" in keys and row["jackets_json"]
            else []
        )
        base_iso = (
            json.loads(row["base_isolation_json"])
            if "base_isolation_json" in keys and row["base_isolation_json"]
            else None
        )
        plan_extra = (
            json.loads(row["retrofit_plan_json"])
            if "retrofit_plan_json" in keys and row["retrofit_plan_json"]
            else None
        )
        plan_dict = (
            dict(plan_extra)
            if isinstance(plan_extra, dict)
            else {
                "braces": braces,
                "dampers": dampers,
                "jackets": jackets,
                "base_isolation": base_iso,
            }
        )
        return {
            "run_id": row["run_id"],
            "session_id": row["session_id"],
            "iteration": int(row["iteration"]),
            "label": row["label"],
            "building_spec": json.loads(row["building_spec_json"]),
            "ground_motion_id": row["ground_motion_id"],
            "braces": braces,
            "dampers": dampers,
            "jackets": jackets,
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
            "base_isolation": base_iso,
            "plan": plan_dict,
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
        retrofit_plan: dict[str, Any] | None = None,
    ) -> str:
        """Persist a simulation run to memory, SQLite, and optional Firestore; return run_id."""
        with self._lock:
            resolved_id = run_id or f"run_{iteration}_{uuid4().hex[:8]}"
            now = _utc_now_iso()
            dampers_list = list(dampers or [])
            jackets_list = list(jackets or [])
            boq_dict = dict(boq or summary.get("boq") or {})
            phasing_dict = dict(phasing_schedule or summary.get("phasing_schedule") or {})
            plan_dict = (
                dict(retrofit_plan)
                if isinstance(retrofit_plan, dict)
                else {
                    "braces": braces,
                    "dampers": dampers_list,
                    "jackets": jackets_list,
                    "base_isolation": base_isolation,
                }
            )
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
                "plan": plan_dict,
                "phasing_schedule": phasing_dict,
                "summary": summary,
                "telemetry": telemetry,
            }
            self.runs[resolved_id] = record

            def _persist() -> tuple[str, str, str, float, float, int, int, dict[str, Any]]:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO runs (
                        run_id, session_id, iteration, label, building_spec_json,
                        ground_motion_id, braces_json, dampers_json, jackets_json,
                        source_ifc_path, boq_json, red_team_json, base_isolation_json, phasing_json, retrofit_plan_json, summary_json, telemetry_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        json.dumps(plan_dict),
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
                return (
                    created_at,
                    archetype_id,
                    chosen["run_id"],
                    best_drift,
                    best_cost,
                    passes_code,
                    len(session_runs),
                    chosen["summary"],
                )

            (
                created_at,
                archetype_id,
                chosen_run_id,
                best_drift,
                best_cost,
                passes_code,
                run_count,
                chosen_summary,
            ) = self._run_write(_persist)

            self._mirror_session_to_firestore(
                {
                    "session_id": session_id,
                    "created_at": created_at,
                    "updated_at": now,
                    "archetype_id": archetype_id,
                    "ground_motion_id": ground_motion_id,
                    "best_run_id": chosen_run_id,
                    "best_drift_pct": best_drift,
                    "best_cost_usd": best_cost,
                    "passes_code": bool(passes_code),
                    "run_count": run_count,
                    "winning_summary": chosen_summary,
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

            def _op() -> None:
                self._conn.execute(
                    "UPDATE runs SET red_team_json = ?, summary_json = ? WHERE run_id = ?",
                    (json.dumps(report), json.dumps(run["summary"]), run_id),
                )
                self._conn.commit()

            self._run_write(_op)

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
            rows = self._conn.execute(
                "SELECT * FROM runs WHERE session_id = ? ORDER BY iteration ASC",
                (session_id,),
            ).fetchall()
            matches: list[dict[str, Any]] = []
            for row in rows:
                rid = row["run_id"]
                cached = self.runs.get(rid)
                if cached is not None:
                    matches.append(cached)
                else:
                    rec = self._row_to_run(row)
                    self.runs[rid] = rec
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
            payload = json.dumps(fragility_data)

            def _op() -> None:
                cur = self._conn.execute(
                    "UPDATE sessions SET fragility_json = ?, updated_at = ? WHERE session_id = ?",
                    (payload, now, session_id),
                )
                if cur.rowcount == 0:
                    self._conn.execute(
                        """
                        INSERT OR REPLACE INTO sessions (
                            session_id, created_at, updated_at, archetype_id, ground_motion_id, fragility_json
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (session_id, now, now, "custom", "unknown", payload),
                    )
                self._conn.commit()

            self._run_write(_op)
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

            def _op() -> None:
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

            self._run_write(_op)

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
            payload_json = json.dumps(payload)

            def _op() -> None:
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
                        payload_json,
                    ),
                )
                self._conn.commit()

            self._run_write(_op)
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

    def save_session_negotiation(self, session_id: str, data: dict[str, Any]) -> None:
        """Persist infeasibility negotiation payload on a session."""
        payload = json.dumps(data)

        def _op() -> None:
            self._conn.execute(
                "UPDATE sessions SET negotiation_json = ? WHERE session_id = ?",
                (payload, session_id),
            )
            self._conn.commit()

        self._run_write(_op)

    def get_session_negotiation(self, session_id: str) -> dict[str, Any] | None:
        """Retrieve persisted infeasibility negotiation payload for a session."""
        with self._lock:
            row = self._conn.execute(
                "SELECT negotiation_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None or not row["negotiation_json"]:
                return None
            try:
                return json.loads(row["negotiation_json"])
            except Exception:
                return None

    def update_session_constraints(
        self,
        session_id: str,
        updated_constraints: dict[str, Any],
        winning_run_id: str | None = None,
    ) -> None:
        """Update session constraints after user negotiation and clear infeasibility flag."""
        constraints_json = json.dumps(updated_constraints)

        def _op() -> None:
            if winning_run_id:
                self._conn.execute(
                    "UPDATE sessions SET constraints_json = ?, winning_run_id = ?, negotiation_json = NULL WHERE session_id = ?",
                    (constraints_json, winning_run_id, session_id),
                )
            else:
                self._conn.execute(
                    "UPDATE sessions SET constraints_json = ?, negotiation_json = NULL WHERE session_id = ?",
                    (constraints_json, session_id),
                )
            self._conn.commit()

        self._run_write(_op)

    def save_memory_lesson(self, record: dict[str, Any]) -> None:
        """Persist an episodic engineering lesson to SQLite (and mirror to Firestore if enabled)."""
        payload_json = json.dumps(record.get("payload") or {})
        params = (
            record["memory_id"],
            record.get("created_at") or _utc_now_iso(),
            record.get("session_id"),
            record.get("footprint_shape", "Rect"),
            int(record.get("stories") or 0),
            record.get("site_class", "D"),
            record.get("city_id"),
            1 if record.get("has_soft_story") else 0,
            1 if record.get("forbid_story1_braces") else 0,
            record.get("winning_tech", "HYBRID"),
            float(record.get("max_drift_pct") or 0.0),
            float(record.get("cost_usd") or 0.0),
            record.get("lesson_text", ""),
            payload_json,
        )

        def _op() -> None:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO agent_memory (
                    memory_id, created_at, session_id, footprint_shape, stories,
                    site_class, city_id, has_soft_story, forbid_story1_braces,
                    winning_tech, max_drift_pct, cost_usd, lesson_text, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                params,
            )
            self._conn.commit()

        self._run_write(_op)
        if getattr(self, "_firestore", None) is not None:
            try:
                self._firestore.collection("agent_memory").document(record["memory_id"]).set(record)
            except Exception:
                pass

    def list_memory_lessons(self, limit: int = 50) -> list[dict[str, Any]]:
        """List stored episodic engineering lessons ordered by most recent first."""
        if getattr(self, "_firestore", None) is not None:
            try:
                docs = (
                    self._firestore.collection("agent_memory")
                    .order_by("created_at", direction="DESCENDING")
                    .limit(int(limit))
                    .stream()
                )
                out = [d.to_dict() for d in docs if d.exists]
                if out:
                    return out
            except Exception:
                pass
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_memory ORDER BY created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            results: list[dict[str, Any]] = []
            for r in rows:
                try:
                    payload = json.loads(r["payload_json"]) if r["payload_json"] else {}
                except Exception:
                    payload = {}
                results.append(
                    {
                        "memory_id": r["memory_id"],
                        "created_at": r["created_at"],
                        "session_id": r["session_id"],
                        "footprint_shape": r["footprint_shape"],
                        "stories": r["stories"],
                        "site_class": r["site_class"],
                        "city_id": r["city_id"],
                        "has_soft_story": bool(r["has_soft_story"]),
                        "forbid_story1_braces": bool(r["forbid_story1_braces"]),
                        "winning_tech": r["winning_tech"],
                        "max_drift_pct": r["max_drift_pct"],
                        "cost_usd": r["cost_usd"],
                        "lesson_text": r["lesson_text"],
                        "payload": payload,
                    }
                )
            return results


run_store = RunStore()


# ---------------------------------------------------------------------------
# Persistent SQLite-backed Google ADK BaseSessionService (#14)
# ---------------------------------------------------------------------------
try:
    from google.adk.events import Event as _AdkEvent
    from google.adk.sessions import BaseSessionService as _AdkBaseSessionService
    from google.adk.sessions import Session as _AdkSession
    from google.adk.sessions import State as _AdkState
    from google.adk.sessions.base_session_service import (
        GetSessionConfig as _AdkGetSessionConfig,
        ListSessionsResponse as _AdkListSessionsResponse,
    )
except Exception:  # pragma: no cover - fallback if ADK not installed
    _AdkBaseSessionService = object  # type: ignore[assignment,misc]
    _AdkSession = Any  # type: ignore[assignment,misc]
    _AdkEvent = Any  # type: ignore[assignment,misc]
    _AdkState = None  # type: ignore[assignment]
    _AdkGetSessionConfig = Any  # type: ignore[assignment,misc]
    _AdkListSessionsResponse = Any  # type: ignore[assignment,misc]


def _extract_scoped_deltas(state: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    app_prefix = getattr(_AdkState, "APP_PREFIX", "app:") if _AdkState else "app:"
    user_prefix = getattr(_AdkState, "USER_PREFIX", "user:") if _AdkState else "user:"
    temp_prefix = getattr(_AdkState, "TEMP_PREFIX", "temp:") if _AdkState else "temp:"
    app_d: dict[str, Any] = {}
    user_d: dict[str, Any] = {}
    sess_d: dict[str, Any] = {}
    for k, v in (state or {}).items():
        if k.startswith(app_prefix):
            app_d[k[len(app_prefix):]] = v
        elif k.startswith(user_prefix):
            user_d[k[len(user_prefix):]] = v
        elif not k.startswith(temp_prefix):
            sess_d[k] = v
    return app_d, user_d, sess_d


class SQLiteADKSessionService(_AdkBaseSessionService):
    """Persistent SQLite-backed Google ADK SessionService (survives process restarts)."""

    def __init__(self, store: RunStore | None = None, db_path: str | None = None) -> None:
        if store is not None:
            self._store = store
        elif db_path is not None:
            self._store = RunStore(db_path=db_path)
        else:
            self._store = run_store

    def _get_scope_dict(self, scope: str, app_name: str, user_id: str = "") -> dict[str, Any]:
        row = self._store.sql_one(
            "SELECT state_json FROM adk_scoped_state WHERE scope=? AND app_name=? AND user_id=?",
            (scope, app_name, user_id),
        )
        if not row or not row.get("state_json"):
            return {}
        try:
            return json.loads(row["state_json"])
        except Exception:
            return {}

    def _merge_scope_dict(self, scope: str, app_name: str, user_id: str, delta: dict[str, Any]) -> None:
        if not delta:
            return
        cur = self._get_scope_dict(scope, app_name, user_id)
        cur.update(delta)
        self._store.sql_exec(
            "INSERT OR REPLACE INTO adk_scoped_state (scope, app_name, user_id, state_json) VALUES (?,?,?,?)",
            (scope, app_name, user_id, json.dumps(cur, default=str)),
        )

    def _hydrate_state(self, session: _AdkSession) -> _AdkSession:
        app_prefix = getattr(_AdkState, "APP_PREFIX", "app:") if _AdkState else "app:"
        user_prefix = getattr(_AdkState, "USER_PREFIX", "user:") if _AdkState else "user:"
        merged = dict(session.state or {})
        for k, v in self._get_scope_dict("app", session.app_name, "").items():
            merged[f"{app_prefix}{k}"] = v
        for k, v in self._get_scope_dict("user", session.app_name, session.user_id).items():
            merged[f"{user_prefix}{k}"] = v
        session.state = merged
        return session

    def _save_session(self, session: _AdkSession) -> None:
        app_d, user_d, sess_d = _extract_scoped_deltas(session.state)
        self._merge_scope_dict("app", session.app_name, "", app_d)
        self._merge_scope_dict("user", session.app_name, session.user_id, user_d)
        persisted = session.model_copy(update={"state": sess_d})
        self._store.sql_exec(
            "INSERT OR REPLACE INTO adk_sessions (app_name, user_id, session_id, session_json, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                session.app_name,
                session.user_id,
                session.id,
                persisted.model_dump_json(),
                float(getattr(session, "last_update_time", 0.0) or 0.0),
            ),
        )

    async def create_session(
        self,
        *,
        app_name: str,
        user_id: str,
        state: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> _AdkSession:
        import time as _time

        sid = (session_id or "").strip() or f"adk_{uuid4().hex[:12]}"
        app_d, user_d, sess_d = _extract_scoped_deltas(state)
        self._merge_scope_dict("app", app_name, "", app_d)
        self._merge_scope_dict("user", app_name, user_id, user_d)
        now_ts = _time.time()
        session = _AdkSession(
            app_name=app_name,
            user_id=user_id,
            id=sid,
            state=sess_d,
            events=[],
            last_update_time=now_ts,
        )
        self._save_session(session)
        return self._hydrate_state(session.model_copy(deep=True))

    async def get_session(
        self,
        *,
        app_name: str,
        user_id: str,
        session_id: str,
        config: _AdkGetSessionConfig | None = None,
    ) -> _AdkSession | None:
        row = self._store.sql_one(
            "SELECT session_json FROM adk_sessions WHERE app_name=? AND user_id=? AND session_id=?",
            (app_name, user_id, session_id.strip()),
        )
        if row is None:
            return None
        session = _AdkSession.model_validate_json(row["session_json"])
        events = list(session.events or [])
        if config is not None:
            if getattr(config, "after_timestamp", None) is not None:
                events = [e for e in events if float(getattr(e, "timestamp", 0.0)) >= config.after_timestamp]
            if getattr(config, "num_recent_events", None) is not None:
                events = [] if config.num_recent_events == 0 else events[-config.num_recent_events:]
        session = session.model_copy(update={"events": events})
        return self._hydrate_state(session)

    async def list_sessions(
        self,
        *,
        app_name: str,
        user_id: str | None = None,
    ) -> _AdkListSessionsResponse:
        if user_id is not None:
            rows = self._store.sql_all(
                "SELECT session_json FROM adk_sessions WHERE app_name=? AND user_id=? ORDER BY updated_at ASC",
                (app_name, user_id),
            )
        else:
            rows = self._store.sql_all(
                "SELECT session_json FROM adk_sessions WHERE app_name=? ORDER BY updated_at ASC",
                (app_name,),
            )
        sessions: list[_AdkSession] = []
        for row in rows:
            s = _AdkSession.model_validate_json(row["session_json"]).model_copy(update={"events": []})
            sessions.append(self._hydrate_state(s))
        return _AdkListSessionsResponse(sessions=sessions)

    async def delete_session(
        self,
        *,
        app_name: str,
        user_id: str,
        session_id: str,
    ) -> None:
        self._store.sql_exec(
            "DELETE FROM adk_sessions WHERE app_name=? AND user_id=? AND session_id=?",
            (app_name, user_id, session_id.strip()),
        )

    async def get_user_state(
        self,
        *,
        app_name: str,
        user_id: str,
    ) -> dict[str, Any]:
        return self._get_scope_dict("user", app_name, user_id)

    async def append_event(self, session: _AdkSession, event: _AdkEvent) -> _AdkEvent:
        if getattr(event, "partial", False):
            return event
        existing = await self.get_session(
            app_name=session.app_name,
            user_id=session.user_id,
            session_id=session.id,
        )
        if existing is None:
            # Auto-initialize if caller mutated a detached session
            self._save_session(session)
            existing = session.model_copy(deep=True)
        if any(e.id == event.id and e == event for e in existing.events):
            return event
        event = await super().append_event(session=session, event=event)
        ts = float(getattr(event, "timestamp", 0.0) or 0.0)
        if ts:
            session.last_update_time = ts
            existing.last_update_time = ts
        existing.events.append(event)
        if getattr(event, "actions", None) and getattr(event.actions, "state_delta", None):
            app_d, user_d, sess_d = _extract_scoped_deltas(event.actions.state_delta)
            self._merge_scope_dict("app", session.app_name, "", app_d)
            self._merge_scope_dict("user", session.app_name, session.user_id, user_d)
            existing.state.update(sess_d)
        self._save_session(existing)
        return event


adk_session_service = SQLiteADKSessionService(run_store)
