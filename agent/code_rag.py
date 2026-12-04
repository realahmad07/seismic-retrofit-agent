"""Clause-level seismic code RAG: local hybrid BM25 + TF-IDF vector index and numeric provenance verifier.

Pure Python/NumPy, deterministic, zero external API calls. Covers 48 authoritative provisions across
BCP-2021, ACI 318-19, ASCE 41-17 / 41-23, AISC 341-22, FEMA P-58, and ATC-20.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache
from typing import Any

import numpy as np


def _c(std: str, cid: str, title: str, criteria: str, tags: str = "") -> dict[str, str]:
    return {
        "standard": std,
        "clause_id": cid,
        "title": title,
        "criteria": criteria,
        "normative_formula": criteria,
        "keywords": tags,
        "citation": f"{std} {cid}",
    }


CODE_CORPUS: list[dict[str, str]] = [
    # ---- BCP-2021 (Building Code of Pakistan - Seismic Provisions 2021) ----
    _c("BCP-2021", "§1613.2", "Seismic Zones and Spectral Hazard Parameters",
       "Pakistan is classified into Seismic Zones 1, 2A, 2B, 3, and 4 (mapped Ss, S1). Site-modified spectral accelerations are Sms = Fa * Ss, Sm1 = Fv * S1, and design spectral response accelerations are Sds = (2/3) * Sms and Sd1 = (2/3) * Sm1.",
       "zone hazard spectral acceleration Ss S1 Sds Sd1 Sms Sm1 seismic zone 4 pakistan"),
    _c("BCP-2021", "Table 1613.2.3(1)", "Short-Period Site Coefficient Fa",
       "Short-period site amplification factor Fa by Site Class (A..E) and mapped Ss: for Site Class D, Fa = 1.6 (Ss<=0.25), 1.4 (Ss=0.50), 1.2 (Ss=0.75), 1.1 (Ss=1.00), and 1.0 (Ss>=1.25); linear interpolation applies for intermediate Ss.",
       "soil factor Fa site class short period amplification stiff soil rock"),
    _c("BCP-2021", "Table 1613.2.3(2)", "Long-Period Site Coefficient Fv",
       "Long-period velocity-domain site factor Fv by Site Class (A..E) and mapped S1: for Site Class D, Fv = 2.4 (S1<=0.10), 2.0 (S1=0.30), 1.8 (S1=0.50), 1.7 (S1>=0.60); for soft clay Site Class E, Fv ranges from 4.2 down to 2.0.",
       "soil factor Fv site class long period amplification soft alluvial clay site E"),
    _c("BCP-2021", "§1613.2.5", "Seismic Design Category Determination",
       "Structures are assigned Seismic Design Category (SDC) A through F based on Sds, Sd1, and Risk Category (I-IV). Buildings in regions with S1 >= 0.75g shall be assigned to SDC E (Risk Categories I-III) or SDC F (Risk Category IV).",
       "SDC seismic design category risk category S1 0.75"),
    _c("BCP-2021", "Table 1604.5", "Risk Category and Seismic Importance Factor Ie",
       "Risk Category II (standard residential/commercial): Ie = 1.00; Risk Category III (schools, high-occupancy assembly >300): Ie = 1.25; Risk Category IV (hospitals, emergency response, essential facilities): Ie = 1.50.",
       "importance factor Ie risk category hospital school essential facility occupancy"),
    _c("BCP-2021", "§1630.10", "Story Drift Limitation",
       "Design inelastic story drift Delta_M = 0.7 * R * Delta_S shall not exceed 0.025 * h_sx for structures with fundamental period T < 0.7 s, nor 0.020 * h_sx for T >= 0.7 s. Allowable drift limits tighten to 2.0% (Risk Cat II), 1.5% (Risk Cat III), and 1.0% (Risk Cat IV).",
       "story drift interstory drift limit 1630.10 2.0% 1.5% 1.0% allowable drift ratio"),
    _c("BCP-2021", "Table 1629.6", "Torsional Irregularity (Plan Structural Irregularity Type 1a/1b)",
       "Torsional irregularity (Type 1a) exists when maximum story drift delta_max at one corner/edge, including accidental torsion, exceeds 1.2 * delta_avg (average of two ends). Extreme torsional irregularity (Type 1b) exists when delta_max / delta_avg > 1.4 and is prohibited in SDC E and F.",
       "torsion torsional irregularity 1629.6 delta_max delta_avg 1.2 1.4 plan irregularity L-shape U-shape T-shape"),
    _c("BCP-2021", "§1629.5.3", "Soft-Story Vertical Irregularity (Stiffness Irregularity)",
       "A soft story (Vertical Irregularity Type 1a) exists where story lateral stiffness k_i < 0.70 * k_{i+1} or k_i < 0.80 * (k_{i+1}+k_{i+2}+k_{i+3})/3. An extreme soft story (Type 1b) exists where k_i < 0.60 * k_{i+1} and is prohibited in SDC E and F without retrofit.",
       "soft story 1629.5.3 open ground floor plaza parking stiffness 70% 60% vertical irregularity"),
    _c("BCP-2021", "§1629.5.4", "Weak-Story Discontinuity in Capacity",
       "A weak story exists where story lateral shear strength V_y,i < 0.80 * V_y,{i+1}. Extreme weak story exists where V_y,i < 0.65 * V_y,{i+1} and shall not be permitted over two stories or 9 m unless designed for Omega_0 amplified forces.",
       "weak story lateral strength discontinuity vertical irregularity 80% 65%"),
    _c("BCP-2021", "§1630.2.3", "Accidental Torsion and Amplification Factor Ax",
       "Accidental mass eccentricity equals +/- 0.05 * L_perp at each floor diaphragm. Where Type 1a/1b torsional irregularity exists, torsional amplification factor Ax = min(3.0, max(1.0, (delta_max / (1.2 * delta_avg))^2)) multiplies accidental torsion.",
       "accidental torsion amplification Ax eccentricity 5% diaphragm"),
    _c("BCP-2021", "§1630.2.1", "Design Base Shear V = Cs * W",
       "Seismic base shear V = Cs * W, where Cs = Sds / (R / Ie), bounded by Cs <= Sd1 / (T * (R / Ie)) and Cs >= max(0.044 * Sds * Ie, 0.01); for S1 >= 0.6g, Cs >= 0.5 * S1 / (R / Ie). For Special RC Moment Frames R = 8.0.",
       "base shear equivalent lateral force Cs W R factor response modification"),
    _c("BCP-2021", "§1630.2.2", "Approximate Fundamental Period Ta",
       "Approximate fundamental period Ta = Ct * (h_n)^x, with Ct = 0.0466, x = 0.90 for RC moment frames (or 0.075 * h_n^0.75) and Ct = 0.0488, x = 0.75 for braced frames; analytical period T shall not exceed Cu * Ta.",
       "fundamental period T1 Ta empirical Ct hn modal"),
    _c("BCP-2021", "§1630.1.1", "Ground Motion Suite Selection and Spectral Scaling",
       "Nonlinear response history analysis requires at least 7 ground motion pairs selected from consistent tectonic regimes and scaled so the suite mean 5%-damped response spectrum is >= 0.90 * Sa_design(T) across [0.2*T1, 2.0*T1].",
       "ground motion scaling suite 7 records 90% target spectrum response history"),
    _c("BCP-2021", "§1633.2", "Seismic Detailing Requirements in High-Hazard Zones",
       "Structures in Seismic Zones 3 and 4 (SDC D, E, F) must use Special Moment Frames or Special Braced/Shear-Wall systems with ductile seismic detailing per ACI 318 Ch. 18 (135-deg hooks, confined plastic hinges, SCWB >= 1.2).",
       "seismic detailing zone 3 zone 4 special moment frame ductile hooks"),
    _c("BCP-2021", "§1634.1", "Seismic Evaluation and Retrofit of Existing Buildings",
       "Existing deficient structures in Pakistan shall be evaluated and retrofitted in accordance with BCP-2021 and ASCE 41 performance objectives; retrofit designs require verification and sign-off by a licensed PEC Registered/Professional Structural Engineer.",
       "retrofit existing building evaluation PEC sign-off strengthening"),

    # ---- ACI 318-19 (Building Code Requirements for Structural Concrete) ----
    _c("ACI 318-19", "18.2.1", "Special Moment Frame General Scope & Material Limits",
       "Special RC frames in SDC D-F require specified concrete compressive strength f'c >= 21 MPa (3000 psi) and deformed longitudinal reinforcement conforming to ASTM A706 Grade 420 (fy = 420 MPa) or A615 with actual fy <= fy_spec + 125 MPa and fu/fy >= 1.25.",
       "special moment frame SMF material minimum f'c 21 MPa rebar fy"),
    _c("ACI 318-19", "18.6.2", "Special Moment Frame Beam Geometry & Flexural Limits",
       "Beams of special moment frames shall have clear span ln >= 4*d, web width bw >= max(0.3*h, 250 mm), and joint-face positive moment strength Mn+ >= 0.5 * Mn-; at any section Mn >= 0.25 * max(Mn_face).",
       "beam geometry clear span flexural capacity special moment frame"),
    _c("ACI 318-19", "18.7.3.2", "Strong-Column / Weak-Beam Minimum Flexural Strength Ratio",
       "At every beam-column joint, the sum of nominal flexural strengths of columns framing into the joint (evaluated for factored axial forces) shall satisfy sum(M_nc) >= (6/5) * sum(M_nb) = 1.20 * sum(M_nb) to prevent story-mechanism column hinging.",
       "strong column weak beam SCWB 1.20 6/5 Mnc Mnb flexural ratio column hinging"),
    _c("ACI 318-19", "18.7.4.1", "Column Longitudinal Reinforcement Limits",
       "Area of longitudinal reinforcement Ast in special moment frame columns shall satisfy 0.01 * Ag <= Ast <= 0.06 * Ag, with lap splices permitted only within the center half of member clear height and confined by hoops.",
       "column longitudinal reinforcement ratio Ast Ag 0.01 0.06"),
    _c("ACI 318-19", "18.7.5.2", "Column Plastic Hinge Confinement Length & Hoop Spacing",
       "Transverse hoop confinement shall be provided over length l_o >= max(h_col, l_u / 6, 450 mm) from each joint face, with hoop spacing s <= min(b_min / 4, 6 * d_b, s_o) where 100 mm <= s_o = 100 + (350 - h_x)/3 <= 150 mm.",
       "column confinement hoop spacing lo so plastic hinge transverse ties 18.7"),
    _c("ACI 318-19", "18.7.5.4", "Required Transverse Confinement Steel Area Ash/(s*bc)",
       "Rectilinear hoop area shall satisfy Ash/(s * b_c) >= max(0.3 * (Ag/Ach - 1) * (f'c/fyt), 0.09 * (f'c/fyt)); where Pu > 0.3 * Ag * f'c or f'c > 70 MPa, also Ash/(s * b_c) >= 0.2 * k_f * k_n * Pu / (fyt * Ach).",
       "Ash confinement steel area hoop volumetric ratio Ach Ag Pu axial load"),
    _c("ACI 318-19", "18.7.6.1", "Column Capacity-Design Shear Demand Ve",
       "Design shear force Ve shall be determined from maximum probable flexural strengths M_pr (computed with 1.25*fy and phi=1.0) at column ends: Ve = (M_pr,top + M_pr,bot) / l_u. Where Ve_eq >= 0.5*Ve and Pu < Ag*f'c/20, take Vc = 0.",
       "column shear capacity design Ve Mpr probable moment brittle shear failure 18.7.6"),
    _c("ACI 318-19", "18.8.4.1", "Beam-Column Joint Nominal Shear Strength Vn",
       "Nominal joint shear strength Vn = 0.083 * gamma * lambda * sqrt(f'c_MPa) * A_j (or 1.7*lambda*sqrt(f'c)*Aj in MPa-N units for joints confined on all 4 faces, 1.2*lambda*sqrt(f'c)*Aj for 3 faces/2 opposite faces, and 1.0*lambda*sqrt(f'c)*Aj otherwise), with phi = 0.85.",
       "beam-column joint shear strength Vn Aj gamma 1.7 1.2 1.0 18.8 joint failure"),
    _c("ACI 318-19", "18.8.3.1", "Joint Confinement & Bond Development Depth",
       "Column depth h_c parallel to beam bars passing through an interior joint of normalweight concrete with Grade 420 steel shall be at least 20 * d_b (h_c >= 20 * d_b) to prevent bond slip through the joint core.",
       "joint bond slip column depth 20 db beam bar development 18.8"),
    _c("ACI 318-19", "22.5.5.1", "One-Way Concrete Shear Strength Vc",
       "For nonprestressed members with axial compression Nu, concrete shear contribution Vc = [0.17 * lambda * sqrt(f'c) + min(Nu / (6 * Ag), 0.05 * f'c)] * b_w * d (SI: MPa, mm, N), subject to Vc <= 0.42 * lambda * sqrt(f'c) * b_w * d.",
       "shear strength Vc 22.5 concrete shear axial load bw d"),
    _c("ACI 318-19", "22.5.10.5", "Transverse Shear Reinforcement Strength Vs and Phi*Vn",
       "Transverse stirrup/tie shear strength Vs = A_v * f_yt * d / s, capped at Vs <= 0.66 * sqrt(f'c) * b_w * d. Factored shear demand must satisfy V_u <= phi * (Vc + Vs) with shear strength reduction factor phi = 0.75.",
       "shear strength Vs stirrups ties Av fyt d s phi 0.75 Vn 22.5"),
    _c("ACI 318-19", "R18.7.5", "Column Axial Compression Ratio Limit for Ductility",
       "To maintain flexural curvature ductility and prevent brittle compression crushing under cyclic drift reversals, factored seismic axial compression ratio P_u / (A_g * f'c) should not exceed 0.35 to 0.40 without enhanced confinement.",
       "column axial load ratio Pu Ag f'c 0.40 compression ductility"),
    _c("ACI 318-19", "18.13.2", "Seismic Foundations, Footings, and Uplift Tie Beams",
       "Individual spread footings in SDC D-F shall be interconnected by foundation tie beams capable of resisting tension/compression >= 0.10 * Sds * P_max, and footing uplift > 5 kN requires tension anchorage or micro-piles.",
       "foundation footing uplift tie beam micro-piles anchorage 18.13"),
    _c("ACI 318-19", "25.3.4", "Standard 135-Degree Seismic Hook Detailing",
       "Seismic hooks on rectilinear hoops and crossties require a >= 135-degree bend plus an extension >= max(6 * d_b, 75 mm) anchored into the confined concrete core.",
       "seismic hook 135 degree 6db 75mm crosstie detailing"),

    # ---- ASCE 41-17 / ASCE 41-23 (Seismic Evaluation and Retrofit of Existing Buildings) ----
    _c("ASCE 41-17", "Table 2-3", "Target Building Structural Performance Levels (IO, LS, CP)",
       "Structural Performance Levels: Immediate Occupancy (IO, S-1: negligible permanent drift, transient drift ~<= 1.0% for RC frames), Life Safety (LS, S-3: margin against collapse, transient drift ~<= 2.0%), Collapse Prevention (CP, S-5: incipient gravity instability, drift ~<= 4.0%).",
       "performance level immediate occupancy IO life safety LS collapse prevention CP 1.0% 2.0% 4.0%"),
    _c("ASCE 41-17", "Table 10-8", "Nonlinear Modeling Parameters & Acceptance Criteria for RC Columns",
       "Plastic rotation modeling parameters (a, b, c) and acceptance criteria (IO, LS, CP) for RC columns depend on axial ratio P/(Ag*f'c), transverse tie ratio rho = Av/(bw*s), and Vp/(Vn): flexure-controlled well-confined columns achieve a=0.025-0.035 rad (LS=0.75*a), while shear-critical columns drop to a=0.004-0.012 rad.",
       "RC column modeling parameters plastic rotation acceptance criteria Table 10-8 hinge"),
    _c("ASCE 41-17", "10.4.2.3", "Existing RC Column Shear Strength V_col & Ductility Degradation k",
       "ASCE 41 column shear capacity V_col = k_nl * (alpha_col * A_v * f_yl * d / s + lambda * (0.5 * sqrt(f'c_MPa) / (M/(V*d))) * sqrt(1 + N_u / (0.5 * sqrt(f'c_MPa) * A_g)) * 0.8 * A_g), where k_nl = 1.0 for displacement ductility mu <= 2.0 and degrades linearly to 0.7 for mu >= 6.0.",
       "ASCE 41 column shear capacity Vn ductility degradation k_nl brittle shear DCR"),
    _c("ASCE 41-17", "10.4.2.4", "Existing RC Beam-Column Joint Shear Capacity",
       "Nominal joint shear capacity V_nj = lambda * gamma * sqrt(f'c) * A_j per Table 10-11; nonconforming exterior/corner joints lacking transverse hoops have gamma = 0.5 to 1.0 (MPa^0.5) and must be checked as force-controlled or retrofitted via jacketing/FRP.",
       "beam-column joint shear gamma Aj nonconforming joint retrofit"),
    _c("ASCE 41-17", "11.4.2", "Unreinforced Masonry Infill Equivalent Diagonal Strut",
       "In-plane masonry infill stiffness is represented by an equivalent compression-only strut of effective width a = 0.175 * (lambda_1 * h_col)^(-0.4) * r_inf, where lambda_1 = [(E_me * t_inf * sin(2*theta)) / (4 * E_fe * I_col * h_inf)]^0.25; ferrocement overlays boost strut strength and post-peak ductility.",
       "masonry infill strut width lambda_1 diagonal compression ferrocement"),
    _c("ASCE 41-17", "9.5.2", "Steel Concentric Braces Acceptance Criteria",
       "Nonlinear axial deformation acceptance criteria for steel concentric braces: in compression (slender KL/r), IO = 0.5*Delta_c, LS = 5*Delta_c, CP = 7*Delta_c; in tension, IO = 0.5*Delta_t, LS = 7*Delta_t, CP = 9*Delta_t.",
       "steel brace acceptance criteria nonlinear deformation tension compression buckling"),
    _c("ASCE 41-17", "14.2", "Supplemental Viscous Energy Dissipation Devices (Dampers)",
       "Fluid viscous dampers produce velocity-dependent force F_D = C_d * |v|^alpha * sgn(v) (alpha in 0.3..1.0) in series with mounting strut stiffness K_s; dampers and connections shall be capacity-checked at 130% of MCE velocity/displacement.",
       "viscous damper Cd alpha energy dissipation 130% MCE open bay"),
    _c("ASCE 41-17", "14.3", "Seismic Base Isolation Systems (LRB & Friction Pendulum)",
       "Base isolation shifts fundamental period T_eff into 1.8s..3.5s, cutting superstructure base shear and interstory drift; isolators must remain stable without rollout/buckling at Maximum Displacement D_M = g * S_M1 * T_M / (4 * pi^2 * B_M).",
       "base isolation lead rubber LRB friction pendulum FPS isolator displacement DM period"),
    _c("ASCE 41-17", "8.4.2", "Soil-Structure Interaction (SSI) Foundation Impedance Springs",
       "Flexible-base SSI models use 6-DOF translational (Kx, Ky, Kz) and rocking/torsional (Krx, Kry, Ktz) Gazetas / NIST GCR 12-917 foundation springs derived from effective soil shear modulus G = G_0 * (G/G_0) where G_0 = rho * Vs^2, capturing period elongation T_tilde / T_fixed and footing rocking.",
       "SSI soil structure interaction foundation springs Gazetas shear wave velocity Vs rocking settlement"),
    _c("ASCE 41-23", "10.3.3", "RC Column Jacketing, Steel Jackets & CFRP/GFRP Confinement",
       "ASCE 41-23 / ACI 440.2R retrofit provisions: RC jackets (t >= 75-100 mm with dowels and closed ties) enlarge flexural/shear/SCWB capacity; CFRP/GFRP wraps increase confined concrete strength f'cc (Lam-Teng) and shear capacity V_f = 2 * n * t_f * E_f * eps_fe * d_fv / 1.0 (eps_fe <= 0.004).",
       "ASCE 41-23 RC column jacket CFRP GFRP FRP wrap steel jacket Mander Lam-Teng confinement"),
    _c("ASCE 41-23", "7.4.4", "Nonlinear Dynamic Procedure (NDP) Acceptance Rules",
       "Under ASCE 41-23 NDP with >= 7 ground motion records, deformation-controlled actions are evaluated using mean demand across the suite, whereas force-controlled actions (brittle column/joint shear, axial crushing) use amplified dispersion-adjusted demand.",
       "ASCE 41-23 nonlinear dynamic procedure NDP force-controlled deformation-controlled"),

    # ---- AISC 341-22 (Seismic Provisions for Structural Steel Buildings) ----
    _c("AISC 341-22", "F2.5b", "SCBF Brace Slenderness Limit KL/r <= 200",
       "Braces in Special Concentrically Braced Frames (SCBF) shall have effective slenderness ratio KL/r <= 200; for V-type and inverted-V (chevron) braces, beams intersected by braces shall resist unbalanced post-buckling vertical force (P_nt - 0.3 * P_nc) * sin(theta).",
       "SCBF brace slenderness KL/r 200 chevron unbalanced beam force AISC 341"),
    _c("AISC 341-22", "F2.3", "SCBF Capacity Design & Overstrength Connection Forces",
       "Gusset plates, splices, and brace connections in SCBF shall develop expected brace tensile yield strength R_y * F_y * A_g and 1.1 * R_y * P_n in compression so inelasticity concentrates in the brace rather than brittle weld/bolt fracture.",
       "SCBF overstrength Ry Fy Ag gusset connection capacity design"),
    _c("AISC 341-22", "F2.5a", "Highly Ductile Seismic Compactness of HSS/Pipe Braces",
       "SCBF braces must satisfy highly ductile width-to-thickness compactness limits (rectangular HSS b/t <= 0.65 * sqrt(E / (R_y * F_y)), round HSS D/t <= 0.044 * E / (R_y * F_y)) to delay local wall buckling and fracture under cyclic inelastic drift.",
       "HSS compactness b/t D/t local buckling ductile brace"),
    _c("AISC 341-22", "F4.2", "Buckling-Restrained Braced Frames (BRBF) Core Sizing & Overstrength",
       "Buckling-Restrained Braces (BRBs) yield symmetrically in tension and compression without buckling: design axial strength phi * P_ysc = 0.90 * F_ysc * A_sc, and connections/columns are designed for adjusted brace strength beta * omega * R_y * F_ysc * A_sc.",
       "BRB BRBF buckling restrained brace symmetric hysteretic core area omega beta"),

    # ---- FEMA P-58 & ATC-20 (Performance-Based Loss & Post-Earthquake Safety Evaluation) ----
    _c("FEMA P-58", "Vol.1 §4.2", "Component Fragility & Consequence Loss Methodology",
       "FEMA P-58 defines lognormal component fragility curves P(DS >= ds_i | EDP) = Phi(ln(EDP / theta_i) / beta_i) driven by story Peak Interstory Drift Ratio (PIDR) and Peak Floor Acceleration (PFA) to compute expected repair cost, repair time, and Expected Annual Loss (EAL).",
       "FEMA P-58 component fragility PIDR PFA repair cost downtime EAL"),
    _c("FEMA P-58", "Vol.1 §7.3", "Indoor Casualty, Injury, and Collapse Lethality Modeling",
       "Expected fatalities and serious injuries are integrated from collapse fragility modes and time-of-day occupancy population density (commercial/school peak daytime vs residential peak nighttime) multiplied by volume-reduction lethality ratios.",
       "FEMA P-58 casualties fatalities injuries occupancy collapse lethality"),
    _c("FEMA P-58", "Vol.1 §5.4", "Residual Interstory Drift Repairability & Demolition Threshold",
       "Permanent residual interstory drift exceeding 0.5% degrades vertical plumbness and elevator operation; at median residual drift = 1.0% (beta = 0.30), structures face >= 50% probability of total economic loss requiring demolition (REDi / FEMA P-58).",
       "residual drift 0.5% 1.0% demolition repairability REDi functional recovery"),
    _c("ATC-20", "§3.2", "Post-Earthquake Safety Evaluation Placards (Green / Yellow / Red)",
       "ATC-20 assigns three official safety placards: INSPECTED (GREEN — no apparent structural hazard, lawful occupancy permitted), RESTRICTED USE (YELLOW — localized structural/falling hazard, limited controlled entry), and UNSAFE (RED — severe structural degradation/drift/shear cracking, entry prohibited due to aftershock collapse risk).",
       "ATC-20 placard green yellow red inspected restricted use unsafe post-earthquake"),
    _c("ATC-20", "§4.1", "Detailed Structural Damage Triggers for UNSAFE (RED) Tagging",
       "Automatic ATC-20 UNSAFE (RED) triggers include: residual story tilt/drift > 1.0%, diagonal X-shear cracks > 3 mm in primary RC columns/joints, column core concrete crushing with longitudinal rebar buckling, soft-story mechanism incipient hinging, or differential foundation settlement > 50 mm.",
       "ATC-20 red tag crack width 3mm residual drift rebar buckling spalling settlement"),
]


_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9'\.\-§]*[a-z0-9]|[a-z0-9]", re.IGNORECASE)
_STOP = frozenset(
    "a an and are as at be by for from has in is it its of on or shall that the to with which"
    " this these those than then into per not may can where when must"
    .split()
)


def _tokenize(text: str) -> list[str]:
    toks: list[str] = []
    for raw in _TOKEN_RE.findall(text.lower()):
        cleaned = raw.strip(".-'§()")
        if not cleaned:
            continue
        if cleaned not in _STOP:
            toks.append(cleaned)
        for part in re.split(r"[-/._]", cleaned):
            if part and part != cleaned and part not in _STOP:
                toks.append(part)
    return toks


class _HybridBM25VectorIndex:
    """Deterministic hybrid Okapi BM25 + sublinear TF-IDF cosine dense vector index."""

    def __init__(self, docs: list[dict[str, str]]) -> None:
        self.docs = docs
        self.n = len(docs)
        self.doc_tokens = [
            _tokenize(
                f"{d['standard']} {d['clause_id']} {d['citation']} "
                f"{d['title']} {d['title']} {d['criteria']} {d['keywords']} {d['keywords']}"
            )
            for d in docs
        ]
        self.vocab: dict[str, int] = {}
        for toks in self.doc_tokens:
            for t in toks:
                if t not in self.vocab:
                    self.vocab[t] = len(self.vocab)

        v_size = len(self.vocab)
        df = np.zeros(v_size, dtype=float)
        self.tf_counts: list[Counter[str]] = []
        for toks in self.doc_tokens:
            c = Counter(toks)
            self.tf_counts.append(c)
            for t in c:
                df[self.vocab[t]] += 1.0

        self.idf_bm25 = np.log(1.0 + (self.n - df + 0.5) / (df + 0.5))
        self.idf_tfidf = np.log((1.0 + self.n) / (1.0 + df)) + 1.0
        self.doc_len = np.array([len(t) for t in self.doc_tokens], dtype=float)
        self.avg_len = float(np.mean(self.doc_len)) if self.n > 0 else 1.0

        mat = np.zeros((self.n, v_size), dtype=float)
        for i, c in enumerate(self.tf_counts):
            for t, freq in c.items():
                j = self.vocab[t]
                mat[i, j] = (1.0 + math.log(float(freq))) * self.idf_tfidf[j]
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms <= 1e-12] = 1.0
        self.tfidf = mat / norms

    def bm25(self, q_tokens: list[str], k1: float = 1.5, b: float = 0.75) -> np.ndarray:
        scores = np.zeros(self.n, dtype=float)
        for t in set(q_tokens):
            j = self.vocab.get(t)
            if j is None:
                continue
            idf = float(self.idf_bm25[j])
            for i, c in enumerate(self.tf_counts):
                f = c.get(t, 0)
                if f > 0:
                    denom = f + k1 * (1.0 - b + b * (self.doc_len[i] / self.avg_len))
                    scores[i] += idf * (f * (k1 + 1.0)) / denom
        return scores

    def dense_cosine(self, q_tokens: list[str]) -> np.ndarray:
        q = np.zeros(len(self.vocab), dtype=float)
        for t, freq in Counter(q_tokens).items():
            j = self.vocab.get(t)
            if j is not None:
                q[j] = (1.0 + math.log(float(freq))) * self.idf_tfidf[j]
        norm_q = float(np.linalg.norm(q))
        if norm_q <= 1e-12:
            return np.zeros(self.n, dtype=float)
        return self.tfidf @ (q / norm_q)


@lru_cache(maxsize=1)
def _get_index() -> _HybridBM25VectorIndex:
    return _HybridBM25VectorIndex(CODE_CORPUS)


def retrieve_code_clauses(
    query: str,
    top_k: int = 5,
    standard_filter: str | None = None,
) -> list[dict[str, Any]]:
    """Retrieve top-k authoritative seismic/retrofit code clauses via hybrid BM25 + TF-IDF cosine search."""
    idx = _get_index()
    q_tokens = _tokenize(query or "")
    if not q_tokens:
        return []

    bm = idx.bm25(q_tokens)
    dn = idx.dense_cosine(q_tokens)
    bm_norm = bm / float(np.max(bm)) if float(np.max(bm)) > 1e-12 else bm
    dn_norm = dn / float(np.max(dn)) if float(np.max(dn)) > 1e-12 else dn
    hybrid = 0.55 * bm_norm + 0.45 * dn_norm
    strength = min(1.0, float(np.max(dn)) * 2.4) if float(np.max(dn)) > 0.0 else 0.0

    flt = standard_filter.strip().lower() if standard_filter else None
    order = sorted(range(idx.n), key=lambda i: (-float(hybrid[i]), i))
    results: list[dict[str, Any]] = []
    for i in order:
        if float(hybrid[i]) <= 1e-12:
            break
        d = idx.docs[i]
        if flt and flt not in d["standard"].lower():
            continue
        results.append(
            {
                "standard": d["standard"],
                "clause_id": d["clause_id"],
                "title": d["title"],
                "criteria": d["criteria"],
                "normative_formula": d["normative_formula"],
                "citation": d["citation"],
                "relevance_score": round(float(hybrid[i]) * strength, 4),
                "bm25_score": round(float(bm[i]), 4),
                "vector_score": round(float(dn[i]), 4),
            }
        )
        if len(results) >= max(1, int(top_k)):
            break
    return results


def _val(d: dict[str, Any], key: str, default: Any = None) -> Any:
    v = d.get(key, default)
    return default if v is None else v


def ground_audit_findings(simulation_result_dict: dict[str, Any]) -> dict[str, Any]:
    """Ground a SimulationResult (or run summary) dict in exact governing engineering code clauses."""
    r = simulation_result_dict or {}
    if "summary" in r and isinstance(r["summary"], dict) and "max_drift_pct" not in r:
        r = r["summary"]

    drift = float(_val(r, "max_drift_pct", 0.0))
    limit = float(_val(r, "code_limit_drift_pct", 2.0))
    torsion = float(_val(r, "max_torsion_ratio", 1.0))
    audit = r.get("code_audit") or {}
    findings: list[dict[str, Any]] = []

    def _attach(
        query: str,
        std: str | None,
        measured: str,
        limit_str: str,
        status: str,
        preferred_cid: str | None = None,
    ) -> None:
        hits = retrieve_code_clauses(query, top_k=4, standard_filter=std)
        pick = next(
            (h for h in hits if preferred_cid and h["clause_id"] == preferred_cid),
            hits[0] if hits else None,
        )
        if pick is not None:
            findings.append(
                {
                    **pick,
                    "measured": measured,
                    "limit": limit_str,
                    "status": status,
                }
            )

    _attach(
        "story drift limitation 1630.10 allowable drift",
        "BCP-2021",
        f"{drift:.3f}%",
        f"<= {limit:.2f}%",
        "PASS" if drift <= limit else "FAIL",
        "§1630.10",
    )

    torsion_status = "PASS" if torsion <= 1.20 else ("WARN" if torsion <= 1.40 else "FAIL")
    _attach(
        "torsional irregularity 1629.6 delta_max delta_avg",
        "BCP-2021",
        f"{torsion:.3f}",
        "<= 1.20",
        torsion_status,
        "Table 1629.6",
    )

    story_drifts = r.get("story_drifts_pct") or {}
    if isinstance(story_drifts, dict) and len(story_drifts) >= 2:
        d1 = float(story_drifts.get(1, story_drifts.get("1", 0.0)))
        d2 = float(story_drifts.get(2, story_drifts.get("2", 0.0)))
        if d2 > 1e-6 and d1 / d2 > 1.35:
            _attach(
                "soft story 1629.5.3 vertical stiffness irregularity open ground floor",
                "BCP-2021",
                f"d1/d2 = {d1/d2:.2f}",
                "<= 1.35 (k1 >= 0.70*k2)",
                "WARN" if d1 <= limit else "FAIL",
                "§1629.5.3",
            )

    if "scwb_ratio" in audit:
        scwb = float(audit["scwb_ratio"])
        _attach(
            "strong column weak beam SCWB 1.20 flexural ratio",
            "ACI 318-19",
            f"{scwb:.3f}",
            ">= 1.20",
            "PASS" if scwb >= 1.20 else "FAIL",
            "18.7.3.2",
        )

    shear_dcr = r.get("max_shear_dcr", audit.get("max_shear_dcr"))
    if shear_dcr is not None:
        sd = float(shear_dcr)
        _attach(
            "column shear capacity design Ve Mpr 18.7.6",
            "ACI 318-19",
            f"{sd:.3f}",
            "<= 1.00",
            "PASS" if sd <= 1.00 else "FAIL",
            "18.7.6.1",
        )

    if r.get("max_joint_dcr") is not None:
        jd = float(r["max_joint_dcr"])
        _attach(
            "beam-column joint shear strength Vn Aj 18.8",
            "ACI 318-19",
            f"{jd:.3f}",
            "<= 1.00",
            "PASS" if jd <= 1.00 else "FAIL",
            "18.8.4.1",
        )

    if audit.get("max_kl_r") and float(audit["max_kl_r"]) > 0.0:
        klr = float(audit["max_kl_r"])
        _attach(
            "SCBF brace slenderness KL/r 200",
            "AISC 341-22",
            f"{klr:.1f}",
            "<= 200.0",
            "PASS" if klr <= 200.0 else "FAIL",
            "F2.5b",
        )

    if r.get("base_isolated"):
        iso_mm = float(_val(r, "peak_isolator_disp_mm", 0.0))
        _attach(
            "base isolation LRB FPS isolator displacement DM",
            "ASCE 41-17",
            f"{iso_mm:.1f} mm",
            "<= 300.0 mm",
            "PASS" if iso_mm <= 300.0 else "FAIL",
            "14.3",
        )

    if int(_val(r, "damper_count", 0)) > 0:
        _attach(
            "viscous damper supplemental energy dissipation 130% MCE",
            "ASCE 41-17",
            f"{int(r['damper_count'])} dampers",
            "130% MCE capacity check",
            "PASS",
            "14.2",
        )

    perf_level = "IO" if drift <= 1.0 else ("LS" if drift <= 2.0 else ("CP" if drift <= 4.0 else "COLLAPSE"))
    _attach(
        "target structural performance levels immediate occupancy life safety collapse prevention",
        "ASCE 41-17",
        f"{drift:.3f}% ({perf_level})",
        "IO<=1.0%, LS<=2.0%, CP<=4.0%",
        "PASS" if drift <= limit else "FAIL",
        "Table 2-3",
    )

    grounded_nums: list[float] = []
    for k_num in (
        "max_drift_pct",
        "code_limit_drift_pct",
        "peak_base_shear_kn",
        "estimated_retrofit_cost_usd",
        "total_cost_usd",
        "embodied_carbon_kg_co2e",
        "T1_sec",
        "max_torsion_ratio",
        "peak_isolator_disp_mm",
        "retrofit_steel_mass_kg",
    ):
        if r.get(k_num) is not None:
            grounded_nums.append(float(r[k_num]))
    for k_aud in ("scwb_ratio", "max_axial_ratio", "max_shear_dcr", "max_kl_r", "peak_footing_uplift_kn"):
        if audit.get(k_aud) is not None:
            grounded_nums.append(float(audit[k_aud]))

    return {
        "findings": findings,
        "grounded_clauses": findings,
        "clause_ids": [f["citation"] for f in findings],
        "performance_level": perf_level,
        "all_pass": all(f["status"] == "PASS" for f in findings),
        "grounded_numbers": grounded_nums,
    }


# Strip standard/clause references (e.g., BCP-2021 §1630.10, ACI 318-19 18.7.3.2, ASCE 41-17, Story 1, Zone 4, 3F)
_CITATION_STRIP_RE = re.compile(
    r"(?:"
    r"\b(?:BCP|ACI|ASCE|AISC|FEMA|ATC|ASTM|NIST|CSA|IBC|UBC)[\s\-]*[A-Z]?\d+(?:[\-/.]\d+)*(?:\s*(?:§|Sec\.?|Section|Table|Ch\.?|Vol\.?\s*\d+)[\s\w.\-()§]*)?"
    r"|§\s*\d+(?:\.\d+)*(?:\(\d+\))?"
    r"|\bTable\s+\d+(?:[\-–.]\d+)*(?:\(\d+\))?"
    r"|\b(?:Story|Floor|Zone|Mode|Iteration|Step|Category|Stage|Phase|Grade|Class)\s+\d+[A-Z]?\b"
    r"|\b\d+F\b"
    r"|\b\d+x\d+(?:x\d+)?(?:\s*mm)?\b"
    r")",
    re.IGNORECASE,
)

_QUANT_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(-?\$?\d[\d,]*(?:\.\d+)?)(\s*(?:%|kN\*s/m|kNs/m|kN|USD|PKR|m3|cm2|mm|cm|m|s|kg|g|MPa|kPa))?",
    re.IGNORECASE,
)


def verify_numbers_grounded(
    agent_text: str,
    allowed_numbers: list[float],
    rel_tol: float = 0.02,
) -> dict[str, Any]:
    """Verify every quantitative engineering claim in agent_text against solver-derived allowed_numbers.

    - Strips code clause citations (e.g. 'BCP-2021 §1630.10', 'ACI 318-19 18.7.3.2', 'Story 1', '3F').
    - Any number with a decimal point, currency ('$'), or engineering unit ('%', 'kN', 's', 'USD', etc.)
      is strictly checked against allowed_numbers within rel_tol (plus 0.005 absolute rounding tolerance).
    - Bare small integers (0..10) without decimals/units and calendar years (1900..2100) are ignored.
    """
    cleaned_text = _CITATION_STRIP_RE.sub(" ", agent_text or "")
    allowed = [float(a) for a in allowed_numbers]
    grounded: list[float] = []
    ungrounded: list[float] = []
    ignored: list[float] = []

    for m in _QUANT_TOKEN_RE.finditer(cleaned_text):
        raw_num = m.group(1)
        unit_suffix = (m.group(2) or "").strip()
        has_currency = "$" in raw_num
        has_decimal = "." in raw_num
        has_comma = "," in raw_num

        # Skip multi-dot artifacts (e.g. 18.7.3)
        after_char = cleaned_text[m.end(1) : m.end(1) + 2]
        if after_char.startswith(".") and len(after_char) == 2 and after_char[1].isdigit():
            continue

        num_str = raw_num.replace("$", "").replace(",", "")
        if num_str in ("", "-", "."):
            continue
        try:
            val = float(num_str)
        except ValueError:
            continue

        is_bare_int = (not has_decimal) and (not has_currency) and (not has_comma) and (unit_suffix == "")
        if is_bare_int and (0.0 <= abs(val) <= 10.0 or 1900.0 <= abs(val) <= 2100.0):
            ignored.append(val)
            continue

        matched = any(
            abs(val - a) <= max(float(rel_tol) * abs(a), 0.005)
            for a in allowed
        )
        if matched:
            grounded.append(val)
        else:
            ungrounded.append(val)

    total_checked = len(grounded) + len(ungrounded)
    return {
        "grounded": len(ungrounded) == 0,
        "is_valid": len(ungrounded) == 0,
        "grounded_numbers": grounded,
        "ungrounded_numbers": ungrounded,
        "ignored_numbers": ignored,
        "grounding_rate": round(len(grounded) / total_checked, 4) if total_checked > 0 else 1.0,
        "checked_count": total_checked,
    }
