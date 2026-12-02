import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const USD_TO_PKR = 276.4;

const STATUS_COLORS = {
  critical: { hex: 0xdc2626, css: "#DC2626", badge: "badge-fail", label: "CRITICAL RISK" },
  moderate: { hex: 0xd97706, css: "#D97706", badge: "badge-amber", label: "MODERATE RISK" },
  safe: { hex: 0x0f766e, css: "#0F766E", badge: "badge-pass", label: "SAFE" },
  funded: { hex: 0x059669, css: "#059669", badge: "badge-pass", label: "FUNDED RETROFIT" },
  tier2_verified: { hex: 0x2563eb, css: "#2563EB", badge: "badge-cobalt", label: "TIER 2 VERIFIED (COBALT)" },
};

const state = {
  active: false,
  initialized: false,
  currency: "USD",
  presetId: "air_uni_kharian",
  sceneData: null,
  buildings: [],
  selectedId: null,
  filterMode: "all",
  layerMode: "facades", // "facades" | "risk"
  satGround: true,
  satTileLoaded: false,
  shakeActive: false,
  shakeTime: 0,
  tier2VerifiedIds: new Set(),
  rafId: null,
  lastFrameMs: 0,
  triageDebounce: null,
  camFocusTarget: null,
};

const dom = {
  overlay: document.getElementById("city-map-overlay"),
  canvas: document.getElementById("citymap-canvas"),
  pinsWrap: document.getElementById("cm-landmark-pins"),
  presetStrip: document.getElementById("cm-preset-strip"),
  btnOsmToggle: document.getElementById("btn-cm-osm-toggle"),
  osmPopover: document.getElementById("cm-osm-popover"),
  inpLat: document.getElementById("inp-cm-lat"),
  inpLon: document.getElementById("inp-cm-lon"),
  btnFetchOsm: document.getElementById("btn-cm-fetch-osm"),
  btnLayerFacades: document.getElementById("btn-cm-layer-facades"),
  btnLayerRisk: document.getElementById("btn-cm-layer-risk"),
  btnSatGround: document.getElementById("btn-cm-sat-ground"),
  btnShake: document.getElementById("btn-cm-shake"),
  sourceBadge: document.getElementById("cm-source-badge"),
  selectSite: document.getElementById("select-cm-site"),
  inpPga: document.getElementById("inp-cm-pga"),
  valPga: document.getElementById("val-cm-pga"),
  inpBudget: document.getElementById("inp-cm-budget"),
  valBudget: document.getElementById("val-cm-budget"),
  kpiFunded: document.getElementById("cm-kpi-funded"),
  kpiRisk: document.getElementById("cm-kpi-risk"),
  kpiLives: document.getElementById("cm-kpi-lives"),
  kpiRoi: document.getElementById("cm-kpi-roi"),
  bldgStatus: document.getElementById("cm-bldg-status"),
  bldgName: document.getElementById("cm-bldg-name"),
  bldgMeta: document.getElementById("cm-bldg-meta"),
  bldgMetrics: document.getElementById("cm-bldg-metrics"),
  blueprintCanvas: document.getElementById("cm-blueprint-canvas"),
  tier2Progress: document.getElementById("cm-tier2-progress"),
  btnEnterTier2: document.getElementById("btn-cm-enter-tier2"),
};

// ---------------------------------------------------------------------------
// Formatting & Geometry Helpers
// ---------------------------------------------------------------------------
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

function updateSliderFill(slider) {
  if (!slider) return;
  const min = Number(slider.min || 0);
  const max = Number(slider.max || 100);
  const val = Number(slider.value || 0);
  const pct = max > min ? ((val - min) / (max - min)) * 100 : 0;
  slider.style.setProperty("--pct", `${Math.max(0, Math.min(100, pct)).toFixed(1)}%`);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function getEffectiveStatus(b) {
  if (!b) return "safe";
  if (b.tier2_verified || state.tier2VerifiedIds.has(b.id)) return "tier2_verified";
  return b.status || "safe";
}

function pointInPolygon(px, pz, poly) {
  if (!poly || poly.length < 3) return false;
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const xi = poly[i][0];
    const zi = poly[i][1];
    const xj = poly[j][0];
    const zj = poly[j][1];
    const intersect =
      zi > pz !== zj > pz && px < ((xj - xi) * (pz - zi)) / (zj - zi + 1e-12) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

function polyBounds(poly) {
  let minX = Infinity;
  let maxX = -Infinity;
  let minZ = Infinity;
  let maxZ = -Infinity;
  for (const [x, z] of poly) {
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (z < minZ) minZ = z;
    if (z > maxZ) maxZ = z;
  }
  return {
    minX,
    maxX,
    minZ,
    maxZ,
    spanX: Math.max(1, maxX - minX),
    spanZ: Math.max(1, maxZ - minZ),
    cx: (minX + maxX) * 0.5,
    cz: (minZ + maxZ) * 0.5,
  };
}

function buildingMatchesFilter(b) {
  if (state.filterMode === "all") return true;
  if (state.filterMode === "critical") return b.status === "critical" || b.baseline_status === "critical";
  if (state.filterMode === "soft_story") return Boolean(b.has_open_ground_floor || b.soft_story);
  if (state.filterMode === "landmark") return Boolean(b.landmark);
  return true;
}

// ---------------------------------------------------------------------------
// Sunlit Architectural Three.js Engine
// ---------------------------------------------------------------------------
let renderer = null;
let scene = null;
let camera = null;
let controls = null;
let sunLight = null;
let groundMesh = null;
let groundMat = null;
let cityGroup = null;
let urbanPropsGroup = null;
let satTileTexture = null;
let cadGroundTexture = null;

const buildingEntries = new Map(); // id -> { data, swayPivot, wallMesh, edgesLine, ringMesh, selectionRing, roofMat, facadeMat, riskMat, ghostMat }
const landmarkPins = new Map(); // id -> HTMLElement
const facadeTexCache = new Map();
const solarTexCache = { tex: null };
const grassTexCache = { tex: null };

const MAT_PLINTH = new THREE.MeshStandardMaterial({ color: 0xe2e6ec, roughness: 0.82, metalness: 0.04 });
const MAT_ROOF_CONCRETE = new THREE.MeshStandardMaterial({ color: 0xd6dbe2, roughness: 0.85, metalness: 0.04 });
const MAT_ROOF_PARAPET = new THREE.MeshStandardMaterial({ color: 0xcbd2dc, roughness: 0.72, metalness: 0.08 });
const MAT_HVAC = new THREE.MeshStandardMaterial({ color: 0x94a3b8, roughness: 0.48, metalness: 0.42 });
const MAT_HVAC_GRILL = new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.6, metalness: 0.35 });
const MAT_WATER_TANK = new THREE.MeshStandardMaterial({ color: 0xdfe4ea, roughness: 0.52, metalness: 0.1 });
const MAT_SOLAR_FRAME = new THREE.MeshStandardMaterial({ color: 0xcbd5e1, roughness: 0.35, metalness: 0.65 });
const MAT_ROAD_ASPHALT = new THREE.MeshStandardMaterial({
  color: 0x434b59,
  roughness: 0.88,
  metalness: 0.02,
  transparent: true,
  opacity: 0.92,
});
const MAT_SIDEWALK = new THREE.MeshStandardMaterial({ color: 0xe1e6ec, roughness: 0.84, metalness: 0.02 });
const MAT_LANE_MARK = new THREE.MeshBasicMaterial({ color: 0xf8fafc, transparent: true, opacity: 0.82 });
const MAT_PLAZA = new THREE.MeshStandardMaterial({ color: 0xe3dcd2, roughness: 0.82, metalness: 0.02 });
const MAT_INK_EDGE = new THREE.LineBasicMaterial({ color: 0x1e293b, transparent: true, opacity: 0.44 });
const MAT_INK_EDGE_DIM = new THREE.LineBasicMaterial({ color: 0x64748b, transparent: true, opacity: 0.16 });

function createSkyDomeTexture() {
  const c = document.createElement("canvas");
  c.width = 16;
  c.height = 256;
  const ctx = c.getContext("2d");
  const grad = ctx.createLinearGradient(0, 0, 0, 256);
  grad.addColorStop(0.0, "#9DC0E6");
  grad.addColorStop(0.38, "#BFD4EC");
  grad.addColorStop(0.68, "#DCE6F2");
  grad.addColorStop(1.0, "#EEF1F4");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 16, 256);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function createCadGroundTexture() {
  if (cadGroundTexture) return cadGroundTexture;
  const c = document.createElement("canvas");
  c.width = 512;
  c.height = 512;
  const ctx = c.getContext("2d");
  ctx.fillStyle = "#E7EAEE";
  ctx.fillRect(0, 0, 512, 512);

  // Subtle architectural survey grid
  ctx.strokeStyle = "rgba(148, 163, 184, 0.24)";
  ctx.lineWidth = 1;
  for (let i = 0; i <= 512; i += 32) {
    ctx.beginPath();
    ctx.moveTo(i, 0);
    ctx.lineTo(i, 512);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(0, i);
    ctx.lineTo(512, i);
    ctx.stroke();
  }
  ctx.strokeStyle = "rgba(100, 116, 139, 0.30)";
  ctx.lineWidth = 1.5;
  for (let i = 0; i <= 512; i += 128) {
    ctx.beginPath();
    ctx.moveTo(i, 0);
    ctx.lineTo(i, 512);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(0, i);
    ctx.lineTo(512, i);
    ctx.stroke();
  }

  const tex = new THREE.CanvasTexture(c);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(8, 8);
  tex.colorSpace = THREE.SRGBColorSpace;
  cadGroundTexture = tex;
  return tex;
}

