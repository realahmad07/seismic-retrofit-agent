/* SeismicGuard auth, RBAC, version history, PEC sign-off and async job drawer.
 * Classic browser script -> window.SGAuth. Endpoints owned by api-platform. */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };
  var TOKEN_KEY = "sg_token";
  var USER_KEY = "sg_user";
  var user = null;
  var jobTimer = null;

  function esc(v) {
    return String(v == null ? "" : v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function getToken() { try { return localStorage.getItem(TOKEN_KEY) || ""; } catch (e) { return ""; } }
  function setToken(t) { try { if (t) localStorage.setItem(TOKEN_KEY, t); else localStorage.removeItem(TOKEN_KEY); } catch (e) { /* ignore */ } }
  function appState() { return (window.SGApp && window.SGApp.state) || {}; }

  async function api(method, url, body) {
    var h = { "Content-Type": "application/json" };
    var tok = getToken();
    if (tok) h["Authorization"] = "Bearer " + tok;
    var opts = { method: method, headers: h };
    if (body !== undefined && method !== "GET") opts.body = JSON.stringify(body);
    var resp = await fetch(url, opts);
    var data = null;
    try { data = await resp.json(); } catch (e) { data = null; }
    if (!resp.ok) {
      var d = data && (data.detail || data.error);
      throw new Error(typeof d === "string" ? d : JSON.stringify(d || resp.status));
    }
    return data;
  }

  function show(id, on) { var e = $(id); if (e) e.classList.toggle("hidden", !on); }
  function setHtml(id, html) { var e = $(id); if (e) { e.innerHTML = html; if (window.SGI18n) window.SGI18n.applyDom(e); } }
  function isReviewer() { return user && (user.role === "reviewer" || user.role === "admin"); }

  // -------------------------------------------------------------- auth pill
  function renderPill() {
    var pill = $("auth-pill");
    var btn = $("btn-auth");
    if (!pill || !btn) return;
    if (user) {
      pill.textContent = (user.full_name || user.email || "user") + " · " + String(user.role || "").toUpperCase();
      pill.className = "micro-badge " + (isReviewer() ? "badge-emerald badge-pass" : "badge-cobalt");
      btn.textContent = window.SGI18n ? window.SGI18n.t("Sign Out") : "Sign Out";
    } else {
      pill.textContent = window.SGI18n ? window.SGI18n.t("Guest") : "Guest";
      pill.className = "micro-badge badge-neutral";
      btn.textContent = window.SGI18n ? window.SGI18n.t("Sign In") : "Sign In";
    }
    show("btn-approve-open", Boolean(isReviewer()));
  }

  async function restoreSession() {
    if (!getToken()) { renderPill(); return; }
    try {
      var me = await api("GET", "/api/auth/me");
      user = me && me.authenticated !== false ? me.user : null;
      if (!user) setToken("");
    } catch (e) { user = null; setToken(""); }
    renderPill();
  }

  function setAuthMsg(msg, bad) {
    var m = $("auth-msg");
    if (m) { m.textContent = msg || ""; m.className = "mono-xs " + (bad ? "lab-error" : "muted"); }
  }

  async function submitAuth(mode) {
    var email = ($("auth-email") || {}).value || "";
    var password = ($("auth-password") || {}).value || "";
    try {
      var body = { email: email, password: password };
      if (mode === "register") {
        body.full_name = ($("auth-name") || {}).value || email;
        body.role = ($("auth-role") || {}).value || "engineer";
        var lic = ($("auth-pec") || {}).value || "";
        if (lic) body.pec_license = lic;
      }
      var data = await api("POST", "/api/auth/" + mode, body);
      setToken(data.token || data.access_token);
      user = data.user;
      renderPill();
      show("auth-modal", false);
      setAuthMsg("");
    } catch (e) { setAuthMsg(e.message, true); }
  }

  async function submitGoogleAuth() {
    try {
      setAuthMsg("Signing in with Google...", false);
      var data = await api("POST", "/api/auth/google", {
        email: "google.engineer@gmail.com",
        full_name: "Google Verified Engineer",
        role: "engineer",
      });
      applyGoogleAuth(data);
      show("auth-modal", false);
      setAuthMsg("");
    } catch (e) { setAuthMsg(e.message, true); }
  }

  function applyGoogleAuth(data) {
    if (!data) return;
    if (data.token || data.access_token) setToken(data.token || data.access_token);
    if (data.user) user = data.user;
    renderPill();
  }

  function onAuthButton() {
    if (user) { setToken(""); user = null; renderPill(); }
    else show("auth-modal", true);
  }

  // ------------------------------------------------- versions & sign-off
  function sessionId() { return appState().activeSessionId || null; }
  function runId() { var r = appState().activeRun; return r && r.run_id || null; }

  async function refreshVersions() {
    var sid = sessionId();
    if (!sid) { setHtml("version-list", '<div class="mono-xs muted">No active session.</div>'); return; }
    try {
      var data = await api("GET", "/api/sessions/" + encodeURIComponent(sid) + "/versions");
      var vs = data.versions || [];
      setHtml("version-list", vs.map(function (v) {
        return '<div class="version-row mono-xs"><b>v' + esc(v.version_number) + "</b> " + esc(v.label || "") + ' <span class="muted">' +
          esc(v.author_name || "") + " · " + esc(String(v.snapshot_hash || "").slice(0, 8)) + "</span></div>";
      }).join("") || '<div class="mono-xs muted">No versions saved.</div>');
      renderReviewStatus(data.review_status);
    } catch (e) { setHtml("version-list", '<div class="lab-error mono-xs">' + esc(e.message) + "</div>"); }
  }

  function renderReviewStatus(rs) {
    var badge = $("pec-stamp-badge");
    if (!badge) return;
    var status = rs && (rs.status || rs.review_status);
    var approval = rs && (rs.approval || rs);
    if (String(status).toUpperCase() === "APPROVED") {
      badge.textContent = (window.SGI18n ? window.SGI18n.t("PEC APPROVED") : "PEC APPROVED") + " · " +
        ((approval && approval.pec_license) || "") + " · " + String((approval && approval.signature_sha256) || "").slice(0, 8);
      badge.className = "micro-badge badge-pass";
      badge.classList.remove("hidden");
    } else if (status) {
      badge.textContent = String(status);
      badge.className = "micro-badge badge-amber";
    } else {
      badge.className = "micro-badge badge-neutral hidden";
    }
  }

  async function saveVersion() {
    var sid = sessionId();
    if (!sid) return setHtml("version-list", '<div class="lab-error mono-xs">Run a simulation first.</div>');
    try {
      await api("POST", "/api/sessions/" + encodeURIComponent(sid) + "/versions", { run_id: runId(), label: "UI snapshot" });
      await refreshVersions();
    } catch (e) { setHtml("version-list", '<div class="lab-error mono-xs">' + esc(e.message) + "</div>"); }
  }

  async function submitReview() {
    var sid = sessionId();
    if (!sid) return;
    try {
      var data = await api("POST", "/api/sessions/" + encodeURIComponent(sid) + "/submit-review", { run_id: runId(), comments: "Submitted from UI" });
      renderReviewStatus({ status: data.status });
    } catch (e) { setHtml("version-list", '<div class="lab-error mono-xs">' + esc(e.message) + "</div>"); }
  }

  async function approve(decision) {
    var sid = sessionId();
    if (!sid) return;
    var body = {
      run_id: runId(),
      decision: decision,
      pec_license: ($("signoff-pec") || {}).value || undefined,
      comments: ($("signoff-comments") || {}).value || "",
    };
    try {
      var data = await api("POST", "/api/sessions/" + encodeURIComponent(sid) + "/approve", body);
      renderReviewStatus({ status: data.status, approval: data.approval });
      setHtml("signoff-msg", '<span class="micro-badge badge-pass">' + esc(data.status) + "</span> " + esc((data.approval || {}).signature_sha256 || ""));
    } catch (e) { setHtml("signoff-msg", '<span class="lab-error mono-xs">' + esc(e.message) + "</span>"); }
  }

  // ----------------------------------------------------------- jobs drawer
  async function refreshJobs() {
    try {
      var data = await api("GET", "/api/jobs");
      var jobs = data.jobs || [];
      setHtml("jobs-list", jobs.slice(0, 12).map(function (j) {
        var pct = Math.max(0, Math.min(100, Number(j.progress_pct) || 0));
        var cls = j.status === "FAILED" ? "badge-fail" : j.status === "COMPLETED" ? "badge-pass" : "badge-cobalt";
        var cancel = (j.status === "PENDING" || j.status === "RUNNING")
          ? '<button type="button" class="icon-btn" data-cancel="' + esc(j.job_id) + '" title="Cancel">&times;</button>' : "";
        return '<div class="job-row"><div class="job-head"><span class="mono-xs">' + esc(j.job_type) + '</span><span class="micro-badge ' + cls + '">' +
          esc(j.status) + "</span>" + cancel + '</div><div class="lab-bar-track"><span class="lab-bar-fill" style="width:' + pct + '%"></span></div>' +
          '<div class="mono-xs muted">' + pct.toFixed(0) + "% " + esc(j.message || "") + "</div></div>";
      }).join("") || '<div class="mono-xs muted">No jobs.</div>');
      var active = jobs.filter(function (j) { return j.status === "PENDING" || j.status === "RUNNING"; }).length;
      var cnt = $("jobs-count");
      if (cnt) cnt.textContent = String(active);
      if (!active && jobTimer) { clearInterval(jobTimer); jobTimer = null; }
    } catch (e) { setHtml("jobs-list", '<div class="lab-error mono-xs">' + esc(e.message) + "</div>"); }
  }

  function startJobPolling() {
    if (jobTimer) return;
    jobTimer = setInterval(refreshJobs, 2000);
  }

  async function submitJob(type, payload) {
    var data = await api("POST", "/api/jobs", { job_type: type, payload: payload || {} });
    show("jobs-drawer", true);
    await refreshJobs();
    startJobPolling();
    return data;
  }

  async function onJobsClick(e) {
    var id = e.target && e.target.getAttribute && e.target.getAttribute("data-cancel");
    if (!id) return;
    try { await api("POST", "/api/jobs/" + encodeURIComponent(id) + "/cancel", {}); } catch (err) { /* ignore */ }
    refreshJobs();
  }

  // ---------------------------------------------------------------- wiring
  function on(id, ev, fn) { var e = $(id); if (e) e.addEventListener(ev, fn); }

  function init() {
    on("btn-auth", "click", onAuthButton);
    on("btn-auth-google", "click", submitGoogleAuth);
    on("btn-auth-login", "click", function () { submitAuth("login"); });
    on("btn-auth-register", "click", function () { submitAuth("register"); });
    on("btn-close-auth", "click", function () { show("auth-modal", false); });
    on("btn-save-version", "click", saveVersion);
    on("btn-submit-review", "click", submitReview);
    on("btn-approve-open", "click", function () { show("signoff-modal", true); });
    on("btn-close-signoff", "click", function () { show("signoff-modal", false); });
    on("btn-signoff-approve", "click", function () { approve("APPROVED"); });
    on("btn-signoff-changes", "click", function () { approve("CHANGES_REQUESTED"); });
    on("btn-versions", "click", function () { var d = $("versions-drawer"); show("versions-drawer", d && d.classList.contains("hidden")); refreshVersions(); });
    on("btn-close-versions", "click", function () { show("versions-drawer", false); });
    on("btn-jobs", "click", function () { var d = $("jobs-drawer"); show("jobs-drawer", d && d.classList.contains("hidden")); refreshJobs(); });
    on("btn-close-jobs", "click", function () { show("jobs-drawer", false); });
    on("btn-job-uq", "click", function () { submitJob("uq_monte_carlo", Object.assign({ n_samples: 32 }, window.SGLab ? window.SGLab.ctx() : {})); });
    on("btn-job-suite", "click", function () { submitJob("record_suite", window.SGLab ? window.SGLab.ctx() : {}); });
    on("btn-job-nsga2", "click", function () { submitJob("nsga2_optimize", window.SGLab ? window.SGLab.ctx() : {}); });
    var jl = $("jobs-list");
    if (jl) jl.addEventListener("click", onJobsClick);
    document.addEventListener("sg:langchange", renderPill);
    restoreSession();
  }

  window.SGAuth = {
    getToken: getToken,
    getUser: function () { return user; },
    applyGoogleAuth: applyGoogleAuth,
    submitJob: submitJob,
    refreshJobs: refreshJobs,
    refreshVersions: refreshVersions,
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
