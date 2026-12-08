# K-Grant Radar

**Scan Korean government startup grants with your own profile — eligibility, duplicate-funding limits, bonus points, and required documents in one screen.**

A static, serverless PWA. No login, no backend, no tracking. Everything you enter stays in your browser's `localStorage`.

> ⚠️ This is an unofficial information tool. It does **not** write business plans or submit applications. The official notice (공고문) always takes precedence over what this app shows.

---

## What it does

| | |
|---|---|
| **1-second eligibility read** | Enter business age, region, company type, revenue band, headcount, and certifications → each grant gets a badge: `지원 가능` / `조건부 확인` / `중복 주의` / `제외·대상 아님`, with the reasons behind it. |
| **Radar scan UI** | An interactive radar (SVG sweep) plots each grant. The better the fit and the closer the deadline, the nearer the center. Tap a blip to jump to its card. Watch-keywords and bookmarks reshape the scan. |
| **Bonus-point calculator** | Check the grant's real bonus items (e.g. CES award, climate-tech, special region) and see your expected score, capped at the notice's limit. Items without a published score are shown as `점수 미확인` instead of being guessed. |
| **Document checklist with D-Day** | Every grant lists its required documents with the issuing office (홈택스, 정부24, 중소기업현황정보시스템, …) and validity period. Tick them off; progress is saved. |
| **Annual pipeline & duplicate warnings** | Shows the 예비 → 초기 → 도약 track, the "one startup-commercialization grant per year" rule, the 3-time cap, and voucher limits. |
| **PWA** | Installable, offline-capable (`sw.js`), light/dark themes, mobile-first. AdSense-enabled. |

## Covered programs (14, checked 2026-12-09)

예비창업패키지 · 초기창업패키지(일반형) · 창업도약패키지(일반형) · 창업중심대학(지역기반) ·
재도전성공패키지 · 청년창업사관학교 · 디딤돌 R&D(창업성장기술개발) · TIPS ·
수출바우처(수출지원기반활용) · 데이터바우처 · 중소기업 혁신바우처 · 소상공인 정책자금 ·
2027년 스마트공장 구축지원 · 2027년 신성장 분야 혁신기업 육성

Data lives in [`data/grants.json`](data/grants.json). Each record carries its own `sources[]` with links to the original notice, the notice number, and the 2026 schedule used to estimate next year's window.

## Honest data rules

- Eligibility, exclusions, bonus items and documents are transcribed from **2026 notices and official agency pages** — not invented.
- Where a fact could not be verified, the app says so (`점수 미확인`, `공고 대기`, `예상`) instead of filling it in.
- 2027 items marked `접수중` are actual open notices (e.g. 2027 스마트공장, 12.07–01.06).
- Amounts and dates change every year. The `checkedAt` date is shown in the UI.

## Run locally

```bash
python3 -m http.server 8000
# open http://localhost:8000
```

`file://` won't work because the app fetches `data/grants.json`.

## Validate & test

```bash
python3 scripts/validate_data.py     # schema, references, dates, point caps
python3 -m unittest discover -s tests -v
```

`tests/test_unit.py` covers both the data file and the real browser logic
(`assets/core.js` is executed in headless Chromium through Playwright, so the tests run the same code the app runs).

## Refresh announcements (OpenAPI)

```bash
export DATA_GO_KR_KEY='...'   # data.go.kr — K-Startup announcement API
export BIZINFO_KEY='...'      # bizinfo.go.kr — SME support notices (optional)
python3 scripts/fetch_grants.py --match
```

This writes `data/live_announcements.json` (listing metadata only) and prints candidate matches against the curated grants. **The curated `grants.json` is never overwritten automatically** — eligibility text and documents must be read from the notice itself.

### Daily sync on GitHub Actions

`.github/workflows/` pushes may be rejected because the GitHub App lacks the `workflows` permission. Copy the ready-made example yourself:

```bash
mkdir -p .github/workflows
cp docs/sync-workflow.yml .github/workflows/sync-grants.yml
```

Then add `DATA_GO_KR_KEY` (and optionally `BIZINFO_KEY`) under **Settings → Secrets and variables → Actions**.

## Deploy (GitHub Pages)

1. Push to `main`.
2. Repository **Settings → Pages** → *Build and deployment* → **Deploy from a branch** → `main` / `/ (root)` → Save.
3. Live at <https://jjoljjol.github.io/k-grant-radar/>.

Pages is not enabled by the automation; it is a one-click step in the repository settings.

## Project layout

```
index.html              main app (radar, profile, cards)
guide.html              how the badges, points and documents work
privacy.html · terms.html
assets/core.js          pure logic: eligibility, points, score, radar layout
assets/app.js           rendering, storage, interactions
assets/app.css          dark console / light paper themes
data/grants.json        curated, sourced grant data (14 programs, 19 documents)
scripts/validate_data.py
scripts/fetch_grants.py
scripts/make_icons.py
tests/test_unit.py
docs/sync-workflow.yml
manifest.webmanifest · sw.js · icons/ · sitemap.xml · robots.txt
```

## Data model (short)

```jsonc
{
  "id": "early-startup-package",
  "name": "초기창업패키지 (일반형)",
  "rules": { "age": ["lt3"], "companyTypes": ["sole","corp"], "maxGrantHistory": 3,
             "blocksConcurrent": true, "excludesTaxDelinquent": true, "conditional": ["…"] },
  "cycle": { "status": "closed", "deadline": "2026-02-13T16:00:00+09:00",
             "nextWindow": "2027년 1월 공고·2월 접수 예상", "basis": "중기부 공고 제2026-38호" },
  "points": [{ "id": "ces-innovation", "label": "…", "score": 2 }],
  "maxPoints": 3,
  "documents": ["business-plan", "startup-confirm"],
  "sources": [{ "title": "…", "url": "https://…" }]
}
```

## License

MIT © 2026 jjoljjol · brand **AIorSI** · <https://github.com/jjoljjol>

---

## 한국어 요약

정부·창업지원사업 14개를 **내 조건(업력·지역·형태·매출·고용·인증)으로 판독**해
지원 가능/조건부/중복 주의/대상 아님을 배지로 보여 주고, 가점 계산과 **구비서류 발급처·유효기간 체크리스트**를
제공하는 정적 PWA입니다. 서버가 없고 로그인도 없으며, 입력값은 브라우저 localStorage에만 저장됩니다.

- 사업계획서 작성 대행은 하지 않습니다. 자격·서류·일정 확인만 합니다.
- 모든 수치는 2026년 공고문 기준이며, 카드마다 원문 출처 링크와 확인일이 붙어 있습니다.
- 실행: `python3 -m http.server 8000` → <http://localhost:8000>
- 검증: `python3 scripts/validate_data.py`, `python3 -m unittest discover -s tests -v`