function getGrassTexture() {
  if (grassTexCache.tex) return grassTexCache.tex;
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 256;
  const ctx = c.getContext("2d");
  ctx.fillStyle = "#76A868";
  ctx.fillRect(0, 0, 256, 256);
  for (let y = 0; y < 256; y += 32) {
    ctx.fillStyle = y % 64 === 0 ? "rgba(255,255,255,0.06)" : "rgba(20,60,20,0.06)";
    ctx.fillRect(0, y, 256, 16);
  }
  const tex = new THREE.CanvasTexture(c);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(6, 6);
  tex.colorSpace = THREE.SRGBColorSpace;
  grassTexCache.tex = tex;
  return tex;
}

function getSolarPanelTexture() {
  if (solarTexCache.tex) return solarTexCache.tex;
  const c = document.createElement("canvas");
  c.width = 128;
  c.height = 128;
  const ctx = c.getContext("2d");
  const grad = ctx.createLinearGradient(0, 0, 128, 128);
  grad.addColorStop(0, "#1E3A8A");
  grad.addColorStop(0.5, "#1D4ED8");
  grad.addColorStop(1, "#172554");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 128, 128);

  ctx.strokeStyle = "rgba(191, 219, 254, 0.45)";
  ctx.lineWidth = 1.5;
  for (let i = 16; i < 128; i += 16) {
    ctx.beginPath();
    ctx.moveTo(i, 0);
    ctx.lineTo(i, 128);
    ctx.stroke();
  }
  for (let j = 32; j < 128; j += 32) {
    ctx.beginPath();
    ctx.moveTo(0, j);
    ctx.lineTo(128, j);
    ctx.stroke();
  }
  ctx.strokeStyle = "#E2E8F0";
  ctx.lineWidth = 4;
  ctx.strokeRect(2, 2, 124, 124);

  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  solarTexCache.tex = tex;
  return tex;
}

// ---------------------------------------------------------------------------
// 5 Procedural Architectural Canvas Facade Textures (Normalized v=0..1)
// ---------------------------------------------------------------------------
function getFacadeTexture(style, rawStories) {
  const stories = Math.max(2, Math.min(8, Math.round(rawStories || 3)));
  const key = `${style || "residential_block"}_${stories}`;
  if (facadeTexCache.has(key)) return facadeTexCache.get(key);

  const W = 256;
  const H = 512;
  const c = document.createElement("canvas");
  c.width = W;
  c.height = H;
  const ctx = c.getContext("2d");

  const styles = {
    modern_glass: {
      wall: "#2B4C6F",
      spandrel: "#1E293B",
      glassTop: "#60A5FA",
      glassBot: "#1E3A5F",
      mullion: "#CBD5E1",
      lobby: "#38BDF8",
      parapet: "#E2E8F0",
    },
    university_campus: {
      wall: "#D9C3A5",
      brick: "#C68358",
      mullion: "#F1ECE4",
      glassTop: "#475569",
      glassBot: "#1E293B",
      plinth: "#94A3B8",
      parapet: "#EDE7DC",
    },
    soft_story_plaza: {
      wall: "#D5CFC4",
      spandrel: "#B8B0A2",
      glassTop: "#3B556E",
      glassBot: "#1E293B",
      signBand: "#1D4ED8",
      pilotisVoid: "#171D26",
      col: "#CBD5E1",
      parapet: "#E2DED6",
    },
    civic_clinic: {
      wall: "#F1F5F9",
      accent: "#0284C7",
      cross: "#DC2626",
      glassTop: "#38BDF8",
      glassBot: "#1E3A5F",
      plinth: "#CBD5E1",
      parapet: "#FFFFFF",
    },
    residential_block: {
      wall: "#E3D6C3",
      balcony: "#C4B5A0",
      glassTop: "#475569",
      glassBot: "#1E293B",
      plinth: "#A89F91",
      parapet: "#EFE8DC",
    },
  };

  const s = styles[style] || styles.residential_block;
  const floorH = H / stories;
  // Note: canvas Y=0 is TOP (v=1 roof), canvas Y=H is BOTTOM (v=0 ground)
  ctx.fillStyle = s.wall;
  ctx.fillRect(0, 0, W, H);

  for (let fl = 0; fl < stories; fl++) {
    // fl=0 is ground floor at bottom of canvas
    const yBottom = H - fl * floorH;
    const yTop = yBottom - floorH;
    const isGround = fl === 0;

    if (style === "modern_glass") {
      const grad = ctx.createLinearGradient(0, yTop, 0, yBottom);
      grad.addColorStop(0, isGround ? "#93C5FD" : s.glassTop);
      grad.addColorStop(1, isGround ? "#1D4ED8" : s.glassBot);
      ctx.fillStyle = grad;
      ctx.fillRect(0, yTop, W, floorH);

      // Horizontal spandrel beam
      ctx.fillStyle = s.spandrel;
      ctx.fillRect(0, yTop, W, floorH * (isGround ? 0.14 : 0.24));

      // Vertical silver mullions (4 bays across width)
      ctx.fillStyle = s.mullion;
      for (let b = 0; b <= 4; b++) {
        const x = (b * W) / 4;
        ctx.fillRect(Math.max(0, x - 2), yTop, 4, floorH);
      }
      if (isGround) {
        // Double-height lobby transom
        ctx.fillStyle = "rgba(255,255,255,0.28)";
        ctx.fillRect(8, yTop + floorH * 0.25, W - 16, floorH * 0.68);
      }
    } else if (style === "university_campus") {
      ctx.fillStyle = isGround ? s.plinth : fl % 2 === 0 ? s.wall : s.brick;
      ctx.fillRect(0, yTop, W, floorH);

      // Rhythmic concrete sun-breaker fins + deep recessed windows
      const cols = 4;
      const bayW = W / cols;
      for (let b = 0; b < cols; b++) {
        const bx = b * bayW;
        ctx.fillStyle = s.mullion;
        ctx.fillRect(bx, yTop, 10, floorH);
        const g = ctx.createLinearGradient(0, yTop + floorH * 0.24, 0, yBottom - floorH * 0.16);
        g.addColorStop(0, s.glassBot);
        g.addColorStop(1, s.glassTop);
        ctx.fillStyle = g;
        ctx.fillRect(bx + 12, yTop + floorH * 0.24, bayW - 20, floorH * (isGround ? 0.68 : 0.56));
      }
      ctx.fillStyle = "#EFEAE2";
      ctx.fillRect(0, yTop, W, floorH * 0.15);
    } else if (style === "soft_story_plaza") {
      if (isGround) {
        // Open soft-story pilotis / retail void with exposed columns
        ctx.fillStyle = s.pilotisVoid;
        ctx.fillRect(0, yTop, W, floorH);
        ctx.fillStyle = s.signBand;
        ctx.fillRect(0, yTop, W, floorH * 0.18);
        ctx.fillStyle = "rgba(255, 255, 255, 0.72)";
        ctx.fillRect(14, yTop + floorH * 0.05, W - 28, floorH * 0.07);
        // Exposed slender ground RC columns
        ctx.fillStyle = s.col;
        for (let b = 0; b <= 3; b++) {
          const cx = b === 3 ? W - 14 : b * (W / 3);
          ctx.fillRect(cx, yTop + floorH * 0.18, 14, floorH * 0.82);
        }
      } else {
        ctx.fillStyle = s.wall;
        ctx.fillRect(0, yTop, W, floorH);
        ctx.fillStyle = s.spandrel;
        ctx.fillRect(0, yBottom - floorH * 0.2, W, floorH * 0.2);
        // Continuous ribbon windows
        ctx.fillStyle = s.glassBot;
        ctx.fillRect(10, yTop + floorH * 0.22, W - 20, floorH * 0.52);
        ctx.fillStyle = s.glassTop;
        ctx.fillRect(10, yTop + floorH * 0.22, W - 20, floorH * 0.18);
        // Vertical window dividers
        ctx.fillStyle = s.wall;
        for (let b = 1; b < 4; b++) {
          ctx.fillRect((b * W) / 4 - 3, yTop + floorH * 0.22, 6, floorH * 0.52);
        }
      }
    } else if (style === "civic_clinic") {
      ctx.fillStyle = isGround ? s.plinth : s.wall;
      ctx.fillRect(0, yTop, W, floorH);
      // Clean civic teal header stripe
      ctx.fillStyle = s.accent;
      ctx.fillRect(0, yTop, W, floorH * (isGround ? 0.22 : 0.12));

      const cols = 4;
      const bayW = W / cols;
      for (let b = 0; b < cols; b++) {
        const bx = b * bayW;
        ctx.fillStyle = s.glassBot;
        ctx.fillRect(bx + 10, yTop + floorH * 0.3, bayW - 20, floorH * 0.48);
        ctx.fillStyle = "rgba(255,255,255,0.22)";
        ctx.fillRect(bx + 12, yTop + floorH * 0.32, bayW - 24, floorH * 0.12);
      }
      if (isGround) {
        // Subtle emergency red cross emblem
        ctx.fillStyle = s.cross;
        ctx.fillRect(W * 0.5 - 3, yTop + floorH * 0.04, 6, floorH * 0.14);
        ctx.fillRect(W * 0.5 - 10, yTop + floorH * 0.09, 20, floorH * 0.05);
      }
    } else {
      // residential_block
      ctx.fillStyle = isGround ? s.plinth : s.wall;
      ctx.fillRect(0, yTop, W, floorH);
      ctx.fillStyle = s.balcony;
      ctx.fillRect(0, yBottom - floorH * 0.18, W, floorH * 0.18);

      const cols = 3;
      const bayW = W / cols;
      for (let b = 0; b < cols; b++) {
        const bx = b * bayW;
        ctx.fillStyle = s.glassBot;
        ctx.fillRect(bx + 14, yTop + floorH * 0.24, bayW - 28, floorH * 0.52);
        // Window frame & balcony railing hint
        ctx.strokeStyle = "#F8FAFC";
        ctx.lineWidth = 2;
        ctx.strokeRect(bx + 14, yTop + floorH * 0.24, bayW - 28, floorH * 0.52);
      }
    }
  }

  // Crisp roof cornice line at top of canvas (v=1)
  ctx.fillStyle = s.parapet || "#E2E8F0";
  ctx.fillRect(0, 0, W, 10);

  const tex = new THREE.CanvasTexture(c);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.ClampToEdgeWrapping;
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  facadeTexCache.set(key, tex);
  return tex;
}

