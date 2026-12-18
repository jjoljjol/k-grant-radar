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
LIVE_PATH = ROOT / "data" / "live_announcements.json"
LIVE = json.loads(LIVE_PATH.read_text(encoding="utf-8"))

import fetch_grants  # noqa: E402  (scripts/ 가 sys.path에 추가되어 있음)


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

    # --- 실시간 공고 데이터 -------------------------------------------------
    def test_live_data_validates(self):
        validate_data.errors.clear()
        validate_data.warnings.clear()
        validate_data.validate_live(LIVE_PATH)
        self.assertEqual(validate_data.errors, [], msg="\n".join(validate_data.errors))

    def test_live_data_has_scope_and_region_coverage(self):
        items = LIVE["items"]
        self.assertGreater(len(items), 20)
        scopes = {it["scope"] for it in items}
        self.assertEqual(scopes, {"central", "local", "ccei"})
        for it in items:
            self.assertIn(it["region"], fetch_grants.REGION_BUCKETS, it["title"])
            self.assertTrue(it["url"].startswith("https://"), it["title"])
            self.assertTrue(it["title"].strip())
        # 각 분류가 실제로 채워져 있는지 (가짜가 아닌 공개 소스 수집 결과)
        for scope in ("central", "local", "ccei"):
            self.assertGreater(sum(1 for it in items if it["scope"] == scope), 0, scope)

    def test_live_data_matches_declared_counts(self):
        items = LIVE["items"]
        self.assertEqual(LIVE["count"], len(items))
        for scope, n in LIVE.get("scope_counts", {}).items():
            self.assertEqual(n, sum(1 for it in items if it["scope"] == scope))


# --------------------------------------------------------------------------
# 1-b. 수집 파이프라인 분류 함수 (scope / region)
# --------------------------------------------------------------------------
class PipelineTests(unittest.TestCase):
    def test_region_buckets_are_standardized(self):
        cases = [
            ("[경기] 남양주시 2027년 서울국제식품산업대전 참가 업체 모집", "경기도", "경기도", "경기"),
            ("[경남] 거제시 2027년 해양수산사업 공고", "경상남도", "", "부산·울산·경남"),
            ("[충남] 금산군 2026년 소상공인 노후시설 개선 사업", "충청남도", "", "대전·세종·충청"),
            ("동작구 청석창업지원센터 공유오피스 입주기업 모집", "동작구청", "", "서울"),
            ("2027 상반기 중랑창업지원센터 신규 입주기업 모집", "중랑창업지원센터", "", "서울"),
            ("2027년 상반기 KDB NextONE 전북 1기 스타트업 모집", "씨엔티테크(주)", "", "광주·전라"),
            ("제4차 대덕특구 기업 애로해결 바우처 지원사업", "대전창조경제혁신센터", "대전", "대전·세종·충청"),
            ("2027년 AI데이터센터 서비스 이용자 정기모집", "부산경제진흥원", "", "부산·울산·경남"),
            ("제주 로컬 창업 지원", "제주창조경제혁신센터", "제주", "제주"),
            ("강원 로컬벤처기업 육성사업", "강원창조경제혁신센터", "강원", "강원"),
            ("인천 스타트업 프로그램", "인천테크노파크", "", "인천"),
            ("전국 대학생 창업경진대회", "한국창업보육협회", "", "전국"),
        ]
        for title, org, hint, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(fetch_grants.extract_region(title, org, hint), expected)

    def test_scope_classification(self):
        cases = [
            ("예비창업패키지 모집", "창업진흥원", dict(), "central"),
            ("데이터바우처 수요기업 모집", "한국데이터산업진흥원", dict(), "central"),
            ("스마트공장 지원", "중소기업기술정보진흥원", dict(agency_type=""), "central"),
            ("청년 창업 프로그램", "부산창조경제혁신센터", dict(), "ccei"),
            ("AI데이터센터 이용자 모집", "대전창조경제혁신센터", dict(source="ccei"), "ccei"),
            ("제조혁신 지원사업", "경기대진테크노파크", dict(), "local"),
            ("입주기업 모집", "동작구청", dict(agency_type="지자체"), "local"),
            ("2027년 스타트업 육성", "경기도", dict(agency_type="기초자치단체", ministry="경기도"), "local"),
            ("대학생 창업캠프", "한국항공대학교 산학협력단", dict(agency_type="교육"), "local"),
        ]
        for title, org, kwargs, expected in cases:
            with self.subTest(org=org):
                self.assertEqual(fetch_grants.classify_scope(title, org, **kwargs), expected)

    def test_tag_item_adds_scope_and_region(self):
        item = {"source": "k-startup", "title": "[경기] 판교 스타트업 입주기업 모집",
                "organization": "경기도", "agency_type": "지자체"}
        tagged = fetch_grants.tag_item(item)
        self.assertEqual(tagged["scope"], "local")
        self.assertEqual(tagged["region"], "경기")
        self.assertEqual(tagged["scope_label"], "지자체·TP")
        # 원본은 건드리지 않는다
        self.assertNotIn("scope", item)

        ccei_item = {"source": "ccei", "title": "창업 프로그램 참가자 모집",
                     "organization": "대구창조경제혁신센터", "region_hint": "대구"}
        tagged_ccei = fetch_grants.tag_item(ccei_item)
        self.assertEqual(tagged_ccei["scope"], "ccei")
        self.assertEqual(tagged_ccei["region"], "대구·경북")

    def test_normalize_dedupes_and_drops_expired(self):
        rows = [
            {"source": "k-startup", "id": "1", "title": "살아있는 공고", "organization": "창업진흥원",
             "starts_on": "2026-12-01", "ends_on": "2026-12-31", "url": "https://example.com/1"},
            {"source": "k-startup", "id": "1", "title": "살아있는 공고", "organization": "창업진흥원",
             "starts_on": "2026-12-01", "ends_on": "2026-12-31", "url": "https://example.com/1"},
            {"source": "k-startup", "id": "2", "title": "지난 공고", "organization": "창업진흥원",
             "starts_on": "2026-11-01", "ends_on": "2026-11-30", "url": "https://example.com/2"},
        ]
        out = fetch_grants.normalize(rows, today="2026-12-18")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["id"], "1")
        self.assertIn("scope", out[0])
        self.assertEqual(out[0]["region"], "전국")

    def test_parse_ccei_json_turns_rows_into_ccei_items(self):
        payload = {"result": {"size": 1, "list": [
            {"SEQ": "12345", "PROGRAM_TITLE": "창업 프로그램 모집", "CD_NM2": "부산",
             "C_SDATE": "2026.12.01", "C_EDATE": "2027.01.15", "SUPPORT_NM": "자금지원",
             "ELIGIBILITY": "all", "MOD_DATE": "2026.12.01"},
        ]}}
        rows = fetch_grants.parse_ccei_json(payload)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["source"], "ccei")
        self.assertEqual(row["starts_on"], "2026-12-01")
        self.assertEqual(row["ends_on"], "2027-01-15")
        self.assertTrue(row["url"].endswith("seq=12345"))
        tagged = fetch_grants.tag_item(row)
        self.assertEqual(tagged["scope"], "ccei")
        self.assertEqual(tagged["region"], "부산·울산·경남")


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


