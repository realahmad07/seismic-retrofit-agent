# SeismicGuard

Autonomous 3D nonlinear seismic vulnerability assessment and cost-optimal steel bracing retrofit platform combining **OpenSeesPy**, **OpenBIM (`.ifc`)**, and **Google ADK (`google-adk`)** targeting **BCP-2021** life-safety compliance (`max_drift_pct <= 2.0%`).

---

## Architecture & End-to-End Flow

SeismicGuard separates **heavy 3D finite-element telemetry** from **LLM reasoning context**:

```mermaid
flowchart LR
    A["OpenBIM (.ifc) / Archetype"] -->|"IfcOpenShell Parser"| B["BuildingSpec (Pydantic v2)"]
    B --> C["Google ADK LlmAgent (seismic_retrofit_agent)"]
    C -->|"1. inspect_structure"| D["Session State (Bounds + Grid + GM)"]
    C -->|"2. run_baseline_simulation"| E["3D Nonlinear OpenSeesPy Solver"]
    C -->|"3. test_retrofit_design (2-4 iterations)"| E
    E -->|"135 frames (~15 fps)"| F["Thread-Safe RunStore (run_id)"]
    E -->|"Compact Metrics (< 2 KB)"| C
    C -->|"4. get_optimization_leaderboard"| F
    F -->|"Verified Telemetry + Best Run"| G["Final Engineering Report & 3D Playback"]
```

### Core Subsystems

1. **Structural Physics Engine (`engine/`)**
   - **`engine/schemas.py`**: Pydantic v2 models (`BuildingSpec`, `BraceSpec`, `GroundMotionSpec`, `SimulationResult`).
   - **`engine/archetypes.py`**: Pre-built Pakistani building archetypes (`lahore_soft_story_3f`, `islamabad_midrise_4f`, `kashmir_masonry_2f`) and deterministic broadband Kanai-Tajimi-weighted synthetic ground motions (`muzaffarabad_2005_z4`, `islamabad_margalla_z3`, `quetta_chaman_z4`).
   - **`engine/solver.py`**:
     - Genuine 3D nonlinear OpenSeesPy model (`-ndm 3 -ndf 6`, units `kN, m, s`).
     - 6x6 `Concrete01` + 8-bar perimeter `Steel02` fiber sections with torsional stiffness `-GJ`, 3-point Lobatto `dispBeamColumn` elements (`PDelta` for columns, `Linear` for beams), and `rigidDiaphragm` floor slabs.
     - Static gravity preload + modal analysis (`ops.eigen(2)` with `-fullGenLapack` fallback) and 5% Rayleigh damping.
     - `add_steel_braces()` supporting `X_BRACE`, `DIAGONAL`, and `CHEVRON` (`corotTruss`, `Steel02` `fy = 345 MPa`, `E = 200 GPa`, $\rho = 7850\text{ kg/m}^3$, $\$4.5/\text{kg}$).
     - Autonomous convergence recovery loop cycling `Newton`, `ModifiedNewton`, `KrylovNewton`, and `NewtonLineSearch` with adaptive sub-stepping (`dt/2`, `dt/4`, `dt/8`).
     - Outputs downsampled ~15 fps 3D displacement telemetry and curvature ductility plastic hinge diagnostics.

2. **OpenBIM CAD Ingestion (`engine/ifc_generator.py`, `engine/ifc_parser.py`)**
   - **`generate_sample_ifc()`**: Writes a schema-valid IFC4 3-story, 2x1 bay RC plaza (`samples/lahore_plaza_3f.ifc`) with taller ground height (`4.0m` vs `3.2m`), smaller ground-floor columns (`0.30x0.30m` vs `0.35x0.35m`), and `Pset_SeismicGuardMaterial`.
   - **`parse_ifc_to_building_spec()`**: Extracts unit scale, storey elevations / column Z-extents, 0.15m-clustered XY column grids, `IfcRectangleProfileDef` / `IfcIShapeProfileDef` member dimensions, automatic soft-story factor detection (`[0.55, 0.85]`), and BCP-2021 material fallbacks with structured warnings.

3. **Autonomous Google ADK Agent & Persistence (`agent/`)**
   - **`agent/store.py`**: Thread-safe `RunStore` backed by SQLite (`data/seismicguard.db`) and optional Cloud Firestore (`USE_FIRESTORE=1`), keeping 135-frame Three.js telemetry out of LLM prompts.
   - **`agent/tools.py`**: Four deterministic ADK `FunctionTool` wrappers (`inspect_structure`, `run_baseline_simulation`, `test_retrofit_design`, `get_optimization_leaderboard`) with strict `BraceSpec` grid-bounds checking, upper-story hinge-migration warnings, and `< 2 KB` return payloads.
   - **`agent/seismic_agent.py`**: `create_seismic_agent()` (`LlmAgent` with `GenerateContentConfig(temperature=0.2)`, no `output_schema`) and async SSE generator `run_retrofit_session_stream()` yielding `tool_call`, `tool_result`, `agent_thought`, and `final_report` events.

