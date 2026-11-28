import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const state = {
  catalog: null,
  sourceType: "archetype",
  uploadedIfcPath: null,
  activeSessionId: null,
  sessionRuns: [],
  activeRun: null,
  runCache: new Map(),
  playing: false,
  playheadSec: 0,
  durationSec: 0,
  visualScale: 12,
  eventSource: null,
  lastBuildingKey: null,
};

// DOM references
const el = {
  canvas: document.getElementById("viewport"),
  contextLabel: document.getElementById("active-context-label"),
  badgeSolver: document.getElementById("badge-solver"),
  badgeDb: document.getElementById("badge-db"),
  badgeGemini: document.getElementById("badge-gemini"),
  tabArchetype: document.getElementById("tab-archetype"),
  tabIfc: document.getElementById("tab-ifc"),
  panelArchetype: document.getElementById("panel-archetype"),
  panelIfc: document.getElementById("panel-ifc"),
  selectArchetype: document.getElementById("select-archetype"),
  archetypeMeta: document.getElementById("archetype-meta"),
  ifcDropzone: document.getElementById("ifc-dropzone"),
  ifcFileInput: document.getElementById("ifc-file-input"),
  btnSampleIfc: document.getElementById("btn-sample-ifc"),
  ifcBadges: document.getElementById("ifc-badges"),
  selectGm: document.getElementById("select-gm"),
  gmMeta: document.getElementById("gm-meta"),
  btnLaunchAgent: document.getElementById("btn-launch-agent"),
  btnQuickCompare: document.getElementById("btn-quick-compare"),
  runProgress: document.getElementById("run-progress"),
  sessionsList: document.getElementById("sessions-list"),
  btnRefreshSessions: document.getElementById("btn-refresh-sessions"),
  statusPill: document.getElementById("status-pill"),
  mT1: document.getElementById("m-t1"),
  mDrift: document.getElementById("m-drift"),
  mHinges: document.getElementById("m-hinges"),
  mSteel: document.getElementById("m-steel"),
  mCost: document.getElementById("m-cost"),
  driftChart: document.getElementById("drift-chart"),
  traceCount: document.getElementById("trace-count"),
  traceLog: document.getElementById("trace-log"),
  reportDetails: document.getElementById("report-details"),
  reportBody: document.getElementById("report-body"),
  compareBar: document.getElementById("compare-bar"),
  btnPlay: document.getElementById("btn-play"),
  scrubber: document.getElementById("scrubber"),
  timeReadout: document.getElementById("time-readout"),
  scaleSlider: document.getElementById("scale-slider"),
  scaleVal: document.getElementById("scale-val"),
  shakeFill: document.getElementById("shake-fill"),
};

// Three.js Scene Setup
const renderer = new THREE.WebGLRenderer({ canvas: el.canvas, antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(45, window.innerWidth / window.innerHeight, 0.1, 300);
camera.position.set(16, 12, 18);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.07;
controls.target.set(0, 5, 0);

scene.add(new THREE.AmbientLight(0xcbd5e1, 0.85));
const keyLight = new THREE.DirectionalLight(0xffffff, 1.35);
keyLight.position.set(18, 28, 16);
scene.add(keyLight);
const rimLight = new THREE.DirectionalLight(0x00e5ff, 0.45);
rimLight.position.set(-16, 12, -14);
scene.add(rimLight);

const gridHelper = new THREE.GridHelper(36, 36, 0x334155, 0x1e293b);
scene.add(gridHelper);

const buildingGroup = new THREE.Group();
scene.add(buildingGroup);

const UP_AXIS = new THREE.Vector3(0, 1, 0);
const UNIT_CYL = new THREE.CylinderGeometry(1, 1, 1, 10);
const NODE_GEO = new THREE.SphereGeometry(0.11, 10, 10);

const MAT_SAFE = new THREE.MeshStandardMaterial({ color: 0x64748b, roughness: 0.45, metalness: 0.35 });
const MAT_NODE = new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.35, metalness: 0.4 });
const MAT_YIELDED = new THREE.MeshStandardMaterial({
  color: 0xff3b5c,
  emissive: 0xff1e42,
  emissiveIntensity: 0.65,
  roughness: 0.3,
});
const MAT_BRACE = new THREE.MeshStandardMaterial({
  color: 0x00e5ff,
  emissive: 0x00b8d4,
  emissiveIntensity: 0.75,
  roughness: 0.2,
  metalness: 0.6,
});
const MAT_SLAB = new THREE.MeshPhysicalMaterial({
  color: 0x1e293b,
  transparent: true,
  opacity: 0.24,
  roughness: 0.2,
  side: THREE.DoubleSide,
  depthWrite: false,
});

