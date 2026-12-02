/**
 * Shared procedural canvas facade textures for Tier 1 (City Map) and Tier 2 (Building Audit).
 * Both static/city_map.js and static/app.js import from this module so building walls,
 * window mullions, storefronts, and parapets render identically across tiers.
 */

export const FACADE_STYLES = Object.freeze([
  "modern_glass",
  "university_campus",
  "soft_story_plaza",
  "civic_clinic",
  "residential_block",
]);

const _facadeTextureCache = new Map();
const _sharedTextures = new WeakSet();

const STYLE_PALETTES = {
  modern_glass: {
    wall: "#2B4C6F",
    spandrel: "#1E293B",
    glassTop: "#60A5FA",
    glassBot: "#1E3A5F",
    mullion: "#CBD5E1",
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

/**
 * Returns true if the given Three.js texture is managed by the shared facade cache
 * and must not be disposed during scene/mesh teardowns.
 */
export function isSharedFacadeTexture(tex) {
  return Boolean(tex && (_sharedTextures.has(tex) || tex.userData?.isSharedFacadeTexture));
}

/**
 * Build or retrieve a cached Three.js CanvasTexture for the requested architectural style.
 * Accepts getSharedFacadeTexture(style, THREE, rawStories?) or (style, rawStories, THREE).
 */
export function getSharedFacadeTexture(style, threeOrStories, maybeThreeOrStories) {
  let THREE = threeOrStories;
  let rawStories = maybeThreeOrStories;

  if (typeof threeOrStories === "number" || threeOrStories == null) {
    if (maybeThreeOrStories && typeof maybeThreeOrStories === "object") {
      rawStories = threeOrStories;
      THREE = maybeThreeOrStories;
    } else if (typeof globalThis !== "undefined" && globalThis.THREE) {
      rawStories = threeOrStories;
      THREE = globalThis.THREE;
    }
  }

  if (!THREE || typeof THREE.CanvasTexture !== "function") {
    throw new Error("getSharedFacadeTexture requires a valid THREE module reference.");
  }

  const stories = Math.max(2, Math.min(8, Math.round(Number(rawStories) || 4)));
  const normStyle = STYLE_PALETTES[style] ? style : "soft_story_plaza";
  const cacheKey = `${normStyle}_${stories}`;

  if (_facadeTextureCache.has(cacheKey)) {
    return _facadeTextureCache.get(cacheKey);
  }

  const W = 256;
  const H = 512;
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");

  const s = STYLE_PALETTES[normStyle];
  const floorH = H / stories;

  // Base wall fill; canvas Y=0 is roof (v=1), Y=H is ground (v=0)
  ctx.fillStyle = s.wall;
  ctx.fillRect(0, 0, W, H);

  for (let fl = 0; fl < stories; fl++) {
    const yBottom = H - fl * floorH;
    const yTop = yBottom - floorH;
    const isGround = fl === 0;

    if (normStyle === "modern_glass") {
      const grad = ctx.createLinearGradient(0, yTop, 0, yBottom);
      grad.addColorStop(0, isGround ? "#93C5FD" : s.glassTop);
      grad.addColorStop(1, isGround ? "#1D4ED8" : s.glassBot);
      ctx.fillStyle = grad;
      ctx.fillRect(0, yTop, W, floorH);

      // Horizontal spandrel band
      ctx.fillStyle = s.spandrel;
      ctx.fillRect(0, yTop, W, floorH * (isGround ? 0.14 : 0.24));

      // Vertical aluminum mullions (4 bays)
      ctx.fillStyle = s.mullion;
      for (let b = 0; b <= 4; b++) {
        const x = (b * W) / 4;
        ctx.fillRect(Math.max(0, x - 2), yTop, 4, floorH);
      }
      if (isGround) {
        ctx.fillStyle = "rgba(255, 255, 255, 0.28)";
        ctx.fillRect(8, yTop + floorH * 0.25, W - 16, floorH * 0.68);
      }
    } else if (normStyle === "university_campus") {
      ctx.fillStyle = isGround ? s.plinth : fl % 2 === 0 ? s.wall : s.brick;
      ctx.fillRect(0, yTop, W, floorH);

      const cols = 4;
      const bayW = W / cols;
      for (let b = 0; b < cols; b++) {
        const bx = b * bayW;
        ctx.fillStyle = s.mullion;
        ctx.fillRect(bx, yTop, 10, floorH);

        const grad = ctx.createLinearGradient(0, yTop + floorH * 0.24, 0, yBottom - floorH * 0.16);
        grad.addColorStop(0, s.glassBot);
        grad.addColorStop(1, s.glassTop);
        ctx.fillStyle = grad;
        ctx.fillRect(bx + 12, yTop + floorH * 0.24, bayW - 20, floorH * (isGround ? 0.68 : 0.56));
      }
      ctx.fillStyle = "#EFEAE2";
      ctx.fillRect(0, yTop, W, floorH * 0.15);
    } else if (normStyle === "soft_story_plaza") {
      if (isGround) {
        // Open pilotis / retail void with exposed ground RC columns
        ctx.fillStyle = s.pilotisVoid;
        ctx.fillRect(0, yTop, W, floorH);
        ctx.fillStyle = s.signBand;
        ctx.fillRect(0, yTop, W, floorH * 0.18);
        ctx.fillStyle = "rgba(255, 255, 255, 0.72)";
        ctx.fillRect(14, yTop + floorH * 0.05, W - 28, floorH * 0.07);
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

        ctx.fillStyle = s.glassBot;
        ctx.fillRect(10, yTop + floorH * 0.22, W - 20, floorH * 0.52);
        ctx.fillStyle = s.glassTop;
        ctx.fillRect(10, yTop + floorH * 0.22, W - 20, floorH * 0.18);

        ctx.fillStyle = s.wall;
        for (let b = 1; b < 4; b++) {
          ctx.fillRect((b * W) / 4 - 3, yTop + floorH * 0.22, 6, floorH * 0.52);
        }
      }
    } else if (normStyle === "civic_clinic") {
      ctx.fillStyle = isGround ? s.plinth : s.wall;
      ctx.fillRect(0, yTop, W, floorH);
      ctx.fillStyle = s.accent;
      ctx.fillRect(0, yTop, W, floorH * (isGround ? 0.22 : 0.12));

      const cols = 4;
      const bayW = W / cols;
      for (let b = 0; b < cols; b++) {
        const bx = b * bayW;
        ctx.fillStyle = s.glassBot;
        ctx.fillRect(bx + 10, yTop + floorH * 0.3, bayW - 20, floorH * 0.48);
        ctx.fillStyle = "rgba(255, 255, 255, 0.22)";
        ctx.fillRect(bx + 12, yTop + floorH * 0.32, bayW - 24, floorH * 0.12);
      }
      if (isGround) {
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
        ctx.strokeStyle = "#F8FAFC";
        ctx.lineWidth = 2;
        ctx.strokeRect(bx + 14, yTop + floorH * 0.24, bayW - 28, floorH * 0.52);
      }
    }
  }

  // Crisp roof cornice / parapet band at top of canvas (v=1)
  ctx.fillStyle = s.parapet || "#E2E8F0";
  ctx.fillRect(0, 0, W, 10);

  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.ClampToEdgeWrapping;
  if ("SRGBColorSpace" in THREE) {
    tex.colorSpace = THREE.SRGBColorSpace;
  }
  tex.anisotropy = 4;
  tex.userData = {
    ...(tex.userData || {}),
    isSharedFacadeTexture: true,
    facadeStyle: normStyle,
    stories,
  };

  // Prevent accidental disposal by generic scene cleanup loops
  const originalDispose = tex.dispose.bind(tex);
  tex._forceDisposeShared = originalDispose;
  tex.dispose = () => {};

  _sharedTextures.add(tex);
  _facadeTextureCache.set(cacheKey, tex);
  return tex;
}