// ---------------------------------------------------------------------------
// ExtrudeGeometry with Normalized Wall UVs (v=0..1)
// ---------------------------------------------------------------------------
function createNormalizedBuildingGeometry(footprintM, heightM, cx, cz) {
  const shape = new THREE.Shape();
  footprintM.forEach(([x, z], idx) => {
    const lx = x - cx;
    const ly = -(z - cz); // rotated -PI/2 around X maps ly -> +z_local
    if (idx === 0) shape.moveTo(lx, ly);
    else shape.lineTo(lx, ly);
  });
  shape.closePath();

  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: heightM,
    bevelEnabled: false,
    curveSegments: 1,
  });
  geo.rotateX(-Math.PI / 2);
  geo.computeVertexNormals();

  const pos = geo.attributes.position;
  const norm = geo.attributes.normal;
  const uv = geo.attributes.uv;
  const bounds = polyBounds(footprintM);
  const bayRepeatM = 12.0;

  for (let i = 0; i < pos.count; i += 3) {
    const ny = (norm.getY(i) + norm.getY(i + 1) + norm.getY(i + 2)) / 3.0;
    if (Math.abs(ny) > 0.65) {
      // Top / bottom cap
      for (let k = 0; k < 3; k++) {
        const idx = i + k;
        const u = (pos.getX(idx) + cx - bounds.minX) / bounds.spanX;
        const v = (pos.getZ(idx) + cz - bounds.minZ) / bounds.spanZ;
        uv.setXY(idx, u, v);
      }
    } else {
      // Side wall: normalized v = 0..1 from ground to roof, u = distance along facade wall
      let nx = (norm.getX(i) + norm.getX(i + 1) + norm.getX(i + 2)) / 3.0;
      let nz = (norm.getZ(i) + norm.getZ(i + 1) + norm.getZ(i + 2)) / 3.0;
      const nLen = Math.hypot(nx, nz) || 1.0;
      nx /= nLen;
      nz /= nLen;
      const tx = -nz;
      const tz = nx;

      for (let k = 0; k < 3; k++) {
        const idx = i + k;
        const vx = pos.getX(idx);
        const vy = pos.getY(idx);
        const vz = pos.getZ(idx);
        const u = (vx * tx + vz * tz) / bayRepeatM;
        const v = THREE.MathUtils.clamp(vy / Math.max(heightM, 0.5), 0, 1);
        uv.setXY(idx, u, v);
      }
    }
  }
  uv.needsUpdate = true;
  return geo;
}

function createPolygonSlabGeometry(polyM, heightM, offsetY = 0, scaleOut = 1.0) {
  const b = polyBounds(polyM);
  const shape = new THREE.Shape();
  polyM.forEach(([x, z], idx) => {
    const lx = (x - b.cx) * scaleOut + b.cx;
    const lz = (z - b.cz) * scaleOut + b.cz;
    if (idx === 0) shape.moveTo(lx, -lz);
    else shape.lineTo(lx, -lz);
  });
  shape.closePath();

  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: heightM,
    bevelEnabled: false,
    curveSegments: 1,
  });
  geo.rotateX(-Math.PI / 2);
  if (offsetY !== 0) geo.translate(0, offsetY, 0);
  return geo;
}

function createBaseRingMesh(polyM, cx, cz, scaleOut, y, colorHex, opacity = 0.85) {
  const pts = [];
  for (const [x, z] of polyM) {
    pts.push(new THREE.Vector3((x - cx) * scaleOut + cx, y, (z - cz) * scaleOut + cz));
  }
  if (pts.length > 0) pts.push(pts[0].clone());
  const geo = new THREE.BufferGeometry().setFromPoints(pts);
  const mat = new THREE.LineBasicMaterial({
    color: colorHex,
    transparent: true,
    opacity,
  });
  return new THREE.Line(geo, mat);
}

// ---------------------------------------------------------------------------
// Rooftop Details: Parapets, HVAC Units, Water Tanks & Solar Arrays
// ---------------------------------------------------------------------------
function addRooftopProps(swayPivot, b, cx, cz, heightM) {
  const footprint = b.footprint_m || [];
  if (footprint.length < 3) return;
  const propsGroup = new THREE.Group();
  propsGroup.position.set(0, heightM, 0);

  // 1. Crisp 3D parapet rim along perimeter edges
  for (let i = 0; i < footprint.length; i++) {
    const [x1, z1] = footprint[i];
    const [x2, z2] = footprint[(i + 1) % footprint.length];
    const dx = x2 - x1;
    const dz = z2 - z1;
    const len = Math.hypot(dx, dz);
    if (len < 0.8) continue;
    const parapet = new THREE.Mesh(
      new THREE.BoxGeometry(len, 0.42, 0.28),
      MAT_ROOF_PARAPET
    );
    parapet.position.set((x1 + x2) * 0.5 - cx, 0.21, (z1 + z2) * 0.5 - cz);
    parapet.rotation.y = -Math.atan2(dz, dx);
    parapet.castShadow = true;
    parapet.receiveShadow = true;
    propsGroup.add(parapet);
  }

  const bounds = polyBounds(footprint);
  const canPlace = (wx, wz, hw, hd) =>
    pointInPolygon(wx, wz, footprint) &&
    pointInPolygon(wx - hw, wz - hd, footprint) &&
    pointInPolygon(wx + hw, wz - hd, footprint) &&
    pointInPolygon(wx - hw, wz + hd, footprint) &&
    pointInPolygon(wx + hw, wz + hd, footprint);

  // 2. Angled rooftop solar arrays on solar_rooftop buildings (Google Pakistan Hub, AU Main, etc.)
  if (b.solar_rooftop) {
    const solarMat = new THREE.MeshStandardMaterial({
      map: getSolarPanelTexture(),
      roughness: 0.22,
      metalness: 0.65,
    });
    const panelGeo = new THREE.BoxGeometry(3.2, 0.08, 2.0);
    const strutGeo = new THREE.BoxGeometry(2.8, 0.45, 0.14);

    let panelsPlaced = 0;
    for (let wz = bounds.minZ + 3.6; wz <= bounds.maxZ - 3.6; wz += 4.2) {
      for (let wx = bounds.minX + 3.8; wx <= bounds.maxX - 3.8; wx += 4.2) {
        if (panelsPlaced >= 20) break;
        if (!canPlace(wx, wz, 2.0, 1.4)) continue;

        const rack = new THREE.Group();
        rack.position.set(wx - cx, 0.36, wz - cz);

        const panel = new THREE.Mesh(panelGeo, [
          MAT_SOLAR_FRAME,
          MAT_SOLAR_FRAME,
          solarMat,
          MAT_SOLAR_FRAME,
          MAT_SOLAR_FRAME,
          MAT_SOLAR_FRAME,
        ]);
        panel.rotation.x = 0.44; // ~25 deg south-facing tilt
        panel.castShadow = true;
        panel.receiveShadow = true;
        rack.add(panel);

        const strut = new THREE.Mesh(strutGeo, MAT_SOLAR_FRAME);
        strut.position.set(0, -0.18, -0.55);
        rack.add(strut);

        propsGroup.add(rack);
        panelsPlaced++;
      }
    }
  }

  // 3. Rooftop HVAC chiller units & overhead water tanks (strictly inside polygon)
  const samplePoints = [
    [cx, cz],
    [bounds.minX + bounds.spanX * 0.3, bounds.minZ + bounds.spanZ * 0.3],
    [bounds.maxX - bounds.spanX * 0.3, bounds.maxZ - bounds.spanZ * 0.3],
    [bounds.minX + bounds.spanX * 0.3, bounds.maxZ - bounds.spanZ * 0.3],
  ];

  let hvacAdded = false;
  let tankAdded = false;
  for (const [wx, wz] of samplePoints) {
    if (!hvacAdded && (b.stories >= 3 || b.facade_style !== "residential_block")) {
      if (canPlace(wx, wz, 2.1, 1.5)) {
        const hvac = new THREE.Group();
        hvac.position.set(wx - cx, 0, wz - cz);
        const body = new THREE.Mesh(new THREE.BoxGeometry(3.0, 1.15, 2.0), MAT_HVAC);
        body.position.y = 0.58;
        body.castShadow = true;
        body.receiveShadow = true;
        const grill = new THREE.Mesh(new THREE.BoxGeometry(2.4, 0.14, 1.4), MAT_HVAC_GRILL);
        grill.position.y = 1.18;
        hvac.add(body, grill);
        propsGroup.add(hvac);
        hvacAdded = true;
        continue;
      }
    }
    if (!tankAdded && !b.solar_rooftop) {
      if (canPlace(wx, wz, 1.5, 1.5)) {
        const tank = new THREE.Group();
        tank.position.set(wx - cx, 0, wz - cz);
        const stand = new THREE.Mesh(new THREE.BoxGeometry(1.9, 0.55, 1.9), MAT_ROOF_PARAPET);
        stand.position.y = 0.28;
        const drum = new THREE.Mesh(new THREE.CylinderGeometry(0.72, 0.72, 1.4, 14), MAT_WATER_TANK);
        drum.position.y = 1.25;
        drum.castShadow = true;
        tank.add(stand, drum);
        propsGroup.add(tank);
        tankAdded = true;
      }
    }
    if (hvacAdded && tankAdded) break;
  }

  swayPivot.add(propsGroup);
}