let sceneModel = {
  center: { x: 0, y: 0 },
  nodesById: new Map(),
  nodeMeshes: new Map(),
  memberVisuals: [],
  slabMeshes: [],
};

function clearBuildingGroup() {
  while (buildingGroup.children.length > 0) {
    const child = buildingGroup.children.pop();
    if (child.geometry && child.geometry !== UNIT_CYL && child.geometry !== NODE_GEO) {
      child.geometry.dispose();
    }
  }
  sceneModel = {
    center: { x: 0, y: 0 },
    nodesById: new Map(),
    nodeMeshes: new Map(),
    memberVisuals: [],
    slabMeshes: [],
  };
}

function toThreeVec(node, center, disp = [0, 0, 0], scale = 1) {
  return new THREE.Vector3(
    node.x - center.x + disp[0] * scale,
    node.z + disp[2] * scale,
    node.y - center.y + disp[1] * scale
  );
}

function positionMemberMesh(mesh, p1, p2, radius) {
  const dir = new THREE.Vector3().subVectors(p2, p1);
  const len = dir.length();
  if (len < 1e-6) return;
  mesh.position.copy(p1).addScaledVector(dir, 0.5);
  mesh.scale.set(radius, len, radius);
  mesh.quaternion.setFromUnitVectors(UP_AXIS, dir.normalize());
}

function buildSceneFromTelemetry(nodes, members, buildingSpec, preserveCamera = false) {
  clearBuildingGroup();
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
  sceneModel.center = center;

  for (const n of nodes) {
    sceneModel.nodesById.set(n.id, n);
    const mesh = new THREE.Mesh(NODE_GEO, MAT_NODE);
    mesh.position.copy(toThreeVec(n, center));
    buildingGroup.add(mesh);
    sceneModel.nodeMeshes.set(n.id, mesh);
  }

  for (const m of members) {
    const ni = sceneModel.nodesById.get(m.i);
    const nj = sceneModel.nodesById.get(m.j);
    if (!ni || !nj) continue;
    let mat = MAT_SAFE;
    let radius = 0.13;
    if (m.kind === "brace") {
      mat = MAT_BRACE;
      radius = 0.065;
    } else if (m.yielded) {
      mat = MAT_YIELDED;
      radius = m.kind === "column" ? 0.16 : 0.13;
    } else if (m.kind === "beam") {
      radius = 0.11;
    }
    const mesh = new THREE.Mesh(UNIT_CYL, mat);
    positionMemberMesh(mesh, toThreeVec(ni, center), toThreeVec(nj, center), radius);
    buildingGroup.add(mesh);
    sceneModel.memberVisuals.push({ mesh, i: m.i, j: m.j, radius, kind: m.kind, yielded: !!m.yielded });
  }

  // Translucent floor slabs per upper story
  const stories = [...new Set(nodes.filter((n) => n.story > 0).map((n) => n.story))];
  const spanX = Math.max(2, maxX - minX + 0.6);
  const spanY = Math.max(2, maxY - minY + 0.6);
  for (const s of stories) {
    const storyNodes = nodes.filter((n) => n.story === s);
    const zVal = storyNodes[0]?.z || 0;
    const geo = new THREE.PlaneGeometry(spanX, spanY);
    geo.rotateX(-Math.PI / 2);
    const slab = new THREE.Mesh(geo, MAT_SLAB);
    slab.position.set(0, zVal, 0);
    buildingGroup.add(slab);
    sceneModel.slabMeshes.push({ mesh: slab, story: s, baseZ: zVal, nodeIds: storyNodes.map((n) => n.id) });
  }

  const buildingKey = JSON.stringify({
    x: buildingSpec?.x_bays,
    y: buildingSpec?.y_bays,
    z: buildingSpec?.story_heights,
  });
  if (!preserveCamera || state.lastBuildingKey !== buildingKey) {
    state.lastBuildingKey = buildingKey;
    const radius = Math.max(spanX, spanY, maxZ) * 1.45;
    camera.position.set(radius * 0.95, maxZ * 0.72 + 2.5, radius * 1.05);
    controls.target.set(0, maxZ * 0.48, 0);
    controls.update();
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
        members.push({ id: `c_${s}_${ix}_${iy}`, i: lookup.get(`${ix},${iy},${s - 1}`), j: lookup.get(`${ix},${iy},${s}`), kind: "column", story: s, yielded: false });
      }
    }
    for (let iy = 0; iy < ys.length; iy++) {
      for (let ix = 0; ix < xs.length - 1; ix++) {
        members.push({ id: `bx_${s}_${ix}_${iy}`, i: lookup.get(`${ix},${iy},${s}`), j: lookup.get(`${ix + 1},${iy},${s}`), kind: "beam", story: s, yielded: false });
      }
    }
    for (let ix = 0; ix < xs.length; ix++) {
      for (let iy = 0; iy < ys.length - 1; iy++) {
        members.push({ id: `by_${s}_${iy}_${ix}`, i: lookup.get(`${ix},${iy},${s}`), j: lookup.get(`${ix},${iy + 1},${s}`), kind: "beam", story: s, yielded: false });
      }
    }
  }
  buildSceneFromTelemetry(nodes, members, spec, false);
}

