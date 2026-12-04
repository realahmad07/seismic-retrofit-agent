/* SeismicGuard bilingual interface (English / اردو).
 * Classic browser script -> exposes window.SGI18n.
 * Phrase table is keyed by the English UI string; the DOM walker swaps text
 * nodes / placeholders / titles in place and restores English on toggle back.
 * Numbers, KPI values, and the 3D canvas are never touched (LTR isolation in CSS). */
(function () {
  "use strict";

  var STORAGE_KEY = "sg_lang";

  // [English, Urdu]
  var PAIRS = [
    // Header / navigation
    ["Building Audit", "عمارت کا آڈٹ"],
    ["District Triage", "ضلعی ترجیح بندی"],
    ["Export IFC4", "IFC4 برآمد کریں"],
    ["Export DXF", "DXF برآمد کریں"],
    ["PDF Dossier", "پی ڈی ایف رپورٹ"],
    ["READY", "تیار"],
    ["Loading catalog...", "فہرست لوڈ ہو رہی ہے..."],
    ["Single View", "سنگل منظر"],
    ["Split Compare", "موازنہ منظر"],
    ["Modal Shapes", "ماڈل شکلیں"],
    ["4D Build", "4D تعمیر"],
    ["Stress Heatmap", "دباؤ کا نقشہ"],
    ["Bay Editor", "بے ایڈیٹر"],
    ["X-Ray", "ایکس رے"],
    ["BASELINE (UNRETROFITTED)", "بنیادی (بغیر مضبوطی)"],
    ["RETROFIT CANDIDATE", "مضبوطی کی تجویز"],
    // Left rail
    ["STRUCTURE SOURCE", "عمارت کا ماخذ"],
    ["Archetype", "نمونہ عمارت"],
    ["OpenBIM (.ifc)", "اوپن بی آئی ایم (.ifc)"],
    ["Photo (Vision)", "تصویر (وژن)"],
    ["SEISMIC SCENARIO", "زلزلے کا منظرنامہ"],
    ["SOIL SITE CLASS (BCP-2021)", "مٹی کی سائٹ کلاس (BCP-2021)"],
    ["CITY / SEISMIC ZONE (BCP-2021)", "شہر / زلزلہ زون (BCP-2021)"],
    ["RISK CATEGORY (BCP-2021)", "خطرے کی زمرہ بندی (BCP-2021)"],
    ["Custom Record Only", "صرف حسبِ ضرورت ریکارڈ"],
    ["Include Major Aftershock (Cumulative Damage)", "بڑا آفٹر شاک شامل کریں (مجموعی نقصان)"],
    ["Upper-Story Brick Masonry Infill (FEMA 356)", "بالائی منزل کی اینٹوں کی بھرائی (FEMA 356)"],
    ["ARCHITECTURAL CONSTRAINTS", "تعمیراتی پابندیاں"],
    ["Keep Ground Floor Open (No S1 Braces)", "گراؤنڈ فلور کھلا رکھیں (S1 پر بریس نہیں)"],
    ["2.0% Life Safety", "2.0% جان کا تحفظ"],
    ["1.0% Imm. Occ.", "1.0% فوری رہائش"],
    ["Max Budget ($)", "زیادہ سے زیادہ بجٹ ($)"],
    ["Shear Cap (x Base)", "قینچی حد (x بیس)"],
    ["Launch Autonomous Retrofit Agent", "خودکار مضبوطی ایجنٹ چلائیں"],
    ["Quick Physics Compare", "فوری فزکس موازنہ"],
    ["PERSISTED SESSIONS", "محفوظ شدہ سیشنز"],
    ["Load Sample Lahore IFC4", "لاہور کا نمونہ IFC4 لوڈ کریں"],
    ["Load Sample Lahore Plaza Photo", "لاہور پلازہ کی نمونہ تصویر لوڈ کریں"],
    ["Upload .AT2 / .CSV", ".AT2 / .CSV اپ لوڈ کریں"],
    ["Load Kashmir .AT2", "کشمیر .AT2 لوڈ کریں"],
    // KPI cards
    ["STRUCTURAL TELEMETRY", "ساختی ٹیلی میٹری"],
    ["T1", "T1"],
    ["PEAK DRIFT", "زیادہ سے زیادہ ڈرفٹ"],
    ["BASE SHEAR", "بیس شیئر"],
    ["TORSION", "مروڑ"],
    ["COST", "لاگت"],
    ["CO2e", "CO2e"],
    ["Drift & Trace", "ڈرفٹ اور ٹریس"],
    ["Hysteresis", "ہسٹریسس"],
    ["Spectrum & IDA", "اسپیکٹرم اور IDA"],
    ["Pushover", "پش اوور"],
    ["Pareto & BOQ", "پیریٹو اور BOQ"],
    ["INTERSTORY DRIFT (%)", "بین المنزلہ ڈرفٹ (%)"],
    ["RED-TEAM STRESS MATRIX", "ریڈ ٹیم دباؤ میٹرکس"],
    ["MULTI-AGENT ADK TRACE", "ملٹی ایجنٹ ADK ٹریس"],
    ["Final Engineering Report", "حتمی انجینئرنگ رپورٹ"],
    ["COLLAPSE RISK", "انہدام کا خطرہ"],
    ["LOSS AVOIDED", "بچایا گیا نقصان"],
    ["RETROFIT ROI", "مضبوطی کا منافع"],
    ["BILL OF QUANTITIES (BOQ)", "مقداروں کا بل (BOQ)"],
    ["BUILD TIME", "تعمیر کا وقت"],
    ["SHOP DOWNTIME", "دکان بندش"],
    ["EST. DISRUPTION", "تخمینی خلل"],
    ["ACI 318 & FOUNDATION AUDIT", "ACI 318 اور بنیاد کا آڈٹ"],
    ["PENDING", "زیرِ التوا"],
    ["Inspect Clauses (0)", "شقیں دیکھیں (0)"],
    ["Run Parallel Fragility & ROI (12 Runs)", "متوازی فریجیلٹی اور ROI چلائیں (12 رن)"],
    ["Run ASCE 41 Pushover", "ASCE 41 پش اوور چلائیں"],
    ["Play", "چلائیں"],
    ["MAINSHOCK", "مین شاک"],
    ["Scale", "پیمانہ"],
    ["SHAKE", "جھٹکا"],
    // Copilot
    ["STRUCTURAL COPILOT", "ساختی کوپائلٹ"],
    ["Open Ground Floor", "گراؤنڈ فلور کھلا رکھیں"],
    ["Add S2 Dampers", "منزل 2 میں ڈیمپر لگائیں"],
    ["Red-Team Audit", "ریڈ ٹیم آڈٹ"],
    ["Base Isolate", "بیس آئسولیشن"],
    ["Ask", "پوچھیں"],
    ["Ask Copilot to modify braces, dampers, budget...", "کوپائلٹ سے بریس، ڈیمپر، بجٹ تبدیل کرنے کو کہیں..."],
    // Retrofit technologies
    ["Steel Braces", "اسٹیل بریسز"],
    ["Viscous Dampers", "وسکس ڈیمپرز"],
    ["RC Jacketing", "آر سی جیکٹنگ"],
    ["Base Isolation", "بیس آئسولیشن"],
    ["CFRP Wrap", "CFRP لپیٹ"],
    ["Steel Jacket", "اسٹیل جیکٹ"],
    ["Shear Wall", "شیئر وال"],
    ["BRB", "BRB (بکلنگ سے محفوظ بریس)"],
    ["Ferrocement", "فیروسیمنٹ"],
    ["Footing Enlargement", "فٹنگ کی توسیع"],
    ["X-Brace", "ایکس بریس"],
    ["Diagonal", "ترچھا"],
    ["Chevron", "شیورون"],
    ["Damper", "ڈیمپر"],
    ["RC Jacket", "آر سی جیکٹ"],
    ["Erase", "مٹائیں"],
    ["Reset", "ری سیٹ"],
    // Safety placards
    ["INSPECTED", "محفوظ"],
    ["RESTRICTED USE", "محدود استعمال"],
    ["UNSAFE", "خطرناک"],
    ["GREEN", "سبز"],
    ["YELLOW", "پیلا"],
    ["RED", "سرخ"],
    // District
    ["MUNICIPAL PORTFOLIO & DISTRICT RETROFIT TRIAGE", "میونسپل پورٹ فولیو اور ضلعی مضبوطی ترجیح بندی"],
    ["MUNICIPAL GRANT BUDGET", "میونسپل گرانٹ بجٹ"],
    ["Run Parallel District Triage", "متوازی ضلعی ترجیح بندی چلائیں"],
    ["Export District PDF", "ضلعی پی ڈی ایف برآمد کریں"],
    ["GRANT UTILIZATION", "گرانٹ کا استعمال"],
    ["BUILDINGS FUNDED", "فنڈ شدہ عمارتیں"],
    ["DISTRICT COLLAPSE RISK", "ضلع کا انہدامی خطرہ"],
    ["EST. LIVES PROTECTED", "تخمینی محفوظ جانیں"],
    ["PORTFOLIO ROI", "پورٹ فولیو منافع"],
    ["Rank", "درجہ"],
    ["Decision", "فیصلہ"],
    ["Cost", "لاگت"],
    // Advanced suite (new)
    ["Advanced Lab", "ایڈوانسڈ لیب"],
    ["ADVANCED ENGINEERING & FIELD SUITE", "ایڈوانسڈ انجینئرنگ اور فیلڈ سویٹ"],
    ["Retrofit", "مضبوطی"],
    ["Hazard & UQ", "خطرہ اور غیر یقینی پیمائش"],
    ["Optimizer & Codes", "آپٹیمائزر اور کوڈز"],
    ["Losses & Post-EQ", "نقصانات اور بعد از زلزلہ"],
    ["SHM & BOQ", "SHM اور BOQ"],
    ["SSI Soil Springs", "مٹی کی اسپرنگز (SSI)"],
    ["Shear / Joint Checks", "قینچی / جوڑ کی جانچ"],
    ["Run Expanded Retrofit", "توسیعی مضبوطی چلائیں"],
    ["Run 7-Record Suite", "7 ریکارڈ سویٹ چلائیں"],
    ["Run Monte Carlo UQ", "مونٹی کارلو UQ چلائیں"],
    ["Run NSGA-II Optimizer", "NSGA-II آپٹیمائزر چلائیں"],
    ["Search Codes", "کوڈ تلاش کریں"],
    ["Run ADK Eval Guardrail", "ADK ایول گارڈریل چلائیں"],
    ["Run FEMA P-58 + REDi", "FEMA P-58 + REDi چلائیں"],
    ["Run ATC-20 Placard", "ATC-20 پلے کارڈ چلائیں"],
    ["Prioritize Inspections", "معائنوں کی ترجیح"],
    ["Load Sample Phone Data", "نمونہ فون ڈیٹا لوڈ کریں"],
    ["Upload Phone CSV", "فون CSV اپ لوڈ کریں"],
    ["Calibrate T1", "T1 کیلیبریٹ کریں"],
    ["Generate Pakistani BOQ", "پاکستانی BOQ بنائیں"],
    ["Province", "صوبہ"],
    ["Close", "بند کریں"],
    ["Sign In", "سائن اِن"],
    ["Sign Out", "سائن آؤٹ"],
    ["Register", "رجسٹر کریں"],
    ["Email", "ای میل"],
    ["Password", "پاس ورڈ"],
    ["Full Name", "پورا نام"],
    ["Role", "کردار"],
    ["Engineer", "انجینئر"],
    ["Reviewer", "ریویورر"],
    ["Municipality", "میونسپلٹی"],
    ["Guest", "مہمان"],
    ["Jobs", "جابز"],
    ["BACKGROUND JOBS", "پس منظر کی جابز"],
    ["Save Version", "ورژن محفوظ کریں"],
    ["Submit for PEC Review", "PEC جائزے کے لیے جمع کریں"],
    ["PEC Reviewer Sign-Off", "PEC ریویورر دستخط"],
    ["Approve & Stamp", "منظور کریں اور مہر لگائیں"],
    ["Request Changes", "تبدیلیوں کی درخواست"],
    ["PEC License No.", "PEC لائسنس نمبر"],
    ["Comments", "تبصرے"],
    ["VERSION HISTORY", "ورژن کی تاریخ"],
    ["PEC APPROVED", "PEC سے منظور شدہ"],
    ["Language", "زبان"],
    ["Versions", "ورژنز"],
    ["Queue UQ Job", "UQ جاب قطار میں لگائیں"],
    ["Queue Suite Job", "سویٹ جاب قطار میں لگائیں"],
    ["Queue NSGA-II Job", "NSGA-II جاب قطار میں لگائیں"],
    ["Target story", "ہدف منزل"],
    ["LHS samples", "LHS نمونے"],
    ["Commercial", "تجارتی"],
    ["Residential", "رہائشی"],
    ["School", "اسکول"],
    ["Hospital", "ہسپتال"],
    ["Industrial", "صنعتی"],
    ["Punjab", "پنجاب"],
    ["Khyber Pakhtunkhwa", "خیبر پختونخوا"],
    ["Sindh", "سندھ"],
    ["Balochistan", "بلوچستان"],
    ["Federal PWD", "وفاقی پی ڈبلیو ڈی"],
    ["Column spalling", "کالم کی پپڑی اترنا"],
    ["Rebar buckling", "سریے کا بکلنگ"],
    ["Falling hazard", "گرنے کا خطرہ"],
    ["Search BCP-2021 / ACI 318 / ASCE 41 clauses...", "BCP-2021 / ACI 318 / ASCE 41 کی شقیں تلاش کریں..."],
    ["Advanced Engineering & Field Suite", "ایڈوانسڈ انجینئرنگ اور فیلڈ سویٹ"],
    ["Design version history", "ڈیزائن ورژن کی تاریخ"],
    ["Background jobs", "پس منظر کی جابز"],
  ];

  var EN_TO_UR = Object.create(null);
  var UR_TO_EN = Object.create(null);
  PAIRS.forEach(function (p) {
    EN_TO_UR[p[0]] = p[1];
    UR_TO_EN[p[1]] = p[0];
  });

  var URDU_COPILOT_INSTRUCTION =
    "Respond entirely in Urdu (اردو) using clear Urdu script; keep numbers, units and code clause IDs in Latin digits.";

  var lang = "en";
  var textOriginals = new WeakMap(); // Text node -> original English
  var observer = null;
  var applying = false;

  function t(en) {
    if (lang === "ur" && Object.prototype.hasOwnProperty.call(EN_TO_UR, en)) return EN_TO_UR[en];
    return en;
  }

  function translateString(raw) {
    var trimmed = raw.trim();
    if (!trimmed) return null;
    var ur = EN_TO_UR[trimmed];
    if (ur === undefined) {
      // Tolerate collapsed whitespace / newlines inside multi-line button labels.
      ur = EN_TO_UR[trimmed.replace(/\s+/g, " ")];
    }
    if (ur === undefined) return null;
    return raw.replace(trimmed, ur);
  }

  function walk(root) {
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: function (n) {
        var p = n.parentNode;
        if (!p) return NodeFilter.FILTER_REJECT;
        var tag = p.nodeName;
        if (tag === "SCRIPT" || tag === "STYLE" || tag === "CANVAS" || tag === "TEXTAREA") return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    var nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    nodes.forEach(function (n) {
      if (lang === "ur") {
        if (!textOriginals.has(n)) {
          var tr = translateString(n.nodeValue);
          if (tr !== null) {
            textOriginals.set(n, n.nodeValue);
            n.nodeValue = tr;
          }
        }
      } else if (textOriginals.has(n)) {
        n.nodeValue = textOriginals.get(n);
        textOriginals.delete(n);
      }
    });
    var attrs = ["placeholder", "title", "aria-label"];
    var els = root.querySelectorAll ? root.querySelectorAll("[placeholder],[title],[aria-label]") : [];
    Array.prototype.forEach.call(els, function (e) {
      attrs.forEach(function (a) {
        if (!e.hasAttribute(a)) return;
        var key = "data-i18n-orig-" + a;
        var cur = e.getAttribute(a);
        if (lang === "ur") {
          if (!e.hasAttribute(key)) {
            var tr = EN_TO_UR[cur.trim()];
            if (tr !== undefined) {
              e.setAttribute(key, cur);
              e.setAttribute(a, tr);
            }
          }
        } else if (e.hasAttribute(key)) {
          e.setAttribute(a, e.getAttribute(key));
          e.removeAttribute(key);
        }
      });
    });
  }

  function applyDom(root) {
    if (applying) return;
    applying = true;
    try {
      walk(root || document.body);
    } finally {
      applying = false;
    }
  }

  var pending = null;
  function scheduleApply() {
    if (pending) return;
    pending = setTimeout(function () {
      pending = null;
      applyDom(document.body);
    }, 60);
  }

  function ensureObserver() {
    if (observer || typeof MutationObserver === "undefined") return;
    observer = new MutationObserver(function () {
      if (!applying && lang === "ur") scheduleApply();
    });
    observer.observe(document.body, { childList: true, subtree: true });
  }

  function setLang(next, opts) {
    next = next === "ur" ? "ur" : "en";
    lang = next;
    var root = document.documentElement;
    root.setAttribute("lang", next);
    root.setAttribute("dir", next === "ur" ? "rtl" : "ltr");
    root.classList.toggle("lang-ur", next === "ur");
    document.body && document.body.classList.toggle("lang-ur", next === "ur");
    var btnEn = document.getElementById("btn-lang-en");
    var btnUr = document.getElementById("btn-lang-ur");
    if (btnEn) btnEn.classList.toggle("active", next === "en");
    if (btnUr) btnUr.classList.toggle("active", next === "ur");
    if (btnEn) btnEn.setAttribute("aria-pressed", String(next === "en"));
    if (btnUr) btnUr.setAttribute("aria-pressed", String(next === "ur"));
    try {
      if (!opts || opts.persist !== false) localStorage.setItem(STORAGE_KEY, next);
    } catch (e) { /* storage unavailable */ }
    applyDom(document.body);
    if (next === "ur") ensureObserver();
    try {
      document.dispatchEvent(new CustomEvent("sg:langchange", { detail: { lang: next } }));
    } catch (e) { /* ignore */ }
  }

  function getLang() { return lang; }

  /** Extra fields to merge into the Copilot request body. */
  function copilotPayload(message) {
    if (lang !== "ur") return { language: "en" };
    return {
      language: "ur",
      message_language: "ur",
      response_instruction: URDU_COPILOT_INSTRUCTION,
    };
  }

  /** Message text is sent untouched so backend intent parsing stays exact;
   *  the Urdu reply is requested via the `language` + `response_instruction` fields. */
  function copilotMessage(message) {
    return message;
  }

  function init() {
    var saved = "en";
    try { saved = localStorage.getItem(STORAGE_KEY) || "en"; } catch (e) { /* ignore */ }
    var btnEn = document.getElementById("btn-lang-en");
    var btnUr = document.getElementById("btn-lang-ur");
    if (btnEn) btnEn.addEventListener("click", function () { setLang("en"); });
    if (btnUr) btnUr.addEventListener("click", function () { setLang("ur"); });
    if (saved === "ur") setLang("ur", { persist: false });
  }

  window.SGI18n = {
    PAIRS: PAIRS,
    EN_TO_UR: EN_TO_UR,
    UR_TO_EN: UR_TO_EN,
    t: t,
    setLang: setLang,
    getLang: getLang,
    applyDom: applyDom,
    copilotPayload: copilotPayload,
    copilotMessage: copilotMessage,
    URDU_COPILOT_INSTRUCTION: URDU_COPILOT_INSTRUCTION,
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
