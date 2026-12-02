<div align="center">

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
[![Tests](https://img.shields.io/badge/Tests-20%2F20_Passing-16A34A?style=for-the-badge)](./test_step12.py)

*An end-to-end **AI-powered ETABS + AutoCAD + Municipal Disaster Planner** in the browser—where Google ADK agents design, stress-test, and mathematically prove every seismic retrofit against real 3D nonlinear physics.*

</div>

---

## 🚨 Problem Statement

Millions of reinforced-concrete (RC) buildings across Pakistan (Lahore, Islamabad, Muzaffarabad, Quetta) sit in **Seismic Zones 3 & 4** with fatal **soft-story ground floors** (open commercial/parking bays), low-strength concrete, and zero CAD blueprints. Traditional structural retrofitting requires expensive manual FEA modeling, weeks of iteration, and lacks city-scale budget triage—while standard LLMs **hallucinate** engineering numbers without physics verification.

## 💡 Solution: Agentic AI Grounded in Real Physics

**SeismicGuard** replaces AI guesswork with an **Agentic closed-loop engineering pipeline**. Powered by **Google ADK** and **Gemini**, four specialized AI agents collaborate—and adversarially challenge each other—directly against **OpenSeesPy** 3D nonlinear finite-element simulations until the design mathematically passes **BCP-2021**, **ACI 318-19**, and **AISC** code checks.

---

## 🤖 The "Agentic" Architecture (Google ADK + Gemini)

Instead of a single prompt-response chat, SeismicGuard runs a **4-Agent Adversarial Engineering Loop** (`agent/seismic_agent.py`):

1. **🔍 Diagnostician Agent:** Runs 3D bi-directional time-history analysis, pinpoints soft-story drift concentrations, torsional irregularity, and plastic hinges.
2. **📐 Architect Agent:** Synthesizes multi-technology retrofits while obeying real-world constraints (*"keep ground-floor shops open"*, *"stay under budget"*, *"cap foundation shear"*).
3. **⚔️ Red-Team Critic Agent:** Actively tries to **break** the Architect's design across rotated angles (`0°`, `90°`) and multiple fault records (`Muzaffarabad`, `Quetta`, `Margalla`). If it fails, it rejects the design and forces a redesign.
4. **📊 Pareto Optimizer Agent:** Ranks surviving designs across **Cost (USD/PKR)**, **Embodied Carbon ($\text{kg CO}_2\text{e}$)**, and **Peak Drift**.

Plus **Human-in-the-Loop Co-Design**:
- **Conversational ADK Copilot** (`agent/copilot.py`): Type plain-English commands (*"keep the ground floor open and add dampers on floor 2"*) and the Copilot executes real OpenSeesPy physics.
- **Interactive 3D Bay Editor**: Click any bay in Three.js to place/remove braces, dampers, jackets, or base isolators and re-simulate in ~1 second.

---

## ✨ Key Capabilities

| Pillar | What It Does |
| :--- | :--- |
| **1. Three Ways to Load a Building** | **Pakistani Archetypes** (Lahore 3F Plaza, Islamabad 4F Flats, Kashmir 2F School, Quetta 2F Clinic) · **OpenBIM `.IFC`** upload & parsing · **Photo-to-Physics (Gemini Vision)** extracting 3D structural models from a phone photo |
| **2. Real Earthquake Lab** | **OpenSeesPy** 3D fiber-section nonlinear solver · **BCP-2021 Soil Classes (B–E)** · **Mainshock + Settle + Aftershock** · Real **PEER `.AT2` / `.CSV`** seismograph upload · **ASCE 41 Pushover** (`IO`/`LS`/`CP`) · **Closed-Form V&V Benchmark** (`< 1%` error) |
| **3. Four Retrofit Technologies** | **Steel Braces** (AISC `HSS`/`W`/`2L` buckling-checked) · **Viscous Fluid Dampers** · **RC Column Jacketing** (keeps ground-floor shops open) · **Lead-Rubber Base Isolation** (`twoNodeLink` bearings, `T1 = 2.2s`) |
| **4. 3D Daylight CAD & ROI** | **Split-Screen Sync** (Baseline vs. Retrofit) · **Live FEA Stress Heatmap** (`DCR`) · **3D Eigenmode Animator** (`Modes 1–3`) · **12-Run Parallel IDA Fragility** & **FEMA P-58 ROI** |
| **5. City-Wide District Triage** | **Parallel Multi-Building Fragility** + **Exact 0/1 Knapsack Allocator** · Live **PKR / USD** (`276.4`) budget slider recommending `FUND` vs. `DEFER` to maximize lives protected |
| **6. Field-Ready Deliverables** | **Updated `.IFC` (IFC4)** with retrofits · **Layered AutoCAD `.DXF` Shop Drawings** (`ezdxf`, 0 audit errors) · **Stamped BCP-2021 / ACI 318 PDF Dossier** with `SHA-256` `audit_hash` |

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

---

## 🧪 Verification (20/20 Passing)

```powershell
.\.venv\Scripts\python.exe -m pytest test_step12.py test_step11c.py test_step11b.py test_step11a.py test_step10c.py test_step10b.py test_step10a.py test_step9d.py test_step8.py test_step7.py test_step6.py test_api.py -v
```
- **20 passed** across OpenSeesPy physics, V&V analytical benchmark (`< 1%` error), ACI 318 / AISC / footing uplift audit, Base Isolation, ASCE 41 Pushover, AutoCAD `.DXF` audit (`0` errors), IFC4 validation (`0` errors), District Knapsack Triage, and Swiss CAD frontend (`node --check static/app.js` exit `0`).

---

## Phase 13 Upgrades (Steps 13A – 13B)

| Step | Capability | Key Modules |
|---|---|---|
| **13A** | **BCP-2021 20-City Seismic Hazard Engine** (`Ss`/`S1`, Risk Categories II–IV, SDC, Design Spectrum overlay) & **FEMA 356 Brick Masonry Infill Walls** (`Concrete01` compression-only struts + 3D terracotta quads) | `engine/bcp_hazard.py`, `engine/solver.py`, `static/app.js` |
| **13B** | **4D Construction Phasing & Tenant Downtime Estimator**, **Clause-by-Clause Code Inspector** (`BCP-2021`/`ACI 318`/`ASCE 7`/`AISC 341`), & **3D 4D Build Mode** (shoring, concrete, hardware, PEC/PE sign-off) | `engine/phasing.py`, `engine/code_audit.py`, `engine/pdf_report.py`, `static/app.js` |