function applyInterpolatedFrame(tSec, pulseClock = 0) {
  const frames = state.activeRun?.telemetry?.frames;
  if (!frames || !frames.length) return;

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
  const scale = state.visualScale;

  const interpPos = new Map();
  for (const [id, node] of sceneModel.nodesById.entries()) {
    const d0 = f0.disp[id] || [0, 0, 0];
    const d1 = f1.disp[id] || d0;
    const disp = [
      d0[0] + (d1[0] - d0[0]) * alpha,
      d0[1] + (d1[1] - d0[1]) * alpha,
      d0[2] + (d1[2] - d0[2]) * alpha,
    ];
    const p = toThreeVec(node, sceneModel.center, disp, scale);
    interpPos.set(id, p);
    const nm = sceneModel.nodeMeshes.get(id);
    if (nm) nm.position.copy(p);
  }

  for (const mv of sceneModel.memberVisuals) {
    const p1 = interpPos.get(mv.i);
    const p2 = interpPos.get(mv.j);
    if (p1 && p2) positionMemberMesh(mv.mesh, p1, p2, mv.radius);
  }

  for (const slab of sceneModel.slabMeshes) {
    let sx = 0, sz = 0, sy = 0, count = 0;
    for (const nid of slab.nodeIds) {
      const n = sceneModel.nodesById.get(nid);
      const p = interpPos.get(nid);
      if (n && p) {
        sx += p.x - (n.x - sceneModel.center.x);
        sz += p.z - (n.y - sceneModel.center.y);
        sy += p.y;
        count++;
      }
    }
    if (count > 0) {
      slab.mesh.position.set(sx / count, sy / count, sz / count);
    }
  }

  MAT_YIELDED.emissiveIntensity = 0.45 + 0.55 * (0.5 + 0.5 * Math.sin(pulseClock * 8.0));

  const instantDrift = f0.max_story_drift_pct + (f1.max_story_drift_pct - f0.max_story_drift_pct) * alpha;
  const pctFill = Math.min(100, (instantDrift / 3.0) * 100);
  el.shakeFill.style.width = `${pctFill.toFixed(1)}%`;
}

