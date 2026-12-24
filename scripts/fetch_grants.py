#!/usr/bin/env python3
"""K-Grant Radar — 공고 자동 수집기.

공공데이터포털·기업마당 OpenAPI(키가 있을 때)와 **API 키 없이도 동작하는 공개 목록**
(K-Startup 모집중 공고, 기업마당 공개 지원사업 공고, 창조경제혁신센터 사업공고)에서
**현재 모집 중인 공고 목록**을 받아 `data/live_announcements.json`으로 저장한다.

수집한 공고에는 두 가지 분류 태그를 자동으로 붙인다.
  · scope  : "central"(중앙부처·산하 공단/진흥원) / "local"(광역·기초 지자체, 테크노파크,
             지역 경제진흥원·산업진흥원·문화재단·도시공사) / "ccei"(창조경제혁신센터) /
             "private"(대학·산학협력단·창업보육센터·민간기업·액셀러레이터·협회·조합·기타)
  · region : 시·도 표준화 버킷 — 전국 / 서울 / 부산 / 대구 / 인천 / 광주 / 대전 / 울산 / 세종 /
             경기 / 강원 / 충북 / 충남 / 전북 / 전남 / 경북 / 경남 / 제주 (17개 시·도 개별)

중요한 경계
  · 이 스크립트는 공고의 '제목·기관·접수기간·상세 URL' 같은 목록 메타데이터와,
    공개 목록·상세 첫 화면에서 바로 읽히는 지원대상·제외대상·지원내용 요약만 수집한다.
  · 가점·구비서류 풀체크는 핵심 18종(`data/grants.json`, 수기 검증) 전용이며 자동으로 덮어쓰지 않는다.
  · `--match`를 주면 수집한 공고 중 수록 사업과 이름이 비슷한 항목을 찾아
    '접수 상태 갱신 후보'로 출력한다. 반영은 사람이 검토한 뒤 커밋한다.

사용 예
  export DATA_GO_KR_KEY='...'      # 공공데이터포털 일반 인증키(선택)
  export BIZINFO_KEY='...'         # 기업마당 인증키(선택)
  python3 scripts/fetch_grants.py --match
  python3 scripts/fetch_grants.py --source kstartup --pages 3 --out data/live_announcements.json
  python3 scripts/fetch_grants.py --source all --pages 6   # 공개 소스 포함 전체 수집

API 키가 없어도 공개 소스(K-Startup 웹 모집중 목록·기업마당 공개 목록·창경센터 JSON)는
항상 수집한다.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "data" / "live_announcements.json"
CURATED = ROOT / "data" / "grants.json"

KSTARTUP_URL = "https://apis.data.go.kr/B552735/kisedKstartupService01/getAnnouncementInformation01"
BIZINFO_URL = "https://www.bizinfo.go.kr/uss/rss/bizinfoApi.do"
KSTARTUP_WEB_URL = "https://www.k-startup.go.kr/web/contents/bizpbanc-ongoing.do"
BIZINFO_WEB_URL = "https://www.bizinfo.go.kr/sii/siia/selectSIIA200View.do"
CCEI_LIST_URL = "https://ccei.creativekorea.or.kr/service/business_list.json"
CCEI_VIEW_URL = "https://ccei.creativekorea.or.kr/service/business_view.do?seq="
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120 Safari/537.36 k-grant-radar/1.1 (+https://github.com/jjoljjol/k-grant-radar)"
)

DATE8 = re.compile(r"(\d{4})[.\-/]?(\d{2})[.\-/]?(\d{2})")
KST = timezone(timedelta(hours=9))

# ---------------------------------------------------------------------------
# 시·도 표준화 버킷(17개 시·도 + 전국) & 기관 분류
# ---------------------------------------------------------------------------
REGION_BUCKETS = [
    "전국",
    "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
    "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
]
SIDO_BUCKETS = REGION_BUCKETS[1:]
CAPITAL_REGIONS = {"서울", "경기", "인천"}
SCOPES = ["central", "local", "ccei", "private"]
SCOPE_LABEL = {
    "central": "중앙부처",
    "local": "지자체·TP",
    "ccei": "창조경제혁신센터",
    "private": "대학·민간",
}

# 공식 시·도명 → 시·도
SIDO_FULL: dict[str, str] = {
    "서울특별시": "서울", "서울시": "서울",
    "부산광역시": "부산", "부산시": "부산",
    "대구광역시": "대구", "대구시": "대구",
    "인천광역시": "인천", "인천시": "인천",
    "광주광역시": "광주",
    "대전광역시": "대전", "대전시": "대전",
    "울산광역시": "울산", "울산시": "울산",
    "세종특별자치시": "세종", "세종시": "세종",
    "경기도": "경기",
    "강원특별자치도": "강원", "강원도": "강원",
    "충청북도": "충북",
    "충청남도": "충남",
    "전북특별자치도": "전북", "전라북도": "전북",
    "전라남도": "전남",
    "경상북도": "경북",
    "경상남도": "경남",
    "제주특별자치도": "제주", "제주도": "제주",
}

# 짧은 시·도명(브래킷 접두 [경기] · 기관명 접두 등에 사용)
SIDO_SHORT: dict[str, str] = {
    "서울": "서울", "부산": "부산", "대구": "대구", "인천": "인천",
    "광주": "광주", "대전": "대전", "울산": "울산", "세종": "세종",
    "경기": "경기", "강원": "강원", "충북": "충북", "충남": "충남",
    "전북": "전북", "전남": "전남", "경북": "경북", "경남": "경남", "제주": "제주",
}
HINT_REGION: dict[str, str] = dict(SIDO_SHORT)
# 전남·광주 통합 명칭은 한쪽으로 단정하지 않고 제목·수행기관의 시·군·구로 판별한다.
AMBIGUOUS_HINTS = {"전남광주통합특별시", "전남광주"}

# 기초자치단체(시·군·구)·주요 거점 → 시·도
CITY_REGION: dict[str, str] = {}
# 일반 단어와 겹치기 쉬운 지명은 '시/군/구'가 붙을 때만 인정한다(예: 예산·양산·동해·음성).
SUFFIX_ONLY_CITIES: set[str] = set()


def _add_cities(region: str, names: str, suffix_only: str = "") -> None:
    for name in names.split():
        CITY_REGION[name] = region
    for name in suffix_only.split():
        CITY_REGION[name] = region
        SUFFIX_ONLY_CITIES.add(name)


_add_cities(
    "경기",
    "성남 용인 부천 남양주 안산 평택 안양 시흥 파주 의정부 김포 하남 오산 이천 안성 구리 포천 양주 동두천 과천 "
    "가평 양평 연천 군포 의왕 판교 분당 일산 덕양 동탄 광교 야탑 수지 기흥 권선 영통 팔달 화성동탄",
    suffix_only="수원 고양 화성 여주",
)
_add_cities("강원", "춘천 원주 강릉 태백 속초 삼척 홍천 횡성 평창 정선 철원 화천 양구 인제 양양", suffix_only="동해 영월")
_add_cities("충북", "청주 충주 제천 보은 옥천 영동 증평 진천 괴산 단양", suffix_only="음성")
_add_cities("충남", "천안 보령 아산 논산 계룡 당진 금산 부여 서천 청양 홍성 태안", suffix_only="공주 서산 예산")
_add_cities("대전", "유성 대덕")
_add_cities("전북", "전주 군산 익산 정읍 남원 김제 진안 임실 순창 고창 부안", suffix_only="완주 무주 장수")
_add_cities("전남", "목포 여수 순천 담양 곡성 구례 고흥 보성 화순 장흥 강진 해남 영암 함평 완도 진도 신안 빛가람",
            suffix_only="나주 광양 영광 장성 무안")
_add_cities("경북", "포항 경주 김천 안동 구미 영천 문경 경산 군위 의성 청송 영양 영덕 청도 성주 칠곡 예천 봉화 울진 울릉 상주캠퍼스",
            suffix_only="영주 상주 고령")
_add_cities("경남", "창원 통영 사천 김해 거제 의령 함안 창녕 남해 하동 산청 거창 합천",
            suffix_only="진주 밀양 양산 함양")
_add_cities("대구", "달서 수성 달성 동대구")
_add_cities("부산", "해운대 센텀 부산진 사하 사상 동래 연제 금정 기장", suffix_only="수영")
_add_cities("인천", "부평 계양 미추홀 옹진 송도 청라 영종 검단", suffix_only="연수 남동 강화")
_add_cities("광주", "광산")
_add_cities("울산", "울주")
_add_cities("제주", "서귀포")

# 서울 자치구
CITY_REGION.update({g: "서울" for g in (
    "종로 용산 성동 광진 동대문 중랑 성북 강북 도봉 노원 은평 서대문 마포 양천 구로 금천 영등포 "
    "관악 서초 강남 송파 강동 서리풀 상암 여의도 을지로 홍대 압구정 역삼 테헤란"
).split()})
CITY_REGION["동작"] = "서울"
SUFFIX_ONLY_CITIES.add("동작")  # '동작'(operation) 일반 단어와 구분
CITY_REGION["광주시"] = "경기"  # 경기도 광주시(광주광역시와 구분)

# 주요 대학 소재지 — 대학명만으로 지역을 판별할 때 쓴다.
UNIVERSITY_REGION: dict[str, str] = {}


def _add_universities(region: str, names: str) -> None:
    for name in names.split():
        UNIVERSITY_REGION[name] = region


_add_universities(
    "서울",
    "서울대학교 연세대학교 고려대학교 건국대학교 경희대학교 국민대학교 동국대학교 서강대학교 성균관대학교 숙명여자대학교 "
    "숭실대학교 이화여자대학교 중앙대학교 한국외국어대학교 한양대학교 홍익대학교 광운대학교 세종대학교 서울시립대학교 "
    "서울과학기술대학교 서울여자대학교 덕성여자대학교 삼육대학교 상명대학교 동덕여자대학교 서경대학교 성신여자대학교",
)
_add_universities(
    "경기",
    "한국항공대학교 경기대학교 아주대학교 가천대학교 안양대학교 한경국립대학교 평택대학교 차의과학대학교 강남대학교 "
    "대진대학교 협성대학교 수원대학교 신한대학교 한세대학교 용인대학교 수원대학교",
)
_add_universities("인천", "인천대학교 인하대학교 경인교육대학교")
_add_universities("부산", "부산대학교 부경대학교 동아대학교 동의대학교 한국해양대학교 부산외국어대학교 신라대학교")
_add_universities("대구", "경북대학교 계명대학교")
_add_universities("대전", "충남대학교 한국과학기술원 대전대학교 한밭대학교 배재대학교 목원대학교 우송대학교 한남대학교")
_add_universities("광주", "전남대학교 조선대학교 광주과학기술원 광주여자대학교")
_add_universities("울산", "울산대학교 울산과학기술원")
_add_universities("세종", "고려대학교세종캠퍼스 홍익대학교세종캠퍼스")
_add_universities("강원", "강원대학교 한림대학교 가톨릭관동대학교 강릉원주대학교 한라대학교 상지대학교 춘천교육대학교")
_add_universities("충북", "충북대학교 청주대학교 한국교원대학교 서원대학교")
_add_universities("충남", "순천향대학교 호서대학교 선문대학교 백석대학교 단국대학교천안캠퍼스 상명대학교천안캠퍼스 공주대학교 한서대학교 남서울대학교 나사렛대학교")
_add_universities("전북", "전북대학교 원광대학교 군산대학교 전주대학교 우석대학교 전주교육대학교")
_add_universities("전남", "목포대학교 순천대학교 동신대학교 초당대학교")
_add_universities("경북", "포항공과대학교 영남대학교 경일대학교 대구대학교 안동대학교 금오공과대학교 한동대학교 대구한의대학교")
_add_universities("경남", "경상국립대학교 경상대학교 창원대학교 경남대학교 인제대학교 영산대학교")
_add_universities("제주", "제주대학교 제주한라대학교 제주국제대학교")

# 지역 기관 접두로 자주 쓰는 명칭(기관명 안에서 시·도명을 찾을 때)
REGION_TOKENS = list(SIDO_SHORT.keys())
# 창경센터 통합 표기에서 쓰는 센터명
CCEI_TOKENS = ("창조경제혁신센터", "창경센터", "CCEI", "ccei")

# 중앙부처·전국 단위 공공기관(중앙부처 산하 공단·진흥원·평가원 등)
CENTRAL_ORG_TOKENS = (
    # 부·처·청
    "중소벤처기업부", "중기부", "과학기술정보통신부", "과기정통부", "산업통상자원부", "산업통상부", "산업부",
    "문화체육관광부", "문체부", "고용노동부", "여성가족부", "환경부", "기후에너지환경부", "농림축산식품부", "농림부",
    "국토교통부", "국토부", "보건복지부", "복지부", "교육부", "법무부", "외교부", "국방부", "국가보훈부",
    "행정안전부", "행안부", "식품의약품안전처", "식약처", "산림청", "농촌진흥청", "기상청", "우주항공청",
    "방위사업청", "관세청", "국세청", "특허청", "조달청", "해양수산부", "해수부", "질병관리청", "인사혁신처",
    # 중앙 공공기관·진흥원·공단·평가원
    "창업진흥원", "중소벤처기업진흥공단", "중진공", "중소기업기술정보진흥원", "소상공인시장진흥공단", "소진공",
    "한국데이터산업진흥원", "정보통신산업진흥원", "NIPA", "정보통신기획평가원", "IITP", "한국지능정보사회진흥원",
    "한국산업기술진흥원", "KIAT", "한국산업기술평가관리원", "KEIT", "한국에너지기술평가원", "한국에너지공단",
    "한국콘텐츠진흥원", "KOCCA", "한국관광공사", "한국문화예술위원회", "한국산업인력공단", "한국고용정보원",
    "근로복지공단", "한국농어촌공사", "한국농수산식품유통공사", "한국식품산업클러스터진흥원", "한국보건산업진흥원",
    "국민건강보험공단", "건강보험심사평가원", "한국장학재단", "한국교육학술정보원", "국방기술진흥연구소",
    "국가신약개발사업단", "해양수산과학기술진흥원", "연구개발특구진흥재단", "대한무역투자진흥공사", "KOTRA", "코트라",
    "한국벤처투자", "기술보증기금", "기보", "신용보증기금", "신보", "한국발명진흥회", "국가녹색기술연구소",
    "한국교통안전공단", "한국수자원공사", "한국전력공사", "한국가스공사", "한국철도공사", "한국도로공사",
    "한국토지주택공사", "한전KDN", "한국산업기술시험원",
    # 중앙·국가 산하 전문기관·진흥원·공사 중 지역 키워드(산업진흥원·디자인진흥원·센터·협회 등)와
    # 겹쳐 지자체·민간으로 새지 않도록 명시적으로 고정한다.
    "한국로봇산업진흥원", "한국산업기술기획평가원", "한국연구재단", "한국환경산업기술원",
    "중소기업유통센터", "한국농업기술진흥원", "국토교통과학기술진흥원", "한국디자인진흥원",
    "한국무역협회", "한국생산성본부",
)

# 지자체·테크노파크·지역 진흥원·재단·공사
LOCAL_ORG_TOKENS = (
    "테크노파크", "TP", "경제진흥원", "산업진흥원", "경제과학진흥원", "과학산업진흥원", "과학기술혁신원",
    "디자인진흥원", "정보산업진흥원", "기술창업투자원", "시장상권진흥원", "문화재단", "도시공사", "관광공사",
    "지역본부", "스타트업허브", "경제통상진흥원", "농업기술센터", "경남무역",
)
# 대학·민간기업·액셀러레이터·협회·조합
PRIVATE_ORG_TOKENS = (
    "산학협력단", "대학교", "대학원", "창업보육센터", "창업기술본부", "글로벌창업대학원", "협회", "학회",
    "조합", "(사)", "(주)", "(유)", "주식회사", "유한회사", "액셀러레이터", "벤처스", "이노베이션", "인큐베이터",
)
LOCAL_GOV_ENDINGS = ("특별시", "광역시", "특별자치시", "특별자치도", "도")


def _is_hangul(ch: str) -> bool:
    return "\uac00" <= ch <= "\ud7a3"


def _is_word_start(text: str, idx: int) -> bool:
    return idx == 0 or not _is_hangul(text[idx - 1])


def _match_full_sido(text: str) -> str | None:
    if not text:
        return None
    for name in sorted(SIDO_FULL, key=len, reverse=True):
        if name in text:
            return SIDO_FULL[name]
    return None


def _match_city(text: str) -> str | None:
    if not text:
        return None
    for token in sorted(CITY_REGION, key=len, reverse=True):
        start = 0
        while True:
            idx = text.find(token, start)
            if idx == -1:
                break
            start = idx + 1
            if not _is_word_start(text, idx):
                continue
            if token in SUFFIX_ONLY_CITIES:
                nxt = text[idx + len(token): idx + len(token) + 1]
                if nxt not in ("시", "군", "구"):
                    continue
            return CITY_REGION[token]
    return None


def _match_university(text: str) -> str | None:
    if not text:
        return None
    for name in sorted(UNIVERSITY_REGION, key=len, reverse=True):
        if name in text:
            return UNIVERSITY_REGION[name]
    return None


def _match_short_sido(text: str) -> str | None:
    if not text:
        return None
    for token in sorted(SIDO_SHORT, key=len, reverse=True):
        start = 0
        while True:
            idx = text.find(token, start)
            if idx == -1:
                break
            start = idx + 1
            if not _is_word_start(text, idx):
                continue
            nxt = text[idx + len(token): idx + len(token) + 1]
            # '대전환·대전제', '세종대왕' 같은 일반 단어 오탐 방지
            if token == "대전" and nxt in ("환", "제", "략"):
                continue
            if token == "세종" and nxt in ("대", "왕"):
                continue
            return SIDO_SHORT[token]
    return None


def _map_hint(text: str) -> str | None:
    text = (text or "").strip()
    if not text:
        return None
    if text in AMBIGUOUS_HINTS:
        return None
    if text in REGION_BUCKETS:
        return text
    if text in SIDO_FULL:
        return SIDO_FULL[text]
    if text in SIDO_SHORT:
        return SIDO_SHORT[text]
    found = _match_full_sido(text)
    if found:
        return found
    return None


def _region_from_text(text: str, allow_short: bool = False) -> str | None:
    """공식 시·도명 → 시·군·구·거점 → 대학 소재지 → (허용 시) 짧은 시·도명 순으로 찾는다."""
    if not text:
        return None
    found = _match_full_sido(text)
    if found:
        return found
    found = _match_city(text)
    if found:
        return found
    found = _match_university(text)
    if found:
        return found
    if allow_short:
        return _match_short_sido(text)
    return None


def extract_region(title: str = "", organization: str = "", hint: str = "", extra: str = "") -> str:
    """공고의 지역을 17개 시·도(또는 전국)로 추출한다.

    우선순위: 명시적 hint(지역 필드·창경센터 지역코드 등) → 제목의 `[지역]` 접두 →
    기관/수행기관/제목의 공식 시·도명 → 시·군·구·거점명 → 대학 소재지 →
    제목·기관 안의 짧은 시·도명 → "전국".
    """
    mapped = _map_hint(hint)
    if mapped:
        return mapped

    bracket = re.match(r"^\s*[\[\(【]([^\]\)】]{1,24})[\]\)】]", title or "")
    if bracket:
        label = bracket.group(1).strip()
        if label not in AMBIGUOUS_HINTS:
            mapped = _map_hint(label) or _region_from_text(label, allow_short=True)
            if mapped:
                return mapped

    texts = [t for t in (organization or "", extra or "", title or "") if t]
    for text in texts:
        found = _match_full_sido(text)
        if found:
            return found
    for text in texts:
        found = _match_city(text)
        if found:
            return found
    for text in texts:
        found = _match_university(text)
        if found:
            return found
    for text in texts:
        found = _match_short_sido(text)
        if found:
            return found
    return "전국"


def _is_local_gov(org: str) -> bool:
    if not org:
        return False
    if org.endswith("청") or org.endswith(LOCAL_GOV_ENDINGS):
        return True
    if org.endswith(("시", "군", "구")) and _region_from_text(org, allow_short=True):
        return True
    return False


def classify_scope(
    title: str = "",
    organization: str = "",
    *,
    source: str | None = None,
    agency_type: str | None = None,
    ministry: str | None = None,
) -> str:
    """공고 기관을 central / local / ccei / private 4개 버킷으로 분류한다."""
    org = (organization or "").strip()
    title = title or ""
    agency_type = (agency_type or "").strip()
    ministry = (ministry or "").strip()
    blob = f"{org} {title}"

    # 1) 창조경제혁신센터 출처는 항상 ccei
    if source == "ccei":
        return "ccei"

    # 2) 중앙부처·국가 산하 공공기관(지역 키워드보다 우선)
    if any(tok in org for tok in CENTRAL_ORG_TOKENS):
        return "central"
    if agency_type in ("중앙부처", "중앙행정기관"):
        return "central"
    if ministry:
        if any(tok in ministry for tok in CENTRAL_ORG_TOKENS):
            return "central"
        if ministry.endswith(("부", "청", "처", "위원회")) and not _region_from_text(ministry, allow_short=False):
            return "central"

    # 3) 창조경제혁신센터 (기관명·수행기관)
    if any(tok in blob for tok in CCEI_TOKENS) or any(tok in agency_type for tok in CCEI_TOKENS):
        return "ccei"

    # 3) 지자체·테크노파크·지역 진흥원/재단/공사
    if agency_type in ("지자체", "기초자치단체", "광역자치단체", "지역기관"):
        return "local"
    if _is_local_gov(org):
        return "local"
    if ministry and _region_from_text(ministry, allow_short=True):
        return "local"
    if any(tok in org for tok in LOCAL_ORG_TOKENS):
        return "local"

    # 4) 대학·민간기업·액셀러레이터·협회·조합·기타
    if agency_type in ("민간", "교육"):
        return "private"
    if any(tok in org for tok in PRIVATE_ORG_TOKENS):
        return "private"

    # 5) '공공' 표시 기관 중 지역 근거가 분명한 곳(예: 야탑유스센터, 강동구 청년해냄센터)
    if agency_type == "공공":
        if _region_from_text(org, allow_short=True) or "센터" in org:
            return "local"
        return "central"

    return "private"


def tag_item(item: dict[str, Any]) -> dict[str, Any]:
    """공고 항목에 scope / region 태그를 붙여 반환한다(원본은 복사)."""
    item = dict(item)
    hint = item.get("region_hint") or item.get("region_raw") or ""
    extra = item.get("agency_type") or ""
    if extra in ("지자체", "기초자치단체", "광역자치단체", "지역기관", "중앙부처", "중앙행정기관",
                 "민간", "교육", "공공", "직접수행"):
        extra = ""
    scope = item.get("scope")
    if scope not in SCOPES:
        scope = classify_scope(
            item.get("title") or "",
            item.get("organization") or "",
            source=item.get("source"),
            agency_type=item.get("agency_type"),
            ministry=item.get("ministry"),
        )
    region = item.get("region")
    if region not in REGION_BUCKETS:
        region = extract_region(
            item.get("title") or "",
            item.get("organization") or "",
            hint=str(hint) if hint else "",
            extra=extra,
        )
    item["scope"] = scope
    item["scope_label"] = SCOPE_LABEL[scope]
    item["region"] = region
    return item


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def today_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d")


def to_iso(value: Any) -> str | None:
    """20260414 / 2026.04.14 / 2026-04-14 18:00 형태를 ISO 날짜로."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    m = DATE8.search(text)
    if not m:
        return None
    y, mo, d = m.groups()
    return f"{y}-{mo}-{d}"


