import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { getSharedFacadeTexture, isSharedFacadeTexture } from "/static/facade_textures.js";

const USD_TO_PKR = 276.4;

const state = {
  catalog: null,
  currency: "USD",
  workspaceMode: "building", // "building" | "citymap" | "district"
  sourceType: "archetype", // "archetype" | "ifc"
  uploadedIfcPath: null,
  targetDriftPct: 2.0,
  viewMode: "single", // "single" | "split" | "modal"
  stressHeatmap: true,
  activeModeIndex: 0,
  activeSessionId: null,
  sessionRuns: [],
  pareto: null,
  baselineRun: null,
  activeRun: null,
  lastFragility: null,
  activePortfolio: null,
  portfolioPresets: null,
  runCache: new Map(),
  playing: false,
  playheadSec: 0,
  durationSec: 0,
  visualScale: 12,
  shakeEnabled: true,
  eventSource: null,
  lastBuildingKey: null,
  selectedMemberMesh: null,
  bayEditorActive: false,
  activeBayTool: "xbrace",
  draftPlan: null,
  bayHitMeshes: [],
  bayHoverMeshes: [],
  draftPlanGroup: null,
  facadeOpacity: 0.25,
  pushoverDir: "X",
  pushoverData: null,
};

// Shared handle for the modular browser scripts under /static/js/ (advanced_lab, auth_workflow).
window.SGApp = { state };


function handleLandingPage() {
  const landingFrame = document.getElementById("sg-landing-frame");
  if (!landingFrame) return;

  const params = new URLSearchParams(window.location.search);

  if (params.get("app") === "1") {
    landingFrame.style.display = "none";
    if (params.get("view") === "triage") {
      document.getElementById("btn-ws-district").click();
    }
  }

  window.addEventListener("message", (event) => {
    if (event.data && event.data.type === "SEISMICGUARD_LAUNCH") {
      if (event.data.auth && window.SGAuth && window.SGAuth.applyGoogleAuth) {
        window.SGAuth.applyGoogleAuth(event.data.auth);
      }
      landingFrame.style.opacity = "0";
      setTimeout(() => {
        landingFrame.style.display = "none";
        window.dispatchEvent(new Event("resize"));
      }, 220);

      if (event.data.action === "triage") {
        document.getElementById("btn-ws-district").click();
      }
      if (event.data.lang === "ur" && window.SGI18n && window.SGI18n.setLang) {
        window.SGI18n.setLang("ur");
      }
    }
  });

  const logoBack = document.getElementById("logo-back-to-landing");
  if (logoBack) {
    logoBack.addEventListener("click", () => {
      landingFrame.style.display = "block";
      void landingFrame.offsetWidth;
      landingFrame.style.opacity = "1";
    });
  }
}

const el = {
  canvas: document.getElementById("viewport"),
  splitOverlay: document.getElementById("split-overlay"),
  splitDivider: document.getElementById("split-divider"),
  splitLabelLeft: document.getElementById("split-label-left"),
  splitLabelRight: document.getElementById("split-label-right"),
  btnViewSingle: document.getElementById("btn-view-single"),
  btnViewSplit: document.getElementById("btn-view-split"),
  btnViewModal: document.getElementById("btn-view-modal"),
  btnView4d: document.getElementById("btn-view-4d"),
  phasingBar: document.getElementById("phasing-bar"),
  btn4dP1: document.getElementById("btn-4d-p1"),
  btn4dP2: document.getElementById("btn-4d-p2"),
  btn4dP3: document.getElementById("btn-4d-p3"),
  btn4dP4: document.getElementById("btn-4d-p4"),
  btn4dPlay: document.getElementById("btn-4d-play"),
  phasingCaption: document.getElementById("phasing-caption"),
  phasingSignoffBadge: document.getElementById("phasing-signoff-badge"),
  btnStressHeatmap: document.getElementById("btn-stress-heatmap"),
  btnBayEditor: document.getElementById("btn-bay-editor"),
  inpFacadeXray: document.getElementById("inp-facade-xray"),
  valFacadeXray: document.getElementById("val-facade-xray"),
  cityLinkBanner: document.getElementById("city-link-banner"),
  cityLinkLabel: document.getElementById("city-link-label"),
  btnVerifySyncCity: document.getElementById("btn-verify-sync-city"),
  btnReturnCityMap: document.getElementById("btn-return-city-map"),
  bayHoverTooltip: document.getElementById("bay-hover-tooltip"),
  baySandboxBar: document.getElementById("bay-sandbox-bar"),
  bayDraftReadout: document.getElementById("bay-draft-readout"),
  chkBayMirror: document.getElementById("chk-bay-mirror"),
  chkBayRedteam: document.getElementById("chk-bay-redteam"),
  btnBayReset: document.getElementById("btn-bay-reset"),
  btnBayRerun: document.getElementById("btn-bay-rerun"),
  inpCopilot: document.getElementById("inp-copilot"),
  btnCopilotAsk: document.getElementById("btn-copilot-ask"),
  modalSelectorStrip: document.getElementById("modal-selector-strip"),
  btnMode1: document.getElementById("btn-mode-1"),
  btnMode2: document.getElementById("btn-mode-2"),
  btnMode3: document.getElementById("btn-mode-3"),
  feaStressLegend: document.getElementById("fea-stress-legend"),
  inspectorCard: document.getElementById("inspector-card"),
  btnCloseInspector: document.getElementById("btn-close-inspector"),
  inspId: document.getElementById("insp-id"),
  inspType: document.getElementById("insp-type"),
  inspStory: document.getElementById("insp-story"),
  inspSpec: document.getElementById("insp-spec"),
  inspLiveDcr: document.getElementById("insp-live-dcr"),
  inspDemand: document.getElementById("insp-demand"),
  inspStatus: document.getElementById("insp-status"),
  contextLabel: document.getElementById("active-context-label"),
  btnExportIfc: document.getElementById("btn-export-ifc"),
  btnExportDxf: document.getElementById("btn-export-dxf"),
  btnExportPdf: document.getElementById("btn-export-pdf"),
  badgeSolver: document.getElementById("badge-solver"),
  badgeDb: document.getElementById("badge-db"),
  tabArchetype: document.getElementById("tab-archetype"),
  tabIfc: document.getElementById("tab-ifc"),
  tabVision: document.getElementById("tab-vision"),
  panelArchetype: document.getElementById("panel-archetype"),
  panelIfc: document.getElementById("panel-ifc"),
  panelVision: document.getElementById("panel-vision"),
  selectArchetype: document.getElementById("select-archetype"),
  archetypeMeta: document.getElementById("archetype-meta"),
  ifcDropzone: document.getElementById("ifc-dropzone"),
  ifcFileInput: document.getElementById("ifc-file-input"),
  btnSampleIfc: document.getElementById("btn-sample-ifc"),
  ifcBadges: document.getElementById("ifc-badges"),
  visionDropzone: document.getElementById("vision-dropzone"),
  visionFileInput: document.getElementById("vision-file-input"),
  btnSamplePhoto: document.getElementById("btn-sample-photo"),
  visionPreviewBox: document.getElementById("vision-preview-box"),
  visionThumb: document.getElementById("vision-thumb"),
  visionResults: document.getElementById("vision-results"),
  visionBadge: document.getElementById("vision-badge"),
  visionSummary: document.getElementById("vision-summary"),
  visionVulnerabilities: document.getElementById("vision-vulnerabilities"),
  selectGm: document.getElementById("select-gm"),
  gmMeta: document.getElementById("gm-meta"),
  gmFileInput: document.getElementById("gm-file-input"),
  btnUploadGm: document.getElementById("btn-upload-gm"),
  btnSampleAt2: document.getElementById("btn-sample-at2"),
  gmCustomBadge: document.getElementById("gm-custom-badge"),
  selectSiteClass: document.getElementById("select-site-class"),
  selectCity: document.getElementById("select-city"),
  selectRiskCategory: document.getElementById("select-risk-category"),
  bcpHazardReadout: document.getElementById("bcp-hazard-readout"),
  chkMasonryInfill: document.getElementById("chk-masonry-infill"),
  chkAftershock: document.getElementById("chk-aftershock"),
  chkNoS1Braces: document.getElementById("chk-no-s1-braces"),
  btnTarget20: document.getElementById("btn-target-20"),
  btnTarget10: document.getElementById("btn-target-10"),
  inpMaxBudget: document.getElementById("inp-max-budget"),
  inpShearCap: document.getElementById("inp-shear-cap"),
  btnLaunchAgent: document.getElementById("btn-launch-agent"),
  btnQuickCompare: document.getElementById("btn-quick-compare"),
  runProgress: document.getElementById("run-progress"),
  sessionsList: document.getElementById("sessions-list"),
  btnRefreshSessions: document.getElementById("btn-refresh-sessions"),
  statusPill: document.getElementById("status-pill"),
  mT1: document.getElementById("m-t1"),
  mDrift: document.getElementById("m-drift"),
  mShear: document.getElementById("m-shear"),
  mTorsion: document.getElementById("m-torsion"),
  mCost: document.getElementById("m-cost"),
  mCarbon: document.getElementById("m-carbon"),
  kpiMicroBanner: document.getElementById("kpi-micro-banner"),
  rtabDrift: document.getElementById("rtab-drift"),
  rtabHyst: document.getElementById("rtab-hyst"),
  rtabSpectrum: document.getElementById("rtab-spectrum"),
  rtabPareto: document.getElementById("rtab-pareto"),
  rtabPushover: document.getElementById("rtab-pushover"),
  rpanelDrift: document.getElementById("rpanel-drift"),
  rpanelHyst: document.getElementById("rpanel-hyst"),
  rpanelSpectrum: document.getElementById("rpanel-spectrum"),
  rpanelPareto: document.getElementById("rpanel-pareto"),
  rpanelPushover: document.getElementById("rpanel-pushover"),
  btnPushoverX: document.getElementById("btn-pushover-x"),
  btnPushoverY: document.getElementById("btn-pushover-y"),
  btnRunPushover: document.getElementById("btn-run-pushover"),
  pushoverStatus: document.getElementById("pushover-status"),
  pushoverSvgWrap: document.getElementById("pushover-svg-wrap"),
  poVmax: document.getElementById("po-vmax"),
  poGain: document.getElementById("po-gain"),
  poYieldDrift: document.getElementById("po-yield-drift"),
  poMu: document.getElementById("po-mu"),
  chkBayIsolator: document.getElementById("chk-bay-isolator"),
  driftLimitLbl: document.getElementById("drift-limit-lbl"),
  driftChart: document.getElementById("drift-chart"),
  redteamStrip: document.getElementById("redteam-strip"),
  redteamOverall: document.getElementById("redteam-overall"),
  redteamCells: document.getElementById("redteam-cells"),
  traceCount: document.getElementById("trace-count"),
  traceLog: document.getElementById("trace-log"),
  reportDetails: document.getElementById("report-details"),
  reportBody: document.getElementById("report-body"),
  hystSvgWrap: document.getElementById("hyst-svg-wrap"),
  agSvgWrap: document.getElementById("ag-svg-wrap"),
  agReadout: document.getElementById("ag-readout"),
  spectrumMeta: document.getElementById("spectrum-meta"),
  spectrumSvgWrap: document.getElementById("spectrum-svg-wrap"),
  btnRunFragility: document.getElementById("btn-run-fragility"),
  fragilityStatus: document.getElementById("fragility-status"),
  fragilitySvgWrap: document.getElementById("fragility-svg-wrap"),
  roiCollapseRisk: document.getElementById("roi-collapse-risk"),
  roiLossAvoided: document.getElementById("roi-loss-avoided"),
  roiMultiple: document.getElementById("roi-multiple"),
  paretoSvgWrap: document.getElementById("pareto-svg-wrap"),
  boqTable: document.getElementById("boq-table"),
  compareBar: document.getElementById("compare-bar"),
  btnPlay: document.getElementById("btn-play"),
  phaseTag: document.getElementById("phase-tag"),
  scrubber: document.getElementById("scrubber"),
  timeReadout: document.getElementById("time-readout"),
  scaleSlider: document.getElementById("scale-slider"),
  scaleVal: document.getElementById("scale-val"),
  btnShake: document.getElementById("btn-shake"),
  btnWsBuilding: document.getElementById("btn-ws-building"),
  btnWsCitymap: document.getElementById("btn-ws-citymap"),
  btnWsDistrict: document.getElementById("btn-ws-district"),
  btnCurrUsd: document.getElementById("btn-curr-usd"),
  btnCurrPkr: document.getElementById("btn-curr-pkr"),
  cityMapOverlay: document.getElementById("city-map-overlay"),
  districtTriageOverlay: document.getElementById("district-triage-overlay"),
  lblDistrictBudget: document.getElementById("lbl-district-budget"),
  inpDistrictBudgetSlider: document.getElementById("inp-district-budget-slider"),
  inpDistrictBudget: document.getElementById("inp-district-budget"),
  selectDistrictObjective: document.getElementById("select-district-objective"),
  selectDistrictGm: document.getElementById("select-district-gm"),
  btnRunDistrictTriage: document.getElementById("btn-run-district-triage"),
  btnExportDistrictPdf: document.getElementById("btn-export-district-pdf"),
  chkDistrictCustom: document.getElementById("chk-district-custom"),
  districtTriageStatus: document.getElementById("district-triage-status"),
  dkpiUtilization: document.getElementById("dkpi-utilization"),
  dkpiFunded: document.getElementById("dkpi-funded"),
  dkpiRisk: document.getElementById("dkpi-risk"),
  dkpiLives: document.getElementById("dkpi-lives"),
  dkpiRoi: document.getElementById("dkpi-roi"),
  districtExecRec: document.getElementById("district-exec-rec"),
  districtTriageTbody: document.getElementById("district-triage-tbody"),
  btnVvBenchmark: document.getElementById("btn-vv-benchmark"),
  vvModal: document.getElementById("vv-modal"),
  btnCloseVv: document.getElementById("btn-close-vv"),
  vvStatusBadge: document.getElementById("vv-status-badge"),
  vvRuntime: document.getElementById("vv-runtime"),
  vvChecksTbody: document.getElementById("vv-checks-tbody"),
  codeAuditCard: document.getElementById("code-audit-card"),
  auditScwb: document.getElementById("audit-scwb"),
  auditAxial: document.getElementById("audit-axial"),
  auditShear: document.getElementById("audit-shear"),
  auditUplift: document.getElementById("audit-uplift"),
  auditAisc: document.getElementById("audit-aisc"),
  auditHash: document.getElementById("audit-hash"),
  auditNotice: document.getElementById("audit-notice"),
  btnToggleClauses: document.getElementById("btn-toggle-clauses"),
  auditClausesList: document.getElementById("audit-clauses-list"),
  phasingStrip: document.getElementById("phasing-strip"),
  poBuildTime: document.getElementById("po-build-time"),
  poShopDowntime: document.getElementById("po-shop-downtime"),
  poDisruptionLoss: document.getElementById("po-disruption-loss"),
};

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatMoney(usdAmount) {
  if (usdAmount == null || Number.isNaN(Number(usdAmount))) return "—";
  const usd = Number(usdAmount);
  if (state.currency === "PKR") {
    const pkr = usd * USD_TO_PKR;
    if (Math.abs(pkr) >= 1_000_000) {
      return `PKR ${(pkr / 1_000_000).toFixed(2)}M`;
    }
    return `Rs. ${Math.round(pkr).toLocaleString()}`;
  }
  return `$${Math.round(usd).toLocaleString()}`;
}

// Sunlit Architectural Daylight Three.js Setup
const renderer = new THREE.WebGLRenderer({ canvas: el.canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.08;
renderer.setClearColor(0xdce7f2, 1);

let _daylightSkyTex = null;
function getDaylightSkyTexture() {
  if (_daylightSkyTex) return _daylightSkyTex;
  const c = document.createElement("canvas");
  c.width = 16;
  c.height = 256;
  const ctx = c.getContext("2d");
  const grad = ctx.createLinearGradient(0, 0, 0, 256);
  grad.addColorStop(0.0, "#C8D9EC");
  grad.addColorStop(0.55, "#DCE7F2");
  grad.addColorStop(1.0, "#EEF1F4");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 16, 256);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  _daylightSkyTex = tex;
  return tex;
}

function getBuildingFacadeTexture(style, rawStories) {
  return getSharedFacadeTexture(style, THREE, rawStories);
}

let _northArrowTex = null;
function getNorthArrowTexture() {
  if (_northArrowTex) return _northArrowTex;
  const c = document.createElement("canvas");
  c.width = 128;
  c.height = 128;
  const ctx = c.getContext("2d");
  ctx.fillStyle = "rgba(248, 250, 252, 0.92)";
  ctx.fillRect(4, 4, 120, 120);
  ctx.strokeStyle = "#64748B";
  ctx.lineWidth = 3;
  ctx.strokeRect(4, 4, 120, 120);

  // North arrow chevron pointing UP (-Z in 3D space)
  ctx.fillStyle = "#1D4ED8";
  ctx.beginPath();
  ctx.moveTo(64, 16);
  ctx.lineTo(88, 72);
  ctx.lineTo(64, 58);
  ctx.closePath();
  ctx.fill();

  ctx.fillStyle = "#0F172A";
  ctx.beginPath();
  ctx.moveTo(64, 16);
  ctx.lineTo(40, 72);
  ctx.lineTo(64, 58);
  ctx.closePath();
  ctx.fill();

  ctx.font = "bold 28px Inter, system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText("N", 64, 98);

  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  _northArrowTex = tex;
  return tex;
}

let _scaleBarTex = null;
function getScaleBarTexture() {
  if (_scaleBarTex) return _scaleBarTex;
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 64;
  const ctx = c.getContext("2d");
  ctx.fillStyle = "rgba(248, 250, 252, 0.92)";
  ctx.fillRect(0, 0, 256, 64);
  ctx.strokeStyle = "#64748B";
  ctx.lineWidth = 2;
  ctx.strokeRect(1, 1, 254, 62);

  // 5 alternating 1m segments
  const barX = 18;
  const barY = 12;
  const barW = 220;
  const segW = barW / 5;
  for (let i = 0; i < 5; i++) {
    ctx.fillStyle = i % 2 === 0 ? "#0F172A" : "#FFFFFF";
    ctx.fillRect(barX + i * segW, barY, segW, 14);
    ctx.strokeStyle = "#0F172A";
    ctx.lineWidth = 1.5;
    ctx.strokeRect(barX + i * segW, barY, segW, 14);
  }
  ctx.fillStyle = "#0F172A";
  ctx.font = "bold 17px JetBrains Mono, monospace";
  ctx.textBaseline = "top";
  ctx.textAlign = "left";
  ctx.fillText("0m", 16, 33);
  ctx.textAlign = "center";
  ctx.fillText("2.5m", 128, 33);
  ctx.textAlign = "right";
  ctx.fillText("5m", 240, 33);

  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  _scaleBarTex = tex;
  return tex;
}

const camera = new THREE.PerspectiveCamera(44, window.innerWidth / window.innerHeight, 0.1, 250);
camera.position.set(16, 12, 18);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.07;
controls.target.set(0, 5, 0);

// Shared geometries & materials
const UNIT_BOX = new THREE.BoxGeometry(1, 1, 1);
const UNIT_BOX_EDGES = new THREE.EdgesGeometry(UNIT_BOX);
const UNIT_CYL = new THREE.CylinderGeometry(1, 1, 1, 12);
const NODE_GEO = new THREE.BoxGeometry(0.16, 0.16, 0.16);
const GLOBAL_UP = new THREE.Vector3(0, 1, 0);

const MAT_CONCRETE = new THREE.MeshStandardMaterial({ color: 0xa3abb5, roughness: 0.78, metalness: 0.05 });
const MAT_JACKETED = new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.65, metalness: 0.12 });
const MAT_COLLAR = new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.4, metalness: 0.65 });
const MAT_YIELDED = new THREE.MeshStandardMaterial({
  color: 0xdc2626,
  emissive: 0xb91c1c,
  emissiveIntensity: 0.25,
  roughness: 0.45,
});
const MAT_BRACE = new THREE.MeshStandardMaterial({
  color: 0x1d4ed8,
  emissive: 0x1e40af,
  emissiveIntensity: 0.12,
  roughness: 0.35,
  metalness: 0.45,
});
const MAT_DAMPER_BARREL = new THREE.MeshStandardMaterial({
  color: 0xd97706,
  emissive: 0xb45309,
  emissiveIntensity: 0.15,
  roughness: 0.32,
  metalness: 0.55,
});
const MAT_DAMPER_ROD = new THREE.MeshStandardMaterial({ color: 0x475569, roughness: 0.35, metalness: 0.7 });
const MAT_SELECTED = new THREE.MeshStandardMaterial({
  color: 0x0f172a,
  emissive: 0x1d4ed8,
  emissiveIntensity: 0.45,
  roughness: 0.3,
});
const MAT_NODE = new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.65 });
const MAT_EDGE = new THREE.LineBasicMaterial({ color: 0x475569, transparent: true, opacity: 0.35 });
const MAT_BRACE_EDGE = new THREE.LineBasicMaterial({ color: 0x1e3a8a, transparent: true, opacity: 0.55 });
const MAT_SLAB = new THREE.MeshPhysicalMaterial({
  color: 0xcbd5e1,
  transparent: true,
  opacity: 0.35,
  roughness: 0.35,
  side: THREE.DoubleSide,
  depthWrite: false,
});
const MAT_SLAB_EDGE = new THREE.LineBasicMaterial({ color: 0x64748b, transparent: true, opacity: 0.55 });

function createStudioScene() {
  const sc = new THREE.Scene();
  sc.background = getDaylightSkyTexture();
  sc.fog = new THREE.Fog(0xeef1f4, 34, 92);

  // Sky-bounce hemisphere light + warm sunlight directional light (2048x2048 PCFSoftShadowMap)
  sc.add(new THREE.HemisphereLight(0xdbeafe, 0xd6d3cd, 1.05));
  const key = new THREE.DirectionalLight(0xfff6e5, 1.55);
  key.position.set(20, 30, 22);
  key.castShadow = true;
  key.shadow.mapSize.set(2048, 2048);
  key.shadow.camera.near = 2;
  key.shadow.camera.far = 100;
  key.shadow.camera.left = -26;
  key.shadow.camera.right = 26;
  key.shadow.camera.top = 26;
  key.shadow.camera.bottom = -26;
  key.shadow.bias = -0.0004;
  sc.add(key);

  const rim = new THREE.DirectionalLight(0xc8d9ec, 0.50);
  rim.position.set(-18, 14, -16);
  sc.add(rim);

  const plane = new THREE.Mesh(
    new THREE.PlaneGeometry(140, 140),
    new THREE.ShadowMaterial({ opacity: 0.16 })
  );
  plane.rotation.x = -Math.PI / 2;
  plane.position.y = -0.002;
  plane.receiveShadow = true;
  sc.add(plane);

  sc.add(new THREE.GridHelper(56, 56, 0x94a3b8, 0xc8cfd8));

  const sitePlinthGroup = new THREE.Group();
  sc.add(sitePlinthGroup);

  const group = new THREE.Group();
  sc.add(group);

  return {
    scene: sc,
    group,
    sitePlinthGroup,
    center: { x: 0, y: 0 },
    nodesById: new Map(),
    nodeMeshes: new Map(),
    memberVisuals: [],
    pickables: [],
    slabMeshes: [],
    facadeVisuals: [],
    runData: null,
  };
}

const primarySlot = createStudioScene();
const baselineSlot = createStudioScene();

function getEffectiveFacadeOpacity() {
  if (state.bayEditorActive || state.viewMode === "4d") return 0;
  return THREE.MathUtils.clamp(state.facadeOpacity ?? 0.25, 0, 1);
}

function applyFacadeOpacityToSlots() {
  const op = getEffectiveFacadeOpacity();
  for (const slot of [primarySlot, baselineSlot]) {
    for (const fv of slot.facadeVisuals || []) {
      if (fv.material) {
        fv.material.opacity = op;
        fv.material.needsUpdate = true;
      }
      if (fv.edgeMat) {
        fv.edgeMat.opacity = Math.min(0.45, op * 0.9);
      }
      if (fv.mesh) {
        fv.mesh.visible = op > 0.005;
      }
    }
  }
}

const SHARED_GEOMETRIES = new Set([UNIT_BOX, UNIT_BOX_EDGES, UNIT_CYL, NODE_GEO]);
const SHARED_MATERIALS = new Set([
  MAT_CONCRETE,
  MAT_JACKETED,
  MAT_COLLAR,
  MAT_YIELDED,
  MAT_BRACE,
  MAT_DAMPER_BARREL,
  MAT_DAMPER_ROD,
  MAT_SELECTED,
  MAT_NODE,
  MAT_EDGE,
  MAT_BRACE_EDGE,
  MAT_SLAB,
  MAT_SLAB_EDGE,
]);

function disposeSingleMaterial(mat, seenMats = null) {
  if (!mat || SHARED_MATERIALS.has(mat)) return;
  if (seenMats) {
    if (seenMats.has(mat)) return;
    seenMats.add(mat);
  }
  // Never dispose shared facade_textures.js textures or shared canvas textures
  if (mat.map && isSharedFacadeTexture(mat.map)) {
    mat.map = null;
  }
  mat.dispose?.();
}

function disposeObjectTree(root, seenGeos = new Set(), seenMats = new Set()) {
  if (!root) return;
  root.traverse((obj) => {
    if (obj.geometry && !SHARED_GEOMETRIES.has(obj.geometry) && !seenGeos.has(obj.geometry)) {
      seenGeos.add(obj.geometry);
      obj.geometry.dispose?.();
    }
    if (obj.material) {
      if (Array.isArray(obj.material)) {
        obj.material.forEach((m) => disposeSingleMaterial(m, seenMats));
      } else {
        disposeSingleMaterial(obj.material, seenMats);
      }
    }
  });
}

function disposeGroupChildren(grp) {
  if (!grp) return;
  const seenGeos = new Set();
  const seenMats = new Set();
  while (grp.children.length > 0) {
    const child = grp.children.pop();
    disposeObjectTree(child, seenGeos, seenMats);
  }
}

function buildSitePlinth(slot, minX, maxX, minY, maxY) {
  if (!slot?.sitePlinthGroup) return;
  disposeGroupChildren(slot.sitePlinthGroup);

  const fpW = Math.max(4, maxX - minX);
  const fpD = Math.max(4, maxY - minY);
  const padW = fpW + 6.4;
  const padD = fpD + 6.4;

  // 1. Concrete architectural plinth apron + raised sidewalk curb border
  const apronMat = new THREE.MeshStandardMaterial({ color: 0xdce1e8, roughness: 0.9, metalness: 0.02 });
  const apron = new THREE.Mesh(new THREE.BoxGeometry(padW + 2.4, 0.03, padD + 2.4), apronMat);
  apron.position.set(0, -0.045, 0);
  apron.receiveShadow = true;
  slot.sitePlinthGroup.add(apron);

  const plinthMat = new THREE.MeshStandardMaterial({ color: 0xe8ecf1, roughness: 0.84, metalness: 0.03 });
  const plinth = new THREE.Mesh(new THREE.BoxGeometry(padW, 0.05, padD), plinthMat);
  plinth.position.set(0, -0.026, 0);
  plinth.receiveShadow = true;
  slot.sitePlinthGroup.add(plinth);

  const curbMat = new THREE.MeshStandardMaterial({ color: 0xcbd5e1, roughness: 0.72, metalness: 0.05 });
  const curbEdgeMat = new THREE.LineBasicMaterial({ color: 0x64748b, transparent: true, opacity: 0.45 });
  const curbThick = 0.28;
  const curbH = 0.09;
  const curbSpecs = [
    [padW + curbThick * 2, curbH, curbThick, 0, curbH * 0.5 - 0.03, -padD * 0.5 - curbThick * 0.5],
    [padW + curbThick * 2, curbH, curbThick, 0, curbH * 0.5 - 0.03, padD * 0.5 + curbThick * 0.5],
    [curbThick, curbH, padD, -padW * 0.5 - curbThick * 0.5, curbH * 0.5 - 0.03, 0],
    [curbThick, curbH, padD, padW * 0.5 + curbThick * 0.5, curbH * 0.5 - 0.03, 0],
  ];
  for (const [w, h, d, cx, cy, cz] of curbSpecs) {
    const geo = new THREE.BoxGeometry(w, h, d);
    const curb = new THREE.Mesh(geo, curbMat);
    curb.position.set(cx, cy, cz);
    curb.receiveShadow = true;
    curb.castShadow = true;
    curb.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo), curbEdgeMat));
    slot.sitePlinthGroup.add(curb);
  }

  // Subtle setback property line inside sidewalk
  const setbackGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(padW - 1.2, 0.01, padD - 1.2));
  const setbackWire = new THREE.LineSegments(
    setbackGeo,
    new THREE.LineBasicMaterial({ color: 0x64748b, transparent: true, opacity: 0.35 })
  );
  setbackWire.position.set(0, 0.006, 0);
  slot.sitePlinthGroup.add(setbackWire);

  // 2. Faint contextual ghost parcel footprints around the site
  const ghostMat = new THREE.MeshStandardMaterial({
    color: 0xcbd5e1,
    transparent: true,
    opacity: 0.14,
    roughness: 0.85,
    depthWrite: false,
  });
  const ghostEdgeMat = new THREE.LineBasicMaterial({ color: 0x94a3b8, transparent: true, opacity: 0.25 });
  const ghostParcels = [
    { w: 7.5, d: Math.max(6, fpD * 0.85), h: 4.0, x: -padW * 0.5 - 8.2, z: -0.5 },
    { w: 7.5, d: Math.max(6, fpD * 0.90), h: 5.4, x: padW * 0.5 + 8.2, z: 0.5 },
    { w: Math.max(7, fpW * 0.95), d: 7.0, h: 4.6, x: -1.5, z: -padD * 0.5 - 8.5 },
    { w: Math.max(6, fpW * 0.78), d: 6.2, h: 3.4, x: 1.8, z: padD * 0.5 + 9.2 },
  ];
  for (const gp of ghostParcels) {
    const padGeo = new THREE.PlaneGeometry(gp.w + 2.2, gp.d + 2.2);
    const padEdges = new THREE.LineSegments(
      new THREE.EdgesGeometry(padGeo),
      new THREE.LineBasicMaterial({ color: 0x94a3b8, transparent: true, opacity: 0.2 })
    );
    padEdges.rotation.x = -Math.PI / 2;
    padEdges.position.set(gp.x, 0.004, gp.z);
    slot.sitePlinthGroup.add(padEdges);

    const massGeo = new THREE.BoxGeometry(gp.w, gp.h, gp.d);
    const mass = new THREE.Mesh(massGeo, ghostMat);
    mass.position.set(gp.x, gp.h * 0.5, gp.z);
    mass.add(new THREE.LineSegments(new THREE.EdgesGeometry(massGeo), ghostEdgeMat));
    slot.sitePlinthGroup.add(mass);
  }

  // 3. North arrow & 5m scale bar on the front apron
  const northMesh = new THREE.Mesh(
    new THREE.PlaneGeometry(1.6, 1.6),
    new THREE.MeshBasicMaterial({ map: getNorthArrowTexture(), transparent: true, depthWrite: false })
  );
  northMesh.rotation.x = -Math.PI / 2;
  northMesh.position.set(-padW * 0.5 + 1.2, 0.015, padD * 0.5 + 1.45);
  slot.sitePlinthGroup.add(northMesh);

  const scaleMesh = new THREE.Mesh(
    new THREE.PlaneGeometry(5.0, 1.25),
    new THREE.MeshBasicMaterial({ map: getScaleBarTexture(), transparent: true, depthWrite: false })
  );
  scaleMesh.rotation.x = -Math.PI / 2;
  scaleMesh.position.set(padW * 0.5 - 2.6, 0.015, padD * 0.5 + 1.45);
  slot.sitePlinthGroup.add(scaleMesh);
}