// UI Update Helpers
function renderMetricsAndChart(run) {
  const s = run?.summary || {};
  const passes = s.passes_code === true;
  el.statusPill.textContent = passes ? "PASS BCP-2021" : "FAIL BCP-2021";
  el.statusPill.className = `status-pill ${passes ? "status-pass" : "status-fail"}`;

  el.mT1.textContent = s.T1_sec != null ? `${Number(s.T1_sec).toFixed(2)}s` : "—";
  el.mDrift.textContent = s.max_drift_pct != null ? `${Number(s.max_drift_pct).toFixed(2)}%` : "—";
  el.mHinges.textContent = s.plastic_hinges_total != null ? `${s.plastic_hinges_total}` : "—";
  el.mSteel.textContent = s.retrofit_steel_mass_kg != null ? `${Number(s.retrofit_steel_mass_kg).toFixed(0)}kg` : "—";
  el.mCost.textContent = s.estimated_retrofit_cost_usd != null ? `$${Number(s.estimated_retrofit_cost_usd).toLocaleString(undefined, { maximumFractionDigits: 0 })}` : "—";

  const drifts = s.story_drifts_pct || {};
  const entries = Object.entries(drifts).sort((a, b) => Number(a[0]) - Number(b[0]));
  if (!entries.length) {
    el.driftChart.innerHTML = `<div class="empty-hint">No story drift data.</div>`;
    return;
  }
  const axisMax = Math.max(3.0, ...entries.map(([, v]) => Number(v) * 1.15));
  const limitPctLeft = (2.0 / axisMax) * 100;

  let html = "";
  for (const [story, valRaw] of entries) {
    const val = Number(valRaw);
    const widthPct = Math.min(100, (val / axisMax) * 100);
    const cls = val <= 2.0 ? "drift-safe" : "drift-danger";
    html += `
      <div class="drift-row">
        <span class="mono-xs">S${story}</span>
        <div class="drift-track">
          <div class="drift-fill ${cls}" style="width:${widthPct.toFixed(1)}%"></div>
          <div class="drift-threshold-line" style="left:${limitPctLeft.toFixed(1)}%"></div>
        </div>
        <span class="mono-xs" style="text-align:right;color:${val <= 2.0 ? "#10b981" : "#ff3b5c"}">${val.toFixed(2)}%</span>
      </div>`;
  }
  el.driftChart.innerHTML = html;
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

async function selectRun(runId, preserveCamera = true) {
  let fullRun = state.runCache.get(runId);
  if (!fullRun) {
    const resp = await fetch(`/api/runs/${encodeURIComponent(runId)}`);
    if (!resp.ok) return;
    fullRun = await resp.json();
    state.runCache.set(runId, fullRun);
  }
  state.activeRun = fullRun;
  const frames = fullRun.telemetry?.frames || [];
  state.durationSec = frames.length ? frames[frames.length - 1].t : 0;
  state.playheadSec = 0;
  state.playing = frames.length > 1;

  buildSceneFromTelemetry(
    fullRun.telemetry?.nodes || [],
    fullRun.telemetry?.members || [],
    fullRun.building_spec,
    preserveCamera
  );
  applyInterpolatedFrame(0, 0);
  renderMetricsAndChart(fullRun);

  const bestPass = state.sessionRuns.find((r) => r.summary?.passes_code)
    ? state.sessionRuns
        .filter((r) => r.summary?.passes_code)
        .sort((a, b) => a.summary.estimated_retrofit_cost_usd - b.summary.estimated_retrofit_cost_usd)[0]?.run_id
    : null;
  renderCompareBar(bestPass);

  el.btnPlay.disabled = frames.length <= 1;
  el.scrubber.disabled = frames.length <= 1;
  el.btnPlay.textContent = state.playing ? "Pause" : "Play";
  updateTimeReadout();
}

function updateTimeReadout() {
  el.timeReadout.textContent = `${state.playheadSec.toFixed(2)}s / ${state.durationSec.toFixed(2)}s`;
  if (state.durationSec > 0) {
    el.scrubber.value = String(Math.round((state.playheadSec / state.durationSec) * 1000));
  } else {
    el.scrubber.value = "0";
  }
}

function appendTrace(kind, text) {
  if (el.traceLog.querySelector(".empty-hint")) {
    el.traceLog.innerHTML = "";
  }
  const div = document.createElement("div");
  div.className = `trace-entry ${kind}`;
  div.textContent = text;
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

async function refreshSessions() {
  const resp = await fetch("/api/sessions");
  if (!resp.ok) return;
  const data = await resp.json();
  el.sessionsList.innerHTML = "";
  if (!data.sessions.length) {
    el.sessionsList.innerHTML = `<div class="empty-hint">No saved audit sessions yet.</div>`;
    return;
  }
  for (const s of data.sessions) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "session-item";
    const statusCls = s.passes_code ? "chip-ok" : "chip-warn";
    const statusTxt = s.passes_code ? "PASS" : "FAIL";
    btn.innerHTML = `
      <div class="session-row">
        <span class="mono-xs">${s.archetype_id}</span>
        <span class="chip ${statusCls}">${statusTxt}</span>
      </div>
      <div class="session-row muted mono-xs" style="margin-top:4px;">
        <span>${s.ground_motion_id}</span>
        <span>${s.best_drift_pct != null ? `${Number(s.best_drift_pct).toFixed(2)}%` : "—"} · ${s.run_count} runs</span>
      </div>`;
    btn.addEventListener("click", async () => {
      const detailResp = await fetch(`/api/sessions/${encodeURIComponent(s.session_id)}`);
      if (!detailResp.ok) return;
      const detail = await detailResp.json();
      state.activeSessionId = detail.session_id;
      state.sessionRuns = detail.runs || [];
      if (detail.runs?.length) {
        const targetRun = detail.best_passing_run_id || detail.runs[0].run_id;
        await selectRun(targetRun, false);
      }
    });
    el.sessionsList.appendChild(btn);
  }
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
  const sfCls = sf < 1.0 ? "chip-warn" : "chip-ok";
  el.ifcBadges.innerHTML = `
    <span class="chip chip-ok">${meta.ifc_schema}</span>
    <span class="chip chip-neutral">${spec.story_heights.length} Stories</span>
    <span class="chip chip-neutral">${meta.column_count} Cols / ${meta.beam_count} Beams</span>
    <span class="chip ${sfCls}">Soft-Story ${sf}</span>
  `;
}

async function loadSampleIfc() {
  state.uploadedIfcPath = "samples/lahore_plaza_3f.ifc";
  const resp = await fetch("/api/simulate/quick", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source_type: "ifc",
      source_id_or_path: state.uploadedIfcPath,
      ground_motion_id: el.selectGm.value,
    }),
  });
  if (!resp.ok) return;
  const data = await resp.json();
  const spec = data.building_spec;
  renderIfcBadges(
    { ifc_schema: "IFC4", column_count: 18, beam_count: 21, detected_soft_story_factor: spec.soft_story_factor },
    spec
  );
  state.activeSessionId = data.session_id;
  state.sessionRuns = data.runs;
  await selectRun(data.baseline_run_id, false);
  await refreshSessions();
  appendTrace("tool-result", `Loaded sample IFC4 (${spec.x_bays.length}x${spec.y_bays.length} bays, soft_story=${spec.soft_story_factor}) & ran Quick Compare.`);
}