def _clean_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _ccei_eligibility(value: Any) -> str:
    """창경 목록의 ELIGIBILITY 코드값을 사람이 읽을 요약으로 바꾼다."""
    text = str(value or "").strip()
    if not text or text.lower() in ("all", "text"):
        return "제한 없음(전체)" if text.lower() == "all" else ""
    return text


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------
def http_json(
    url: str,
    params: dict[str, Any] | None = None,
    timeout: int = 25,
    method: str = "GET",
    headers: dict[str, str] | None = None,
) -> Any:
    query = urllib.parse.urlencode(params or {}, safe="[]:")
    target = f"{url}?{query}" if query else url
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    data = None
    if method == "POST":
        data = query.encode("utf-8")
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded; charset=UTF-8")
        target = url
    request = urllib.request.Request(target, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"JSON이 아닌 응답입니다(앞부분): {text[:160]!r}") from exc


def http_text(url: str, timeout: int = 25) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    return raw.decode("utf-8", errors="replace")


def digest(item: dict[str, Any]) -> str:
    keys = ("title", "organization", "starts_on", "ends_on", "url")
    payload = "|".join(str(item.get(k) or "") for k in keys)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# 1) OpenAPI 소스 (키 필요)
# ---------------------------------------------------------------------------
def fetch_kstartup(key: str, pages: int, per_page: int, only_open: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for page in range(1, pages + 1):
        params: dict[str, Any] = {
            "serviceKey": key,
            "page": page,
            "perPage": per_page,
            "returnType": "json",
        }
        if only_open:
            params["cond[rcrt_prgs_yn::EQ]"] = "Y"
        try:
            payload = http_json(KSTARTUP_URL, params)
        except urllib.error.HTTPError as exc:
            print(f"  · K-Startup HTTP {exc.code} (page {page})", file=sys.stderr)
            break
        except (urllib.error.URLError, TimeoutError, RuntimeError) as exc:
            print(f"  · K-Startup 수집 실패 (page {page}): {exc}", file=sys.stderr)
            break

        rows = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(rows, dict):
            rows = rows.get("data")
        if not isinstance(rows, list) or not rows:
            break

        for row in rows:
            if not isinstance(row, dict):
                continue
            title = str(row.get("biz_pbanc_nm") or "").strip()
            url = str(row.get("detl_pg_url") or "").strip()
            if not title:
                continue
            out.append({
                "source": "k-startup",
                "id": str(row.get("pbanc_sn") or "").strip() or None,
                "title": title,
                "organization": str(row.get("pbanc_ntrp_nm") or row.get("sprv_inst") or "").strip(),
                "ministry": str(row.get("blng_gvdp_nm") or "").strip(),
                "starts_on": to_iso(row.get("pbanc_rcpt_bgng_dt")),
                "ends_on": to_iso(row.get("pbanc_rcpt_end_dt")),
                "target": str(row.get("aply_trgt_ctnt") or "").strip(),
                "excluded": str(row.get("aply_excl_trgt_ctnt") or "").strip(),
                "region_raw": str(row.get("supt_regin") or "").strip(),
                "url": url if url.startswith("https://") else "",
                "is_open": str(row.get("rcrt_prgs_yn") or "").strip() or None,
            })

        total = payload.get("totalCount") or payload.get("matchCount") or 0
        try:
            total = int(total)
        except (TypeError, ValueError):
            total = 0
        if total and page * per_page >= total:
            break
        time.sleep(0.4)
    return out


def fetch_bizinfo(key: str, count: int) -> list[dict[str, Any]]:
    params = {"crtfcKey": key, "dataType": "json", "searchCnt": count}
    try:
        payload = http_json(BIZINFO_URL, params)
    except urllib.error.HTTPError as exc:
        print(f"  · 기업마당 HTTP {exc.code}", file=sys.stderr)
        return []
    except (urllib.error.URLError, TimeoutError, RuntimeError) as exc:
        print(f"  · 기업마당 수집 실패: {exc}", file=sys.stderr)
        return []

    rows = payload
    if isinstance(payload, dict):
        rows = payload.get("jsonArray") or payload.get("items") or payload.get("data")
    if not isinstance(rows, list):
        return []

    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("pblancNm") or row.get("title") or "").strip()
        if not title:
            continue
        out.append({
            "source": "bizinfo",
            "id": str(row.get("pblancId") or "").strip() or None,
            "title": title,
            "organization": str(row.get("jrsdInsttNm") or row.get("excInsttNm") or "").strip(),
            "ministry": str(row.get("jrsdInsttNm") or "").strip(),
            "starts_on": to_iso(row.get("reqstBeginDe")),
            "ends_on": to_iso(row.get("reqstEndDe")),
            "target": str(row.get("trgetNm") or "").strip(),
            "excluded": "",
            "region_raw": str(row.get("suptReginNm") or "").strip(),
            "url": str(row.get("pblancUrl") or "").strip(),
            "is_open": None,
        })
    return out