@unittest.skipUnless(HAS_BROWSER, "Playwright/Chromium이 없어 브라우저 테스트를 건너뜁니다")
class LiveRadarTests(unittest.TestCase):
    """실시간 공고 레이더(지자체·TP·창경) · 지역 필터 · 매칭 포인트 힌트."""

    SCOPE_LABEL = {"central": "중앙부처", "local": "지자체·TP", "ccei": "창조경제혁신센터"}

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BROWSER_DIR))
        ensure_chromium_libs()
        from playwright.sync_api import sync_playwright
        cls.server = Server().__enter__()
        cls._pw = sync_playwright().start()
        cls.browser = cls._pw.chromium.launch()
        cls.context = cls.browser.new_context(viewport={"width": 1280, "height": 900})
        cls.page = cls.context.new_page()
        cls.errors = []
        cls.page.on("pageerror", lambda e: cls.errors.append(str(e)))
        cls.page.on("console", cls._on_console)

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
            cls.context.close()
            cls.browser.close()
        finally:
            cls._pw.stop()
            cls.server.__exit__(None, None, None)

    def setUp(self):
        self.page.goto(self.server.url + "index.html", wait_until="domcontentloaded")
        self.page.evaluate("() => localStorage.clear()")
        self.page.reload(wait_until="domcontentloaded")
        self.page.wait_for_selector("#radarBlips .blip", timeout=8000)
        self.page.wait_for_function(
            "() => window.__KGR_LIVE__ && window.__KGR_LIVE__.items.length > 0", timeout=8000)

    def open_live_view(self):
        self.page.click("#viewTabLive")
        self.page.wait_for_selector("#liveList .live-card", timeout=5000)

    # 테스트 -------------------------------------------------------------
    def test_live_view_renders_all_cards_and_core_still_works(self):
        total = len(LIVE["items"])
        self.open_live_view()
        self.assertTrue(self.page.is_visible("#liveView"))
        self.assertFalse(self.page.is_visible("#coreView"))
        self.assertEqual(self.page.locator("#liveList .live-card").count(), total)
        self.assertEqual(self.page.locator("#liveList .match-hint").count(), total)
        self.assertGreater(self.page.locator("#liveList .live-card .match-hint li").count(), 0)
        self.assertEqual(self.page.inner_text("#liveResultCount"), str(total))
        self.assertEqual(self.page.inner_text("#liveCountN"), str(total))
        # 핵심 14종 카드는 숨겨져 있어도 그대로 유지
        self.assertEqual(self.page.locator(".grant").count(), len(GRANTS["grants"]))
        self.page.click("#viewTabCore")
        self.assertTrue(self.page.is_visible("#coreView"))
        self.assertFalse(self.page.is_visible("#liveView"))

    def test_agency_filter_chips(self):
        self.open_live_view()
        total = len(LIVE["items"])
        for scope in ("ccei", "local", "central"):
            self.page.click(f'#agencyChips [data-agency="{scope}"]')
            self.page.wait_for_timeout(60)
            expected = sum(1 for it in LIVE["items"] if it["scope"] == scope)
            self.assertEqual(self.page.locator("#liveList .live-card").count(), expected, scope)
            scopes = self.page.eval_on_selector_all(
                "#liveList .live-card", "els => Array.from(new Set(els.map(e => e.dataset.scope)))")
            self.assertEqual(scopes, [scope])
            pressed = self.page.eval_on_selector(
                f'#agencyChips [data-agency="{scope}"]', "el => el.getAttribute('aria-pressed')")
            self.assertEqual(pressed, "true")
        self.page.click('#agencyChips [data-agency="all"]')
        self.page.wait_for_timeout(60)
        self.assertEqual(self.page.locator("#liveList .live-card").count(), total)

    def test_my_region_toggle_filters_to_profile_location(self):
        self.page.select_option("#locationSelect", "경기")
        self.page.wait_for_timeout(80)
        # 시·도 선택 시 수도권/비수도권 구분도 자동 반영
        region_state = self.page.evaluate("() => window.__KGR_APP__.state.profile.region")
        self.assertEqual(region_state, "capital")
        self.open_live_view()
        self.assertFalse(self.page.is_disabled("#myRegionToggle"))
        self.page.check("#myRegionToggle")
        self.page.wait_for_timeout(80)
        regions = self.page.eval_on_selector_all(
            "#liveList .live-card", "els => Array.from(new Set(els.map(e => e.dataset.region)))")
        self.assertTrue(regions, "경기+전국 공고가 있어야 함")
        self.assertTrue(set(regions).issubset({"경기", "전국"}), regions)
        self.assertIn("경기", self.page.inner_text("#myRegionEcho"))
        shown = self.page.locator("#liveList .live-card").count()
        total = len(LIVE["items"])
        self.assertLess(shown, total)
        self.page.uncheck("#myRegionToggle")
        self.page.wait_for_timeout(80)
        self.assertEqual(self.page.locator("#liveList .live-card").count(), total)

    def test_live_search_filters_cards(self):
        self.open_live_view()
        self.page.fill("#liveSearchInput", "창조경제")
        self.page.wait_for_timeout(300)
        expected = sum(
            1 for it in LIVE["items"]
            if "창조경제" in " ".join([it["title"], it["organization"], it.get("category") or "",
                                      it["region"], self.SCOPE_LABEL[it["scope"]]]).lower()
        )
        self.assertGreater(expected, 0)
        self.assertEqual(self.page.locator("#liveList .live-card").count(), expected)

    def test_match_hint_on_curated_card_changes_with_profile(self):
        hint_pre = self.page.inner_text("#g-pre-startup-package .match-hint")
        self.assertIn("예비창업", hint_pre)
        self.assertIn("신청 대상", hint_pre)
        self.assertIn("사업화 자금", hint_pre)
        self.page.click('[data-field="age"] button[data-value="lt3"]')
        self.page.click('[data-field="companyType"] button[data-value="sole"]')
        self.page.wait_for_timeout(100)
        hint_sole = self.page.inner_text("#g-pre-startup-package .match-hint")
        self.assertIn("대상 아님", hint_sole)
        self.assertNotEqual(hint_pre, hint_sole)
        # 모든 핵심 사업 카드에 힌트가 붙는다
        self.assertEqual(self.page.locator(".grant .match-hint").count(), len(GRANTS["grants"]))

    def test_hint_logic_pure_functions(self):
        out = self.page.evaluate(
            """() => {
                const now = new Date('2026-12-18T10:00:00+09:00');
                const g = window.__KGR_DATA__.grants.find(x => x.id === 'pre-startup-package');
                const a = window.KGR.matchHint(g, {age:'pre', companyType:'pre', certs:['youth'], location:'서울'}, ['AI'], now);
                const b = window.KGR.matchHint(g, {age:'lt3', companyType:'sole', certs:[], location:'부산'}, [], now);
                const item = window.__KGR_LIVE__.items.find(x => x.scope === 'ccei' && x.region === '대전·세종·충청');
                const kw = item.title.includes('창업') ? ['창업'] : [item.category];
                const lh = window.KGR.liveHint(item, {location:'대전·세종·충청'}, kw, now);
                const localItem = window.__KGR_LIVE__.items.find(x => x.scope === 'local' && x.region === '경기');
                const lh2 = window.KGR.liveHint(localItem, {location:'경기'}, [], now);
                return {a, b, lh, lh2};
            }"""
        )
        self.assertEqual(len(out["a"]), 2)
        self.assertIn("예비창업", out["a"][0])
        self.assertIn("서울 소재", out["a"][0])
        self.assertIn("신청 대상", out["a"][0])
        self.assertIn("대상 아님", out["b"][0])
        self.assertEqual(len(out["lh"]), 2)
        self.assertIn("창조경제혁신센터", out["lh"][0])
        self.assertIn("내 소재지(대전·세종·충청)", out["lh"][1])
        self.assertIn("관심 키워드", out["lh"][1])
        self.assertEqual(len(out["lh2"]), 2)
        self.assertIn("경기", out["lh2"][0])
        self.assertIn("내 소재지(경기)", out["lh2"][1])

    def test_visible_live_pure_filters(self):
        out = self.page.evaluate(
            """() => {
                const now = new Date('2026-12-18T10:00:00+09:00');
                const all = window.__KGR_LIVE__.items;
                const ccei = window.KGR.visibleLive(all, {location:'all'}, [], {agency:'ccei'}, now);
                const region = window.KGR.visibleLive(all, {location:'부산·울산·경남'}, ['창업'], {agency:'local', onlyMyRegion:true}, now);
                const dl = window.KGR.liveDeadline({ends_on:'2026-12-21'}, now);
                return {
                  cceiCount: ccei.length,
                  cceiScopes: Array.from(new Set(ccei.map(r => r.item.scope))),
                  regionCount: region.length,
                  regionScopes: Array.from(new Set(region.map(r => r.item.scope))),
                  regionRegions: Array.from(new Set(region.map(r => r.item.region))),
                  firstDday: region[0].dl.dday,
                  lastDday: region[region.length - 1].dl.dday,
                  dl
                };
            }"""
        )
        ccei_total = sum(1 for it in LIVE["items"] if it["scope"] == "ccei")
        self.assertEqual(out["cceiCount"], ccei_total)
        self.assertEqual(out["cceiScopes"], ["ccei"])
        self.assertGreater(out["regionCount"], 0)
        self.assertEqual(out["regionScopes"], ["local"])
        self.assertTrue(set(out["regionRegions"]).issubset({"부산·울산·경남", "전국"}), out["regionRegions"])
        if out["firstDday"] is not None and out["lastDday"] is not None:
            self.assertLessEqual(out["firstDday"], out["lastDday"])
        self.assertEqual(out["dl"]["label"], "D-3")
        self.assertTrue(out["dl"]["urgent"])

    def test_no_horizontal_overflow_mobile_live_view(self):
        mobile = self.context.new_page()
        mobile_errors = []
        mobile.on("pageerror", lambda e: mobile_errors.append(str(e)))
        mobile.goto(self.server.url + "index.html", wait_until="domcontentloaded")
        mobile.wait_for_selector("#radarBlips .blip", timeout=8000)
        mobile.wait_for_function("() => window.__KGR_LIVE__ && window.__KGR_LIVE__.items.length > 0", timeout=8000)
        mobile.click("#viewTabLive")
        mobile.wait_for_selector("#liveList .live-card", timeout=5000)
        metrics = mobile.evaluate("() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")
        self.assertLessEqual(metrics["sw"], metrics["cw"] + 1, f"가로 넘침: {metrics}")
        self.assertEqual(mobile_errors, [])
        mobile.close()

    def test_no_console_errors_during_flow(self):
        self.open_live_view()
        self.page.click('#agencyChips [data-agency="local"]')
        self.page.click('#agencyChips [data-agency="all"]')
        self.page.click("#viewTabCore")
        self.page.wait_for_timeout(120)
        self.assertEqual(self.errors, [], msg=" | ".join(self.errors))


if __name__ == "__main__":
    unittest.main(verbosity=2)