async function runQuickCompare() {
  const sourceIdOrPath = state.sourceType === "archetype" ? el.selectArchetype.value : state.uploadedIfcPath;
  if (!sourceIdOrPath) {
    appendTrace("error", "Upload an .ifc file or click 'Load Sample Lahore IFC4' first.");
    return;
  }
  setButtonsBusy(true, "Running OpenSeesPy baseline + retrofit...");
  el.traceLog.innerHTML = "";
  el.reportDetails.classList.add("hidden");
  appendTrace("tool-call", `POST /api/simulate/quick (${state.sourceType}: ${sourceIdOrPath})`);

  try {
    const resp = await fetch("/api/simulate/quick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_type: state.sourceType,
        source_id_or_path: sourceIdOrPath,
        ground_motion_id: el.selectGm.value,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      appendTrace("error", data.detail || "Quick simulation failed.");
      return;
    }
    state.activeSessionId = data.session_id;
    state.sessionRuns = data.runs;
    for (const r of data.runs) {
      appendTrace(
        "tool-result",
        `${r.label}: drift=${r.summary.max_drift_pct.toFixed(2)}% | cost=$${r.summary.estimated_retrofit_cost_usd.toLocaleString()} | passes=${r.summary.passes_code}`
      );
    }
    await selectRun(data.best_passing_run_id || data.baseline_run_id, false);
    await refreshSessions();
  } catch (err) {
    appendTrace("error", String(err));
  } finally {
    setButtonsBusy(false);
  }
}

