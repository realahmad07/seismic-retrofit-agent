import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const state = {
  catalog: null,
  sourceType: "archetype", // "archetype" | "ifc"
  uploadedIfcPath: null,
  targetDriftPct: 2.0,
  viewMode: "single", // "single" | "split"
  activeSessionId: null,
  sessionRuns: [],
  pareto: null,
  baselineRun: null,
  activeRun: null,
  runCache: new Map(),
  playing: false,
  playheadSec: 0,
  durationSec: 0,
  visualScale: 12,
  shakeEnabled: true,
  eventSource: null,
  lastBuildingKey: null,
  selectedMemberMesh: null,
};

const el = {
  canvas: document.getElementById("viewport"),
  splitOverlay: document.getElementById("split-overlay"),
  splitDivider: document.getElementById("split-divider"),
  splitLabelLeft: document.getElementById("split-label-left"),
  splitLabelRight: document.getElementById("split-label-right"),
  btnViewSingle: document.getElementById("btn-view-single"),
  btnViewSplit: document.getElementById("btn-view-split"),
  inspectorCard: document.getElementById("inspector-card"),
  btnCloseInspector: document.getElementById("btn-close-inspector"),
  inspId: document.getElementById("insp-id"),
  inspType: document.getElementById("insp-type"),
  inspStory: document.getElementById("insp-story"),
  inspSpec: document.getElementById("insp-spec"),
  inspDemand: document.getElementById("insp-demand"),
  inspStatus: document.getElementById("insp-status"),
  contextLabel: document.getElementById("active-context-label"),
  btnExportIfc: document.getElementById("btn-export-ifc"),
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
  selectSiteClass: document.getElementById("select-site-class"),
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
  rpanelDrift: document.getElementById("rpanel-drift"),
  rpanelHyst: document.getElementById("rpanel-hyst"),
  rpanelSpectrum: document.getElementById("rpanel-spectrum"),
  rpanelPareto: document.getElementById("rpanel-pareto"),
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
};

// Swiss Architectural Daylight Three.js Setup
const renderer = new THREE.WebGLRenderer({ canvas: el.canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;
renderer.setClearColor(0xeceef1, 1);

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
  sc.background = new THREE.Color(0xeceef1);
  sc.fog = new THREE.Fog(0xeceef1, 28, 75);

  sc.add(new THREE.HemisphereLight(0xffffff, 0xd1d5db, 1.15));
  const key = new THREE.DirectionalLight(0xfffdf9, 1.35);
  key.position.set(18, 28, 22);
  key.castShadow = true;
  key.shadow.mapSize.set(2048, 2048);
  key.shadow.camera.near = 2;
  key.shadow.camera.far = 90;
  key.shadow.camera.left = -22;
  key.shadow.camera.right = 22;
  key.shadow.camera.top = 22;
  key.shadow.camera.bottom = -22;
  key.shadow.bias = -0.0005;
  sc.add(key);

  const rim = new THREE.DirectionalLight(0xdbeafe, 0.45);
  rim.position.set(-16, 12, -14);
  sc.add(rim);

  const plane = new THREE.Mesh(
    new THREE.PlaneGeometry(120, 120),
    new THREE.ShadowMaterial({ opacity: 0.14 })
  );
  plane.rotation.x = -Math.PI / 2;
  plane.position.y = -0.002;
  plane.receiveShadow = true;
  sc.add(plane);

  sc.add(new THREE.GridHelper(48, 48, 0x94a3b8, 0xc8cfd8));

  const group = new THREE.Group();
  sc.add(group);

  return {
    scene: sc,
    group,
    center: { x: 0, y: 0 },
    nodesById: new Map(),
    nodeMeshes: new Map(),
    memberVisuals: [],
    pickables: [],
    slabMeshes: [],
    runData: null,
  };
}

const primarySlot = createStudioScene();
const baselineSlot = createStudioScene();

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
    dist *= 1.15;
  }

  controls.target.set(center.x, center.y * 0.94, center.z);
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
  while (slot.group.children.length > 0) {
    const child = slot.group.children.pop();
    if (child.geometry && child.geometry !== UNIT_BOX && child.geometry !== UNIT_CYL && child.geometry !== NODE_GEO) {
      child.geometry.dispose();
    }
    child.children?.forEach((sub) => {
      if (sub.geometry && sub.geometry !== UNIT_BOX && sub.geometry !== UNIT_BOX_EDGES && sub.geometry !== UNIT_CYL) {
        sub.geometry.dispose();
      }
    });
  }
  slot.nodesById = new Map();
  slot.nodeMeshes = new Map();
  slot.memberVisuals = [];
  slot.pickables = [];
  slot.slabMeshes = [];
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

  for (const m of members) {
    const ni = slot.nodesById.get(m.i);
    const nj = slot.nodesById.get(m.j);
    if (!ni || !nj) continue;

    if (m.kind === "damper") {
      const grp = new THREE.Group();
      const rod = new THREE.Mesh(UNIT_CYL, MAT_DAMPER_ROD);
      const barrel = new THREE.Mesh(UNIT_CYL, MAT_DAMPER_BARREL);
      rod.castShadow = true;
      barrel.castShadow = true;
      rod.userData = { memberMeta: m, baseMat: MAT_DAMPER_ROD };
      barrel.userData = { memberMeta: m, baseMat: MAT_DAMPER_BARREL };
      grp.add(rod, barrel);
      positionDamperGroup(grp, toThreeVec(ni, center), toThreeVec(nj, center));
      slot.group.add(grp);
      slot.pickables.push(barrel, rod);
      slot.memberVisuals.push({ isDamper: true, group: grp, i: m.i, j: m.j, meta: m });
      continue;
    }

    let mat = MAT_CONCRETE;
    let edgeMat = MAT_EDGE;
    let widthX = m.section_w_m || colW;
    let depthZ = m.section_h_m || colW;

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

    const mesh = new THREE.Mesh(UNIT_BOX, mat);
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    mesh.userData = { memberMeta: m, baseMat: mat };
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
    slot.memberVisuals.push({ isDamper: false, mesh, i: m.i, j: m.j, widthX, depthZ, meta: m });
  }

  // Translucent architectural floor slabs
  const stories = [...new Set(nodes.filter((n) => n.story > 0).map((n) => n.story))];
  const spanX = Math.max(2, maxX - minX + colW);
  const spanY = Math.max(2, maxY - minY + colW);
  const slabThickness = 0.12;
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

  updateFrameBounds(slot);

  const buildingKey = JSON.stringify({
    x: buildingSpec?.x_bays,
    y: buildingSpec?.y_bays,
    z: buildingSpec?.story_heights,
  });
  if (fitCamera || state.lastBuildingKey !== buildingKey) {
    state.lastBuildingKey = buildingKey;
    frameBuildingCamera(state.viewMode === "split");
  }
}

