<div align="center">

![SeismicGuard — Autonomous AI Structural Engineer](docs/seismicguard-banner.svg)

# 🏗️ SeismicGuard

### **Autonomous Agentic AI Structural Engineer for BCP-2021 Seismic Retrofitting**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Google ADK](https://img.shields.io/badge/Google_ADK-4--Agent_Loop-4285F4?style=for-the-badge&logo=google&logoColor=white)](https://google.github.io/adk-docs/)
[![Gemini Vision](https://img.shields.io/badge/Gemini_Vision-Photo--to--Physics-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white)](https://ai.google.dev/)
[![OpenSeesPy](https://img.shields.io/badge/OpenSeesPy-3D_Nonlinear_FEA-DC2626?style=for-the-badge)](https://openseespydoc.readthedocs.io/)
[![FastAPI](https://img.shields.io/badge/FastAPI-SSE_Streaming-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Three.js](https://img.shields.io/badge/Three.js-Daylight_CAD-111827?style=for-the-badge&logo=threedotjs&logoColor=white)](https://threejs.org/)
[![OpenBIM IFC4](https://img.shields.io/badge/OpenBIM-IFC4_Write--Back-1D4ED8?style=for-the-badge)](https://www.buildingsmart.org/)
[![AutoCAD DXF](https://img.shields.io/badge/AutoCAD-DXF_Shop_Drawings-D97706?style=for-the-badge)](https://ezdxf.readthedocs.io/)
[![MCP Server](https://img.shields.io/badge/MCP-Stdio_%26_HTTP-6366F1?style=for-the-badge)](./mcp_server.py)
[![Tests](https://img.shields.io/badge/CI-Pytest_%2B_JS_Check-16A34A?style=for-the-badge)](./.github/workflows/ci.yml)

*An end-to-end **AI-powered ETABS + AutoCAD + Municipal Disaster Planner + Post-Earthquake Field Suite** in the browser—where Google ADK agents design, optimize, stress-test, and mathematically prove every seismic retrofit against real 3D nonlinear OpenSeesPy physics.*

</div>

---

## 🚨 Problem Statement

Millions of reinforced-concrete (RC) buildings across Pakistan (Lahore, Islamabad, Muzaffarabad, Quetta, Peshawar, Karachi) sit in **Seismic Zones 2B, 3, and 4** with fatal **soft-story ground floors** (open commercial/parking bays), low-strength concrete, unreinforced masonry infills, non-ductile column ties, and zero CAD blueprints. Traditional structural retrofitting requires expensive manual FEA modeling, weeks of iteration, and lacks city-scale budget triage—while standard LLMs **hallucinate** engineering numbers without physics verification.

## 💡 Solution: Agentic AI Grounded in Real 3D Nonlinear Physics

**SeismicGuard** replaces AI guesswork with an **Agentic closed-loop engineering pipeline** grounded in **OpenSeesPy** 3D fiber-section nonlinear finite-element analysis, **BCP-2021** (Pakistan Building Code), **ACI 318-19**, **ASCE 7-22**, **ASCE 41-17**, **AISC 341-22**, **FEMA P-58 / REDi**, and **ATC-20**.

---

## 🤖 Agentic Architecture (Google ADK + Persistent Memory + Code RAG)

Instead of a single prompt-response chat, SeismicGuard runs a **4-Agent Adversarial Engineering Loop** ([`agent/seismic_agent.py`](agent/seismic_agent.py), [`agent/tools.py`](agent/tools.py)) backed by **SQLite-persisted ADK sessions** ([`agent/store.py`](agent/store.py)):

1. **🔍 Diagnostician Agent:** Runs 3D bi-directional time-history analysis, pinpoints soft-story drift concentrations, torsional irregularity, plastic hinges, column shear DCR, and beam-column joint DCR.
2. **📐 Architect Agent + NSGA-II Optimizer ([`agent/optimizer.py`](agent/optimizer.py)):** Synthesizes multi-technology retrofits while obeying real-world constraints (*"keep ground-floor shops open"*, *"stay under budget"*, *"cap foundation shear"*). Uses **NSGA-II evolutionary search + ParEGO GP/RBF surrogate acquisition** over topological bay placements and continuous/discrete member sizing.
3. **⚔️ Red-Team Critic Agent:** Actively tries to **break** the Architect's design across rotated angles (`0°`, `90°`) and multiple fault records (`Muzaffarabad`, `Quetta`, `Margalla`). If it fails, it rejects the design and forces a redesign.
4. **📊 Pareto Optimizer Agent:** Ranks surviving designs across **Cost (USD/PKR)**, **Embodied Carbon ($\text{kg CO}_2\text{e}$)**, and **Peak Drift**.

### Supporting Agentic Intelligence Modules
- **12-D Structural Physics Fingerprint Memory ([`agent/memory.py`](agent/memory.py)):** Encodes each building into a normalized 12-dimensional structural physics vector (stories, height, aspect ratio, plan irregularity, soft-story stiffness ratio, `T1` proxy, `f'c`, site factor, ground-floor constraint) and retrieves homologous past lessons via cosine similarity.
- **Hybrid BM25 + TF-IDF Code RAG ([`agent/code_rag.py`](agent/code_rag.py)):** Indexes 49 authoritative clauses across **BCP-2021**, **ACI 318-19**, **ASCE 41-17/23**, **AISC 341-22**, and **FEMA P-58 / ATC-20**, plus `verify_numbers_grounded()` to block unverified numeric hallucinations.
- **ADK Evaluation Harness ([`agent/eval_harness.py`](agent/eval_harness.py)):** Benchmarks golden retrofit scenarios for tool trajectory, constraint satisfaction, physics convergence, and numeric provenance.
- **Constraint Negotiator ([`agent/negotiator.py`](agent/negotiator.py)):** Detects physical infeasibility and proposes clickable constraint-relaxation options.
- **Bilingual ADK Copilot ([`agent/copilot.py`](agent/copilot.py)):** Executes plain-English or **Urdu (`اردو`)** commands directly against OpenSeesPy.

---

## 🔬 Nonlinear Physics & Engineering Engine (`engine/`)

| Module | Engineering Capability | Key Physics / Standards |
| :--- | :--- | :--- |
| [`engine/solver.py`](engine/solver.py) | 3D Nonlinear Time-History FEA | OpenSeesPy `dispBeamColumn` fiber sections (`Concrete01`, `Steel02`), `PDelta` geometric nonlinearity, Rayleigh damping, substep convergence recovery, 3D eigenmode extraction |
| [`engine/shear_joint.py`](engine/shear_joint.py) | Brittle Shear & Joint Failure | ASCE 41-17 Eq. 10-3 column shear capacity (`Vc + Vs + Vf + Vsj` with ductility degradation `k`) & ACI 318-19 18.8.4.1 beam-column joint shear DCR |
| [`engine/ssi.py`](engine/ssi.py) | Soil-Structure Interaction (SSI) | Gazetas (1991) / NIST GCR 12-917 6-DOF `zeroLength` translational, vertical, & rocking soil springs + radiation dashpots for Site Classes B–E |
| [`engine/schemas.py`](engine/schemas.py) | Parametric Building & Retrofit Schemas | Pydantic v2 models for buildings, braces, dampers, RC jackets, base isolation, **CFRP/GFRP wraps, steel jackets, RC shear walls, BRBs, ferrocement, footing enlargements** |
| [`engine/bcp_hazard.py`](engine/bcp_hazard.py) | BCP-2021 Seismic Hazard | 20-city Pakistani `Ss`/`S1` database, Risk Categories II–IV, Seismic Design Category (SDC), Site Factors `Fa`/`Fv` |
| [`engine/record_selection.py`](engine/record_selection.py) | Ground Motion Suite & Scaling | 11 Pakistani & tectonic analog records + PEER `.AT2` upload, ASCE 7-22 `[0.2·T1, 2.0·T1]` scaling (`>= 90%` of target), parallel `ProcessPoolExecutor` evaluation |
| [`engine/uncertainty.py`](engine/uncertainty.py) | Uncertainty Quantification (UQ) | Latin Hypercube Sampling (LHS) over `f'c`, `fy`, mass, soft-story stiffness, and PGA → `P16`/`P50`/`P84` drifts, IO/LS/CP exceedance probabilities, tornado sensitivity |
| [`engine/pushover.py`](engine/pushover.py) | ASCE 41 Pushover Analysis | Nonlinear static pushover curve, capacity spectrum, and IO / LS / CP performance point |
| [`engine/fragility.py`](engine/fragility.py) | 12-Run Parallel IDA Fragility | Incremental Dynamic Analysis fragility curves & collapse margin ratio |
| [`engine/fema_p58.py`](engine/fema_p58.py) | FEMA P-58 & REDi Loss Engine | Component-level structural & non-structural losses, EAL, REDi functional recovery days, indoor casualty estimates, NPV benefit-cost ratio |
| [`engine/atc20_vision.py`](engine/atc20_vision.py) | Post-EQ ATC-20 Safety Tagging | Gemini Vision multimodal + deterministic field-observation `GREEN` (`INSPECTED`) / `YELLOW` (`RESTRICTED USE`) / `RED` (`UNSAFE`) placards & inspection priority queue |
| [`engine/shm_calibration.py`](engine/shm_calibration.py) | Smartphone SHM Calibration | 3-axis phone accelerometer CSV/JSON parser, Welch PSD / FDD modal frequency & damping extraction, OpenSeesPy stiffness calibration (`< 2%` `T1` error) |
| [`engine/pk_boq.py`](engine/pk_boq.py) | Pakistani CSR/MRS BOQ & Tender | Itemized PKR Bill of Quantities & PEC-style tender notice for **Punjab, KP, Sindh, Balochistan, and Federal (Pak PWD)** |
| [`engine/portfolio.py`](engine/portfolio.py) | District-Wide Budget Triage | Parallel multi-building fragility + exact **0/1 Knapsack** allocator recommending `FUND` vs. `DEFER` in PKR/USD |
| [`engine/phasing.py`](engine/phasing.py) | 4D Construction Phasing | Shoring, curing, hardware installation schedule, and tenant downtime estimator |
| [`engine/code_audit.py`](engine/code_audit.py) | Clause-by-Clause Code Audit | Automated checks against BCP-2021, ACI 318, ASCE 7, AISC 341 |
| [`engine/vision_twin.py`](engine/vision_twin.py) | Photo-to-Physics Digital Twin | Gemini Vision extraction of 3D `BuildingSpec` from a building photograph |
| [`engine/ifc_parser.py`](engine/ifc_parser.py) & [`engine/ifc_exporter.py`](engine/ifc_exporter.py) | OpenBIM IFC4 Round-Trip | Parse `.ifc` models into OpenSeesPy and write retrofitted elements back to valid IFC4 |
| [`engine/dxf_exporter.py`](engine/dxf_exporter.py) | AutoCAD DXF Shop Drawings | Layered `.dxf` structural drawings via `ezdxf` (0 audit errors) |
| [`engine/pdf_report.py`](engine/pdf_report.py) | Stamped Engineering PDF Dossier | Multi-page BCP-2021 / ACI 318 PDF report with `SHA-256` `audit_hash` |
| [`engine/vv_benchmark.py`](engine/vv_benchmark.py) | Closed-Form V&V Benchmark | Analytical verification of OpenSeesPy solver (`< 1%` error) |

---

## 🏛️ Platform, API, MCP & Bilingual Frontend

- **Modular FastAPI Backend ([`app.py`](app.py) + [`api/`](api/)):** Clean `APIRouter` modules ([`auth_routes.py`](api/auth_routes.py), [`jobs_routes.py`](api/jobs_routes.py), [`advanced_routes.py`](api/advanced_routes.py), [`mcp_routes.py`](api/mcp_routes.py), [`portfolio_routes.py`](api/portfolio_routes.py)).
- **Async Job Queue ([`engine/job_queue.py`](engine/job_queue.py)):** SQLite-backed background `JobQueue` with live progress `%`, cancellation, and restart persistence for UQ, record suites, NSGA-II, IDA, and district triage.
- **Auth, RBAC, Version History & PEC Sign-Off ([`engine/auth_rbac.py`](engine/auth_rbac.py)):** PBKDF2-HMAC-SHA256 + HS256 JWT authentication, roles (`engineer`, `reviewer`, `municipality`, `admin`), SHA-256 design version diffs, and PEC Reviewer cryptographic sign-off.
- **Model Context Protocol Server ([`mcp_server.py`](mcp_server.py)):** Exposes 9 SeismicGuard tools over **stdio** and **HTTP (`POST /api/mcp`)** for external AI agents and scripts.
- **Bilingual English / Urdu (`اردو`) Swiss Daylight CAD UI ([`static/index.html`](static/index.html), [`static/app.js`](static/app.js), [`static/js/`](static/js/)):** Modular [`i18n.js`](static/js/i18n.js) (`EN | اردو` RTL toggle + Urdu Copilot), [`advanced_lab.js`](static/js/advanced_lab.js), and [`auth_workflow.js`](static/js/auth_workflow.js).

---

## 📜 Complete Development History (Phases 1 – 16)

| Phase / Step | What Happened & Key Improvements Made |
| :--- | :--- |
| **Steps 1–5: Foundation & Swiss Daylight CAD** | Built core OpenSeesPy 3D fiber-section RC frame solver, Pakistani archetypes (`Lahore 3F Plaza`, `Islamabad 4F Flats`, `Kashmir 2F School`, `Quetta 2F Clinic`), and Three.js Swiss Architectural Daylight CAD workbench. |
| **Step 6: Multi-Tech Retrofits & IFC4** | Added Steel Braces (`X_BRACE`, `DIAGONAL`, `CHEVRON`), Viscous Fluid Dampers, RC Column Jacketing, 2D bi-directional shaking, hysteresis loops, and OpenBIM IFC4 export. |
| **Step 7: 4-Agent Adversarial ADK Loop** | Implemented Google ADK `SequentialAgent` + `ParallelAgent` + `LoopAgent` (Diagnostician → Architect → Red-Team Critic → Pareto Optimizer) with architectural & budget constraints. |
| **Step 8: Pro Workbench & PDF Dossier** | Added split-screen synchronized 3D comparison, raycast member inspector, Pareto/hysteresis charts, and stamped BCP-2021 PDF dossier. |
| **Step 9 (9A–9D): Vision Twin, Soil & IDA** | Added BCP-2021 soil classes (B–E), Mainshock+Settle+Aftershock, Gemini Vision Photo-to-Physics, 12-run parallel IDA fragility, FEMA P-58 ROI, and `SHA-256` audit hash. |
| **Step 10 (10A–10C): Seismograph, Copilot & District Triage** | Added PEER `.AT2`/`.CSV` seismograph upload, 3D Eigenmode animator (`Modes 1–3`), live FEA `DCR` stress heatmap, 3D Bay Editor, ADK Copilot, and City-Wide 0/1 Knapsack District Triage with PKR/USD (`276.4`). |
| **Steps 11–12: Base Isolation, Pushover, DXF & V&V** | Added Lead-Rubber Base Isolation (`twoNodeLink`, `T1 = 2.2s`), ASCE 41 Pushover (`IO`/`LS`/`CP`), AutoCAD `.DXF` shop drawings (`ezdxf`, 0 errors), ACI 318/AISC/uplift audit, and closed-form V&V benchmark (`< 1%` error). |
| **Step 13 (13A–13B): BCP-2021 20-City Hazard, Infill & 4D Phasing** | Added 20-city BCP-2021 hazard engine, FEMA 356 brick masonry infill compression-only struts + 3D terracotta quads, 4D construction phasing & tenant downtime, and clause-by-clause code inspector. |
| **Step 15: Irregular-Polygon Topology & Shared Textures** | Added irregular-polygon (`L`/`U`/`T`-shape `cell_mask`) OpenSeesPy digital twins, IFC4 synthesis, deformable X-Ray shell, and shared facade textures. |
| **Step 16 (16A–16E): Full 18-Feature Advanced Suite** | Added **#1** Column shear & joint failure, **#2** ASCE 7-22 7–11 record suite scaling, **#3** LHS Monte Carlo UQ, **#4** Gazetas 6-DOF SSI springs, **#5** NSGA-II + GP/RBF surrogate optimizer, **#6** 12-D physics fingerprint memory, **#7** 49-clause hybrid BM25+TF-IDF Code RAG, **#8** ADK eval & numeric provenance harness, **#9** 6 new retrofits (CFRP/GFRP, steel jackets, shear walls, BRBs, ferrocement, footing enlargement), **#10** Full FEMA P-58 + REDi + casualties, **#11** ATC-20 post-EQ tagging & priority, **#12** Smartphone SHM FFT calibration, **#13** Pakistani 5-province CSR/MRS BOQ & tender, **#14** SQLite async job queue & persistent ADK sessions, **#15** JWT RBAC + version diff + PEC SHA-256 sign-off, **#16** Bilingual English/Urdu (`اردو` RTL) UI & Copilot, **#17** Stdio + HTTP MCP server, and **#18** Modular `api/` + `static/js/` + GitHub Actions CI. |

---

## 🚀 Quickstart

```powershell
# 1. Activate Python 3.12 virtual environment
.\.venv\Scripts\Activate.ps1

# 2. (Optional) Configure Gemini API key in .env for live ADK & Vision
# GOOGLE_API_KEY=your_key_here

# 3. Launch FastAPI + Three.js Daylight CAD Studio
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```
Open **http://127.0.0.1:8000** in your browser.

### Run as an MCP Server (Stdio)
```powershell
.\.venv\Scripts\python.exe mcp_server.py
```

---

## 🧪 Verification & CI

```powershell
# Script-based physics & IFC benchmarks
.\.venv\Scripts\python.exe test_engine.py
.\.venv\Scripts\python.exe test_ifc.py

# Full pytest suite (Steps 6–16 + new modular tests/)
.\.venv\Scripts\python.exe -m pytest tests/ test_api.py test_step6.py test_step7.py test_step8.py test_step9d.py test_step10a.py test_step10b.py test_step10c.py test_step11a.py test_step11b.py test_step11c.py test_step12.py test_step13a.py test_step13b.py test_step15.py test_step16.py -v

# Frontend JS syntax check
node --check static/app.js
node --check static/js/i18n.js
node --check static/js/advanced_lab.js
node --check static/js/auth_workflow.js
```
Automated CI is configured in [`.github/workflows/ci.yml`](.github/workflows/ci.yml).