# ---------------------------------------------------------------------------
# 2) API 키 없이 동작하는 공개 소스
# ---------------------------------------------------------------------------
def parse_kstartup_web(html_text: str) -> list[dict[str, Any]]:
    """K-Startup '사업공고 > 모집중' HTML에서 목록을 파싱한다."""
    start = html_text.find('id="bizPbancList"')
    if start == -1:
        return []
    end = html_text.find('<div class="paginate">', start)
    segment = html_text[start:end if end != -1 else len(html_text)]
    out: list[dict[str, Any]] = []
    for block in re.findall(r"<li[^>]*>(.*?)</li>", segment, re.S):
        sn_match = re.search(r"go_view\((\d+)\)", block)
        title_match = re.search(r'<p class="tit">(.*?)</p>', block, re.S)
        if not sn_match or not title_match:
            continue
        sn = sn_match.group(1)
        title = _clean_html(title_match.group(1)).replace("새로운게시글", "").strip()
        if not title:
            continue

        agency_match = re.search(r'<span class="flag agency">(.*?)</span>', block, re.S)
        type_match = re.search(r'<span class="flag type\d*">(.*?)</span>', block, re.S)
        day_match = re.search(r'<span class="flag day">(.*?)</span>', block, re.S)
        bottom_match = re.search(r'<div class="bottom">(.*?)</div>', block, re.S)
        spans = [_clean_html(s) for s in re.findall(r'<span class="list">(.*?)</span>', bottom_match.group(1), re.S)] if bottom_match else []

        registered = next((s.split()[-1] for s in spans if s.startswith("등록일자")), None)
        starts = next((s.split()[-1] for s in spans if s.startswith("시작일자")), None)
        ends = next((s.split()[-1] for s in spans if s.startswith("마감일자")), None)
        # bottom 목록: [사업명/부제, 주관기관, 등록일자, 시작일자, 마감일자, 조회수]
        non_date = [s for s in spans if not s.startswith(("등록일자", "시작일자", "마감일자", "조회"))]
        org = non_date[1] if len(non_date) > 1 else ""

        out.append({
            "source": "k-startup",
            "id": sn,
            "title": title,
            "organization": org,
            "agency_type": _clean_html(agency_match.group(1)) if agency_match else "",
            "category": _clean_html(type_match.group(1)) if type_match else "",
            "deadline_badge": _clean_html(day_match.group(1)) if day_match else "",
            "starts_on": to_iso(starts),
            "ends_on": to_iso(ends),
            "registered_on": to_iso(registered),
            "target": "",
            "excluded": "",
            "region_raw": "",
            "url": f"{KSTARTUP_WEB_URL}?schM=view&pbancSn={sn}",
            "is_open": "Y",
        })
    return out