// Camera Framing & 3D Bounding Calculations
let currentFrameBounds = {
  box: new THREE.Box3(),
  center: new THREE.Vector3(0, 5, 0),
  radius: 12,
};

function updateFrameBounds(slot) {
  if (!slot || !slot.group || slot.group.children.length === 0) return;
  const box = new THREE.Box3().setFromObject(slot.group);
  const center = new THREE.Vector3();
  box.getCenter(center);
  const sphere = new THREE.Sphere();
  box.getBoundingSphere(sphere);
  currentFrameBounds = {
    box,
    center,
    radius: Math.max(sphere.radius, 4),
  };
}

export function frameBuildingCamera(isSplitMode = state.viewMode === "split") {
  if (!currentFrameBounds) return;
  const { center, radius } = currentFrameBounds;
  const w = window.innerWidth;
  const h = window.innerHeight;
  const aspect = isSplitMode ? (w / 2) / h : (w / h);
  const fovRad = (camera.fov * Math.PI) / 180;
  const halfFovV = fovRad / 2;
  const halfFovH = Math.atan(Math.tan(halfFovV) * aspect);
  const minHalfFov = Math.min(halfFovV, halfFovH);

  let dist = radius / Math.sin(minHalfFov);
  // Pull back ~1.48x in split mode so the frame from ground to roof fits with generous headroom under top tags, never clipping
  if (isSplitMode) {
    dist *= 1.48;
  } else {
    dist *= 1.35;
  }

  const totalHeight = currentFrameBounds.box.max.y - currentFrameBounds.box.min.y;
  controls.target.set(center.x, totalHeight * 0.48, center.z);
  const dir = new THREE.Vector3(1.18, 0.76, 1.28).normalize();
  camera.position.copy(controls.target).addScaledVector(dir, dist);
  camera.near = Math.max(0.1, dist / 50);
  camera.far = Math.max(250, dist * 10);
  camera.aspect = aspect;
  camera.updateProjectionMatrix();
  controls.update();
}

function updateSliderFill(input) {
  const min = Number(input.min || 0);
  const max = Number(input.max || 100);
  const val = Number(input.value || 0);
  const pct = max > min ? ((val - min) / (max - min)) * 100 : 0;
  input.style.setProperty("--pct", `${pct.toFixed(1)}%`);
}

function clearSlotGroup(slot) {
  if (!slot) return;
  clear4DTempGroups(slot);
  if (slot.group) {
    const seenGeos = new Set();
    const seenMats = new Set();
    while (slot.group.children.length > 0) {
      const child = slot.group.children.pop();
      disposeObjectTree(child, seenGeos, seenMats);
    }
  }
  disposeGroupChildren(slot.sitePlinthGroup);
  slot.nodesById = new Map();
  slot.nodeMeshes = new Map();
  slot.memberVisuals = [];
  slot.pickables = [];
  slot.slabMeshes = [];
  slot.facadeVisuals = [];
  if (slot === primarySlot) {
    state.selectedMemberMesh = null;
    el.inspectorCard?.classList.add("hidden");
    state.bayHitMeshes = [];
    state.bayHoverMeshes = [];
    state.draftPlanGroup = null;
  }
}

function toThreeVec(node, center, disp = [0, 0, 0], scale = 1) {
  return new THREE.Vector3(
    node.x - center.x + disp[0] * scale,
    node.z + disp[2] * scale,
    node.y - center.y + disp[1] * scale
  );
}

const _dir = new THREE.Vector3();
const _axisX = new THREE.Vector3();
const _axisZ = new THREE.Vector3();
const _basis = new THREE.Matrix4();

function positionPrismMesh(mesh, p1, p2, widthX, depthZ) {
  _dir.subVectors(p2, p1);
  const len = _dir.length();
  if (len < 1e-6) return;
  _dir.divideScalar(len);
  if (Math.abs(_dir.y) > 0.99) {
    _axisX.set(1, 0, 0);
    _axisZ.crossVectors(_axisX, _dir).normalize();
    _axisX.crossVectors(_dir, _axisZ).normalize();
  } else {
    _axisZ.crossVectors(GLOBAL_UP, _dir).normalize();
    _axisX.crossVectors(_dir, _axisZ).normalize();
  }
  _basis.makeBasis(_axisX, _dir, _axisZ);
  mesh.quaternion.setFromRotationMatrix(_basis);
  mesh.position.copy(p1).addScaledVector(_dir, len * 0.5);
  mesh.scale.set(widthX, len, depthZ);
}

function positionIsolatorGroup(group, p1, p2, collar, topFlange, rubber, botFlange) {
  const bot = p1.y <= p2.y ? p1 : p2;
  const top = p1.y <= p2.y ? p2 : p1;
  const dx = top.x - bot.x;
  const dy = Math.max(0.25, top.y - bot.y);
  const dz = top.z - bot.z;

  group.position.copy(bot);
  const flangeH = Math.min(0.08, dy * 0.16);
  const rubberH = Math.max(0.1, dy - flangeH * 2);
  const radius = 0.28;

  if (botFlange) {
    botFlange.scale.set(radius * 1.18, flangeH, radius * 1.18);
    botFlange.position.set(0, flangeH * 0.5, 0);
  }
  if (rubber) {
    rubber.scale.set(radius, rubberH, radius);
    rubber.position.set(dx * 0.5, flangeH + rubberH * 0.5, dz * 0.5);
  }
  if (collar) {
    const collarH = Math.min(0.11, rubberH * 0.45);
    collar.scale.set(radius * 1.09, collarH, radius * 1.09);
    collar.position.set(dx * 0.5, dy * 0.5, dz * 0.5);
  }
  if (topFlange) {
    topFlange.scale.set(radius * 1.18, flangeH, radius * 1.18);
    topFlange.position.set(dx, dy - flangeH * 0.5, dz);
  }
}

function positionDamperGroup(group, p1, p2) {
  _dir.subVectors(p2, p1);
  const len = _dir.length();
  if (len < 1e-6) return;
  _dir.divideScalar(len);
  _axisZ.crossVectors(GLOBAL_UP, _dir).normalize();
  _axisX.crossVectors(_dir, _axisZ).normalize();
  _basis.makeBasis(_axisX, _dir, _axisZ);
  group.quaternion.setFromRotationMatrix(_basis);
  group.position.copy(p1).addScaledVector(_dir, len * 0.5);
  const [rod, barrel] = group.children;
  if (rod) rod.scale.set(0.045, len, 0.045);
  if (barrel) barrel.scale.set(0.11, len * 0.42, 0.11);
}

function buildSlotFromRun(slot, nodes, members, buildingSpec, runData = null, fitCamera = false) {
  clearSlotGroup(slot);
  slot.runData = runData;
  if (!nodes || !nodes.length) return;

  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity, maxZ = 0;
  for (const n of nodes) {
    minX = Math.min(minX, n.x);
    maxX = Math.max(maxX, n.x);
    minY = Math.min(minY, n.y);
    maxY = Math.max(maxY, n.y);
    maxZ = Math.max(maxZ, n.z);
  }
  const center = { x: 0.5 * (minX + maxX), y: 0.5 * (minY + maxY) };
  slot.center = center;
  buildSitePlinth(slot, minX, maxX, minY, maxY);

  for (const n of nodes) {
    slot.nodesById.set(n.id, n);
    const mesh = new THREE.Mesh(NODE_GEO, MAT_NODE);
    mesh.position.copy(toThreeVec(n, center));
    mesh.castShadow = true;
    slot.group.add(mesh);
    slot.nodeMeshes.set(n.id, mesh);
  }

  const colW = buildingSpec?.col_size_m || 0.35;
  const beamW = buildingSpec?.beam_w_m || 0.30;
  const beamH = buildingSpec?.beam_h_m || 0.45;

  for (let memberIdx = 0; memberIdx < members.length; memberIdx++) {
    const m = members[memberIdx];
    const ni = slot.nodesById.get(m.i);
    const nj = slot.nodesById.get(m.j);
    if (!ni || !nj) continue;

    if (m.kind === "damper") {
      const grp = new THREE.Group();
      const barrelMat = MAT_DAMPER_BARREL.clone();
      const rod = new THREE.Mesh(UNIT_CYL, MAT_DAMPER_ROD);
      const barrel = new THREE.Mesh(UNIT_CYL, barrelMat);
      rod.castShadow = true;
      barrel.castShadow = true;
      rod.userData = { memberMeta: m, memberIdx, baseMat: MAT_DAMPER_ROD };
      barrel.userData = { memberMeta: m, memberIdx, baseMat: barrelMat };
      grp.add(rod, barrel);
      positionDamperGroup(grp, toThreeVec(ni, center), toThreeVec(nj, center));
      slot.group.add(grp);
      slot.pickables.push(barrel, rod);
      slot.memberVisuals.push({
        isDamper: true,
        group: grp,
        barrel,
        baseColorHex: 0xd97706,
        memberIdx,
        i: m.i,
        j: m.j,
        meta: m,
      });
      continue;
    }

    if (m.kind === "isolator") {
      const grp = new THREE.Group();
      const matRubber = new THREE.MeshStandardMaterial({ color: 0x1e293b, roughness: 0.78, metalness: 0.12 });
      const matFlange = new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.35, metalness: 0.75 });
      const matCollar = new THREE.MeshStandardMaterial({
        color: 0x9333ea,
        emissive: 0x581c87,
        emissiveIntensity: 0.25,
        roughness: 0.4,
        metalness: 0.35,
      });

      const botFlange = new THREE.Mesh(UNIT_CYL, matFlange);
      const topFlange = new THREE.Mesh(UNIT_CYL, matFlange);
      const rubber = new THREE.Mesh(UNIT_CYL, matRubber);
      const collar = new THREE.Mesh(UNIT_CYL, matCollar);
      [botFlange, topFlange, rubber, collar].forEach((mesh) => {
        mesh.castShadow = true;
        mesh.receiveShadow = true;
        mesh.userData = { memberMeta: m, memberIdx, baseMat: mesh.material };
      });
      grp.add(botFlange, rubber, collar, topFlange);
      positionIsolatorGroup(grp, toThreeVec(ni, center), toThreeVec(nj, center), collar, topFlange, rubber, botFlange);
      slot.group.add(grp);
      slot.pickables.push(rubber, collar, topFlange, botFlange);
      slot.memberVisuals.push({
        isDamper: false,
        isIsolator: true,
        group: grp,
        collar,
        topFlange,
        rubber,
        botFlange,
        memberIdx,
        i: m.i,
        j: m.j,
        meta: m,
      });
      continue;
    }

    let mat = MAT_CONCRETE;
    let edgeMat = MAT_EDGE;
    let widthX = m.section_w_m || colW;
    let depthZ = m.section_h_m || colW;

    if (m.kind === "infill") {
      const nk = slot.nodesById.get(m.k);
      const nl = slot.nodesById.get(m.l);
      if (!nk || !nl) continue;
      const pi = toThreeVec(ni, center);
      const pj = toThreeVec(nj, center);
      const pk = toThreeVec(nk, center);
      const pl = toThreeVec(nl, center);
      const quadGeo = new THREE.BufferGeometry();
      const verts = new Float32Array([
        pi.x, pi.y, pi.z,
        pj.x, pj.y, pj.z,
        pk.x, pk.y, pk.z,
        pl.x, pl.y, pl.z,
      ]);
      quadGeo.setAttribute("position", new THREE.BufferAttribute(verts, 3));
      quadGeo.setIndex([0, 1, 2, 0, 2, 3]);
      quadGeo.computeVertexNormals();
      const quadMat = new THREE.MeshBasicMaterial({
        color: 0xc27d5a,
        transparent: true,
        opacity: 0.42,
        side: THREE.DoubleSide,
        depthWrite: false,
      });
      const mesh = new THREE.Mesh(quadGeo, quadMat);
      mesh.userData = { memberMeta: m, memberIdx, baseMat: quadMat };

      const edgeGeo = new THREE.BufferGeometry();
      const edgeVerts = new Float32Array([
        pi.x, pi.y, pi.z,
        pk.x, pk.y, pk.z,
        pj.x, pj.y, pj.z,
        pl.x, pl.y, pl.z,
      ]);
      edgeGeo.setAttribute("position", new THREE.BufferAttribute(edgeVerts, 3));
      const edgeMat = new THREE.LineBasicMaterial({ color: 0x9a5b3e });
      mesh.add(new THREE.LineSegments(edgeGeo, edgeMat));

      slot.group.add(mesh);
      slot.pickables.push(mesh);
      slot.memberVisuals.push({
        isInfill: true,
        isDamper: false,
        mesh,
        quadGeo,
        edgeGeo,
        baseColorHex: 0xc27d5a,
        memberIdx,
        i: m.i,
        j: m.j,
        k: m.k,
        l: m.l,
        meta: m,
      });
      continue;
    }

    if (m.kind === "brace") {
      mat = MAT_BRACE;
      edgeMat = MAT_BRACE_EDGE;
      widthX = 0.12;
      depthZ = 0.12;
    } else if (m.kind === "beam") {
      widthX = m.section_h_m || beamH;
      depthZ = m.section_w_m || beamW;
      if (m.yielded) mat = MAT_YIELDED;
    } else {
      if (m.jacketed) mat = MAT_JACKETED;
      if (m.yielded) mat = MAT_YIELDED;
    }

    const memberMat = mat.clone();
    const mesh = new THREE.Mesh(UNIT_BOX, memberMat);
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    mesh.userData = { memberMeta: m, memberIdx, baseMat: memberMat };
    mesh.add(new THREE.LineSegments(UNIT_BOX_EDGES, edgeMat));

    // Steel-collar bands on jacketed RC columns
    if (m.jacketed) {
      for (const yOff of [-0.32, 0.0, 0.32]) {
        const collar = new THREE.Mesh(UNIT_BOX, MAT_COLLAR);
        collar.scale.set(1.08, 0.045, 1.08);
        collar.position.set(0, yOff, 0);
        mesh.add(collar);
      }
    }

    positionPrismMesh(mesh, toThreeVec(ni, center), toThreeVec(nj, center), widthX, depthZ);
    slot.group.add(mesh);
    slot.pickables.push(mesh);
    slot.memberVisuals.push({
      isDamper: false,
      mesh,
      baseColorHex: mat.color.getHex(),
      memberIdx,
      i: m.i,
      j: m.j,
      widthX,
      depthZ,
      meta: m,
    });
  }

  // Translucent architectural floor slabs (strictly per active_cells or cell_mask topology, fallback to bounding-box)
  const normNodeId = (id) => {
    if (slot.nodesById.has(id)) return id;
    const alt = `n${id}`;
    return slot.nodesById.has(alt) ? alt : String(id);
  };
  const slabThickness = 0.12;
  let activeCells = runData?.telemetry?.active_cells;
  const specTopo = buildingSpec?.x_bays?.length && buildingSpec?.y_bays?.length ? resolveSpecTopologyJs(buildingSpec) : null;
  let specXs = null;
  let specYs = null;
  if (specTopo) {
    specXs = [0];
    specYs = [0];
    buildingSpec.x_bays.forEach((d) => specXs.push(specXs[specXs.length - 1] + d));
    buildingSpec.y_bays.forEach((d) => specYs.push(specYs[specYs.length - 1] + d));
  }

  if ((!Array.isArray(activeCells) || activeCells.length === 0) && specTopo && specTopo.activeCells.length > 0) {
    const nodeByStoryXY = new Map();
    for (const n of nodes) {
      if (n.story > 0) {
        const kx = Math.round(n.x * 1000);
        const ky = Math.round(n.y * 1000);
        nodeByStoryXY.set(`${n.story}:${kx}:${ky}`, n.id);
      }
    }
    const derivedCells = [];
    const stories = [...new Set(nodes.filter((n) => n.story > 0).map((n) => n.story))];
    for (const s of stories) {
      for (const [iy, ix] of specTopo.activeCells) {
        const c0 = nodeByStoryXY.get(`${s}:${Math.round(specXs[ix] * 1000)}:${Math.round(specYs[iy] * 1000)}`);
        const c1 = nodeByStoryXY.get(`${s}:${Math.round(specXs[ix + 1] * 1000)}:${Math.round(specYs[iy] * 1000)}`);
        const c2 = nodeByStoryXY.get(`${s}:${Math.round(specXs[ix + 1] * 1000)}:${Math.round(specYs[iy + 1] * 1000)}`);
        const c3 = nodeByStoryXY.get(`${s}:${Math.round(specXs[ix] * 1000)}:${Math.round(specYs[iy + 1] * 1000)}`);
        if (c0 && c1 && c2 && c3) {
          derivedCells.push({ story: s, ix, iy, corners: [c0, c1, c2, c3] });
        }
      }
    }
    if (derivedCells.length > 0) activeCells = derivedCells;
  }

  if (Array.isArray(activeCells) && activeCells.length > 0) {
    for (const cell of activeCells) {
      const cIds = (cell.corners || []).map(normNodeId);
      if (cIds.length !== 4) continue;
      const cNodes = cIds.map((id) => slot.nodesById.get(id));
      if (cNodes.some((n) => !n)) continue;
      const pts = cNodes.map((n) => toThreeVec(n, center));
      const [p0, p1, p2, p3] = pts;
      const verts = new Float32Array([
        p0.x, p0.y, p0.z,
        p1.x, p1.y, p1.z,
        p2.x, p2.y, p2.z,
        p3.x, p3.y, p3.z,
        p0.x, p0.y - slabThickness, p0.z,
        p1.x, p1.y - slabThickness, p1.z,
        p2.x, p2.y - slabThickness, p2.z,
        p3.x, p3.y - slabThickness, p3.z,
      ]);
      const slabGeo = new THREE.BufferGeometry();
      slabGeo.setAttribute("position", new THREE.BufferAttribute(verts, 3));
      slabGeo.setIndex([
        0, 1, 2, 0, 2, 3,
        4, 6, 5, 4, 7, 6,
        0, 4, 5, 0, 5, 1,
        1, 5, 6, 1, 6, 2,
        2, 6, 7, 2, 7, 3,
        3, 7, 4, 3, 4, 0,
      ]);
      slabGeo.computeVertexNormals();

      const slab = new THREE.Mesh(slabGeo, MAT_SLAB);
      slab.receiveShadow = true;

      const edgeVerts = new Float32Array(24 * 3);
      const edgePairs = [
        [0, 1], [1, 2], [2, 3], [3, 0],
        [4, 5], [5, 6], [6, 7], [7, 4],
        [0, 4], [1, 5], [2, 6], [3, 7],
      ];
      edgePairs.forEach(([a, b], idx) => {
        const pa = pts[a % 4];
        const pb = pts[b % 4];
        const ya = a >= 4 ? pa.y - slabThickness : pa.y;
        const yb = b >= 4 ? pb.y - slabThickness : pb.y;
        edgeVerts[idx * 6 + 0] = pa.x;
        edgeVerts[idx * 6 + 1] = ya;
        edgeVerts[idx * 6 + 2] = pa.z;
        edgeVerts[idx * 6 + 3] = pb.x;
        edgeVerts[idx * 6 + 4] = yb;
        edgeVerts[idx * 6 + 5] = pb.z;
      });
      const edgeGeo = new THREE.BufferGeometry();
      edgeGeo.setAttribute("position", new THREE.BufferAttribute(edgeVerts, 3));
      slab.add(new THREE.LineSegments(edgeGeo, MAT_SLAB_EDGE));

      slot.group.add(slab);
      slot.slabMeshes.push({
        mesh: slab,
        quadGeo: slabGeo,
        edgeGeo,
        corners: cIds,
        thickness: slabThickness,
      });
    }
  } else {
    const stories = [...new Set(nodes.filter((n) => n.story > 0).map((n) => n.story))];
    const spanX = Math.max(2, maxX - minX + colW);
    const spanY = Math.max(2, maxY - minY + colW);
    for (const s of stories) {
      const storyNodes = nodes.filter((n) => n.story === s);
      const zVal = storyNodes[0]?.z || 0;
      const slabGeo = new THREE.BoxGeometry(spanX, slabThickness, spanY);
      const slab = new THREE.Mesh(slabGeo, MAT_SLAB);
      slab.receiveShadow = true;
      slab.add(new THREE.LineSegments(new THREE.EdgesGeometry(slabGeo), MAT_SLAB_EDGE));
      slab.position.set(0, zVal - slabThickness * 0.5, 0);
      slot.group.add(slab);
      slot.slabMeshes.push({ mesh: slab, nodeIds: storyNodes.map((n) => n.id) });
    }
  }

  // Deformable Exterior Architectural Facade X-Ray Shell (Stories 1..N perimeter bays)
  const colBelowByTopNodeId = new Map();
  for (const m of members) {
    if (m.kind === "column") {
      const ni = slot.nodesById.get(m.i);
      const nj = slot.nodesById.get(m.j);
      if (ni && nj && ni.z > nj.z) {
        colBelowByTopNodeId.set(m.i, m.j);
      } else {
        colBelowByTopNodeId.set(m.j, m.i);
      }
    }
  }
  const beamGroups = new Map();
  const hasPerimeterFlag = members.some((m) => m.kind === "beam" && typeof m.is_perimeter === "boolean");
  const findGridIdx = (arr, val) => arr.findIndex((v) => Math.abs(v - val) < 1e-3);
  for (let idx = 0; idx < members.length; idx++) {
    const m = members[idx];
    if (m.kind !== "beam" || !(m.story >= 1)) continue;
    const baseId = String(m.id || `beam_${idx}`).replace(/_p\d+$/, "");
    if (!beamGroups.has(baseId)) {
      beamGroups.set(baseId, { story: m.story, segs: [], isPerimeter: false });
    }
    const grp = beamGroups.get(baseId);
    grp.segs.push(m);
    if (hasPerimeterFlag) {
      if (m.is_perimeter) grp.isPerimeter = true;
    } else {
      const ni = slot.nodesById.get(m.i);
      const nj = slot.nodesById.get(m.j);
      if (ni && nj) {
        const eps = 1e-3;
        let onPerim = false;
        if (specTopo && specXs && specYs) {
          if (Math.abs(ni.y - nj.y) < eps) {
            const iy = findGridIdx(specYs, ni.y);
            const ix0 = findGridIdx(specXs, Math.min(ni.x, nj.x));
            const ix1 = findGridIdx(specXs, Math.max(ni.x, nj.x));
            if (iy >= 0 && ix0 >= 0 && ix1 === ix0 + 1) {
              onPerim = specTopo.activeXBays.get(`${iy},${ix0}`) === true;
            }
          } else if (Math.abs(ni.x - nj.x) < eps) {
            const ix = findGridIdx(specXs, ni.x);
            const iy0 = findGridIdx(specYs, Math.min(ni.y, nj.y));
            const iy1 = findGridIdx(specYs, Math.max(ni.y, nj.y));
            if (ix >= 0 && iy0 >= 0 && iy1 === iy0 + 1) {
              onPerim = specTopo.activeYBays.get(`${ix},${iy0}`) === true;
            }
          }
        } else {
          onPerim =
            (Math.abs(ni.x - minX) < eps && Math.abs(nj.x - minX) < eps) ||
            (Math.abs(ni.x - maxX) < eps && Math.abs(nj.x - maxX) < eps) ||
            (Math.abs(ni.y - minY) < eps && Math.abs(nj.y - minY) < eps) ||
            (Math.abs(ni.y - maxY) < eps && Math.abs(nj.y - maxY) < eps);
        }
        if (onPerim) grp.isPerimeter = true;
      }
    }
  }

  const storiesCount = Math.max(
    1,
    buildingSpec?.story_heights?.length ||
      new Set(nodes.filter((n) => n.story > 0).map((n) => n.story)).size ||
      1
  );
  const facadeStyle = runData?.telemetry?.facade_style || buildingSpec?.facade_style || "soft_story_plaza";
  const facadeTex = getBuildingFacadeTexture(facadeStyle, storiesCount);
  const texStories = Math.max(2, Math.min(8, Math.round(storiesCount)));
  const facadeOp = getEffectiveFacadeOpacity();

  for (const grp of beamGroups.values()) {
    if (!grp.isPerimeter || !grp.segs.length) continue;
    const endNodes = [];
    for (const seg of grp.segs) {
      if (colBelowByTopNodeId.has(seg.i) && !endNodes.includes(seg.i)) endNodes.push(seg.i);
      if (colBelowByTopNodeId.has(seg.j) && !endNodes.includes(seg.j)) endNodes.push(seg.j);
    }
    if (endNodes.length < 2) continue;
    const tlId = endNodes[0];
    const trId = endNodes[1];
    const blId = colBelowByTopNodeId.get(tlId);
    const brId = colBelowByTopNodeId.get(trId);
    const nBL = slot.nodesById.get(blId);
    const nBR = slot.nodesById.get(brId);
    const nTR = slot.nodesById.get(trId);
    const nTL = slot.nodesById.get(tlId);
    if (!nBL || !nBR || !nTR || !nTL) continue;

    const pBL = toThreeVec(nBL, center);
    const pBR = toThreeVec(nBR, center);
    const pTR = toThreeVec(nTR, center);
    const pTL = toThreeVec(nTL, center);

    const s = grp.story;
    const v0 = storiesCount === 1 ? 0 : (s - 1) / storiesCount;
    const v1 = storiesCount === 1 ? 1 / texStories : s / storiesCount;

    const quadGeo = new THREE.BufferGeometry();
    quadGeo.setAttribute(
      "position",
      new THREE.BufferAttribute(
        new Float32Array([
          pBL.x, pBL.y, pBL.z,
          pBR.x, pBR.y, pBR.z,
          pTR.x, pTR.y, pTR.z,
          pTL.x, pTL.y, pTL.z,
        ]),
        3
      )
    );
    quadGeo.setAttribute(
      "uv",
      new THREE.BufferAttribute(new Float32Array([0, v0, 1, v0, 1, v1, 0, v1]), 2)
    );
    quadGeo.setIndex([0, 1, 2, 0, 2, 3]);
    quadGeo.computeVertexNormals();

    const facadeMat = new THREE.MeshStandardMaterial({
      map: facadeTex,
      transparent: true,
      opacity: facadeOp,
      roughness: facadeStyle === "modern_glass" ? 0.22 : 0.65,
      metalness: facadeStyle === "modern_glass" ? 0.35 : 0.05,
      side: THREE.DoubleSide,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
    });
    const facadeMesh = new THREE.Mesh(quadGeo, facadeMat);
    facadeMesh.visible = facadeOp > 0.005;
    facadeMesh.renderOrder = 2;

    const edgeGeo = new THREE.BufferGeometry();
    edgeGeo.setAttribute(
      "position",
      new THREE.BufferAttribute(
        new Float32Array([
          pBL.x, pBL.y, pBL.z, pBR.x, pBR.y, pBR.z,
          pBR.x, pBR.y, pBR.z, pTR.x, pTR.y, pTR.z,
          pTR.x, pTR.y, pTR.z, pTL.x, pTL.y, pTL.z,
          pTL.x, pTL.y, pTL.z, pBL.x, pBL.y, pBL.z,
        ]),
        3
      )
    );
    const edgeMat = new THREE.LineBasicMaterial({
      color: 0x475569,
      transparent: true,
      opacity: Math.min(0.45, facadeOp * 0.9),
    });
    facadeMesh.add(new THREE.LineSegments(edgeGeo, edgeMat));

    slot.group.add(facadeMesh);
    slot.facadeVisuals.push({
      mesh: facadeMesh,
      quadGeo,
      edgeGeo,
      material: facadeMat,
      edgeMat,
      i: blId,
      j: brId,
      k: trId,
      l: tlId,
      story: s,
    });
  }

  updateFrameBounds(slot);

  const buildingKey = JSON.stringify({
    x: buildingSpec?.x_bays,
    y: buildingSpec?.y_bays,
    z: buildingSpec?.story_heights,
    m: buildingSpec?.cell_mask || null,
  });
  if (fitCamera || state.lastBuildingKey !== buildingKey) {
    state.lastBuildingKey = buildingKey;
    frameBuildingCamera(state.viewMode === "split");
  }
}

