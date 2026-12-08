#!/usr/bin/env python3
"""K-Grant Radar — 공고 자동 수집기.

공공데이터포털·기업마당 OpenAPI에서 **현재 모집 중인 공고 목록**을 받아
`data/live_announcements.json`으로 저장한다.

중요한 경계
  · 이 스크립트는 공고의 '제목·기관·접수기간·상세 URL' 같은 목록 메타데이터만 수집한다.
  · 자격 요건·제외 업종·가점·구비서류는 공고문 본문을 사람이 읽고 확인해야 하므로
    `data/grants.json`(수기 검증 데이터)을 자동으로 덮어쓰지 않는다.
  · `--match`를 주면 수집한 공고 중 수록 사업과 이름이 비슷한 항목을 찾아
    '접수 상태 갱신 후보'로 출력한다. 반영은 사람이 검토한 뒤 커밋한다.

사용 예
  export DATA_GO_KR_KEY='...'      # 공공데이터포털 일반 인증키
  export BIZINFO_KEY='...'         # 기업마당 인증키(선택)
  python3 scripts/fetch_grants.py --match
  python3 scripts/fetch_grants.py --source kstartup --pages 3 --out data/live_announcements.json

키가 없으면 수집을 건너뛰고 안내만 출력한다(오류 아님).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "data" / "live_announcements.json"
CURATED = ROOT / "data" / "grants.json"

KSTARTUP_URL = "https://apis.data.go.kr/B552735/kisedKstartupService01/getAnnouncementInformation01"
BIZINFO_URL = "https://www.bizinfo.go.kr/uss/rss/bizinfoApi.do"
USER_AGENT = "k-grant-radar/1.0 (+https://github.com/jjoljjol/k-grant-radar)"

DATE8 = re.compile(r"(\d{4})[.\-/]?(\d{2})[.\-/]?(\d{2})")


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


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


def http_json(url: str, params: dict[str, Any], timeout: int = 25) -> Any:
    query = urllib.parse.urlencode(params, safe="[]:")
    request = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"JSON이 아닌 응답입니다(앞부분): {text[:160]!r}") from exc


def digest(item: dict[str, Any]) -> str:
    keys = ("title", "organization", "starts_on", "ends_on", "url")
    payload = "|".join(str(item.get(k) or "") for k in keys)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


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
                "starts_on": to_iso(row.get("pbanc_rcpt_bgng_dt")),
                "ends_on": to_iso(row.get("pbanc_rcpt_end_dt")),
                "target": str(row.get("aply_trgt_ctnt") or "").strip(),
                "excluded": str(row.get("aply_excl_trgt_ctnt") or "").strip(),
                "region": str(row.get("supt_regin") or "").strip(),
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
            "starts_on": to_iso(row.get("reqstBeginDe")),
            "ends_on": to_iso(row.get("reqstEndDe")),
            "target": str(row.get("trgetNm") or "").strip(),
            "excluded": "",
            "region": "",
            "url": str(row.get("pblancUrl") or "").strip(),
            "is_open": None,
        })
    return out


def normalize(items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    fetched = now_utc()
    for item in items:
        title = (item.get("title") or "").strip()
        if not title:
            continue
        key = (item.get("source", ""), item.get("id") or title)
        if key in seen:
            continue
        seen.add(key)
        item = dict(item)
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
    parser.add_argument("--source", choices=["all", "kstartup", "bizinfo"], default="all")
    parser.add_argument("--pages", type=int, default=3, help="K-Startup 페이지 수(기본 3)")
    parser.add_argument("--per-page", type=int, default=100)
    parser.add_argument("--count", type=int, default=100, help="기업마당 수집 건수")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--match", action="store_true", help="수록 사업과 유사한 공고를 찾아 출력")
    parser.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않음")
    args = parser.parse_args(argv[1:])

    kstartup_key = os.environ.get("DATA_GO_KR_KEY") or os.environ.get("KSTARTUP_SERVICE_KEY")
    bizinfo_key = os.environ.get("BIZINFO_KEY")

    collected: list[dict[str, Any]] = []
    used_sources: list[str] = []

    if args.source in ("all", "kstartup"):
        if kstartup_key:
            print("· K-Startup 공고 수집 중…")
            rows = fetch_kstartup(kstartup_key, args.pages, args.per_page, only_open=True)
            print(f"  → {len(rows)}건")
            collected.extend(rows)
            used_sources.append("k-startup")
        else:
            print("· DATA_GO_KR_KEY 가 없어 K-Startup 수집을 건너뜁니다.")

    if args.source in ("all", "bizinfo"):
        if bizinfo_key:
            print("· 기업마당 공고 수집 중…")
            rows = fetch_bizinfo(bizinfo_key, args.count)
            print(f"  → {len(rows)}건")
            collected.extend(rows)
            used_sources.append("bizinfo")
        else:
            print("· BIZINFO_KEY 가 없어 기업마당 수집을 건너뜁니다.")

    if not collected:
        print("\n수집된 공고가 없습니다. 공고문 본문·자격 요건은 OpenAPI에 없으므로,")
        print("공고 원문을 확인해 data/grants.json을 갱신하세요.")
        return 0

    items = normalize(collected)
    payload = {
        "generated_at": now_utc(),
        "sources": used_sources,
        "note": "목록 메타데이터만 수집합니다. 자격·서류·가점은 공고문 본문에서 확인하세요.",
        "count": len(items),
        "items": items,
    }

    if args.dry_run:
        print(f"\n(dry-run) {len(items)}건 — 파일을 쓰지 않았습니다.")
    else:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\n저장: {out} ({len(items)}건)")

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
