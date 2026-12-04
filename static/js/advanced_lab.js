/* SeismicGuard Advanced Engineering & Field Suite drawer (#16/#18 UI).
 * Classic browser script -> window.SGLab. Talks to the /api/* routes owned by api-platform.
 * Rendering is deliberately tolerant of missing keys and always offers the raw JSON. */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };
  var tr = function (s) { return window.SGI18n ? window.SGI18n.t(s) : s; };

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function num(v, d) {
    var n = Number(v);
    if (v == null || !isFinite(n)) return "—";
    return n.toFixed(d == null ? 2 : d);
  }
  function first(obj, keys) {
    if (!obj) return undefined;
    for (var i = 0; i < keys.length; i++) {
      if (obj[keys[i]] !== undefined && obj[keys[i]] !== null) return obj[keys[i]];
    }
    return undefined;
  }
  function appState() { return (window.SGApp && window.SGApp.state) || {}; }

  function authHeaders() {
    var h = { "Content-Type": "application/json" };
    var tok = window.SGAuth && window.SGAuth.getToken && window.SGAuth.getToken();
    if (tok) h["Authorization"] = "Bearer " + tok;
    return h;
  }

  async function api(method, url, body) {
    var opts = { method: method, headers: authHeaders() };
    if (body !== undefined && method !== "GET") opts.body = JSON.stringify(body);
    var resp = await fetch(url, opts);
    var data = null;
    try { data = await resp.json(); } catch (e) { data = null; }
    if (!resp.ok) {
      var detail = data && (data.detail || data.error);
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail || data || resp.status));
    }
    return data;
  }

  /** Common request context: active session/run if any, else the chosen archetype. */
  function ctx() {
    var s = appState();
    var c = {};
    if (s.activeSessionId) c.session_id = s.activeSessionId;
    if (s.activeRun && s.activeRun.run_id) c.run_id = s.activeRun.run_id;
    if (!c.session_id) {
      var sel = $("select-archetype");
      c.archetype_id = (sel && sel.value) || "lahore_soft_story_3f";
    }
    var site = $("select-site-class");
    if (site && site.value) c.site_class = site.value;
    return c;
  }
  function gmId() {
    var sel = $("select-gm");
    return (sel && sel.value) || "muzaffarabad_2005_z4";
  }

  function setBusy(btn, busy, label) {
    if (!btn) return;
    if (busy) { btn.dataset.lab = btn.textContent; btn.textContent = label || "…"; btn.disabled = true; }
    else { btn.textContent = btn.dataset.lab || btn.textContent; btn.disabled = false; }
  }
  function out(id, html) { var e = $(id); if (e) { e.innerHTML = html; if (window.SGI18n) window.SGI18n.applyDom(e); } }
  function err(id, e) { out(id, '<div class="lab-error mono-xs">' + esc(e.message || e) + "</div>"); }
  function rawBlock(data) {
    return '<details class="lab-raw"><summary class="mono-xs muted">JSON</summary><pre class="mono-xs">' +
      esc(JSON.stringify(data, null, 2).slice(0, 6000)) + "</pre></details>";
  }
  function kv(label, value, cls) {
    return '<div class="lab-kv"><span class="muted">' + esc(label) + '</span><span class="mono-xs ' + (cls || "") + '">' + esc(value) + "</span></div>";
  }
  function bar(label, pct, cls) {
    var w = Math.max(2, Math.min(100, pct));
    return '<div class="lab-bar-row"><span class="mono-xs lab-bar-lbl">' + esc(label) +
      '</span><span class="lab-bar-track"><span class="lab-bar-fill ' + (cls || "") + '" style="width:' + w.toFixed(1) + '%"></span></span></div>';
  }

  // ---------------------------------------------------------------- tabs
  var TABS = ["retrofit", "hazard", "optimize", "losses", "shm"];
  function showTab(name) {
    TABS.forEach(function (t) {
      var b = $("labtab-" + t), p = $("labpanel-" + t);
      if (b) b.classList.toggle("active", t === name);
      if (p) p.classList.toggle("hidden", t !== name);
    });
  }
  function toggleDrawer(force) {
    var d = $("adv-lab-drawer");
    if (!d) return;
    var show = force === undefined ? d.classList.contains("hidden") : force;
    d.classList.toggle("hidden", !show);
    var b = $("btn-adv-lab");
    if (b) b.classList.toggle("active", show);
  }

  // ------------------------------------------------------------ retrofit
  var RETROFIT_OPTIONS = [
    { id: "FRPWrap", key: "frp_wraps", label: "CFRP Wrap", mk: function (s) { return { story: s, layers: 2, fiber_type: "CFRP" }; } },
    { id: "SteelJacket", key: "steel_jackets", label: "Steel Jacket", mk: function (s) { return { story: s, plate_thickness_mm: 8.0, fy_mpa: 250.0 }; } },
    { id: "ShearWall", key: "shear_walls", label: "Shear Wall", mk: function (s) { return { story: s, axis: "X", bay_index: 0, grid_line: 0, thickness_m: 0.2 }; } },
    { id: "BRB", key: "brbs", label: "BRB", mk: function (s) { return { story: s, axis: "X", bay_index: 0, grid_line: 0, pattern: "DIAGONAL", core_area_cm2: 20.0 }; } },
    { id: "Ferrocement", key: "ferrocement", label: "Ferrocement", mk: function (s) { return { story: s, mesh_layers: 2, mortar_thickness_mm: 25.0 }; } },
    { id: "FoundationEnlargement", key: "footing_enlargements", label: "Footing Enlargement", mk: function () { return { footing_width_m: 2.4, footing_depth_m: 0.6, micro_piles: 4 }; } },
  ];

  function buildRetrofitOptionsUi() {
    var host = $("lab-retrofit-options");
    if (!host) return;
    host.innerHTML = RETROFIT_OPTIONS.map(function (o) {
      return '<label class="lab-opt"><input type="checkbox" id="chk-rt-' + o.id + '" /><span>' + esc(o.label) +
        '</span><span class="mono-xs muted">' + o.id + "</span></label>";
    }).join("");
  }

  function dcrBadge(label, v) {
    if (v == null || !isFinite(Number(v))) return "";
    var n = Number(v);
    var cls = n > 1.0 ? "badge-fail" : n > 0.85 ? "badge-amber" : "badge-pass";
    return '<span class="micro-badge ' + cls + '">' + esc(label) + " " + n.toFixed(2) + "</span>";
  }

  async function runExpandedRetrofit() {
    var s = appState();
    if (!s.activeSessionId) { out("lab-retrofit-out", '<div class="lab-error mono-xs">Run Quick Compare first to open a session.</div>'); return; }
    var story = Number(($("lab-rt-story") || {}).value) || 1;
    var plan = (s.activeRun && s.activeRun.plan) || {};
    var body = {
      braces: plan.braces || (s.activeRun && s.activeRun.braces) || [],
      dampers: plan.dampers || (s.activeRun && s.activeRun.dampers) || [],
      jackets: plan.jackets || (s.activeRun && s.activeRun.jackets) || [],
      base_isolation: plan.base_isolation || (s.activeRun && s.activeRun.base_isolation) || null,
      label: "Advanced Retrofit Suite",
      base_run_id: (s.activeRun && s.activeRun.run_id) || null,
      ssi_enabled: Boolean(($("chk-ssi") || {}).checked),
      shear_checks_enabled: Boolean(($("chk-shear-checks") || {}).checked),
    };
    RETROFIT_OPTIONS.forEach(function (o) {
      if (($("chk-rt-" + o.id) || {}).checked) body[o.key] = [o.mk(story)];
    });
    var btn = $("btn-lab-run-retrofit");
    setBusy(btn, true, "Simulating…");
    try {
      var data = await api("POST", "/api/sessions/" + encodeURIComponent(s.activeSessionId) + "/simulate-custom", body);
      var run = data.run || {};
      var sm = run.summary || {};
      var html = '<div class="lab-badges">' +
        dcrBadge("Shear DCR", first(sm, ["max_shear_dcr"])) +
        dcrBadge("Joint DCR", first(sm, ["max_joint_dcr"])) +
        '<span class="micro-badge ' + (sm.passes_code ? "badge-pass" : "badge-fail") + '">' + (sm.passes_code ? "PASS" : "FAIL") + "</span></div>" +
        kv("Max drift %", num(sm.max_drift_pct, 3)) + kv("Cost USD", num(sm.cost_usd, 0)) +
        kv("T1 (s)", num(first(sm, ["t1_s", "T1_s", "period_s"]), 3));
      if (body.ssi_enabled) {
        html += kv("SSI period elongation", num(sm.ssi_period_elongation_ratio, 3) + "×") +
          kv("Footing rotation (rad)", num(sm.peak_footing_rotation_rad, 5)) +
          kv("Footing settlement (mm)", num(sm.peak_footing_settlement_mm, 2));
      }
      out("lab-retrofit-out", html + rawBlock(sm));
      var bf = (sm.brittle_shear_failures || []).concat(sm.joint_failures || []);
      if (bf.length) out("lab-retrofit-out", $("lab-retrofit-out").innerHTML + '<div class="lab-error mono-xs">' + bf.length + " brittle shear/joint failure(s) flagged</div>");
      document.dispatchEvent(new CustomEvent("sg:run-created", { detail: data }));
    } catch (e) { err("lab-retrofit-out", e); }
    finally { setBusy(btn, false); }
  }

  // --------------------------------------------------------- hazard / UQ
  async function runRecordSuite() {
    var btn = $("btn-lab-run-suite");
    setBusy(btn, true, "Selecting…");
    try {
      var body = Object.assign(ctx(), { n_records: 7, evaluate: true, risk_category: ($("select-risk-category") || {}).value || "II" });
      var city = ($("select-city") || {}).value;
      if (city) body.city_id = city;
      var data = await api("POST", "/api/hazard/suite", body);
      var recs = first(data, ["records", "suite", "selected_records"]) || [];
      var rows = recs.map(function (r) {
        return "<tr><td>" + esc(first(r, ["name", "record_id", "id"])) + "</td><td>" + num(first(r, ["scale_factor", "scale"]), 2) +
          "</td><td>" + num(first(r, ["pga_g", "scaled_pga_g"]), 3) + "</td><td>" + num(first(r, ["max_drift_pct", "peak_drift_pct"]), 3) + "</td></tr>";
      }).join("");
      var stats = first(data, ["statistics", "summary", "evaluation"]) || {};
      out("lab-suite-out",
        (rows ? '<table class="lab-table mono-xs"><thead><tr><th>Record</th><th>SF</th><th>PGA g</th><th>Drift %</th></tr></thead><tbody>' + rows + "</tbody></table>" : "") +
        kv("Mean drift %", num(first(stats, ["mean_drift_pct", "mean_max_drift_pct"]), 3)) +
        kv("Governing (ASCE 7 mean of 7)", String(first(stats, ["passes", "passes_code", "governing_pass"]) !== undefined ? first(stats, ["passes", "passes_code", "governing_pass"]) : "—")) +
        rawBlock(data));
    } catch (e) { err("lab-suite-out", e); }
    finally { setBusy(btn, false); }
  }

  function bandSvg(p16, p50, p84, label) {
    var lo = Math.min(p16, p50, p84), hi = Math.max(p16, p50, p84);
    var span = (hi - lo) || 1;
    var pad = span * 0.25, a = lo - pad, b = hi + pad, W = 300;
    var x = function (v) { return ((v - a) / (b - a)) * W; };
    return '<svg class="lab-band" viewBox="0 0 ' + W + ' 44" role="img" aria-label="' + esc(label) + '">' +
      '<line x1="0" y1="26" x2="' + W + '" y2="26" stroke="#CBD2DC"/>' +
      '<rect x="' + x(p16).toFixed(1) + '" y="16" width="' + Math.max(2, x(p84) - x(p16)).toFixed(1) + '" height="20" fill="#DBEAFE" stroke="#1D4ED8"/>' +
      '<line x1="' + x(p50).toFixed(1) + '" y1="12" x2="' + x(p50).toFixed(1) + '" y2="40" stroke="#181C24" stroke-width="2"/>' +
      '<text x="' + x(p16).toFixed(1) + '" y="10" font-size="9" text-anchor="middle" fill="#64748B">P16 ' + p16.toFixed(2) + "</text>" +
      '<text x="' + x(p50).toFixed(1) + '" y="43" font-size="9" text-anchor="middle" fill="#111827">P50 ' + p50.toFixed(2) + "</text>" +
      '<text x="' + x(p84).toFixed(1) + '" y="10" font-size="9" text-anchor="middle" fill="#64748B">P84 ' + p84.toFixed(2) + "</text></svg>";
  }

  function findPercentiles(d) {
    // Accepts {p16,p50,p84}, {percentiles:{...}} or per-metric dicts.
    var p = first(d, ["max_drift_pct", "drift", "drift_pct", "percentiles", "confidence_bands"]);
    var cand = [d, p, first(p || {}, ["max_drift_pct", "drift_pct"])];
    for (var i = 0; i < cand.length; i++) {
      var c = cand[i];
      if (c && c.p16 != null && c.p50 != null && c.p84 != null) return { p16: +c.p16, p50: +c.p50, p84: +c.p84 };
      if (c && c.P16 != null && c.P50 != null && c.P84 != null) return { p16: +c.P16, p50: +c.P50, p84: +c.P84 };
    }
    return null;
  }

  async function runUq() {
    var btn = $("btn-lab-run-uq");
    setBusy(btn, true, "Sampling…");
    try {
      var n = Number(($("lab-uq-n") || {}).value) || 16;
      var body = Object.assign(ctx(), { ground_motion_id: gmId(), n_samples: n, seed: 42 });
      var data = await api("POST", "/api/uq/run", body);
      var html = "";
      var pc = findPercentiles(data) || findPercentiles(first(data, ["statistics", "summary", "results"]) || {});
      if (pc) html += bandSvg(pc.p16, pc.p50, pc.p84, "Drift confidence band");
      var cp = first(data, ["prob_exceed_cp_pct", "collapse_probability", "p_collapse", "pf"]);
      if (cp != null) html += kv("Collapse probability", num(cp, 1) + " %");
      var sens = first(data, ["sensitivity", "tornado", "sensitivities"]) || [];
      if (!Array.isArray(sens)) sens = Object.keys(sens).map(function (k) { return { parameter: k, value: sens[k] }; });
      var vals = sens.map(function (s) { return Math.abs(Number(first(s, ["tornado_swing_drift_pct", "sobol_index", "abs_rank_correlation", "swing", "sensitivity", "value", "spearman", "rank_corr", "index"]) || 0)); });
      var mx = Math.max.apply(null, vals.concat([1e-9]));
      html += sens.slice(0, 8).map(function (s, i) { return bar(first(s, ["parameter", "label", "name", "variable"]) || "?", (vals[i] / mx) * 100); }).join("");
      out("lab-uq-out", html + rawBlock(data));
    } catch (e) { err("lab-uq-out", e); }
    finally { setBusy(btn, false); }
  }

  // ----------------------------------------------- optimizer / code RAG
  async function runNsga2() {
    var btn = $("btn-lab-run-nsga2");
    setBusy(btn, true, "Evolving…");
    try {
      var body = Object.assign(ctx(), { ground_motion_id: gmId(), pop_size: 8, generations: 3, seed: 42,
        forbid_story1_braces: Boolean(($("chk-no-s1-braces") || {}).checked) });
      var data = await api("POST", "/api/optimize/nsga2", body);
      var front = first(data, ["pareto_front", "front", "pareto"]) || [];
      var rows = front.slice(0, 10).map(function (r, i) {
        return "<tr><td>" + (i + 1) + "</td><td>" + num(first(r, ["max_drift_pct", "drift_pct", "drift"]), 3) + "</td><td>" +
          num(first(r, ["cost_usd", "cost"]), 0) + "</td><td>" + num(first(r, ["embodied_carbon_kg_co2e", "carbon_kg", "co2e_kg"]), 0) + "</td></tr>";
      }).join("");
      out("lab-nsga-out", (rows ? '<table class="lab-table mono-xs"><thead><tr><th>#</th><th>Drift %</th><th>Cost $</th><th>CO₂e kg</th></tr></thead><tbody>' + rows + "</tbody></table>" : "") + rawBlock(data));
    } catch (e) { err("lab-nsga-out", e); }
    finally { setBusy(btn, false); }
  }

  async function searchCodes() {
    var q = (($("inp-code-query") || {}).value || "").trim() || "soft story drift limit";
    var btn = $("btn-lab-search-codes");
    setBusy(btn, true, "…");
    try {
      var data = await api("GET", "/api/codes/search?q=" + encodeURIComponent(q) + "&top_k=5");
      var cl = first(data, ["clauses", "results"]) || [];
      out("lab-codes-out", cl.map(function (c) {
        return '<div class="lab-clause"><div class="mono-xs"><b>' + esc(first(c, ["standard", "code", "source"]) || "") + " " +
          esc(first(c, ["clause_id", "clause", "id", "section"]) || "") + '</b> <span class="muted">' + num(first(c, ["score", "similarity"]), 2) +
          "</span></div><div>" + esc(first(c, ["text", "verbatim", "content"]) || "") + "</div></div>";
      }).join("") || '<div class="mono-xs muted">No clauses.</div>');
    } catch (e) { err("lab-codes-out", e); }
    finally { setBusy(btn, false); }
  }

  async function runEval() {
    var btn = $("btn-lab-run-eval");
    setBusy(btn, true, "Evaluating…");
    try {
      var data = await api("POST", "/api/agent/eval", {});
      var score = Number(data.overall_score_pct);
      out("lab-eval-out", '<span class="micro-badge ' + (score >= 80 ? "badge-pass" : "badge-amber") + '">' + num(score, 1) + "%</span>" +
        ((data.scenarios || []).map(function (s) {
          return kv(first(s, ["title", "scenario_id", "name", "id"]) || "scenario", first(s, ["scenario_score_pct", "passes_code", "passed", "score_pct", "score"]));
        }).join("")) + rawBlock(data));
    } catch (e) { err("lab-eval-out", e); }
    finally { setBusy(btn, false); }
  }

  // --------------------------------------------- losses / ATC-20 / SHM
  async function runFemaP58() {
    var btn = $("btn-lab-run-p58");
    setBusy(btn, true, "Computing…");
    try {
      var body = Object.assign(ctx(), { occupancy_type: ($("select-occupancy") || {}).value || "commercial" });
      var data = await api("POST", "/api/losses/fema-p58", body);
      var cell = function (d, title) {
        if (!d) return "";
        var cas = d.casualties || {};
        var rd = d.redi_recovery || {};
        return '<div class="lab-card-col"><div class="section-label">' + title + "</div>" +
          kv("Repair cost (PKR)", Math.round(d.expected_repair_cost_pkr || 0).toLocaleString()) +
          kv("Repair cost (USD)", Math.round(d.expected_repair_cost_usd || 0).toLocaleString()) +
          kv("Deaths (exp.)", num(first(cas, ["expected_fatalities", "expected_deaths", "deaths", "fatalities"]), 2)) +
          kv("Injuries (exp.)", num(first(cas, ["expected_injuries", "injuries"]), 2)) +
          kv("Re-occupancy (days)", num(rd.reoccupancy_days, 0)) +
          kv("Functional recovery (days)", num(rd.functional_recovery_days, 0)) +
          kv("Full recovery (days)", num(rd.full_recovery_days, 0)) + "</div>";
      };
      var cmp = data.comparison || {};
      out("lab-p58-out", '<div class="lab-two-col">' + cell(data.baseline, "Baseline") + cell(data.retrofit, "Retrofit") + "</div>" +
        kv("Net lives saved", num(cmp.net_lives_saved, 2)) + kv("Downtime avoided (days)", num(cmp.downtime_days_avoided, 0)) +
        kv("Benefit–cost ratio", num(cmp.benefit_cost_ratio, 2)) + rawBlock(data));
    } catch (e) { err("lab-p58-out", e); }
    finally { setBusy(btn, false); }
  }

  function placardUi(res) {
    var color = String(res.tag_color || "").toUpperCase();
    var cls = color === "RED" ? "placard-red" : color === "YELLOW" ? "placard-yellow" : "placard-green";
    var urdu = { GREEN: "محفوظ", YELLOW: "محدود استعمال", RED: "خطرناک" }[color] || "";
    return '<div class="atc-placard ' + cls + '"><div class="atc-placard-title">' + esc(res.placard || color) +
      '</div><div class="atc-placard-ur" dir="rtl" lang="ur">' + esc(urdu) + "</div></div>";
  }

  async function runAtc20() {
    var btn = $("btn-lab-run-atc20");
    setBusy(btn, true, "Tagging…");
    try {
      var obs = {
        crack_width_mm: Number(($("lab-obs-crack") || {}).value) || 0,
        residual_drift_pct: Number(($("lab-obs-drift") || {}).value) || 0,
        column_spalling: Boolean(($("lab-obs-spall") || {}).checked),
        rebar_buckling: Boolean(($("lab-obs-buckle") || {}).checked),
        falling_hazard: Boolean(($("lab-obs-fall") || {}).checked),
      };
      var data = await api("POST", "/api/post-eq/atc20", Object.assign(ctx(), { damage_observations: obs }));
      var chk = (data.criteria_checklist || []).map(function (c) {
        return kv(first(c, ["title", "criterion_id", "criterion", "name", "label"]) || "", String(first(c, ["triggered_tag", "severity", "status", "result", "triggered"])));
      }).join("");
      out("lab-atc-out", placardUi(data) + chk +
        (data.urgent_actions ? '<ul class="lab-list mono-xs">' + data.urgent_actions.map(function (a) { return "<li>" + esc(a) + "</li>"; }).join("") + "</ul>" : "") + rawBlock(data));
    } catch (e) { err("lab-atc-out", e); }
    finally { setBusy(btn, false); }
  }

  async function runPrioritize() {
    var btn = $("btn-lab-prioritize");
    setBusy(btn, true, "…");
    try {
      var data = await api("POST", "/api/post-eq/prioritize", { epicenter_pga_g: 0.35 });
      var rows = (data.prioritized_buildings || []).slice(0, 8).map(function (b) {
        return "<tr><td>" + esc(b.rank) + "</td><td>" + esc(first(b, ["name", "building_id"])) + "</td><td>" + esc(b.urgency_tier) + "</td><td>" + esc(b.assigned_team) + "</td></tr>";
      }).join("");
      out("lab-prio-out", '<table class="lab-table mono-xs"><thead><tr><th>#</th><th>Building</th><th>Tier</th><th>Team</th></tr></thead><tbody>' + rows + "</tbody></table>");
    } catch (e) { err("lab-prio-out", e); }
    finally { setBusy(btn, false); }
  }

  var shmCsv = null;
  function sparkline(vals, w, h) {
    if (!vals || !vals.length) return "";
    var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals), sp = (mx - mn) || 1;
    var step = Math.max(1, Math.floor(vals.length / w));
    var pts = [];
    for (var i = 0; i < vals.length; i += step) pts.push(((i / vals.length) * w).toFixed(1) + "," + (h - ((vals[i] - mn) / sp) * h).toFixed(1));
    return '<svg class="lab-spark" viewBox="0 0 ' + w + " " + h + '"><polyline fill="none" stroke="#1D4ED8" stroke-width="1" points="' + pts.join(" ") + '"/></svg>';
  }

  async function loadShmSample() {
    var btn = $("btn-lab-shm-sample");
    setBusy(btn, true, "…");
    try {
      var data = await api("GET", "/api/shm/sample?true_f1_hz=2.35&duration_s=20.0&fs_hz=100.0");
      shmCsv = first(data, ["csv_text"]) || (data.recording && data.recording.csv_text) || null;
      out("lab-shm-out", kv("Sample loaded", shmCsv ? "csv_text ready" : "signal preview only") +
        sparkline(first(data, ["ax"]) || (data.recording || {}).ax, 300, 40) + rawBlock(data));
    } catch (e) { err("lab-shm-out", e); }
    finally { setBusy(btn, false); }
  }

  function readShmFile(file) {
    var r = new FileReader();
    r.onload = function () { shmCsv = String(r.result || ""); out("lab-shm-out", kv("Loaded file", file.name + " (" + shmCsv.length + " chars)")); };
    r.readAsText(file);
  }

  async function calibrateShm() {
    var btn = $("btn-lab-shm-calibrate");
    setBusy(btn, true, "Calibrating…");
    try {
      var body = Object.assign(ctx(), {});
      delete body.run_id;
      if (shmCsv) body.csv_text = shmCsv;
      else body.target_T1_s = Number(($("lab-shm-t1") || {}).value) || 0.45;
      var data = await api("POST", "/api/shm/calibrate", body);
      out("lab-shm-out", '<span class="micro-badge ' + (data.converged ? "badge-pass" : "badge-amber") + '">' + (data.converged ? "CONVERGED" : "NOT CONVERGED") + "</span>" +
        kv("Measured T1 (s)", num(first(data, ["T1_measured_s"]) || (data.modal_identification || {}).T1_measured_s || data.target_T1_s, 3)) +
        kv("Relative error", num(Number(data.relative_error) * 100, 2) + " %") +
        kv("Stiffness ratio", num(data.stiffness_degradation_ratio, 3)) + kv("Iterations", first(data, ["iterations_count"]) !== undefined ? first(data, ["iterations_count"]) : (Array.isArray(data.iterations) ? data.iterations.length : data.iterations)) + rawBlock(data));
    } catch (e) { err("lab-shm-out", e); }
    finally { setBusy(btn, false); }
  }

  async function runPkBoq() {
    var btn = $("btn-lab-pk-boq");
    setBusy(btn, true, "Pricing…");
    try {
      var body = Object.assign(ctx(), { province: ($("select-province") || {}).value || "Punjab" });
      var data = await api("POST", "/api/boq/pakistani", body);
      var rows = (data.items || []).slice(0, 14).map(function (it) {
        return "<tr><td>" + esc(first(it, ["item_code", "csi_code"])) + "</td><td>" + esc(first(it, ["description", "name"]) || "") + "</td><td>" +
          num(first(it, ["quantity", "qty"]), 1) + " " + esc(it.unit || "") + "</td><td>" + Math.round(first(it, ["total_amount_pkr", "amount_pkr", "total_pkr"]) || 0).toLocaleString() + "</td></tr>";
      }).join("");
      var sm = data.summary || {};
      out("lab-boq-out", '<table class="lab-table mono-xs"><thead><tr><th>Code</th><th>Item</th><th>Qty</th><th>PKR</th></tr></thead><tbody>' + rows + "</tbody></table>" +
        kv("Grand total (PKR)", Math.round(sm.grand_total_pkr || 0).toLocaleString()) + kv("Grand total (USD)", Math.round(sm.grand_total_usd || 0).toLocaleString()) +
        (data.tender_notice_html ? '<details class="lab-raw"><summary class="mono-xs muted">Tender notice</summary><div class="lab-tender">' + data.tender_notice_html + "</div></details>" : "") + rawBlock(data));
    } catch (e) { err("lab-boq-out", e); }
    finally { setBusy(btn, false); }
  }

  // --------------------------------------------------------------- wiring
  function on(id, ev, fn) { var e = $(id); if (e) e.addEventListener(ev, fn); }

  function init() {
    buildRetrofitOptionsUi();
    on("btn-adv-lab", "click", function () { toggleDrawer(); });
    on("btn-close-adv-lab", "click", function () { toggleDrawer(false); });
    TABS.forEach(function (t) { on("labtab-" + t, "click", function () { showTab(t); }); });
    on("btn-lab-run-retrofit", "click", runExpandedRetrofit);
    on("btn-lab-run-suite", "click", runRecordSuite);
    on("btn-lab-run-uq", "click", runUq);
    on("btn-lab-run-nsga2", "click", runNsga2);
    on("btn-lab-search-codes", "click", searchCodes);
    on("inp-code-query", "keydown", function (e) { if (e.key === "Enter") searchCodes(); });
    on("btn-lab-run-eval", "click", runEval);
    on("btn-lab-run-p58", "click", runFemaP58);
    on("btn-lab-run-atc20", "click", runAtc20);
    on("btn-lab-prioritize", "click", runPrioritize);
    on("btn-lab-shm-sample", "click", loadShmSample);
    on("btn-lab-shm-upload", "click", function () { var f = $("lab-shm-file"); if (f) f.click(); });
    on("lab-shm-file", "change", function (e) { if (e.target.files && e.target.files[0]) readShmFile(e.target.files[0]); });
    on("btn-lab-shm-calibrate", "click", calibrateShm);
    on("btn-lab-pk-boq", "click", runPkBoq);
    showTab("retrofit");
  }

  window.SGLab = { api: api, ctx: ctx, toggleDrawer: toggleDrawer, showTab: showTab, RETROFIT_OPTIONS: RETROFIT_OPTIONS, bandSvg: bandSvg };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
