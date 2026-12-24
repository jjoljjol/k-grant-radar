#!/usr/bin/env python3
"""K-Grant Radar 데이터 검증기.

사용:
    python3 scripts/validate_data.py [data/grants.json]

검사 항목
  1. JSON 문법
  2. 필수 필드와 타입
  3. id 중복, 문서 참조 무결성, related 참조 무결성
  4. 날짜 형식과 접수기간 순서
  5. 상태(status)별 필수 값 (open → deadline, expected → nextWindow)
  6. 가점 합계(maxPoints)와 항목 점수 정합성
  7. 태그/키워드 비어있음, 출처 URL 형식
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
from pathlib import Path

STATUSES = {"open", "closed", "expected", "rolling"}
CATEGORIES = {"창업사업화", "R&D", "투자연계 R&D", "수출", "바우처", "융자", "제조혁신", "성장지원"}
AGES = {"pre", "lt3", "lt7", "gte7"}
COMPANY_TYPES = {"pre", "sole", "corp"}
LIVE_SCOPES = {"central", "local", "ccei", "private"}
LIVE_REGIONS = {
    "전국", "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
    "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
}
DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?([+-]\d{2}:\d{2}|Z)?)?$")

errors: list[str] = []
warnings: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)


def warn(msg: str) -> None:
    warnings.append(msg)


def parse_date(value: str) -> datetime:
    text = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        # 공고 마감시각은 한국시간 기준으로 해석한다
        parsed = parsed.replace(tzinfo=KST)
    return parsed


def require(obj: dict, key: str, where: str, types=(str,)):
    if key not in obj:
        err(f"{where}: '{key}' 누락")
        return None
    if not isinstance(obj[key], types):
        err(f"{where}: '{key}' 타입이 {types}가 아님 ({type(obj[key]).__name__})")
        return None
    return obj[key]


def validate(path: Path) -> None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        err(f"JSON 문법 오류: {exc}")
        return

    if not isinstance(data, dict):
        err("최상위는 객체여야 합니다")
        return

    meta = data.get("meta")
    if not isinstance(meta, dict):
        err("meta 누락")
    else:
        for key in ("title", "version", "checkedAt", "note", "disclaimer"):
            require(meta, key, "meta")

    stages = data.get("stages")
    if not isinstance(stages, list) or not stages:
        err("stages 누락")
    else:
        ids = [s.get("id") for s in stages if isinstance(s, dict)]
        if set(ids) != AGES:
            err(f"stages id가 {sorted(AGES)}와 다름: {sorted(ids)}")

    pipeline = data.get("pipeline")
    if not isinstance(pipeline, dict) or not isinstance(pipeline.get("rules"), list):
        err("pipeline.rules 누락")
    elif not pipeline["rules"]:
        err("pipeline.rules가 비어 있음")

    # 2027년 통합공고 8대 분류(선택 필드) — 정의가 있으면 이름이 8개인지, 사업별 태그가 정의 안에 있는지 확인
    tracks = data.get("policyTracks")
    track_names: set[str] = set()
    if tracks is not None:
        names = tracks.get("names") if isinstance(tracks, dict) else None
        if not isinstance(names, list) or len(names) != 8:
            err("policyTracks.names는 8개 목록이어야 함")
        else:
            track_names = {str(n) for n in names}

    docs = data.get("documents")
    doc_ids: set[str] = set()
    if not isinstance(docs, list) or not docs:
        err("documents 누락")
        docs = []
    for i, doc in enumerate(docs):
        where = f"documents[{i}]"
        if not isinstance(doc, dict):
            err(f"{where}: 객체가 아님")
            continue
        for key in ("id", "name", "where", "validity"):
            require(doc, key, where)
        did = doc.get("id")
        if did in doc_ids:
            err(f"{where}: 문서 id 중복 '{did}'")
        if isinstance(did, str):
            doc_ids.add(did)
        url = doc.get("url")
        if url and not str(url).startswith("https://"):
            err(f"{where}: url은 https여야 함 ({url})")

    grants = data.get("grants")
    if not isinstance(grants, list) or not grants:
        err("grants 누락")
        return

    seen: set[str] = set()
    ids = [g.get("id") for g in grants if isinstance(g, dict)]

    for i, grant in enumerate(grants):
        where = f"grants[{i}]"
        if not isinstance(grant, dict):
            err(f"{where}: 객체가 아님")
            continue
        gid = grant.get("id")
        where = f"grants[{i}]({gid})"
        for key in ("id", "name", "agency", "ministry", "category", "summary", "support", "cycle", "rules", "documents", "keywords", "sources"):
            if key not in grant:
                err(f"{where}: '{key}' 누락")
        if not isinstance(gid, str) or not gid:
            err(f"{where}: id가 비어 있음")
            continue
        if gid in seen:
            err(f"{where}: grant id 중복")
        seen.add(gid)

        if grant.get("category") not in CATEGORIES:
            warn(f"{where}: 알 수 없는 category '{grant.get('category')}'")

        ptrack = grant.get("policyTrack")
        if ptrack is not None:
            if not isinstance(ptrack, str) or not ptrack.strip():
                err(f"{where}: policyTrack이 빈 값임")
            elif track_names and ptrack not in track_names:
                err(f"{where}: policyTrack '{ptrack}'이 8대 분류에 없음")

        summary = grant.get("summary", "")
        if isinstance(summary, str) and len(summary) < 20:
            warn(f"{where}: summary가 너무 짧음")

        support = grant.get("support")
        if isinstance(support, dict):
            for key in ("type", "amount", "detail"):
                require(support, key, f"{where}.support")
        else:
            err(f"{where}.support: 객체가 아님")

        cycle = grant.get("cycle")
        if isinstance(cycle, dict):
            status = cycle.get("status")
            if status not in STATUSES:
                err(f"{where}.cycle: 알 수 없는 status '{status}'")
            for key in ("label", "basis"):
                require(cycle, key, f"{where}.cycle")
            deadline = cycle.get("deadline")
            open_date = cycle.get("openDate")
            if deadline is not None:
                if not isinstance(deadline, str) or not DATE_RE.match(deadline):
                    err(f"{where}.cycle.deadline 형식 오류: {deadline}")
            if open_date is not None:
                if not isinstance(open_date, str) or not DATE_RE.match(open_date):
                    err(f"{where}.cycle.openDate 형식 오류: {open_date}")
            if deadline and open_date and DATE_RE.match(str(deadline)) and DATE_RE.match(str(open_date)):
                try:
                    if parse_date(str(open_date)) >= parse_date(str(deadline)):
                        err(f"{where}.cycle: openDate가 deadline보다 늦거나 같음")
                except ValueError as exc:
                    err(f"{where}.cycle: 날짜 해석 실패 {exc}")
            if status == "open" and not deadline:
                err(f"{where}.cycle: status=open인데 deadline이 없음")
            if status == "open" and deadline:
                try:
                    if parse_date(str(deadline)).date() < datetime(2026, 12, 9).date():
                        warn(f"{where}.cycle: open인데 마감일이 과거({deadline})")
                except ValueError:
                    pass
            if status == "expected" and not cycle.get("nextWindow"):
                err(f"{where}.cycle: status=expected인데 nextWindow가 없음")
        else:
            err(f"{where}.cycle: 객체가 아님")

        rules = grant.get("rules")
        if isinstance(rules, dict):
            ages = rules.get("age")
            if not isinstance(ages, list) or not ages:
                err(f"{where}.rules.age 누락")
            else:
                unknown = set(ages) - AGES
                if unknown:
                    err(f"{where}.rules.age 알 수 없는 값: {unknown}")
            ctypes = rules.get("companyTypes")
            if ctypes is not None:
                if not isinstance(ctypes, list) or set(ctypes) - COMPANY_TYPES:
                    err(f"{where}.rules.companyTypes 값 오류: {ctypes}")
            if rules.get("region") not in {"any", "noncapital"}:
                err(f"{where}.rules.region 값 오류: {rules.get('region')}")
            rev = rules.get("revenueMaxEok")
            if rev is not None and not isinstance(rev, (int, float)):
                err(f"{where}.rules.revenueMaxEok 숫자가 아님")
            if not isinstance(rules.get("conditional", []), list):
                err(f"{where}.rules.conditional은 리스트여야 함")
        else:
            err(f"{where}.rules: 객체가 아님")

        if not isinstance(grant.get("exclusions"), list):
            err(f"{where}: exclusions는 리스트여야 함")

        gdocs = grant.get("documents")
        if not isinstance(gdocs, list) or not gdocs:
            err(f"{where}: documents 비어 있음")
        else:
            for d in gdocs:
                if d not in doc_ids:
                    err(f"{where}: 참조 문서 '{d}'가 documents에 없음")
            if len(set(gdocs)) != len(gdocs):
                err(f"{where}: documents 중복")

        kws = grant.get("keywords")
        if not isinstance(kws, list) or len(kws) < 3:
            err(f"{where}: keywords는 3개 이상이어야 함")
        else:
            for kw in kws:
                if not isinstance(kw, str) or not kw.strip():
                    err(f"{where}: 빈 keyword")

        points = grant.get("points")
        if not isinstance(points, list):
            err(f"{where}: points는 리스트여야 함")
        else:
            numeric = [p for p in points if isinstance(p, dict) and isinstance(p.get("score"), (int, float))]
            for p in points:
                if not isinstance(p, dict) or not p.get("id") or not p.get("label"):
                    err(f"{where}: points 항목 형식 오류")
            max_points = grant.get("maxPoints")
            if max_points is not None:
                if not isinstance(max_points, (int, float)):
                    err(f"{where}: maxPoints 숫자가 아님")
                elif numeric:
                    total = sum(p["score"] for p in numeric)
                    if total < max_points:
                        err(f"{where}: 가점 합계({total})가 maxPoints({max_points})보다 작음")
                    if points and max_points <= 0:
                        err(f"{where}: maxPoints가 0 이하")
            pids = [p.get("id") for p in points if isinstance(p, dict)]
            if len(set(pids)) != len(pids):
                err(f"{where}: points id 중복")

        sources = grant.get("sources")
        if not isinstance(sources, list) or not sources:
            err(f"{where}: sources 비어 있음")
        else:
            for s in sources:
                if not isinstance(s, dict) or not s.get("title") or not s.get("url"):
                    err(f"{where}: source 형식 오류")
                elif not str(s["url"]).startswith("https://"):
                    err(f"{where}: source url은 https여야 함 ({s['url']})")

        related = grant.get("related", [])
        if not isinstance(related, list):
            err(f"{where}: related는 리스트여야 함")
        elif related:
            for rid in related:
                if rid not in ids:
                    err(f"{where}: related '{rid}'가 grants에 없음")

    # 교차 검증: 2026/2027 '접수중' 상태가 두 건 이상인지, 마감임박 항목이 있는지
    open_now = [g["id"] for g in grants if isinstance(g, dict) and g.get("cycle", {}).get("status") in {"open", "rolling"}]
    if not open_now:
        warn("현재 접수중(open/rolling)인 사업이 없습니다")
    print(f"검사한 사업: {len(grants)}건 · 문서: {len(docs)}건 · 접수중/상시: {len(open_now)}건")
    if open_now:
        print("  접수중: " + ", ".join(open_now))


def validate_live(path: Path) -> None:
    """실시간 공고 데이터(data/live_announcements.json) 검증."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        err(f"live: 파일을 읽지 못했습니다: {exc}")
        return
    if not isinstance(data, dict):
        err("live: 최상위는 객체여야 합니다")
        return
    for key in ("generated_at", "sources", "note", "count", "items"):
        if key not in data:
            err(f"live: '{key}' 누락")
    sources = data.get("sources")
    if not isinstance(sources, list) or not sources:
        err("live.sources 누락")
    items = data.get("items")
    if not isinstance(items, list):
        err("live.items 누락")
        return
    if data.get("count") != len(items):
        err(f"live.count({data.get('count')})가 items 수({len(items)})와 다름")
    seen_ids: set[str] = set()
    seen_title_keys: dict[str, str] = {}
    scope_counts: dict[str, int] = {}
    for i, item in enumerate(items):
        where = f"live.items[{i}]"
        if not isinstance(item, dict):
            err(f"{where}: 객체가 아님")
            continue
        for key in ("source", "title", "organization", "url", "scope", "region", "content_hash"):
            if key not in item or not isinstance(item.get(key), str) or not item.get(key).strip():
                err(f"{where}: '{key}' 누락 또는 빈 값")
        title = item.get("title") or ""
        if len(title) < 4:
            err(f"{where}: title이 너무 짧음")
        if item.get("scope") not in LIVE_SCOPES:
            err(f"{where}: scope 값 오류 '{item.get('scope')}'")
        else:
            scope_counts[item["scope"]] = scope_counts.get(item["scope"], 0) + 1
        if item.get("region") not in LIVE_REGIONS:
            err(f"{where}: region 값 오류 '{item.get('region')}'")
        url = item.get("url") or ""
        if not url.startswith("https://"):
            err(f"{where}: url은 https여야 함 ({url})")
        for dk in ("starts_on", "ends_on"):
            val = item.get(dk)
            if val is not None and (not isinstance(val, str) or not DATE_ONLY_RE.match(val)):
                err(f"{where}.{dk} 날짜 형식 오류: {val}")
        for sk in ("target", "excluded", "support"):
            val = item.get(sk)
            if val is not None and not isinstance(val, str):
                err(f"{where}.{sk}는 문자열이어야 함")
        s, e = item.get("starts_on"), item.get("ends_on")
        if isinstance(s, str) and isinstance(e, str) and DATE_ONLY_RE.match(s) and DATE_ONLY_RE.match(e) and s > e:
            err(f"{where}: starts_on({s})이 ends_on({e})보다 늦음")
        dedupe = f"{item.get('source')}|{item.get('id') or title}"
        if dedupe in seen_ids:
            err(f"{where}: 중복 항목 {dedupe}")
        seen_ids.add(dedupe)
        # 정규화 제목(+지역) 기준 중복 공고가 남아 있지 않은지 확인한다
        norm_title = re.sub(r"^\s*[\[\(【][^\]\)】]{1,30}[\]\)】]\s*", "", title.lower())
        norm_title = re.sub(r"[^0-9a-z가-힣]+", "", norm_title)
        tkey = f"{norm_title}|{item.get('region') or '전국'}"
        if norm_title and tkey in seen_title_keys:
            err(f"{where}: 정규화 제목 중복 공고 ({seen_title_keys[tkey]} ↔ {title})")
        seen_title_keys[tkey] = title
    print(f"검사한 실시간 공고: {len(items)}건 · " + ", ".join(f"{k}={v}" for k, v in sorted(scope_counts.items())))


def main(argv: list[str]) -> int:
    if len(argv) > 1:
        path = Path(argv[1])
        if not path.exists():
            print(f"파일이 없습니다: {path}")
            return 2
        try:
            head = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            head = {}
        if isinstance(head, dict) and "items" in head and "grants" not in head:
            validate_live(path)
        else:
            validate(path)
    else:
        base = Path(__file__).resolve().parent.parent / "data"
        validate(base / "grants.json")
        live = base / "live_announcements.json"
        if live.exists():
            validate_live(live)
        else:
            warn("data/live_announcements.json 이 없습니다 (수집기를 실행해 생성하세요)")
    for w in warnings:
        print(f"[warn] {w}")
    for e in errors:
        print(f"[error] {e}")
    if errors:
        print(f"\n실패: 오류 {len(errors)}건, 경고 {len(warnings)}건")
        return 1
    print(f"\n통과: 경고 {len(warnings)}건")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
