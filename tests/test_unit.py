#!/usr/bin/env python3
"""K-Grant Radar 단위 테스트.

두 층으로 검사한다.
  1) 데이터: 스키마·참조·날짜·가점 상한·민감정보 부재
  2) 실제 앱 로직: assets/core.js를 headless Chromium(Playwright)에서 실행해
     판독·가점·D-day·레이더 배치·저장을 검증한다. (같은 코드를 테스트한다)

실행:
    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import unittest
from datetime import date
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import importlib.util

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

# validate_data 모듈을 경로로 불러온다 (scripts는 패키지가 아님)
spec = importlib.util.spec_from_file_location("validate_data", ROOT / "scripts" / "validate_data.py")
validate_data = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(validate_data)

GRANTS = json.loads((ROOT / "data" / "grants.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# 1. 데이터 테스트
# --------------------------------------------------------------------------
class DataTests(unittest.TestCase):
    def test_validator_passes(self):
        """검증기가 오류 0건으로 통과해야 한다."""
        validate_data.errors.clear()
        validate_data.warnings.clear()
        validate_data.validate(ROOT / "data" / "grants.json")
        self.assertEqual(validate_data.errors, [], msg="\n".join(validate_data.errors))

    def test_all_grants_have_source_links(self):
        for grant in GRANTS["grants"]:
            self.assertTrue(grant["sources"], grant["id"])
            for src in grant["sources"]:
                self.assertTrue(src["url"].startswith("https://"), src["url"])
                self.assertGreater(len(src["title"]), 5)

    def test_documents_have_issuer_and_validity(self):
        for doc in GRANTS["documents"]:
            self.assertTrue(doc["where"].strip(), doc["id"])
            self.assertTrue(doc["validity"].strip(), doc["id"])

    def test_open_grants_have_future_or_verified_deadline(self):
        for grant in GRANTS["grants"]:
            cycle = grant["cycle"]
            if cycle["status"] == "open":
                self.assertIsNotNone(cycle["deadline"], grant["id"])
                self.assertRegex(cycle["deadline"], r"^\d{4}-\d{2}-\d{2}T")

    def test_point_caps_not_exceeded_by_sum(self):
        for grant in GRANTS["grants"]:
            cap = grant.get("maxPoints")
            scores = [p["score"] for p in grant.get("points", []) if isinstance(p.get("score"), (int, float))]
            if cap is not None:
                self.assertGreaterEqual(sum(scores), cap, f"{grant['id']}: 가점 상한을 채울 수 없음")

    def test_no_sensitive_identity_strings(self):
        """실명·개인 메일이 공개 파일에 들어가지 않았는지(테스트 파일 자체는 제외)."""
        forbidden = ["박종봉", "jbpark1121", "jbpark405", "parkjongbong"]
        for path in ROOT.rglob("*"):
            if not path.is_file() or ".git" in path.parts:
                continue
            if "tests" in path.relative_to(ROOT).parts:
                continue
            if path.suffix.lower() not in {".html", ".js", ".css", ".json", ".md", ".py", ".yml", ".xml", ".txt", ".webmanifest"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for token in forbidden:
                self.assertNotIn(token, text, f"{path.relative_to(ROOT)} 에 민감정보 '{token}'")

    def test_author_email_is_noreply(self):
        for path in [ROOT / "index.html", ROOT / "guide.html", ROOT / "privacy.html", ROOT / "terms.html"]:
            text = path.read_text(encoding="utf-8")
            self.assertIn("jjoljjol@users.noreply.github.com", text, path.name)
            self.assertNotRegex(text, r"@gmail\.com|@naver\.com", path.name)

    def test_adsense_meta_present(self):
        for path in [ROOT / "index.html", ROOT / "guide.html", ROOT / "privacy.html", ROOT / "terms.html"]:
            text = path.read_text(encoding="utf-8")
            self.assertIn('ca-pub-9123074917105769', text, path.name)

    def test_no_prevent_default_in_beforeinstallprompt(self):
        app = (ROOT / "assets" / "app.js").read_text(encoding="utf-8")
        idx = app.find("beforeinstallprompt")
        self.assertGreater(idx, 0)
        window = app[idx: idx + 320]
        self.assertNotIn("preventDefault", window)

    def test_pwa_manifest_icons_exist(self):
        manifest = json.loads((ROOT / "manifest.webmanifest").read_text(encoding="utf-8"))
        sizes = set()
        for icon in manifest["icons"]:
            path = ROOT / icon["src"]
            self.assertTrue(path.exists(), icon["src"])
            sizes.add((icon["src"], icon["purpose"]))
        self.assertIn(("icons/icon-192.png", "any"), sizes)
        self.assertIn(("icons/icon-512.png", "any"), sizes)
        self.assertIn(("icons/icon-maskable-512.png", "maskable"), sizes)


# --------------------------------------------------------------------------
# 2. 브라우저 로직 테스트
# --------------------------------------------------------------------------
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self) -> None:
        handler = partial(QuietHandler, directory=str(ROOT))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "Server":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):  # 테스트 출력 조용히
        pass


def playwright_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except Exception:
        return False


BROWSER_DIR = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/workspace/.cache/ms-playwright"))
HAS_BROWSER = BROWSER_DIR.exists() and playwright_available()

# 이 실행 환경은 Chromium이 필요로 하는 공유 라이브러리를 워크스페이스에 풀어 두었다.
LIB_DIRS = [
    "/workspace/.chromelibs/root/usr/lib/x86_64-linux-gnu",
    "/workspace/.browser-libs/usr/lib/x86_64-linux-gnu",
]


def ensure_chromium_libs() -> None:
    existing = [d for d in LIB_DIRS if Path(d).is_dir()]
    if not existing:
        return
    current = os.environ.get("LD_LIBRARY_PATH", "")
    parts = [p for p in current.split(":") if p]
    for d in existing:
        if d not in parts:
            parts.append(d)
    os.environ["LD_LIBRARY_PATH"] = ":".join(parts)


@unittest.skipUnless(HAS_BROWSER, "Playwright/Chromium이 없어 브라우저 테스트를 건너뜁니다")
class LogicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BROWSER_DIR))
        ensure_chromium_libs()
        from playwright.sync_api import sync_playwright
        cls.server = Server().__enter__()
        cls._pw = sync_playwright().start()
        cls.browser = cls._pw.chromium.launch()
        cls.page = cls.browser.new_page(viewport={"width": 1280, "height": 900})
        cls.errors = []
        cls.page.on("pageerror", lambda e: cls.errors.append(str(e)))
        cls.page.on("console", cls._on_console)
        cls.page.goto(cls.server.url + "index.html", wait_until="domcontentloaded")
        # core.js는 데이터와 무관하게 바로 쓸 수 있다
        cls.page.wait_for_function("() => !!window.KGR")

    @classmethod
    def _on_console(cls, msg):
        if msg.type != "error":
            return
        text = msg.text
        if "adsbygoogle" in text or "net::ERR" in text or "Failed to load resource" in text:
            return
        cls.errors.append(text)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.browser.close()
        finally:
            cls._pw.stop()
            cls.server.__exit__(None, None, None)

    # 도우미 -------------------------------------------------------------
    def evaluate_grant(self, grant_id: str, profile: dict) -> dict:
        return self.page.evaluate(
            """([id, profile]) => {
                const g = window.__KGR_DATA__.grants.find(x => x.id === id);
                const ev = window.KGR.evaluate(g, profile);
                return {level: ev.level, label: ev.label, reasons: ev.reasons};
            }""",
            [grant_id, profile],
        )

    def base_profile(self, **over) -> dict:
        p = {
            "age": "pre", "region": "capital", "companyType": "pre",
            "revenue": "none", "employees": "none", "certs": [],
            "history": 0, "running": False, "taxDelinquent": False,
            "onlyRental": False, "newIndustry": False,
        }
        p.update(over)
        return p

    # 테스트 -------------------------------------------------------------
    def test_page_loads_without_js_errors(self):
        self.page.wait_for_selector("#radarBlips .blip", timeout=8000)
        self.assertEqual(self.errors, [], msg=" | ".join(self.errors))

    def test_pre_founder_matches_pre_package(self):
        res = self.evaluate_grant("pre-startup-package", self.base_profile())
        self.assertEqual(res["level"], "ok", res)
        self.assertEqual(res["label"], "지원 가능")

    def test_company_founder_is_excluded_from_pre_package(self):
        res = self.evaluate_grant("pre-startup-package", self.base_profile(companyType="sole"))
        self.assertEqual(res["level"], "no")
        self.assertTrue(any("예비창업자" in r["text"] for r in res["reasons"]))

    def test_early_package_requires_under_three_years(self):
        ok = self.evaluate_grant("early-startup-package", self.base_profile(age="lt3", companyType="sole"))
        self.assertEqual(ok["level"], "ok", ok)
        late = self.evaluate_grant("early-startup-package", self.base_profile(age="lt7", companyType="sole"))
        self.assertEqual(late["level"], "no")

    def test_history_limit_warns_then_blocks(self):
        warn = self.evaluate_grant("growth-package", self.base_profile(age="lt7", companyType="corp", history=2))
        self.assertEqual(warn["level"], "warn", warn)
        blocked = self.evaluate_grant("growth-package", self.base_profile(age="lt7", companyType="corp", history=3))
        self.assertEqual(blocked["level"], "no", blocked)

    def test_concurrent_grant_blocks_application(self):
        res = self.evaluate_grant("early-startup-package", self.base_profile(age="lt3", companyType="sole", running=True))
        self.assertEqual(res["level"], "no")

    def test_tax_delinquency_blocks(self):
        res = self.evaluate_grant("innovation-voucher", self.base_profile(age="lt7", companyType="corp", taxDelinquent=True))
        self.assertEqual(res["level"], "no")

    def test_youth_academy_requires_under_39(self):
        no = self.evaluate_grant("youth-academy", self.base_profile(age="lt3", companyType="sole", certs=[]))
        self.assertEqual(no["level"], "no")
        yes = self.evaluate_grant("youth-academy", self.base_profile(age="lt3", companyType="sole", certs=["youth"]))
        self.assertIn(yes["level"], {"ok", "cond"}, yes)

    def test_tips_is_conditional_without_recommendation(self):
        res = self.evaluate_grant("tips", self.base_profile(age="lt3", companyType="corp"))
        self.assertEqual(res["level"], "cond", res)
        self.assertTrue(any("운영사" in r["text"] for r in res["reasons"]))

    def test_revenue_ceiling(self):
        under = self.evaluate_grant("didimdol-rd", self.base_profile(age="lt3", companyType="sole", revenue="lt10"))
        self.assertEqual(under["level"], "ok", under)
        over = self.evaluate_grant("didimdol-rd", self.base_profile(age="lt3", companyType="sole", revenue="lt50"))
        self.assertEqual(over["level"], "no")

    def test_new_industry_extends_business_age(self):
        plain = self.evaluate_grant("growth-package", self.base_profile(age="gte7", companyType="corp", newIndustry=False))
        self.assertEqual(plain["level"], "no")
        extended = self.evaluate_grant("growth-package", self.base_profile(age="gte7", companyType="corp", newIndustry=True))
        self.assertEqual(extended["level"], "cond", extended)

    def test_deadline_dday_and_status(self):
        out = self.page.evaluate(
            """() => {
                const now = new Date('2026-12-09T10:00:00+09:00');
                const data = window.__KGR_DATA__;
                const get = id => data.grants.find(g => g.id === id);
                return {
                  smart: window.KGR.deadlineInfo(get('smart-factory'), now),
                  semas: window.KGR.deadlineInfo(get('semas-policy-fund'), now),
                  export: window.KGR.deadlineInfo(get('export-voucher'), now),
                  pre: window.KGR.deadlineInfo(get('pre-startup-package'), now)
                };
            }"""
        )
        self.assertEqual(out["smart"]["kind"], "open")
        self.assertEqual(out["smart"]["dday"], 28)
        self.assertEqual(out["smart"]["label"], "D-28")
        self.assertEqual(out["semas"]["kind"], "rolling")
        self.assertEqual(out["export"]["kind"], "expected")
        self.assertEqual(out["pre"]["kind"], "closed")

    def test_points_are_capped(self):
        out = self.page.evaluate(
            """() => {
                const data = window.__KGR_DATA__;
                const get = id => data.grants.find(g => g.id === id);
                const all = g => Object.fromEntries((g.points || []).map(p => [p.id, true]));
                return {
                  early: window.KGR.pointsTotal(get('early-startup-package'), all(get('early-startup-package'))),
                  innov: window.KGR.pointsTotal(get('innovation-voucher'), all(get('innovation-voucher'))),
                  univ: window.KGR.pointsTotal(get('startup-university'), all(get('startup-university')))
                };
            }"""
        )
        self.assertEqual(out["early"]["capped"], 3)
        self.assertGreater(out["early"]["sum"], out["early"]["capped"])
        self.assertEqual(out["innov"]["capped"], 5)
        self.assertEqual(out["univ"]["capped"], 2)

    def test_points_with_unknown_scores_are_flagged(self):
        out = self.page.evaluate(
            """() => {
                const g = window.__KGR_DATA__.grants.find(x => x.id === 'restart-package');
                const all = Object.fromEntries(g.points.map(p => [p.id, true]));
                return window.KGR.pointsTotal(g, all);
            }"""
        )
        self.assertEqual(out["sum"], 0)
        self.assertEqual(out["unknown"], 3)

    def test_radar_puts_better_fit_closer_to_center(self):
        out = self.page.evaluate(
            """() => {
                const pts = window.KGR.radarPoints([{id:'a', combined:100},{id:'b', combined:20}], 200, 200, 176);
                const a = pts.find(p => p.id === 'a');
                const b = pts.find(p => p.id === 'b');
                return {a: Math.hypot(a.x-200, a.y-200), b: Math.hypot(b.x-200, b.y-200)};
            }"""
        )
        self.assertLess(out["a"], out["b"])
        self.assertLess(out["a"], 40)

    def test_doc_progress(self):
        out = self.page.evaluate(
            """() => {
                const g = window.__KGR_DATA__.grants.find(x => x.id === 'innovation-voucher');
                const p = window.KGR.docProgress(g, {});
                const half = window.KGR.docProgress(g, Object.fromEntries(g.documents.slice(0, 3).map(d => [d, true])));
                return {empty: p, half: half, total: g.documents.length};
            }"""
        )
        self.assertEqual(out["empty"]["done"], 0)
        self.assertEqual(out["half"]["done"], 3)
        self.assertEqual(out["half"]["total"], out["total"])

    def test_evaluation_and_doc_difficulty(self):
        out = self.page.evaluate(
            """() => {
                const get = id => window.__KGR_DATA__.grants.find(g => g.id === id);
                return {
                  early: [window.KGR.evaluationLabel(get('early-startup-package')),
                          window.KGR.docDifficulty(get('early-startup-package'))],
                  innov: [window.KGR.evaluationLabel(get('innovation-voucher')),
                          window.KGR.docDifficulty(get('innovation-voucher'))],
                  growth: window.KGR.evaluationLabel(get('growth-package')),
                  all: window.__KGR_DATA__.grants.every(g => g.evaluation && Array.isArray(g.evaluation.stages))
                };
            }"""
        )
        self.assertEqual(out["early"][0], "대면 발표·인터뷰")
        self.assertEqual(out["innov"][0], "서면·심사 중심")
        self.assertEqual(out["growth"], "공고 확인")
        self.assertIn(out["early"][1]["level"], {"상", "중", "하"})
        self.assertGreaterEqual(out["innov"][1]["count"], 5)
        self.assertTrue(out["all"])

    def test_open_filter_lists_only_open_or_rolling(self):
        out = self.page.evaluate(
            """() => {
                const rows = window.KGR.visibleGrants(window.__KGR_DATA__.grants, window.__KGR_APP__.state.profile,
                  [], {}, {q:'', filter:'open', sort:'fit'}, new Date('2026-12-09T10:00:00+09:00'));
                return rows.map(r => ({id: r.grant.id, kind: r.dl.kind}));
            }"""
        )
        kinds = {r["kind"] for r in out}
        self.assertTrue(kinds.issubset({"open", "rolling"}), kinds)
        ids = {r["id"] for r in out}
        self.assertIn("smart-factory", ids)
        self.assertIn("newgrowth-2027", ids)

    def test_bookmark_pins_grant_into_radar(self):
        """관심 등록하면 다른 필터에서도 레이더에 남는다."""
        self.page.evaluate("() => localStorage.removeItem('kgr.bookmarks.v1')")
        self.page.reload(wait_until="domcontentloaded")
        self.page.wait_for_selector("#radarBlips .blip")
        count_before = self.page.eval_on_selector_all("#radarBlips .blip", "els => els.length")
        self.page.click('[data-star="innovation-voucher"]')
        self.page.wait_for_timeout(150)
        count_after = self.page.eval_on_selector_all("#radarBlips .blip", "els => els.length")
        self.assertGreaterEqual(count_after, count_before)
        self.assertEqual(
            self.page.eval_on_selector('[data-star="innovation-voucher"]', "el => el.getAttribute('aria-pressed')"),
            "true",
        )
        # 새로고침해도 유지
        self.page.reload(wait_until="domcontentloaded")
        self.page.wait_for_selector("#radarBlips .blip")
        self.assertEqual(
            self.page.eval_on_selector('[data-star="innovation-voucher"]', "el => el.getAttribute('aria-pressed')"),
            "true",
        )

    def test_blip_click_opens_matching_card(self):
        self.page.eval_on_selector("#radarCard", "el => el.scrollIntoView({block: 'center'})")
        self.page.wait_for_timeout(80)
        self.page.click('.blip[data-id="tips"] .dot')
        self.page.wait_for_timeout(120)
        focused = self.page.eval_on_selector(".grant.is-focus", "el => el.id")
        self.assertEqual(focused, "g-tips")
        is_open = self.page.eval_on_selector("#g-tips details", "el => el.open")
        self.assertTrue(is_open)

    def test_keyword_changes_radar_scan(self):
        self.page.fill("#chipInput", "바이오")
        self.page.click("#chipAdd")
        self.page.wait_for_timeout(120)
        pressed = self.page.eval_on_selector_all("#chipList .chip[aria-pressed='true']", "els => els.map(e => e.textContent.trim())")
        self.assertTrue(any("바이오" in p for p in pressed), pressed)
        self.assertIn("키워드", self.page.inner_text("#chipHelp"))

    def test_every_grant_renders_a_card(self):
        ids = self.page.eval_on_selector_all(".grant", "els => els.map(e => e.dataset.id)")
        self.assertEqual(len(ids), len(GRANTS["grants"]))
        self.assertEqual(len(set(ids)), len(ids))

    def test_document_checkbox_persists(self):
        self.page.click("#g-innovation-voucher details > summary")
        self.page.wait_for_timeout(100)
        self.page.click("#g-innovation-voucher input[data-doc='tax-national']")
        self.page.wait_for_timeout(100)
        self.page.reload(wait_until="domcontentloaded")
        self.page.wait_for_selector("#radarBlips .blip")
        self.page.click("#g-innovation-voucher details > summary")
        self.page.wait_for_timeout(100)
        checked = self.page.eval_on_selector("#g-innovation-voucher input[data-doc='tax-national']", "el => el.checked")
        self.assertTrue(checked)

    def test_no_horizontal_overflow_mobile(self):
        mobile = self.browser.new_page(viewport={"width": 390, "height": 844})
        mobile.goto(self.server.url + "index.html", wait_until="domcontentloaded")
        mobile.wait_for_selector("#radarBlips .blip")
        metrics = mobile.evaluate("() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")
        self.assertLessEqual(metrics["sw"], metrics["cw"] + 1, f"가로 넘침: {metrics}")
        mobile.close()

    def test_light_theme_applies(self):
        self.page.click("#themeToggle")
        self.page.wait_for_timeout(80)
        theme = self.page.evaluate("() => document.documentElement.dataset.theme")
        self.assertIn(theme, {"light", "dark"})
        self.page.click("#themeToggle")
        self.page.wait_for_timeout(80)


if __name__ == "__main__":
    unittest.main(verbosity=2)