function launchAutonomousAgent() {
  const sourceIdOrPath = state.sourceType === "archetype" ? el.selectArchetype.value : state.uploadedIfcPath;
  if (!sourceIdOrPath) {
    appendTrace("error", "Upload an .ifc file or load the sample IFC4 first.");
    return;
  }
  if (state.eventSource) state.eventSource.close();

  el.traceLog.innerHTML = "";
  el.reportDetails.classList.add("hidden");
  state.sessionRuns = [];
  renderCompareBar(null);
  setButtonsBusy(true, "Streaming Google ADK agent...");

  const params = new URLSearchParams({
    source_type: state.sourceType,
    source_id_or_path: sourceIdOrPath,
    ground_motion_id: el.selectGm.value,
  });
  const es = new EventSource(`/api/agent/stream?${params.toString()}`);
  state.eventSource = es;

  es.onmessage = async (msg) => {
    const ev = JSON.parse(msg.data);
    if (ev.type === "tool_call") {
      appendTrace("tool-call", `CALL ${ev.name}(${JSON.stringify(ev.args)})`);
    } else if (ev.type === "tool_result") {
      const res = ev.result || {};
      if (res.max_drift_pct != null) {
        const warn = res.hinge_migration_warning ? " [HINGE MIGRATION WARNING]" : "";
        appendTrace(
          res.hinge_migration_warning ? "warning" : "tool-result",
          `RESULT ${ev.name}: drift=${res.max_drift_pct}% | cost=$${res.estimated_retrofit_cost_usd ?? 0} | pass=${res.passes_code}${warn}`
        );
      } else {
        appendTrace("tool-result", `RESULT ${ev.name}: ${res.error ? `ERR ${res.error}` : "OK"}`);
      }
      if (ev.run_id) {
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
      appendTrace("agent-thought", ev.text);
    } else if (ev.type === "final_report") {
      state.activeSessionId = ev.session_id;
      if (ev.runs_summary?.length) state.sessionRuns = ev.runs_summary;
      if (ev.best_run_id) await selectRun(ev.best_run_id, true);
      if (ev.text) {
        el.reportDetails.classList.remove("hidden");
        el.reportDetails.open = true;
        el.reportBody.textContent = ev.text;
      }
      await refreshSessions();
      es.close();
      setButtonsBusy(false);
    } else if (ev.type === "error") {
      appendTrace("error", ev.message || "Agent stream error");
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

// Event Listeners
el.tabArchetype.addEventListener("click", () => {
  state.sourceType = "archetype";
  el.tabArchetype.classList.add("active");
  el.tabIfc.classList.remove("active");
  el.panelArchetype.classList.remove("hidden");
  el.panelIfc.classList.add("hidden");
  const spec = state.catalog?.archetypes.find((a) => a.id === el.selectArchetype.value);
  buildPreviewFromSpec(spec);
  updateActiveContextLabel();
});

el.tabIfc.addEventListener("click", () => {
  state.sourceType = "ifc";
  el.tabIfc.classList.add("active");
  el.tabArchetype.classList.remove("active");
  el.panelIfc.classList.remove("hidden");
  el.panelArchetype.classList.add("hidden");
  updateActiveContextLabel();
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
  if (gm) {
    el.gmMeta.textContent = `PGA ${gm.pga_g}g · f0 ${gm.dominant_freq_hz} Hz · ${gm.duration_s}s`;
  }
  updateActiveContextLabel();
});

el.ifcDropzone.addEventListener("click", () => el.ifcFileInput.click());
el.ifcFileInput.addEventListener("change", (e) => {
  const f = e.target.files?.[0];
  if (f) uploadIfcFile(f);
});
el.ifcDropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  el.ifcDropzone.classList.add("dragover");
});
el.ifcDropzone.addEventListener("dragleave", () => el.ifcDropzone.classList.remove("dragover"));
el.ifcDropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  el.ifcDropzone.classList.remove("dragover");
  const f = e.dataTransfer?.files?.[0];
  if (f) uploadIfcFile(f);
});