4. **FastAPI SSE Backend & Three.js 3D HUD (`app.py`, `static/`)**
   - **`app.py`**: Serves the web HUD at `/`, exposes `/api/health`, `/api/catalog`, `/api/upload-ifc`, `/api/agent/stream` (SSE with 10s heartbeats), `/api/simulate/quick` (deterministic non-LLM fallback), `/api/sessions`, `/api/sessions/{session_id}`, and `/api/runs/{run_id}`.
   - **`static/index.html`, `static/styles.css`, `static/app.js`**: Full-bleed obsidian dark-mode Three.js viewport with OrbitControls, interpolated 3D shaking playback, `5x–25x` displacement scale slider, pulsing crimson plastic-hinge highlights, glowing cyan steel braces, instant Baseline-vs-Retrofit camera-locked comparison, per-story drift bars with 2.0% BCP-2021 limit line, and live ADK trace log.

5. **Google Cloud Run Packaging (`Dockerfile`, `requirements.txt`, `deploy_cloud_run.ps1`)**
   - `python:3.12-slim-bookworm` container with OpenSeesPy/IfcOpenShell shared libraries, build-time import check, and `deploy_cloud_run.ps1` targeting `asia-south1`.

---

## Project Structure

```text
seismic-retrofit-agent/
├── GEMINI.md                  # Workspace Python & verification rules
├── README.md                  # Project documentation & architecture
├── .gitignore                 # Excludes .venv/, .env, __pycache__/
├── .env.example               # Template for GOOGLE_API_KEY & GEMINI_MODEL
├── smoke_test.py              # Step 1: 2D OpenSeesPy smoke test
├── test_engine.py             # Step 2: 3D nonlinear engine & X-brace comparison
├── test_ifc.py                # Step 3: IFC4 generation, parsing & simulation
├── test_agent.py              # Step 4: Deterministic ADK tools & live agent test
├── samples/
│   └── lahore_plaza_3f.ifc    # Generated IFC4 soft-story sample plaza
├── engine/
│   ├── __init__.py
│   ├── schemas.py
│   ├── archetypes.py
│   ├── solver.py
│   ├── ifc_generator.py
│   └── ifc_parser.py
└── agent/
    ├── __init__.py
    ├── store.py
    ├── tools.py
    └── seismic_agent.py
```

---

## Setup & Verification

All Python commands must run inside the project's Python 3.12 virtual environment (`.\.venv\Scripts\python.exe`).

```powershell
# 1. Create and activate environment (Python 3.12)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install openseespy==3.8.0.0 google-adk fastapi pydantic numpy ifcopenshell python-dotenv

# 2. Configure API key for live Gemini ADK execution (optional for deterministic tests)
Copy-Item .env.example .env
# Edit .env and set GOOGLE_API_KEY=... and GEMINI_MODEL=gemini-3.8-flash

# 3. Run deterministic verification suite
.\.venv\Scripts\python.exe smoke_test.py
.\.venv\Scripts\python.exe test_engine.py
.\.venv\Scripts\python.exe test_ifc.py
.\.venv\Scripts\python.exe test_agent.py
.\.venv\Scripts\python.exe test_api.py

# 4. Launch the Three.js 3D web studio locally
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8080
```

### Verified Sample Outputs

- **3D Engine Comparison (`test_engine.py`, `lahore_soft_story_3f` @ `muzaffarabad_2005_z4`)**:
  - Unretrofitted: `T1 = 0.690 s`, `Peak Drift = 4.01%` (`S1: 4.01%`), `6` plastic hinges, `Passes BCP-2021 = False` (`3.270 s` runtime).
  - Story 1 X-Brace (`area_cm2 = 30.0`): `Peak Drift = 1.58%`, `603.2 kg` steel, `$2,714.28`, `Passes BCP-2021 = True` (`2.663 s` runtime).
- **OpenBIM IFC Ingestion (`test_ifc.py`, `samples/lahore_plaza_3f.ifc` @ `muzaffarabad_2005_z4`)**:
  - Detected `2x1` bays (`5.0m x 5.0m`), 3 stories (`[4.0, 3.2, 3.2] m`), `soft_story_factor = 0.588`, `T1 = 1.0029 s`, `Max Drift = 2.90%` (`Passes = False`, `1.309 s` runtime).
- **ADK Tool Optimization (`test_agent.py` Part A on `samples/lahore_plaza_3f.ifc`)**:
  - Baseline (`2.90%`) -> Story 1 X-Brace (`4.85%`, `hinge_migration_warning = True`) -> Continuous Stories 1–3 `DIAGONAL` (`25 cm^2`): **`1.16%` drift**, `$3,227.96`, **`passes_code = True`**.