// ---------------------------------------------------------------------------
// Roads, Parks, Sidewalks, Multi-Tone Trees & Boulevard Lampposts
// ---------------------------------------------------------------------------
function buildUrbanEnvironment(sceneData) {
  urbanPropsGroup.clear();

  const parks = sceneData.parks_m || [];
  const roads = sceneData.roads_m || [];
  const buildings = sceneData.buildings || [];
  const bldgBoxes = buildings.map((b) => polyBounds(b.footprint_m || [[0, 0]]));

  const nearAnyBuilding = (x, z, pad = 4.5) =>
    bldgBoxes.some(
      (bx) => x >= bx.minX - pad && x <= bx.maxX + pad && z >= bx.minZ - pad && z <= bx.maxZ + pad
    );

  // 1. Parks, lawns & paved civic plazas
  const grassMat = new THREE.MeshStandardMaterial({
    map: getGrassTexture(),
    roughness: 0.9,
    metalness: 0.0,
  });

  const treePositions = [];
  for (const park of parks) {
    const poly = park.polygon_m || [];
    if (poly.length < 3) continue;
    const isPlaza = park.kind === "plaza";
    const slabGeo = createPolygonSlabGeometry(poly, 0.14, 0.0, 1.0);
    const slab = new THREE.Mesh(slabGeo, isPlaza ? MAT_PLAZA : grassMat);
    slab.receiveShadow = true;
    urbanPropsGroup.add(slab);

    const curbLine = createBaseRingMesh(poly, 0, 0, 1.0, 0.15, isPlaza ? 0x94a3b8 : 0x64748b, 0.45);
    urbanPropsGroup.add(curbLine);

    if (!isPlaza) {
      const pb = polyBounds(poly);
      const step = pb.spanX > 80 || pb.spanZ > 80 ? 18 : 13;
      for (let x = pb.minX + 5; x <= pb.maxX - 5; x += step) {
        for (let z = pb.minZ + 5; z <= pb.maxZ - 5; z += step) {
          const jx = x + Math.sin(x * 0.37 + z * 0.19) * 2.2;
          const jz = z + Math.cos(z * 0.41 - x * 0.23) * 2.2;
          if (pointInPolygon(jx, jz, poly) && !nearAnyBuilding(jx, jz, 3.5)) {
            treePositions.push({ x: jx, z: jz, scale: 0.9 + ((Math.abs(Math.sin(jx)) * 0.35) % 0.35) });
          }
        }
      }
    }
  }

  // 2. Roads, raised sidewalks, dashed lane dividers, crosswalks & lampposts
  const lampPositions = [];
  const roadAsphaltMat = MAT_ROAD_ASPHALT.clone();
  roadAsphaltMat.opacity = state.satGround && state.satTileLoaded ? 0.56 : 0.95;

  for (const road of roads) {
    const pts = road.points_m || [];
    const widthM = Number(road.width_m || 12.0);
    if (pts.length < 2) continue;

    for (let i = 0; i < pts.length - 1; i++) {
      const [x1, z1] = pts[i];
      const [x2, z2] = pts[i + 1];
      const dx = x2 - x1;
      const dz = z2 - z1;
      const len = Math.hypot(dx, dz);
      if (len < 1.0) continue;
      const angle = -Math.atan2(dz, dx);
      const mx = (x1 + x2) * 0.5;
      const mz = (z1 + z2) * 0.5;

      // Raised concrete sidewalk apron under road
      const sidewalkMesh = new THREE.Mesh(
        new THREE.BoxGeometry(len, 0.08, widthM + 3.6),
        MAT_SIDEWALK
      );
      sidewalkMesh.position.set(mx, 0.04, mz);
      sidewalkMesh.rotation.y = angle;
      sidewalkMesh.receiveShadow = true;
      urbanPropsGroup.add(sidewalkMesh);

      // Asphalt carriageway
      const roadMesh = new THREE.Mesh(
        new THREE.BoxGeometry(len, 0.09, widthM),
        roadAsphaltMat
      );
      roadMesh.position.set(mx, 0.05, mz);
      roadMesh.rotation.y = angle;
      roadMesh.receiveShadow = true;
      urbanPropsGroup.add(roadMesh);

      // Dashed white center divider
      const ux = dx / len;
      const uz = dz / len;
      const nx = -uz;
      const nz = ux;
      for (let d = 8; d < len - 8; d += 12) {
        const dash = new THREE.Mesh(new THREE.PlaneGeometry(5.0, 0.26), MAT_LANE_MARK);
        dash.rotation.x = -Math.PI / 2;
        dash.rotation.z = angle;
        dash.position.set(x1 + ux * d, 0.102, z1 + uz * d);
        urbanPropsGroup.add(dash);
      }

      // Zebra crosswalk stripes near road ends / central boulevard crossings
      for (const frac of [0.16, 0.5, 0.84]) {
        const cx = x1 + dx * frac;
        const cz = z1 + dz * frac;
        const stripeCount = Math.max(3, Math.floor(widthM / 1.8));
        for (let s = 0; s < stripeCount; s++) {
          const offset = (s - (stripeCount - 1) * 0.5) * 1.5;
          const stripe = new THREE.Mesh(new THREE.PlaneGeometry(2.8, 0.6), MAT_LANE_MARK);
          stripe.rotation.x = -Math.PI / 2;
          stripe.rotation.z = angle;
          stripe.position.set(cx + nx * offset, 0.103, cz + nz * offset);
          urbanPropsGroup.add(stripe);
        }
      }

      // Boulevard lampposts & street trees along wider roads
      if (widthM >= 10.0) {
        const sideOffset = widthM * 0.5 + 1.3;
        for (let d = 18; d < len - 18; d += 42) {
          const lx = x1 + ux * d + nx * sideOffset;
          const lz = z1 + uz * d + nz * sideOffset;
          if (!nearAnyBuilding(lx, lz, 2.2)) {
            lampPositions.push({ x: lx, z: lz, yaw: angle - Math.PI / 2 });
          }
          const tx = x1 + ux * (d + 14) - nx * (sideOffset + 0.6);
          const tz = z1 + uz * (d + 14) - nz * (sideOffset + 0.6);
          if (!nearAnyBuilding(tx, tz, 3.6)) {
            treePositions.push({ x: tx, z: tz, scale: 0.88 });
          }
        }
      }
    }
  }

  // 3. Instanced Multi-Tone Stylized Trees
  if (treePositions.length > 0) {
    const count = treePositions.length;
    const trunkGeo = new THREE.CylinderGeometry(0.18, 0.28, 2.4, 7);
    const trunkMat = new THREE.MeshStandardMaterial({ color: 0x6d5444, roughness: 0.9 });
    const crown1Geo = new THREE.DodecahedronGeometry(1.65, 1);
    const crown1Mat = new THREE.MeshStandardMaterial({ color: 0x4d7c46, roughness: 0.82 });
    const crown2Geo = new THREE.DodecahedronGeometry(1.25, 1);
    const crown2Mat = new THREE.MeshStandardMaterial({ color: 0x6ea860, roughness: 0.78 });

    const trunks = new THREE.InstancedMesh(trunkGeo, trunkMat, count);
    const crowns1 = new THREE.InstancedMesh(crown1Geo, crown1Mat, count);
    const crowns2 = new THREE.InstancedMesh(crown2Geo, crown2Mat, count);
    trunks.castShadow = true;
    crowns1.castShadow = true;
    crowns1.receiveShadow = true;
    crowns2.castShadow = true;

    const dummy = new THREE.Object3D();
    treePositions.forEach((tp, idx) => {
      dummy.position.set(tp.x, 1.2 * tp.scale, tp.z);
      dummy.scale.setScalar(tp.scale);
      dummy.rotation.y = (idx * 1.13) % Math.PI;
      dummy.updateMatrix();
      trunks.setMatrixAt(idx, dummy.matrix);

      dummy.position.set(tp.x, 3.1 * tp.scale, tp.z);
      dummy.updateMatrix();
      crowns1.setMatrixAt(idx, dummy.matrix);

      dummy.position.set(tp.x + 0.35 * tp.scale, 3.85 * tp.scale, tp.z - 0.25 * tp.scale);
      dummy.updateMatrix();
      crowns2.setMatrixAt(idx, dummy.matrix);
    });
    urbanPropsGroup.add(trunks, crowns1, crowns2);
  }

  // 4. Instanced Boulevard Lampposts
  if (lampPositions.length > 0) {
    const count = lampPositions.length;
    const poleGeo = new THREE.CylinderGeometry(0.08, 0.12, 5.4, 6);
    const poleMat = new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.45, metalness: 0.65 });
    const bulbGeo = new THREE.BoxGeometry(0.55, 0.14, 0.24);
    const bulbMat = new THREE.MeshStandardMaterial({
      color: 0xfff3c4,
      emissive: 0xfde68a,
      emissiveIntensity: 0.4,
      roughness: 0.25,
    });

    const poles = new THREE.InstancedMesh(poleGeo, poleMat, count);
    const bulbs = new THREE.InstancedMesh(bulbGeo, bulbMat, count);
    poles.castShadow = true;

    const dummy = new THREE.Object3D();
    lampPositions.forEach((lp, idx) => {
      dummy.position.set(lp.x, 2.7, lp.z);
      dummy.rotation.set(0, lp.yaw, 0);
      dummy.scale.set(1, 1, 1);
      dummy.updateMatrix();
      poles.setMatrixAt(idx, dummy.matrix);

      dummy.position.set(lp.x, 5.35, lp.z);
      dummy.updateMatrix();
      bulbs.setMatrixAt(idx, dummy.matrix);
    });
    urbanPropsGroup.add(poles, bulbs);
  }
}