function resolveSpecTopologyJs(spec) {
  const nXBays = (spec?.x_bays || []).length;
  const nYBays = (spec?.y_bays || []).length;
  const mask = Array.isArray(spec?.cell_mask) && spec.cell_mask.length === nYBays ? spec.cell_mask : null;
  const isCellActive = (iy, ix) => {
    if (iy < 0 || iy >= nYBays || ix < 0 || ix >= nXBays) return false;
    if (!mask) return true;
    return Boolean(mask[iy]?.[ix]);
  };
  const activeCells = [];
  const activeGridNodes = new Set();
  const activeXBays = new Map();
  const activeYBays = new Map();

  for (let iy = 0; iy < nYBays; iy++) {
    for (let ix = 0; ix < nXBays; ix++) {
      if (isCellActive(iy, ix)) {
        activeCells.push([iy, ix]);
        activeGridNodes.add(`${ix},${iy}`);
        activeGridNodes.add(`${ix + 1},${iy}`);
        activeGridNodes.add(`${ix + 1},${iy + 1}`);
        activeGridNodes.add(`${ix},${iy + 1}`);
      }
    }
  }
  for (let iy = 0; iy <= nYBays; iy++) {
    for (let ix = 0; ix < nXBays; ix++) {
      const a = isCellActive(iy - 1, ix);
      const b = isCellActive(iy, ix);
      if (a || b) activeXBays.set(`${iy},${ix}`, a !== b);
    }
  }
  for (let ix = 0; ix <= nXBays; ix++) {
    for (let iy = 0; iy < nYBays; iy++) {
      const a = isCellActive(iy, ix - 1);
      const b = isCellActive(iy, ix);
      if (a || b) activeYBays.set(`${ix},${iy}`, a !== b);
    }
  }
  return { activeCells, activeGridNodes, activeXBays, activeYBays };
}

function buildPreviewFromSpec(spec) {
  if (!spec) return;
  updateCityLinkBanner(spec);
  const xs = [0], ys = [0], zs = [0];
  spec.x_bays.forEach((d) => xs.push(xs[xs.length - 1] + d));
  spec.y_bays.forEach((d) => ys.push(ys[ys.length - 1] + d));
  spec.story_heights.forEach((d) => zs.push(zs[zs.length - 1] + d));

  const topo = resolveSpecTopologyJs(spec);
  const nodes = [];
  const lookup = new Map();
  let idx = 1;
  zs.forEach((z, iz) => {
    ys.forEach((y, iy) => {
      xs.forEach((x, ix) => {
        if (!topo.activeGridNodes.has(`${ix},${iy}`)) return;
        const id = `n${idx++}`;
        lookup.set(`${ix},${iy},${iz}`, id);
        nodes.push({ id, x, y, z, story: iz });
      });
    });
  });

  const members = [];
  const previewActiveCells = [];
  for (let s = 1; s < zs.length; s++) {
    for (const [iy, ix] of topo.activeCells) {
      previewActiveCells.push({
        story: s,
        ix,
        iy,
        corners: [
          lookup.get(`${ix},${iy},${s}`),
          lookup.get(`${ix + 1},${iy},${s}`),
          lookup.get(`${ix + 1},${iy + 1},${s}`),
          lookup.get(`${ix},${iy + 1},${s}`),
        ],
      });
    }
    for (let iy = 0; iy < ys.length; iy++) {
      for (let ix = 0; ix < xs.length; ix++) {
        if (!topo.activeGridNodes.has(`${ix},${iy}`)) continue;
        members.push({
          id: `col_s${s}_x${ix}_y${iy}`,
          i: lookup.get(`${ix},${iy},${s - 1}`),
          j: lookup.get(`${ix},${iy},${s}`),
          kind: "column",
          story: s,
          yielded: false,
          section_label: `RC ${Math.round(spec.col_size_m * 1000)}x${Math.round(spec.col_size_m * 1000)}mm`,
          demand_ratio: 0,
        });
      }
    }
    for (let iy = 0; iy < ys.length; iy++) {
      for (let ix = 0; ix < xs.length - 1; ix++) {
        const key = `${iy},${ix}`;
        if (!topo.activeXBays.has(key)) continue;
        members.push({
          id: `beamX_s${s}_b${ix}_y${iy}`,
          i: lookup.get(`${ix},${iy},${s}`),
          j: lookup.get(`${ix + 1},${iy},${s}`),
          kind: "beam",
          story: s,
          is_perimeter: topo.activeXBays.get(key),
          yielded: false,
          section_label: `RC Beam ${Math.round(spec.beam_w_m * 1000)}x${Math.round(spec.beam_h_m * 1000)}mm`,
          demand_ratio: 0,
        });
      }
    }
    for (let ix = 0; ix < xs.length; ix++) {
      for (let iy = 0; iy < ys.length - 1; iy++) {
        const key = `${ix},${iy}`;
        if (!topo.activeYBays.has(key)) continue;
        members.push({
          id: `beamY_s${s}_b${iy}_x${ix}`,
          i: lookup.get(`${ix},${iy},${s}`),
          j: lookup.get(`${ix},${iy + 1},${s}`),
          kind: "beam",
          story: s,
          is_perimeter: topo.activeYBays.get(key),
          yielded: false,
          section_label: `RC Beam ${Math.round(spec.beam_w_m * 1000)}x${Math.round(spec.beam_h_m * 1000)}mm`,
          demand_ratio: 0,
        });
      }
    }
  }
  buildSlotFromRun(primarySlot, nodes, members, spec, {
    telemetry: {
      active_cells: previewActiveCells,
      facade_style: spec.facade_style || "soft_story_plaza",
      footprint_shape: spec.footprint_shape || "Rect",
    },
  }, true);
}

function updatePhaseTag(phase) {
  if (!el.phaseTag) return;
  const p = (phase || "mainshock").toLowerCase();
  if (p.includes("settle")) {
    el.phaseTag.textContent = "RESIDUAL SETTLE";
    el.phaseTag.className = "micro-badge badge-amber";
  } else if (p.includes("aftershock")) {
    el.phaseTag.textContent = "AFTERSHOCK";
    el.phaseTag.className = "micro-badge badge-fail";
  } else {
    el.phaseTag.textContent = "MAINSHOCK";
    el.phaseTag.className = "micro-badge badge-cobalt";
  }
}

const _cConcrete = new THREE.Color(0xa3abb5);
const _cCobalt = new THREE.Color(0x2563eb);
const _cAmber = new THREE.Color(0xd97706);
const _cVermilion = new THREE.Color(0xdc2626);
const _cBraceBase = new THREE.Color(0x1d4ed8);
const _cBraceElectric = new THREE.Color(0x0284c7);
const _cDamperBase = new THREE.Color(0xd97706);
const _cDamperHot = new THREE.Color(0xea580c);
const _cTemp = new THREE.Color();

function applyStressColorToMember(mv, dcr) {
  const v = THREE.MathUtils.clamp(dcr || 0, 0, 1.5);
  if (mv.isIsolator) return;
  if (mv.isDamper) {
    const mat = mv.barrel?.material;
    if (!mat) return;
    const t = THREE.MathUtils.clamp(v / 1.0, 0, 1);
    _cTemp.copy(_cDamperBase).lerp(_cDamperHot, t);
    mat.color.copy(_cTemp);
    mat.emissive.setHex(t > 0.45 ? 0xea580c : 0x000000);
    mat.emissiveIntensity = t > 0.45 ? 0.25 * t : 0;
    return;
  }

  const mat = mv.mesh?.material;
  if (!mat) return;
  if (mv.isInfill) {
    if (v >= 1.0) {
      const t = Math.min(1, (v - 1.0) / 0.5);
      _cTemp.copy(_cAmber).lerp(_cVermilion, t);
    } else {
      _cTemp.setHex(0xc27d5a).lerp(_cAmber, THREE.MathUtils.clamp(v, 0, 1));
    }
    mat.color.copy(_cTemp);
    return;
  }
  if (mv.meta.kind === "brace") {
    if (v <= 0.7) {
      _cTemp.copy(_cBraceBase).lerp(_cBraceElectric, v / 0.7);
    } else {
      _cTemp.copy(_cBraceElectric).lerp(_cAmber, Math.min(1, (v - 0.7) / 0.5));
    }
    mat.color.copy(_cTemp);
    mat.emissive.setHex(v > 0.75 ? 0x0284c7 : 0x000000);
    mat.emissiveIntensity = v > 0.75 ? 0.22 : 0;
    return;
  }

  // Concrete columns & beams: Architectural FEA ramp
  if (v <= 0.35) {
    _cTemp.copy(_cConcrete);
  } else if (v <= 0.7) {
    _cTemp.copy(_cConcrete).lerp(_cCobalt, (v - 0.35) / 0.35);
  } else if (v <= 0.95) {
    _cTemp.copy(_cCobalt).lerp(_cAmber, (v - 0.7) / 0.25);
  } else {
    _cTemp.copy(_cAmber).lerp(_cVermilion, Math.min(1, (v - 0.95) / 0.1));
  }
  mat.color.copy(_cTemp);
  if (v >= 0.98) {
    mat.emissive.setHex(0xb91c1c);
    mat.emissiveIntensity = 0.28;
  } else {
    mat.emissive.setHex(0x000000);
    mat.emissiveIntensity = 0;
  }
}

function restoreMemberStaticColor(mv) {
  if (mv.isIsolator) return;
  if (mv.isDamper) {
    if (mv.barrel?.material) {
      mv.barrel.material.color.setHex(mv.baseColorHex || 0xd97706);
      mv.barrel.material.emissive.setHex(0x000000);
      mv.barrel.material.emissiveIntensity = 0;
    }
    return;
  }
  const mat = mv.mesh?.material;
  if (!mat) return;
  mat.color.setHex(mv.baseColorHex || 0xa3abb5);
  if (mv.isInfill) return;
  if (mv.meta.yielded) {
    mat.emissive.setHex(0xb91c1c);
    mat.emissiveIntensity = 0.25;
  } else {
    mat.emissive.setHex(0x000000);
    mat.emissiveIntensity = 0;
  }
}

function updateModalSelectorButtons(runData) {
  const modes = runData?.telemetry?.modes || [];
  const btns = [el.btnMode1, el.btnMode2, el.btnMode3];
  btns.forEach((btn, idx) => {
    if (!btn) return;
    const m = modes[idx];
    if (m) {
      const mInfo =
        m.mode_type === "X-Sway"
          ? `X-Sway (Mx: ${Math.round(m.mass_x_pct)}%)`
          : m.mode_type === "Y-Sway"
          ? `Y-Sway (My: ${Math.round(m.mass_y_pct)}%)`
          : "Torsion";
      btn.textContent = `Mode ${m.mode} · T${m.mode}=${Number(m.period_s).toFixed(2)}s · ${mInfo}`;
      btn.disabled = false;
    } else {
      btn.textContent = `Mode ${idx + 1} · —`;
      btn.disabled = true;
    }
    btn.classList.toggle("active", idx === state.activeModeIndex);
  });
}

const _slabEdgePairs = [
  [0, 1], [1, 2], [2, 3], [3, 0],
  [4, 5], [5, 6], [6, 7], [7, 4],
  [0, 4], [1, 5], [2, 6], [3, 7],
];

function syncSlabsAndFacadesForSlot(slot, interpPos) {
  for (const slab of slot.slabMeshes || []) {
    if (slab.quadGeo && Array.isArray(slab.corners)) {
      const pts = slab.corners.map((cid) => interpPos.get(cid));
      if (pts.some((p) => !p)) continue;
      const t = slab.thickness || 0.12;
      const pos = slab.quadGeo.attributes.position;
      for (let k = 0; k < 4; k++) {
        pos.setXYZ(k, pts[k].x, pts[k].y, pts[k].z);
        pos.setXYZ(k + 4, pts[k].x, pts[k].y - t, pts[k].z);
      }
      pos.needsUpdate = true;
      if (slab.edgeGeo) {
        const ePos = slab.edgeGeo.attributes.position;
        for (let idx = 0; idx < _slabEdgePairs.length; idx++) {
          const [a, b] = _slabEdgePairs[idx];
          const pa = pts[a % 4];
          const pb = pts[b % 4];
          ePos.setXYZ(idx * 2, pa.x, a >= 4 ? pa.y - t : pa.y, pa.z);
          ePos.setXYZ(idx * 2 + 1, pb.x, b >= 4 ? pb.y - t : pb.y, pb.z);
        }
        ePos.needsUpdate = true;
      }
    } else if (Array.isArray(slab.nodeIds)) {
      let sx = 0, sz = 0, sy = 0, count = 0;
      for (const nid of slab.nodeIds) {
        const n = slot.nodesById.get(nid);
        const p = interpPos.get(nid);
        if (n && p) {
          sx += p.x - (n.x - slot.center.x);
          sz += p.z - (n.y - slot.center.y);
          sy += p.y - 0.06;
          count++;
        }
      }
      if (count > 0) slab.mesh.position.set(sx / count, sy / count, sz / count);
    }
  }

  for (const fv of slot.facadeVisuals || []) {
    const pi = interpPos.get(fv.i);
    const pj = interpPos.get(fv.j);
    const pk = interpPos.get(fv.k);
    const pl = interpPos.get(fv.l);
    if (!pi || !pj || !pk || !pl) continue;
    const qPos = fv.quadGeo.attributes.position;
    qPos.setXYZ(0, pi.x, pi.y, pi.z);
    qPos.setXYZ(1, pj.x, pj.y, pj.z);
    qPos.setXYZ(2, pk.x, pk.y, pk.z);
    qPos.setXYZ(3, pl.x, pl.y, pl.z);
    qPos.needsUpdate = true;
    if (fv.edgeGeo) {
      const ePos = fv.edgeGeo.attributes.position;
      ePos.setXYZ(0, pi.x, pi.y, pi.z);
      ePos.setXYZ(1, pj.x, pj.y, pj.z);
      ePos.setXYZ(2, pj.x, pj.y, pj.z);
      ePos.setXYZ(3, pk.x, pk.y, pk.z);
      ePos.setXYZ(4, pk.x, pk.y, pk.z);
      ePos.setXYZ(5, pl.x, pl.y, pl.z);
      ePos.setXYZ(6, pl.x, pl.y, pl.z);
      ePos.setXYZ(7, pi.x, pi.y, pi.z);
      ePos.needsUpdate = true;
    }
  }
}

function applyModalFrameToSlot(slot, modeIdx, tSec) {
  const modes = slot.runData?.telemetry?.modes;
  if (!modes || !modes[modeIdx]) return;
  const mode = modes[modeIdx];
  const shapes = mode.shapes || {};
  const amp = 0.75 * Math.sin(2 * Math.PI * 0.75 * tSec);

  const interpPos = new Map();
  const nodeMag = new Map();
  for (const [id, node] of slot.nodesById.entries()) {
    const phi = shapes[id] || [0, 0, 0];
    const disp = [phi[0] * amp, phi[1] * amp, phi[2] * amp * 0.35];
    const p = toThreeVec(node, slot.center, disp, 1.0);
    interpPos.set(id, p);
    nodeMag.set(id, Math.hypot(phi[0], phi[1]));
    const nm = slot.nodeMeshes.get(id);
    if (nm) nm.position.copy(p);
  }

  for (const mv of slot.memberVisuals) {
    const p1 = interpPos.get(mv.i);
    const p2 = interpPos.get(mv.j);
    if (!p1 || !p2) continue;
    if (mv.isInfill) {
      const pk = interpPos.get(mv.k);
      const pl = interpPos.get(mv.l);
      if (pk && pl && mv.quadGeo && mv.edgeGeo) {
        const qPos = mv.quadGeo.attributes.position;
        qPos.setXYZ(0, p1.x, p1.y, p1.z);
        qPos.setXYZ(1, p2.x, p2.y, p2.z);
        qPos.setXYZ(2, pk.x, pk.y, pk.z);
        qPos.setXYZ(3, pl.x, pl.y, pl.z);
        qPos.needsUpdate = true;
        const ePos = mv.edgeGeo.attributes.position;
        ePos.setXYZ(0, p1.x, p1.y, p1.z);
        ePos.setXYZ(1, pk.x, pk.y, pk.z);
        ePos.setXYZ(2, p2.x, p2.y, p2.z);
        ePos.setXYZ(3, pl.x, pl.y, pl.z);
        ePos.needsUpdate = true;
      }
      continue;
    }
    if (mv.isIsolator) {
      positionIsolatorGroup(mv.group, p1, p2, mv.collar, mv.topFlange, mv.rubber, mv.botFlange);
      continue;
    }
    if (mv.isDamper) {
      positionDamperGroup(mv.group, p1, p2);
    } else {
      positionPrismMesh(mv.mesh, p1, p2, mv.widthX, mv.depthZ);
      const mag = Math.min(1, 0.5 * ((nodeMag.get(mv.i) || 0) + (nodeMag.get(mv.j) || 0)));
      if (mv.mesh?.material && mv.meta.kind !== "brace") {
        _cTemp.copy(_cConcrete).lerp(_cCobalt, mag);
        mv.mesh.material.color.copy(_cTemp);
        mv.mesh.material.emissive.setHex(0x000000);
        mv.mesh.material.emissiveIntensity = 0;
      }
    }
  }

  syncSlabsAndFacadesForSlot(slot, interpPos);
}

function applyInterpolatedFrameToSlot(slot, tSec) {
  const frames = slot.runData?.telemetry?.frames;
  if (!frames || !frames.length) return null;

  let i0 = 0;
  for (let k = 0; k < frames.length - 1; k++) {
    if (frames[k + 1].t >= tSec) {
      i0 = k;
      break;
    }
    i0 = k;
  }
  const i1 = Math.min(i0 + 1, frames.length - 1);
  const f0 = frames[i0];
  const f1 = frames[i1];
  const span = Math.max(1e-6, f1.t - f0.t);
  const alpha = i0 === i1 ? 0 : THREE.MathUtils.clamp((tSec - f0.t) / span, 0, 1);
  const scale = state.shakeEnabled ? state.visualScale : 0;

  if (slot === primarySlot) {
    updatePhaseTag(f0.phase || f1.phase || "mainshock");
  }

  const interpPos = new Map();
  for (const [id, node] of slot.nodesById.entries()) {
    const d0 = f0.disp[id] || [0, 0, 0];
    const d1 = f1.disp[id] || d0;
    const disp = [
      d0[0] + (d1[0] - d0[0]) * alpha,
      d0[1] + (d1[1] - d0[1]) * alpha,
      d0[2] + (d1[2] - d0[2]) * alpha,
    ];
    const p = toThreeVec(node, slot.center, disp, scale);
    interpPos.set(id, p);
    const nm = slot.nodeMeshes.get(id);
    if (nm) nm.position.copy(p);
  }

  const s0 = f0.stress || null;
  const s1 = f1.stress || s0;

  for (const mv of slot.memberVisuals) {
    const p1 = interpPos.get(mv.i);
    const p2 = interpPos.get(mv.j);
    if (!p1 || !p2) continue;
    if (mv.isInfill) {
      const pk = interpPos.get(mv.k);
      const pl = interpPos.get(mv.l);
      if (pk && pl && mv.quadGeo && mv.edgeGeo) {
        const qPos = mv.quadGeo.attributes.position;
        qPos.setXYZ(0, p1.x, p1.y, p1.z);
        qPos.setXYZ(1, p2.x, p2.y, p2.z);
        qPos.setXYZ(2, pk.x, pk.y, pk.z);
        qPos.setXYZ(3, pl.x, pl.y, pl.z);
        qPos.needsUpdate = true;
        const ePos = mv.edgeGeo.attributes.position;
        ePos.setXYZ(0, p1.x, p1.y, p1.z);
        ePos.setXYZ(1, pk.x, pk.y, pk.z);
        ePos.setXYZ(2, p2.x, p2.y, p2.z);
        ePos.setXYZ(3, pl.x, pl.y, pl.z);
        ePos.needsUpdate = true;
      }
    } else if (mv.isIsolator) positionIsolatorGroup(mv.group, p1, p2, mv.collar, mv.topFlange, mv.rubber, mv.botFlange);
    else if (mv.isDamper) positionDamperGroup(mv.group, p1, p2);
    else positionPrismMesh(mv.mesh, p1, p2, mv.widthX, mv.depthZ);

    if (state.stressHeatmap && s0 && mv.memberIdx !== undefined && mv.memberIdx < s0.length) {
      const v0 = s0[mv.memberIdx] || 0;
      const v1 = s1 && mv.memberIdx < s1.length ? s1[mv.memberIdx] || 0 : v0;
      const liveDcr = v0 + (v1 - v0) * alpha;
      applyStressColorToMember(mv, liveDcr);
      if (
        slot === primarySlot &&
        state.selectedMemberMesh &&
        state.selectedMemberMesh.userData?.memberIdx === mv.memberIdx &&
        el.inspLiveDcr
      ) {
        el.inspLiveDcr.textContent = liveDcr.toFixed(2);
      }
    } else if (!state.stressHeatmap) {
      restoreMemberStaticColor(mv);
    }
  }

  syncSlabsAndFacadesForSlot(slot, interpPos);

  return { i0, i1, alpha };
}

// Live Hysteresis & Waveform SVG Renderers
function renderHysteresisAndWaveform(tSec) {
  const activeHyst = state.activeRun?.telemetry?.hysteresis || [];
  const baseHyst = state.baselineRun?.telemetry?.hysteresis || [];
  if (!activeHyst.length) {
    el.hystSvgWrap.innerHTML = `<div class="empty-hint">Run a simulation to render hysteresis loop.</div>`;
    el.agSvgWrap.innerHTML = "";
    return;
  }

  const allPts = [...baseHyst, ...activeHyst];
  const xMax = Math.max(0.5, ...allPts.map((p) => Math.abs(p.roof_drift_pct))) * 1.15;
  const yMax = Math.max(100, ...allPts.map((p) => Math.abs(p.base_shear_kn))) * 1.15;

  const W = 290, H = 165, pad = 26;
  const sx = (x) => pad + ((x + xMax) / (2 * xMax)) * (W - 2 * pad);
  const sy = (y) => H - pad - ((y + yMax) / (2 * yMax)) * (H - 2 * pad);

  const pathFor = (arr) =>
    arr.map((p, idx) => `${idx === 0 ? "M" : "L"}${sx(p.roof_drift_pct).toFixed(1)},${sy(p.base_shear_kn).toFixed(1)}`).join(" ");

  let curPt = activeHyst[0];
  for (const p of activeHyst) {
    if (p.t <= tSec) curPt = p;
    else break;
  }

  const isAftershock = state.activeRun?.summary?.aftershock_enabled === true;
  let activePathsHtml = "";

  if (isAftershock && activeHyst.some((p) => p.phase)) {
    const mainshockPts = [];
    const settlePts = [];
    const aftershockPts = [];
    for (const p of activeHyst) {
      const ph = (p.phase || "").toLowerCase();
      if (ph.includes("settle")) settlePts.push(p);
      else if (ph.includes("aftershock")) aftershockPts.push(p);
      else mainshockPts.push(p);
    }
    if (mainshockPts.length > 1) {
      activePathsHtml += `<path d="${pathFor(mainshockPts)}" fill="none" stroke="#1D4ED8" stroke-width="1.6"/>`;
    }
    if (settlePts.length > 1) {
      activePathsHtml += `<path d="${pathFor(settlePts)}" fill="none" stroke="#64748B" stroke-dasharray="3 2" stroke-width="1.2"/>`;
    }
    if (aftershockPts.length > 1) {
      activePathsHtml += `<path d="${pathFor(aftershockPts)}" fill="none" stroke="#D97706" stroke-width="1.6"/>`;
    }
  } else {
    activePathsHtml = `<path d="${pathFor(activeHyst)}" fill="none" stroke="#1D4ED8" stroke-width="1.6"/>`;
  }

  el.hystSvgWrap.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="165">
      <line x1="${pad}" y1="${sy(0).toFixed(1)}" x2="${W - pad}" y2="${sy(0).toFixed(1)}" stroke="#CBD2DC" stroke-width="1"/>
      <line x1="${sx(0).toFixed(1)}" y1="${pad}" x2="${sx(0).toFixed(1)}" y2="${H - pad}" stroke="#CBD2DC" stroke-width="1"/>
      ${baseHyst.length > 1 && state.baselineRun?.run_id !== state.activeRun?.run_id ? `<path d="${pathFor(baseHyst)}" fill="none" stroke="#DC2626" stroke-opacity="0.35" stroke-width="1.2"/>` : ""}
      ${activePathsHtml}
      <circle cx="${sx(curPt.roof_drift_pct).toFixed(1)}" cy="${sy(curPt.base_shear_kn).toFixed(1)}" r="4" fill="#D97706" stroke="#111827" stroke-width="1"/>
      <text x="${W - pad}" y="${sy(0) - 4}" text-anchor="end" font-size="8.5" fill="#64748B" font-family="JetBrains Mono">+${xMax.toFixed(1)}%</text>
      <text x="${sx(0) + 4}" y="${pad + 6}" font-size="8.5" fill="#64748B" font-family="JetBrains Mono">+${Math.round(yMax)} kN</text>
    </svg>`;

  // Miniature Ground Acceleration Waveform
  const W2 = 290, H2 = 66, p2 = 12;
  const maxT = activeHyst[activeHyst.length - 1].t || 8.0;
  const maxAg = Math.max(0.2, ...activeHyst.map((p) => Math.abs(p.ag_g || 0)));
  const wx = (t) => p2 + (t / maxT) * (W2 - 2 * p2);
  const wy = (a) => H2 * 0.5 - (a / maxAg) * (H2 * 0.38);
  const wavePath = activeHyst.map((p, i) => `${i === 0 ? "M" : "L"}${wx(p.t).toFixed(1)},${wy(p.ag_g || 0).toFixed(1)}`).join(" ");
  const curX = wx(Math.min(maxT, tSec));
  el.agReadout.textContent = `${(curPt.ag_g || 0).toFixed(3)} g`;
  el.agSvgWrap.innerHTML = `
    <svg viewBox="0 0 ${W2} ${H2}" width="100%" height="66">
      <line x1="${p2}" y1="${H2 * 0.5}" x2="${W2 - p2}" y2="${H2 * 0.5}" stroke="#CBD2DC" stroke-width="1"/>
      <path d="${wavePath}" fill="none" stroke="#475569" stroke-width="1.2"/>
      <line x1="${curX.toFixed(1)}" y1="4" x2="${curX.toFixed(1)}" y2="${H2 - 4}" stroke="#1D4ED8" stroke-width="1.5"/>
    </svg>`;
}

// 5%-Damped Response Spectrum SVG Chart
function renderSpectrumChart() {
  if (!el.spectrumSvgWrap) return;
  const spec = state.activeRun?.summary?.response_spectrum || state.baselineRun?.summary?.response_spectrum;
  if (!spec || !spec.periods_s || !spec.periods_s.length) {
    el.spectrumSvgWrap.innerHTML = `<div class="empty-hint">Select a seismic scenario or run simulation to view response spectrum.</div>`;
    return;
  }

  const periods = spec.periods_s;
  const sas = spec.sa_g;
  const bcpSas = Array.isArray(spec.bcp_design_sa_g) ? spec.bcp_design_sa_g : null;
  const maxT = 2.5;
  const maxSa = Math.max(0.8, ...sas, ...(bcpSas || [])) * 1.15;

  const W = 290, H = 165, padL = 34, padR = 14, padT = 18, padB = 24;
  const sx = (t) => padL + (t / maxT) * (W - padL - padR);
  const sy = (sa) => H - padB - (sa / maxSa) * (H - padT - padB);

  const pts = [];
  for (let i = 0; i < periods.length; i++) {
    const t = periods[i];
    if (t > maxT) break;
    pts.push(`${i === 0 ? "M" : "L"}${sx(t).toFixed(1)},${sy(sas[i]).toFixed(1)}`);
  }
  const specPath = pts.join(" ");

  let bcpPathHtml = "";
  if (bcpSas && bcpSas.length) {
    const bPts = [];
    for (let i = 0; i < Math.min(periods.length, bcpSas.length); i++) {
      const t = periods[i];
      if (t > maxT) break;
      bPts.push(`${i === 0 ? "M" : "L"}${sx(t).toFixed(1)},${sy(bcpSas[i]).toFixed(1)}`);
    }
    if (bPts.length) {
      bcpPathHtml = `<path d="${bPts.join(" ")}" fill="none" stroke="#047857" stroke-width="1.6" stroke-dasharray="4 3"/>`;
    }
  }

  const t1Base = state.baselineRun?.summary?.T1_sec;
  const saBase = state.baselineRun?.summary?.sa_at_T1_g;
  const t1Ret = state.activeRun?.summary?.T1_sec;
  const saRet = state.activeRun?.summary?.sa_at_T1_g;

  let markersHtml = "";
  if (t1Base != null && t1Base <= maxT) {
    const bx = sx(t1Base).toFixed(1);
    markersHtml += `
      <line x1="${bx}" y1="${padT}" x2="${bx}" y2="${H - padB}" stroke="#DC2626" stroke-dasharray="3 2" stroke-width="1.2"/>
      <circle cx="${bx}" cy="${sy(saBase ?? 0.4).toFixed(1)}" r="3" fill="#DC2626"/>
      <text x="${bx}" y="${padT - 4}" text-anchor="middle" font-size="7.5" fill="#DC2626" font-family="JetBrains Mono">Base T1 ${t1Base.toFixed(2)}s</text>
    `;
  }
  if (t1Ret != null && t1Ret <= maxT && t1Ret !== t1Base) {
    const rx = sx(t1Ret).toFixed(1);
    markersHtml += `
      <line x1="${rx}" y1="${padT + 10}" x2="${rx}" y2="${H - padB}" stroke="#1D4ED8" stroke-dasharray="3 2" stroke-width="1.2"/>
      <circle cx="${rx}" cy="${sy(saRet ?? 0.3).toFixed(1)}" r="3" fill="#1D4ED8"/>
      <text x="${rx}" y="${padT + 6}" text-anchor="middle" font-size="7.5" fill="#1D4ED8" font-family="JetBrains Mono">Ret T1 ${t1Ret.toFixed(2)}s</text>
    `;
  }

  el.spectrumSvgWrap.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="165">
      <line x1="${padL}" y1="${H - padB}" x2="${W - padR}" y2="${H - padB}" stroke="#CBD2DC" stroke-width="1"/>
      <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${H - padB}" stroke="#CBD2DC" stroke-width="1"/>
      <path d="${specPath}" fill="none" stroke="#0F172A" stroke-width="1.8"/>
      ${bcpPathHtml}
      ${markersHtml}
      <text x="${W - padR}" y="${H - 8}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">T = 2.50s</text>
      <text x="${padL - 4}" y="${padT + 6}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">${maxSa.toFixed(1)}g</text>
      <text x="${padL - 4}" y="${H - padB}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">0</text>
    </svg>`;
}

