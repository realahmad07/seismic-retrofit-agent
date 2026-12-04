"""Frontend i18n / modular-script / Advanced Lab UI checks (no browser required)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC = BASE_DIR / "static"
JS_MODULES = ("i18n.js", "advanced_lab.js", "auth_workflow.js")
NODE = shutil.which("node")


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def _html(client: TestClient) -> str:
    r = client.get("/")
    assert r.status_code == 200
    return r.text


def test_static_assets_served(client: TestClient) -> None:
    for name in JS_MODULES:
        r = client.get(f"/static/js/{name}")
        assert r.status_code == 200, name
        assert len(r.text) > 500
    assert client.get("/static/app.js").status_code == 200
    css = client.get("/static/styles.css")
    assert css.status_code == 200
    assert "9999px" not in css.text


def test_html_loads_modules_and_ids(client: TestClient) -> None:
    html = _html(client)
    for name in JS_MODULES:
        assert f"/static/js/{name}" in html
    ids = [
        "btn-lang-en", "btn-lang-ur", "btn-adv-lab", "adv-lab-drawer", "btn-auth", "auth-pill",
        "auth-modal", "signoff-modal", "btn-approve-open", "pec-stamp-badge", "jobs-drawer", "jobs-list",
        "versions-drawer", "version-list", "chk-ssi", "chk-shear-checks", "lab-retrofit-options",
        "btn-lab-run-suite", "btn-lab-run-uq", "btn-lab-run-nsga2", "btn-lab-search-codes",
        "btn-lab-run-eval", "btn-lab-run-p58", "btn-lab-run-atc20", "btn-lab-shm-sample",
        "btn-lab-shm-calibrate", "btn-lab-pk-boq", "select-province",
        # pre-existing hooks asserted by older step tests
        "tab-vision", "select-site-class", "chk-aftershock", "rtab-spectrum", "btn-run-fragility",
        "inp-copilot", "btn-copilot-ask", "viewport", "btn-ws-district",
    ]
    for i in ids:
        assert f'id="{i}"' in html, f"missing #{i}"
    # every id must be unique
    all_ids = re.findall(r'\bid="([^"]+)"', html)
    dupes = {i for i in all_ids if all_ids.count(i) > 1}
    assert not dupes, f"duplicate ids: {dupes}"


def test_lang_toggle_markup(client: TestClient) -> None:
    html = _html(client)
    assert "اردو" in html
    css = (STATIC / "styles.css").read_text(encoding="utf-8")
    assert 'html[dir="rtl"]' in css
    assert "Noto Nastaliq Urdu" in css
    js = (STATIC / "js" / "i18n.js").read_text(encoding="utf-8")
    assert '"dir"' in js and "rtl" in js


def test_copilot_sends_language() -> None:
    app_js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "copilotPayload" in app_js
    assert "window.SGApp" in app_js
    i18n = (STATIC / "js" / "i18n.js").read_text(encoding="utf-8")
    assert 'language: "ur"' in i18n


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_node_syntax_all_scripts() -> None:
    files = [STATIC / "app.js"] + [STATIC / "js" / n for n in JS_MODULES]
    for f in files:
        proc = subprocess.run([NODE, "--check", str(f)], capture_output=True, text=True)
        assert proc.returncode == 0, f"{f.name}: {proc.stderr}"


_NODE_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync(process.argv[2], 'utf8');
const attrs = {};
const classes = new Set();
const noop = () => {};
const sandbox = {
  window: {}, console, setTimeout: noop, CustomEvent: function () {},
  localStorage: { getItem: () => null, setItem: noop },
  MutationObserver: undefined,
  NodeFilter: { SHOW_TEXT: 4, FILTER_ACCEPT: 1, FILTER_REJECT: 2 },
  document: {
    readyState: 'complete',
    body: { classList: { toggle: noop }, querySelectorAll: () => [] },
    documentElement: { setAttribute: (k, v) => { attrs[k] = v; }, classList: { toggle: (c, on) => on ? classes.add(c) : classes.delete(c) } },
    getElementById: () => null,
    createTreeWalker: () => ({ nextNode: () => false }),
    dispatchEvent: noop, addEventListener: noop,
  },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(src, sandbox);
const I = sandbox.SGI18n;
const out = { en: I.t('Steel Braces') };
I.setLang('ur', { persist: false });
out.ur = I.t('Steel Braces'); out.dir = attrs.dir; out.lang = attrs.lang; out.cls = [...classes];
out.payload = I.copilotPayload('x'); out.placard = [I.t('INSPECTED'), I.t('RESTRICTED USE'), I.t('UNSAFE')];
out.pairs = I.PAIRS.length;
out.missing = ['Steel Braces','Viscous Dampers','RC Jacketing','Base Isolation','CFRP Wrap','Steel Jacket','Shear Wall','BRB','Ferrocement','Footing Enlargement','PEAK DRIFT','BASE SHEAR','STRUCTURAL COPILOT','Building Audit','District Triage'].filter(k => !I.EN_TO_UR[k]);
I.setLang('en', { persist: false });
out.dirEn = attrs.dir;
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_i18n_dictionary_and_rtl_toggle(tmp_path: Path) -> None:
    harness = tmp_path / "harness.js"
    harness.write_text(_NODE_HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(harness), str(STATIC / "js" / "i18n.js")], capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["en"] == "Steel Braces"
    assert out["ur"] != out["en"] and re.search(r"[\u0600-\u06FF]", out["ur"])
    assert out["dir"] == "rtl" and out["lang"] == "ur" and "lang-ur" in out["cls"]
    assert out["dirEn"] == "ltr"
    assert out["payload"]["language"] == "ur"
    assert out["placard"] == ["محفوظ", "محدود استعمال", "خطرناک"]
    assert out["missing"] == []
    assert out["pairs"] >= 150


def test_lab_fetch_urls_match_backend_contract() -> None:
    lab = (STATIC / "js" / "advanced_lab.js").read_text(encoding="utf-8")
    auth = (STATIC / "js" / "auth_workflow.js").read_text(encoding="utf-8")
    for url in (
        "/api/hazard/suite", "/api/uq/run", "/api/optimize/nsga2", "/api/codes/search", "/api/agent/eval",
        "/api/losses/fema-p58", "/api/post-eq/atc20", "/api/post-eq/prioritize", "/api/shm/sample",
        "/api/shm/calibrate", "/api/boq/pakistani", "/simulate-custom",
    ):
        assert url in lab, url
    for url in ("/api/auth/", "/api/auth/me", "/api/jobs", "/versions", "/submit-review", "/approve"):
        assert url in auth, url
    for key in ("frp_wraps", "steel_jackets", "shear_walls", "brbs", "ferrocement", "footing_enlargements", "ssi_enabled"):
        assert key in lab, key