def fetch_kstartup_web(pages: int = 3) -> list[dict[str, Any]]:
    """K-Startup 모집중 공개 목록을 페이지 단위로 수집한다(키 불필요)."""
    out: list[dict[str, Any]] = []
    for page in range(1, max(1, pages) + 1):
        url = f"{KSTARTUP_WEB_URL}?page={page}&pbancClssCd=PBC010"
        try:
            text = http_text(url)
        except urllib.error.HTTPError as exc:
            print(f"  · K-Startup 웹 HTTP {exc.code} (page {page})", file=sys.stderr)
            break
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"  · K-Startup 웹 수집 실패 (page {page}): {exc}", file=sys.stderr)
            break
        rows = parse_kstartup_web(text)
        if not rows:
            break
        # 페이지 번호가 바뀌는데 같은 항목만 반복되면 중단
        seen = {(r["id"]) for r in out}
        fresh = [r for r in rows if r["id"] not in seen]
        if not fresh:
            break
        out.extend(fresh)
        time.sleep(0.3)
    return out


def parse_bizinfo_web(html_text: str) -> list[dict[str, Any]]:
    """기업마당 공개 '지원사업 공고' 목록 HTML을 파싱한다."""
    anchor = html_text.find('<div class="table_Type_1">')
    if anchor == -1:
        return []
    table_end = html_text.find("</table>", anchor)
    table = html_text[anchor:table_end if table_end != -1 else len(html_text)]
    out: list[dict[str, Any]] = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S):
        link = re.search(r'href\s*=\s*"([^"]*pblancId=[^"]+)"', row)
        if not link:
            continue
        tds = [_clean_html(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(tds) < 7:
            continue
        # 번호, 지원분야, 사업명, 신청기간, 소관부처·지자체, 사업수행기관, 등록일, 조회수
        num, field, title, period = tds[0], tds[1], tds[2], tds[3]
        ministry, performer, registered = tds[4], tds[5], tds[6]
        if not title:
            continue
        href = html.unescape(link.group(1)).strip()
        url = href if href.startswith("http") else "https://www.bizinfo.go.kr" + href
        pid_match = re.search(r"pblancId=([^&]+)", href)
        starts = ends = None
        if "~" in period:
            left, right = period.split("~", 1)
            starts, ends = to_iso(left), to_iso(right)
        elif period and period != "차수별 상이":
            starts = to_iso(period)

        # 제목의 [경기] 접두 등은 지역 추출에서 사용한다
        region_hint = ""
        if ministry and _map_hint(ministry):
            region_hint = ministry
        org = ministry or performer
        out.append({
            "source": "bizinfo",
            "id": pid_match.group(1) if pid_match else f"row-{num}",
            "title": title,
            "organization": org,
            "ministry": ministry,
            "agency_type": performer,
            "category": field,
            "starts_on": starts,
            "ends_on": ends,
            "registered_on": to_iso(registered),
            "target": "",
            "excluded": "",
            "region_hint": region_hint,
            "region_raw": ministry,
            "url": url,
            "is_open": "Y",
        })
    return out


def fetch_bizinfo_web(pages: int = 3) -> list[dict[str, Any]]:
    """기업마당 공개 지원사업 공고 목록을 수집한다(키 불필요, 진행중 공고 기준)."""
    out: list[dict[str, Any]] = []
    for page in range(1, max(1, pages) + 1):
        url = f"{BIZINFO_WEB_URL}?rows=15&cpage={page}&schEndAt=N"
        try:
            text = http_text(url)
        except urllib.error.HTTPError as exc:
            print(f"  · 기업마당 웹 HTTP {exc.code} (page {page})", file=sys.stderr)
            break
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"  · 기업마당 웹 수집 실패 (page {page}): {exc}", file=sys.stderr)
            break
        rows = parse_bizinfo_web(text)
        if not rows:
            break
        seen = {r["id"] for r in out}
        fresh = [r for r in rows if r["id"] not in seen]
        if not fresh:
            break
        out.extend(fresh)
        time.sleep(0.3)
    return out


def parse_ccei_json(payload: Any) -> list[dict[str, Any]]:
    """창조경제혁신센터 사업공고 JSON(result.list)을 파싱한다."""
    rows: list[Any] = []
    if isinstance(payload, dict):
        result = payload.get("result")
        if isinstance(result, dict):
            rows = result.get("list") or []
        elif isinstance(payload.get("list"), list):
            rows = payload["list"]
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(row.get("PROGRAM_TITLE") or "").strip()
        seq = str(row.get("SEQ") or "").strip()
        if not title or not seq:
            continue
        center = str(row.get("CD_NM2") or "").strip()
        # R_SDATE/R_EDATE가 접수기간, C_SDATE/C_EDATE는 프로그램(사업) 기간이다.
        # 접수기간이 비어 있으면 프로그램 기간으로 대체하지 않고 일정 미정으로 둔다.
        out.append({
            "source": "ccei",
            "id": seq,
            "title": title,
            "organization": f"{center}창조경제혁신센터" if center else "창조경제혁신센터",
            "agency_type": "창조경제혁신센터",
            "category": str(row.get("SUPPORT_NM") or "").strip(),
            "starts_on": to_iso(row.get("R_SDATE")),
            "ends_on": to_iso(row.get("R_EDATE")),
            "registered_on": to_iso(row.get("REG_DATE") or row.get("MOD_DATE")),
            "target": _ccei_eligibility(row.get("ELIGIBILITY")),
            "excluded": "",
            "support": "",
            "region_hint": center,
            "region_raw": center,
            "url": f"{CCEI_VIEW_URL}{seq}",
            "is_open": "Y",
        })
    return out


def fetch_ccei(pages: int = 3, per_page: int = 20) -> list[dict[str, Any]]:
    """창조경제혁신센터 통합홈페이지 사업공고(모집중)를 수집한다(키 불필요)."""
    out: list[dict[str, Any]] = []
    headers = {
        "Referer": "https://ccei.creativekorea.or.kr/service/business_list.do",
        "X-Requested-With": "XMLHttpRequest",
    }
    for page in range(1, max(1, pages) + 1):
        params = {"pn": page, "sPtime": "now", "pagePerContents": per_page, "keyword1": "", "keyword": ""}
        try:
            payload = http_json(CCEI_LIST_URL, params, method="POST", headers=headers)
        except urllib.error.HTTPError as exc:
            print(f"  · 창경센터 HTTP {exc.code} (page {page})", file=sys.stderr)
            break
        except (urllib.error.URLError, TimeoutError, RuntimeError) as exc:
            print(f"  · 창경센터 수집 실패 (page {page}): {exc}", file=sys.stderr)
            break
        rows = parse_ccei_json(payload)
        if not rows:
            break
        seen = {r["id"] for r in out}
        fresh = [r for r in rows if r["id"] not in seen]
        if not fresh:
            break
        out.extend(fresh)
        total = 0
        try:
            total = int((payload.get("result") or {}).get("size") or 0)
        except (TypeError, ValueError):
            total = 0
        if total and page * per_page >= total:
            break
        time.sleep(0.3)
    return out


# ---------------------------------------------------------------------------
# 상세 첫 화면 1차 파싱 (지원대상 · 제외대상 · 지원내용 요약)
# ---------------------------------------------------------------------------
DETAIL_TEXT_LIMIT = 300
DETAIL_TRUNCATION_SUFFIX = " … (요약 일부 생략 · 원문에서 확인)"
_DETAIL_SECTION_RE = re.compile(
    r"(?:▶|►|◆|■|□)\s*(지원대상|신청대상|지원자격|신청자격|지원내용|지원사항|지원규모|제외대상|지원제외|신청제외)"
)
_LABEL_ALIASES = {
    "target": ("지원대상", "신청대상", "지원자격", "신청자격"),
    "excluded": ("제외대상", "지원제외", "신청제외", "지원 제외"),
    "support": ("지원내용", "지원사항", "지원규모", "사업개요"),
}


def _clip_detail(text: str, limit: int = DETAIL_TEXT_LIMIT) -> str:
    text = re.sub(r"^[\s\-•·:*※☞▶►]+\s*", "", (text or "").strip())
    # 공고문 연락처에 적힌 이메일·휴대전화번호는 저장하지 않는다(원문 링크로 대체)
    text = re.sub(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", "", text)
    text = re.sub(r"01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^[:\-–]\s*", "", text)
    if len(text) <= limit:
        return text
    budget = max(20, limit - len(DETAIL_TRUNCATION_SUFFIX))
    head = text[:budget]
    # 문장 경계(마침표·물음표·느낌표 뒤 공백)가 앞쪽에 있으면 그 지점에서 자른다.
    cut = None
    for m in re.finditer(r"(?<!\d)[.!?。](?:\s|$)", head):
        cut = m.end()
    if cut is not None and cut >= budget // 2:
        head = head[:cut]
    else:
        space = head.rfind(" ")
        if space >= budget // 2:
            head = head[:space]
    head = head.rstrip(" ,;·-–…")
    return head + DETAIL_TRUNCATION_SUFFIX


def _first_label(fields: dict[str, str], labels: tuple[str, ...]) -> str:
    for label in labels:
        for key, value in fields.items():
            if value and key.replace(" ", "") == label.replace(" ", ""):
                return value
    return ""


def _extract_inline(text: str, labels: tuple[str, ...]) -> str:
    for label in labels:
        m = re.search(re.escape(label) + r"\s*[:：\-–]?\s*(.{5,240})", text or "")
        if m:
            body = m.group(1)
            stop = re.search(r"\s(?:☞|▶|►|※|문의|제출서류|신청기간|접수기간|지원내용|지원대상|신청대상|제외대상)", body)
            if stop and stop.start() > 10:
                body = body[: stop.start()]
            return body.strip()
    return ""


def _detail_fields_from_map(fields: dict[str, str]) -> dict[str, str]:
    target = _first_label(fields, ("신청대상", "지원대상", "신청자격", "지원자격"))
    excluded = _first_label(fields, ("제외대상", "지원제외", "신청제외"))
    support = _first_label(fields, ("지원내용", "사업개요", "지원사항", "지원규모"))
    blob = " ".join(v for v in fields.values() if v)
    if not target:
        target = _extract_inline(blob, _LABEL_ALIASES["target"])
    if not excluded:
        excluded = _extract_inline(blob, _LABEL_ALIASES["excluded"])
    return {
        "target": _clip_detail(target),
        "excluded": _clip_detail(excluded),
        "support": _clip_detail(support),
    }


def parse_kstartup_detail(html_text: str) -> dict[str, str]:
    """K-Startup 상세 첫 화면의 p.tit / 본문 쌍에서 요약 필드를 뽑는다."""
    fields: dict[str, str] = {}
    html_text = html_text or ""
    for m in re.finditer(r'<p class="tit">\s*(.*?)\s*</p>', html_text, re.S):
        label = _clean_html(m.group(1))
        if not label or label in fields:
            continue
        start = m.end()
        nxt = re.search(r'<p class="tit">|</li>', html_text[start:])
        end = start + nxt.start() if nxt else min(len(html_text), start + 6000)
        body = _clean_html(html_text[start:end])
        if body:
            fields[label] = body
    return _detail_fields_from_map(fields)


def parse_ccei_detail(html_text: str) -> dict[str, str]:
    """창경센터 상세 첫 화면 본문(▶ 지원대상 / ▶ 지원내용 등)을 1차 파싱한다."""
    text = _clean_html(html_text)
    sections: dict[str, str] = {}
    matches = list(_DETAIL_SECTION_RE.finditer(text))
    for i, m in enumerate(matches):
        label = m.group(1)
        end = matches[i + 1].start() if i + 1 < len(matches) else min(len(text), m.end() + 1200)
        body = text[m.end():end]
        stop = re.search(r"(?:※|문의처|제출서류|접수 기간|신청기간|접수기간)", body)
        if stop and stop.start() > 10:
            body = body[: stop.start()]
        if label not in sections:
            sections[label] = body
    fields = _detail_fields_from_map(sections)
    if not fields["target"]:
        fields["target"] = _clip_detail(_extract_inline(text, _LABEL_ALIASES["target"]))
    if not fields["support"]:
        fields["support"] = _clip_detail(_extract_inline(text, ("지원내용",)))
    return fields


def parse_bizinfo_detail(html_text: str) -> dict[str, str]:
    """기업마당 상세 첫 화면(view_cont)의 항목을 1차 파싱한다."""
    fields: dict[str, str] = {}
    for m in re.finditer(r'<span class="s_title">\s*(.*?)\s*</span>\s*<div class="txt">(.*?)</div>', html_text or "", re.S):
        label = _clean_html(m.group(1))
        body = _clean_html(m.group(2))
        if label and body and label not in fields:
            fields[label] = body
    result = _detail_fields_from_map(fields)
    if not result["support"]:
        result["support"] = _clip_detail(fields.get("사업개요") or fields.get("지원내용") or "")
    return result


def parse_detail(source: str, html_text: str) -> dict[str, str]:
    if source == "k-startup":
        return parse_kstartup_detail(html_text)
    if source == "ccei":
        return parse_ccei_detail(html_text)
    if source == "bizinfo":
        return parse_bizinfo_detail(html_text)
    return {}


def fetch_detail_fields(item: dict[str, Any], timeout: float = 5.0) -> dict[str, str]:
    url = item.get("url") or ""
    if not url.startswith("https://"):
        return {}
    try:
        text = http_text(url, timeout=timeout)  # type: ignore[arg-type]
    except Exception:
        return {}
    return parse_detail(item.get("source") or "", text)


def enrich_details(items: list[dict[str, Any]], limit: int = 24, timeout: float = 5.0,
                   budget: float = 60.0, workers: int = 3) -> int:
    """주요 지방·창경 공고의 상세 첫 화면에서 지원대상·제외대상·지원내용을 보강한다.

    요청 수(limit)와 전체 시간(budget 초), 요청당 timeout을 제한해 수집기가 멈추지 않게 한다.
    """
    if limit <= 0 or budget <= 0 or not items:
        return 0
    priority = {"ccei": 0, "local": 1}
    candidates = [
        it for it in items
        if (it.get("url") or "").startswith("https://") and it.get("source") in ("k-startup", "bizinfo", "ccei")
    ]
    candidates.sort(key=lambda it: (
        priority.get(it.get("scope"), 2),
        0 if (not it.get("target") or not it.get("support")) else 1,
        it.get("ends_on") or "9999",
        it.get("title") or "",
    ))
    picked = candidates[:limit]
    if not picked:
        return 0
    started = time.monotonic()
    filled = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        pending: dict[Any, dict[str, Any]] = {}
        it_iter = iter(picked)

        def submit_next() -> bool:
            try:
                it = next(it_iter)
            except StopIteration:
                return False
            pending[pool.submit(fetch_detail_fields, it, timeout)] = it
            return True

        for _ in range(max(1, workers)):
            if not submit_next():
                break
        while pending:
            remaining = budget - (time.monotonic() - started)
            if remaining <= 0:
                break
            done, _ = wait(list(pending.keys()), timeout=min(1.0, remaining), return_when=FIRST_COMPLETED)
            for fut in done:
                it = pending.pop(fut)
                try:
                    fields = fut.result() or {}
                except Exception:
                    fields = {}
                changed = False
                for key in ("target", "excluded", "support"):
                    val = (fields.get(key) or "").strip()
                    current = (it.get(key) or "").strip()
                    if val and (not current or (current == "제한 없음(전체)" and len(val) > len(current))):
                        it[key] = val
                        changed = True
                if changed:
                    filled += 1
                if time.monotonic() - started < budget:
                    submit_next()
        for fut in pending:
            fut.cancel()
    return filled


# ---------------------------------------------------------------------------
# 정규화 · 매칭
# ---------------------------------------------------------------------------
_TITLE_LEAD_MARK_RE = re.compile(r"^\s*[\[\(【]\s*(?:마감|재공고|정정|변경|연장|신규|공고)\s*[\]\)】]\s*")
_TITLE_LEAD_BRACKET_RE = re.compile(r"^\s*[\[\(【][^\]\)】]{1,30}[\]\)】]\s*")
_MERGE_FIELDS = (
    "target", "excluded", "support", "starts_on", "ends_on", "organization", "category",
    "agency_type", "ministry", "region_hint", "region_raw", "registered_on",
)


def normalize_title(title: str) -> str:
    """중복 판정용 제목 키: 접두 괄호·공백·특수문자를 정리한 소문자 문자열."""
    text = html.unescape(title or "").strip().lower()
    prev = None
    while prev != text:
        prev = text
        text = _TITLE_LEAD_MARK_RE.sub("", text)
    text = _TITLE_LEAD_BRACKET_RE.sub("", text)
    text = re.sub(r"^[\s\-–—·•:]+\s*", "", text)
    text = re.sub(r"[^0-9a-z가-힣]+", "", text)
    return text


def dedupe_key(item: dict[str, Any]) -> str:
    title_key = normalize_title(item.get("title") or "")
    if not title_key:
        title_key = f"{item.get('source', '')}:{item.get('id') or ''}"
    return f"{title_key}|{item.get('region') or '전국'}"


def normalize(items: Iterable[dict[str, Any]], today: str | None = None, include_expired: bool = False) -> list[dict[str, Any]]:
    seen_keys: set[str] = set()
    seen_titles: dict[str, dict[str, Any]] = {}
    result: list[dict[str, Any]] = []
    fetched = now_utc()
    today = today or today_kst()
    for item in items:
        title = (item.get("title") or "").strip()
        if not title:
            continue
        # '(마감)' 표기가 붙은 공고는 접수 종료로 본다
        if title.startswith("(마감)") or "마감되었습니다" in title:
            if not include_expired:
                continue
        ends = to_iso(item.get("ends_on")) if item.get("ends_on") else None
        if ends and ends < today and not include_expired:
            continue
        item = tag_item(item)
        key = f"{item.get('source', '')}|{item.get('id') or title}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        # 정규화된 제목(+지역) 기준 중복 공고는 하나만 남기고 빈 필드를 합친다
        tkey = dedupe_key(item)
        if tkey in seen_titles:
            kept = seen_titles[tkey]
            for field in _MERGE_FIELDS:
                if not kept.get(field) and item.get(field):
                    kept[field] = item[field]
            continue
        seen_titles[tkey] = item
        result.append(item)
    for item in result:
        ends = item.get("ends_on")
        if ends and not item.get("is_open"):
            item["is_open"] = "Y" if ends >= today else "N"
        item["fetched_at"] = fetched
        item["content_hash"] = digest(item)
    result.sort(key=lambda x: (x.get("ends_on") or "9999", x.get("title") or ""))
    return result


def name_tokens(name: str) -> set[str]:
    cleaned = re.sub(r"[^0-9A-Za-z가-힣]+", " ", name)
    tokens = {t for t in cleaned.split() if len(t) >= 2}
    return tokens - {"2026", "2027", "2026년", "2027년", "사업", "지원", "모집", "공고", "창업"}


def match_curated(live: list[dict[str, Any]], curated: dict[str, Any]) -> list[dict[str, Any]]:
    suggestions = []
    for grant in curated.get("grants", []):
        g_tokens = name_tokens(grant.get("name", ""))
        best = None
        best_score = 0.0
        for item in live:
            l_tokens = name_tokens(item.get("title", ""))
            if not l_tokens or not g_tokens:
                continue
            overlap = len(g_tokens & l_tokens) / len(g_tokens)
            if overlap > best_score:
                best_score = overlap
                best = item
        if best and best_score >= 0.6:
            suggestions.append({
                "grant_id": grant.get("id"),
                "grant_name": grant.get("name"),
                "curated_status": grant.get("cycle", {}).get("status"),
                "curated_deadline": grant.get("cycle", {}).get("deadline"),
                "live_title": best.get("title"),
                "live_starts_on": best.get("starts_on"),
                "live_ends_on": best.get("ends_on"),
                "live_url": best.get("url"),
                "similarity": round(best_score, 2),
            })
    return suggestions


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="K-Grant Radar 공고 수집기")
    parser.add_argument(
        "--source",
        choices=["all", "kstartup", "bizinfo", "kstartup-web", "bizinfo-web", "ccei"],
        default="all",
        help="수집 소스 (기본 all: 공개 소스 + 키가 있으면 OpenAPI)",
    )
    parser.add_argument("--pages", type=int, default=3, help="웹 목록 페이지 수(기본 3)")
    parser.add_argument("--per-page", type=int, default=100, help="K-Startup OpenAPI 페이지당 건수")
    parser.add_argument("--count", type=int, default=100, help="기업마당 OpenAPI 수집 건수")
    parser.add_argument("--ccei-pages", type=int, default=3, help="창경센터 목록 페이지 수(기본 3)")
    parser.add_argument("--detail-limit", type=int, default=60, help="상세 첫 화면에서 지원대상·지원내용을 보강할 공고 수(기본 60, 0이면 끔)")
    parser.add_argument("--detail-timeout", type=float, default=5.0, help="상세 페이지 요청당 타임아웃 초(기본 5)")
    parser.add_argument("--detail-budget", type=float, default=90.0, help="상세 보강 전체 시간 예산 초(기본 90)")
    parser.add_argument("--detail-workers", type=int, default=4, help="상세 보강 동시 요청 수(기본 4)")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--match", action="store_true", help="수록 사업과 유사한 공고를 찾아 출력")
    parser.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않음")
    parser.add_argument("--include-expired", action="store_true", help="마감일이 지난 항목도 포함")
    args = parser.parse_args(argv[1:])

    kstartup_key = os.environ.get("DATA_GO_KR_KEY") or os.environ.get("KSTARTUP_SERVICE_KEY")
    bizinfo_key = os.environ.get("BIZINFO_KEY")

    collected: list[dict[str, Any]] = []
    used_sources: list[str] = []

    def add(rows: list[dict[str, Any]], source: str) -> None:
        print(f"  → {len(rows)}건")
        if rows:
            collected.extend(rows)
            if source not in used_sources:
                used_sources.append(source)

    if args.source in ("all", "kstartup"):
        if kstartup_key:
            print("· K-Startup OpenAPI 공고 수집 중…")
            add(fetch_kstartup(kstartup_key, args.pages, args.per_page, only_open=True), "k-startup")
        elif args.source == "kstartup":
            print("· DATA_GO_KR_KEY 가 없어 K-Startup OpenAPI 수집을 건너뜁니다.")

    if args.source in ("all", "bizinfo"):
        if bizinfo_key:
            print("· 기업마당 OpenAPI 공고 수집 중…")
            add(fetch_bizinfo(bizinfo_key, args.count), "bizinfo")
        elif args.source == "bizinfo":
            print("· BIZINFO_KEY 가 없어 기업마당 OpenAPI 수집을 건너뜁니다.")

    if args.source in ("all", "kstartup-web"):
        print("· K-Startup 모집중 공개 목록 수집 중…")
        add(fetch_kstartup_web(args.pages), "k-startup")

    if args.source in ("all", "bizinfo-web"):
        print("· 기업마당 공개 지원사업 공고 수집 중…")
        add(fetch_bizinfo_web(args.pages), "bizinfo")

    if args.source in ("all", "ccei"):
        print("· 창조경제혁신센터 사업공고 수집 중…")
        add(fetch_ccei(args.ccei_pages), "ccei")

    if not collected:
        print("\n수집된 공고가 없습니다. 공고문 본문·자격 요건은 OpenAPI에 없으므로,")
        print("공고 원문을 확인해 data/grants.json을 갱신하세요.")
        return 0

    items = normalize(collected, include_expired=args.include_expired)
    enriched = 0
    if args.detail_limit > 0:
        print(f"· 주요 지방·창경 공고 {min(args.detail_limit, len(items))}건 상세 첫 화면 힌트 보강 중…")
        enriched = enrich_details(
            items,
            limit=args.detail_limit,
            timeout=args.detail_timeout,
            budget=args.detail_budget,
            workers=args.detail_workers,
        )
        print(f"  → {enriched}건 보강")
        for it in items:
            it["content_hash"] = digest(it)
    scope_counts = {scope: sum(1 for it in items if it.get("scope") == scope) for scope in SCOPES}
    region_counts: dict[str, int] = {}
    for it in items:
        region_counts[it["region"]] = region_counts.get(it["region"], 0) + 1

    payload = {
        "generated_at": now_utc(),
        "sources": used_sources,
        "note": (
            "공개 목록 메타데이터(제목·기관·접수기간·원문 URL·scope/region 자동 태그)와 "
            "주요 지방·창경 공고 상세 첫 화면의 지원대상·제외대상·지원내용 요약만 수집합니다. "
            "가점·구비서류 풀체크는 핵심 18종 전용이며, 최종 자격은 공고문 본문에서 확인하세요."
        ),
        "count": len(items),
        "detail_enriched": enriched,
        "scope_counts": scope_counts,
        "region_counts": region_counts,
        "items": items,
    }

    if args.dry_run:
        print(f"\n(dry-run) {len(items)}건 — 파일을 쓰지 않았습니다.")
    else:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\n저장: {out} ({len(items)}건)")
    print("  scope:", ", ".join(f"{k}={v}" for k, v in scope_counts.items()))
    print("  region:", ", ".join(f"{k}={v}" for k, v in region_counts.items()))

    if args.match and CURATED.exists():
        curated = json.loads(CURATED.read_text(encoding="utf-8"))
        suggestions = match_curated(items, curated)
        print(f"\n수록 사업과 유사한 공고 {len(suggestions)}건 — 반영 전 공고문 확인 필요")
        for s in suggestions:
            print(f"  [{s['similarity']}] {s['grant_name']} ← {s['live_title']} ({s['live_starts_on']}~{s['live_ends_on']})")
            if s["live_url"]:
                print(f"        {s['live_url']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