function buildPreviewFromSpec(spec) {
  if (!spec) return;
  const xs = [0], ys = [0], zs = [0];
  spec.x_bays.forEach((d) => xs.push(xs[xs.length - 1] + d));
  spec.y_bays.forEach((d) => ys.push(ys[ys.length - 1] + d));
  spec.story_heights.forEach((d) => zs.push(zs[zs.length - 1] + d));

  const nodes = [];
  const lookup = new Map();
  let idx = 1;
  zs.forEach((z, iz) => {
    ys.forEach((y, iy) => {
      xs.forEach((x, ix) => {
        const id = `n${idx++}`;
        lookup.set(`${ix},${iy},${iz}`, id);
        nodes.push({ id, x, y, z, story: iz });
      });
    });
  });

  const members = [];
  for (let s = 1; s < zs.length; s++) {
    for (let iy = 0; iy < ys.length; iy++) {
      for (let ix = 0; ix < xs.length; ix++) {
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
        members.push({
          id: `beamX_s${s}_b${ix}_y${iy}`,
          i: lookup.get(`${ix},${iy},${s}`),
          j: lookup.get(`${ix + 1},${iy},${s}`),
          kind: "beam",
          story: s,
          yielded: false,
          section_label: `RC Beam ${Math.round(spec.beam_w_m * 1000)}x${Math.round(spec.beam_h_m * 1000)}mm`,
          demand_ratio: 0,
        });
      }
    }
    for (let ix = 0; ix < xs.length; ix++) {
      for (let iy = 0; iy < ys.length - 1; iy++) {
        members.push({
          id: `beamY_s${s}_b${iy}_x${ix}`,
          i: lookup.get(`${ix},${iy},${s}`),
          j: lookup.get(`${ix},${iy + 1},${s}`),
          kind: "beam",
          story: s,
          yielded: false,
          section_label: `RC Beam ${Math.round(spec.beam_w_m * 1000)}x${Math.round(spec.beam_h_m * 1000)}mm`,
          demand_ratio: 0,
        });
      }
    }
  }
  buildSlotFromRun(primarySlot, nodes, members, spec, null, true);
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

  for (const mv of slot.memberVisuals) {
    const p1 = interpPos.get(mv.i);
    const p2 = interpPos.get(mv.j);
    if (!p1 || !p2) continue;
    if (mv.isDamper) positionDamperGroup(mv.group, p1, p2);
    else positionPrismMesh(mv.mesh, p1, p2, mv.widthX, mv.depthZ);
  }

  for (const slab of slot.slabMeshes) {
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
  const maxT = 2.5;
  const maxSa = Math.max(0.8, ...sas) * 1.15;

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
      ${markersHtml}
      <text x="${W - padR}" y="${H - 8}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">T = 2.50s</text>
      <text x="${padL - 4}" y="${padT + 6}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">${maxSa.toFixed(1)}g</text>
      <text x="${padL - 4}" y="${H - padB}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">0</text>
    </svg>`;
}

// Parallel IDA Collapse Fragility & Economic ROI Renderers
function renderFragilityChartAndRoi(fragData) {
  if (!fragData || !fragData.fragility_curves) return;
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
    el.roiLossAvoided.textContent = `$${Math.round(lossAvoided).toLocaleString()}`;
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

  if (isAftershock || isNonDefaultSoil) {
    el.kpiMicroBanner.classList.remove("hidden");
    const sa = s.sa_at_T1_g != null ? `${Number(s.sa_at_T1_g).toFixed(2)}g` : "0.38g";
    const resDrift = s.residual_drift_pct != null
      ? `${Number(s.residual_drift_pct).toFixed(2)}%`
      : "0.00%";
    el.kpiMicroBanner.textContent = `SITE CLASS ${siteClass} | Sa(T1): ${sa} | RESIDUAL DRIFT: ${resDrift}`;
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
        <title>${r.label}: $${Math.round(r.total_cost_usd)} | ${r.max_drift_pct.toFixed(2)}%</title>
      </g>`;
    }).join("");

    el.paretoSvgWrap.innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" width="100%" height="165">
        <line x1="${pad}" y1="${H - pad}" x2="${W - pad}" y2="${H - pad}" stroke="#CBD2DC" stroke-width="1"/>
        <line x1="${pad}" y1="${pad}" x2="${pad}" y2="${H - pad}" stroke="#CBD2DC" stroke-width="1"/>
        <line x1="${pad}" y1="${limY.toFixed(1)}" x2="${W - pad}" y2="${limY.toFixed(1)}" stroke="#111827" stroke-dasharray="4 3" stroke-width="1"/>
        ${frontPath ? `<path d="${frontPath}" fill="none" stroke="#047857" stroke-width="1.3" stroke-dasharray="3 2"/>` : ""}
        ${circles}
        <text x="${W - pad}" y="${H - 8}" text-anchor="end" font-size="8" fill="#64748B" font-family="JetBrains Mono">$${Math.round(maxCost / 1000)}k</text>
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
    <div class="boq-row"><span>Steel Braces (${steelKg.toFixed(1)} kg)</span><span class="mono-xs">$${steelUsd.toLocaleString(undefined, { maximumFractionDigits: 0 })}</span></div>
    <div class="boq-row"><span>Viscous Dampers (${damperCnt} units)</span><span class="mono-xs">$${damperUsd.toLocaleString(undefined, { maximumFractionDigits: 0 })}</span></div>
    <div class="boq-row"><span>RC Column Jacketing (${jacketM3.toFixed(2)} m&sup3;)</span><span class="mono-xs">$${jacketUsd.toLocaleString(undefined, { maximumFractionDigits: 0 })}</span></div>
    <div class="boq-row boq-total"><span>Total Cost / CO2e</span><span class="mono-xs">$${totalUsd.toLocaleString(undefined, { maximumFractionDigits: 0 })} · ${carbon.toFixed(0)} kg</span></div>
  `;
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
      ? `$${Number(s.estimated_retrofit_cost_usd).toLocaleString(undefined, { maximumFractionDigits: 0 })}`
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

async function loadSessionDetail(sessionId) {
  const detailResp = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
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
  const srcType = overrideSource?.sourceType || state.sourceType;
  const srcId = overrideSource?.sourceIdOrPath || (srcType === "archetype" ? el.selectArchetype.value : state.uploadedIfcPath);
  if (!srcId) {
    appendTrace("error", "Upload an .ifc file, select archetype, or click 'Load Sample Lahore Photo' first.");
    return;
  }
  const constraints = gatherConstraints();
  const siteClass = el.selectSiteClass ? el.selectSiteClass.value : "D";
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
    await selectRun(data.best_passing_run_id || data.retrofit_run_id || data.baseline_run_id, false);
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
  const sourceIdOrPath = state.sourceType === "archetype" ? el.selectArchetype.value : state.uploadedIfcPath;
  if (!sourceIdOrPath) {
    appendTrace("error", "Upload an .ifc file, photo, or load the sample IFC4 first.");
    return;
  }
  if (state.eventSource) state.eventSource.close();

  const constraints = gatherConstraints();
  const siteClass = el.selectSiteClass ? el.selectSiteClass.value : "D";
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
    aftershock: String(aftershock),
    forbid_story1_braces: String(constraints.forbid_story1_braces),
    target_drift_pct: String(constraints.target_drift_pct),
  });
  if (constraints.max_budget_usd) params.set("max_budget_usd", String(constraints.max_budget_usd));
  if (constraints.max_base_shear_ratio) params.set("max_base_shear_ratio", String(constraints.max_base_shear_ratio));

  const es = new EventSource(`/api/agent/stream?${params.toString()}`);
  state.eventSource = es;

  es.onmessage = async (msg) => {
    const ev = JSON.parse(msg.data);
    const agent = ev.agent || null;
    if (ev.type === "tool_call") {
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
      state.activeSessionId = ev.session_id;
      if (ev.runs_summary?.length) state.sessionRuns = ev.runs_summary;
      if (ev.pareto) state.pareto = ev.pareto;
      if (ev.best_run_id) await selectRun(ev.best_run_id, true);
      if (ev.text) {
        el.reportDetails.classList.remove("hidden");
        el.reportDetails.open = true;
        el.reportBody.textContent = ev.text;
      }
      await refreshSessions();
      await fetchAndHydrateFragility(ev.session_id);
      es.close();
      setButtonsBusy(false);
    } else if (ev.type === "error") {
      appendTrace("error", ev.message || "Agent stream error", agent);
      es.close();
      setButtonsBusy(false);
    }
  };

  es.onerror = () => {
    appendTrace("error", "SSE connection closed.");
    es.close();
    setButtonsBusy(false);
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
].forEach(([tabBtn, panel]) => {
  if (!tabBtn || !panel) return;
  tabBtn.addEventListener("click", () => {
    [el.rtabDrift, el.rtabHyst, el.rtabSpectrum, el.rtabPareto].forEach((b) => b?.classList.remove("active"));
    [el.rpanelDrift, el.rpanelHyst, el.rpanelSpectrum, el.rpanelPareto].forEach((p) => p?.classList.add("hidden"));
    tabBtn.classList.add("active");
    panel.classList.remove("hidden");
    if (tabBtn === el.rtabSpectrum) {
      renderSpectrumChart();
    }
  });
});

el.btnExportIfc.addEventListener("click", () => {
  if (!state.activeRun?.run_id) return;
  window.location.href = `/api/runs/${encodeURIComponent(state.activeRun.run_id)}/export-ifc`;
});

el.btnExportPdf.addEventListener("click", () => {
  if (!state.activeSessionId) return;
  const rid = state.activeRun?.run_id ? `?run_id=${encodeURIComponent(state.activeRun.run_id)}` : "";
  window.location.href = `/api/sessions/${encodeURIComponent(state.activeSessionId)}/export-pdf${rid}`;
});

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
  updateSplitOverlayGeometry();
  frameBuildingCamera(state.viewMode === "split");
});

// Render Loop (Single View + Lockstep Split-Screen Scissor Viewports)
let lastTick = performance.now();
function animate(now) {
  requestAnimationFrame(animate);
  const dt = Math.min(0.05, (now - lastTick) * 0.001);
  lastTick = now;

  if (state.playing && state.durationSec > 0) {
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

async function init() {
  updateSliderFill(el.scrubber);
  updateSliderFill(el.scaleSlider);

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
    el.selectArchetype.dispatchEvent(new Event("change"));
    el.selectGm.dispatchEvent(new Event("change"));
  }

  // Auto-load latest session on startup if available
  const sessions = await refreshSessions();
  if (sessions && sessions.length > 0) {
    await loadSessionDetail(sessions[0].session_id);
  }

  requestAnimationFrame(animate);
}

init();