// ---------------------------------------------------------------------------
// Sunlit Scene Initialization & Ground Tile Draping
// ---------------------------------------------------------------------------
function initThreeScene() {
  if (state.initialized || !dom.canvas) return;
  state.initialized = true;

  renderer = new THREE.WebGLRenderer({
    canvas: dom.canvas,
    antialias: true,
    powerPreference: "high-performance",
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(window.innerWidth, window.innerHeight);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.08;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.setClearColor(0xbfd4ec, 1);

  scene = new THREE.Scene();
  scene.fog = new THREE.FogExp2(0xe6edf4, 0.00105);

  // Gradient Daytime Sky Dome (#BFD4EC -> #EEF1F4)
  const skyDome = new THREE.Mesh(
    new THREE.SphereGeometry(1150, 32, 20),
    new THREE.MeshBasicMaterial({ map: createSkyDomeTexture(), side: THREE.BackSide, fog: false })
  );
  scene.add(skyDome);

  camera = new THREE.PerspectiveCamera(44, window.innerWidth / window.innerHeight, 1.0, 2400);
  camera.position.set(165, 138, 195);

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.07;
  controls.maxPolarAngle = Math.PI * 0.465;
  controls.minDistance = 28;
  controls.maxDistance = 540;
  controls.target.set(0, 6, 0);

  // Sunlit Hemisphere + Warm Key Sunlight (2048x2048 PCFSoftShadowMap)
  scene.add(new THREE.HemisphereLight(0xf4f8ff, 0xd6d1c8, 1.05));

  sunLight = new THREE.DirectionalLight(0xfff6e6, 1.55);
  sunLight.position.set(170, 260, 145);
  sunLight.castShadow = true;
  sunLight.shadow.mapSize.set(2048, 2048);
  sunLight.shadow.camera.near = 30;
  sunLight.shadow.camera.far = 820;
  sunLight.shadow.camera.left = -265;
  sunLight.shadow.camera.right = 265;
  sunLight.shadow.camera.top = 265;
  sunLight.shadow.camera.bottom = -265;
  sunLight.shadow.bias = -0.0004;
  sunLight.shadow.normalBias = 0.04;
  scene.add(sunLight);

  const fillLight = new THREE.DirectionalLight(0xdbeafe, 0.36);
  fillLight.position.set(-180, 110, -160);
  scene.add(fillLight);

  groundMat = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    map: createCadGroundTexture(),
    roughness: 0.92,
    metalness: 0.02,
  });
  groundMesh = new THREE.Mesh(new THREE.PlaneGeometry(560, 560), groundMat);
  groundMesh.rotation.x = -Math.PI / 2;
  groundMesh.position.y = -0.02;
  groundMesh.receiveShadow = true;
  scene.add(groundMesh);

  urbanPropsGroup = new THREE.Group();
  scene.add(urbanPropsGroup);

  cityGroup = new THREE.Group();
  scene.add(cityGroup);

  setupCanvasPicking();
  window.addEventListener("resize", handleResize);
}

function handleResize() {
  if (!renderer || !camera) return;
  const w = window.innerWidth;
  const h = window.innerHeight;
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  renderer.setSize(w, h);
  if (state.active) projectLandmarkPins();
}

async function loadGroundTile(lat, lon) {
  state.satTileLoaded = false;
  if (!groundMat) return;

  if (!state.satGround || lat == null || lon == null) {
    groundMat.map = createCadGroundTexture();
    groundMat.needsUpdate = true;
    return;
  }

  try {
    const url = `/api/city-map/ground-tile?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}&zoom=16&style=satellite`;
    const resp = await fetch(url);
    if (resp.status !== 200) {
      groundMat.map = createCadGroundTexture();
      groundMat.needsUpdate = true;
      return;
    }
    const blob = await resp.blob();
    const imgUrl = URL.createObjectURL(blob);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(imgUrl);
      if (!state.satGround || !groundMat) return;
      if (satTileTexture) satTileTexture.dispose();
      const tex = new THREE.Texture(img);
      tex.colorSpace = THREE.SRGBColorSpace;
      tex.anisotropy = 8;
      tex.needsUpdate = true;
      satTileTexture = tex;
      groundMat.map = tex;
      groundMat.needsUpdate = true;
      state.satTileLoaded = true;
      if (state.sceneData) buildUrbanEnvironment(state.sceneData);
    };
    img.onerror = () => {
      URL.revokeObjectURL(imgUrl);
      groundMat.map = createCadGroundTexture();
      groundMat.needsUpdate = true;
    };
    img.src = imgUrl;
  } catch {
    groundMat.map = createCadGroundTexture();
    groundMat.needsUpdate = true;
  }
}

// ---------------------------------------------------------------------------
// Build 3D Buildings & Landmark Pins
// ---------------------------------------------------------------------------
function rebuildCityBuildings(sceneData) {
  cityGroup.clear();
  buildingEntries.clear();
  if (dom.pinsWrap) dom.pinsWrap.innerHTML = "";
  landmarkPins.clear();

  const buildings = sceneData.buildings || [];
  state.buildings = buildings;

  for (const b of buildings) {
    const footprint = b.footprint_m || [];
    if (footprint.length < 3) continue;

    const bounds = polyBounds(footprint);
    const cx = Number(b.centroid_m?.[0] ?? bounds.cx);
    const cz = Number(b.centroid_m?.[1] ?? bounds.cz);
    const heightM = Number(b.height_m || Math.max(6.5, (b.stories || 3) * 3.3));
    const st = getEffectiveStatus(b);
    const stMeta = STATUS_COLORS[st] || STATUS_COLORS.safe;

    // Fixed concrete sidewalk plinth beneath each building
    const plinthGeo = createPolygonSlabGeometry(footprint, 0.2, 0.0, 1.045);
    const plinthMesh = new THREE.Mesh(plinthGeo, MAT_PLINTH);
    plinthMesh.receiveShadow = true;
    cityGroup.add(plinthMesh);

    // Base glowing risk ring around building plinth
    const ringMesh = createBaseRingMesh(footprint, cx, cz, 1.075, 0.23, stMeta.hex, 0.9);
    cityGroup.add(ringMesh);

    // Selection cobalt highlight ring
    const selectionRing = createBaseRingMesh(footprint, cx, cz, 1.12, 0.26, 0x2563eb, 0.95);
    selectionRing.visible = false;
    cityGroup.add(selectionRing);

    // Sway pivot anchored at (cx, 0, cz) so SHAKE CITY tilts cleanly around base centroid
    const swayPivot = new THREE.Group();
    swayPivot.position.set(cx, 0, cz);
    cityGroup.add(swayPivot);

    const geo = createNormalizedBuildingGeometry(footprint, heightM, cx, cz);
    const facadeTex = getFacadeTexture(b.facade_style, b.stories);
    const facadeMat = new THREE.MeshStandardMaterial({
      map: facadeTex,
      roughness: b.facade_style === "modern_glass" ? 0.28 : 0.72,
      metalness: b.facade_style === "modern_glass" ? 0.35 : 0.06,
    });
    const riskMat = new THREE.MeshStandardMaterial({
      color: stMeta.hex,
      emissive: stMeta.hex,
      emissiveIntensity: st === "critical" ? 0.16 : 0.08,
      roughness: 0.55,
      metalness: 0.08,
    });
    const ghostMat = new THREE.MeshStandardMaterial({
      color: 0xcbd5e1,
      roughness: 0.85,
      transparent: true,
      opacity: 0.22,
    });

    const wallMesh = new THREE.Mesh(
      geo,
      state.layerMode === "risk" ? [riskMat, riskMat] : [MAT_ROOF_CONCRETE, facadeMat]
    );
    wallMesh.castShadow = true;
    wallMesh.receiveShadow = true;
    wallMesh.userData.buildingId = b.id;
    swayPivot.add(wallMesh);

    const edgesLine = new THREE.LineSegments(new THREE.EdgesGeometry(geo, 24), MAT_INK_EDGE);
    swayPivot.add(edgesLine);

    addRooftopProps(swayPivot, b, cx, cz, heightM);

    buildingEntries.set(b.id, {
      data: b,
      cx,
      cz,
      heightM,
      swayPivot,
      wallMesh,
      edgesLine,
      ringMesh,
      selectionRing,
      facadeMat,
      riskMat,
      ghostMat,
    });

    // Screen-projected callout pin for landmarks
    if (b.landmark && dom.pinsWrap) {
      const pin = document.createElement("button");
      pin.type = "button";
      pin.className = "cm-landmark-pin";
      pin.dataset.buildingId = b.id;
      pin.textContent = b.name;
      pin.addEventListener("click", (ev) => {
        ev.stopPropagation();
        selectBuilding(b.id, true);
      });
      dom.pinsWrap.appendChild(pin);
      landmarkPins.set(b.id, pin);
    }
  }

  applyBuildingVisualStates();
}