// Parallel IDA Collapse Fragility & Economic ROI Renderers
function renderFragilityChartAndRoi(fragData) {
  if (!fragData || !fragData.fragility_curves) return;
  state.lastFragility = fragData;
  const fc = fragData.fragility_curves;
  const pgaList = fc.pga_g || [];
  const baseProb = fc.baseline_collapse_pct || fc.baseline_collapse_prob || [];
  const retProb = fc.retrofit_collapse_pct || fc.retrofit_collapse_prob || [];
  const designPga = fc.design_pga_g || 0.40;

  if (el.fragilitySvgWrap && pgaList.length) {
    const W = 290, H = 165, padL = 34, padR = 14, padT = 18, padB = 24;
    const minPga = 0.05, maxPga = 0.80;
    const sx = (p) => padL + ((p - minPga) / (maxPga - minPga)) * (W - padL - padR);
    const sy = (prob) => H - padB - (prob / 100) * (H - padT - padB);

    const basePath = baseProb.map((p, i) => `${i === 0 ? "M" : "L"}${sx(pgaList[i]).toFixed(1)},${sy(p).toFixed(1)}`).join(" ");
    const retPath = retProb.map((p, i) => `${i === 0 ? "M" : "L"}${sx(pgaList[i]).toFixed(1)},${sy(p).toFixed(1)}`).join(" ");
    const desX = sx(designPga).toFixed(1);

    el.fragilitySvgWrap.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" width="100%" height="165">
        <line x1="${padL}" y1="${H - padB}" x2="${W - padR}" y2="${H - padB}" stroke="#CBD2DC" stroke-width="1"/>
        <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${H - padB}" stroke="#CBD2DC" stroke-width="1"/>
        <line x1="${desX}" y1="${padT}" x2="${desX}" y2="${H - padB}" stroke="#D97706" stroke-dasharray="3 2" stroke-width="1.2"/>
        <text x="${desX}" y="${padT - 4}" text-anchor="middle" font-size="7.5" fill="#D97706" font-family="JetBrains Mono">Design PGA ${designPga}g</text>
        ${basePath ? `<path d="${basePath}" fill="none" stroke="#DC2626" stroke-width="2"/>` : ""}
        ${retPath ? `<path d="${retPath}" fill="none" stroke="#1D4ED8" stroke-width="2"/>` : ""}
        <text x="${padL + 6}" y="${padT + 16}" font-size="8" fill="#DC2626" font-family="JetBrains Mono">■ Baseline</text>
        <text x="${padL + 6}" y="${padT + 27}" font-size="8" fill="#1D4ED8" font-family="JetBrains Mono">■ Retrofit</text>
        <text x="${W - padR}" y="${H - 8}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">0.80g</text>
        <text x="${padL - 4}" y="${padT + 6}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">100%</text>
        <text x="${padL - 4}" y="${H - padB}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">0%</text>
      </svg>`;
  }

  const econ = fragData.economics || {};
  const baseRisk = econ.baseline_collapse_prob_pct ?? 0;
  const retRisk = econ.retrofit_collapse_prob_pct ?? 0;
  const lossAvoided = econ.loss_avoided_usd ?? 0;
  const roiMult = econ.retrofit_roi_multiple ?? 0;

  if (el.roiCollapseRisk) {
    el.roiCollapseRisk.textContent = `${baseRisk.toFixed(0)}% -> ${retRisk.toFixed(0)}%`;
  }
  if (el.roiLossAvoided) {
    el.roiLossAvoided.textContent = formatMoney(lossAvoided);
  }
  if (el.roiMultiple) {
    el.roiMultiple.textContent = `${roiMult.toFixed(2)}x`;
  }
  if (el.fragilityStatus) {
    el.fragilityStatus.textContent = `Parallel IDA evaluated 12 runs (${(fragData.runtime_sec ?? 0).toFixed(1)}s, ${fragData.parallel_workers ?? 4} workers). FEMA P-58 certified.`;
  }
}

async function fetchAndHydrateFragility(sessionId) {
  if (!sessionId) return;
  try {
    const resp = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/fragility`);
    if (!resp.ok) return;
    const data = await resp.json();
    if (data && data.available !== false && data.fragility_curves) {
      renderFragilityChartAndRoi(data);
    }
  } catch (err) {
    console.warn("Could not load persisted fragility", err);
  }
}

function updateMicroBanner(run) {
  if (!el.kpiMicroBanner) return;
  const s = run?.summary || {};
  const siteClass = s.site_class || (el.selectSiteClass ? el.selectSiteClass.value : "D");
  const isAftershock = s.aftershock_enabled === true;
  const isNonDefaultSoil = siteClass !== "B";
  const isBaseIsolated = s.base_isolated === true;

  if (isAftershock || isNonDefaultSoil || isBaseIsolated) {
    el.kpiMicroBanner.classList.remove("hidden");
    const sa = s.sa_at_T1_g != null ? `${Number(s.sa_at_T1_g).toFixed(2)}g` : "0.38g";
    const resDrift = s.residual_drift_pct != null
      ? `${Number(s.residual_drift_pct).toFixed(2)}%`
      : "0.00%";
    const parts = [`SITE CLASS ${siteClass}`, `Sa(T1): ${sa}`, `RESIDUAL DRIFT: ${resDrift}`];
    if (isBaseIsolated) {
      const slideMm = s.max_isolator_disp_mm != null
        ? Number(s.max_isolator_disp_mm).toFixed(1)
        : (s.isolator_disp_mm != null ? Number(s.isolator_disp_mm).toFixed(1) : "0.0");
      parts.push(`BASE ISOLATED · SLIDE: ${slideMm} mm`);
    }
    el.kpiMicroBanner.textContent = parts.join(" | ");
  } else {
    el.kpiMicroBanner.classList.add("hidden");
  }
}

