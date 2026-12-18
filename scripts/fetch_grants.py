#!/usr/bin/env python3
"""K-Grant Radar — 공고 자동 수집기.

공공데이터포털·기업마당 OpenAPI(키가 있을 때)와 **API 키 없이도 동작하는 공개 목록**
(K-Startup 모집중 공고, 기업마당 공개 지원사업 공고, 창조경제혁신센터 사업공고)에서
**현재 모집 중인 공고 목록**을 받아 `data/live_announcements.json`으로 저장한다.

수집한 공고에는 두 가지 분류 태그를 자동으로 붙인다.
  · scope  : "central"(중앙부처) / "local"(지자체·테크노파크·지역 진흥원·지역기관) /
             "ccei"(창조경제혁신센터)
  · region : 시·도 표준화 버킷 — 전국 / 서울 / 경기 / 인천 / 강원 /
             대전·세종·충청 / 부산·울산·경남 / 대구·경북 / 광주·전라 / 제주

중요한 경계
  · 이 스크립트는 공고의 '제목·기관·접수기간·상세 URL' 같은 목록 메타데이터만 수집한다.
  · 자격 요건·제외 업종·가점·구비서류는 공고문 본문을 사람이 읽고 확인해야 하므로
    `data/grants.json`(수기 검증 데이터)을 자동으로 덮어쓰지 않는다.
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
# 시·도 표준화 버킷 & 기관 분류
# ---------------------------------------------------------------------------
REGION_BUCKETS = [
    "전국",
    "서울",
    "경기",
    "인천",
    "강원",
    "대전·세종·충청",
    "부산·울산·경남",
    "대구·경북",
    "광주·전라",
    "제주",
]
SCOPES = ["central", "local", "ccei"]
SCOPE_LABEL = {
    "central": "중앙부처",
    "local": "지자체·TP",
    "ccei": "창조경제혁신센터",
}

# 공식 시·도명 → 버킷
SIDO_FULL: dict[str, str] = {
    "서울특별시": "서울", "서울시": "서울",
    "부산광역시": "부산·울산·경남", "부산시": "부산·울산·경남",
    "울산광역시": "부산·울산·경남", "울산시": "부산·울산·경남",
    "경상남도": "부산·울산·경남",
    "대구광역시": "대구·경북", "대구시": "대구·경북",
    "경상북도": "대구·경북",
    "인천광역시": "인천", "인천시": "인천",
    "광주광역시": "광주·전라", "전라남도": "광주·전라",
    "전북특별자치도": "광주·전라", "전라북도": "광주·전라",
    "전남광주통합특별시": "광주·전라",
    "대전광역시": "대전·세종·충청", "대전시": "대전·세종·충청",
    "세종특별자치시": "대전·세종·충청", "세종시": "대전·세종·충청",
    "충청북도": "대전·세종·충청", "충청남도": "대전·세종·충청",
    "강원특별자치도": "강원", "강원도": "강원",
    "경기도": "경기",
    "제주특별자치도": "제주", "제주도": "제주",
}

# 짧은 시·도명(브래킷 접두 [경기] · 기관명 접두 등에 사용)
SIDO_SHORT: dict[str, str] = {
    "서울": "서울", "부산": "부산·울산·경남", "울산": "부산·울산·경남",
    "경남": "부산·울산·경남", "대구": "대구·경북", "경북": "대구·경북",
    "인천": "인천", "광주": "광주·전라", "전남": "광주·전라", "전북": "광주·전라",
    "대전": "대전·세종·충청", "세종": "대전·세종·충청",
    "충북": "대전·세종·충청", "충남": "대전·세종·충청",
    "강원": "강원", "경기": "경기", "제주": "제주",
}

# 지자체·권역 명칭(창경센터 지역명, 포항·빛가람 같은 권역 포함)
HINT_REGION: dict[str, str] = {
    "서울": "서울", "경기": "경기", "인천": "인천", "강원": "강원",
    "대전": "대전·세종·충청", "세종": "대전·세종·충청", "충북": "대전·세종·충청", "충남": "대전·세종·충청",
    "부산": "부산·울산·경남", "울산": "부산·울산·경남", "경남": "부산·울산·경남",
    "대구": "대구·경북", "경북": "대구·경북", "포항": "대구·경북",
    "광주": "광주·전라", "전남": "광주·전라", "전북": "광주·전라", "빛가람": "광주·전라",
    "제주": "제주",
}

# 기초자치단체(시·군·구) 이름 → 버킷. 도 단위 시·군과 주요 도시를 담는다.
CITY_REGION: dict[str, str] = {}


def _add_cities(bucket: str, names: str) -> None:
    for name in names.split():
        CITY_REGION[name] = bucket


_add_cities("경기", "수원 성남 용인 고양 화성 부천 남양주 안산 평택 안양 시흥 파주 의정부 김포 하남 오산 이천 안성 구리 포천 양주 여주 동두천 과천 가평 양평 연천")
_add_cities("강원", "춘천 원주 강릉 동해 태백 속초 삼척 홍천 횡성 영월 평창 정선 철원 화천 양구 인제 양양")
_add_cities("대전·세종·충청", "청주 충주 제천 보은 옥천 영동 증평 진천 괴산 음성 단양 천안 공주 보령 아산 서산 논산 계룡 당진 금산 부여 서천 청양 홍성 예산 태안")
_add_cities("광주·전라", "전주 군산 익산 정읍 남원 김제 완주 진안 무주 장수 임실 순창 고창 부안 목포 여수 순천 나주 광양 담양 곡성 구례 고흥 보성 화순 장흥 강진 해남 영암 무안 함평 영광 장성 완도 진도 신안")
_add_cities("대구·경북", "포항 경주 김천 안동 구미 영주 영천 상주 문경 경산 군위 의성 청송 영양 영덕 청도 고령 성주 칠곡 예천 봉화 울진 울릉")
_add_cities("부산·울산·경남", "창원 진주 통영 사천 김해 밀양 거제 양산 의령 함안 창녕 남해 하동 산청 함양 거창 합천")
_add_cities("제주", "서귀포")

# 서울 자치구·부산 주요 구(다른 광역시와 겹치지 않는 이름만)
CITY_REGION.update({
    **{g: "서울" for g in "종로구 용산구 성동구 광진구 동대문구 중랑구 성북구 강북구 도봉구 노원구 은평구 서대문구 마포구 양천구 구로구 금천구 영등포구 동작구 관악구 서초구 강남구 송파구 강동구".split()},
    **{g: "서울" for g in "종로 용산 성동 광진 동대문 중랑 성북 강북 도봉 노원 은평 서대문 마포 양천 구로 금천 영등포 동작 관악 서초 강남 송파 강동".split()},
    "기장군": "부산·울산·경남", "기장": "부산·울산·경남",
    "해운대구": "부산·울산·경남", "수영구": "부산·울산·경남", "사하구": "부산·울산·경남",
    "사상구": "부산·울산·경남", "부산진구": "부산·울산·경남", "동래구": "부산·울산·경남",
    "연제구": "부산·울산·경남", "금정구": "부산·울산·경남",
    "해운대": "부산·울산·경남", "수영": "부산·울산·경남", "사하": "부산·울산·경남",
    "사상": "부산·울산·경남", "부산진": "부산·울산·경남", "동래": "부산·울산·경남",
    "연제": "부산·울산·경남", "금정": "부산·울산·경남",
})

# 지역 기관 접두로 자주 쓰는 명칭(기관명 안에서 시·도명을 찾을 때)
REGION_TOKENS = list(SIDO_SHORT.keys())
# 창경센터 통합 표기에서 쓰는 센터명
CCEI_TOKENS = ("창조경제혁신센터", "창경센터", "CCEI", "ccei")

# 중앙부처·전국 단위 공공기관(지역 기관 분류에서 제외)
CENTRAL_ORG_TOKENS = (
    "중소벤처기업부", "창업진흥원", "중소벤처기업진흥공단", "중소기업기술정보진흥원",
    "한국데이터산업진흥원", "소상공인시장진흥공단", "한국무역협회", "KOTRA", "코트라",
    "한국벤처투자", "한국엔젤투자협회", "기술보증기금", "신용보증기금", "한국산업기술진흥원",
    "한국산업기술평가관리원", "정보통신산업진흥원", "한국콘텐츠진흥원", "연구개발특구진흥재단",
    "한국발명진흥회", "특허청", "조달청", "해양수산부", "산업통상자원부", "과학기술정보통신부",
    "고용노동부", "여성가족부", "환경부", "농림축산식품부", "국토교통부", "보건복지부",
    "교육부", "법무부", "외교부", "국방부", "문화체육관광부", "행정안전부", "식품의약품안전처",
    "산림청", "농촌진흥청", "기상청", "우주항공청", "방위사업청", "관세청", "국세청",
    "한국에너지기술평가원", "한국수자원공사", "한국전력공사", "한국가스공사", "한국철도공사",
    "한국중소벤처기업학회", "한국창업보육협회", "벤처기업협회", "한국경제인협회",
)

LOCAL_ORG_TOKENS = (
    "테크노파크", "TP", "창조경제혁신센터", "산학협력단", "대학교", "대학",
    "창업보육센터", "창업지원센터", "창업성장센터", "신용보증재단",
    "경제진흥원", "지역진흥원", "창업진흥재단", "지역본부", "스타트업허브",
)
LOCAL_SUFFIX_TOKENS = ("진흥원", "진흥재단", "문화원", "관광공사", "도시공사", "경제진흥원")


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


def _map_hint(text: str) -> str | None:
    text = (text or "").strip()
    if not text:
        return None
    if text in REGION_BUCKETS:
        return text
    if text in SIDO_FULL:
        return SIDO_FULL[text]
    if text in SIDO_SHORT:
        return SIDO_SHORT[text]
    if text in HINT_REGION:
        return HINT_REGION[text]
    for token, bucket in HINT_REGION.items():
        if token in text:
            return bucket
    return None


def _region_from_text(text: str, allow_short: bool = False) -> str | None:
    """공식 시·도명 → 시·군·구명 순으로 버킷을 찾는다."""
    if not text:
        return None
    # 긴 이름부터 매칭(전남광주통합특별시 > 광주광역시 > 광주)
    for name in sorted(SIDO_FULL, key=len, reverse=True):
        if name in text:
            return SIDO_FULL[name]
    for name in sorted(CITY_REGION, key=len, reverse=True):
        if name in text:
            return CITY_REGION[name]
        if name.endswith(("시", "군", "구")) and name[:-1] in text:
            # '수원시'처럼 시/군/구가 생략된 표기(예: 수원 출신)
            root = name[:-1]
            if len(root) >= 2 and root in text and name not in ("중구", "동구", "서구", "남구", "북구"):
                # 일반 단어 오탐을 줄이기 위해 '시/군/구'로 끝나는 도시만 허용
                if name.endswith("시"):
                    return CITY_REGION[name]
    if allow_short:
        for token in REGION_TOKENS:
            if token in text:
                return SIDO_SHORT[token]
    return None


SHORT_TITLE_RE = re.compile(
    r"(?:^|[\s\[\(【·,/-])("
    + "|".join(sorted((re.escape(t) for t in REGION_TOKENS), key=len, reverse=True))
    + r")(?=$|[\s\]\)】·,/-]|도(?:\s|$))"
)
TITLE_PREFIX_RE = re.compile(
    r"^(" + "|".join(sorted((re.escape(t) for t in REGION_TOKENS), key=len, reverse=True))
    + r")(?=창업|경제|혁신|테크노|스타트업|벤처|산업|문화|관광|바이오|디자인|콘텐츠|금융|로컬|청년|스마트|AI|농|수산|해양|환경|에너지)"
)


def extract_region(title: str = "", organization: str = "", hint: str = "") -> str:
    """공고의 지역을 시·도 표준화 버킷으로 추출한다.

    우선순위: 명시적 hint(창경센터 지역코드 등) → 제목의 `[지역]` 접두 →
    기관/제목의 공식 시·도명 → 기관/제목의 시·군·구·도시명 →
    제목 안의 짧은 지역명(경계 일치) → 기관명 안의 시·도 접두 → "전국".
    """
    mapped = _map_hint(hint)
    if mapped:
        return mapped

    bracket = re.match(r"^\s*[\[\(【]([^\]\)】]{1,12})[\]\)】]", title or "")
    if bracket:
        mapped = _map_hint(bracket.group(1).strip())
        if mapped:
            return mapped

    for text in (organization, title):
        found = _region_from_text(text or "", allow_short=False)
        if found:
            return found

    # 제목 안의 짧은 지역명(예: '전북 1기', '부산 지역') — 경계가 맞을 때만
    m = SHORT_TITLE_RE.search(title or "")
    if m:
        return SIDO_SHORT[m.group(1)]
    m = TITLE_PREFIX_RE.match((title or "").strip())
    if m:
        return SIDO_SHORT[m.group(1)]

    # 기관명 접두/내부의 짧은 시·도명(예: 부산경제진흥원, 경기대진테크노파크, 대구TP)
    org = organization or ""
    if org and not any(tok in org for tok in CENTRAL_ORG_TOKENS):
        found = _region_from_text(org, allow_short=True)
        if found:
            return found
    return "전국"


def classify_scope(
    title: str = "",
    organization: str = "",
    *,
    source: str | None = None,
    agency_type: str | None = None,
    ministry: str | None = None,
) -> str:
    """공고 기관을 central / local / ccei 로 분류한다."""
    org = (organization or "").strip()
    title = title or ""
    agency_type = (agency_type or "").strip()
    ministry = (ministry or "").strip()

    blob = f"{org} {title}"
    if source == "ccei" or any(tok in blob for tok in CCEI_TOKENS):
        return "ccei"

    # 중앙부처·전국 단위 기관이 먼저 명시되면 central
    if any(tok in org for tok in CENTRAL_ORG_TOKENS):
        return "central"
    if agency_type in ("중앙부처", "중앙행정기관"):
        return "central"

    # 지자체·지역 기관
    if agency_type in ("지자체", "기초자치단체", "광역자치단체", "지역기관", "공공"):
        if agency_type == "공공" and not any(tok in org for tok in LOCAL_ORG_TOKENS) and org:
            # K-Startup의 '공공' 표시는 창업진흥원 같은 중앙 공공기관도 포함한다.
            if _region_from_text(org, allow_short=True) or "대학" in org or "센터" in org:
                return "local"
            return "central"
        return "local"
    if agency_type in ("민간", "교육"):
        return "local"

    if ministry:
        if _region_from_text(ministry, allow_short=True):
            return "local"
        if any(tok in ministry for tok in CENTRAL_ORG_TOKENS) or ministry.endswith(("부", "청", "처", "위원회")):
            return "central"

    if re.search(r"(시|군|구|도)청$", org) or org.endswith(("특별시", "광역시", "특별자치도", "특별자치시", "도")):
        return "local"
    if org.endswith(("시", "군", "구")) and _region_from_text(org):
        return "local"
    if any(tok in org for tok in LOCAL_ORG_TOKENS):
        return "local"
    if any(tok in org for tok in LOCAL_SUFFIX_TOKENS):
        if _region_from_text(org, allow_short=True):
            return "local"
    if "지자체" in agency_type or "지역" in agency_type:
        return "local"

    # 소관부처가 시·도(예: 경기도)인 경우
    if ministry and _region_from_text(ministry):
        return "local"

    return "central"


def tag_item(item: dict[str, Any]) -> dict[str, Any]:
    """공고 항목에 scope / region 태그를 붙여 반환한다(원본은 복사)."""
    item = dict(item)
    hint = item.get("region_hint") or item.get("region_raw") or ""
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
        )
    item["scope"] = scope
    item["scope_label"] = SCOPE_LABEL[scope]
    item["region"] = region
    return item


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
        out.append({
            "source": "ccei",
            "id": seq,
            "title": title,
            "organization": f"{center}창조경제혁신센터" if center else "창조경제혁신센터",
            "agency_type": "창조경제혁신센터",
            "category": str(row.get("SUPPORT_NM") or "").strip(),
            "starts_on": to_iso(row.get("C_SDATE")),
            "ends_on": to_iso(row.get("C_EDATE")),
            "registered_on": to_iso(row.get("REG_DATE") or row.get("MOD_DATE")),
            "target": str(row.get("ELIGIBILITY") or "").strip(),
            "excluded": "",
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
# 정규화 · 매칭
# ---------------------------------------------------------------------------
def normalize(items: Iterable[dict[str, Any]], today: str | None = None, include_expired: bool = False) -> list[dict[str, Any]]:
    seen: set[str] = set()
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
        key = (item.get("source", ""), item.get("id") or title)
        if key in seen:
            continue
        seen.add(key)
        item = tag_item(item)
        ends = item.get("ends_on")
        if ends and ends < today and not include_expired:
            continue
        if ends and not item.get("is_open"):
            item["is_open"] = "Y" if ends >= today else "N"
        item["fetched_at"] = fetched
        item["content_hash"] = digest(item)
        result.append(item)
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
    scope_counts = {scope: sum(1 for it in items if it.get("scope") == scope) for scope in SCOPES}
    region_counts: dict[str, int] = {}
    for it in items:
        region_counts[it["region"]] = region_counts.get(it["region"], 0) + 1

    payload = {
        "generated_at": now_utc(),
        "sources": used_sources,
        "note": (
            "목록 메타데이터만 수집합니다(제목·기관·접수기간·원문 URL·scope/region 자동 태그). "
            "자격·서류·가점은 공고문 본문에서 확인하세요."
        ),
        "count": len(items),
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