function applyBuildingVisualStates() {
  for (const [id, entry] of buildingEntries.entries()) {
    const b = entry.data;
    const st = getEffectiveStatus(b);
    const stMeta = STATUS_COLORS[st] || STATUS_COLORS.safe;
    const matches = buildingMatchesFilter(b);
    const isSelected = id === state.selectedId;

    entry.riskMat.color.setHex(stMeta.hex);
    entry.riskMat.emissive.setHex(stMeta.hex);
    entry.riskMat.emissiveIntensity = st === "critical" ? 0.18 : st === "tier2_verified" ? 0.22 : 0.08;

    entry.ringMesh.material.color.setHex(stMeta.hex);
    entry.ringMesh.material.opacity = matches ? (st === "critical" || st === "tier2_verified" ? 0.95 : 0.72) : 0.15;
    entry.selectionRing.visible = isSelected;

    if (!matches) {
      entry.wallMesh.material = [entry.ghostMat, entry.ghostMat];
      entry.edgesLine.material = MAT_INK_EDGE_DIM;
    } else if (state.layerMode === "risk" || st === "tier2_verified") {
      entry.wallMesh.material = [entry.riskMat, entry.riskMat];
      entry.edgesLine.material = MAT_INK_EDGE;
    } else {
      entry.wallMesh.material = [MAT_ROOF_CONCRETE, entry.facadeMat];
      entry.edgesLine.material = MAT_INK_EDGE;
    }

    const pin = landmarkPins.get(id);
    if (pin) {
      pin.classList.toggle("active", isSelected);
      pin.style.borderLeftColor = stMeta.css;
    }
  }
  projectLandmarkPins();
}

function projectLandmarkPins() {
  if (!camera || !dom.pinsWrap || !state.active) return;
  const w = window.innerWidth;
  const h = window.innerHeight;
  const tmpVec = new THREE.Vector3();

  for (const [id, pin] of landmarkPins.entries()) {
    const entry = buildingEntries.get(id);
    if (!entry || !buildingMatchesFilter(entry.data)) {
      pin.classList.add("hidden");
      continue;
    }
    tmpVec.set(entry.cx, entry.heightM + 3.4, entry.cz);
    tmpVec.project(camera);
    if (tmpVec.z > 1.0 || tmpVec.z < -1.0) {
      pin.classList.add("hidden");
      continue;
    }
    const sx = (tmpVec.x * 0.5 + 0.5) * w;
    const sy = (-tmpVec.y * 0.5 + 0.5) * h;
    if (sx < 312 || sx > w - 336 || sy < 118 || sy > h - 18) {
      pin.classList.add("hidden");
      continue;
    }
    pin.classList.remove("hidden");
    pin.style.left = `${sx.toFixed(1)}px`;
    pin.style.top = `${sy.toFixed(1)}px`;
  }
}

// ---------------------------------------------------------------------------
// Canvas Click Picking (distinguishing click vs orbit drag)
// ---------------------------------------------------------------------------
function setupCanvasPicking() {
  if (!dom.canvas) return;
  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();
  let downX = 0;
  let downY = 0;

  dom.canvas.addEventListener("pointerdown", (e) => {
    downX = e.clientX;
    downY = e.clientY;
  });

  dom.canvas.addEventListener("pointerup", (e) => {
    if (Math.hypot(e.clientX - downX, e.clientY - downY) > 6) return;
    if (!camera || !renderer) return;
    const rect = dom.canvas.getBoundingClientRect();
    pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
    pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;

    raycaster.setFromCamera(pointer, camera);
    const meshes = Array.from(buildingEntries.values()).map((en) => en.wallMesh);
    const hits = raycaster.intersectObjects(meshes, false);
    if (hits.length > 0) {
      const bid = hits[0].object.userData?.buildingId;
      if (bid) selectBuilding(bid, false);
    }
  });
}

// ---------------------------------------------------------------------------
// Inspector, KPIs & HiDPI 2D CAD Blueprint Canvas
// ---------------------------------------------------------------------------
function renderKpis(summary) {
  if (!summary) return;
  if (dom.kpiFunded) {
    dom.kpiFunded.textContent = `${summary.funded_count ?? 0} / ${summary.total_buildings ?? state.buildings.length}`;
  }
  if (dom.kpiRisk) {
    const rb = Number(summary.risk_before_pct ?? 0).toFixed(1);
    const ra = Number(summary.risk_after_pct ?? 0).toFixed(1);
    dom.kpiRisk.textContent = `${rb}% -> ${ra}%`;
  }
  if (dom.kpiLives) {
    dom.kpiLives.textContent = `~${Number(summary.lives_protected ?? 0).toFixed(1)}`;
  }
  if (dom.kpiRoi) {
    dom.kpiRoi.textContent = `${Number(summary.roi_multiple ?? 0).toFixed(2)}x`;
  }
}

function selectBuilding(buildingId, panCamera = false) {
  const entry = buildingEntries.get(buildingId);
  if (!entry) return;
  state.selectedId = buildingId;
  if (panCamera) {
    state.camFocusTarget = new THREE.Vector3(entry.cx, Math.min(10, entry.heightM * 0.35), entry.cz);
  }
  if (dom.tier2Progress) {
    if (entry.data.tier2_verified && entry.data.tier2_session_id) {
      dom.tier2Progress.classList.remove("hidden");
      dom.tier2Progress.textContent = `Verified in Tier 2 (${entry.data.tier2_session_id}).`;
    } else {
      dom.tier2Progress.classList.add("hidden");
      dom.tier2Progress.textContent = "";
    }
  }
  applyBuildingVisualStates();
  renderInspector(entry.data);
  drawBlueprintCanvas(entry.data);
}

function renderInspector(b) {
  if (!b) return;
  const st = getEffectiveStatus(b);
  const stMeta = STATUS_COLORS[st] || STATUS_COLORS.safe;

  if (dom.bldgStatus) {
    dom.bldgStatus.className = `micro-badge ${stMeta.badge}`;
    dom.bldgStatus.textContent = stMeta.label;
  }
  if (dom.bldgName) dom.bldgName.textContent = b.name || b.id;
  if (dom.bldgMeta) {
    const softTag = b.has_open_ground_floor || b.soft_story ? "Soft-Story Pilotis" : "Standard Frame";
    dom.bldgMeta.textContent = `${b.category || "Urban Structure"} · ${b.stories}F (${Number(b.height_m || 0).toFixed(1)}m) · ${softTag}`;
  }
  if (dom.bldgMetrics) {
    const rows = [
      ["Occupants", `${b.occupants ?? "—"} people`],
      ["Footprint Area", `${Number(b.area_m2 || 0).toFixed(0)} m²`],
      ["Est. SDOF Drift", `${Number(b.est_drift_pct || 0).toFixed(2)}%`],
      ["Collapse Prob", `${Number(b.collapse_prob_pct || 0).toFixed(1)}%`],
      ["Retrofit Cost", formatMoney(b.retrofit_cost_usd)],
      ["Loss Avoided", `${formatMoney(b.loss_avoided_usd)} (${Number(b.roi_multiple || 0).toFixed(1)}x)`],
      ["Knapsack Decision", b.funded ? "FUNDED" : "DEFERRED"],
    ];
    dom.bldgMetrics.innerHTML = rows
      .map(
        ([k, v]) =>
          `<div class="cm-bldg-metric-row"><span class="muted">${escapeHtml(k)}</span><span class="mono-xs"><strong>${escapeHtml(v)}</strong></span></div>`
      )
      .join("");
  }
}

