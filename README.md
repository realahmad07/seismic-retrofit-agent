# SeismicGuard

[![License](https://img.shields.io/github/license/realahmad07/seismic-retrofit-agent)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12%20%7C%20%3E%3D3.10-blue)](https://www.python.org/downloads/)
[![Build Status](https://img.shields.io/github/actions/workflow/status/realahmad07/seismic-retrofit-agent/ci.yml?branch=main)](https://github.com/realahmad07/seismic-retrofit-agent/actions)

---

## About

**SeismicGuard** is an autonomous 3D nonlinear seismic vulnerability assessment and cost‑optimal steel bracing retrofit platform. It combines **OpenSeesPy**, **OpenBIM (`.ifc`)**, and **Google ADK (`google-adk`)** to help engineers meet **BCP‑2021** life‑safety compliance (max drift ≤ 2 %).

### Features
- End‑to‑end workflow: IFC ingestion → building spec → AI‑driven retrofit design → high‑fidelity OpenSeesPy simulation → compact LLM‑friendly metrics.
- Multi‑technology retrofits: steel braces, viscous fluid dampers, RC column jacketing.
- Interactive Three.js web UI with real‑time 3D playback and Pareto frontier analysis.
- Persistent run storage (SQLite + optional Firestore) keeping heavy telemetry out of LLM prompts.
- Fully typed Pydantic v2 models and deterministic ADK tools.

<!-- TODO: Add CI badge when CI pipeline is set up -->
<!-- TODO: Add documentation link -->

---

## Architecture & End‑to‑End Flow

SeismicGuard separates **heavy 3D finite‑element telemetry** from **LLM reasoning context**:

```mermaid
flowchart LR
    A["OpenBIM (.ifc) / Archetype"] -->|"IfcOpenShell Parser"| B["BuildingSpec (Pydantic v2)"]
    B --> C["Google ADK LlmAgent (seismic_retrofit_agent)"]
    C -->|"1. inspect_structure"| D["Session State (Bounds + Grid + GM)"]
    C -->|"2. run_baseline_simulation"| E["3D Nonlinear OpenSeesPy Solver"]
    C -->|"3. test_retrofit_design (2-4 iterations)"| E
    E -->|"135 frames (~15 fps)"| F["Thread‑Safe RunStore (run_id)"]
    E -->|"Compact Metrics (< 2 KB)"| C
    C -->|"4. get_optimization_leaderboard"| F
    F -->|"Verified Telemetry + Best Run"| G["Final Engineering Report & 3D Playback"]
```

### Core Subsystems

1. **Structural Physics Engine (`engine/`)** – Pydantic models, archetypes, solver with fiber sections and autonomous convergence loops.
2. **OpenBIM CAD Ingestion (`engine/ifc_generator.py`, `engine/ifc_parser.py`)** – Generates/reads IFC4 models with custom material property sets.
3. **Autonomous Google ADK Agent & Persistence (`agent/`)** – Deterministic ADK tools, SQLite/Firestore `RunStore`.
4. **FastAPI SSE Backend & Three.js 3D HUD (`app.py`, `static/`)** – Serves UI, health, catalog, simulation endpoints.
5. **Google Cloud Run Packaging (`Dockerfile`, `requirements.txt`, `deploy_cloud_run.ps1`)** – Containerized deployment.

---

## Project Structure

```text
seismic-retrofit-agent/
├── GEMINI.md                  # Workspace Python & verification rules
├── README.md                  # Project documentation & architecture
├── .gitignore                 # Excludes .venv/, .env, __pycache__/
├── .env.example               # Template for GOOGLE_API_KEY & GEMINI_MODEL
├── smoke_test.py              # Step 1: 2D OpenSeesPy smoke test
├── test_engine.py             # Step 2: 3D nonlinear engine & X‑brace comparison
├── test_ifc.py                # Step 3: IFC4 generation, parsing & simulation
├── test_agent.py              # Step 4: Deterministic ADK tools & live agent test
├── test_api.py                # API integration tests
├── samples/
│   └── lahore_plaza_3f.ifc    # Generated IFC4 soft‑story sample plaza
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

All Python commands must run inside the project's Python 3.12 virtual environment (`.\\.venv\\Scripts\\python.exe`).

```powershell
# 1. Create and activate environment (Python 3.12)
python -m venv .venv
.\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt

# 2. Configure API key (optional for deterministic tests)
Copy-Item .env.example .env
# Edit .env and set GOOGLE_API_KEY=... and GEMINI_MODEL=gemini-3.8-flash

# 3. Run deterministic verification suite
.\\.venv\\Scripts\\python.exe smoke_test.py
.\\.venv\\Scripts\\python.exe test_engine.py
.\\.venv\\Scripts\\python.exe test_ifc.py
.\\.venv\\Scripts\\python.exe test_agent.py
.\\.venv\\Scripts\\python.exe test_api.py

# 4. Launch the Three.js 3D web studio locally
.\\.venv\\Scripts\\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8080
```

---

## Verified Sample Outputs

- **3D Engine Comparison** (`test_engine.py`):
  - Unretrofitted: `Peak Drift = 4.01%` (fails BCP‑2021).
  - Story 1 X‑Brace: `Peak Drift = 1.58%` (passes).
- **OpenBIM IFC Ingestion** (`test_ifc.py`):
  - Detected `2x1` bays, 3 stories, soft‑story factor `0.588`.
- **ADK Tool Optimization** (`test_agent.py` Part A):
  - Baseline → Story 1 X‑Brace → Continuous Diagonal → `Peak Drift = 1.16%`, passes code.

---

<!-- End of README -->