el.btnSampleIfc.addEventListener("click", loadSampleIfc);
el.btnQuickCompare.addEventListener("click", runQuickCompare);
el.btnLaunchAgent.addEventListener("click", launchAutonomousAgent);
el.btnRefreshSessions.addEventListener("click", refreshSessions);

el.btnPlay.addEventListener("click", () => {
  state.playing = !state.playing;
  el.btnPlay.textContent = state.playing ? "Pause" : "Play";
});

el.scrubber.addEventListener("input", () => {
  if (state.durationSec <= 0) return;
  state.playheadSec = (Number(el.scrubber.value) / 1000) * state.durationSec;
  applyInterpolatedFrame(state.playheadSec, performance.now() * 0.001);
  updateTimeReadout();
});

el.scaleSlider.addEventListener("input", () => {
  state.visualScale = Number(el.scaleSlider.value);
  el.scaleVal.textContent = `${state.visualScale}x`;
  if (state.activeRun) applyInterpolatedFrame(state.playheadSec, performance.now() * 0.001);
});

window.addEventListener("resize", () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

// Animation Loop
let lastTick = performance.now();
function animate(now) {
  requestAnimationFrame(animate);
  const dt = Math.min(0.05, (now - lastTick) * 0.001);
  lastTick = now;

  if (state.playing && state.durationSec > 0) {
    state.playheadSec += dt;
    if (state.playheadSec > state.durationSec) state.playheadSec = 0;
    applyInterpolatedFrame(state.playheadSec, now * 0.001);
    updateTimeReadout();
  } else if (state.activeRun) {
    MAT_YIELDED.emissiveIntensity = 0.45 + 0.55 * (0.5 + 0.5 * Math.sin(now * 0.008));
  }

  controls.update();
  renderer.render(scene, camera);
}

// Init
async function init() {
  const [healthResp, catResp] = await Promise.all([fetch("/api/health"), fetch("/api/catalog")]);
  if (healthResp.ok) {
    const h = await healthResp.json();
    el.badgeSolver.textContent = h.opensees_ready ? "OPENSEES OK" : "SOLVER ERR";
    el.badgeSolver.className = `chip ${h.opensees_ready ? "chip-ok" : "chip-warn"}`;
    el.badgeDb.textContent = String(h.db_backend || "sqlite").toUpperCase();
    el.badgeDb.className = "chip chip-ok";
    el.badgeGemini.textContent = h.gemini_configured ? "GEMINI LIVE" : "NO API KEY";
    el.badgeGemini.className = `chip ${h.gemini_configured ? "chip-ok" : "chip-warn"}`;
  }
  if (catResp.ok) {
    state.catalog = await catResp.json();
    el.selectArchetype.innerHTML = state.catalog.archetypes
      .map((a) => `<option value="${a.id}">${a.name}</option>`)
      .join("");
    el.selectGm.innerHTML = state.catalog.ground_motions
      .map((g) => `<option value="${g.id}">${g.name} (${g.pga_g}g)</option>`)
      .join("");
    el.selectArchetype.dispatchEvent(new Event("change"));
    el.selectGm.dispatchEvent(new Event("change"));
  }
  await refreshSessions();
  requestAnimationFrame(animate);
}

init();