function drawBlueprintCanvas(b) {
  const canvas = dom.blueprintCanvas;
  if (!canvas || !b) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const cssW = 290;
  const cssH = 190;
  if (canvas.width !== cssW * dpr || canvas.height !== cssH * dpr) {
    canvas.width = cssW * dpr;
    canvas.height = cssH * dpr;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  // Blueprint background & fine CAD grid
  ctx.fillStyle = "#0F172A";
  ctx.fillRect(0, 0, cssW, cssH);

  ctx.strokeStyle = "rgba(56, 189, 248, 0.12)";
  ctx.lineWidth = 1;
  for (let x = 0; x <= cssW; x += 18) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, cssH);
    ctx.stroke();
  }
  for (let y = 0; y <= cssH; y += 18) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(cssW, y);
    ctx.stroke();
  }

  const poly = b.footprint_m || [[-8, -5], [8, -5], [8, 5], [-8, 5]];
  const bounds = polyBounds(poly);
  const padX = 36;
  const padTop = 26;
  const padBot = 30;
  const availW = cssW - padX * 2;
  const availH = cssH - padTop - padBot;
  const scale = Math.min(availW / bounds.spanX, availH / bounds.spanZ);
  const ox = cssW * 0.5 - bounds.cx * scale;
  const oy = padTop + availH * 0.5 - bounds.cz * scale;

  const toPx = (wx, wz) => [ox + wx * scale, oy + wz * scale];

  // Polygon fill & bright cyan CAD outline
  ctx.beginPath();
  poly.forEach(([x, z], i) => {
    const [px, py] = toPx(x, z);
    if (i === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  });
  ctx.closePath();
  ctx.fillStyle = "rgba(37, 99, 235, 0.22)";
  ctx.fill();
  ctx.strokeStyle = "#38BDF8";
  ctx.lineWidth = 2;
  ctx.stroke();

  // Structural bay grid overlay matching Tier 2 BuildingSpec synthesis
  const major = Math.max(bounds.spanX, bounds.spanZ);
  const nMajor = major >= 9.0 ? 2 : 1;
  const nX = bounds.spanX >= bounds.spanZ ? nMajor : 1;
  const nZ = bounds.spanX >= bounds.spanZ ? 1 : nMajor;

  ctx.save();
  ctx.clip();
  ctx.strokeStyle = "rgba(148, 163, 184, 0.55)";
  ctx.setLineDash([4, 3]);
  ctx.lineWidth = 1;

  for (let ix = 0; ix <= nX; ix++) {
    const wx = bounds.minX + (bounds.spanX * ix) / nX;
    const [px1, py1] = toPx(wx, bounds.minZ);
    const [px2, py2] = toPx(wx, bounds.maxZ);
    ctx.beginPath();
    ctx.moveTo(px1, py1);
    ctx.lineTo(px2, py2);
    ctx.stroke();
  }
  for (let iz = 0; iz <= nZ; iz++) {
    const wz = bounds.minZ + (bounds.spanZ * iz) / nZ;
    const [px1, py1] = toPx(bounds.minX, wz);
    const [px2, py2] = toPx(bounds.maxX, wz);
    ctx.beginPath();
    ctx.moveTo(px1, py1);
    ctx.lineTo(px2, py2);
    ctx.stroke();
  }
  ctx.restore();

  // Column node dots at interior/perimeter bay intersections
  ctx.fillStyle = "#F8FAFC";
  for (let ix = 0; ix <= nX; ix++) {
    for (let iz = 0; iz <= nZ; iz++) {
      const wx = bounds.minX + (bounds.spanX * (0.1 + (0.8 * ix) / nX));
      const wz = bounds.minZ + (bounds.spanZ * (0.1 + (0.8 * iz) / nZ));
      if (!pointInPolygon(wx, wz, poly)) continue;
      const [px, py] = toPx(wx, wz);
      ctx.fillRect(px - 2, py - 2, 4, 4);
    }
  }

  // Dimension callouts & title block
  ctx.fillStyle = "#94A3B8";
  ctx.font = '600 9.5px "JetBrains Mono", monospace';
  ctx.textAlign = "center";
  ctx.fillText(`${bounds.spanX.toFixed(1)}m × ${bounds.spanZ.toFixed(1)}m PLAN`, cssW * 0.5, 14);

  const st = getEffectiveStatus(b);
  const stMeta = STATUS_COLORS[st] || STATUS_COLORS.safe;
  ctx.textAlign = "left";
  ctx.fillStyle = stMeta.css;
  ctx.fillText(`● ${stMeta.label}`, 10, cssH - 10);
  ctx.textAlign = "right";
  ctx.fillStyle = "#E2E8F0";
  ctx.fillText(`DRIFT ${Number(b.est_drift_pct || 0).toFixed(2)}%`, cssW - 10, cssH - 10);
}

// ---------------------------------------------------------------------------
// API Hydration, Live Triage & Tier 1 -> Tier 2 Handoff
// ---------------------------------------------------------------------------
function applyScenePayload(data, resetCamera = true) {
  state.sceneData = data;
  if (dom.selectSite && data.site_class) dom.selectSite.value = data.site_class;
  if (dom.inpPga && data.pga_g != null) {
    dom.inpPga.value = Number(data.pga_g).toFixed(2);
    if (dom.valPga) dom.valPga.textContent = `${Number(data.pga_g).toFixed(2)} g`;
    updateSliderFill(dom.inpPga);
  }
  if (dom.inpBudget && data.budget_usd != null) {
    dom.inpBudget.value = Math.round(Number(data.budget_usd));
    if (dom.valBudget) dom.valBudget.textContent = formatMoney(data.budget_usd);
    updateSliderFill(dom.inpBudget);
  }
  if (dom.inpLat && data.lat != null) dom.inpLat.value = Number(data.lat).toFixed(4);
  if (dom.inpLon && data.lon != null) dom.inpLon.value = Number(data.lon).toFixed(4);

  if (dom.sourceBadge) {
    const mode = String(data.source_mode || "curated_preset");
    if (mode === "overpass_live") {
      dom.sourceBadge.className = "micro-badge badge-pass";
      dom.sourceBadge.textContent = "OVERPASS LIVE";
    } else if (mode === "offline_synthetic_fallback") {
      dom.sourceBadge.className = "micro-badge badge-amber";
      dom.sourceBadge.textContent = "SYNTHETIC FALLBACK";
    } else {
      dom.sourceBadge.className = "micro-badge badge-cobalt";
      dom.sourceBadge.textContent = "SUNLIT TWIN";
    }
  }

  buildUrbanEnvironment(data);
  rebuildCityBuildings(data);
  renderKpis(data.summary);
  loadGroundTile(data.lat, data.lon);

  if (resetCamera && camera && controls) {
    controls.target.set(0, 6, 0);
    camera.position.set(165, 138, 195);
    state.camFocusTarget = null;
  }

  // Select primary landmark or first building automatically
  const firstLandmark = (data.buildings || []).find((b) => b.landmark) || data.buildings?.[0];
  if (firstLandmark) {
    selectBuilding(firstLandmark.id, false);
  }
}