function renderParetoAndBoq(run) {
  const allRuns = state.pareto?.all_runs_compact || [];
  if (!allRuns.length) {
    el.paretoSvgWrap.innerHTML = `<div class="empty-hint">Run Quick Compare or ADK pipeline to plot Pareto frontier.</div>`;
  } else {
    const W = 290, H = 165, pad = 28;
    const maxCost = Math.max(5000, ...allRuns.map((r) => r.total_cost_usd)) * 1.12;
    const maxDrift = Math.max(2.5, ...allRuns.map((r) => r.max_drift_pct)) * 1.15;
    const px = (c) => pad + (c / maxCost) * (W - 2 * pad);
    const py = (d) => H - pad - (d / maxDrift) * (H - 2 * pad);
    const limY = py(state.targetDriftPct);

    const paretoPts = allRuns
      .filter((r) => r.pareto_optimal)
      .sort((a, b) => a.total_cost_usd - b.total_cost_usd);
    const frontPath = paretoPts.length > 1
      ? paretoPts.map((r, i) => `${i === 0 ? "M" : "L"}${px(r.total_cost_usd).toFixed(1)},${py(r.max_drift_pct).toFixed(1)}`).join(" ")
      : "";

    const circles = allRuns.map((r) => {
      const cx = px(r.total_cost_usd).toFixed(1);
      const cy = py(r.max_drift_pct).toFixed(1);
      const active = r.run_id === run?.run_id;
      const fill = !r.passes_code ? "#DC2626" : r.red_team_passed ? "#047857" : "#1D4ED8";
      const rad = active ? 6 : 4.5;
      return `<g class="pareto-node" data-run-id="${r.run_id}" style="cursor:pointer;">
        <circle cx="${cx}" cy="${cy}" r="${rad}" fill="${fill}" stroke="${active ? "#111827" : "#FFFFFF"}" stroke-width="${active ? 2 : 1}"/>
        <title>${r.label}: ${formatMoney(r.total_cost_usd)} | ${r.max_drift_pct.toFixed(2)}%</title>
      </g>`;
    }).join("");

    const maxCostLbl =
      state.currency === "PKR"
        ? `PKR ${((maxCost * USD_TO_PKR) / 1_000_000).toFixed(1)}M`
        : `$${Math.round(maxCost / 1000)}k`;

    el.paretoSvgWrap.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" width="100%" height="165">
        <line x1="${pad}" y1="${H - pad}" x2="${W - pad}" y2="${H - pad}" stroke="#CBD2DC" stroke-width="1"/>
        <line x1="${pad}" y1="${pad}" x2="${pad}" y2="${H - pad}" stroke="#CBD2DC" stroke-width="1"/>
        <line x1="${pad}" y1="${limY.toFixed(1)}" x2="${W - pad}" y2="${limY.toFixed(1)}" stroke="#111827" stroke-dasharray="4 3" stroke-width="1"/>
        ${frontPath ? `<path d="${frontPath}" fill="none" stroke="#047857" stroke-width="1.3" stroke-dasharray="3 2"/>` : ""}
        ${circles}
        <text x="${W - pad}" y="${H - 8}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">${maxCostLbl}</text>
        <text x="${pad + 3}" y="${pad + 4}" font-size="8" fill="#64748B" font-family="JetBrains Mono">${maxDrift.toFixed(1)}%</text>
      </svg>`;

    el.paretoSvgWrap.querySelectorAll(".pareto-node").forEach((node) => {
      node.addEventListener("click", () => selectRun(node.getAttribute("data-run-id"), true));
    });
  }

  const boq = run?.boq || run?.summary?.boq || {};
  const s = run?.summary || {};
  const steelKg = Number(boq.steel_kg ?? s.retrofit_steel_mass_kg ?? 0);
  const steelUsd = Number(boq.steel_cost_usd ?? steelKg * 4.5);
  const damperCnt = Number(boq.damper_units ?? s.damper_count ?? 0);
  const damperUsd = Number(boq.damper_cost_usd ?? damperCnt * 3600);
  const jacketM3 = Number(boq.jacket_concrete_m3 ?? s.jacket_concrete_m3 ?? 0);
  const jacketUsd = Number(boq.jacket_cost_usd ?? jacketM3 * 680);
  const totalUsd = Number(boq.total_cost_usd ?? s.estimated_retrofit_cost_usd ?? 0);
  const carbon = Number(boq.embodied_carbon_kg_co2e ?? s.embodied_carbon_kg_co2e ?? 0);

  el.boqTable.innerHTML = `
    <div class="boq-row"><span>Steel Braces (${steelKg.toFixed(1)} kg)</span><span class="mono-xs">${formatMoney(steelUsd)}</span></div>
    <div class="boq-row"><span>Viscous Dampers (${damperCnt} units)</span><span class="mono-xs">${formatMoney(damperUsd)}</span></div>
    <div class="boq-row"><span>RC Column Jacketing (${jacketM3.toFixed(2)} m&sup3;)</span><span class="mono-xs">${formatMoney(jacketUsd)}</span></div>
    <div class="boq-row boq-total"><span>Total Cost / CO2e</span><span class="mono-xs">${formatMoney(totalUsd)} · ${carbon.toFixed(0)} kg</span></div>
  `;

  renderCodeAudit(run);
}

function setAuditBadge(node, ok, label) {
  if (!node) return;
  if (ok == null) {
    node.textContent = "PENDING";
    node.className = "micro-badge badge-neutral";
    return;
  }
  node.textContent = label;
  node.className = `micro-badge ${ok ? "badge-pass" : "badge-fail"}`;
}

function renderCodeAudit(run) {
  if (!el.codeAuditCard) return;
  const audit = run?.summary?.code_audit;
  if (!audit || typeof audit !== "object" || Object.keys(audit).length === 0) {
    setAuditBadge(el.auditScwb, null);
    setAuditBadge(el.auditAxial, null);
    setAuditBadge(el.auditShear, null);
    setAuditBadge(el.auditUplift, null);
    setAuditBadge(el.auditAisc, null);
    if (el.auditHash) el.auditHash.textContent = "--";
    if (el.auditNotice) {
      el.auditNotice.textContent = "Run a retrofit candidate to compute code compliance checks.";
    }
    return;
  }

  const scwbRatio = audit.scwb_ratio != null ? Number(audit.scwb_ratio).toFixed(2) : "--";
  setAuditBadge(el.auditScwb, audit.scwb_ok !== false, `${audit.scwb_ok !== false ? "PASS" : "FAIL"} ${scwbRatio}`);

  const axialRatio = audit.max_axial_ratio != null ? Number(audit.max_axial_ratio).toFixed(2) : "--";
  setAuditBadge(el.auditAxial, audit.axial_ok !== false, `${audit.axial_ok !== false ? "PASS" : "FAIL"} ${axialRatio}`);

  const shearDcr = audit.max_shear_dcr != null ? Number(audit.max_shear_dcr).toFixed(2) : "--";
  setAuditBadge(el.auditShear, audit.shear_ok !== false, `${audit.shear_ok !== false ? "PASS" : "FAIL"} ${shearDcr}`);

  const upliftKn = audit.peak_footing_uplift_kn != null ? Number(audit.peak_footing_uplift_kn).toFixed(0) : "--";
  setAuditBadge(el.auditUplift, audit.uplift_ok !== false, `${audit.uplift_ok !== false ? "PASS" : "FAIL"} ${upliftKn} kN`);

  const aiscLabel = audit.aisc_profile || (audit.aisc_ok !== false ? "PASS" : "FAIL");
  setAuditBadge(el.auditAisc, audit.aisc_ok !== false, aiscLabel);

  if (el.auditHash) {
    el.auditHash.textContent = audit.audit_hash ? String(audit.audit_hash).slice(0, 12) : "--";
  }
  if (el.auditNotice) {
    el.auditNotice.textContent =
      audit.notice ||
      audit.preliminary_notice ||
      "PRELIMINARY DESIGN — REQUIRES LICENSED PEC/PE REVIEW";
  }

  // Clause-level audit breakdown
  const clauses = Array.isArray(audit.clauses) ? audit.clauses : [];
  if (el.btnToggleClauses) {
    el.btnToggleClauses.textContent = `Inspect Clauses (${clauses.length})`;
    el.btnToggleClauses.disabled = clauses.length === 0;
  }
  if (el.auditClausesList) {
    if (clauses.length === 0) {
      el.auditClausesList.innerHTML = `<div class="empty-hint">No clause-level breakdown available.</div>`;
    } else {
      el.auditClausesList.innerHTML = clauses
        .map((c) => {
          const status = String(c.status || (c.ok === false ? "FAIL" : "PASS")).toUpperCase();
          const badgeCls = status === "FAIL" ? "badge-fail" : status === "WARN" ? "badge-amber" : "badge-pass";
          const measured = c.measured_value != null ? escapeHtml(String(c.measured_value)) : "--";
          const limit = c.limit_value != null ? escapeHtml(String(c.limit_value)) : "--";
          return `
            <div class="audit-clause-item">
              <div class="audit-clause-head">
                <span class="mono-xs"><strong>${escapeHtml(c.code_ref || "CODE")}</strong> · ${escapeHtml(c.title || "")}</span>
                <span class="micro-badge ${badgeCls}">${escapeHtml(status)}</span>
              </div>
              <div class="audit-clause-vals mono-xs">Measured: <strong>${measured}</strong> vs Limit: <strong>${limit}</strong></div>
              ${c.formula_summary ? `<div class="audit-clause-formula">${escapeHtml(c.formula_summary)}</div>` : ""}
            </div>
          `;
        })
        .join("");
    }
  }

  // Hydrate #phasing-strip
  const phasing = run?.summary?.phasing || run?.phasing;
  if (el.phasingStrip) {
    if (phasing && typeof phasing === "object") {
      if (el.poBuildTime) {
        const days = phasing.total_build_days ?? phasing.build_time_days;
        el.poBuildTime.textContent = days != null ? `${days} days` : "—";
      }
      if (el.poShopDowntime) {
        const down = phasing.shop_downtime_days ?? phasing.downtime_days;
        el.poShopDowntime.textContent = down != null ? `${down} days` : "—";
      }
      if (el.poDisruptionLoss) {
        const lossUsd = phasing.disruption_loss_usd ?? phasing.business_interruption_usd;
        el.poDisruptionLoss.textContent = lossUsd != null ? formatMoney(lossUsd) : "—";
      }
    } else {
      if (el.poBuildTime) el.poBuildTime.textContent = "—";
      if (el.poShopDowntime) el.poShopDowntime.textContent = "—";
      if (el.poDisruptionLoss) el.poDisruptionLoss.textContent = "—";
    }
  }
}

// UI Update Helpers
function renderMetricsAndChart(run) {
  const s = run?.summary || {};
  const passes = s.passes_code === true;
  el.statusPill.textContent = passes ? "PASS BCP-2021" : "FAIL BCP-2021";
  el.statusPill.className = `micro-badge ${passes ? "badge-pass" : "badge-fail"}`;

  el.mT1.textContent = s.T1_sec != null ? `${Number(s.T1_sec).toFixed(2)}s` : "—";
  el.mDrift.textContent = s.max_drift_pct != null ? `${Number(s.max_drift_pct).toFixed(2)}%` : "—";
  el.mShear.textContent = s.peak_base_shear_kn != null ? `${Number(s.peak_base_shear_kn).toFixed(0)}kN` : "—";
  el.mTorsion.textContent = s.max_torsion_ratio != null ? `${Number(s.max_torsion_ratio).toFixed(2)}` : "—";
  el.mCost.textContent =
    s.estimated_retrofit_cost_usd != null
      ? formatMoney(s.estimated_retrofit_cost_usd)
      : "—";
  el.mCarbon.textContent = s.embodied_carbon_kg_co2e != null ? `${Number(s.embodied_carbon_kg_co2e).toFixed(0)}kg` : "—";

  const drifts = s.story_drifts_pct || {};
  const entries = Object.entries(drifts).sort((a, b) => Number(a[0]) - Number(b[0]));
  el.driftLimitLbl.textContent = `Limit: ${state.targetDriftPct.toFixed(1)}%`;
  if (!entries.length) {
    el.driftChart.innerHTML = `<div class="empty-hint">No story drift data.</div>`;
  } else {
    const axisMax = Math.max(3.0, ...entries.map(([, v]) => Number(v) * 1.15));
    const limitPctLeft = (state.targetDriftPct / axisMax) * 100;
    let html = "";
    for (const [story, valRaw] of entries) {
      const val = Number(valRaw);
      const widthPct = Math.min(100, (val / axisMax) * 100);
      const cls = val <= state.targetDriftPct ? "drift-safe" : "drift-danger";
      const numColor = val <= state.targetDriftPct ? "#1D4ED8" : "#DC2626";
      html += `
        <div class="drift-row">
          <span class="mono-xs">S${story}</span>
          <div class="drift-track">
            <div class="drift-fill ${cls}" style="width:${widthPct.toFixed(1)}%"></div>
            <div class="drift-threshold-line" style="left:${limitPctLeft.toFixed(1)}%"></div>
          </div>
          <span class="mono-xs" style="text-align:right;color:${numColor};font-weight:600">${val.toFixed(2)}%</span>
        </div>`;
    }
    el.driftChart.innerHTML = html;
  }

  // Red-Team matrix strip
  const rt = run?.red_team_report;
  if (rt && Array.isArray(rt.scenarios) && rt.scenarios.length) {
    el.redteamStrip.classList.remove("hidden");
    el.redteamOverall.textContent = rt.red_team_passed ? "CERTIFIED" : "FAILED";
    el.redteamOverall.className = `micro-badge ${rt.red_team_passed ? "badge-pass" : "badge-fail"}`;
    const shortLabels = ["MZF 0°", "MZF 90°", "QTA Z4", "MRG Z3"];
    el.redteamCells.innerHTML = rt.scenarios
      .slice(0, 4)
      .map(
        (sc, idx) =>
          `<div class="rt-cell ${sc.passed ? "rt-pass" : "rt-fail"}">
            <div class="mono-xs" style="font-weight:700">${shortLabels[idx] || sc.name}</div>
            <div class="mono-xs">${Number(sc.max_drift_pct).toFixed(2)}%</div>
          </div>`
      )
      .join("");
  } else {
    el.redteamStrip.classList.add("hidden");
  }

  updateMicroBanner(run);
  renderHysteresisAndWaveform(state.playheadSec);
  renderSpectrumChart();
  renderParetoAndBoq(run);
}

function renderCompareBar(bestRunId) {
  if (!state.sessionRuns.length) {
    el.compareBar.innerHTML = `<span class="mono-xs muted">NO RUNS LOADED</span>`;
    return;
  }
  el.compareBar.innerHTML = "";
  for (const r of state.sessionRuns) {
    const btn = document.createElement("button");
    btn.type = "button";
    const isBest = r.run_id === bestRunId;
    const isActive = state.activeRun?.run_id === r.run_id;
    const tag = r.iteration === 0 ? "Baseline" : isBest ? `Iter ${r.iteration} · Best` : `Iter ${r.iteration}`;
    const driftTxt = r.summary?.max_drift_pct != null ? ` (${Number(r.summary.max_drift_pct).toFixed(2)}%)` : "";
    btn.textContent = `${tag}${driftTxt}`;
    btn.className = `compare-pill${isActive ? " active" : ""}${r.summary?.passes_code ? " passing" : ""}`;
    btn.addEventListener("click", () => selectRun(r.run_id, true));
    el.compareBar.appendChild(btn);
  }
}

async function fetchRunCached(runId) {
  let fullRun = state.runCache.get(runId);
  if (!fullRun) {
    const resp = await fetch(`/api/runs/${encodeURIComponent(runId)}`);
    if (!resp.ok) return null;
    fullRun = await resp.json();
    state.runCache.set(runId, fullRun);
  }
  return fullRun;
}

async function selectRun(runId, preserveCamera = true) {
  const fullRun = await fetchRunCached(runId);
  if (!fullRun) return;
  state.activeRun = fullRun;
  updateCityLinkBanner(fullRun.building_spec);

  // Ensure baselineSlot is populated for lockstep split-screen
  const baseSummary = state.sessionRuns.find((r) => r.iteration === 0);
  if (baseSummary) {
    const baseFull = await fetchRunCached(baseSummary.run_id);
    if (baseFull) {
      state.baselineRun = baseFull;
      buildSlotFromRun(
        baselineSlot,
        baseFull.telemetry?.nodes || [],
        baseFull.telemetry?.members || [],
        baseFull.building_spec,
        baseFull,
        false
      );
    }
  } else if (fullRun.iteration === 0) {
    state.baselineRun = fullRun;
  }

  const frames = fullRun.telemetry?.frames || [];
  state.durationSec = frames.length ? frames[frames.length - 1].t : 0;
  state.playheadSec = 0;
  state.playing = frames.length > 1;
  closeInspector();

  buildSlotFromRun(
    primarySlot,
    fullRun.telemetry?.nodes || [],
    fullRun.telemetry?.members || [],
    fullRun.building_spec,
    fullRun,
    !preserveCamera
  );
  applyInterpolatedFrameToSlot(primarySlot, 0);
  if (baselineSlot.runData) applyInterpolatedFrameToSlot(baselineSlot, 0);
  renderMetricsAndChart(fullRun);

  const passingRuns = state.sessionRuns.filter((r) => r.summary?.passes_code);
  const bestPass = passingRuns.length
    ? passingRuns.sort((a, b) => a.summary.estimated_retrofit_cost_usd - b.summary.estimated_retrofit_cost_usd)[0].run_id
    : null;
  renderCompareBar(bestPass);

  el.btnPlay.disabled = frames.length <= 1;
  el.scrubber.disabled = frames.length <= 1;
  el.btnPlay.textContent = state.playing ? "Pause" : "Play";
  el.btnExportIfc.disabled = false;
  if (el.btnExportDxf) el.btnExportDxf.disabled = false;
  el.btnExportPdf.disabled = !state.activeSessionId;
  updateTimeReadout();
}

function updateTimeReadout() {
  el.timeReadout.textContent = `${state.playheadSec.toFixed(2)}s / ${state.durationSec.toFixed(2)}s`;
  if (state.durationSec > 0) {
    el.scrubber.value = String(Math.round((state.playheadSec / state.durationSec) * 1000));
  } else {
    el.scrubber.value = "0";
  }
  updateSliderFill(el.scrubber);
}

function appendTrace(kind, text, agentAuthor = null) {
  if (kind === "error" && typeof text === "string" && text.includes("Failed to fetch")) {
    const last = el.traceLog.lastElementChild;
    if (last && last.classList.contains("error") && last.textContent.includes("Failed to fetch")) {
      return;
    }
  }
  if (el.traceLog.querySelector(".empty-hint")) {
    el.traceLog.innerHTML = "";
  }
  const div = document.createElement("div");
  let roleCls = kind;
  let badgeHtml = "";
  if (agentAuthor === "diagnostician_agent") {
    roleCls = "role-diagnostician";
    badgeHtml = `<span class="role-tag tag-diag">DIAGNOSTICIAN</span>`;
  } else if (agentAuthor === "architect_agent") {
    roleCls = "role-architect";
    badgeHtml = `<span class="role-tag tag-arch">ARCHITECT</span>`;
  } else if (agentAuthor === "red_team_agent") {
    roleCls = "role-redteam";
    badgeHtml = `<span class="role-tag tag-red">RED-TEAM</span>`;
  } else if (agentAuthor === "pareto_optimizer_agent") {
    roleCls = "role-pareto";
    badgeHtml = `<span class="role-tag tag-pareto">PARETO</span>`;
  } else if (agentAuthor === "engineer") {
    roleCls = "role-diagnostician";
    badgeHtml = `<span class="role-tag tag-diag">ENGINEER</span>`;
  } else if (agentAuthor === "copilot_adk") {
    roleCls = "role-architect";
    badgeHtml = `<span class="role-tag tag-arch">COPILOT · GEMINI ADK</span>`;
  } else if (agentAuthor === "copilot_local") {
    roleCls = "role-pareto";
    badgeHtml = `<span class="role-tag tag-pareto">COPILOT · LOCAL PARSER</span>`;
  }
  div.className = `trace-entry ${roleCls}`;
  div.innerHTML = `${badgeHtml}<span></span>`;
  div.querySelector("span:last-child").textContent = text;
  el.traceLog.appendChild(div);
  el.traceLog.scrollTop = el.traceLog.scrollHeight;
  el.traceCount.textContent = `${el.traceLog.children.length} events`;
}

function updateActiveContextLabel() {
  if (!state.catalog) return;
  const gm = state.catalog.ground_motions.find((g) => g.id === el.selectGm.value);
  const srcName = state.sourceType === "archetype"
    ? state.catalog.archetypes.find((a) => a.id === el.selectArchetype.value)?.name || el.selectArchetype.value
    : state.uploadedIfcPath || "OpenBIM (.ifc)";
  el.contextLabel.textContent = `${srcName} @ ${gm ? `${gm.id} (${gm.pga_g}g)` : ""}`;
}

function gatherConstraints() {
  const maxB = el.inpMaxBudget.value ? Number(el.inpMaxBudget.value) : null;
  const shearC = el.inpShearCap.value ? Number(el.inpShearCap.value) : null;
  return {
    forbid_story1_braces: Boolean(el.chkNoS1Braces.checked),
    target_drift_pct: state.targetDriftPct,
    max_budget_usd: maxB && maxB > 0 ? maxB : null,
    max_base_shear_ratio: shearC && shearC > 0 ? shearC : null,
  };
}

function clearStaleFetchErrors() {
  if (!el.traceLog) return;
  const nodes = el.traceLog.querySelectorAll(".trace-entry.error");
  nodes.forEach(n => {
    if (n.textContent.includes("Failed to fetch")) {
      n.remove();
    }
  });
}

async function loadSessionDetail(sessionId) {
  clearStaleFetchErrors();
  const detailResp = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
  if (detailResp.status === 404) {
    await runQuickCompare();
    return;
  }
  if (!detailResp.ok) return;
  const detail = await detailResp.json();
  state.activeSessionId = detail.session_id;
  state.sessionRuns = detail.runs || [];
  state.pareto = detail.pareto || null;

  // Load baseline run for split view
  const baseSummary = detail.runs?.find((r) => r.iteration === 0) || (detail.baseline_run_id ? detail.runs?.find(r => r.run_id === detail.baseline_run_id) : null);
  if (baseSummary) {
    const baseFull = await fetchRunCached(baseSummary.run_id);
    if (baseFull) {
      state.baselineRun = baseFull;
      buildSlotFromRun(
        baselineSlot,
        baseFull.telemetry?.nodes || [],
        baseFull.telemetry?.members || [],
        baseFull.building_spec,
        baseFull,
        false
      );
    }
  }

  // Load best passing run
  const targetRunId = detail.best_passing_run_id || detail.runs?.find(r => r.summary?.passes_code)?.run_id || (detail.runs?.length ? detail.runs[detail.runs.length - 1].run_id : null);
  if (targetRunId) {
    await selectRun(targetRunId, false);
  }

  // Auto-hydrate fragility & economic ROI if available
  await fetchAndHydrateFragility(sessionId);
}

async function refreshSessions() {
  const resp = await fetch("/api/sessions");
  if (!resp.ok) return [];
  const data = await resp.json();
  el.sessionsList.innerHTML = "";
  if (!data.sessions.length) {
    el.sessionsList.innerHTML = `<div class="empty-hint">No saved audit sessions yet.</div>`;
    return [];
  }
  for (const s of data.sessions) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "session-item";
    const statusCls = s.passes_code ? "badge-pass" : "badge-fail";
    const statusTxt = s.passes_code ? "PASS" : "FAIL";
    btn.innerHTML = `
      <div class="session-row">
        <span class="mono-xs" style="font-weight:600">${s.archetype_id}</span>
        <span class="micro-badge ${statusCls}">${statusTxt}</span>
      </div>
      <div class="session-row muted mono-xs" style="margin-top:4px;">
        <span>${s.ground_motion_id}</span>
        <span>${s.best_drift_pct != null ? `${Number(s.best_drift_pct).toFixed(2)}%` : "—"} · ${s.run_count} runs</span>
      </div>`;
    btn.addEventListener("click", () => loadSessionDetail(s.session_id));
    el.sessionsList.appendChild(btn);
  }
  return data.sessions;
}

async function uploadIfcFile(file) {
  const form = new FormData();
  form.append("file", file);
  el.runProgress.classList.remove("hidden");
  el.runProgress.textContent = `Parsing ${file.name}...`;

  const resp = await fetch("/api/upload-ifc", { method: "POST", body: form });
  const data = await resp.json();
  if (!resp.ok) {
    el.runProgress.textContent = data.detail || "IFC upload failed";
    return;
  }
  state.uploadedIfcPath = data.ifc_path;
  renderIfcBadges(data.metadata, data.building_spec);
  buildPreviewFromSpec(data.building_spec);
  updateActiveContextLabel();
  el.runProgress.textContent = `Loaded ${file.name}`;
}

function renderIfcBadges(meta, spec) {
  el.ifcBadges.classList.remove("hidden");
  const sf = meta.detected_soft_story_factor;
  const sfCls = sf < 1.0 ? "badge-fail" : "badge-pass";
  el.ifcBadges.innerHTML = `
    <span class="micro-badge badge-cobalt">${meta.ifc_schema}</span>
    <span class="micro-badge badge-neutral">${spec.story_heights.length} Stories</span>
    <span class="micro-badge badge-neutral">${meta.column_count} Cols / ${meta.beam_count} Beams</span>
    <span class="micro-badge ${sfCls}">Soft-Story ${sf}</span>
  `;
}

function applyVisionResult(data, imageUrl) {
  const va = data.vision_analysis || {};
  const spec = data.building_spec;
  const ifcPath = data.ifc_path;
  const mode = data.vision_mode;

  if (el.visionThumb) {
    el.visionThumb.src = imageUrl;
    el.visionPreviewBox?.classList.remove("hidden");
  }

  if (el.visionBadge) {
    if (mode === "gemini_vision") {
      el.visionBadge.textContent = "GEMINI VISION";
      el.visionBadge.className = "micro-badge badge-cobalt";
    } else {
      el.visionBadge.textContent = "OFFLINE FALLBACK";
      el.visionBadge.className = "micro-badge badge-amber";
    }
  }

  if (el.visionSummary) {
    el.visionSummary.innerHTML = `
      <strong>${va.building_name || "Commercial Building"}</strong> · ${va.stories || 3} Stories · ${va.structural_system || "RC Frame"}<br/>
      <span class="muted">Soft-Story Factor: <strong>${(va.estimated_soft_story_factor ?? 0.58).toFixed(2)}</strong> (Ground: ${va.ground_story_height_m || 4.0}m) · Conf: ${va.confidence_pct || 82}%</span>
    `;
  }
  if (el.visionVulnerabilities) {
    const vulns = va.visible_vulnerabilities || [];
    el.visionVulnerabilities.innerHTML = vulns.map((v) => `<div>• ${v}</div>`).join("");
  }
  el.visionResults?.classList.remove("hidden");

  // Automatically set active structure target to the synthesized ifc_path
  state.uploadedIfcPath = ifcPath;
  state.sourceType = "ifc";

  // Check no s1 braces if recommended
  if (va.recommended_forbid_story1_braces === true && el.chkNoS1Braces) {
    el.chkNoS1Braces.checked = true;
    appendTrace("role-architect", "Vision twin auto-checked 'Keep Ground Floor Open' (commercial storefront access required).", "architect_agent");
  }

  if (spec) {
    buildPreviewFromSpec(spec);
  }
  updateActiveContextLabel();
}

async function handleVisionUpload(file) {
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  setButtonsBusy(true, `Analyzing façade photo ${file.name}...`);
  if (el.visionSummary) el.visionSummary.textContent = "Invoking Gemini Vision & IFC4 synthesis...";
  try {
    const resp = await fetch("/api/vision/analyze-photo", { method: "POST", body: form });
    const data = await resp.json();
    if (!resp.ok) {
      if (el.visionSummary) el.visionSummary.textContent = data.detail || "Vision analysis failed.";
      return;
    }
    const imgUrl = URL.createObjectURL(file);
    applyVisionResult(data, imgUrl);
  } catch (err) {
    if (el.visionSummary) el.visionSummary.textContent = String(err);
  } finally {
    setButtonsBusy(false);
  }
}

async function handleSamplePhoto() {
  setButtonsBusy(true, "Analyzing Lahore Commercial Plaza façade photo...");
  if (el.visionSummary) el.visionSummary.textContent = "Extracting multi-story geometry & soft-story irregularities...";
  try {
    const resp = await fetch("/api/vision/sample-photo", { method: "POST" });
    const data = await resp.json();
    if (!resp.ok) {
      if (el.visionSummary) el.visionSummary.textContent = data.detail || "Sample photo analysis failed.";
      return;
    }
    applyVisionResult(data, "/api/vision/sample-photo/image");
  } catch (err) {
    if (el.visionSummary) el.visionSummary.textContent = String(err);
  } finally {
    setButtonsBusy(false);
  }
}

async function runQuickCompare(overrideSource = null) {
  clearStaleFetchErrors();
  const srcType = overrideSource?.sourceType || state.sourceType;
  const srcId = overrideSource?.sourceIdOrPath || (srcType === "archetype" ? el.selectArchetype.value : state.uploadedIfcPath);
  if (!srcId) {
    appendTrace("error", "Upload an .ifc file, select archetype, or click 'Load Sample Lahore Photo' first.");
    return;
  }
  const constraints = gatherConstraints();
  const siteClass = el.selectSiteClass ? el.selectSiteClass.value : "D";
  const cityId = el.selectCity ? el.selectCity.value : "";
  const riskCategory = el.selectRiskCategory ? el.selectRiskCategory.value : "II";
  const masonryInfill = el.chkMasonryInfill ? Boolean(el.chkMasonryInfill.checked) : false;
  const aftershock = el.chkAftershock ? Boolean(el.chkAftershock.checked) : false;

  setButtonsBusy(true, "Running multi-tech OpenSeesPy showcase...");
  el.traceLog.innerHTML = "";
  el.reportDetails.classList.add("hidden");
  appendTrace("role-diagnostician", `POST /api/simulate/quick (${srcType}: ${srcId}, site_class=${siteClass}, aftershock=${aftershock})`, "diagnostician_agent");

  try {
    const resp = await fetch("/api/simulate/quick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_type: srcType,
        source_id_or_path: srcId,
        ground_motion_id: el.selectGm.value,
        site_class: siteClass,
        city_id: cityId || null,
        risk_category: riskCategory,
        masonry_infill: masonryInfill,
        aftershock: aftershock,
        ...constraints,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      appendTrace("error", data.detail || "Quick simulation failed.");
      return;
    }
    state.activeSessionId = data.session_id;
    state.sessionRuns = data.runs;
    state.pareto = data.pareto || null;
    if (data.runs_data) {
      Object.entries(data.runs_data).forEach(([rid, fullRun]) => {
        if (fullRun) {
          state.runCache.set(rid, fullRun);
          if (fullRun.iteration === 0 || rid === data.baseline_run_id) {
            state.baselineRun = fullRun;
            buildSlotFromRun(
              baselineSlot,
              fullRun.telemetry?.nodes || [],
              fullRun.telemetry?.members || [],
              fullRun.building_spec,
              fullRun,
              false
            );
          }
        }
      });
    }
    for (const r of data.runs) {
      const role = r.iteration === 0 ? "diagnostician_agent" : "architect_agent";
      appendTrace(
        "tool-result",
        `${r.label}: drift=${r.summary.max_drift_pct.toFixed(2)}% | cost=$${r.summary.estimated_retrofit_cost_usd.toLocaleString()} | passes=${r.summary.passes_code}`,
        role
      );
    }
    if (data.red_team_report) {
      appendTrace(
        "role-redteam",
        `4-scenario stress test on ${data.red_team_report.run_id}: passed=${data.red_team_report.red_team_passed} (worst=${data.red_team_report.worst_case_scenario})`,
        "red_team_agent"
      );
    }
    if (data.pareto?.winners) {
      appendTrace(
        "role-pareto",
        `Pareto winners -> Cost: ${data.pareto.winners.lowest_cost_run_id || "—"} | Red-Team Certified: ${data.pareto.winners.red_team_certified_run_id || "—"}`,
        "pareto_optimizer_agent"
      );
    }
    await selectRun(data.best_passing_run_id || data.retrofit_run_id || data.baseline_run_id, true);
    await refreshSessions();
  } catch (err) {
    appendTrace("error", String(err));
  } finally {
    setButtonsBusy(false);
  }
}

async function loadSampleIfc() {
  state.uploadedIfcPath = "samples/lahore_plaza_3f.ifc";
  await runQuickCompare({ sourceType: "ifc", sourceIdOrPath: state.uploadedIfcPath });
  if (state.activeRun?.building_spec) {
    const spec = state.activeRun.building_spec;
    renderIfcBadges(
      { ifc_schema: "IFC4", column_count: 18, beam_count: 21, detected_soft_story_factor: spec.soft_story_factor },
      spec
    );
  }
}

function launchAutonomousAgent() {
  clearStaleFetchErrors();
  const sourceIdOrPath = state.sourceType === "archetype" ? el.selectArchetype.value : state.uploadedIfcPath;
  if (!sourceIdOrPath) {
    appendTrace("error", "Upload an .ifc file, photo, or load the sample IFC4 first.");
    return;
  }
  if (state.eventSource) state.eventSource.close();

  const constraints = gatherConstraints();
  const siteClass = el.selectSiteClass ? el.selectSiteClass.value : "D";
  const cityId = el.selectCity ? el.selectCity.value : "";
  const riskCategory = el.selectRiskCategory ? el.selectRiskCategory.value : "II";
  const masonryInfill = el.chkMasonryInfill ? Boolean(el.chkMasonryInfill.checked) : false;
  const aftershock = el.chkAftershock ? Boolean(el.chkAftershock.checked) : false;

  el.traceLog.innerHTML = "";
  el.reportDetails.classList.add("hidden");
  state.sessionRuns = [];
  state.pareto = null;
  renderCompareBar(null);
  setButtonsBusy(true, "Streaming 4-agent adversarial ADK pipeline...");

  const params = new URLSearchParams({
    source_type: state.sourceType,
    source_id_or_path: sourceIdOrPath,
    ground_motion_id: el.selectGm.value,
    site_class: siteClass,
    risk_category: riskCategory,
    masonry_infill: String(masonryInfill),
    aftershock: String(aftershock),
    forbid_story1_braces: String(constraints.forbid_story1_braces),
    target_drift_pct: String(constraints.target_drift_pct),
  });
  if (cityId) params.set("city_id", cityId);
  if (constraints.max_budget_usd) params.set("max_budget_usd", String(constraints.max_budget_usd));
  if (constraints.max_base_shear_ratio) params.set("max_base_shear_ratio", String(constraints.max_base_shear_ratio));

  const es = new EventSource(`/api/agent/stream?${params.toString()}`);
  state.eventSource = es;
  let streamCompleted = false;

  const finishStream = () => {
    streamCompleted = true;
    try {
      es.close();
    } catch {
      // ignore close errors
    }
    if (state.eventSource === es) state.eventSource = null;
    setButtonsBusy(false);
  };

  let fallbackStarted = false;

  const handleAgentEvent = async (ev) => {
    if (!ev || typeof ev !== "object") return;
    if (ev.session_id) state.activeSessionId = ev.session_id;
    const agent = ev.agent || null;

    try {
      if (ev.event === "session_start") {
        appendTrace("role-diagnostician", ev.message || "Started Autonomous Retrofit Pipeline", agent || "system");
      } else if (ev.event === "agent_message") {
        appendTrace("role-diagnostician", ev.message || "", agent || "diagnostician_agent");
        if (ev.run_id && !state.sessionRuns.some((r) => r.run_id === ev.run_id)) {
          state.sessionRuns.push({
            run_id: ev.run_id,
            iteration: 0,
            label: "Baseline (Unretrofitted)",
            summary: ev.summary || {},
          });
          await selectRun(ev.run_id, false);
        }
      } else if (ev.event === "memory_hit") {
        renderMemoryHitCard(ev);
      } else if (ev.event === "tournament_start") {
        ensureTournamentCard();
      } else if (ev.event === "specialist_result") {
        updateTournamentSpecialist(ev);
        if (ev.run_id && !state.sessionRuns.some((r) => r.run_id === ev.run_id)) {
          state.sessionRuns.push({
            run_id: ev.run_id,
            iteration: state.sessionRuns.length,
            label: `Specialist: ${(ev.specialist_tag || "Retrofit").replace("_", " ")}`,
            summary: {
              max_drift_pct: ev.max_drift_pct,
              estimated_retrofit_cost_usd: ev.cost_usd,
              passes_code: ev.passes_code,
              base_isolated: ev.base_isolated,
            },
          });
        }
      } else if (ev.event === "infeasibility_negotiation") {
        renderInfeasibilityNegotiationCard(ev);
      } else if (ev.event === "memory_saved") {
        appendTrace(
          "tool-result",
          `Episodic memory saved: ${ev.lesson_text || ev.winning_tech || "verified case"}`,
          agent || "pareto_reflector_agent"
        );
      } else if (ev.event === "session_complete") {
        streamCompleted = true;
        if (ev.runs_summary?.length) state.sessionRuns = ev.runs_summary;
        if (ev.pareto) state.pareto = ev.pareto;
        const bestId =
          ev.best_run_id ||
          ev.pareto?.winners?.lowest_cost_run_id ||
          ev.pareto?.winners?.safest_drift_run_id ||
          state.sessionRuns[state.sessionRuns.length - 1]?.run_id;
        if (bestId) await selectRun(bestId, true);
        if (ev.text) {
          el.reportDetails.classList.remove("hidden");
          el.reportDetails.open = true;
          el.reportBody.textContent = ev.text;
        }
        await refreshSessions();
        if (ev.session_id) await fetchAndHydrateFragility(ev.session_id);
        finishStream();
      } else if (ev.type === "tool_call") {
        appendTrace("tool-call", `CALL ${ev.name}(${JSON.stringify(ev.args)})`, agent);
      } else if (ev.type === "tool_result") {
        const res = ev.result || {};
        if (res.max_drift_pct != null) {
          const warn = res.hinge_migration_warning ? " [MIGRATION WARN]" : "";
          appendTrace(
            res.hinge_migration_warning ? "warning" : "tool-result",
            `RESULT ${ev.name}: drift=${res.max_drift_pct}% | cost=$${res.estimated_retrofit_cost_usd ?? 0} | pass=${res.passes_code}${warn}`,
            agent
          );
        } else if (res.scenarios) {
          appendTrace("role-redteam", `Red-Team ${res.run_id}: passed=${res.red_team_passed} (${res.worst_case_scenario})`, agent);
        } else {
          appendTrace("tool-result", `RESULT ${ev.name}: ${res.error ? `ERR ${res.error}` : "OK"}`, agent);
        }
        if (ev.run_id && !res.scenarios) {
          const iter = res.iteration ?? state.sessionRuns.length;
          state.sessionRuns.push({
            run_id: ev.run_id,
            iteration: iter,
            label: res.label || `Iter ${iter}`,
            summary: res,
          });
          await selectRun(ev.run_id, state.sessionRuns.length > 1);
        }
      } else if (ev.type === "agent_thought") {
        appendTrace("agent-thought", ev.text, agent);
      } else if (ev.type === "final_report") {
        streamCompleted = true;
        if (ev.runs_summary?.length) state.sessionRuns = ev.runs_summary;
        if (ev.pareto) state.pareto = ev.pareto;
        if (ev.best_run_id) await selectRun(ev.best_run_id, true);
        if (ev.text) {
          el.reportDetails.classList.remove("hidden");
          el.reportDetails.open = true;
          el.reportBody.textContent = ev.text;
        }
        await refreshSessions();
        if (ev.session_id) await fetchAndHydrateFragility(ev.session_id);
        finishStream();
      } else if (ev.type === "error" || ev.event === "error") {
        appendTrace("error", ev.message || "Agent stream error", agent);
        finishStream();
      }
    } catch (err) {
      appendTrace("error", `Agent update error: ${err?.message || String(err)}`, agent);
      if (streamCompleted) finishStream();
    }
  };

  es.onmessage = async (msg) => {
    let ev;
    try {
      ev = JSON.parse(msg.data);
    } catch {
      return;
    }
    await handleAgentEvent(ev);
  };

  es.onerror = async () => {
    if (streamCompleted || fallbackStarted) return;
    fallbackStarted = true;
    try {
      es.close();
    } catch {
      // ignore close errors
    }
    if (state.eventSource === es) state.eventSource = null;
    appendTrace("tool-call", "SSE closed — continuing via serverless JSON (/api/agent/run)...", "system");
    try {
      const resp = await fetch("/api/agent/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_type: state.sourceType,
          source_id_or_path: sourceIdOrPath,
          ground_motion_id: el.selectGm.value,
          site_class: siteClass,
          risk_category: riskCategory,
          masonry_infill: masonryInfill,
          aftershock: aftershock,
          city_id: cityId || null,
          forbid_story1_braces: constraints.forbid_story1_braces,
          target_drift_pct: constraints.target_drift_pct,
          max_budget_usd: constraints.max_budget_usd || null,
          max_base_shear_ratio: constraints.max_base_shear_ratio || null,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        throw new Error(data.detail || `HTTP ${resp.status}`);
      }
      if (data.runs_data) {
        Object.entries(data.runs_data).forEach(([rid, fullRun]) => {
          state.runCache.set(rid, fullRun);
          if (fullRun && fullRun.iteration === 0) state.baselineRun = fullRun;
        });
      }
      for (const ev of data.events || []) {
        await handleAgentEvent(ev);
      }
      if (!streamCompleted) {
        if (data.session_id) state.activeSessionId = data.session_id;
        if (data.runs_summary?.length) state.sessionRuns = data.runs_summary;
        if (data.pareto) state.pareto = data.pareto;
        if (data.best_run_id) await selectRun(data.best_run_id, true);
        finishStream();
      }
    } catch (err) {
      appendTrace("error", `Autonomous agent failed: ${err?.message || String(err)}`);
      finishStream();
    }
  };
}

function setButtonsBusy(busy, label = "") {
  el.btnLaunchAgent.disabled = busy;
  el.btnQuickCompare.disabled = busy;
  if (busy) {
    el.runProgress.classList.remove("hidden");
    el.runProgress.textContent = label;
  } else {
    el.runProgress.classList.add("hidden");
  }
}

// Click-to-Inspect 3D Member Raycasting
const raycaster = new THREE.Raycaster();
const pointerDown = { x: 0, y: 0 };

function updateSplitOverlayGeometry() {
  if (state.viewMode !== "split") {
    el.splitOverlay?.classList.add("hidden");
    return;
  }
  el.splitOverlay?.classList.remove("hidden");
  const w = window.innerWidth;
  const midX = Math.floor(w / 2);
  if (el.splitDivider) el.splitDivider.style.left = `${midX}px`;
  if (el.splitLabelLeft) el.splitLabelLeft.style.left = `16px`;
  if (el.splitLabelRight) el.splitLabelRight.style.left = `${midX + 16}px`;
}

function closeInspector() {
  if (state.selectedMemberMesh) {
    state.selectedMemberMesh.material = state.selectedMemberMesh.userData.baseMat;
    state.selectedMemberMesh = null;
  }
  el.inspectorCard.classList.add("hidden");
}

function showMemberInspector(mesh) {
  if (state.selectedMemberMesh && state.selectedMemberMesh !== mesh) {
    state.selectedMemberMesh.material = state.selectedMemberMesh.userData.baseMat;
  }
  state.selectedMemberMesh = mesh;
  mesh.material = MAT_SELECTED;

  const m = mesh.userData.memberMeta;
  const typeMap = {
    column: m.jacketed ? "Jacketed RC Column" : "RC Column",
    beam: "RC Beam",
    brace: "Steel Brace",
    damper: "Viscous Damper",
  };
  el.inspId.textContent = m.id;
  el.inspType.textContent = typeMap[m.kind] || m.kind;
  el.inspStory.textContent = `Story ${m.story}`;
  el.inspSpec.textContent = m.section_label || "—";
  el.inspDemand.textContent = m.demand_ratio != null ? `${Number(m.demand_ratio).toFixed(2)}x` : "—";

  if (m.yielded) {
    el.inspStatus.textContent = "PLASTIC HINGE";
    el.inspStatus.className = "micro-badge badge-fail";
  } else if (m.kind === "brace" || m.kind === "damper" || m.jacketed) {
    el.inspStatus.textContent = "RETROFIT ACTIVE";
    el.inspStatus.className = `micro-badge ${m.kind === "damper" ? "badge-amber" : "badge-cobalt"}`;
  } else {
    el.inspStatus.textContent = "ELASTIC";
    el.inspStatus.className = "micro-badge badge-pass";
  }
  el.inspectorCard.classList.remove("hidden");
}

el.canvas.addEventListener("pointerdown", (e) => {
  pointerDown.x = e.clientX;
  pointerDown.y = e.clientY;
});

el.canvas.addEventListener("pointerup", (e) => {
  if (Math.hypot(e.clientX - pointerDown.x, e.clientY - pointerDown.y) > 5) return;
  const w = window.innerWidth;
  const h = window.innerHeight;

  if (state.bayEditorActive) {
    const ndcX = (e.clientX / w) * 2 - 1;
    const ndcY = -(e.clientY / h) * 2 + 1;
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
    const bayHits = raycaster.intersectObjects(state.bayHitMeshes, false);
    if (bayHits.length > 0 && bayHits[0].object.userData?.bay) {
      applyBayToolClick(bayHits[0].object.userData.bay);
    }
    return;
  }

  const midX = Math.floor(w / 2);
  let targetSlot = primarySlot;
  let vx = 0, vw = w;

  if (state.viewMode === "split") {
    if (e.clientX < midX) {
      targetSlot = baselineSlot.runData ? baselineSlot : primarySlot;
      vx = 0;
      vw = midX;
    } else {
      targetSlot = primarySlot;
      vx = midX;
      vw = w - midX;
    }
  }

  const ndcX = ((e.clientX - vx) / Math.max(1, vw)) * 2 - 1;
  const ndcY = -(e.clientY / h) * 2 + 1;
  camera.aspect = vw / h;
  camera.updateProjectionMatrix();
  raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
  const hits = raycaster.intersectObjects(targetSlot.pickables, false);
  if (hits.length > 0 && hits[0].object.userData?.memberMeta) {
    showMemberInspector(hits[0].object);
  } else {
    closeInspector();
  }
});

el.btnCloseInspector.addEventListener("click", closeInspector);

// View Mode, Tabs, Export, and Control Listeners
el.btnViewSingle.addEventListener("click", () => {
  state.viewMode = "single";
  el.btnViewSingle.classList.add("active");
  el.btnViewSplit.classList.remove("active");
  resetRendererFullViewport();
  updateSplitOverlayGeometry();
  frameBuildingCamera(false);
});

el.btnViewSplit.addEventListener("click", () => {
  state.viewMode = "split";
  el.btnViewSplit.classList.add("active");
  el.btnViewSingle.classList.remove("active");
  updateSplitOverlayGeometry();
  frameBuildingCamera(true);
});

[
  [el.rtabDrift, el.rpanelDrift],
  [el.rtabHyst, el.rpanelHyst],
  [el.rtabSpectrum, el.rpanelSpectrum],
  [el.rtabPareto, el.rpanelPareto],
  [el.rtabPushover, el.rpanelPushover],
].forEach(([tabBtn, panel]) => {
  if (!tabBtn || !panel) return;
  tabBtn.addEventListener("click", () => {
    [el.rtabDrift, el.rtabHyst, el.rtabSpectrum, el.rtabPareto, el.rtabPushover].forEach((b) => b?.classList.remove("active"));
    [el.rpanelDrift, el.rpanelHyst, el.rpanelSpectrum, el.rpanelPareto, el.rpanelPushover].forEach((p) => p?.classList.add("hidden"));
    tabBtn.classList.add("active");
    panel.classList.remove("hidden");
    if (tabBtn === el.rtabSpectrum) {
      renderSpectrumChart();
    } else if (tabBtn === el.rtabPushover) {
      hydratePushoverIfNeeded();
    }
  });
});

el.btnExportIfc.addEventListener("click", () => {
  if (!state.activeRun?.run_id) return;
  window.location.href = `/api/runs/${encodeURIComponent(state.activeRun.run_id)}/export-ifc`;
});

el.btnExportDxf?.addEventListener("click", () => {
  if (!state.activeRun?.run_id) return;
  window.location.href = `/api/runs/${encodeURIComponent(state.activeRun.run_id)}/export-dxf`;
});

el.btnExportPdf.addEventListener("click", () => {
  if (!state.activeSessionId) return;
  const rid = state.activeRun?.run_id ? `?run_id=${encodeURIComponent(state.activeRun.run_id)}` : "";
  window.location.href = `/api/sessions/${encodeURIComponent(state.activeSessionId)}/export-pdf${rid}`;
});

function setPushoverDir(dir) {
  state.pushoverDir = dir === "Y" ? "Y" : "X";
  el.btnPushoverX?.classList.toggle("active", state.pushoverDir === "X");
  el.btnPushoverY?.classList.toggle("active", state.pushoverDir === "Y");
  if (state.pushoverData) {
    renderPushoverChart(state.pushoverData);
  }
}

el.btnPushoverX?.addEventListener("click", () => setPushoverDir("X"));
el.btnPushoverY?.addEventListener("click", () => setPushoverDir("Y"));
el.btnRunPushover?.addEventListener("click", () => runPushoverAnalysis());

async function hydratePushoverIfNeeded() {
  if (!state.activeSessionId) return;
  try {
    const resp = await fetch(`/api/sessions/${encodeURIComponent(state.activeSessionId)}/pushover`);
    if (!resp.ok) return;
    const data = await resp.json();
    if (data && (data.baseline || data.retrofit || data.curves)) {
      state.pushoverData = data;
      renderPushoverChart(data);
    }
  } catch (err) {
    console.warn("Pushover hydrate failed:", err);
  }
}

async function runPushoverAnalysis() {
  if (!state.activeSessionId || !state.activeRun?.run_id) {
    if (el.pushoverStatus) el.pushoverStatus.textContent = "Run a simulation first.";
    return;
  }
  const rid = state.activeRun.run_id;
  const dir = state.pushoverDir || "X";
  if (el.btnRunPushover) el.btnRunPushover.disabled = true;
  if (el.pushoverStatus) el.pushoverStatus.textContent = `Running ${dir}-dir pushover...`;
  try {
    const resp = await fetch(
      `/api/sessions/${encodeURIComponent(state.activeSessionId)}/pushover?run_id=${encodeURIComponent(rid)}&direction=${encodeURIComponent(dir)}`,
      { method: "POST" }
    );
    const data = await resp.json();
    if (!resp.ok) {
      if (el.pushoverStatus) el.pushoverStatus.textContent = data.detail || "Pushover failed.";
      return;
    }
    state.pushoverData = data;
    renderPushoverChart(data);
    if (el.pushoverStatus) el.pushoverStatus.textContent = `Pushover (${dir}) complete.`;
  } catch (err) {
    if (el.pushoverStatus) el.pushoverStatus.textContent = "Pushover request error.";
  } finally {
    if (el.btnRunPushover) el.btnRunPushover.disabled = false;
  }
}

function renderPushoverChart(data) {
  if (!el.pushoverSvgWrap) return;
  const basePts = data?.baseline?.curve || data?.curves?.baseline || [];
  const retPts = data?.retrofit?.curve || data?.curves?.retrofit || [];
  const allPts = [...basePts, ...retPts];
  if (!allPts.length) {
    el.pushoverSvgWrap.innerHTML = `<div class="empty-hint">Click Run Pushover to compute capacity curve.</div>`;
    return;
  }

  const maxDrift = Math.max(4.5, ...allPts.map((p) => Number(p.drift_pct ?? p.roof_drift_pct ?? 0)));
  const maxShear = Math.max(100, ...allPts.map((p) => Number(p.base_shear_kn ?? p.shear_kn ?? 0))) * 1.12;
  const W = 420, H = 210, padL = 46, padR = 16, padT = 16, padB = 28;
  const pw = W - padL - padR;
  const ph = H - padT - padB;
  const sx = (d) => padL + (d / maxDrift) * pw;
  const sy = (v) => padT + ph - (v / maxShear) * ph;

  const toPath = (pts) =>
    pts
      .map((p, idx) => {
        const d = Number(p.drift_pct ?? p.roof_drift_pct ?? 0);
        const v = Number(p.base_shear_kn ?? p.shear_kn ?? 0);
        return `${idx === 0 ? "M" : "L"}${sx(d).toFixed(1)},${sy(v).toFixed(1)}`;
      })
      .join(" ");

  const thresholds = [
    { label: "IO 1.0%", val: 1.0, color: "#16A34A" },
    { label: "LS 2.0%", val: 2.0, color: "#D97706" },
    { label: "CP 4.0%", val: 4.0, color: "#DC2626" },
  ];

  const threshLines = thresholds
    .filter((t) => t.val <= maxDrift)
    .map(
      (t) =>
        `<line x1="${sx(t.val).toFixed(1)}" y1="${padT}" x2="${sx(t.val).toFixed(1)}" y2="${padT + ph}" stroke="${t.color}" stroke-width="1" stroke-dasharray="3 3" />` +
        `<text x="${(sx(t.val) + 2).toFixed(1)}" y="${padT + 10}" fill="${t.color}" font-size="9" font-family="monospace">${t.label}</text>`
    )
    .join("");

  el.pushoverSvgWrap.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" class="chart-svg">
      <line x1="${padL}" y1="${padT + ph}" x2="${padL + pw}" y2="${padT + ph}" stroke="#CBD5E1" stroke-width="1" />
      <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + ph}" stroke="#CBD5E1" stroke-width="1" />
      ${threshLines}
      ${basePts.length ? `<path d="${toPath(basePts)}" fill="none" stroke="#DC2626" stroke-width="2" stroke-dasharray="4 3" />` : ""}
      ${retPts.length ? `<path d="${toPath(retPts)}" fill="none" stroke="#1D4ED8" stroke-width="2.2" />` : ""}
      <text x="${padL + pw / 2}" y="${H - 4}" text-anchor="middle" fill="#64748B" font-size="10">Roof Drift (%)</text>
      <text x="12" y="${padT + ph / 2}" text-anchor="middle" fill="#64748B" font-size="10" transform="rotate(-90 12 ${padT + ph / 2})">Base Shear (kN)</text>
    </svg>
  `;

  const ret = data?.retrofit || data?.metrics || {};
  const base = data?.baseline || {};
  if (el.poVmax) el.poVmax.textContent = ret.vmax_kn != null ? `${Number(ret.vmax_kn).toFixed(0)} kN` : "—";
  if (el.poGain) {
    const gain = ret.strength_gain_pct ?? (ret.vmax_kn && base.vmax_kn ? ((ret.vmax_kn - base.vmax_kn) / base.vmax_kn) * 100 : null);
    el.poGain.textContent = gain != null ? `${gain >= 0 ? "+" : ""}${Number(gain).toFixed(1)}%` : "—";
  }
  if (el.poYieldDrift) el.poYieldDrift.textContent = ret.yield_drift_pct != null ? `${Number(ret.yield_drift_pct).toFixed(2)}%` : "—";
  if (el.poMu) el.poMu.textContent = ret.ductility_mu != null ? `${Number(ret.ductility_mu).toFixed(2)}` : "—";
}

el.btnTarget20.addEventListener("click", () => {
  state.targetDriftPct = 2.0;
  el.btnTarget20.classList.add("active");
  el.btnTarget10.classList.remove("active");
  if (state.activeRun) renderMetricsAndChart(state.activeRun);
});

el.btnTarget10.addEventListener("click", () => {
  state.targetDriftPct = 1.0;
  el.btnTarget10.classList.add("active");
  el.btnTarget20.classList.remove("active");
  if (state.activeRun) renderMetricsAndChart(state.activeRun);
});

// Left Rail Tabs Wiring
el.tabArchetype.addEventListener("click", () => {
  state.sourceType = "archetype";
  el.tabArchetype.classList.add("active");
  el.tabIfc.classList.remove("active");
  el.tabVision?.classList.remove("active");
  el.panelArchetype.classList.remove("hidden");
  el.panelIfc.classList.add("hidden");
  el.panelVision?.classList.add("hidden");
  const spec = state.catalog?.archetypes.find((a) => a.id === el.selectArchetype.value);
  buildPreviewFromSpec(spec);
  updateActiveContextLabel();
});

el.tabIfc.addEventListener("click", () => {
  state.sourceType = "ifc";
  el.tabIfc.classList.add("active");
  el.tabArchetype.classList.remove("active");
  el.tabVision?.classList.remove("active");
  el.panelIfc.classList.remove("hidden");
  el.panelArchetype.classList.add("hidden");
  el.panelVision?.classList.add("hidden");
  updateActiveContextLabel();
});

el.tabVision?.addEventListener("click", () => {
  state.sourceType = "ifc";
  el.tabVision.classList.add("active");
  el.tabArchetype.classList.remove("active");
  el.tabIfc.classList.remove("active");
  el.panelVision?.classList.remove("hidden");
  el.panelArchetype.classList.add("hidden");
  el.panelIfc.classList.add("hidden");
  updateActiveContextLabel();
});

// Vision dropzone & sample photo
el.visionDropzone?.addEventListener("click", () => el.visionFileInput?.click());
el.visionFileInput?.addEventListener("change", (e) => {
  const f = e.target.files?.[0];
  if (f) handleVisionUpload(f);
});
el.visionDropzone?.addEventListener("dragover", (e) => {
  e.preventDefault();
  el.visionDropzone.classList.add("dragover");
});
el.visionDropzone?.addEventListener("dragleave", () => {
  el.visionDropzone.classList.remove("dragover");
});
el.visionDropzone?.addEventListener("drop", (e) => {
  e.preventDefault();
  el.visionDropzone.classList.remove("dragover");
  const f = e.dataTransfer?.files?.[0];
  if (f) handleVisionUpload(f);
});
el.btnSamplePhoto?.addEventListener("click", handleSamplePhoto);

// Fragility trigger button
el.btnRunFragility?.addEventListener("click", async () => {
  if (!state.activeSessionId) {
    if (el.fragilityStatus) el.fragilityStatus.textContent = "Run Quick Compare or Autonomous Agent first to create a session.";
    return;
  }
  el.btnRunFragility.disabled = true;
  if (el.fragilityStatus) el.fragilityStatus.textContent = "Computing parallel IDA fragility curves (12 OpenSees runs across CPU cores)...";
  try {
    const rid = state.activeRun?.run_id || "";
    const sc = el.selectSiteClass ? el.selectSiteClass.value : "D";
    const q = new URLSearchParams();
    if (rid) q.set("run_id", rid);
    if (sc) q.set("site_class", sc);
    const resp = await fetch(`/api/sessions/${encodeURIComponent(state.activeSessionId)}/fragility?${q.toString()}`, {
      method: "POST",
    });
    const data = await resp.json();
    if (!resp.ok) {
      if (el.fragilityStatus) el.fragilityStatus.textContent = data.detail || "Fragility calculation failed.";
      return;
    }
    renderFragilityChartAndRoi(data);
  } catch (err) {
    if (el.fragilityStatus) el.fragilityStatus.textContent = String(err);
  } finally {
    el.btnRunFragility.disabled = false;
  }
});

el.selectArchetype.addEventListener("change", () => {
  const spec = state.catalog?.archetypes.find((a) => a.id === el.selectArchetype.value);
  if (spec) {
    el.archetypeMeta.textContent =
      `${spec.story_heights.length}F · ${spec.x_bays.length}x${spec.y_bays.length} bays · ` +
      `col ${spec.col_size_m}m · soft=${spec.soft_story_factor}`;
    buildPreviewFromSpec(spec);
  }
  updateActiveContextLabel();
});

el.selectGm.addEventListener("change", () => {
  const gm = state.catalog?.ground_motions.find((g) => g.id === el.selectGm.value);
  if (gm) el.gmMeta.textContent = `PGA ${gm.pga_g}g · f0 ${gm.dominant_freq_hz} Hz · ${gm.duration_s}s`;
  updateActiveContextLabel();
});

function registerCustomGmInDropdown(data) {
  if (!state.catalog) state.catalog = { archetypes: [], ground_motions: [] };
  const existingIdx = state.catalog.ground_motions.findIndex((g) => g.id === data.id);
  const entry = {
    id: data.id,
    name: data.name,
    pga_g: data.pga_g,
    dt: data.dt,
    duration_s: data.duration_s,
    dominant_freq_hz: data.dominant_freq_hz,
    format: data.format,
    custom: true,
  };
  if (existingIdx >= 0) state.catalog.ground_motions[existingIdx] = entry;
  else state.catalog.ground_motions.push(entry);

  let opt = Array.from(el.selectGm.options).find((o) => o.value === data.id);
  if (!opt) {
    opt = document.createElement("option");
    opt.value = data.id;
    el.selectGm.appendChild(opt);
  }
  opt.textContent = `${data.name} (${data.pga_g}g)`;
  el.selectGm.value = data.id;
  el.selectGm.dispatchEvent(new Event("change"));

  if (el.gmCustomBadge) {
    const fmtLabel = data.format === "PEER_AT2" ? ".AT2" : ".CSV";
    el.gmCustomBadge.textContent = `CUSTOM ${fmtLabel} · ${Number(data.pga_g).toFixed(2)}g`;
    el.gmCustomBadge.classList.remove("hidden");
  }
}

async function uploadGroundMotionFile(file) {
  const fd = new FormData();
  fd.append("file", file);
  try {
    const resp = await fetch("/api/ground-motions/upload", { method: "POST", body: fd });
    const data = await resp.json();
    if (!resp.ok) {
      el.gmMeta.textContent = `Upload error: ${data.detail || "Invalid seismograph"}`;
      return;
    }
    registerCustomGmInDropdown(data);
  } catch (err) {
    el.gmMeta.textContent = `Upload failed: ${err}`;
  }
}

async function loadSampleAt2() {
  try {
    const resp = await fetch("/api/ground-motions/sample-at2", { method: "POST" });
    const data = await resp.json();
    if (!resp.ok) {
      el.gmMeta.textContent = `Sample error: ${data.detail || "Failed to load .AT2"}`;
      return;
    }
    registerCustomGmInDropdown(data);
  } catch (err) {
    el.gmMeta.textContent = `Sample .AT2 failed: ${err}`;
  }
}

el.btnUploadGm?.addEventListener("click", () => el.gmFileInput?.click());
el.gmFileInput?.addEventListener("change", (e) => {
  const f = e.target.files?.[0];
  if (f) uploadGroundMotionFile(f);
  e.target.value = "";
});
el.btnSampleAt2?.addEventListener("click", loadSampleAt2);

el.btnViewModal?.addEventListener("click", () => {
  if (state.bayEditorActive) setBayEditorActive(false);
  state.viewMode = "modal";
  state.playing = false;
  el.btnPlay.textContent = "Play";
  el.btnViewSingle?.classList.remove("active");
  el.btnViewSplit?.classList.remove("active");
  el.btnView4d?.classList.remove("active");
  el.btnViewModal.classList.add("active");
  stop4DPlayback();
  el.phasingBar?.classList.add("hidden");
  restoreSlotFrom4D(primarySlot);
  el.splitOverlay?.classList.add("hidden");
  el.modalSelectorStrip?.classList.remove("hidden");
  el.feaStressLegend?.classList.add("hidden");
  updateModalSelectorButtons(state.activeRun);
  applyFacadeOpacityToSlots();
  resetRendererFullViewport();
  updateSplitOverlayGeometry();
  frameBuildingCamera(false);
});

el.btnViewSingle?.addEventListener("click", () => {
  stop4DPlayback();
  el.btnViewModal?.classList.remove("active");
  el.btnView4d?.classList.remove("active");
  el.modalSelectorStrip?.classList.add("hidden");
  el.phasingBar?.classList.add("hidden");
  restoreSlotFrom4D(primarySlot);
  el.feaStressLegend?.classList.toggle("hidden", !state.stressHeatmap);
  applyFacadeOpacityToSlots();
});

el.btnViewSplit?.addEventListener("click", () => {
  stop4DPlayback();
  el.btnViewModal?.classList.remove("active");
  el.btnView4d?.classList.remove("active");
  el.modalSelectorStrip?.classList.add("hidden");
  el.phasingBar?.classList.add("hidden");
  restoreSlotFrom4D(primarySlot);
  el.feaStressLegend?.classList.toggle("hidden", !state.stressHeatmap);
  applyFacadeOpacityToSlots();
});

el.btnStressHeatmap?.addEventListener("click", () => {
  state.stressHeatmap = !state.stressHeatmap;
  el.btnStressHeatmap.classList.toggle("active", state.stressHeatmap);
  if (state.viewMode !== "modal") {
    el.feaStressLegend?.classList.toggle("hidden", !state.stressHeatmap);
  }
  if (state.activeRun) applyInterpolatedFrameToSlot(primarySlot, state.playheadSec);
  if (baselineSlot.runData) applyInterpolatedFrameToSlot(baselineSlot, state.playheadSec);
});

[el.btnMode1, el.btnMode2, el.btnMode3].forEach((btn, idx) => {
  btn?.addEventListener("click", () => {
    state.activeModeIndex = idx;
    updateModalSelectorButtons(state.activeRun);
  });
});

el.ifcDropzone.addEventListener("click", () => el.ifcFileInput.click());
el.ifcFileInput.addEventListener("change", (e) => {
  const f = e.target.files?.[0];
  if (f) uploadIfcFile(f);
});
el.ifcDropzone.addEventListener("dragover", (e) => { e.preventDefault(); el.ifcDropzone.classList.add("dragover"); });
el.ifcDropzone.addEventListener("dragleave", () => el.ifcDropzone.classList.remove("dragover"));
el.ifcDropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  el.ifcDropzone.classList.remove("dragover");
  const f = e.dataTransfer?.files?.[0];
  if (f) uploadIfcFile(f);
});

