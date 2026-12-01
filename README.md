# SeismicGuard

[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12%20%7C%20%3E%3D3.10-blue.svg)](https://www.python.org/downloads/)
[![OpenSeesPy](https://img.shields.io/badge/OpenSeesPy-3.5.1-orange.svg)](https://openseespydoc.readthedocs.io/)
[![IfcOpenShell](https://img.shields.io/badge/IfcOpenShell-IFC4-blueviolet.svg)](http://ifcopenshell.org/)
[![Google ADK](https://img.shields.io/badge/Google%20ADK-Agentic%20AI-4285F4.svg)](https://github.com/google/agent-development-kit)
[![ReportLab](https://img.shields.io/badge/ReportLab-Vector%20PDF-critical.svg)](https://www.reportlab.com/)
[![Three.js](https://img.shields.io/badge/Three.js-Daylight%20CAD-informational.svg)](https://threejs.org/)
[![BCP-2021](https://img.shields.io/badge/BCP--2021-Life--Safety%20%E2%89%A42.0%25-success.svg)](https://pec.org.pk/)
[![FEMA P-58](https://img.shields.io/badge/FEMA%20P--58-Resilience%20%26%20ROI-yellowgreen.svg)](https://www.fema.gov/)

---

## Executive Overview

**SeismicGuard** is an enterprise-grade autonomous 3D nonlinear seismic vulnerability assessment, cost-optimal retrofit engineering, and disaster economic resilience analysis platform. It combines **OpenSeesPy**, **OpenBIM (`.ifc`)**, **Computer Vision (Gemini 2.5/3.8 Flash Vision)**, and **Google ADK (`google-adk`)** to deliver end-to-end structural life-safety compliance (**Building Code of Pakistan BCP-2021** max interstory drift $\le 2.0\%$), multi-hazard adversarial stress testing, and **FEMA P-58 / HAZUS** disaster economic loss avoidance.

```
       [ Facade Photo / IFC4 BIM ]
                   │
                   ▼
       [ Gemini Vision Forensic Twin ] ──────────┐
                   │                             │
                   ▼                             ▼
       [ 3D Nonlinear OpenSeesPy ] ◄──── [ Google ADK Agent Swarm ]
                   │                     (Braces + Dampers + Jackets)
                   ▼
  ┌─────────────────────────────────────────────────────────┐
  │                   SEISMICGUARD ENGINE                   │
  ├────────────────────────────┬────────────────────────────┤
  │   Physics & Multi-Hazard   │   Resilience & Economics   │
  │  • Soil Site Classes (B-E) │  • Parallel IDA Curves     │
  │  • Response Spectrum Sa(T) │  • FEMA P-58 Fragility     │
  │  • Mainshock + Aftershock  │  • Economic Loss Avoided   │
  │  • Fiber Sections P-Delta  │  • Capital Retrofit ROI    │
  └────────────────────────────┴────────────────────────────┘
                   │
                   ▼
       [ Deliverables & Audit ]
       • Interactive Three.js 3D Web HUD (Daylight CAD)
       • Stamped 3-Page BCP-2021 PDF Engineering Dossier
       • Retrofitted IFC4 OpenBIM with Property Sets
       • Thread-Safe SQLite + Cloud Firestore Persistence
```

---

## Complete Evolutionary Roadmap (Steps 1 through 9D)

Below is the detailed chronological breakdown of every engineering milestone implemented in SeismicGuard, complete with core responsibilities, file references, and deterministic test sample outputs.

### Milestone Index & Status Matrix

| Step | Milestone Title | Primary Modules | Verification Test | Status |
|:---:|:---|:---|:---|:---:|
| **1** | **2D OpenSeesPy Nonlinear Smoke Test** | `smoke_test.py` | `smoke_test.py` | <span style="color:green">**PASSED**</span> |
| **2** | **3D Nonlinear Physics Engine & Fiber Solver** | `engine/solver.py`, `engine/archetypes.py` | `test_engine.py` | <span style="color:green">**PASSED**</span> |
| **3** | **OpenBIM IFC4 Parser & Geometric Ingestion** | `engine/ifc_parser.py`, `engine/ifc_generator.py` | `test_ifc.py` | <span style="color:green">**PASSED**</span> |
| **4** | **Google ADK Multi-Agent Retrofit Optimizer** | `agent/seismic_agent.py`, `agent/tools.py` | `test_agent.py` | <span style="color:green">**PASSED**</span> |
| **5** | **FastAPI Async Engine, SSE & SQLite RunStore** | `app.py`, `agent/store.py` | `test_api.py` | <span style="color:green">**PASSED**</span> |
| **6** | **Three.js Interactive Daylight CAD Web Studio** | `static/index.html`, `static/app.js` | `test_step6.py` | <span style="color:green">**PASSED**</span> |
| **7** | **Adversarial Red-Team 4-Scenario Stress Matrix** | `agent/tools.py`, `engine/solver.py` | `test_step7.py` | <span style="color:green">**PASSED**</span> |
| **8** | **Multi-Technology Retrofits & Stamped PDF Dossier** | `engine/ifc_exporter.py`, `engine/pdf_report.py` | `test_step8.py` | <span style="color:green">**PASSED**</span> |
| **9A** | **Soil Site Classes, Response Spectrum & Aftershocks** | `engine/archetypes.py`, `engine/spectrum.py` | `test_step9a.py` | <span style="color:green">**PASSED**</span> |
| **9B** | **Photo-to-Physics Gemini Vision Digital Twin** | `engine/vision_twin.py`, `engine/ifc_generator.py`| `test_step9b.py` | <span style="color:green">**PASSED**</span> |
| **9C** | **Parallel IDA Fragility & FEMA P-58 Economic ROI** | `engine/fragility.py`, `agent/store.py`, `app.py` | `test_step9c.py` | <span style="color:green">**PASSED**</span> |
| **9D** | **Swiss Daylight CAD Web Studio & Vision-to-Twin E2E** | `static/index.html`, `static/styles.css`, `static/app.js` | `test_step9d.py` | <span style="color:green">**PASSED**</span> |

---

### Step 1: 2D OpenSeesPy Nonlinear Smoke Test
- **Goal**: Validate low-level OpenSeesPy installation and basic nonlinear dynamic solver convergence on Windows.
- **Key Files**: `smoke_test.py`
- **Core Implementation**:
  - 1-bay, 2-story reinforced concrete frame using nonlinear beam-column elements.
  - Concrete01 (Kent-Scott-Park) and Steel02 (Giuffré-Menegotto-Pinto) uniaxial materials.
  - Gravity settlement followed by uniform seismic excitation.
- **Verification Metric**: Baseline drift calculated accurately; solver converges without singular matrix errors.

### Step 2: 3D Nonlinear Finite Element Engine
- **Goal**: Build a complete 3D finite-element model supporting bi-directional ground motions and parametric framing.
- **Key Files**: `engine/solver.py`, `engine/archetypes.py`, `engine/schemas.py`, `test_engine.py`
- **Core Implementation**:
  - Fiber-discretized beam and column sections (6x6 concrete fiber grid + 8 perimeter steel rebars).
  - P-Delta geometric transformations for large-displacement P-$\Delta$ instability simulation.
  - Rayleigh damping ($\zeta = 5\%$) centered around first two elastic modes.
  - Concentric steel bracing members using `corotTruss` elements.
  - Plastic hinge tracking via fiber strain yield monitoring ($\varepsilon_s > \varepsilon_y$).
- **Test Sample Output (`test_engine.py`)**:
  ```text
  [Step 2 Engine Baseline]
    Archetype: lahore_soft_story_3f | Ground Motion: muzaffarabad_2005_z4
    Unretrofitted Peak Interstory Drift: 4.01%  --> FAILS BCP-2021 (> 2.0%)
  [Step 2 Engine Retrofitted - Story 1 Perimeter X-Bracing]
    Retrofitted Peak Interstory Drift:   1.58%  --> PASSES BCP-2021 (<= 2.0%)
    Retrofit Cost: $3,240.00 | Modal Period T1: 0.812s -> 0.498s
  ```

### Step 3: OpenBIM IFC4 Parser & Geometric Ingestion
- **Goal**: Ingest architectural and structural Industry Foundation Classes (`.ifc`) files to extract physics parameters.
- **Key Files**: `engine/ifc_parser.py`, `engine/ifc_generator.py`, `test_ifc.py`
- **Core Implementation**:
  - `parse_ifc_to_building_spec`: Traverses `IfcColumn`, `IfcBeam`, and `IfcBuildingStorey` entities to reconstruct 3D spatial grids, member profiles, and cumulative floor elevations.
  - `generate_sample_ifc`: Generates compliant synthetic IFC4 files (`samples/lahore_plaza_3f.ifc`) with custom property sets (`Pset_SeismicGuardMaterial`).
  - Automatic quantification of the ground-floor soft-story vulnerability ratio:
    $$\text{soft\_story\_factor} = \frac{K_{\text{story1}}}{K_{\text{story2}}}$$
- **Test Sample Output (`test_ifc.py`)**:
  ```text
  IFC Ingestion Verified: 2x1 Bays, 3 Stories, Ground Height = 4.0m, Soft-Story Factor = 0.588
  IFC4 Round-Trip Validation Errors: 0 (Strict IFC4 Schema Compliance Verified)
  ```

### Step 4: Autonomous Google ADK Multi-Agent Optimizer
- **Goal**: AI-driven structural engineer swarm that searches the combinatorial space of bay retrofits to find the Pareto-optimal design.
- **Key Files**: `agent/seismic_agent.py`, `agent/tools.py`, `test_agent.py`
- **Core Implementation**:
  - Multi-agent cognitive loop using Google Agent Development Kit (`google-adk`).
  - Tools: `inspect_structure`, `run_baseline_simulation`, `test_retrofit_design`, `get_optimization_leaderboard`.
  - Heuristic optimization algorithm exploring single-story X-braces, multi-story chevron braces, and perimeter trusses while respecting architectural constraints (e.g., ground-floor open storefronts).
- **Test Sample Output (`test_agent.py`)**:
  ```text
  Agent Iteration 1: Baseline           -> Max Drift: 4.01% | Cost: $0.00    | FAILS
  Agent Iteration 2: Story 1 X-Braces   -> Max Drift: 1.58% | Cost: $3,240   | PASSES
  Agent Iteration 3: Full-Height Diag   -> Max Drift: 1.16% | Cost: $5,400   | PASSES
  Leaderboard Winner Selected: Iteration 2 (Lowest Cost compliant with BCP-2021)
  ```

### Step 5: FastAPI Backend, SSE Stream & SQLite RunStore
- **Goal**: High-throughput REST API with Server-Sent Events (SSE) streaming real-time simulation progress to web clients.
- **Key Files**: `app.py`, `agent/store.py`, `test_api.py`
- **Core Implementation**:
  - Fast headless execution endpoints (`/api/simulate/quick`, `/api/agent/session`).
  - Server-Sent Events (`/api/simulate/stream`) emitting real-time frame telemetry (~15 fps).
  - Thread-safe `RunStore` backed by local SQLite persistence (`data/seismicguard.db`) and optional Google Cloud Firestore synchronization.
- **Test Sample Output (`test_api.py`)**:
  ```text
  GET /api/catalog              -> HTTP 200 (3 archetypes, 3 ground motions, 4 site classes)
  POST /api/simulate/quick      -> HTTP 200 (Session ID created, 135 telemetry frames saved)
  GET /api/runs/{run_id}        -> HTTP 200 (Retrieved complete 3D displacement vectors)
  ```

### Step 6: Three.js Interactive Daylight CAD Web Studio
- **Goal**: Browser-based 3D visualization studio inspired by professional CAD software (Revit, ETABS).
- **Key Files**: `static/index.html`, `static/app.js`, `static/styles.css`, `test_step6.py`
- **Core Implementation**:
  - **Swiss Architectural Daylight CAD** aesthetic: `#ECEEF1` canvas, `#F8F9FB` translucent glassmorphism panels, `1px solid #D4D8E0` hairlines, and zero-radius architectural corners.
  - Real-time 3D member extrusion using Three.js line segments and box geometries.
  - Interactive playback scrubber displaying dynamic floor deflections and plastic hinge formation.
  - Split-view slider comparing unretrofitted baseline vs. retrofitted frame under identical ground motion.
- **Test Sample Output (`test_step6.py`)**:
  ```text
  Static CAD assets verified; Three.js HUD telemetry endpoints return valid animation coordinates.
  ```

### Step 7: Adversarial Red-Team 4-Scenario Stress-Test Matrix
- **Goal**: Subject the selected retrofit design to beyond-design-basis extreme loading to detect hidden failure modes.
- **Key Files**: `agent/tools.py`, `engine/solver.py`, `test_step7.py`
- **Core Implementation**:
  - Scenario 1 (**Maximum Considered Earthquake MCE**): $1.5\times$ Design PGA amplitude scaling.
  - Scenario 2 (**45-Degree Oblique Excitation**): Shaking oriented at $\theta = 45^\circ$ to activate coupled bi-axial torsion.
  - Scenario 3 (**Soft-Story Stiffness Deficiency**): Ground-floor column stiffness reduced by an additional $20\%$.
  - Scenario 4 (**Near-Fault Directivity Pulse**): Velocity pulse record hit simulating forward-directivity fault fling.
- **Test Sample Output (`test_step7.py`)**:
  ```text
  [RED-TEAM STRESS MATRIX VERDICT]
    Scenario 1 (MCE 1.5x PGA):       Max Drift = 1.94% | Torsion = 1.042 | PASS
    Scenario 2 (45° Oblique Angle):   Max Drift = 1.82% | Torsion = 1.098 | PASS
    Scenario 3 (Stiffness Drop -20%): Max Drift = 1.76% | Torsion = 1.015 | PASS
    Scenario 4 (Velocity Pulse):      Max Drift = 1.89% | Torsion = 1.050 | PASS
  Overall Red-Team Verdict: 4 of 4 Scenarios Passed (Design is robust against extreme multi-hazards)
  ```

### Step 8: Multi-Technology Retrofit Library & Stamped PDF Dossier
- **Goal**: Expand beyond steel braces into viscous dampers and concrete jacketing, with full BIM and PDF export.
- **Key Files**: `engine/solver.py`, `engine/ifc_exporter.py`, `engine/pdf_report.py`, `test_step8.py`
- **Core Implementation**:
  - **Maxwell Viscous Fluid Dampers**: Added zero-length damper elements with force-velocity relation $F_d = C_d \cdot \text{sgn}(v)|v|^\alpha$.
  - **RC Column Jacketing**: Section enlargement with high-strength concrete ($f'_c = 32\,\text{MPa}$) and rebar ratio boost ($1.5\times$).
  - **Retrofitted IFC4 Exporter**: Generates new IFC4 files incorporating structural retrofit geometry.
  - **Stamped BCP-2021 PDF Dossier**: Vector PDF report generator using ReportLab with Before-vs-After tables, hysteresis loops, and itemized BOQ.
- **Test Sample Output (`test_step8.py`)**:
  ```text
  Multi-technology simulation converged (Braces + Dampers + Jacketing).
  Retrofitted IFC exported successfully with 4 steel brace members.
  Stamped PDF Dossier compiled: 10,806 bytes (valid %PDF-1.4 header, 2 pages).
  ```

### Step 9A: BCP-2021 Soil Site Classes, Response Spectrum & Aftershocks
- **Goal**: Incorporate local geotechnical soil mechanics, exact elastic response spectra, and continuous-state aftershock shaking.
- **Key Files**: `engine/archetypes.py`, `engine/spectrum.py`, `engine/solver.py`, `test_step9a.py`
- **Core Implementation**:
  - **BCP-2021 Soil Site Classes**:
    - **Class B (Rock)**: $F_a = 1.00$, $F_v = 1.00$, $0.78\times$ amplitude scale, $+25\%$ frequency shift.
    - **Class C (Dense Soil / Soft Rock)**: $F_a = 1.15$, $F_v = 1.35$, $0.90\times$ amplitude scale.
    - **Class D (Stiff Soil - Baseline Default)**: $F_a = 1.25$, $F_v = 1.65$, $1.00\times$ amplitude scale.
    - **Class E (Soft Alluvial Clay - Lahore/Karachi)**: $F_a = 1.45$, $F_v = 2.15$, $1.28\times$ amplitude scale, $-28\%$ frequency shift (amplifies long-period energy onto soft stories).
  - **Exact 5%-Damped Response Spectrum Solver (`engine/spectrum.py`)**: Fast NumPy Newmark-beta SDOF solver calculating spectral acceleration $S_a(T)$ from $0.05\text{s}$ to $2.50\text{s}$.
  - **Continuous-State Aftershock Simulation**: Three-phase continuous nonlinear integration (Mainshock $\rightarrow$ Free Vibration Settle $\rightarrow$ Major Aftershock) tracking accumulated residual plastic drift.
- **Test Sample Output (`test_step9a.py`)**:
  ```text
  Soil Class E Amplification: Peak Sa(T1) = 0.812g vs Class B = 0.495g (1.64x geotechnical boost)
  Aftershock Continuity: Mainshock Drift = 4.01% -> Residual Drift = 0.42% -> Aftershock Peak Drift = 4.28%
  ```

### Step 9B: Photo-to-Physics Vision Digital Twin
- **Goal**: Generate fully compliant IFC4 structural models directly from a single smartphone facade photograph.
- **Key Files**: `engine/vision_twin.py`, `engine/ifc_generator.py`, `test_step9b.py`
- **Core Implementation**:
  - Gemini 2.5/3.8 Flash Vision prompt extracting structural parameters (`stories`, `x_bays`, `y_bays`, `bay_width_m`, `ground_story_height_m`, `soft_story_vulnerability`).
  - Deterministic offline fallback generating realistic commercial plaza geometries when API keys are absent.
  - Generalized IFC4 BIM synthesizer (`generate_ifc_from_spec`) creating valid IFC projects, stories, columns, and beams with soft-story geometry encoded directly into column dimensions.
  - Direct pipeline execution: Photo upload $\rightarrow$ Vision Extraction $\rightarrow$ IFC4 Generation $\rightarrow$ OpenSeesPy Audit.
- **Test Sample Output (`test_step9b.py`)**:
  ```text
  Synthesized Photo: samples/lahore_plaza_photo.png (960x640 px)
  Vision Extraction: 3 Stories, 2x1 Bays, Ground Height 4.0m, Soft-Story Factor 0.55
  Generated IFC: uploads/vision_twin_lahore.ifc | Schema: IFC4 | Validation Errors: 0
  OpenSeesPy Physics Simulation: Converged in 1.70s under Soil Class E (T1 = 0.852s)
  ```

### Step 9C: Parallel IDA Collapse Fragility & FEMA P-58 Economic ROI
- **Goal**: Multi-intensity parallel Incremental Dynamic Analysis, lognormal collapse fragility curves, and financial disaster loss ROI modeling.
- **Key Files**: `engine/fragility.py`, `agent/store.py`, `engine/pdf_report.py`, `app.py`, `test_step9c.py`
- **Core Implementation**:
  - Top-level picklable `_ida_worker` running headless OpenSeesPy instances across `ProcessPoolExecutor`.
  - 12 dynamic analyses executed in parallel across 6 scaled PGA levels ($0.15g$ to $0.65g$).
  - Analytical lognormal fragility curves ($\beta = 0.35$) with 16-point S-curves ($0.05g$ to $0.80g$):
    $$P(\text{Exceedance} \mid \text{PGA}) = \frac{1}{2} \left[1 + \text{erf}\left(\frac{\ln(\text{PGA}/\theta)}{\beta \sqrt{2}}\right)\right]$$
  - FEMA P-58 / HAZUS Economic Loss Avoidance Model:
    - Building Floor Area & Replacement Value ($\$450/\text{m}^2$).
    - Expected Disaster Loss:
      $$\mathbb{E}[\text{Loss}] = \text{Replacement Value} \times \left(P_{\text{collapse}} \times 1.0 + \max(0, P_{\text{LS}} - P_{\text{collapse}}) \times 0.30\right)$$
    - Net Loss Avoided (\$) and Capital Retrofit ROI Multiple ($N\times$).
  - SQLite automated migration (`sessions.fragility_json`).
  - Stamped 3-Page BCP-2021 PDF Engineering Dossier with embedded vector response spectra and IDA fragility S-curves.
- **Test Sample Output (`test_step9c.py`)**:
  ```text
  =====================================================================================
  STEP 9C: INCREMENTAL DYNAMIC ANALYSIS (IDA) & ECONOMIC ROI SUMMARY
  =====================================================================================
  Session ID: quick_b7aa7a77 | Parallel Runtime: 8.50s | Workers: 4
  -------------------------------------------------------------------------------------
  PGA (g)    | Baseline Drift %     | Retrofit Drift %     | Outcome        
  -------------------------------------------------------------------------------------
  0.15       | 2.21                 | 0.16                 | REDUCED RISK   
  0.25       | 3.69                 | 0.26                 | REDUCED RISK   
  0.35       | 3.80                 | 0.34                 | REDUCED RISK   
  0.45       | 5.83                 | 0.47                 | REDUCED RISK   
  0.55       | 8.01                 | 0.77                 | REDUCED RISK   
  0.65       | 10.30                | 1.80                 | REDUCED RISK   
  -------------------------------------------------------------------------------------
  ECONOMIC RESILIENCE & ROI METRICS (FEMA P-58 / HAZUS):
    Building Floor Area:         150.0 m²
    Replacement Value:           $67,500.00
    Retrofit Investment:         $6,455.92
    Baseline Collapse Risk:      73.6%
    Retrofit Collapse Risk:      0.1%
    Collapse Risk Drop:          73.5%
    Expected Loss (Baseline):    $55,039.01
    Expected Loss (Retrofit):    $1,998.20
    Net Loss Avoided:            $53,040.81
    Retrofit ROI Multiple:       8.22x
  =====================================================================================
  Exported PDF dossier successfully verified: 16,091 bytes (valid %PDF-1.4, 3 pages)
  ```

### Step 9D: Swiss Architectural Daylight CAD Web Studio & End-to-End Pipeline
- **Goal**: Full-stack integration of Vision Photo-to-Physics, Multi-Hazard Soil & Aftershock Scenarios, 5%-Damped Elastic Response Spectrum, Parallel IDA Collapse Fragility S-Curves, and FEMA P-58 Economic Resilience into an interactive, human-in-the-loop Swiss Architectural Daylight CAD Web Studio.
- **Key Files**: `static/index.html`, `static/styles.css`, `static/app.js`, `test_step9d.py`
- **Core Implementation**:
  - **Structure Source Switcher & Vision Panel**: Seamless 3-way toggle (`Archetype` | `OpenBIM (.ifc)` | `Photo (Vision)`). The Vision panel provides drag-and-drop / file upload (`POST /api/vision/analyze-photo`), sample Lahore plaza loading (`POST /api/vision/sample-photo`), instant thumbnail preview (`/api/vision/sample-photo/image`), mode badge indicator (`GEMINI VISION` cobalt or `OFFLINE FALLBACK` amber), vulnerability summary, automated IFC digital twin assignment (`source_type="ifc"`), and intelligent soft-story constraint pre-selection (`#chk-no-s1-braces`).
  - **Multi-Hazard Seismic Scenarios**: Integrated BCP-2021 Soil Site Class selector (`A` through `E`) and cumulative aftershock toggle (`#chk-aftershock`), propagated through both deterministic quick simulation (`POST /api/simulate/quick`) and live 4-agent SSE streams (`GET /api/agent/stream`).
  - **Precision 3D Split-Compare Camera Framing**: Built with Three.js daylight CAD shaders on `#ECEEF1` canvas. Employs dynamic building geometry bounding-sphere calculations and zero-clipping `frameBuildingCamera(isSplitMode)` with automatic 1.48x distance pullback in split comparison mode, ensuring the entire structure fits with headroom beneath upper HUD tags. The render loop supports synchronous dual-viewport scissor rendering comparing unretrofitted baseline against optimized retrofit.
  - **Engineering Telemetry & Fragility Suite**: Right rail 4-tab workbench (`Drift & Trace`, `Hysteresis`, `Spectrum & IDA`, `Pareto & BOQ`). The `Spectrum & IDA` panel renders 5%-damped elastic response spectrum SVG charts ($0.05s-2.50s$) with $T_1$ modal markers, on-demand Parallel IDA execution (`POST /api/sessions/{id}/fragility`), dual collapse fragility S-curves ($0.05g-0.80g$), and 3-cell FEMA P-58 Economic Resilience ROI strip (Risk Drop, Loss Avoided, Capital ROI multiple).
  - **Timeline Scrubber & Phase Tracking**: Interactive animation controls synchronized with `#phase-tag` (`MAINSHOCK`, `RESIDUAL SETTLE`, `AFTERSHOCK`).
  - **Swiss CAD Design System**: Strict `#ECEEF1` architectural canvas, translucent `#F8F9FB` glass panels, `1px solid #D4D8E0` structural hairlines, crisp 3px–6px corners, Inter + JetBrains Mono tabular typography, and absolute zero pill buttons (`border-radius: 9999px` strictly banned).
- **Test Sample Output (`test_step9d.py`)**:
  ```text
  [PASS] Part A: Frontend Surface Integrity verified successfully.
  [PASS] Vision sample synthesized IFC at: uploads/vision_43d33be0.ifc
  [PASS] Quick simulate session 'quick_dc44f43b', winning run 'run_1_902e884c', spectrum with 35 points
  [PASS] Fragility & Resilience verified: 6 IDA points, 16 S-curve points, ROI multiple = 6.39x
  [PASS] Exported IFC verified: 34,664 characters starting with ISO-10303-21;
  [PASS] Exported PDF verified: 16,605 bytes (> 8 KB)
  ```

---

## Complete Test Suite Verification Output

The full regression suite runs across all evolutionary milestones in under 3 minutes using Python 3.12:

```powershell
.\.venv\Scripts\python.exe -m pytest test_step9d.py test_step9c.py test_step9b.py test_step9a.py test_step8.py test_step7.py test_step6.py test_api.py -v
```

```text
============================= test session starts =============================
platform win32 -- Python 3.12.7, pytest-9.2.0, pluggy-1.7.0
rootdir: C:\Users\Ali Computers\seismic-retrofit-agent
plugins: anyio-4.16.0, platformdirs-4.14.9
collected 13 items

test_step9d.py::test_part_a_frontend_surface_integrity PASSED            [  7%]
test_step9d.py::test_part_b_full_e2e_pipeline PASSED                     [ 15%]
test_step9c.py::test_step9c_end_to_end PASSED                            [ 23%]
test_step9b.py::test_generalized_ifc_round_trip PASSED                   [ 30%]
test_step9b.py::test_vision_endpoints_and_e2e_physics PASSED             [ 38%]
test_step9a.py::test_soil_amplification_and_spectrum PASSED              [ 46%]
test_step9a.py::test_mainshock_aftershock_continuity PASSED              [ 53%]
test_step9a.py::test_fast_frameless_mode PASSED                          [ 61%]
test_step9a.py::test_api_step9a PASSED                                   [ 69%]
test_step8.py::test_step8 PASSED                                         [ 76%]
test_step7.py::test_step7 PASSED                                         [ 84%]
test_step6.py::test_step6 PASSED                                         [ 92%]
test_api.py::test_api PASSED                                             [100%]

================= 13 passed, 3 warnings in 175.06s (0:02:55) ==================
```

---

## Local Setup & Quickstart

```powershell
# 1. Clone repository
git clone https://github.com/realahmad07/seismic-retrofit-agent.git
cd seismic-retrofit-agent

# 2. Initialize Python 3.12 virtual environment
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install pytest

# 3. Configure Environment Variables (Optional for simulation; required for Gemini Vision / Live ADK)
Copy-Item .env.example .env
# Edit .env with your credentials:
# GOOGLE_API_KEY="your-gemini-api-key"
# USE_FIRESTORE=0

# 4. Launch the Three.js 3D Web Studio
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8080 --reload
```

Visit **`http://127.0.0.1:8080`** in your browser to inspect the 3D model, run automated retrofits, view real-time plastic deformation animations, compute IDA fragility curves, and download stamped BCP-2021 PDF engineering dossiers.

---

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.

---

## Phase 10 Upgrades (Steps 10A – 10C)

| Step | Capability | Key Modules |
|---|---|---|
| **10A** | Real Seismograph Upload (PEER `.AT2` / `.CSV`), OpenSeesPy 3D Eigenmodes (`Modes 1–3`), & Per-Frame Stress Heatmap (`Live DCR`) | `engine/seismograph.py`, `engine/solver.py`, `static/app.js` |
| **10B** | Human-in-the-Loop Co-Design: Interactive 3D Bay Click-to-Edit Sandbox (`Symmetry Mirror`, ~1s re-sim) + Conversational ADK Structural Copilot | `agent/copilot.py`, `app.py`, `static/app.js` |
| **10C** | City-Scale Municipal Portfolio Triage: Parallel Fragility, Exact 0/1 Knapsack Budget Allocator, Global `USD \| PKR` Toggle (`276.4`), & District PDF | `engine/portfolio.py`, `engine/pdf_report.py`, `agent/store.py` |

### Run Full Step 10 Verification
```powershell
.\.venv\Scripts\python.exe -m pytest test_step10c.py test_step10b.py test_step10a.py test_step9d.py test_step8.py test_step7.py test_step6.py test_api.py -v
```
`14 passed` (OpenSeesPy + FastAPI + Swiss Daylight CAD UI).