async function loadPreset(presetId) {
  state.presetId = presetId;
  document.querySelectorAll(".cm-preset-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.preset === presetId);
  });

  const budget = Number(dom.inpBudget?.value || 55000);
  try {
    const resp = await fetch(`/api/city-map/preset/${encodeURIComponent(presetId)}?budget_usd=${budget}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    applyScenePayload(data, true);
  } catch (err) {
    console.error("Failed to load city map preset:", err);
  }
}

async function fetchLiveOsm() {
  const lat = Number(dom.inpLat?.value || 33.7138);
  const lon = Number(dom.inpLon?.value || 73.063);
  const pga_g = Number(dom.inpPga?.value || 0.34);
  const site_class = dom.selectSite?.value || "D";
  const budget_usd = Number(dom.inpBudget?.value || 55000);

  if (dom.btnFetchOsm) {
    dom.btnFetchOsm.disabled = true;
    dom.btnFetchOsm.textContent = "Fetching OSM...";
  }
  try {
    const resp = await fetch("/api/city-map/fetch-osm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lat, lon, radius_m: 280, pga_g, site_class, budget_usd }),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    document.querySelectorAll(".cm-preset-btn").forEach((btn) => btn.classList.remove("active"));
    applyScenePayload(data, true);
    dom.osmPopover?.classList.add("hidden");
    dom.btnOsmToggle?.classList.remove("active");
  } catch (err) {
    console.error("OSM fetch failed:", err);
  } finally {
    if (dom.btnFetchOsm) {
      dom.btnFetchOsm.disabled = false;
      dom.btnFetchOsm.textContent = "Fetch Live OSM";
    }
  }
}

async function runLiveTriage() {
  if (!state.buildings.length) return;
  const pga_g = Number(dom.inpPga?.value || 0.34);
  const site_class = dom.selectSite?.value || "D";
  const budget_usd = Number(dom.inpBudget?.value || 55000);

  try {
    const resp = await fetch("/api/city-map/triage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ buildings: state.buildings, pga_g, site_class, budget_usd }),
    });
    if (!resp.ok) return;
    const data = await resp.json();
    state.buildings = data.buildings || state.buildings;
    if (state.sceneData) {
      state.sceneData.buildings = state.buildings;
      state.sceneData.summary = data.summary;
      state.sceneData.pga_g = pga_g;
      state.sceneData.site_class = site_class;
      state.sceneData.budget_usd = budget_usd;
    }
    for (const b of state.buildings) {
      const entry = buildingEntries.get(b.id);
      if (entry) entry.data = b;
    }
    applyBuildingVisualStates();
    renderKpis(data.summary);

    const sel = buildingEntries.get(state.selectedId)?.data;
    if (sel) {
      renderInspector(sel);
      drawBlueprintCanvas(sel);
    }
  } catch (err) {
    console.warn("Live triage failed:", err);
  }
}

function scheduleTriage() {
  if (state.triageDebounce) clearTimeout(state.triageDebounce);
  state.triageDebounce = setTimeout(runLiveTriage, 60);
}

async function enterTier2FromSelected() {
  const b = buildingEntries.get(state.selectedId)?.data || state.buildings[0];
  if (!b) return;

  const site_class = dom.selectSite?.value || state.sceneData?.site_class || "D";
  const city_id = state.sceneData?.city_id || null;
  const ground_motion_id = state.sceneData?.default_ground_motion_id || null;

  if (dom.btnEnterTier2) {
    dom.btnEnterTier2.disabled = true;
    dom.btnEnterTier2.textContent = "Solving OpenSeesPy Deep Twin...";
  }
  if (dom.tier2Progress) {
    dom.tier2Progress.classList.remove("hidden");
    dom.tier2Progress.textContent = `Synthesizing IFC4 & running OpenSeesPy nonlinear frame for "${b.name}"...`;
  }

  try {
    const resp = await fetch("/api/city-map/enter-tier2", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        building: b,
        ground_motion_id,
        site_class,
        city_id,
        masonry_infill: true,
      }),
    });
    if (!resp.ok) {
      const errJson = await resp.json().catch(() => ({}));
      throw new Error(errJson.detail || `HTTP ${resp.status}`);
    }
    const data = await resp.json();

    // Mark building TIER 2 VERIFIED (COBALT)
    state.tier2VerifiedIds.add(b.id);
    b.tier2_verified = true;
    b.tier2_session_id = data.session_id;
    applyBuildingVisualStates();
    renderInspector(b);
    drawBlueprintCanvas(b);

    if (dom.tier2Progress) {
      dom.tier2Progress.textContent = `Verified in Tier 2 (${data.session_id}). Opening Split Compare...`;
    }
    if (typeof window.loadTier2SessionFromCityMap === "function") {
      await window.loadTier2SessionFromCityMap(data);
    }
  } catch (err) {
    console.error("Tier 2 handoff failed:", err);
    if (dom.tier2Progress) {
      dom.tier2Progress.classList.remove("hidden");
      dom.tier2Progress.textContent = `Tier 2 launch failed: ${String(err.message || err)}`;
    }
  } finally {
    if (dom.btnEnterTier2) {
      dom.btnEnterTier2.disabled = false;
      dom.btnEnterTier2.innerHTML = "Launch Real OpenSeesPy Deep Twin (Tier 2) &rarr;";
    }
  }
}

// ---------------------------------------------------------------------------
// Animation Loop (Traveling Seismic Wave + Smooth Camera Focus)
// ---------------------------------------------------------------------------
function animate(nowMs) {
  if (!state.active) {
    state.rafId = null;
    return;
  }
  state.rafId = requestAnimationFrame(animate);

  const dt = state.lastFrameMs ? Math.min(0.05, (nowMs - state.lastFrameMs) / 1000) : 0.016;
  state.lastFrameMs = nowMs;

  if (state.camFocusTarget && controls) {
    controls.target.lerp(state.camFocusTarget, 0.12);
    if (controls.target.distanceTo(state.camFocusTarget) < 0.25) {
      state.camFocusTarget = null;
    }
  }

  if (state.shakeActive) {
    state.shakeTime += dt;
    const t = state.shakeTime;
    const pga = Number(dom.inpPga?.value || 0.34);
    for (const entry of buildingEntries.values()) {
      const b = entry.data;
      const st = getEffectiveStatus(b);
      const wavePhase = t * 10.5 - (entry.cx * 0.032 + entry.cz * 0.024);
      const wave = Math.sin(wavePhase) + 0.45 * Math.sin(wavePhase * 1.9 + 0.8);
      const driftRatio = Math.max(0.35, Number(b.est_drift_pct || 1.0));
      const damping = st === "funded" || st === "tier2_verified" ? 0.28 : 1.0;
      const amp = (0.012 + pga * 0.038) * Math.min(2.4, driftRatio * 0.65) * damping;

      entry.swayPivot.rotation.z = wave * amp;
      entry.swayPivot.rotation.x = Math.cos(wavePhase * 0.85) * amp * 0.55;
      if (st === "critical") {
        entry.ringMesh.material.opacity = 0.55 + 0.42 * Math.abs(Math.sin(t * 6.5));
      }
    }
  } else {
    for (const entry of buildingEntries.values()) {
      if (Math.abs(entry.swayPivot.rotation.z) > 1e-4 || Math.abs(entry.swayPivot.rotation.x) > 1e-4) {
        entry.swayPivot.rotation.z *= 0.82;
        entry.swayPivot.rotation.x *= 0.82;
      }
    }
  }

  controls?.update();
  renderer?.render(scene, camera);
  projectLandmarkPins();
}

// ---------------------------------------------------------------------------
// Event Wiring & Public Workspace Hooks
// ---------------------------------------------------------------------------
function bindEvents() {
  dom.presetStrip?.querySelectorAll(".cm-preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pid = btn.dataset.preset;
      if (pid) loadPreset(pid);
    });
  });

  dom.btnOsmToggle?.addEventListener("click", () => {
    const isHidden = dom.osmPopover?.classList.toggle("hidden");
    dom.btnOsmToggle?.classList.toggle("active", !isHidden);
  });

  dom.btnFetchOsm?.addEventListener("click", fetchLiveOsm);

  dom.btnLayerFacades?.addEventListener("click", () => {
    state.layerMode = "facades";
    dom.btnLayerFacades?.classList.add("active");
    dom.btnLayerRisk?.classList.remove("active");
    applyBuildingVisualStates();
  });

  dom.btnLayerRisk?.addEventListener("click", () => {
    state.layerMode = "risk";
    dom.btnLayerRisk?.classList.add("active");
    dom.btnLayerFacades?.classList.remove("active");
    applyBuildingVisualStates();
  });

  dom.btnSatGround?.addEventListener("click", () => {
    state.satGround = !state.satGround;
    dom.btnSatGround?.classList.toggle("active", state.satGround);
    if (state.sceneData) {
      loadGroundTile(state.sceneData.lat, state.sceneData.lon);
      buildUrbanEnvironment(state.sceneData);
    }
  });

  dom.btnShake?.addEventListener("click", () => {
    state.shakeActive = !state.shakeActive;
    state.shakeTime = 0;
    dom.btnShake?.classList.toggle("active", state.shakeActive);
    dom.btnShake.textContent = state.shakeActive ? "STOP SHAKE" : "SHAKE CITY";
    if (!state.shakeActive) applyBuildingVisualStates();
  });

  dom.selectSite?.addEventListener("change", runLiveTriage);

  dom.inpPga?.addEventListener("input", () => {
    const v = Number(dom.inpPga.value || 0.34);
    if (dom.valPga) dom.valPga.textContent = `${v.toFixed(2)} g`;
    updateSliderFill(dom.inpPga);
    scheduleTriage();
  });

  dom.inpBudget?.addEventListener("input", () => {
    const v = Number(dom.inpBudget.value || 55000);
    if (dom.valBudget) dom.valBudget.textContent = formatMoney(v);
    updateSliderFill(dom.inpBudget);
    scheduleTriage();
  });

  document.querySelectorAll(".cm-filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.filterMode = btn.dataset.filter || "all";
      document.querySelectorAll(".cm-filter-btn").forEach((b) => b.classList.toggle("active", b === btn));
      applyBuildingVisualStates();
    });
  });

  dom.btnEnterTier2?.addEventListener("click", enterTier2FromSelected);

  updateSliderFill(dom.inpPga);
  updateSliderFill(dom.inpBudget);
}

bindEvents();

window.setCityMapActive = function setCityMapActive(active) {
  state.active = Boolean(active);
  if (state.active) {
    initThreeScene();
    handleResize();
    if (!state.sceneData) {
      loadPreset(state.presetId);
    }
    if (!state.rafId) {
      state.lastFrameMs = 0;
      state.rafId = requestAnimationFrame(animate);
    }
  } else {
    state.shakeActive = false;
    if (dom.btnShake) {
      dom.btnShake.classList.remove("active");
      dom.btnShake.textContent = "SHAKE CITY";
    }
    if (state.rafId) {
      cancelAnimationFrame(state.rafId);
      state.rafId = null;
    }
  }
};

window.refreshCityMapCurrency = function refreshCityMapCurrency(curr) {
  state.currency = curr === "PKR" ? "PKR" : "USD";
  if (dom.inpBudget && dom.valBudget) {
    dom.valBudget.textContent = formatMoney(Number(dom.inpBudget.value || 55000));
  }
  const sel = buildingEntries.get(state.selectedId)?.data;
  if (sel) {
    renderInspector(sel);
    drawBlueprintCanvas(sel);
  }
};