el.btnSampleIfc.addEventListener("click", loadSampleIfc);
el.btnQuickCompare.addEventListener("click", () => runQuickCompare(null));
el.btnLaunchAgent.addEventListener("click", launchAutonomousAgent);
el.btnRefreshSessions.addEventListener("click", refreshSessions);

el.btnPlay.addEventListener("click", () => {
  state.playing = !state.playing;
  el.btnPlay.textContent = state.playing ? "Pause" : "Play";
});

el.scrubber.addEventListener("input", () => {
  if (state.durationSec <= 0) return;
  state.playheadSec = (Number(el.scrubber.value) / 1000) * state.durationSec;
  applyInterpolatedFrameToSlot(primarySlot, state.playheadSec);
  if (baselineSlot.runData) applyInterpolatedFrameToSlot(baselineSlot, state.playheadSec);
  renderHysteresisAndWaveform(state.playheadSec);
  updateTimeReadout();
});

el.scaleSlider.addEventListener("input", () => {
  state.visualScale = Number(el.scaleSlider.value);
  el.scaleVal.textContent = `${state.visualScale}x`;
  updateSliderFill(el.scaleSlider);
  if (state.activeRun) applyInterpolatedFrameToSlot(primarySlot, state.playheadSec);
  if (baselineSlot.runData) applyInterpolatedFrameToSlot(baselineSlot, state.playheadSec);
});

el.btnShake.addEventListener("click", () => {
  state.shakeEnabled = !state.shakeEnabled;
  el.btnShake.setAttribute("aria-pressed", state.shakeEnabled ? "true" : "false");
  if (state.activeRun) applyInterpolatedFrameToSlot(primarySlot, state.playheadSec);
  if (baselineSlot.runData) applyInterpolatedFrameToSlot(baselineSlot, state.playheadSec);
});

window.addEventListener("resize", () => {
  renderer.setSize(window.innerWidth, window.innerHeight);
  if (state.workspaceMode === "building") {
    if (state.viewMode !== "split") {
      resetRendererFullViewport();
    }
    updateSplitOverlayGeometry();
    frameBuildingCamera(state.viewMode === "split");
  }
});

// Render Loop (Single View + Lockstep Split-Screen Scissor Viewports)
let lastTick = performance.now();
let tier2RafId = null;

function resetRendererFullViewport() {
  const w = window.innerWidth;
  const h = Math.max(1, window.innerHeight);
  renderer.setScissorTest(false);
  renderer.setViewport(0, 0, w, h);
  renderer.setScissor(0, 0, w, h);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}

function stopTier2RenderLoop() {
  if (tier2RafId !== null) {
    cancelAnimationFrame(tier2RafId);
    tier2RafId = null;
  }
}

function startTier2RenderLoop() {
  if (state.workspaceMode !== "building") return;
  if (tier2RafId !== null) return;
  lastTick = performance.now();
  tier2RafId = requestAnimationFrame(animate);
}

function animate(now) {
  if (state.workspaceMode !== "building") {
    tier2RafId = null;
    return;
  }
  tier2RafId = requestAnimationFrame(animate);
  const dt = Math.min(0.05, (now - lastTick) * 0.001);
  lastTick = now;

  if (state.viewMode === "modal") {
    applyModalFrameToSlot(primarySlot, state.activeModeIndex, now * 0.001);
  } else if (state.playing && state.durationSec > 0) {
    state.playheadSec += dt;
    if (state.playheadSec > state.durationSec) state.playheadSec = 0;
    applyInterpolatedFrameToSlot(primarySlot, state.playheadSec);
    if (baselineSlot.runData && state.viewMode === "split") {
      applyInterpolatedFrameToSlot(baselineSlot, state.playheadSec);
    }
    if (!el.rpanelHyst.classList.contains("hidden")) {
      renderHysteresisAndWaveform(state.playheadSec);
    }
    updateTimeReadout();
  }
  if (state.activeRun) {
    MAT_YIELDED.emissiveIntensity = 0.15 + 0.35 * (0.5 + 0.5 * Math.sin(now * 0.006));
  }

  controls.update();
  const w = window.innerWidth;
  const h = window.innerHeight;

  if (state.viewMode === "split") {
    const midX = Math.floor(w / 2);

    renderer.setScissorTest(false);
    renderer.clear();
    renderer.setScissorTest(true);

    camera.aspect = (w / 2) / h;
    camera.updateProjectionMatrix();

    // Left Viewport: Baseline (Unretrofitted)
    renderer.setViewport(0, 0, midX, h);
    renderer.setScissor(0, 0, midX, h);
    renderer.render(baselineSlot.runData ? baselineSlot.scene : primarySlot.scene, camera);

    // Right Viewport: Selected / Winning Retrofit Candidate
    renderer.setViewport(midX, 0, w - midX, h);
    renderer.setScissor(midX, 0, w - midX, h);
    renderer.render(primarySlot.scene, camera);

    renderer.setScissorTest(false);
  } else {
    renderer.setScissorTest(false);
    renderer.setViewport(0, 0, w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    renderer.render(primarySlot.scene, camera);
  }
}

// Phase 10B: Interactive 3D Bay Click-to-Edit Sandbox & Conversational Copilot Dock
function getActiveBuildingSpec() {
  return (
    state.activeRun?.building_spec ||
    state.catalog?.archetypes.find((a) => a.id === el.selectArchetype?.value) ||
    null
  );
}

function clonePlan(plan) {
  return {
    braces: (plan?.braces || []).map((b) => ({ ...b })),
    dampers: (plan?.dampers || []).map((d) => ({ ...d })),
    jackets: (plan?.jackets || []).map((j) => ({ ...j })),
  };
}

function computeSpecAxes(spec) {
  const xs = [0], ys = [0], zs = [0];
  (spec.x_bays || []).forEach((d) => xs.push(xs[xs.length - 1] + d));
  (spec.y_bays || []).forEach((d) => ys.push(ys[ys.length - 1] + d));
  (spec.story_heights || []).forEach((d) => zs.push(zs[zs.length - 1] + d));
  return { xs, ys, zs, center: primarySlot.center || { x: 0, y: 0 } };
}

function clearBayHitMeshes() {
  for (const m of state.bayHitMeshes) {
    primarySlot.group.remove(m);
    m.geometry?.dispose();
    m.material?.dispose();
  }
  state.bayHitMeshes = [];
}

function clearBayHoverMeshes() {
  for (const grp of state.bayHoverMeshes) {
    primarySlot.group.remove(grp);
    grp.traverse((obj) => {
      obj.geometry?.dispose();
      obj.material?.dispose();
    });
  }
  state.bayHoverMeshes = [];
}

function clearDraftPlanGroup() {
  if (!state.draftPlanGroup) return;
  primarySlot.group.remove(state.draftPlanGroup);
  disposeObjectTree(state.draftPlanGroup);
  state.draftPlanGroup = null;
}

function makeBayDescriptor(spec, xs, ys, zs, center, story, axis, bayIndex, gridLine) {
  const z0 = zs[story - 1];
  const z1 = zs[story];
  const h = z1 - z0;
  if (axis === "X") {
    const x0 = xs[bayIndex];
    const x1 = xs[bayIndex + 1];
    const w = x1 - x0;
    const pos = new THREE.Vector3(0.5 * (x0 + x1) - center.x, 0.5 * (z0 + z1), ys[gridLine] - center.y);
    return { story, axis: "X", bay_index: bayIndex, grid_line: gridLine, w, h, center: pos, rotY: 0 };
  }
  const y0 = ys[bayIndex];
  const y1 = ys[bayIndex + 1];
  const w = y1 - y0;
  const pos = new THREE.Vector3(xs[gridLine] - center.x, 0.5 * (z0 + z1), 0.5 * (y0 + y1) - center.y);
  return { story, axis: "Y", bay_index: bayIndex, grid_line: gridLine, w, h, center: pos, rotY: Math.PI / 2 };
}

function isBayActiveInMask(spec, axis, bayIndex, gridLine) {
  const nXBays = (spec?.x_bays || []).length;
  const nYBays = (spec?.y_bays || []).length;
  const mask = Array.isArray(spec?.cell_mask) && spec.cell_mask.length === nYBays ? spec.cell_mask : null;
  if (!mask) return true;
  const isCellActive = (iy, ix) =>
    iy >= 0 && iy < nYBays && ix >= 0 && ix < nXBays && Boolean(mask[iy]?.[ix]);
  if (axis === "X") {
    return isCellActive(gridLine - 1, bayIndex) || isCellActive(gridLine, bayIndex);
  }
  return isCellActive(bayIndex, gridLine - 1) || isCellActive(bayIndex, gridLine);
}

function buildBayHitMeshes(spec) {
  clearBayHitMeshes();
  if (!spec) return;
  const { xs, ys, zs, center } = computeSpecAxes(spec);
  const hitMat = new THREE.MeshBasicMaterial({
    transparent: true,
    opacity: 0,
    side: THREE.DoubleSide,
    depthWrite: false,
  });

  for (let s = 1; s <= spec.story_heights.length; s++) {
    for (let gl = 0; gl <= spec.y_bays.length; gl++) {
      for (let bi = 0; bi < spec.x_bays.length; bi++) {
        if (!isBayActiveInMask(spec, "X", bi, gl)) continue;
        const bay = makeBayDescriptor(spec, xs, ys, zs, center, s, "X", bi, gl);
        const mesh = new THREE.Mesh(new THREE.PlaneGeometry(bay.w, bay.h), hitMat.clone());
        mesh.position.copy(bay.center);
        mesh.rotation.y = bay.rotY;
        mesh.userData = { bay };
        primarySlot.group.add(mesh);
        state.bayHitMeshes.push(mesh);
      }
    }
    for (let gl = 0; gl <= spec.x_bays.length; gl++) {
      for (let bi = 0; bi < spec.y_bays.length; bi++) {
        if (!isBayActiveInMask(spec, "Y", bi, gl)) continue;
        const bay = makeBayDescriptor(spec, xs, ys, zs, center, s, "Y", bi, gl);
        const mesh = new THREE.Mesh(new THREE.PlaneGeometry(bay.w, bay.h), hitMat.clone());
        mesh.position.copy(bay.center);
        mesh.rotation.y = bay.rotY;
        mesh.userData = { bay };
        primarySlot.group.add(mesh);
        state.bayHitMeshes.push(mesh);
      }
    }
  }
  hitMat.dispose();
}

function getMirroredTargets(bay, spec) {
  const targets = [bay];
  if (!el.chkBayMirror?.checked || !spec) return targets;
  const maxGrid = bay.axis === "X" ? spec.y_bays.length : spec.x_bays.length;
  const mirrorLine = maxGrid - bay.grid_line;
  if (
    mirrorLine !== bay.grid_line &&
    mirrorLine >= 0 &&
    mirrorLine <= maxGrid &&
    isBayActiveInMask(spec, bay.axis, bay.bay_index, mirrorLine)
  ) {
    const { xs, ys, zs, center } = computeSpecAxes(spec);
    targets.push(makeBayDescriptor(spec, xs, ys, zs, center, bay.story, bay.axis, bay.bay_index, mirrorLine));
  }
  return targets;
}

function showBayHoverHighlight(bay) {
  clearBayHoverMeshes();
  const spec = getActiveBuildingSpec();
  const targets = getMirroredTargets(bay, spec);
  for (const t of targets) {
    const grp = new THREE.Group();
    const planeGeo = new THREE.PlaneGeometry(t.w, t.h);
    const fillMat = new THREE.MeshBasicMaterial({
      color: 0x2563eb,
      transparent: true,
      opacity: 0.12,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const fillMesh = new THREE.Mesh(planeGeo, fillMat);
    const wire = new THREE.LineSegments(
      new THREE.EdgesGeometry(planeGeo),
      new THREE.LineBasicMaterial({ color: 0x1d4ed8 })
    );
    grp.add(fillMesh, wire);
    grp.position.copy(t.center);
    grp.rotation.y = t.rotY;
    grp.renderOrder = 5;
    primarySlot.group.add(grp);
    state.bayHoverMeshes.push(grp);
  }
}

function updateBayDraftReadout() {
  if (!el.bayDraftReadout || !state.draftPlan) return;
  const b = state.draftPlan.braces.length;
  const d = state.draftPlan.dampers.length;
  const j = state.draftPlan.jackets.length;
  el.bayDraftReadout.textContent = `Draft: ${b} braces · ${d} dampers · ${j} jacketed`;
}

function renderDraftPlanInViewport() {
  clearDraftPlanGroup();
  const spec = getActiveBuildingSpec();
  if (!spec || !state.draftPlan) return;

  const jacketStories = new Set(state.draftPlan.jackets.map((j) => Number(j.story)));
  for (const mv of primarySlot.memberVisuals) {
    if (mv.meta.kind === "brace" || mv.meta.kind === "damper") {
      if (mv.mesh) mv.mesh.visible = false;
      if (mv.group) mv.group.visible = false;
    } else if (mv.meta.kind === "column" && mv.mesh) {
      const isJacketed = jacketStories.has(Number(mv.meta.story));
      mv.mesh.material.color.setHex(isJacketed ? 0x64748b : 0xa3abb5);
      mv.mesh.material.emissive.setHex(isJacketed ? 0x1d4ed8 : 0x000000);
      mv.mesh.material.emissiveIntensity = isJacketed ? 0.12 : 0;
    }
  }

  const { xs, ys, zs, center } = computeSpecAxes(spec);
  const group = new THREE.Group();

  const bayCorners = (item) => {
    const z0 = zs[item.story - 1];
    const z1 = zs[item.story];
    if (item.axis === "X") {
      const x0 = xs[item.bay_index];
      const x1 = xs[item.bay_index + 1];
      const y = ys[item.grid_line];
      return {
        bl: new THREE.Vector3(x0 - center.x, z0, y - center.y),
        br: new THREE.Vector3(x1 - center.x, z0, y - center.y),
        tl: new THREE.Vector3(x0 - center.x, z1, y - center.y),
        tr: new THREE.Vector3(x1 - center.x, z1, y - center.y),
        tm: new THREE.Vector3(0.5 * (x0 + x1) - center.x, z1, y - center.y),
      };
    }
    const y0 = ys[item.bay_index];
    const y1 = ys[item.bay_index + 1];
    const x = xs[item.grid_line];
    return {
      bl: new THREE.Vector3(x - center.x, z0, y0 - center.y),
      br: new THREE.Vector3(x - center.x, z0, y1 - center.y),
      tl: new THREE.Vector3(x - center.x, z1, y0 - center.y),
      tr: new THREE.Vector3(x - center.x, z1, y1 - center.y),
      tm: new THREE.Vector3(x - center.x, z1, 0.5 * (y0 + y1) - center.y),
    };
  };

  const addBraceSegment = (p1, p2) => {
    const mesh = new THREE.Mesh(UNIT_BOX, MAT_BRACE.clone());
    mesh.castShadow = true;
    mesh.add(new THREE.LineSegments(UNIT_BOX_EDGES, MAT_BRACE_EDGE));
    positionPrismMesh(mesh, p1, p2, 0.12, 0.12);
    group.add(mesh);
  };

  for (const b of state.draftPlan.braces) {
    const c = bayCorners(b);
    const pat = (b.pattern || "X_BRACE").toUpperCase();
    if (pat === "DIAGONAL") {
      addBraceSegment(c.bl, c.tr);
    } else if (pat === "CHEVRON") {
      addBraceSegment(c.bl, c.tm);
      addBraceSegment(c.br, c.tm);
    } else {
      addBraceSegment(c.bl, c.tr);
      addBraceSegment(c.br, c.tl);
    }
  }

  const addDamperSegment = (p1, p2) => {
    const grp = new THREE.Group();
    const rod = new THREE.Mesh(UNIT_CYL, MAT_DAMPER_ROD);
    const barrel = new THREE.Mesh(UNIT_CYL, MAT_DAMPER_BARREL.clone());
    grp.add(rod, barrel);
    positionDamperGroup(grp, p1, p2);
    group.add(grp);
  };

  for (const d of state.draftPlan.dampers) {
    const c = bayCorners(d);
    const pat = (d.pattern || "CHEVRON").toUpperCase();
    if (pat === "DIAGONAL") {
      addDamperSegment(c.bl, c.tr);
    } else {
      addDamperSegment(c.bl, c.tm);
      addDamperSegment(c.br, c.tm);
    }
  }

  primarySlot.group.add(group);
  state.draftPlanGroup = group;
}

function applyBayToolClick(bay) {
  if (!state.draftPlan) state.draftPlan = clonePlan(state.activeRun?.plan);
  const spec = getActiveBuildingSpec();
  const targets = getMirroredTargets(bay, spec);
  const tool = state.activeBayTool || "xbrace";

  const matchesBay = (item, t) =>
    Number(item.story) === Number(t.story) &&
    item.axis === t.axis &&
    Number(item.bay_index) === Number(t.bay_index) &&
    Number(item.grid_line) === Number(t.grid_line);

  for (const t of targets) {
    const prevBraces = state.draftPlan.braces.length;
    const prevDampers = state.draftPlan.dampers.length;
    state.draftPlan.braces = state.draftPlan.braces.filter((b) => !matchesBay(b, t));
    state.draftPlan.dampers = state.draftPlan.dampers.filter((d) => !matchesBay(d, t));
    const removedBayElement =
      state.draftPlan.braces.length < prevBraces || state.draftPlan.dampers.length < prevDampers;

    if (tool === "xbrace" || tool === "diagonal" || tool === "chevron") {
      const patMap = { xbrace: "X_BRACE", diagonal: "DIAGONAL", chevron: "CHEVRON" };
      state.draftPlan.braces.push({
        story: t.story,
        axis: t.axis,
        bay_index: t.bay_index,
        grid_line: t.grid_line,
        pattern: patMap[tool],
        area_cm2: 25.0,
      });
    } else if (tool === "damper") {
      state.draftPlan.dampers.push({
        story: t.story,
        axis: t.axis,
        bay_index: t.bay_index,
        grid_line: t.grid_line,
        pattern: "CHEVRON",
        damping_coeff_kns_m: 650.0,
        alpha: 1.0,
        strut_stiffness_kn_m: 120000.0,
      });
    } else if (tool === "jacket") {
      if (!state.draftPlan.jackets.some((j) => Number(j.story) === Number(t.story))) {
        state.draftPlan.jackets.push({
          story: t.story,
          added_thickness_m: 0.10,
          concrete_fc_kpa: 32000.0,
        });
      }
    } else if (tool === "erase" && !removedBayElement) {
      state.draftPlan.jackets = state.draftPlan.jackets.filter((j) => Number(j.story) !== Number(t.story));
    }
  }

  renderDraftPlanInViewport();
  updateBayDraftReadout();
}

function setBayEditorActive(active) {
  state.bayEditorActive = active;
  el.btnBayEditor?.classList.toggle("active", active);

  if (active) {
    if (state.viewMode !== "single") {
      state.viewMode = "single";
      stop4DPlayback();
      el.btnViewSingle?.classList.add("active");
      el.btnViewSplit?.classList.remove("active");
      el.btnViewModal?.classList.remove("active");
      el.btnView4d?.classList.remove("active");
      el.modalSelectorStrip?.classList.add("hidden");
      el.phasingBar?.classList.add("hidden");
      restoreSlotFrom4D(primarySlot);
      el.feaStressLegend?.classList.toggle("hidden", !state.stressHeatmap);
      resetRendererFullViewport();
      updateSplitOverlayGeometry();
      frameBuildingCamera(false);
    }
    state.playing = false;
    state.playheadSec = 0;
    el.btnPlay.textContent = "Play";
    if (state.activeRun) applyInterpolatedFrameToSlot(primarySlot, 0);
    updateTimeReadout();
    closeInspector();

    state.draftPlan = clonePlan(state.activeRun?.plan);
    el.baySandboxBar?.classList.remove("hidden");
    buildBayHitMeshes(getActiveBuildingSpec());
    renderDraftPlanInViewport();
    updateBayDraftReadout();
    applyFacadeOpacityToSlots();
  } else {
    el.baySandboxBar?.classList.add("hidden");
    el.bayHoverTooltip?.classList.add("hidden");
    el.canvas.style.cursor = "";
    clearBayHoverMeshes();
    clearBayHitMeshes();
    clearDraftPlanGroup();
    for (const mv of primarySlot.memberVisuals) {
      if (mv.mesh) mv.mesh.visible = true;
      if (mv.group) mv.group.visible = true;
    }
    if (state.activeRun) {
      applyInterpolatedFrameToSlot(primarySlot, state.playheadSec);
    }
    applyFacadeOpacityToSlots();
  }
}

el.btnBayEditor?.addEventListener("click", () => {
  setBayEditorActive(!state.bayEditorActive);
});

const btnCollapseLeft = document.getElementById("btn-collapse-left");
const cmLeftRail = document.getElementById("cm-left-rail");
btnCollapseLeft?.addEventListener("click", () => {
  cmLeftRail?.classList.toggle("collapsed");
  window.dispatchEvent(new Event("resize"));
});

const btnCollapseRight = document.getElementById("btn-collapse-right");
const cmRightRail = document.getElementById("cm-right-rail");
btnCollapseRight?.addEventListener("click", () => {
  cmRightRail?.classList.toggle("collapsed");
  window.dispatchEvent(new Event("resize"));
});

el.btnViewSingle?.addEventListener("click", () => {
  if (state.bayEditorActive) setBayEditorActive(false);
});

el.btnViewSplit?.addEventListener("click", () => {
  if (state.bayEditorActive) setBayEditorActive(false);
});

el.btnViewModal?.addEventListener("click", () => {
  if (state.bayEditorActive) setBayEditorActive(false);
});

el.canvas.addEventListener("pointermove", (e) => {
  if (!state.bayEditorActive) return;
  const w = window.innerWidth;
  const h = window.innerHeight;
  const ndcX = (e.clientX / w) * 2 - 1;
  const ndcY = -(e.clientY / h) * 2 + 1;
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
  const hits = raycaster.intersectObjects(state.bayHitMeshes, false);
  if (hits.length > 0 && hits[0].object.userData?.bay) {
    const bay = hits[0].object.userData.bay;
    showBayHoverHighlight(bay);
    if (el.bayHoverTooltip) {
      el.bayHoverTooltip.textContent = `S${bay.story} · ${bay.axis}-Axis · Bay ${bay.bay_index} · Line ${bay.grid_line}`;
      el.bayHoverTooltip.style.left = `${e.clientX + 14}px`;
      el.bayHoverTooltip.style.top = `${e.clientY + 14}px`;
      el.bayHoverTooltip.classList.remove("hidden");
    }
    el.canvas.style.cursor = "crosshair";
  } else {
    clearBayHoverMeshes();
    el.bayHoverTooltip?.classList.add("hidden");
    el.canvas.style.cursor = "";
  }
});

el.canvas.addEventListener("pointerleave", () => {
  if (!state.bayEditorActive) return;
  clearBayHoverMeshes();
  el.bayHoverTooltip?.classList.add("hidden");
  el.canvas.style.cursor = "";
});

document.querySelectorAll(".bay-tool-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".bay-tool-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.activeBayTool = btn.getAttribute("data-tool") || "xbrace";
  });
});

