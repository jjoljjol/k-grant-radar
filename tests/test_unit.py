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
from datetime import date, datetime, timedelta, timezone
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

    # --- 2차 리뷰 결함 2·3·4 회귀 테스트 -----------------------------------
    def test_curated_checked_at_and_live_basis_date_match(self):
        """핵심 18종 기준일(2026-12-24, 2027 통합공고 확인)과 실시간 공고 수집일(2026-12-18)을 각각 기록한다."""
        self.assertEqual(GRANTS["meta"]["checkedAt"], "2026-12-24")
        gen = datetime.fromisoformat(LIVE["generated_at"].replace("Z", "+00:00"))
        kst = timezone(timedelta(hours=9))
        self.assertEqual(gen.astimezone(kst).strftime("%Y-%m-%d"), "2026-12-18")
        idx = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("2026-12-24(checkedAt)", idx)
        self.assertNotIn("2026-12-18(checkedAt)", idx)
        self.assertNotIn("2026-12-09(checkedAt)", idx)

    def test_curated_status_consistent_with_checked_at(self):
        """checkedAt(2026-12-24) 기준 open/closed 마감일과 공개 모집 상태가 어긋나지 않는다."""
        checked = GRANTS["meta"]["checkedAt"]
        for grant in GRANTS["grants"]:
            cycle = grant["cycle"]
            deadline = cycle.get("deadline")
            if deadline:
                day = str(deadline)[:10]
                if cycle["status"] == "open":
                    self.assertGreaterEqual(day, checked, grant["id"])
                elif cycle["status"] == "closed":
                    self.assertLess(day, checked, grant["id"])
        by = {g["id"]: g for g in GRANTS["grants"]}
        self.assertEqual(by["tips"]["cycle"]["status"], "open")
        self.assertEqual(by["smart-factory"]["cycle"]["status"], "open")
        self.assertEqual(by["newgrowth-2027"]["cycle"]["status"], "open")
        self.assertEqual(by["semas-policy-fund"]["cycle"]["status"], "rolling")
        self.assertEqual(by["export-voucher"]["cycle"]["status"], "expected")
        self.assertEqual(by["innovation-voucher"]["cycle"]["status"], "expected")

    # --- 2027 통합공고(제2026-693호) · 모두의 창업 패치 회귀 테스트 -------------
    def test_2027_integrated_notice_programs_and_budgets(self):
        """2027 통합공고의 예산·공고 월과 신설 사업 카드가 데이터에 반영되어 있다."""
        by = {g["id"]: g for g in GRANTS["grants"]}
        # 신규 최상위 카드: 모두의 창업 프로젝트
        modoo = by["modoo-startup"]
        self.assertEqual(modoo["cycle"]["status"], "expected")
        self.assertIn("2월 또는 3월", modoo["cycle"]["nextWindow"])
        self.assertIn("4,411", modoo["support"]["amount"])
        self.assertIn("4,221", modoo["support"]["amount"])
        self.assertIn("2만 명", modoo["scale"])
        # 2027년 1월 공고 3종 예산·공고 월
        self.assertIn("469.2", by["early-startup-package"]["support"]["detail"])
        self.assertIn("2027년 1월", by["early-startup-package"]["cycle"]["nextWindow"])
        self.assertIn("585", by["growth-package"]["support"]["detail"])
        self.assertIn("2027년 1월", by["growth-package"]["cycle"]["nextWindow"])
        self.assertIn("469", by["restart-package"]["support"]["detail"])
        self.assertIn("2027년 1월", by["restart-package"]["cycle"]["nextWindow"])
        # 신설·변화 사업 카드
        self.assertIn("1,700", by["startup-city-project"]["support"]["amount"])
        self.assertIn("595", by["restart-school"]["support"]["amount"])
        self.assertIn("334", by["restart-cheer"]["support"]["amount"])
        self.assertTrue(by["youth-academy"]["cycle"]["nextWindow"].startswith("2027년 3월"))
        self.assertIn("300억원", by["youth-academy"]["support"]["detail"])
        self.assertTrue(any("300억원" in n for n in by["youth-academy"]["notes"]))
        # 2027년 통합공고 기준 창업중심대학은 7년 이내 창업기업 대상
        self.assertEqual(by["startup-university"]["rules"]["age"], ["lt3", "lt7"])

    def test_pre_startup_package_not_in_2027_notice_and_points_fixed(self):
        """예비창업패키지는 2027 통합공고 목록 미포함으로 표시하고, 2026년 2차 공고의 가점 오류를 고쳤다."""
        by = {g["id"]: g for g in GRANTS["grants"]}
        pre = by["pre-startup-package"]
        self.assertIn("2027년 통합공고", pre["cycle"]["label"])
        self.assertIn("미포함", pre["cycle"]["label"])
        self.assertNotIn("폐지 확정", pre["cycle"]["label"])
        # 2026년 2차 수정공고(제2026-207호) 10쪽 기준 가점 최대 3점
        self.assertEqual(pre.get("maxPoints"), 3)
        self.assertEqual(len(pre["points"]), 3)
        self.assertEqual({p["id"] for p in pre["points"]}, {"ai-grad", "contest-minister", "climate-tech"})
        self.assertEqual(sum(p["score"] for p in pre["points"]), 4)
        self.assertIn("면제", pre["pointsNote"])
        self.assertIn("우선선정", pre["pointsNote"])
        self.assertIn("attach2-proof", pre["documents"])
        self.assertIn("2026년 7월 28일", " ".join(pre["notes"]))

    def test_2027_policy_tracks_are_valid(self):
        """8대 분류 정의가 8개이고, 태그된 사업의 policyTrack이 모두 그 안에 있다."""
        tracks = GRANTS.get("policyTracks", {})
        self.assertEqual(len(tracks.get("names", [])), 8)
        names = set(tracks["names"])
        tagged = [g for g in GRANTS["grants"] if g.get("policyTrack")]
        self.assertGreaterEqual(len(tagged), 9)
        for g in tagged:
            self.assertIn(g["policyTrack"], names, g["id"])

    def test_service_worker_cache_version_bumped(self):
        sw = (ROOT / "sw.js").read_text(encoding="utf-8")
        m = re.search(r"const VERSION = 'kgr-v(\d+)\.(\d+)\.(\d+)'", sw)
        self.assertIsNotNone(m)
        self.assertGreaterEqual(tuple(int(x) for x in m.groups()), (1, 6, 0))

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
        self.assertEqual(scopes, {"central", "local", "ccei", "private"})
        for it in items:
            self.assertIn(it["region"], fetch_grants.REGION_BUCKETS, it["title"])
            self.assertTrue(it["url"].startswith("https://"), it["title"])
            self.assertTrue(it["title"].strip())
        # 각 분류가 실제로 채워져 있는지 (가짜가 아닌 공개 소스 수집 결과)
        for scope in ("central", "local", "ccei", "private"):
            self.assertGreater(sum(1 for it in items if it["scope"] == scope), 0, scope)
        # 17개 시·도 버킷이 모두 REGION_BUCKETS 안에 있고, 옛 권역 묶음은 없다
        self.assertEqual(len(fetch_grants.REGION_BUCKETS), 18)
        for old in ("대전·세종·충청", "부산·울산·경남", "대구·경북", "광주·전라"):
            self.assertNotIn(old, fetch_grants.REGION_BUCKETS)

    def test_live_data_has_no_duplicate_normalized_titles(self):
        keys = {}
        for it in LIVE["items"]:
            key = fetch_grants.dedupe_key(it)
            self.assertNotIn(key, keys, f"중복 공고: {keys.get(key)!r} ↔ {it['title']!r}")
            keys[key] = it["title"]

    def test_live_summary_fields_are_strings(self):
        for it in LIVE["items"]:
            for key in ("target", "excluded", "support"):
                if key in it:
                    self.assertIsInstance(it[key], str, it["title"])
        # 상세 힌트 보강으로 일부 지방·창경 공고에는 요약이 담긴다
        self.assertGreater(sum(1 for it in LIVE["items"] if it.get("support")), 0)
        self.assertGreater(sum(1 for it in LIVE["items"] if it.get("target")), 0)

    def test_live_data_matches_declared_counts(self):
        items = LIVE["items"]
        self.assertEqual(LIVE["count"], len(items))
        for scope, n in LIVE.get("scope_counts", {}).items():
            self.assertEqual(n, sum(1 for it in items if it["scope"] == scope))

    def test_live_ccei_reception_dates_are_not_program_periods(self):
        """회귀: 창경 공고는 R_*(접수기간)만 쓰고 C_*(프로그램 기간)를 접수기간으로 쓰지 않는다."""
        items = LIVE["items"]
        by_id = {it.get("id"): it for it in items if it.get("source") == "ccei"}
        # CES 2027 대전통합관(10487): 접수 2026.06.18~2026.07.01(마감) — 프로그램 기간 2027.01.06~01.09로 잡히면 안 된다
        self.assertNotIn("10487", by_id)
        # 접수기간이 지난 다른 창경 공고도 남아 있지 않다
        for expired_id in ("10226", "10423", "10649", "10664"):
            self.assertNotIn(expired_id, by_id)
        # 모든 실시간 공고는 실시간 공고 수집일 이후 마감이거나 일정 미정(양 끝 없음)이다
        # (실시간 데이터는 2026-12-18 스냅샷, 핵심 데이터 checkedAt은 2027 통합공고 확인일 2026-12-24)
        gen = datetime.fromisoformat(LIVE["generated_at"].replace("Z", "+00:00"))
        today = gen.astimezone(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
        for it in items:
            ends = it.get("ends_on")
            if ends:
                self.assertGreaterEqual(ends, today, f"{it.get('title')} ({ends})")

    def test_live_detail_summaries_signal_truncation(self):
        """요약이 잘린 카드는 말줄임표만 남기지 않고 원문 확인 안내를 붙인다."""
        for it in LIVE["items"]:
            for key in ("target", "excluded", "support"):
                val = it.get(key) or ""
                self.assertFalse(val.endswith("…"), f"{it['title']} {key}가 말줄임표로 끝남")
                if "요약 일부 생략" in val:
                    self.assertIn("원문에서 확인", val)
        truncated = [it for it in LIVE["items"] if "요약 일부 생략" in (it.get("support") or "")]
        self.assertGreater(len(truncated), 0)
        for it in truncated:
            self.assertIn("원문에서 확인", it["support"])


# --------------------------------------------------------------------------
# 1-b. 수집 파이프라인 분류 함수 (scope / region)
# --------------------------------------------------------------------------
class PipelineTests(unittest.TestCase):
    def test_region_buckets_are_17_sido(self):
        self.assertEqual(
            fetch_grants.REGION_BUCKETS,
            ["전국", "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
             "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주"],
        )
        self.assertEqual(len(fetch_grants.SIDO_BUCKETS), 17)
        self.assertEqual(fetch_grants.CAPITAL_REGIONS, {"서울", "경기", "인천"})

    def test_region_buckets_are_standardized(self):
        cases = [
            ("[경기] 남양주시 2027년 서울국제식품산업대전 참가 업체 모집", "경기도", "경기도", "경기"),
            ("[경남] 거제시 2027년 해양수산사업 공고", "경상남도", "", "경남"),
            ("[충남] 금산군 2026년 소상공인 노후시설 개선 사업", "충청남도", "", "충남"),
            ("동작구 청석창업지원센터 공유오피스 입주기업 모집", "동작구청", "", "서울"),
            ("2027 상반기 중랑창업지원센터 신규 입주기업 모집", "중랑창업지원센터", "", "서울"),
            ("2027년 상반기 KDB NextONE 전북 1기 스타트업 모집", "씨엔티테크(주)", "", "전북"),
            ("제4차 대덕특구 기업 애로해결 바우처 지원사업", "대전창조경제혁신센터", "대전", "대전"),
            ("2027년 AI데이터센터 서비스 이용자 정기모집", "부산경제진흥원", "", "부산"),
            ("제주 로컬 창업 지원", "제주창조경제혁신센터", "제주", "제주"),
            ("강원 로컬벤처기업 육성사업", "강원창조경제혁신센터", "강원", "강원"),
            ("인천 스타트업 프로그램", "인천테크노파크", "", "인천"),
            ("전국 대학생 창업경진대회", "한국창업보육협회", "", "전국"),
            # 17개 시·도 개별 세분화 (기존 권역 묶음 → 개별 시·도)
            ("[부산] 소상공인 에너지바우처 지급 신청기간 연장 공고", "부산광역시", "부산광역시", "부산"),
            ("[경남] 2027년 마을기업 모집 공고", "경상남도", "경상남도", "경남"),
            ("[울산] 2026년 U-OASIS 프로그램 참가기업 모집", "울산창조경제혁신센터", "울산", "울산"),
            ("[대구] 달서구 2026년 안심식당 신규업소 모집", "대구광역시", "대구광역시", "대구"),
            ("[세종] 2027년 (예비)마을기업 모집 공고", "세종특별자치시", "세종특별자치시", "세종"),
            ("[충북] 청주시 2027년 가족친화음식점 참여업소 모집", "충청북도", "충청북도", "충북"),
            ("[충남] 금산군 2026년 소상공인 노후시설 개선 사업", "충청남도", "충청남도", "충남"),
            ("[전북] 부안군 2027년 국산 콩 가공산업화 지원사업", "전북특별자치도", "전북특별자치도", "전북"),
            ("[전남광주] 여수시 2027년 농업기술보급 시범사업", "전남광주통합특별시", "전남광주통합특별시", "전남"),
            ("[전남광주] 광주여자대학교 RISE사업단 실증 지원", "전남광주통합특별시", "전남광주통합특별시", "광주"),
            ("[경북] 포항시 2026년 창업보육센터 졸업기업 육성", "경상북도", "경상북도", "경북"),
            ("[제주] 2027년 어업기반정비사업 대상자 모집", "제주특별자치도", "제주특별자치도", "제주"),
        ]
        for title, org, hint, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(fetch_grants.extract_region(title, org, hint), expected)

    def test_extract_region_prevents_seoul_seongnam_mistagging(self):
        """서울·성남·판교 등 지역 공고가 '전국'으로 오태깅되지 않는다."""
        cases = [
            ("2027년 성남시 스타트업 지원사업", "성남산업진흥원", "", "경기"),
            ("판교 테크노밸리 입주기업 모집", "(주)오픈놀", "", "경기"),
            ("수원시 청년창업 지원", "", "", "경기"),
            ("용인시 스타트업 육성", "", "", "경기"),
            ("고양시 창업 지원", "", "", "경기"),
            ("화성시 기업지원 공고", "", "", "경기"),
            ("부천시 스타트업 지원", "", "", "경기"),
            ("안양시 창업 지원", "", "", "경기"),
            ("안산시 청년창업", "", "", "경기"),
            ("2026 서울그린바이오허브 19차 입주기업 모집", "(주)오픈놀", "", "서울"),
            ("강남구 창업지원센터 입주기업 모집", "", "", "서울"),
            ("서초구 스타트업 지원", "", "", "서울"),
            ("마포구 창업 교육", "", "", "서울"),
            ("구로구 기업 지원", "", "", "서울"),
            ("성동구 창업공간 모집", "", "", "서울"),
            ("영등포구 청년창업 지원", "", "", "서울"),
            ("해운대 스타트업 지원", "", "", "부산"),
            ("센텀 창업 지원사업", "", "", "부산"),
            ("창원시 벤처투자 매칭", "", "", "경남"),
            ("진주시 2027년 창업 지원사업", "", "", "경남"),
            ("김해시 스타트업 육성", "", "", "경남"),
            ("양산시 기업지원 공고", "", "", "경남"),
            ("춘천시 창업 지원", "", "", "강원"),
            ("원주시 스타트업 모집", "", "", "강원"),
            ("강릉시 청년창업", "", "", "강원"),
            # 대학·기관 소재지
            ("한국항공대학교 창업보육센터 신규 입주기업 모집", "한국항공대학교 산학협력단", "", "경기"),
            ("숭실대학교 캠퍼스타운 프로그래밍 캠프", "숭실대학교산학협력단", "", "서울"),
            ("부산대학교 창업보육센터 모집", "부산대학교 산학협력단", "", "부산"),
            ("경북대학교 상주캠퍼스 보육생 모집", "경북대학교 상주캠퍼스", "", "경북"),
            ("충북대학교 글로벌 테크벤처센터 모집", "충북대학교", "", "충북"),
            ("전남대학교 창업 지원", "전남대학교", "", "광주"),
            ("남서울대학교 창업보육센터 입주기업 모집(천안소재)", "남서울대학교산학협력단", "", "충남"),
            # 일반 단어 오탐 방지(대전환·음성·양산·예산 등)
            ("2027년 대전환 대응 지원사업", "", "", "전국"),
            ("2026년 음성 AI 콘텐츠 지원사업", "", "", "전국"),
            ("시제품 양산 지원사업", "", "", "전국"),
            ("2027년 예산 편성 안내", "", "", "전국"),
            ("2027년 고령자 일자리 지원사업", "", "", "전국"),
        ]
        for title, org, hint, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(fetch_grants.extract_region(title, org, hint), expected)
        # 성남·서울 공고가 전국으로 남지 않는다
        self.assertNotEqual(fetch_grants.extract_region("2027년 성남시 스타트업 지원사업", "성남산업진흥원"), "전국")
        self.assertEqual(fetch_grants.extract_region("2026 서울그린바이오허브 입주기업 모집", "(주)오픈놀"), "서울")

    def test_scope_classification(self):
        cases = [
            ("예비창업패키지 모집", "창업진흥원", dict(), "central"),
            ("데이터바우처 수요기업 모집", "한국데이터산업진흥원", dict(), "central"),
            ("스마트공장 지원", "중소기업기술정보진흥원", dict(agency_type=""), "central"),
            ("수출 지원", "대한무역투자진흥공사", dict(), "central"),
            ("임대공급 공고", "한국토지주택공사 경기남부지역본부", dict(agency_type="공공"), "central"),
            ("청년 창업 프로그램", "부산창조경제혁신센터", dict(), "ccei"),
            ("AI데이터센터 이용자 모집", "대전창조경제혁신센터", dict(source="ccei"), "ccei"),
            ("창업도시 프로젝트", "대전광역시", dict(agency_type="대전창조경제혁신센터", ministry="대전광역시"), "ccei"),
            ("제조혁신 지원사업", "경기대진테크노파크", dict(), "local"),
            ("입주기업 모집", "동작구청", dict(agency_type="지자체"), "local"),
            ("2027년 스타트업 육성", "경기도", dict(agency_type="기초자치단체", ministry="경기도"), "local"),
            ("유스센터 모집", "야탑유스센터", dict(agency_type="공공"), "local"),
            ("부산 정보산업 지원", "부산정보산업진흥원", dict(agency_type="공공"), "local"),
            # 대학·민간·협회·조합·기업은 private 버킷
            ("대학생 창업캠프", "한국항공대학교 산학협력단", dict(agency_type="교육"), "private"),
            ("인천대 아카데미", "국립대학법인 인천대학교", dict(agency_type="공공"), "private"),
            ("스타트업 모집", "씨엔티테크(주)", dict(agency_type="민간"), "private"),
            ("프로그램", "(주)오픈놀", dict(agency_type="민간"), "private"),
            ("창업보육 사업", "한국창업보육협회", dict(), "private"),
            ("지원사업", "(사)경기경영자총협회", dict(agency_type="민간"), "private"),
            ("학술대회", "한국중소벤처기업학회", dict(), "private"),
            ("노동아카데미", "대구노동권익센터", dict(agency_type="민간"), "private"),
            ("2026년 3D프린팅 활용지원", "쓰리디프린팅연구조합", dict(agency_type="민간"), "private"),
        ]
        for title, org, kwargs, expected in cases:
            with self.subTest(org=org):
                self.assertEqual(fetch_grants.classify_scope(title, org, **kwargs), expected)
        self.assertEqual(fetch_grants.SCOPES, ["central", "local", "ccei", "private"])
        self.assertEqual(fetch_grants.SCOPE_LABEL["private"], "대학·민간")

    def test_central_agencies_are_prioritized_over_local_keywords(self):
        """결함 2: 중앙·국가 산하 전문기관·진흥원·공사는 지역 키워드가 있어도 central."""
        central_orgs = [
            "국방기술진흥연구소", "한국로봇산업진흥원", "한국콘텐츠진흥원", "한국산업기술진흥원",
            "한국산업기술기획평가원", "한국연구재단", "한국환경산업기술원", "정보통신산업진흥원",
            "한국지능정보사회진흥원", "한국데이터산업진흥원", "중소기업유통센터", "소상공인시장진흥공단",
            "한국농업기술진흥원", "해양수산과학기술진흥원", "국토교통과학기술진흥원", "한국전력공사",
            "한국수자원공사", "한국디자인진흥원", "한국무역협회", "대한무역투자진흥공사",
            "한국생산성본부", "한국발명진흥회",
        ]
        for org in central_orgs:
            with self.subTest(org=org):
                self.assertEqual(fetch_grants.classify_scope("지원사업 공고", org), "central")
        # 지역 키워드·지역 본부명이 붙어도 central 우선
        for org in ("한국로봇산업진흥원 대구지원단", "한국디자인진흥원 서울센터", "한국전력공사 부산울산본부"):
            with self.subTest(org=org):
                self.assertEqual(fetch_grants.classify_scope("[부산] 지역 기업 지원", org), "central")
        # 기존 지역·민간 분류는 유지된다
        self.assertEqual(fetch_grants.classify_scope("제조혁신", "경기대진테크노파크"), "local")
        self.assertEqual(fetch_grants.classify_scope("창업캠프", "한국창업보육협회"), "private")

    def test_live_data_has_no_central_org_in_local_or_private(self):
        for it in LIVE["items"]:
            org = it.get("organization") or ""
            if any(tok in org for tok in fetch_grants.CENTRAL_ORG_TOKENS):
                self.assertEqual(it["scope"], "central", f"{org} / {it['title']}")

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
        self.assertEqual(tagged_ccei["region"], "대구")

        private_item = {"source": "k-startup", "title": "한국항공대학교 창업보육센터 입주기업 모집",
                        "organization": "한국항공대학교 산학협력단", "agency_type": "교육"}
        tagged_private = fetch_grants.tag_item(private_item)
        self.assertEqual(tagged_private["scope"], "private")
        self.assertEqual(tagged_private["scope_label"], "대학·민간")
        self.assertEqual(tagged_private["region"], "경기")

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

    def test_normalize_title_dedupes_cross_source_but_keeps_regions_apart(self):
        rows = [
            # 같은 공고 — 띄어쓰기·따옴표만 다름 (서로 다른 출처)
            {"source": "k-startup", "id": "a1", "title": "2027년 「모두의 창업 프로젝트」 멘토기관 모집 공고",
             "organization": "창업진흥원", "agency_type": "공공", "starts_on": "2026-12-17", "ends_on": "2027-01-14", "url": "https://example.com/a1"},
            {"source": "bizinfo", "id": "b1", "title": "2027년 모두의 창업 프로젝트 멘토기관 모집 공고",
             "organization": "중소벤처기업부", "ministry": "중소벤처기업부", "starts_on": "2026-12-17", "ends_on": "2027-01-14",
             "url": "https://example.com/b1", "support": "멘토기관 운영 지원"},
            # 같은 제목이 같은 지역에서 두 번 — 하나만 남기고 빈 필드는 병합
            {"source": "k-startup", "id": "c1", "title": "[안양대학교 창업보육센터] 2026년 하반기 신규 입주기업 모집",
             "organization": "안양대학교 창업보육센터", "agency_type": "교육", "starts_on": "2026-10-15", "ends_on": "2026-12-31", "url": "https://example.com/c1"},
            {"source": "k-startup", "id": "c2", "title": "[안양대학교 창업보육센터]  2026년 하반기 신규 입주기업 모집",
             "organization": "안양대학교 창업보육센터", "agency_type": "교육", "starts_on": "2026-11-23", "ends_on": "2026-12-31", "url": "https://example.com/c2"},
            # 제목은 비슷해도 지역이 다르면 다른 공고
            {"source": "bizinfo", "id": "d1", "title": "[강원] 2027년 마을기업 모집 공고", "organization": "강원특별자치도", "ministry": "강원특별자치도", "ends_on": "2026-12-30", "url": "https://example.com/d1"},
            {"source": "bizinfo", "id": "d2", "title": "[경남] 2027년 마을기업 모집 공고", "organization": "경상남도", "ministry": "경상남도", "ends_on": "2026-12-30", "url": "https://example.com/d2"},
            # "스타트업 원스톱 지원센터" — 대구·전북 지역이 다르므로 별도 유지
            {"source": "ccei", "id": "e1", "title": "「스타트업 원스톱 지원센터」", "organization": "대구창조경제혁신센터",
             "agency_type": "창조경제혁신센터", "region_hint": "대구", "ends_on": "2027-11-30", "url": "https://example.com/e1"},
            {"source": "ccei", "id": "e2", "title": "스타트업 원스톱 지원센터", "organization": "전북창조경제혁신센터",
             "agency_type": "창조경제혁신센터", "region_hint": "전북", "ends_on": "2027-12-31", "url": "https://example.com/e2"},
        ]
        out = fetch_grants.normalize(rows, today="2026-12-18")
        self.assertEqual(len(out), 6)  # 모두의 창업 1 + 안양대 1 + 마을기업 2 + 원스톱 2
        merged = next(x for x in out if "모두의 창업" in x["title"])
        self.assertEqual(merged["support"], "멘토기관 운영 지원")
        anyang = [x for x in out if "안양대학교" in x["title"]]
        self.assertEqual(len(anyang), 1)
        self.assertEqual(anyang[0]["region"], "경기")
        regions = sorted(x["region"] for x in out if "마을기업" in x["title"])
        self.assertEqual(regions, ["강원", "경남"])
        centers = sorted(x["region"] for x in out if "원스톱" in x["title"])
        self.assertEqual(centers, ["대구", "전북"])

    def test_normalize_title_prefix_and_symbols(self):
        self.assertEqual(
            fetch_grants.normalize_title("2027년 「모두의 창업 프로젝트」 멘토기관 모집 공고"),
            fetch_grants.normalize_title("2027년 모두의 창업 프로젝트 멘토기관 모집 공고"),
        )
        self.assertEqual(
            fetch_grants.normalize_title("[경기] 2027년 마을기업 모집 공고"),
            fetch_grants.normalize_title("2027년 마을기업 모집 공고"),
        )
        self.assertEqual(fetch_grants.normalize_title("(마감) 2026년 스타트업 지원"), "2026년스타트업지원")
        self.assertNotEqual(fetch_grants.normalize_title("2026년 스타트업 지원"), fetch_grants.normalize_title("2027년 스타트업 지원"))

    def test_parse_ccei_json_turns_rows_into_ccei_items(self):
        payload = {"result": {"size": 2, "list": [
            {"SEQ": "12345", "PROGRAM_TITLE": "창업 프로그램 모집", "CD_NM2": "부산",
             "R_SDATE": "2026.12.01", "R_EDATE": "2027.01.15",
             "C_SDATE": "2027.02.01", "C_EDATE": "2027.03.31", "SUPPORT_NM": "자금지원",
             "ELIGIBILITY": "all", "MOD_DATE": "2026.12.01"},
            {"SEQ": "12346", "PROGRAM_TITLE": "프로그램 기간만 있는 공고", "CD_NM2": "대전",
             "R_SDATE": "", "R_EDATE": "",
             "C_SDATE": "2026.12.01", "C_EDATE": "2027.01.15", "SUPPORT_NM": "복합지원",
             "ELIGIBILITY": "all", "MOD_DATE": "2026.12.01"},
        ]}}
        rows = fetch_grants.parse_ccei_json(payload)
        self.assertEqual(len(rows), 2)
        row = rows[0]
        self.assertEqual(row["source"], "ccei")
        self.assertEqual(row["starts_on"], "2026-12-01")
        self.assertEqual(row["ends_on"], "2027-01-15")
        # 접수기간(R_*)이 없으면 프로그램 기간(C_*)을 접수기간으로 쓰지 않는다
        self.assertIsNone(rows[1]["starts_on"])
        self.assertIsNone(rows[1]["ends_on"])
        self.assertTrue(row["url"].endswith("seq=12345"))
        tagged = fetch_grants.tag_item(row)
        self.assertEqual(tagged["scope"], "ccei")
        self.assertEqual(tagged["region"], "부산")

    def test_parse_ccei_uses_reception_dates_not_program_dates(self):
        """회귀: CES 2027 대전통합관은 접수 2026.06.18~07.01, 프로그램 기간 2027.01.06~01.09."""
        payload = {"result": {"list": [
            {"SEQ": "10487", "PROGRAM_TITLE": "「CES 2027 대전통합관」 전시 참가기업 모집 연장 공고(~7/1)",
             "CD_NM2": "대전", "R_SDATE": "2026.06.18", "R_EDATE": "2026.07.01",
             "C_SDATE": "2027.01.06", "C_EDATE": "2027.01.09"},
        ]}}
        row = fetch_grants.parse_ccei_json(payload)[0]
        self.assertEqual((row["starts_on"], row["ends_on"]), ("2026-06-18", "2026-07-01"))
        # 수집 기준일 기준 이미 지난 접수기간은 normalize에서 제외된다
        self.assertEqual(fetch_grants.normalize([row], today="2026-12-18"), [])

    def test_clip_detail_marks_truncation_with_original_notice_hint(self):
        long = "첫 번째 문장은 조금 길게 작성합니다. " + "가" * 400 + "."
        out = fetch_grants._clip_detail(long, limit=60)
        self.assertLessEqual(len(out), 60)
        self.assertIn("요약 일부 생략", out)
        self.assertIn("원문에서 확인", out)
        # 가능하면 문장 경계에서 자른다
        self.assertEqual(out, "첫 번째 문장은 조금 길게 작성합니다. … (요약 일부 생략 · 원문에서 확인)")
        short = "짧은 요약입니다."
        self.assertEqual(fetch_grants._clip_detail(short), short)

    def test_detail_parsers_extract_summary_fields(self):
        k_html = (
            '<p class="tit">신청기간</p><p class="txt">2026.12.01~12.31</p></li>'
            '<p class="tit">신청대상</p><p class="txt">- 창업 7년 미만 기업</p></li>'
            '<p class="tit">제외대상</p><p class="txt">- 체납자</p></li>'
            '<p class="tit">지원내용</p><p class="txt">- 사업화 자금 지원</p></li>'
        )
        k_fields = fetch_grants.parse_kstartup_detail(k_html)
        self.assertEqual(k_fields["target"], "- 창업 7년 미만 기업".replace("- ", ""))
        self.assertIn("체납자", k_fields["excluded"])
        self.assertIn("사업화 자금", k_fields["support"])

        c_html = (
            '<div class="vw_article"><p>▶지원대상</p><p>- 대덕특구 소재 기업</p>'
            '<p>▶ 지원내용</p><p>- 전문가 자문 및 바우처 지원</p>'
            '<p>▶신청기간</p><p>- 2026.12.02~12.15</p></div>'
        )
        c_fields = fetch_grants.parse_ccei_detail(c_html)
        self.assertIn("대덕특구 소재 기업", c_fields["target"])
        self.assertIn("전문가 자문", c_fields["support"])
        self.assertNotIn("2026.12.02", c_fields["support"])

        b_html = (
            '<span class="s_title">소관부처·지자체</span><div class="txt">경기도</div>'
            '<span class="s_title">사업개요</span><div class="txt"><p>경기도 도예업체 전시회 참가 지원</p>'
            '<p>☞ 지원대상 : 경기도 소재 도예업체</p></div>'
        )
        b_fields = fetch_grants.parse_bizinfo_detail(b_html)
        self.assertIn("도예업체 전시회", b_fields["support"])
        self.assertIn("도예업체", b_fields["target"])
        self.assertEqual(fetch_grants._ccei_eligibility("all"), "제한 없음(전체)")
        self.assertEqual(fetch_grants._ccei_eligibility("text"), "")
        self.assertEqual(fetch_grants._ccei_eligibility("7년 이내 스타트업"), "7년 이내 스타트업")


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
        # .blip:hover .dot { r: 6 } CSS 때문에 실제 마우스 클릭은 element is not stable로 대기할 수 있어 클릭 이벤트를 직접 보낸다
        self.page.locator('.blip[data-id="tips"] .dot').dispatch_event("click")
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

    SCOPE_LABEL = {"central": "중앙부처", "local": "지자체·TP", "ccei": "창조경제혁신센터", "private": "대학·민간"}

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
        # 핵심 18종 카드는 숨겨져 있어도 그대로 유지
        self.assertEqual(self.page.locator(".grant").count(), len(GRANTS["grants"]))
        self.page.click("#viewTabCore")
        self.assertTrue(self.page.is_visible("#coreView"))
        self.assertFalse(self.page.is_visible("#liveView"))

    def test_agency_filter_chips(self):
        self.open_live_view()
        total = len(LIVE["items"])
        labels = self.page.eval_on_selector_all(
            "#agencyChips .chip", "els => els.map(e => e.textContent.trim())")
        self.assertEqual(labels, ["전체", "중앙부처", "지자체·TP", "창조경제혁신센터", "대학·민간"])
        for scope in ("ccei", "local", "central", "private"):
            self.page.click(f'#agencyChips [data-agency="{scope}"]')
            self.page.wait_for_timeout(60)
            expected = sum(1 for it in LIVE["items"] if it["scope"] == scope)
            self.assertGreater(expected, 0, scope)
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
                                      it.get("target") or "", it.get("support") or "", it.get("excluded") or "",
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
                const item = window.__KGR_LIVE__.items.find(x => x.scope === 'ccei' && x.region === '대전');
                const kw = item.title.includes('창업') ? ['창업'] : [item.category];
                const lh = window.KGR.liveHint(item, {location:'대전'}, kw, now);
                const localItem = window.__KGR_LIVE__.items.find(x => x.scope === 'local' && x.region === '경기');
                const lh2 = window.KGR.liveHint(localItem, {location:'경기'}, [], now);
                const privateItem = window.__KGR_LIVE__.items.find(x => x.scope === 'private');
                const lh3 = window.KGR.liveHint(privateItem, {location:'all'}, [], now);
                return {a, b, lh, lh2, lh3};
            }"""
        )
        self.assertEqual(len(out["a"]), 2)
        self.assertIn("예비창업", out["a"][0])
        self.assertIn("서울 소재", out["a"][0])
        self.assertIn("신청 대상", out["a"][0])
        self.assertIn("대상 아님", out["b"][0])
        self.assertEqual(len(out["lh"]), 2)
        self.assertIn("창조경제혁신센터", out["lh"][0])
        self.assertIn("내 소재지(대전)", out["lh"][1])
        self.assertIn("관심 키워드", out["lh"][1])
        self.assertEqual(len(out["lh2"]), 2)
        self.assertIn("경기", out["lh2"][0])
        self.assertIn("내 소재지(경기)", out["lh2"][1])
        self.assertIn("대학·민간", out["lh3"][0])

    def test_visible_live_pure_filters(self):
        out = self.page.evaluate(
            """() => {
                const now = new Date('2026-12-18T10:00:00+09:00');
                const all = window.__KGR_LIVE__.items;
                const ccei = window.KGR.visibleLive(all, {location:'all'}, [], {agency:'ccei'}, now);
                const region = window.KGR.visibleLive(all, {location:'부산'}, ['창업'], {agency:'local', onlyMyRegion:true}, now);
                const dl = window.KGR.liveDeadline({ends_on:'2026-12-21'}, now);
                const privateRows = window.KGR.visibleLive(all, {location:'all'}, [], {agency:'private'}, now);
                return {
                  cceiCount: ccei.length,
                  cceiScopes: Array.from(new Set(ccei.map(r => r.item.scope))),
                  regionCount: region.length,
                  regionScopes: Array.from(new Set(region.map(r => r.item.scope))),
                  regionRegions: Array.from(new Set(region.map(r => r.item.region))),
                  openDdays: region.filter(r => r.dl.kind === 'open').map(r => r.dl.dday),
                  upDdays: region.filter(r => r.dl.kind === 'upcoming').map(r => r.dl.startDday),
                  privateCount: privateRows.length,
                  dl
                };
            }"""
        )
        ccei_total = sum(1 for it in LIVE["items"] if it["scope"] == "ccei")
        self.assertEqual(out["cceiCount"], ccei_total)
        self.assertEqual(out["cceiScopes"], ["ccei"])
        self.assertGreater(out["regionCount"], 0)
        self.assertEqual(out["regionScopes"], ["local"])
        self.assertTrue(set(out["regionRegions"]).issubset({"부산", "전국"}), out["regionRegions"])
        self.assertEqual(out["openDdays"], sorted(out["openDdays"]))
        self.assertEqual(out["upDdays"], sorted(out["upDdays"]))
        self.assertEqual(out["privateCount"], sum(1 for it in LIVE["items"] if it["scope"] == "private"))
        self.assertEqual(out["dl"]["label"], "D-3")
        self.assertTrue(out["dl"]["urgent"])

    def test_busan_and_gyeongnam_are_separate_regions(self):
        """부산/경남이 한 권역으로 묶이지 않고 개별로 필터된다."""
        out = self.page.evaluate(
            """() => {
                const now = new Date('2026-12-18T10:00:00+09:00');
                const all = window.__KGR_LIVE__.items;
                const b = window.KGR.visibleLive(all, {location:'부산'}, [], {onlyMyRegion:true}, now);
                const g = window.KGR.visibleLive(all, {location:'경남'}, [], {onlyMyRegion:true}, now);
                const u = window.KGR.visibleLive(all, {location:'울산'}, [], {onlyMyRegion:true}, now);
                return {
                  bRegion: Array.from(new Set(b.map(r => r.item.region))),
                  gRegion: Array.from(new Set(g.map(r => r.item.region))),
                  uRegion: Array.from(new Set(u.map(r => r.item.region))),
                  bTitles: b.map(r => r.item.title),
                  gTitles: g.map(r => r.item.title)
                };
            }"""
        )
        self.assertTrue(set(out["bRegion"]).issubset({"부산", "전국"}), out["bRegion"])
        self.assertTrue(set(out["gRegion"]).issubset({"경남", "전국"}), out["gRegion"])
        self.assertTrue(set(out["uRegion"]).issubset({"울산", "전국"}), out["uRegion"])
        self.assertIn("부산", out["bRegion"])
        self.assertIn("경남", out["gRegion"])
        self.assertIn("울산", out["uRegion"])
        # 부산 필터 결과에 경남 전용 공고가 섞이지 않는다
        gyeongnam_only = {it["title"] for it in LIVE["items"] if it["region"] == "경남"} - {
            it["title"] for it in LIVE["items"] if it["region"] in {"부산", "전국"}
        }
        self.assertTrue(gyeongnam_only)
        self.assertFalse(gyeongnam_only & set(out["bTitles"]))
        busan_only = {it["title"] for it in LIVE["items"] if it["region"] == "부산"} - {
            it["title"] for it in LIVE["items"] if it["region"] in {"경남", "전국"}
        }
        self.assertTrue(busan_only)
        self.assertFalse(busan_only & set(out["gTitles"]))

    def test_location_select_has_17_sido(self):
        self.assertEqual(
            self.page.eval_on_selector_all("#locationSelect option", "els => els.map(e => e.value)"),
            ["all", "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
             "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주"],
        )
        self.assertEqual(self.page.eval_on_selector("#locationSelect option", "el => el.textContent"), "전국/미정")
        # 수도권/비수도권 자동 동기화
        for loc, expected in (("인천", "capital"), ("제주", "noncapital"), ("경기", "capital"), ("부산", "noncapital")):
            self.page.select_option("#locationSelect", loc)
            self.page.wait_for_timeout(40)
            self.assertEqual(self.page.evaluate("() => window.__KGR_APP__.state.profile.region"), expected, loc)

    def test_upcoming_is_separated_from_open_and_sorted_after(self):
        out = self.page.evaluate(
            """() => {
                const now = new Date('2026-12-18T10:00:00+09:00');
                const up = window.KGR.liveDeadline({starts_on:'2026-12-21', ends_on:'2026-12-28'}, now);
                const today = window.KGR.liveDeadline({starts_on:'2026-12-18', ends_on:'2026-12-18'}, now);
                const open = window.KGR.liveDeadline({starts_on:'2026-12-10', ends_on:'2026-12-21'}, now);
                const rows = window.KGR.visibleLive(window.__KGR_LIVE__.items, {location:'all'}, [], {agency:'all'}, now);
                return {
                  up, today, open,
                  kinds: rows.map(r => r.dl.kind),
                  upCount: rows.filter(r => r.dl.kind === 'upcoming').length
                };
            }"""
        )
        self.assertEqual(out["up"]["kind"], "upcoming")
        self.assertEqual(out["up"]["label"], "접수 예정")
        self.assertEqual(out["today"]["kind"], "open")
        self.assertEqual(out["today"]["label"], "오늘 마감")
        self.assertEqual(out["open"]["kind"], "open")
        self.assertEqual(out["open"]["label"], "D-3")
        kinds = out["kinds"]
        self.assertGreater(out["upCount"], 0)
        first_up = kinds.index("upcoming")
        last_open = max(i for i, k in enumerate(kinds) if k == "open")
        self.assertLess(last_open, first_up, "접수중 공고가 접수 예정보다 먼저 배치되어야 함")
        self.assertNotIn("upcoming", kinds[:last_open + 1])

    def test_upcoming_badge_and_summary_render(self):
        self.open_live_view()
        # 접수 예정 배지가 카드에 표시된다
        up_cards = self.page.locator("#liveList .live-card[data-status='upcoming']")
        self.assertGreater(up_cards.count(), 0)
        first_up = up_cards.first
        self.assertEqual(first_up.locator(".badge--upcoming").inner_text().strip(), "접수 예정")
        self.assertEqual(first_up.locator(".badge--seal").count(), 0)
        # 모든 실시간 카드에 지원대상/분야 요약이 붙는다
        total = len(LIVE["items"])
        self.assertEqual(self.page.locator("#liveList .live-card .live-brief").count(), total)
        self.assertEqual(self.page.locator("#liveList .live-brief__list dt").count() >= total, True)
        enriched = sum(1 for it in LIVE["items"] if it.get("support") or (it.get("target") and it["target"] != "제한 없음(전체)"))
        self.assertGreater(enriched, 0)
        live_text = self.page.inner_text("#liveView")
        self.assertIn("지원대상·지원내용 요약", live_text)
        self.assertIn("핵심 18종은 공고문 원문 검증 기준", live_text)

    def test_core_and_live_basis_dates_are_distinguishable(self):
        self.assertEqual(self.page.inner_text("#basisDate").strip(), GRANTS["meta"]["checkedAt"])
        core_line = self.page.inner_text("#coreView .result-line")
        self.assertIn("핵심 공고 기준일", core_line)
        self.assertIn(GRANTS["meta"]["checkedAt"], core_line)
        self.assertIn("핵심 기준일", self.page.inner_text("#radarTimestamp"))
        self.open_live_view()
        live_line = self.page.inner_text("#liveView .result-line")
        self.assertIn("실시간 공고 수집 기준일", live_line)
        stamp = self.page.inner_text("#liveUpdatedAt")
        self.assertIn("KST", stamp)
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2} KST$")
        self.assertNotEqual(stamp, GRANTS["meta"]["checkedAt"])

    # --- 2차 리뷰 결함 1·3·4 회귀 테스트 -----------------------------------
    def test_location_change_preserves_my_region_toggle(self):
        """결함 4-1: 시·도 변경 시 '내 지역만 보기' 체크가 유지되고 전국/미정에서만 비활성화."""
        self.open_live_view()
        self.assertTrue(self.page.is_disabled("#myRegionToggle"))
        self.page.select_option("#locationSelect", "경기")
        self.page.wait_for_timeout(80)
        self.assertFalse(self.page.is_disabled("#myRegionToggle"))
        self.page.check("#myRegionToggle")
        self.page.wait_for_timeout(80)
        self.assertTrue(self.page.is_checked("#myRegionToggle"))
        # 경기 → 부산: 체크 유지 + 필터도 부산/전국으로 바뀐다
        self.page.select_option("#locationSelect", "부산")
        self.page.wait_for_timeout(80)
        self.assertTrue(self.page.is_checked("#myRegionToggle"))
        self.assertFalse(self.page.is_disabled("#myRegionToggle"))
        self.assertTrue(self.page.evaluate("() => window.__KGR_APP__.state.ui.live.onlyMyRegion"))
        regions = self.page.eval_on_selector_all(
            "#liveList .live-card", "els => Array.from(new Set(els.map(e => e.dataset.region)))")
        self.assertTrue(regions)
        self.assertTrue(set(regions).issubset({"부산", "전국"}), regions)
        # 전국/미정: 비활성화되지만 체크 상태는 저장 유지 → 시·도 재선택 시 복원
        self.page.select_option("#locationSelect", "all")
        self.page.wait_for_timeout(80)
        self.assertTrue(self.page.is_disabled("#myRegionToggle"))
        self.assertTrue(self.page.evaluate("() => window.__KGR_APP__.state.ui.live.onlyMyRegion"))
        self.page.select_option("#locationSelect", "대구")
        self.page.wait_for_timeout(80)
        self.assertFalse(self.page.is_disabled("#myRegionToggle"))
        self.assertTrue(self.page.is_checked("#myRegionToggle"))

    def test_top_and_radar_open_counts_match(self):
        """결함 4-2: 상단 '접수중'과 레이더 '접수중 N건'이 같은 기준(open+rolling)으로 일치."""
        stat = int(self.page.inner_text("#statOpen").strip())
        radar_text = self.page.inner_text("#radarCount")
        m = re.search(r"접수중\s*(\d+)건", radar_text)
        self.assertIsNotNone(m, radar_text)
        self.assertEqual(stat, int(m.group(1)), radar_text)
        expected = self.page.evaluate(
            """() => {
                const app = window.__KGR_APP__, K = window.KGR;
                return app.state.data.grants.filter(g => {
                    const k = K.deadlineInfo(g, app.state.now).kind;
                    return k === 'open' || k === 'rolling';
                }).length;
            }"""
        )
        self.assertEqual(stat, expected)
        self.assertEqual(int(self.page.inner_text("#tabOpenN").strip()), expected)
        self.assertGreaterEqual(stat, 3)

    def test_status_filter_chips_filter_open_and_upcoming(self):
        """결함 3: 실시간 레이더 상태 필터(전체/접수중/접수 예정) 동작."""
        self.open_live_view()
        labels = self.page.eval_on_selector_all(
            "#statusChips .chip", "els => els.map(e => e.textContent.trim())")
        self.assertEqual(labels, ["전체", "접수중", "접수 예정", "일정 미정"])
        expected = self.page.evaluate(
            """() => {
                const app = window.__KGR_APP__;
                const now = app.state.now;  // 앱이 화면에 쓰는 오늘(한국시간) 기준으로 집계
                const items = window.__KGR_LIVE__.items;
                const count = status => window.KGR.visibleLive(items, {location:'all'}, [], {status}, now).length;
                const base = window.KGR.visibleLive(items, {location:'all'}, [], {status:'all'}, now);
                const closed = base.filter(r => r.dl.kind === 'closed').length;
                return {open: count('open'), upcoming: count('upcoming'), unknown: count('unknown'), closed, all: items.length};
            }"""
        )
        self.assertGreater(expected["upcoming"], 0)
        self.assertGreater(expected["unknown"], 0)
        # 요약 수치에 접수중·접수 예정·일정 미정이 모두 보이고 합이 전체와 맞는다(수집일 이후 지난 공고는 마감으로 따로 센다)
        self.assertEqual(
            expected["open"] + expected["upcoming"] + expected["unknown"] + expected["closed"],
            expected["all"],
        )
        summary = self.page.inner_text("#liveStatusSummary")
        self.assertIn("접수중 " + str(expected["open"]), summary)
        self.assertIn("접수 예정 " + str(expected["upcoming"]), summary)
        self.assertIn("일정 미정 " + str(expected["unknown"]), summary)
        # 접수 예정
        self.page.click('#statusChips [data-status="upcoming"]')
        self.page.wait_for_timeout(80)
        self.assertEqual(self.page.locator("#liveList .live-card").count(), expected["upcoming"])
        statuses = self.page.eval_on_selector_all(
            "#liveList .live-card", "els => Array.from(new Set(els.map(e => e.dataset.status)))")
        self.assertEqual(statuses, ["upcoming"])
        self.assertEqual(
            self.page.eval_on_selector('#statusChips [data-status="upcoming"]', "el => el.getAttribute('aria-pressed')"),
            "true",
        )
        # 접수중
        self.page.click('#statusChips [data-status="open"]')
        self.page.wait_for_timeout(80)
        self.assertEqual(self.page.locator("#liveList .live-card").count(), expected["open"])
        statuses = self.page.eval_on_selector_all(
            "#liveList .live-card", "els => Array.from(new Set(els.map(e => e.dataset.status)))")
        self.assertEqual(statuses, ["open"])
        # 일정 미정
        self.page.click('#statusChips [data-status="unknown"]')
        self.page.wait_for_timeout(80)
        self.assertEqual(self.page.locator("#liveList .live-card").count(), expected["unknown"])
        statuses = self.page.eval_on_selector_all(
            "#liveList .live-card", "els => Array.from(new Set(els.map(e => e.dataset.status)))")
        self.assertEqual(statuses, ["unknown"])
        # 전체 복귀
        self.page.click('#statusChips [data-status="all"]')
        self.page.wait_for_timeout(80)
        self.assertEqual(self.page.locator("#liveList .live-card").count(), expected["all"])

    def test_live_deep_panel_renders_all_cards_with_disclaimer(self):
        """결함 1: 모든 실시간 카드에 심층 판독 패널(자격·서류·가점)과 정직한 고지."""
        total = len(LIVE["items"])
        self.open_live_view()
        self.assertEqual(self.page.locator("#liveList .live-card .live-deep").count(), total)
        first = self.page.locator('#liveList .live-card[data-id]:not([data-id=""])').first
        first.locator("details.live-deep > summary").click()
        self.page.wait_for_timeout(80)
        deep_text = first.locator(".live-deep").inner_text()
        for token in ("자격 판독", "소재지", "제외요건", "업력 확인", "예상 구비서류 체크리스트", "우대·중복수혜 확인사항", "가점 항목·점수는 공고 원문 가점표에서 확인"):
            self.assertIn(token, deep_text)
        # 실시간 카드가 실제 가점이 있는 것처럼 읽히지 않는다
        self.assertIn("심층 판독 · 자격·우대·구비서류 보기", deep_text)
        self.assertNotIn("가점·중복수혜 주의사항", deep_text)
        self.assertGreater(first.locator("[data-live-doc]").count(), 0)
        # 구비서류 체크가 localStorage에 저장된다
        cb = first.locator("[data-live-doc]").first
        doc_id = cb.get_attribute("data-live-doc")
        card_id = first.get_attribute("data-id")
        cb.check()
        self.page.wait_for_timeout(80)
        saved = self.page.evaluate(
            "(id) => JSON.parse(localStorage.getItem('kgr.livedocs.v1.' + id) || '{}')", card_id)
        self.assertTrue(saved.get(doc_id))
        live_text = self.page.inner_text("#liveView")
        self.assertIn(
            "핵심 18종은 공고문 원문 검증 기준이며, 실시간 공고의 자격·서류·우대 안내는 수집된 본문·유형 기반 참고 판독이므로 최종 신청 전 원문 확인이 필요합니다",
            live_text,
        )
        self.assertIn("실시간 공고는 가점 항목·점수 데이터를 제공하지 않습니다", live_text)
        self.assertNotIn("가점 참고 판독", live_text)
        self.assertNotIn("심층 판독에서 프로필 대비 자격·예상 구비서류·가점", live_text)

    def test_live_deep_read_logic(self):
        """심층 판독 순수 로직: 소재지·제외요건·업력 판독, 서류 연동, 가점·중복 경고."""
        out = self.page.evaluate(
            """() => {
                const K = window.KGR, data = window.__KGR_DATA__, live = window.__KGR_LIVE__.items;
                const now = new Date('2026-12-18T10:00:00+09:00');
                const busan = live.find(x => x.region === '부산');
                const nat = live.find(x => x.region === '전국');
                const a = K.liveDeepRead(busan, {location:'서울', age:'pre', certs:['venture'], running:true, history:2}, data, now);
                const b = K.liveDeepRead(busan, {location:'부산', age:'pre', certs:[], running:false, history:0}, data, now);
                const c = K.liveDeepRead(nat, {location:'all'}, data, now);
                const docIds = new Set(data.documents.map(d => d.id));
                return {
                  a, b, c,
                  docsValid: a.documents.length > 0 && a.documents.every(d => docIds.has(d.id)),
                  cats: Array.from(new Set(live.map(x => K.liveCategory(x).key)))
                };
            }"""
        )
        a_text = " ".join(x["text"] for x in out["a"]["eligibility"])
        self.assertIn("소재지 불일치", a_text)
        self.assertIn("제외요건", a_text)
        self.assertIn("업력", a_text)
        b_text = " ".join(x["text"] for x in out["b"]["eligibility"])
        self.assertIn("소재지 일치", b_text)
        pts = " ".join(x["text"] for x in out["a"]["points"])
        self.assertIn("동시수행 제한", pts)
        self.assertIn("보유 인증", pts)
        self.assertTrue(out["docsValid"])
        self.assertEqual(out["a"]["documents"][0]["id"] in {d["id"] for d in GRANTS["documents"]}, True)
        self.assertTrue(len(out["cats"]) >= 4, out["cats"])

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



@unittest.skipUnless(HAS_BROWSER, "Playwright/Chromium이 없어 브라우저 테스트를 건너뜁니다")
class WriteBridgeTests(unittest.TestCase):
    """공고 상세 '작성' 토글 — 요약 클립보드 자동 복사 + 외부 작성 도우미 중립 허브 브리지."""

    WRITE_EXPECT = [
        ("복사하고 위비즈 열기 ↗", "https://webiz.im/", "rgb(26, 111, 225)", "외부 작성 도우미 · 위비즈 (webiz.im)"),
        ("복사하고 독스헌트 열기 ↗", "https://docshunt.ai/", "rgb(30, 109, 246)", "외부 작성 도우미 · 독스헌트 (DocsHunt) · docshunt.ai"),
        ("복사하고 genDOC 열기 ↗", "https://gendoc.ai/", "rgb(37, 99, 235)", "외부 작성 도우미 · genDOC (gendoc.ai)"),
    ]

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(BROWSER_DIR))
        ensure_chromium_libs()
        from playwright.sync_api import sync_playwright
        cls.server = Server().__enter__()
        cls._pw = sync_playwright().start()
        cls.browser = cls._pw.chromium.launch()
        cls.context = cls.browser.new_context(viewport={"width": 1280, "height": 900})
        cls.context.grant_permissions(["clipboard-read", "clipboard-write"])
        # 파트너 새 탭은 외부 네트워크 대신 스텁으로 응답해 팝업 URL만 확인한다
        for pattern in ("https://webiz.im/**", "https://docshunt.ai/**", "https://gendoc.ai/**"):
            cls.context.route(pattern, lambda route: route.fulfill(status=200, content_type="text/html", body="<html><body>partner stub</body></html>"))
        cls.page = cls.context.new_page()
        cls.errors = []
        cls.page.on("pageerror", lambda e: cls.errors.append(str(e)))
        cls.page.on("console", cls._on_console)
        cls.page.goto(cls.server.url + "index.html", wait_until="domcontentloaded")
        cls.page.wait_for_selector("#radarBlips .blip", timeout=8000)
        cls.page.wait_for_selector("#g-modoo-startup [data-write-toggle]", timeout=8000)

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

    def reset_page(self):
        self.page.reload(wait_until="domcontentloaded")
        self.page.wait_for_selector("#radarBlips .blip", timeout=8000)
        self.page.wait_for_selector("#g-modoo-startup [data-write-toggle]", timeout=8000)

    def open_write_panel(self, card_selector="#g-modoo-startup"):
        self.page.click(f"{card_selector} [data-write-toggle]")
        panel = self.page.locator(f"{card_selector} .write-panel")
        panel.wait_for(state="visible", timeout=3000)
        return panel

    def test_write_summary_text_builder(self):
        out = self.page.evaluate(
            """() => {
                const data = window.__KGR_DATA__;
                const now = new Date('2026-12-24T17:00:00+09:00');
                const get = id => data.grants.find(g => g.id === id);
                const ids = ['modoo-startup', 'pre-startup-package', 'youth-academy'];
                const res = {};
                for (const id of ids) res[id] = window.KGR.writeSummary(get(id), data, now);
                const all = {};
                for (const g of data.grants) all[g.id] = window.KGR.writeSummary(g, data, now);
                const liveItem = window.__KGR_LIVE__.items.find(it => it.support) || window.__KGR_LIVE__.items[0];
                return {
                  res, all,
                  live: window.KGR.liveWriteSummary(liveItem, data, now),
                  preview: window.KGR.writePreview(res['modoo-startup'], 5),
                  partners: window.KGR.WRITE_BRIDGE_PARTNERS,
                  labels: window.KGR.WRITE_BRIDGE_PARTNERS.map(p => window.KGR.writePartnerLabel(p)),
                  urls: window.KGR.WRITE_BRIDGE_PARTNERS.map(p => window.KGR.writePartnerUrl(p.id, 'modoo-startup')),
                  webizUrl: window.KGR.writeBridgeUrl('modoo-startup'),
                  templateUrl: window.KGR.writePartnerUrl({id:'t', name:'T', host:'t.example', url:'https://t.example/', utmCampaign:'write_bridge', deepLinkTemplate:'https://t.example/write?grant={grant}'}, 'modoo-startup')
                };
            }"""
        )
        modoo = out["res"]["modoo-startup"]
        self.assertTrue(modoo.startswith("[모두의 창업 프로젝트]"))
        for label in [
            "주관·운영:", "상태:", "지원 규모·예산:", "핵심 자격:", "주의사항:", "구비서류:",
            "공식 출처:", "원문 링크:",
            "K-Grant Radar: https://jjoljjol.github.io/k-grant-radar/#g-modoo-startup",
        ]:
            self.assertIn(label, modoo)
        self.assertIn("2월 또는 3월", modoo)
        self.assertIn("4,411억원", modoo)

        pre = out["res"]["pre-startup-package"]
        self.assertTrue(pre.startswith("[예비창업패키지]"))
        self.assertIn("2027년 통합공고", pre)
        self.assertIn("미포함", pre)

        youth = out["res"]["youth-academy"]
        self.assertTrue(youth.startswith("[청년창업사관학교"))
        self.assertIn("300억", youth)
        self.assertIn("다년제", youth)

        for gid, text in out["all"].items():
            n = len(text.splitlines())
            self.assertGreaterEqual(n, 10, f"{gid}: {n}줄")
            self.assertLessEqual(n, 15, f"{gid}: {n}줄")
            self.assertIn("K-Grant Radar: https://jjoljjol.github.io/k-grant-radar/#g-", text, gid)
            self.assertIn("원문 링크: https://", text, gid)
            self.assertNotIn("박종봉", text, gid)
            self.assertNotIn("jbpark", text, gid)

        live = out["live"]
        self.assertTrue(live.startswith("["))
        self.assertIn("원문 링크: https://", live)
        self.assertIn("K-Grant Radar: https://jjoljjol.github.io/k-grant-radar/", live)
        self.assertLessEqual(len(live.splitlines()), 15)

        preview = out["preview"].splitlines()
        self.assertEqual(len(preview), 6)
        self.assertEqual(preview[-1], "…")
        self.assertTrue(preview[0].startswith("[모두의 창업 프로젝트]"))

        partners = out["partners"]
        self.assertEqual([p["id"] for p in partners], ["webiz", "docshunt", "gendoc"])
        self.assertEqual([p["name"] for p in partners], ["위비즈", "독스헌트 (DocsHunt)", "genDOC"])
        self.assertEqual([p["url"] for p in partners], ["https://webiz.im/", "https://docshunt.ai/", "https://gendoc.ai/"])
        self.assertEqual([p["badge"] for p in partners], ["협업 중", "외부 서비스", "외부 서비스"])
        self.assertEqual(out["labels"], [row[3] for row in self.WRITE_EXPECT])
        for p in partners:
            self.assertRegex(p["brandColor"], r"^#[0-9a-fA-F]{6}$", p["id"])
            self.assertRegex(p["brandStrong"], r"^#[0-9a-fA-F]{6}$", p["id"])
            self.assertRegex(p["brandSoft"], r"^#[0-9a-fA-F]{6}$", p["id"])
            self.assertIsNone(p["deepLinkTemplate"], p["id"])
        for idx, (_, base, _, _) in enumerate(self.WRITE_EXPECT):
            self.assertEqual(
                out["urls"][idx],
                base + "?utm_source=k-grant-radar&utm_medium=hub&utm_campaign=write_bridge&grant=modoo-startup",
            )
        self.assertEqual(out["webizUrl"], out["urls"][0])
        self.assertEqual(
            out["templateUrl"],
            "https://t.example/write?grant=modoo-startup&utm_source=k-grant-radar&utm_medium=hub&utm_campaign=write_bridge&grant=modoo-startup",
        )

    def test_modoo_startup_is_first_in_default_list_and_radar(self):
        self.reset_page()
        out = self.page.evaluate(
            """() => {
                const ids = Array.from(document.querySelectorAll('#grants .grant')).map(e => e.dataset.id);
                const topBlip = document.querySelector('#radarBlips .blip').dataset.id;
                const rows = window.KGR.visibleGrants(
                    window.__KGR_DATA__.grants, window.__KGR_APP__.state.profile, [], {},
                    {q:'', filter:'all', sort:'fit'}, new Date('2026-12-24T17:00:00+09:00')
                ).map(r => r.grant.id);
                const pts = window.KGR.radarPoints([
                    {id:'other', combined:100}, {id:'modoo-startup', combined:10, pin:1}
                ], 200, 200, 176);
                return {
                    ids, topBlip, rows,
                    modooY: pts.find(p => p.id === 'modoo-startup').y,
                    otherY: pts.find(p => p.id === 'other').y
                };
            }"""
        )
        self.assertEqual(out["ids"][0], "modoo-startup")
        self.assertEqual(out["rows"][0], "modoo-startup")
        self.assertLess(out["rows"].index("modoo-startup"), out["rows"].index("pre-startup-package"))
        self.assertEqual(out["topBlip"], "modoo-startup")
        self.assertLess(out["modooY"], out["otherY"])

    def test_write_toggle_panel_partner_buttons_and_copy(self):
        self.reset_page()
        sel = "#g-modoo-startup"
        toggle = self.page.locator(f"{sel} [data-write-toggle]")
        self.assertTrue(toggle.is_visible())
        self.assertEqual(toggle.inner_text().strip(), "작성")
        self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
        panel = self.page.locator(f"{sel} .write-panel")
        self.assertTrue(panel.is_hidden())

        toggle.click()
        panel.wait_for(state="visible", timeout=3000)
        self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
        text = panel.inner_text()
        self.assertIn("지원서는 직접 고민해서 작성하세요 · K-Grant Radar는 공고 요약만 복사해 외부 작성 도우미로 연결하는 중립 허브입니다.", text)
        for _, _, _, label in self.WRITE_EXPECT:
            self.assertIn(label, text)
        self.assertEqual(panel.locator(".write-partner__badge").all_inner_texts(), ["협업 중", "외부 서비스", "외부 서비스"])

        # 중립 복사 버튼이 항상 맨 앞
        buttons = panel.locator(".write-panel__actions .btn")
        self.assertEqual(buttons.nth(0).inner_text().strip(), "공고 정보만 복사")
        self.assertEqual(buttons.nth(0).evaluate("el => el.tagName"), "BUTTON")

        anchors = panel.locator("a.write-panel__open")
        self.assertEqual(anchors.count(), 3)
        for i, (label, base, rgb, _) in enumerate(self.WRITE_EXPECT):
            a = anchors.nth(i)
            self.assertEqual(a.inner_text().strip(), label)
            self.assertEqual(
                a.get_attribute("href"),
                base + "?utm_source=k-grant-radar&utm_medium=hub&utm_campaign=write_bridge&grant=modoo-startup",
            )
            self.assertEqual(a.get_attribute("target"), "_blank")
            rel = a.get_attribute("rel") or ""
            self.assertIn("noopener", rel)
            self.assertIn("noreferrer", rel)
            self.assertEqual(a.evaluate("el => getComputedStyle(el).backgroundColor"), rgb)
            self.assertEqual(a.evaluate("el => getComputedStyle(el).color"), "rgb(255, 255, 255)")
            chip = panel.locator(".write-partner").nth(i)
            self.assertEqual(chip.evaluate("el => getComputedStyle(el).borderLeftColor"), rgb)

        preview = panel.locator("[data-write-preview]").inner_text()
        self.assertTrue(preview.startswith("[모두의 창업 프로젝트]"))
        self.assertIn("…", preview)
        self.assertLessEqual(len(preview.splitlines()), 6)

        panel.locator("[data-write-more]").click()
        full = panel.locator("[data-write-full]")
        self.assertTrue(full.is_visible())
        self.assertIn("K-Grant Radar: https://jjoljjol.github.io/k-grant-radar/#g-modoo-startup", full.inner_text())

        # 복사 전용 버튼: 클립보드 복사 + 토스트
        self.page.evaluate("() => navigator.clipboard.writeText('reset')")
        panel.locator("[data-write-copy]").click()
        self.page.wait_for_function(
            "() => document.querySelector('#g-modoo-startup [data-write-status]').textContent.includes('복사됨')",
            timeout=3000,
        )
        self.assertEqual(self.page.inner_text("#toast"), "공고 정보 복사됨! 붙여넣기 하세요")
        self.assertEqual(panel.locator("[data-write-status]").inner_text(), "공고 정보 복사됨! 붙여넣기 하세요")
        clip = self.page.evaluate("() => navigator.clipboard.readText()")
        self.assertTrue(clip.startswith("[모두의 창업 프로젝트]"))
        self.assertIn("구비서류:", clip)
        self.assertIn("K-Grant Radar: https://jjoljjol.github.io/k-grant-radar/#g-modoo-startup", clip)

        toggle.click()
        self.assertTrue(panel.is_hidden())
        self.assertEqual(toggle.get_attribute("aria-expanded"), "false")

    def test_write_open_copies_then_opens_partner_with_utm(self):
        self.reset_page()
        panel = self.open_write_panel()
        anchors = panel.locator("a.write-panel__open")
        for i, (_, base, _, _) in enumerate(self.WRITE_EXPECT):
            self.page.evaluate("() => navigator.clipboard.writeText('reset')")
            with self.context.expect_page() as popup_info:
                anchors.nth(i).click()
            popup = popup_info.value
            popup.wait_for_load_state("domcontentloaded")
            self.assertEqual(
                popup.url,
                base + "?utm_source=k-grant-radar&utm_medium=hub&utm_campaign=write_bridge&grant=modoo-startup",
            )
            popup.close()
            self.page.wait_for_function(
                "() => document.querySelector('#g-modoo-startup [data-write-status]').textContent.includes('복사됨')",
                timeout=3000,
            )
            self.assertEqual(panel.locator("[data-write-status]").inner_text(), "공고 정보 복사됨! 붙여넣기 하세요")
            clip = self.page.evaluate("() => navigator.clipboard.readText()")
            self.assertTrue(clip.startswith("[모두의 창업 프로젝트]"), f"파트너 {i}: 클립보드")
            self.assertIn("원문 링크: https://", clip)
        self.assertEqual(self.errors, [], msg=" | ".join(self.errors))

    def test_clipboard_fallback_textarea_and_failure_message(self):
        page = self.context.new_page()
        page.goto(self.server.url + "index.html", wait_until="domcontentloaded")
        page.wait_for_selector("#g-modoo-startup [data-write-toggle]", timeout=8000)
        page.evaluate(
            """() => {
                window.__fallbackCalls = [];
                const orig = document.execCommand.bind(document);
                document.execCommand = (cmd) => { window.__fallbackCalls.push(cmd); return orig(cmd); };
                Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
            }"""
        )
        page.click("#g-modoo-startup [data-write-toggle]")
        page.click("#g-modoo-startup [data-write-copy]")
        page.wait_for_function(
            "() => document.querySelector('#g-modoo-startup [data-write-status]').textContent.includes('복사됨')",
            timeout=3000,
        )
        self.assertEqual(page.inner_text("#g-modoo-startup [data-write-status]"), "공고 정보 복사됨! 붙여넣기 하세요")
        self.assertIn("copy", page.evaluate("() => window.__fallbackCalls"))

        # 폴백도 실패하면 실패 안내 + 전체 요약 펼침
        page.evaluate("() => { document.execCommand = () => false; }")
        page.click("#g-modoo-startup [data-write-copy]")
        page.wait_for_function(
            "() => document.querySelector('#g-modoo-startup [data-write-status]').textContent.includes('복사에 실패')",
            timeout=3000,
        )
        self.assertIn("복사에 실패했습니다", page.inner_text("#g-modoo-startup [data-write-status]"))
        self.assertTrue(page.locator("#g-modoo-startup [data-write-full]").is_visible())
        page.close()

    def test_live_card_write_toggle_and_copy(self):
        self.reset_page()
        self.page.click("#viewTabLive")
        self.page.wait_for_selector("#liveList .live-card", timeout=5000)
        card = self.page.locator("#liveList .live-card").first
        card_id = card.get_attribute("data-id")
        toggle = card.locator("[data-write-toggle]")
        self.assertEqual(toggle.inner_text().strip(), "작성")
        toggle.click()
        panel = card.locator(".write-panel")
        panel.wait_for(state="visible", timeout=3000)
        self.assertIn("중립 허브", panel.inner_text())
        hrefs = panel.locator("a.write-panel__open").evaluate_all("els => els.map(e => e.getAttribute('href'))")
        self.assertEqual(len(hrefs), 3)
        for idx, (_, base, _, _) in enumerate(self.WRITE_EXPECT):
            self.assertEqual(
                hrefs[idx],
                base + "?utm_source=k-grant-radar&utm_medium=hub&utm_campaign=write_bridge&grant=" + card_id,
            )
        self.page.evaluate("() => navigator.clipboard.writeText('reset')")
        panel.locator("[data-write-copy]").click()
        self.page.wait_for_function(
            """(id) => {
                const el = document.querySelector('#liveList .live-card[data-id="' + id + '"] [data-write-status]');
                return !!el && el.textContent.includes('복사됨');
            }""",
            arg=card_id,
            timeout=3000,
        )
        clip = self.page.evaluate("() => navigator.clipboard.readText()")
        self.assertTrue(clip.startswith("["))
        self.assertIn("원문 링크: https://", clip)
        self.assertIn("K-Grant Radar: https://jjoljjol.github.io/k-grant-radar/", clip)
        self.page.click("#viewTabCore")

    def test_no_horizontal_overflow_mobile_with_write_panel(self):
        mobile_ctx = self.browser.new_context(viewport={"width": 390, "height": 844})
        mobile = mobile_ctx.new_page()
        mobile.goto(self.server.url + "index.html", wait_until="domcontentloaded")
        mobile.wait_for_selector("#radarBlips .blip", timeout=8000)
        mobile.wait_for_selector("#g-modoo-startup [data-write-toggle]", timeout=8000)
        mobile.click("#g-modoo-startup [data-write-toggle]")
        mobile.wait_for_timeout(150)
        metrics = mobile.evaluate("() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")
        self.assertLessEqual(metrics["sw"], metrics["cw"] + 1, f"가로 넘침: {metrics}")
        box = mobile.locator("#g-modoo-startup .write-panel").bounding_box()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"] + box["width"], metrics["cw"] + 1)
        mobile_ctx.close()

    def test_write_buttons_equal_size_aligned_desktop_and_mobile(self):
        """작성 패널 버튼: 중립 복사 버튼은 별도 한 줄, 파트너 3개는 동일 폭·높이(44px) 그리드 정렬."""
        self.reset_page()
        panel = self.open_write_panel()
        geo = panel.evaluate(
            """(panel) => {
                const rect = el => { const r = el.getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; };
                const btns = [...panel.querySelectorAll('.write-panel__actions .btn')].map(b => ({
                    text: b.innerText.trim(), ...rect(b),
                    clipped: b.scrollWidth > b.clientWidth + 1
                }));
                const cards = [...panel.querySelectorAll('.write-partner')].map(c => {
                    const r = c.getBoundingClientRect();
                    const dot = c.querySelector('.write-partner__dot').getBoundingClientRect();
                    const badge = c.querySelector('.write-partner__badge').getBoundingClientRect();
                    return {
                        h: r.height,
                        dotCenter: Math.round(dot.top + dot.height / 2 - r.top),
                        badgeCenter: Math.round(badge.top + badge.height / 2 - r.top),
                        badgeRight: Math.round(r.right - badge.right)
                    };
                });
                return {btns, cards};
            }"""
        )
        btns = geo["btns"]
        self.assertEqual(len(btns), 4)
        copy_btn, partners = btns[0], btns[1:]
        self.assertEqual(copy_btn["text"], "공고 정보만 복사")
        # 중립 복사 버튼은 단독 한 줄(전체 폭), 파트너 3개는 그 아래 같은 줄·동일 크기
        self.assertGreater(copy_btn["w"], partners[0]["w"] * 2)
        self.assertTrue(all(b["y"] > copy_btn["y"] + 20 for b in partners))
        self.assertEqual(len({round(b["y"]) for b in partners}), 1)
        self.assertLessEqual(max(b["w"] for b in partners) - min(b["w"] for b in partners), 1)
        self.assertTrue(all(round(b["h"]) == 44 for b in btns), btns)
        self.assertTrue(all(not b["clipped"] for b in btns), btns)
        self.assertLessEqual(max(b["x"] for b in partners) + partners[-1]["w"], copy_btn["x"] + copy_btn["w"] + 1)
        # 파트너 카드 3개 동일 높이 + 좌측 점·우측 배지 세로 중앙 정렬
        cards = geo["cards"]
        self.assertEqual(len(cards), 3)
        self.assertLessEqual(max(c["h"] for c in cards) - min(c["h"] for c in cards), 1)
        for c in cards:
            self.assertLessEqual(abs(c["dotCenter"] - c["badgeCenter"]), 1)
            self.assertLessEqual(abs(c["dotCenter"] - c["h"] / 2), 1.5)

        # 모바일(<=640px): 4개 버튼이 같은 폭·높이(44px)로 세로 스택
        mobile_ctx = self.browser.new_context(viewport={"width": 390, "height": 844})
        mobile = mobile_ctx.new_page()
        mobile.goto(self.server.url + "index.html", wait_until="domcontentloaded")
        mobile.wait_for_selector("#radarBlips .blip", timeout=8000)
        mobile.wait_for_selector("#g-modoo-startup [data-write-toggle]", timeout=8000)
        mobile.click("#g-modoo-startup [data-write-toggle]")
        mobile.wait_for_timeout(150)
        m = mobile.evaluate(
            """() => {
                const panel = document.querySelector('#g-modoo-startup .write-panel');
                return [...panel.querySelectorAll('.write-panel__actions .btn')].map(b => {
                    const r = b.getBoundingClientRect();
                    return {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height),
                            clipped: b.scrollWidth > b.clientWidth + 1};
                });
            }"""
        )
        self.assertEqual(len(m), 4)
        self.assertTrue(all(x["h"] == 44 for x in m), m)
        self.assertLessEqual(max(x["w"] for x in m) - min(x["w"] for x in m), 1)
        self.assertEqual(len({x["x"] for x in m}), 1)
        self.assertEqual([x["y"] for x in m], sorted(x["y"] for x in m))
        self.assertEqual(len({x["y"] for x in m}), 4)
        self.assertTrue(all(not x["clipped"] for x in m), m)
        mobile_ctx.close()

    def test_no_console_errors(self):
        self.reset_page()
        self.open_write_panel()
        self.page.click("#g-modoo-startup [data-write-more]")
        self.assertEqual(self.errors, [], msg=" | ".join(self.errors))


if __name__ == "__main__":
    unittest.main(verbosity=2)