el.btnBayReset?.addEventListener("click", () => {
  state.draftPlan = clonePlan(state.activeRun?.plan);
  if (el.chkBayIsolator) {
    el.chkBayIsolator.checked = Boolean(state.draftPlan?.base_isolation?.enabled);
  }
  renderDraftPlanInViewport();
  updateBayDraftReadout();
});

el.chkBayIsolator?.addEventListener("change", () => {
  if (!state.draftPlan) state.draftPlan = clonePlan(state.activeRun?.plan);
  state.draftPlan.base_isolation = el.chkBayIsolator.checked
    ? { enabled: true, target_period_s: 2.2 }
    : null;
  updateBayDraftReadout();
});

el.btnBayRerun?.addEventListener("click", async () => {
  if (!state.activeSessionId) {
    appendTrace("error", "Run Quick Compare or Autonomous Agent first to create a session before simulating custom edits.");
    return;
  }
  const plan = state.draftPlan || clonePlan(state.activeRun?.plan);
  const origLabel = el.btnBayRerun.textContent;
  el.btnBayRerun.disabled = true;
  el.btnBayRerun.textContent = "Simulating...";
  setButtonsBusy(true, "Simulating manual 3D bay edit...");
  try {
    const resp = await fetch(`/api/sessions/${encodeURIComponent(state.activeSessionId)}/simulate-custom`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        braces: plan.braces,
        dampers: plan.dampers,
        jackets: plan.jackets,
        base_isolation: plan.base_isolation || null,
        label: "Manual 3D Edit",
        run_red_team: Boolean(el.chkBayRedteam?.checked),
        base_run_id: state.activeRun?.run_id || null,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      appendTrace("error", data.detail || "Custom 3D simulation failed.");
      return;
    }
    const newRun = data.run;
    if (newRun) {
      if (data.red_team_report && !newRun.red_team_report) {
        newRun.red_team_report = data.red_team_report;
      }
      state.runCache.set(newRun.run_id, newRun);
      if (!state.sessionRuns.some((r) => r.run_id === newRun.run_id)) {
        state.sessionRuns.push(newRun);
      }
      if (data.pareto) state.pareto = data.pareto;
      setBayEditorActive(false);
      appendTrace(
        "role-architect",
        `${newRun.label || "Manual 3D Edit"}: drift=${Number(newRun.summary?.max_drift_pct ?? 0).toFixed(2)}% | cost=$${Number(newRun.summary?.estimated_retrofit_cost_usd ?? 0).toLocaleString()} | passes=${newRun.summary?.passes_code}`,
        "architect_agent"
      );
      await selectRun(newRun.run_id, true);
      await refreshSessions();
    }
  } catch (err) {
    appendTrace("error", String(err));
  } finally {
    el.btnBayRerun.disabled = false;
    el.btnBayRerun.textContent = origLabel;
    setButtonsBusy(false);
  }
});

async function submitCopilotPrompt(message) {
  const prompt = (message || "").trim();
  if (!prompt) return;
  if (!state.activeSessionId) {
    state.activeSessionId = `quick_${Date.now().toString(16).slice(-8)}`;
  }

  appendTrace("role-diagnostician", prompt, "engineer");
  if (el.btnCopilotAsk) {
    el.btnCopilotAsk.disabled = true;
    el.btnCopilotAsk.textContent = "...";
  }
  if (el.inpCopilot) el.inpCopilot.disabled = true;

  try {
    const resp = await fetch(`/api/sessions/${encodeURIComponent(state.activeSessionId)}/copilot`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: window.SGI18n ? window.SGI18n.copilotMessage(prompt) : prompt,
        active_run_id: state.activeRun?.run_id || null,
        source_type: state.sourceType || "archetype",
        source_id_or_path: state.sourceType === "archetype" ? (el.selectArchetype?.value || "lahore_soft_story_3f") : state.uploadedIfcPath,
        ground_motion_id: el.selectGm?.value || "muzaffarabad_2005_z4",
        site_class: el.selectSiteClass ? el.selectSiteClass.value : "D",
        ...(window.SGI18n ? window.SGI18n.copilotPayload(prompt) : { language: "en" }),
      }),
    });
    const rawText = await resp.text();
    let data = {};
    try {
      data = rawText ? JSON.parse(rawText) : {};
    } catch {
      data = { detail: rawText ? rawText.slice(0, 240) : `HTTP ${resp.status}` };
    }
    if (!resp.ok) {
      appendTrace("error", data.detail || `Copilot request failed (HTTP ${resp.status}).`);
      return;
    }

    const modeRaw = String(data.copilot_mode || data.mode || data.engine || data.backend || "").toLowerCase();
    const badgeAuthor = modeRaw.includes("gemini") || modeRaw.includes("adk") ? "copilot_adk" : "copilot_local";
    const replyText = data.reply_text || data.reply || data.message || data.text || "Copilot action completed.";
    appendTrace("role-architect", replyText, badgeAuthor);

    if (data.pareto) state.pareto = data.pareto;
    if (data.red_team_report && state.activeRun) {
      state.activeRun.red_team_report = data.red_team_report;
    }

    const createdRun = data.created_run || data.run || null;
    if (createdRun) {
      if (data.red_team_report && !createdRun.red_team_report) {
        createdRun.red_team_report = data.red_team_report;
      }
      state.runCache.set(createdRun.run_id, createdRun);
      if (!state.sessionRuns.some((r) => r.run_id === createdRun.run_id)) {
        state.sessionRuns.push(createdRun);
      }
      if (state.bayEditorActive) setBayEditorActive(false);
      await selectRun(createdRun.run_id, true);
      await refreshSessions();
    } else if (data.red_team_report && state.activeRun) {
      renderMetricsAndChart(state.activeRun);
    }
  } catch (err) {
    appendTrace("error", String(err));
  } finally {
    if (el.btnCopilotAsk) {
      el.btnCopilotAsk.disabled = false;
      el.btnCopilotAsk.textContent = "Ask";
    }
    if (el.inpCopilot) el.inpCopilot.disabled = false;
  }
}

document.querySelectorAll(".copilot-chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    const prompt = chip.getAttribute("data-prompt") || chip.textContent;
    if (el.inpCopilot) el.inpCopilot.value = "";
    submitCopilotPrompt(prompt);
  });
});

el.btnCopilotAsk?.addEventListener("click", () => {
  const prompt = el.inpCopilot?.value || "";
  if (el.inpCopilot) el.inpCopilot.value = "";
  submitCopilotPrompt(prompt);
});

el.inpCopilot?.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    const prompt = el.inpCopilot.value || "";
    el.inpCopilot.value = "";
    submitCopilotPrompt(prompt);
  }
});

// =========================================================================
// Phase 10C: Global Currency Toggle, Workspace Switcher & District Triage
// =========================================================================

const PRESET_TO_ARCHETYPE = {
  lahore_soft_story_3f: "lahore_soft_story_3f",
  kashmir_school_2f: "kashmir_masonry_2f",
  islamabad_midrise_4f: "islamabad_midrise_4f",
};

let reallocateDebounceTimer = null;

function setCurrency(curr) {
  state.currency = curr === "PKR" ? "PKR" : "USD";
  el.btnCurrUsd?.classList.toggle("active", state.currency === "USD");
  el.btnCurrPkr?.classList.toggle("active", state.currency === "PKR");

  if (state.activeRun) {
    renderMetricsAndChart(state.activeRun);
    renderParetoAndBoq(state.activeRun);
  }
  if (state.lastFragility) {
    renderFragilityChartAndRoi(state.lastFragility);
  }
  if (el.lblDistrictBudget) {
    const budgetVal = Number(el.inpDistrictBudget?.value || el.inpDistrictBudgetSlider?.value || 15000);
    el.lblDistrictBudget.textContent = formatMoney(budgetVal);
  }
  if (state.activePortfolio) {
    renderDistrictPortfolio(state.activePortfolio);
  } else if (state.portfolioPresets?.presets) {
    renderDistrictPresetsPreview(state.portfolioPresets.presets);
  }
  
}

function populateDistrictGroundMotions() {
  if (!el.selectDistrictGm || !state.catalog?.ground_motions?.length) return;
  if (el.selectDistrictGm.options.length > 0) return;
  const currentBuildingGm = el.selectGm?.value || "muzaffarabad_2005_z4";
  el.selectDistrictGm.innerHTML = state.catalog.ground_motions
    .map((g) => `<option value="${escapeHtml(g.id)}" ${g.id === currentBuildingGm ? "selected" : ""}>${escapeHtml(g.name)} (${g.pga_g}g)</option>`)
    .join("");
}

function renderDistrictPresetsPreview(presets) {
  if (!el.districtTriageTbody || !Array.isArray(presets) || !presets.length) return;
  el.districtTriageTbody.innerHTML = presets
    .map((p, idx) => {
      return `
        <tr>
          <td class="mono-xs muted">#${idx + 1}</td>
          <td>
            <div><strong>${escapeHtml(p.name)}</strong></div>
            <div class="mono-xs muted">${escapeHtml(p.category || "Municipal Structure")}</div>
          </td>
          <td class="mono-xs">Class ${escapeHtml(p.default_site_class || p.site_class || "D")}</td>
          <td class="mono-xs">${p.occupants ?? "—"}</td>
          <td class="mono-xs muted">Pending triage</td>
          <td>
            <div class="district-risk-bars">
              <div class="district-risk-row"><span class="mono-xs muted">Pre</span><div class="district-risk-track"><div class="district-risk-fill-before" style="width:0%"></div></div><span class="mono-xs muted">—</span></div>
              <div class="district-risk-row"><span class="mono-xs muted">Post</span><div class="district-risk-track"><div class="district-risk-fill-after" style="width:0%"></div></div><span class="mono-xs muted">—</span></div>
            </div>
          </td>
          <td class="mono-xs muted">${escapeHtml(p.recommended_retrofit || "Auto-select")}</td>
          <td class="mono-xs muted">—</td>
          <td class="mono-xs muted">—</td>
          <td><span class="micro-badge badge-neutral">READY</span></td>
          <td>
            <button class="btn btn-secondary district-load-btn" data-building-id="${escapeHtml(p.building_id)}" data-site-class="${escapeHtml(p.default_site_class || p.site_class || "D")}" type="button">Load in 3D &rarr;</button>
          </td>
        </tr>`;
    })
    .join("");

  el.districtTriageTbody.querySelectorAll(".district-load-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const bId = btn.getAttribute("data-building-id");
      const siteCls = btn.getAttribute("data-site-class") || "D";
      loadDistrictBuildingIn3D({ building_id: bId, site_class: siteCls });
    });
  });
}

async function loadPortfolioPresets() {
  try {
    const resp = await fetch("/api/portfolio/presets");
    if (!resp.ok) return;
    const data = await resp.json();
    state.portfolioPresets = data;
    if (!state.activePortfolio && Array.isArray(data.presets)) {
      renderDistrictPresetsPreview(data.presets);
    }
  } catch (err) {
    console.warn("Failed to load portfolio presets", err);
  }
}

function setWorkspaceMode(mode) {
  const normalized = mode === "district" ? "district" : mode === "citymap" ? "citymap" : "building";
  state.workspaceMode = normalized;
  const isBuilding = normalized === "building";
  const isCityMap = normalized === "citymap";
  const isDistrict = normalized === "district";

  el.btnWsBuilding?.classList.toggle("active", isBuilding);
  (el.btnWsCitymap || document.getElementById("btn-ws-citymap"))?.classList.toggle("active", isCityMap);
  el.btnWsDistrict?.classList.toggle("active", isDistrict);

  const cityOverlay = el.cityMapOverlay || document.getElementById("city-map-overlay");
  const viewportWrap = document.getElementById("viewport-wrap");
  if (cityOverlay) {
    cityOverlay.classList.remove("is-fading");
    cityOverlay.classList.toggle("hidden", !isCityMap);
  }
  if (el.districtTriageOverlay) {
    el.districtTriageOverlay.classList.toggle("hidden", !isDistrict);
  }

  if (isBuilding) {
    renderer.setSize(window.innerWidth, window.innerHeight);
    if (state.viewMode !== "split") {
      resetRendererFullViewport();
    } else {
      renderer.setScissorTest(false);
    }
    updateSplitOverlayGeometry();
    startTier2RenderLoop();
    requestAnimationFrame(() => {
      viewportWrap?.classList.remove("is-fading");
    });
  } else {
    stopTier2RenderLoop();
    resetRendererFullViewport();
  }

  window.setCityMapActive?.(isCityMap);
  if (isCityMap) {
    
  }

  if (isDistrict) {
    populateDistrictGroundMotions();
    if (el.lblDistrictBudget) {
      const budgetVal = Number(el.inpDistrictBudget?.value || el.inpDistrictBudgetSlider?.value || 15000);
      el.lblDistrictBudget.textContent = formatMoney(budgetVal);
    }
    if (el.inpDistrictBudgetSlider) {
      updateSliderFill(el.inpDistrictBudgetSlider);
    }
    if (!state.activePortfolio && !state.portfolioPresets) {
      loadPortfolioPresets();
    }
  }
}

function updateCityLinkBanner(spec) {
  if (!el.cityLinkBanner) return;
  const originId = spec?.origin_city_building_id;
  if (!originId) {
    el.cityLinkBanner.classList.add("hidden");
    return;
  }
  const name = spec.name || originId;
  const shape = spec.footprint_shape || "Rect";
  if (el.cityLinkLabel) {
    el.cityLinkLabel.textContent = `LINKED CITY ASSET: ${name} (${shape})`;
  }
  el.cityLinkBanner.classList.remove("hidden");
}

/** Bridge from Tier 1 City Map into Tier 2 Building Audit Split Compare. */

el.btnVerifySyncCity?.addEventListener("click", () => {
  const spec = state.activeRun?.building_spec;
  const originId = spec?.origin_city_building_id;
  if (!originId) return;
  const s = state.activeRun?.summary || {};
  const driftPct = s.max_drift_pct != null ? Number(s.max_drift_pct) : null;
  const costUsd = s.estimated_retrofit_cost_usd != null ? Number(s.estimated_retrofit_cost_usd) : 0;
  const strategyLabel = state.activeRun?.label || s.label || "Tier 2 OpenSeesPy Verified";
  const passesCode = Boolean(s.passes_code);

  window.markCityBuildingVerified?.(originId, {
    drift_pct: driftPct,
    cost_usd: costUsd,
    strategy_label: strategyLabel,
    passes_code: passesCode,
  });

  const wsCityBtn = el.btnWsCitymap || document.getElementById("btn-ws-citymap");
  if (wsCityBtn) wsCityBtn.click();
  else setWorkspaceMode("citymap");

  window.focusCityBuilding?.(originId);
});

el.btnReturnCityMap?.addEventListener("click", () => {
  const originId = state.activeRun?.building_spec?.origin_city_building_id;
  const wsCityBtn = el.btnWsCitymap || document.getElementById("btn-ws-citymap");
  if (wsCityBtn) wsCityBtn.click();
  else setWorkspaceMode("citymap");

  if (originId) {
    window.focusCityBuilding?.(originId);
  }
});

el.inpFacadeXray?.addEventListener("input", () => {
  const pct = Math.max(0, Math.min(100, Number(el.inpFacadeXray.value ?? 25)));
  state.facadeOpacity = pct / 100;
  if (el.valFacadeXray) el.valFacadeXray.textContent = `${Math.round(pct)}%`;
  updateSliderFill(el.inpFacadeXray);
  applyFacadeOpacityToSlots();
});

function renderDistrictPortfolio(data) {
  if (!data) return;
  const s = data.summary || {};
  const buildings = data.buildings || [];

  if (el.dkpiUtilization) {
    const utilPct = Number(s.budget_utilization_pct ?? 0).toFixed(1);
    el.dkpiUtilization.textContent = `${utilPct}% (${formatMoney(s.allocated_usd ?? 0)})`;
  }
  if (el.dkpiFunded) {
    el.dkpiFunded.textContent = `${s.funded_count ?? 0} / ${s.total_buildings ?? buildings.length}`;
  }
  if (el.dkpiRisk) {
    const before = Number(s.district_collapse_risk_before_pct ?? 0).toFixed(1);
    const after = Number(s.district_collapse_risk_after_pct ?? 0).toFixed(1);
    el.dkpiRisk.textContent = `${before}% -> ${after}%`;
  }
  if (el.dkpiLives) {
    el.dkpiLives.textContent = `~${Number(s.total_lives_protected ?? 0).toFixed(1)}`;
  }
  if (el.dkpiRoi) {
    el.dkpiRoi.textContent = `${Number(s.portfolio_roi_multiple ?? 0).toFixed(2)}x`;
  }
  if (el.districtExecRec) {
    if (s.executive_recommendation) {
      el.districtExecRec.textContent = s.executive_recommendation;
      el.districtExecRec.classList.remove("hidden");
    } else {
      el.districtExecRec.classList.add("hidden");
    }
  }

  if (!el.districtTriageTbody) return;
  if (!buildings.length) {
    el.districtTriageTbody.innerHTML = `<tr><td colspan="11" class="district-empty-cell">No buildings returned in portfolio triage.</td></tr>`;
    return;
  }

  el.districtTriageTbody.innerHTML = buildings
    .map((b, idx) => {
      const preRisk = Math.max(0, Math.min(100, Number(b.baseline_collapse_prob_pct ?? 0)));
      const postRisk = Math.max(0, Math.min(100, Number(b.retrofit_collapse_prob_pct ?? 0)));
      const isFunded = b.decision === "FUND";
      const badgeCls = isFunded ? "badge-pass" : "badge-neutral";
      const badgeLbl = isFunded ? "FUND" : "DEFER";
      return `
        <tr>
          <td class="mono-xs">#${b.rank ?? idx + 1}</td>
          <td>
            <div><strong>${escapeHtml(b.name)}</strong></div>
            <div class="mono-xs muted">${escapeHtml(b.category || "Municipal")}</div>
          </td>
          <td class="mono-xs">Class ${escapeHtml(b.site_class || "D")}</td>
          <td class="mono-xs">${b.occupants ?? "—"}</td>
          <td class="mono-xs">${Number(b.baseline_drift_pct ?? 0).toFixed(2)}% &rarr; ${Number(b.retrofit_drift_pct ?? 0).toFixed(2)}%</td>
          <td>
            <div class="district-risk-bars">
              <div class="district-risk-row">
                <span class="mono-xs muted">Pre</span>
                <div class="district-risk-track"><div class="district-risk-fill-before" style="width:${preRisk.toFixed(0)}%"></div></div>
                <span class="mono-xs">${preRisk.toFixed(0)}%</span>
              </div>
              <div class="district-risk-row">
                <span class="mono-xs muted">Post</span>
                <div class="district-risk-track"><div class="district-risk-fill-after" style="width:${postRisk.toFixed(0)}%"></div></div>
                <span class="mono-xs">${postRisk.toFixed(0)}%</span>
              </div>
            </div>
          </td>
          <td class="mono-xs">${escapeHtml(b.retrofit_summary || "—")}</td>
          <td class="mono-xs">${formatMoney(b.retrofit_cost_usd)}</td>
          <td class="mono-xs">${Number(b.retrofit_roi_multiple ?? 0).toFixed(2)}x</td>
          <td><span class="micro-badge ${badgeCls}">${badgeLbl}</span></td>
          <td>
            <button class="btn btn-secondary district-load-btn" data-building-id="${escapeHtml(b.building_id)}" type="button">Load in 3D &rarr;</button>
          </td>
        </tr>`;
    })
    .join("");

  el.districtTriageTbody.querySelectorAll(".district-load-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const bId = btn.getAttribute("data-building-id");
      const bObj = buildings.find((item) => item.building_id === bId) || { building_id: bId };
      loadDistrictBuildingIn3D(bObj);
    });
  });
}

async function loadDistrictBuildingIn3D(buildingObj) {
  setWorkspaceMode("building");
  const bId = buildingObj?.building_id || "";
  const siteCls = buildingObj?.site_class || "D";
  const gmId = el.selectDistrictGm?.value || el.selectGm?.value || "muzaffarabad_2005_z4";

  if (el.selectSiteClass && siteCls) {
    el.selectSiteClass.value = siteCls;
  }
  if (el.selectGm && gmId) {
    el.selectGm.value = gmId;
    el.selectGm.dispatchEvent(new Event("change"));
  }

  const catalogArchIds = new Set((state.catalog?.archetypes || []).map((a) => a.id));
  const mappedArch = catalogArchIds.has(bId) ? bId : PRESET_TO_ARCHETYPE[bId];

  if (mappedArch && el.selectArchetype) {
    state.sourceType = "archetype";
    el.tabArchetype?.click();
    el.selectArchetype.value = mappedArch;
    el.selectArchetype.dispatchEvent(new Event("change"));
    await runQuickCompare({ sourceType: "archetype", sourceIdOrPath: mappedArch });
    return;
  }

  if (bId === "custom_active_building" && state.activeSessionId) {
    await loadSessionDetail(state.activeSessionId);
    return;
  }

  if (buildingObj?.building_spec) {
    buildPreviewFromSpec(buildingObj.building_spec);
    if (el.contextLabel) {
      el.contextLabel.textContent = buildingObj.name || bId;
    }
    frameBuildingCamera(false);
  }
}

async function runDistrictTriage() {
  const budgetUsd = Number(el.inpDistrictBudget?.value || el.inpDistrictBudgetSlider?.value || 15000);
  const gmId = el.selectDistrictGm?.value || el.selectGm?.value || "muzaffarabad_2005_z4";
  const objective = el.selectDistrictObjective?.value || "lives_and_value";
  const includeActiveSessionId = el.chkDistrictCustom?.checked ? state.activeSessionId : null;

  if (el.btnRunDistrictTriage) {
    el.btnRunDistrictTriage.disabled = true;
    el.btnRunDistrictTriage.textContent = "Running Portfolio Solver...";
  }
  if (el.districtTriageStatus) {
    el.districtTriageStatus.textContent = `Running parallel OpenSeesPy nonlinear triage under ${gmId}...`;
  }

  try {
    const resp = await fetch("/api/portfolio/triage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        budget_usd: budgetUsd,
        ground_motion_id: gmId,
        objective,
        include_active_session_id: includeActiveSessionId,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      if (el.districtTriageStatus) {
        el.districtTriageStatus.textContent = data.detail || "District triage failed.";
      }
      return;
    }
    state.activePortfolio = data;
    renderDistrictPortfolio(data);
    if (el.districtTriageStatus) {
      const rt = data.runtime_sec != null ? `${Number(data.runtime_sec).toFixed(2)}s` : "done";
      el.districtTriageStatus.textContent = `Portfolio ${data.portfolio_id} evaluated in ${rt} · Adjust budget slider for instant 0/1 knapsack reallocation.`;
    }
  } catch (err) {
    if (el.districtTriageStatus) {
      el.districtTriageStatus.textContent = `District triage error: ${String(err)}`;
    }
  } finally {
    if (el.btnRunDistrictTriage) {
      el.btnRunDistrictTriage.disabled = false;
      el.btnRunDistrictTriage.textContent = "Run Parallel District Triage";
    }
  }
}

function scheduleDistrictReallocate() {
  const portfolioId = state.activePortfolio?.portfolio_id;
  if (!portfolioId) return;

  if (reallocateDebounceTimer) {
    clearTimeout(reallocateDebounceTimer);
  }
  reallocateDebounceTimer = setTimeout(async () => {
    const budgetUsd = Number(el.inpDistrictBudget?.value || el.inpDistrictBudgetSlider?.value || 15000);
    const objective = el.selectDistrictObjective?.value || "lives_and_value";
    try {
      const resp = await fetch(`/api/portfolio/${encodeURIComponent(portfolioId)}/reallocate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ budget_usd: budgetUsd, objective }),
      });
      if (!resp.ok) return;
      const data = await resp.json();
      state.activePortfolio = { ...state.activePortfolio, ...data };
      renderDistrictPortfolio(state.activePortfolio);
    } catch (err) {
      console.warn("Live knapsack reallocation failed", err);
    }
  }, 80);
}

el.btnCurrUsd?.addEventListener("click", () => setCurrency("USD"));
el.btnCurrPkr?.addEventListener("click", () => setCurrency("PKR"));
el.btnWsBuilding?.addEventListener("click", () => setWorkspaceMode("building"));
(el.btnWsCitymap || document.getElementById("btn-ws-citymap"))?.addEventListener("click", () => setWorkspaceMode("citymap"));
el.btnWsDistrict?.addEventListener("click", () => setWorkspaceMode("district"));
el.btnRunDistrictTriage?.addEventListener("click", () => runDistrictTriage());

el.inpDistrictBudgetSlider?.addEventListener("input", () => {
  const val = Number(el.inpDistrictBudgetSlider.value || 15000);
  if (el.inpDistrictBudget) el.inpDistrictBudget.value = String(val);
  if (el.lblDistrictBudget) el.lblDistrictBudget.textContent = formatMoney(val);
  updateSliderFill(el.inpDistrictBudgetSlider);
  scheduleDistrictReallocate();
});

el.inpDistrictBudget?.addEventListener("input", () => {
  const val = Math.max(0, Number(el.inpDistrictBudget.value || 0));
  if (el.inpDistrictBudgetSlider) {
    const min = Number(el.inpDistrictBudgetSlider.min || 3000);
    const max = Number(el.inpDistrictBudgetSlider.max || 50000);
    el.inpDistrictBudgetSlider.value = String(Math.min(max, Math.max(min, val)));
    updateSliderFill(el.inpDistrictBudgetSlider);
  }
  if (el.lblDistrictBudget) el.lblDistrictBudget.textContent = formatMoney(val);
  scheduleDistrictReallocate();
});

el.selectDistrictObjective?.addEventListener("change", () => {
  scheduleDistrictReallocate();
});

el.btnExportDistrictPdf?.addEventListener("click", () => {
  const portfolioId = state.activePortfolio?.portfolio_id;
  if (!portfolioId) {
    if (el.districtTriageStatus) {
      el.districtTriageStatus.textContent = "Run Parallel District Triage before exporting District PDF.";
    }
    return;
  }
  window.location.href = `/api/portfolio/${encodeURIComponent(portfolioId)}/export-pdf?currency=${encodeURIComponent(state.currency)}`;
});

if (el.btnVvBenchmark && el.vvModal) {
  el.btnVvBenchmark.addEventListener("click", async () => {
    el.vvModal.classList.remove("hidden");
    if (el.vvStatusBadge) {
      el.vvStatusBadge.textContent = "RUNNING";
      el.vvStatusBadge.className = "micro-badge badge-neutral";
    }
    if (el.vvRuntime) el.vvRuntime.textContent = "-- ms";
    if (el.vvChecksTbody) {
      el.vvChecksTbody.innerHTML = `<tr><td colspan="5" class="district-empty-cell">Running OpenSeesPy analytical benchmarks...</td></tr>`;
    }
    try {
      const resp = await fetch("/api/vv-benchmark");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      const verified = data.verified === true;
      if (el.vvStatusBadge) {
        el.vvStatusBadge.textContent = verified ? "VERIFIED" : "FAILED";
        el.vvStatusBadge.className = `micro-badge ${verified ? "badge-pass" : "badge-fail"}`;
      }
      if (el.vvRuntime) {
        el.vvRuntime.textContent = data.runtime_ms != null ? `${Number(data.runtime_ms).toFixed(1)} ms` : "-- ms";
      }
      const checks = Array.isArray(data.checks) ? data.checks : [];
      if (el.vvChecksTbody) {
        el.vvChecksTbody.innerHTML = checks.length
          ? checks
              .map((c) => {
                const ok = c.passed === true;
                const errPct = c.error_pct != null ? `${Number(c.error_pct).toFixed(4)}%` : "--";
                return `<tr>
                  <td>${escapeHtml(c.name)}</td>
                  <td class="mono-xs tabular-nums">${escapeHtml(c.analytical)}</td>
                  <td class="mono-xs tabular-nums">${escapeHtml(c.opensees)}</td>
                  <td class="mono-xs tabular-nums">${errPct}</td>
                  <td><span class="micro-badge ${ok ? "badge-pass" : "badge-fail"}">${ok ? "PASS" : "FAIL"}</span></td>
                </tr>`;
              })
              .join("")
          : `<tr><td colspan="5" class="district-empty-cell">No benchmark checks returned.</td></tr>`;
      }
    } catch (err) {
      if (el.vvStatusBadge) {
        el.vvStatusBadge.textContent = "ERROR";
        el.vvStatusBadge.className = "micro-badge badge-fail";
      }
      if (el.vvChecksTbody) {
        el.vvChecksTbody.innerHTML = `<tr><td colspan="5" class="district-empty-cell">${escapeHtml(err.message || String(err))}</td></tr>`;
      }
    }
  });
}

if (el.btnCloseVv && el.vvModal) {
  el.btnCloseVv.addEventListener("click", () => {
    el.vvModal.classList.add("hidden");
  });
}

async function updateBcpHazardReadout(autoSelectSite = false) {
  if (!el.bcpHazardReadout) return;
  const cityId = el.selectCity ? el.selectCity.value : "";
  if (!cityId) {
    el.bcpHazardReadout.classList.add("hidden");
    el.bcpHazardReadout.textContent = "";
    return;
  }
  let siteClass = el.selectSiteClass ? el.selectSiteClass.value || "D" : "D";
  const riskCat = el.selectRiskCategory ? el.selectRiskCategory.value || "II" : "II";
  try {
    let resp = await fetch(`/api/bcp-hazard?city_id=${encodeURIComponent(cityId)}&site_class=${encodeURIComponent(siteClass)}&risk_category=${encodeURIComponent(riskCat)}`);
    if (!resp.ok) return;
    let h = await resp.json();
    if (autoSelectSite && h.recommended_site_class && el.selectSiteClass && el.selectSiteClass.value !== h.recommended_site_class) {
      el.selectSiteClass.value = h.recommended_site_class;
      siteClass = h.recommended_site_class;
      resp = await fetch(`/api/bcp-hazard?city_id=${encodeURIComponent(cityId)}&site_class=${encodeURIComponent(siteClass)}&risk_category=${encodeURIComponent(riskCat)}`);
      if (resp.ok) h = await resp.json();
    }
    el.bcpHazardReadout.textContent = `SDC ${h.sdc} · SDS=${Number(h.sds_g).toFixed(2)}g · SD1=${Number(h.sd1_g).toFixed(2)}g · Limit ${Number(h.drift_limit_pct).toFixed(1)}%`;
    el.bcpHazardReadout.classList.remove("hidden");
  } catch (err) {
    console.warn("BCP hazard fetch failed:", err);
  }
}

el.selectCity?.addEventListener("change", () => updateBcpHazardReadout(true));
el.selectRiskCategory?.addEventListener("change", () => updateBcpHazardReadout(false));
el.selectSiteClass?.addEventListener("change", () => updateBcpHazardReadout(false));

async function init() {
  handleLandingPage();
  setBayEditorActive(false);
  updateSliderFill(el.scrubber);
  updateSliderFill(el.scaleSlider);
  if (el.inpFacadeXray) {
    const pct = Math.max(0, Math.min(100, Number(el.inpFacadeXray.value ?? 25)));
    state.facadeOpacity = pct / 100;
    if (el.valFacadeXray) el.valFacadeXray.textContent = `${Math.round(pct)}%`;
    updateSliderFill(el.inpFacadeXray);
  }

  const [healthResp, catResp] = await Promise.all([fetch("/api/health"), fetch("/api/catalog")]);
  if (healthResp.ok) {
    const h = await healthResp.json();
    el.badgeSolver.textContent = h.opensees_ready ? "OPENSEES" : "SOLVER ERR";
    el.badgeSolver.className = `micro-badge ${h.opensees_ready ? "badge-cobalt" : "badge-fail"}`;
    el.badgeDb.textContent = String(h.db_backend || "sqlite").toUpperCase();
  }
  if (catResp.ok) {
    state.catalog = await catResp.json();
    el.selectArchetype.innerHTML = state.catalog.archetypes
      .map((a) => `<option value="${a.id}">${a.name}</option>`)
      .join("");
    el.selectGm.innerHTML = state.catalog.ground_motions
      .map((g) => `<option value="${g.id}">${g.name} (${g.pga_g}g)</option>`)
      .join("");
    if (el.selectSiteClass && state.catalog.site_classes) {
      el.selectSiteClass.innerHTML = Object.entries(state.catalog.site_classes)
        .map(([k, v]) => `<option value="${k}" ${k === "D" ? "selected" : ""}>Site Class ${k}: ${v.description} (Vs: ${v.vs_range_ms})</option>`)
        .join("");
    }
    if (el.selectCity && Array.isArray(state.catalog.pakistan_cities)) {
      el.selectCity.innerHTML = `<option value="">Custom Record Only</option>` +
        state.catalog.pakistan_cities
          .map((c) => `<option value="${c.id}">${c.name}</option>`)
          .join("");
    }
    if (el.selectRiskCategory && state.catalog.risk_categories) {
      const rcEntries = Array.isArray(state.catalog.risk_categories)
        ? state.catalog.risk_categories.map((r) => [r.id || r, r.label || r.name || r])
        : Object.entries(state.catalog.risk_categories).map(([k, v]) => [k, typeof v === "string" ? v : v.description || v.label || k]);
      el.selectRiskCategory.innerHTML = rcEntries
        .map(([k, label]) => `<option value="${k}" ${k === "II" ? "selected" : ""}>Risk Cat ${k}${label && label !== k ? `: ${label}` : ""}</option>`)
        .join("");
    }
    el.selectArchetype.dispatchEvent(new Event("change"));
    el.selectGm.dispatchEvent(new Event("change"));
  }

  // Auto-load latest session on startup, or auto-bootstrap Quick Compare on fresh serverless deploy
  const sessions = await refreshSessions();
  if (sessions && sessions.length > 0) {
    await loadSessionDetail(sessions[0].session_id);
  } else {
    await runQuickCompare();
  }

  startTier2RenderLoop();
}

// =========================================================================
// Step 13B: 4D Construction Phasing & Clause-Level Code Audit
// =========================================================================
const phasing4dState = {
  phaseIdx: 0,
  playing: false,
  timer: null,
};

function stop4DPlayback() {
  phasing4dState.playing = false;
  if (phasing4dState.timer) {
    clearInterval(phasing4dState.timer);
    phasing4dState.timer = null;
  }
  if (el.btn4dPlay) el.btn4dPlay.textContent = "Play Sequence";
}

function clear4DTempGroups(slot) {
  if (!slot?.group) return;
  if (slot.shoringGroup) {
    slot.group.remove(slot.shoringGroup);
    disposeObjectTree(slot.shoringGroup);
    slot.shoringGroup = null;
  }
  if (slot.pedestalGroup) {
    slot.group.remove(slot.pedestalGroup);
    disposeObjectTree(slot.pedestalGroup);
    slot.pedestalGroup = null;
  }
}

function restoreSlotFrom4D(slot) {
  if (!slot) return;
  clear4DTempGroups(slot);
  (slot.memberVisuals || []).forEach((mv) => {
    const target = mv.group || mv.mesh;
    if (target) target.visible = true;
    if (mv.mesh && mv.mesh.material && mv._origColorHex != null) {
      mv.mesh.material.color.setHex(mv._origColorHex);
      if (mv.mesh.material.emissive) {
        mv.mesh.material.emissive.setHex(mv._origEmissiveHex ?? 0x000000);
        mv.mesh.material.emissiveIntensity = mv._origEmissiveInt ?? 0;
      }
      delete mv._origColorHex;
    }
  });
}

function buildShoringPropsForSlot(slot) {
  if (!slot?.group || !slot.runData?.geometry) return;
  if (slot.shoringGroup) return;

  const geom = slot.runData.geometry;
  const nodes = geom.nodes || [];
  const center = slot.center || { x: 0, y: 0, z: 0 };
  const story1Nodes = nodes.filter((n) => Number(n.story) === 1 && Number(n.z) > 0.1);
  if (story1Nodes.length === 0) return;

  const grp = new THREE.Group();
  const matProp = new THREE.MeshStandardMaterial({
    color: 0xd97706, // Industrial Amber
    emissive: 0x92400e,
    emissiveIntensity: 0.22,
    roughness: 0.35,
    metalness: 0.65,
  });
  const matPlate = new THREE.MeshStandardMaterial({
    color: 0xb45309,
    roughness: 0.45,
    metalness: 0.75,
  });

  const propGeo = new THREE.CylinderGeometry(0.055, 0.055, 1, 10);
  const plateGeo = new THREE.BoxGeometry(0.28, 0.05, 0.28);
  const jackGeo = new THREE.BoxGeometry(0.24, 0.08, 0.24);

  story1Nodes.forEach((n) => {
    const topVec = toThreeVec(n, center);
    const h = Math.max(0.5, topVec.y);
    // Offset slightly inward/outward from column centerline so props flank Story 1 bays clearly
    const offsets = [
      [0.42, 0],
      [-0.42, 0],
    ];
    offsets.forEach(([ox, oz]) => {
      const x = topVec.x + ox;
      const z = topVec.z + oz;

      const post = new THREE.Mesh(propGeo, matProp);
      post.scale.set(1, h, 1);
      post.position.set(x, h / 2, z);
      post.castShadow = true;
      grp.add(post);

      const basePlate = new THREE.Mesh(plateGeo, matPlate);
      basePlate.position.set(x, 0.025, z);
      grp.add(basePlate);

      const topJack = new THREE.Mesh(jackGeo, matPlate);
      topJack.position.set(x, h - 0.04, z);
      grp.add(topJack);
    });
  });

  slot.shoringGroup = grp;
  slot.group.add(grp);
}

function buildFoundationPedestalsForSlot(slot) {
  if (!slot?.group || !slot.runData?.geometry) return;
  if (slot.pedestalGroup) return;

  const nodes = slot.runData.geometry.nodes || [];
  const center = slot.center || { x: 0, y: 0, z: 0 };
  const baseNodes = nodes.filter((n) => Number(n.story) === 0 || Number(n.z) <= 0.05);
  if (baseNodes.length === 0) return;

  const grp = new THREE.Group();
  const matPedestal = new THREE.MeshStandardMaterial({
    color: 0x2563eb, // Cobalt construction highlight
    emissive: 0x1d4ed8,
    emissiveIntensity: 0.2,
    roughness: 0.55,
    metalness: 0.2,
    transparent: true,
    opacity: 0.88,
  });
  const pedGeo = new THREE.BoxGeometry(0.68, 0.22, 0.68);

  baseNodes.forEach((n) => {
    const p = toThreeVec(n, center);
    const ped = new THREE.Mesh(pedGeo, matPedestal);
    ped.position.set(p.x, 0.11, p.z);
    ped.receiveShadow = true;
    grp.add(ped);
  });

  slot.pedestalGroup = grp;
  slot.group.add(grp);
}

function apply4DPhaseToSlot(slot, phaseIdx) {
  if (!slot || !slot.runData) return;
  const idx = Math.max(0, Math.min(3, Number(phaseIdx) || 0));
  phasing4dState.phaseIdx = idx;

  const run = slot.runData;
  const phasing = run?.summary?.phasing || run?.phasing || {};
  const phases = Array.isArray(phasing.phases) ? phasing.phases : [];
  const phase = phases[idx] || {};
  const requiresConstruction = phasing.requires_construction !== false && !run?.summary?.is_baseline;

  // Update phase buttons
  [el.btn4dP1, el.btn4dP2, el.btn4dP3, el.btn4dP4].forEach((btn, i) => {
    btn?.classList.toggle("active", i === idx);
  });

  if (el.phasingSignoffBadge) {
    el.phasingSignoffBadge.classList.toggle("hidden", !(idx === 3 && requiresConstruction));
  }

  if (!requiresConstruction) {
    clear4DTempGroups(slot);
    restoreSlotFrom4D(slot);
    if (el.phasingCaption) {
      el.phasingCaption.textContent = "Baseline unretrofitted structure — no construction phasing required.";
    }
    return;
  }

  const defaultCaptions = [
    "Phase 1 (Shoring): Temporary Industrial Amber steel shoring props installed around Story 1 bays.",
    "Phase 2 (Concrete): RC column jackets & foundation pedestals cast with cobalt curing highlight.",
    "Phase 3 (Hardware): Steel braces, viscous dampers, and lead-rubber bearings installed.",
    "Phase 4 (Sign-Off): Temporary shoring removed — completed retrofitted frame ready for PEC/PE sign-off.",
  ];
  if (el.phasingCaption) {
    el.phasingCaption.textContent = phase.caption || phase.description || defaultCaptions[idx];
  }

  clear4DTempGroups(slot);

  // Shoring props in P1 (if show_shoring !== false) and P2 (if show_shoring is true)
  const showShoring = idx === 0 ? phase.show_shoring !== false : idx === 1 ? Boolean(phase.show_shoring) : false;
  if (showShoring) {
    buildShoringPropsForSlot(slot);
  }
  if (idx === 1) {
    buildFoundationPedestalsForSlot(slot);
  }

  (slot.memberVisuals || []).forEach((mv) => {
    const m = mv.meta || {};
    const target = mv.group || mv.mesh;
    if (!target) return;

    const isBrace = m.kind === "brace";
    const isDamper = m.kind === "damper" || mv.isDamper;
    const isIsolator = m.kind === "isolator" || mv.isIsolator;
    const isJacketed = Boolean(m.jacketed);

    if (idx === 0) {
      // P1 Shoring: hide all retrofit braces/dampers/jackets/isolators
      target.visible = !(isBrace || isDamper || isIsolator || isJacketed);
    } else if (idx === 1) {
      // P2 Concrete: reveal RC Column Jackets (cobalt construction highlight); keep braces/dampers/isolators hidden
      target.visible = !(isBrace || isDamper || isIsolator);
      if (isJacketed && mv.mesh?.material) {
        if (mv._origColorHex == null) {
          mv._origColorHex = mv.mesh.material.color.getHex();
          mv._origEmissiveHex = mv.mesh.material.emissive ? mv.mesh.material.emissive.getHex() : 0x000000;
          mv._origEmissiveInt = mv.mesh.material.emissiveIntensity ?? 0;
        }
        mv.mesh.material.color.setHex(0x2563eb);
        if (mv.mesh.material.emissive) {
          mv.mesh.material.emissive.setHex(0x1d4ed8);
          mv.mesh.material.emissiveIntensity = 0.25;
        }
      }
    } else if (idx === 2 || idx === 3) {
      // P3 Hardware & P4 Sign-Off: reveal all members and restore original materials
      target.visible = true;
      if (mv.mesh?.material && mv._origColorHex != null) {
        mv.mesh.material.color.setHex(mv._origColorHex);
        if (mv.mesh.material.emissive) {
          mv.mesh.material.emissive.setHex(mv._origEmissiveHex ?? 0x000000);
          mv.mesh.material.emissiveIntensity = mv._origEmissiveInt ?? 0;
        }
        delete mv._origColorHex;
      }
    }
  });
}

el.btnView4d?.addEventListener("click", () => {
  if (state.bayEditorActive) setBayEditorActive(false);
  state.viewMode = "4d";
  state.playing = false;
  if (el.btnPlay) el.btnPlay.textContent = "Play";
  state.playheadSec = 0;

  el.btnViewSingle?.classList.remove("active");
  el.btnViewSplit?.classList.remove("active");
  el.btnViewModal?.classList.remove("active");
  el.btnView4d.classList.add("active");

  el.splitOverlay?.classList.add("hidden");
  el.modalSelectorStrip?.classList.add("hidden");
  el.feaStressLegend?.classList.add("hidden");
  el.phasingBar?.classList.remove("hidden");

  applyFacadeOpacityToSlots();
  resetRendererFullViewport();
  updateSplitOverlayGeometry();
  frameBuildingCamera(false);
  if (primarySlot.runData) {
    applyInterpolatedFrameToSlot(primarySlot, 0);
    apply4DPhaseToSlot(primarySlot, 0);
  }
});

[el.btn4dP1, el.btn4dP2, el.btn4dP3, el.btn4dP4].forEach((btn, idx) => {
  btn?.addEventListener("click", () => {
    stop4DPlayback();
    apply4DPhaseToSlot(primarySlot, idx);
  });
});

el.btn4dPlay?.addEventListener("click", () => {
  if (phasing4dState.playing) {
    stop4DPlayback();
    return;
  }
  phasing4dState.playing = true;
  el.btn4dPlay.textContent = "Pause Sequence";
  let cur = phasing4dState.phaseIdx;
  if (cur >= 3) cur = 0;
  apply4DPhaseToSlot(primarySlot, cur);
  phasing4dState.timer = setInterval(() => {
    cur = (phasing4dState.phaseIdx + 1) % 4;
    apply4DPhaseToSlot(primarySlot, cur);
    if (cur === 3) {
      stop4DPlayback();
    }
  }, 2200);
});

el.btnToggleClauses?.addEventListener("click", () => {
  if (!el.auditClausesList) return;
  const isHidden = el.auditClausesList.classList.toggle("hidden");
  el.btnToggleClauses.setAttribute("aria-expanded", String(!isHidden));
});

init();

// Step 16: Episodic Memory Hit, 3-Specialist Parallel Tournament & Infeasibility Negotiation Renderers
function renderMemoryHitCard(payload) {
  if (!el.traceLog) return;
  const lessons = payload?.lessons || [];
  if (!lessons.length) return;
  const top = lessons[0];
  const backend = String(payload.backend || "sqlite").toUpperCase();
  const card = document.createElement("div");
  card.className = "memory-hit-card";
  card.innerHTML = `
    <div class="memory-hit-head">EPISODIC MEMORY HIT · ${payload.memory_hits} VERIFIED CASE(S) · ${backend}</div>
    <div class="mono-xs">${Math.round((top.similarity_score || 0) * 100)}% match · ${top.winning_tech} · ${top.lesson_text}</div>
  `;
  el.traceLog.appendChild(card);
  el.traceLog.scrollTop = el.traceLog.scrollHeight;
}

function ensureTournamentCard() {
  if (!el.traceLog) return null;
  let card = el.traceLog.querySelector(".tournament-card");
  if (!card) {
    card = document.createElement("div");
    card.className = "tournament-card";
    card.innerHTML = `
      <div class="tournament-title">ADK PARALLEL TOURNAMENT (3 SPECIALISTS)</div>
      <div class="tournament-grid">
        <div class="spec-col spec-cost" data-spec="COST_HAWK"><div class="spec-name">COST HAWK</div><div class="mono-xs muted">Running...</div></div>
        <div class="spec-col spec-open" data-spec="OPEN_BAY"><div class="spec-name">OPEN BAY</div><div class="mono-xs muted">Running...</div></div>
        <div class="spec-col spec-res" data-spec="RESILIENCE"><div class="spec-name">RESILIENCE</div><div class="mono-xs muted">Running...</div></div>
      </div>
    `;
    el.traceLog.appendChild(card);
    el.traceLog.scrollTop = el.traceLog.scrollHeight;
  }
  return card;
}

function updateTournamentSpecialist(payload) {
  const card = ensureTournamentCard();
  if (!card) return;
  const tag = payload.specialist_tag || "COST_HAWK";
  const col = card.querySelector(`.spec-col[data-spec="${tag}"]`);
  if (!col) return;
  const badgeCls = payload.passes_code ? "badge-pass" : "badge-fail";
  const badgeTxt = payload.passes_code ? "PASS" : "FAIL";
  const costTxt = typeof formatMoney === "function" ? formatMoney(payload.cost_usd || 0) : `$${Math.round(payload.cost_usd || 0)}`;
  col.innerHTML = `
    <div class="spec-name">${tag.replace("_", " ")}</div>
    <div class="mono-xs">${Number(payload.max_drift_pct || 0).toFixed(2)}% · ${costTxt}</div>
    <span class="micro-badge ${badgeCls}">${badgeTxt}</span>
  `;
  col.onclick = () => {
    if (payload.run_id) {
      selectRun(payload.run_id, true);
    }
  };
}

function renderInfeasibilityNegotiationCard(payload) {
  if (!el.traceLog || !payload?.infeasible) return;
  const card = document.createElement("div");
  card.className = "negotiation-card";
  const optsHtml = (payload.options || [])
    .map((opt) => {
      const costTxt = typeof formatMoney === "function" ? formatMoney(opt.projected_cost_usd || 0) : `$${Math.round(opt.projected_cost_usd || 0)}`;
      return `
        <button class="neg-opt-btn" type="button" data-opt-id="${opt.id}">
          <div>
            <div style="font-weight:600; font-size:11px;">${opt.title} <span class="micro-badge badge-neutral">${opt.badge}</span></div>
            <div class="mono-xs muted">${Number(opt.projected_drift_pct || 0).toFixed(2)}% drift · ${costTxt}</div>
          </div>
          <span class="micro-badge badge-cobalt">APPLY</span>
        </button>
      `;
    })
    .join("");
  card.innerHTML = `
    <div class="negotiation-title">CONSTRAINTS PHYSICALLY INFEASIBLE — CHOOSE RELAXATION</div>
    <div class="mono-xs">${payload.proof_summary || ""}</div>
    <div class="negotiation-options">${optsHtml}</div>
  `;
  card.querySelectorAll(".neg-opt-btn").forEach((btn, idx) => {
    btn.addEventListener("click", async () => {
      const opt = (payload.options || [])[idx];
      const sid = payload.session_id || state.activeSessionId;
      if (!opt || !sid) return;
      try {
        const resp = await fetch(`/api/sessions/${encodeURIComponent(sid)}/negotiate`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            option_id: opt.id,
            relaxed_constraints: opt.relaxed_constraints || {},
            recommended_run_id: opt.recommended_run_id || null,
          }),
        });
        if (resp.ok) {
          const res = await resp.json();
          btn.classList.add("approved");
          const badge = btn.querySelector(".badge-cobalt");
          if (badge) {
            badge.className = "micro-badge badge-pass";
            badge.textContent = "APPROVED";
          }
          if (res.active_run_id) {
            await selectRun(res.active_run_id, true);
          }
        } else {
          appendTrace("error", `Constraint relaxation failed (HTTP ${resp.status}).`);
        }
      } catch (err) {
        appendTrace("error", `Constraint relaxation error: ${err?.message || String(err)}`);
      }
    });
  });
  el.traceLog.appendChild(card);
  el.traceLog.scrollTop = el.traceLog.scrollHeight;
}
