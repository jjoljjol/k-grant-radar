/*!
 * K-Grant Radar — core.js
 * 자격 판독 · 가점 계산 · 레이더 배치를 담당하는 순수 로직.
 * DOM에 의존하지 않아 브라우저와 테스트(node 없이 playwright)에서 같은 코드를 쓴다.
 * (c) 2026 jjoljjol <jjoljjol@users.noreply.github.com> · MIT
 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  root.KGR = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  var STAGE_LABEL = {
    pre: '예비창업',
    lt3: '창업 3년 이내',
    lt7: '창업 3년 초과 7년 이내',
    gte7: '창업 7년 초과'
  };

  /* 매출 구간: [하한, 상한) 단위 억원 */
  var REVENUE = [
    { id: 'none', label: '매출 없음(예비)', lo: 0, hi: 0 },
    { id: 'lt1', label: '1억 미만', lo: 0, hi: 1 },
    { id: 'lt3', label: '1~3억', lo: 1, hi: 3 },
    { id: 'lt10', label: '3~10억', lo: 3, hi: 10 },
    { id: 'lt20', label: '10~20억', lo: 10, hi: 20 },
    { id: 'lt50', label: '20~50억', lo: 20, hi: 50 },
    { id: 'lt140', label: '50~140억', lo: 50, hi: 140 },
    { id: 'gte140', label: '140억 이상', lo: 140, hi: Infinity }
  ];

  var EMPLOYEES = [
    { id: 'none', label: '0명(대표만)' },
    { id: 's1', label: '1~4명' },
    { id: 's5', label: '5~9명' },
    { id: 's10', label: '10~49명' },
    { id: 's50', label: '50명 이상' }
  ];

  var AGE_IDS = ['pre', 'lt3', 'lt7', 'gte7'];
  var COMPANY_TYPES = ['pre', 'sole', 'corp'];

  /* 지자체·창경 실시간 공고의 시·도 버킷 — 17개 시·도 개별 + 전국 */
  var REGION_BUCKETS = ['전국', '서울', '부산', '대구', '인천', '광주', '대전', '울산', '세종', '경기', '강원', '충북', '충남', '전북', '전남', '경북', '경남', '제주'];
  var CAPITAL_REGIONS = ['서울', '경기', '인천'];
  var SCOPE_LABEL = { central: '중앙부처', local: '지자체·TP', ccei: '창조경제혁신센터', private: '대학·민간' };

  /* 기본(적합도) 정렬·레이더에서 최상단 1순위로 고정하는 핵심 공고 */
  var TOP_GRANT_ID = 'modoo-startup';

  /* ---------------- 쓰기 브리지(중립 허브) 설정 ---------------- */

  var RADAR_URL = 'https://jjoljjol.github.io/k-grant-radar/';

  /**
   * 외부 작성 도우미 파트너 목록(데이터 기반).
   * - 서비스가 늘어나면 이 배열에 항목 하나만 추가하면 UI 버튼·UTM 링크·브랜드 색이 자동 반영된다.
   * - brandColor/brandStrong/brandText/brandSoft는 각 서비스 사이트의 실제 CSS에서 확인한 고유 브랜드 색이다.
   *   (webiz.im: --primary #1a6fe1 / --primary-strong #0c65d7 / --blue-50 #e8f3ff,
   *    docshunt.ai: --color-primary #1e6df6 / CTA border #2365d1 / #eaf3ff,
   *    gendoc.ai: --primary #2563EB / --primary-hover #1D4ED8 / --primary-tint #EFF6FF)
   * - deepLinkTemplate은 파트너가 공고 딥링크를 지원할 때 사용한다. 예: 'https://partner.example/write?grant={grant}'.
   *   null이면 파트너 기본 URL에 UTM·grant 파라미터만 붙인다.
   */
  var WRITE_BRIDGE_PARTNERS = [
    {
      id: 'webiz',
      name: '위비즈',
      host: 'webiz.im',
      url: 'https://webiz.im/',
      utmCampaign: 'write_bridge',
      badge: '협업 중',
      description: '정부지원사업 작성·제출 전 점검 도우미',
      brandColor: '#1a6fe1',
      brandStrong: '#0c65d7',
      brandText: '#ffffff',
      brandSoft: '#e8f3ff',
      deepLinkTemplate: null
    },
    {
      id: 'docshunt',
      name: '독스헌트 (DocsHunt)',
      host: 'docshunt.ai',
      url: 'https://docshunt.ai/',
      utmCampaign: 'write_bridge',
      badge: '외부 서비스',
      description: '모두의 창업 AI 솔루션 공급기업 · HWP/HWPX 공식 양식 지원',
      brandColor: '#1e6df6',
      brandStrong: '#2365d1',
      brandText: '#ffffff',
      brandSoft: '#eaf3ff',
      deepLinkTemplate: null
    },
    {
      id: 'gendoc',
      name: 'genDOC',
      host: 'gendoc.ai',
      url: 'https://gendoc.ai/',
      utmCampaign: 'write_bridge',
      badge: '외부 서비스',
      description: '모두의 창업 1·2기 연속 공급기업 · HWP 양식·AI 검토',
      brandColor: '#2563eb',
      brandStrong: '#1d4ed8',
      brandText: '#ffffff',
      brandSoft: '#eff6ff',
      deepLinkTemplate: null
    }
  ];

  /* 매칭 포인트(레이더 관점) 한 줄 힌트용 문장 */
  var CATEGORY_ANGLE = {
    '창업사업화': '사업화 자금·발표평가형 — 문제·MVP·매출 계획을 먼저 보여 주세요.',
    'R&D': '연구개발계획서·기술성 평가 — 핵심 기술의 차별성과 1년 로드맵이 먼저입니다.',
    '투자연계 R&D': '운영사 추천·투자 연계가 전제 — TIPS 운영사와 먼저 접점을 만드세요.',
    '수출': '수출 바우처 사용처(전시·인증·물류)와 목표 시장을 숫자로 적어 두세요.',
    '바우처': '필요한 서비스 범위와 견적을 먼저 정하면 심사가 쉬워집니다.',
    '융자': '경영·재무 요건 중심 — 매출·신용·담보 상태를 먼저 점검하세요.',
    '제조혁신': '스마트공장 구축 계획과 제조 현장 조건(업력·매출·기존 수혜)을 확인하세요.',
    '성장지원': '성장 단계 기업 — 사업화·R&D·해외진출 중 내 강점 영역을 고르세요.'
  };
  var STAGE_ANGLE = {
    pre: '예비창업 단계 — 아이디어·팀·실행력을 먼저 봅니다.',
    lt3: '창업 3년 이내 — 매출·고객·성장 지표를 숫자로 제시하세요.',
    lt7: '창업 3~7년 — 매출·고용 성장과 신규 시장 확장 계획이 핵심입니다.',
    gte7: '창업 7년 초과 — 신규 사업 전환·기술 고도화 관점이 필요합니다.'
  };
  var CERT_LABEL = {
    venture: '벤처기업', innobiz: '이노비즈', mainbiz: '메인비즈',
    patent: '특허', women: '여성기업', youth: '만 39세 이하'
  };

  function clamp(n, lo, hi) { return Math.max(lo, Math.min(hi, n)); }

  function todayKST(now) {
    var d = now instanceof Date ? now : new Date();
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit'
    }).format(d);
  }

  /** 마감일(ISO)까지 남은 일수. 오늘=0, 지났으면 음수. */
  function dday(iso, now) {
    if (!iso) return null;
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso));
    if (!m) return null;
    var t = todayKST(now).split('-').map(Number);
    var target = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    var today = Date.UTC(t[0], t[1] - 1, t[2]);
    return Math.round((target - today) / 86400000);
  }

  /** 카드·레이다에 쓰는 마감 상태 */
  function deadlineInfo(grant, now) {
    var c = (grant && grant.cycle) || {};
    if (c.status === 'rolling') return { kind: 'rolling', label: '예산 소진 시까지', dday: null, urgent: false };
    if (c.status === 'expected') return { kind: 'expected', label: '공고 대기', dday: null, urgent: false };
    var d = dday(c.deadline, now);
    if (d === null) return { kind: c.status || 'closed', label: '일정 확인', dday: null, urgent: false };
    if (c.status === 'open' && d >= 0) {
      return {
        kind: 'open',
        label: d === 0 ? '오늘 마감' : 'D-' + d,
        dday: d,
        urgent: d <= 7
      };
    }
    if (c.status === 'open' && d < 0) return { kind: 'closed', label: '마감', dday: d, urgent: false };
    return { kind: 'closed', label: d >= 0 ? 'D-' + d : '마감', dday: d, urgent: false };
  }

  function stageText(ages) {
    if (!ages || !ages.length) return '';
    if (ages.length === 1) return STAGE_LABEL[ages[0]] || ages[0];
    var names = ages.map(function (a) { return STAGE_LABEL[a] || a; });
    if (ages[0] === 'pre') return '예비창업 ~ ' + STAGE_LABEL[ages[ages.length - 1]];
    return names[0] + ' ~ ' + names[names.length - 1];
  }

  function revenueOf(id) {
    for (var i = 0; i < REVENUE.length; i++) if (REVENUE[i].id === id) return REVENUE[i];
    return REVENUE[0];
  }

  /**
   * 자격 판독.
   * @returns {{level:'ok'|'cond'|'warn'|'no', label:string, reasons:Array}}
   *   reasons: [{type:'ok'|'cond'|'warn'|'no', text}]
   */
  function evaluate(grant, profile) {
    var r = (grant && grant.rules) || {};
    var p = profile || {};
    var reasons = [];
    var hard = false, cond = false, dup = false;

    function no(text) { hard = true; reasons.push({ type: 'no', text: text }); }
    function wait(text) { cond = true; reasons.push({ type: 'cond', text: text }); }
    function warn(text) { dup = true; reasons.push({ type: 'warn', text: text }); }
    function ok(text) { reasons.push({ type: 'ok', text: text }); }

    /* 기업 형태 */
    if (r.companyTypes && COMPANY_TYPES.indexOf(p.companyType) !== -1 && r.companyTypes.indexOf(p.companyType) === -1) {
      if (p.companyType === 'pre') {
        no('이 사업은 사업자등록·법인설립을 마친 기업만 신청할 수 있습니다.');
      } else if (r.companyTypes.length === 1 && r.companyTypes[0] === 'pre') {
        no('예비창업자(사업자등록 전)만 신청할 수 있습니다.');
      } else {
        no('이 사업의 신청 대상 기업 형태가 아닙니다.');
      }
    } else if (r.companyTypes && r.companyTypes.indexOf(p.companyType) !== -1) {
      ok('기업 형태: 신청 대상에 해당합니다.');
    }

    /* 업력 */
    var ageOk = Array.isArray(r.age) && r.age.indexOf(p.age) !== -1;
    if (!ageOk) {
      if (r.newIndustryAge && p.newIndustry && p.age === 'gte7') {
        wait('업력 기준을 넘지만 신산업 분야에 해당하면 창업 ' + r.newIndustryAge + '년 이내까지 인정됩니다.');
      } else if (r.age && r.age.indexOf('pre') !== -1 && p.age !== 'pre' && r.age.length > 1) {
        no('업력: 이 사업은 ' + stageText(r.age) + ' 대상입니다(현재 ' + (STAGE_LABEL[p.age] || p.age) + ').');
      } else {
        no('업력: 이 사업은 ' + stageText(r.age) + ' 대상입니다(현재 ' + (STAGE_LABEL[p.age] || p.age) + ').');
      }
    } else {
      ok('업력: ' + stageText(r.age) + ' 대상에 해당합니다.');
    }

    /* 만 39세 이하 */
    var isYouth = p.youth === true || (Array.isArray(p.certs) && p.certs.indexOf('youth') !== -1);
    if (r.youthOnly && !isYouth) {
      no('만 39세 이하 대표자만 신청할 수 있습니다.');
    } else if (r.youthOnly && isYouth) {
      ok('만 39세 이하 조건을 충족합니다(공고일 기준 생년월일로 확인).');
    }

    /* 지역 */
    if (r.region === 'noncapital' && p.region === 'capital') {
      no('비수도권 소재 기업만 신청할 수 있습니다(투자연계형 등).');
    }

    /* 매출 */
    if (typeof r.revenueMaxEok === 'number') {
      var rev = revenueOf(p.revenue);
      if (rev.lo >= r.revenueMaxEok) {
        no('매출: 직전 매출 ' + r.revenueMaxEok + '억원 미만 기준을 넘습니다(현재 ' + rev.label + ').');
      } else if (rev.hi > r.revenueMaxEok) {
        wait('매출 구간이 기준선(' + r.revenueMaxEok + '억원)에 걸쳐 있어 결산 확정 후 확인이 필요합니다.');
      } else {
        ok('매출: ' + rev.label + '으로 기준(' + r.revenueMaxEok + '억원 미만) 이내입니다.');
      }
    }

    /* 창업사업화 수혜 이력 */
    if (typeof r.maxGrantHistory === 'number' && typeof p.history === 'number') {
      if (p.history >= r.maxGrantHistory) {
        no('창업사업화 지원사업 ' + r.maxGrantHistory + '회 이상 선정 이력이 있어 신청할 수 없습니다.');
      } else if (p.history === r.maxGrantHistory - 1) {
        warn('창업사업화 ' + p.history + '회 수혜 — 이번에 선정되면 ' + r.maxGrantHistory + '회가 되어 이후 이 사업군 신청이 막힙니다.');
      } else if (p.history === 0) {
        ok('창업사업화 수혜 이력이 없습니다.');
      }
    }

    /* 같은 해 수행 중 */
    if (r.blocksConcurrent && p.running) {
      no('올해 중앙부처 창업사업화 지원사업을 수행 중이면 신청할 수 없습니다(지자체 사업은 예외).');
    }

    /* 세금 체납 */
    if (r.excludesTaxDelinquent && p.taxDelinquent) {
      no('국세·지방세 체납 중이면 제외됩니다(징수유예·체납처분 유예 등 예외 요건 확인).');
    }

    /* 업종 */
    if (r.excludesRentalOnly && p.onlyRental) {
      wait('부동산임대업만 영위하는 개인사업자는 이종업종 창업 계획 등 예외 요건을 충족해야 합니다.');
    }

    /* 운영사 추천 등 전제 조건 */
    if (r.recommendation) {
      wait(r.recommendation);
    }

    /* 공고별 조건부 확인 사항(rules.conditional)은 카드의 '자격·조건'에 그대로 보여 준다.
       배지 판독에는 입력값으로 판정할 수 있는 조건만 반영한다. */

    var level = 'ok';
    if (hard) level = 'no';
    else if (dup) level = 'warn';
    else if (cond) level = 'cond';

    var label = { ok: '지원 가능', cond: '조건부 확인', warn: '중복 주의', no: '제외·대상 아님' }[level];
    return { level: level, label: label, reasons: reasons };
  }

  /** 가점 합계 */
  function pointsTotal(grant, checked) {
    var points = (grant && grant.points) || [];
    var set = checked || {};
    var sum = 0, unknown = 0, count = 0;
    points.forEach(function (pt) {
      if (!set[pt.id]) return;
      count += 1;
      if (typeof pt.score === 'number') sum += pt.score;
      else unknown += 1;
    });
    var cap = typeof grant.maxPoints === 'number' ? grant.maxPoints : null;
    var capped = cap === null ? sum : Math.min(sum, cap);
    return { sum: sum, capped: capped, cap: cap, unknown: unknown, count: count, achievable: points.some(function (p) { return typeof p.score === 'number'; }) };
  }

  /** 검색어·키워드 일치 점수 */
  function keywordHit(grant, keywords) {
    if (!keywords || !keywords.length) return { score: 55, matched: [] };
    var hay = [grant.name, grant.summary, grant.category, grant.ministry, grant.agency]
      .concat(grant.keywords || []).join(' ').toLowerCase();
    var matched = [];
    keywords.forEach(function (kw) {
      var k = String(kw).trim().toLowerCase();
      if (!k) return;
      if (hay.indexOf(k) !== -1) matched.push(kw);
    });
    var denom = Math.max(1, Math.min(keywords.length, 3));
    var score = clamp(Math.round(100 * matched.length / denom), 0, 100);
    return { score: score, matched: matched };
  }

  /** 레이터 배치용 적합도 (0~100) */
  function score(grant, profile, keywords, bookmarks, now) {
    var ev = evaluate(grant, profile);
    var ki = keywordHit(grant, keywords);
    var dl = deadlineInfo(grant, now);
    var elig = { ok: 100, cond: 72, warn: 50, no: 16 }[ev.level];
    var urgency;
    if (dl.kind === 'open') urgency = dl.dday <= 7 ? 100 : dl.dday <= 21 ? 88 : dl.dday <= 45 ? 70 : 55;
    else if (dl.kind === 'rolling') urgency = 60;
    else if (dl.kind === 'expected') urgency = 48;
    else urgency = 20;
    var fit = Math.round(0.55 * elig + 0.28 * ki.score + 0.17 * urgency);
    var saved = !!(bookmarks && bookmarks[grant.id]);
    if (saved) fit = Math.max(fit, 88);
    var combined = Math.round(0.7 * fit + 0.3 * urgency);
    return {
      fit: fit, combined: combined, urgency: urgency, elig: elig,
      level: ev.level, label: ev.label, saved: saved,
      matchedKeywords: ki.matched
    };
  }

  function hash(str) {
    var h = 2166136261;
    for (var i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return Math.abs(h);
  }

  /**
   * 원형 레이더 좌표.
   * 적합도+마감임박도가 높을수록 중심에 가깝다.
   * @param {Array<{id:string, combined:number}>} items
   */
  function radarPoints(items, cx, cy, rMax) {
    var n = items.length || 1;
    var sorted = items.slice().sort(function (a, b) {
      /* pin: 1인 항목(모두의 창업)은 레이더 맨 위(12시 방향) 1순위로 배치한다 */
      var ap = a && a.pin ? 1 : 0;
      var bp = b && b.pin ? 1 : 0;
      if (ap !== bp) return bp - ap;
      if (b.combined !== a.combined) return b.combined - a.combined;
      return String(a.id).localeCompare(String(b.id));
    });
    return sorted.map(function (item, i) {
      var jitter = (hash(item.id) % 13) - 6; /* -6~+6도 */
      var deg = -90 + (360 / n) * i + jitter / n;
      var rad = (deg * Math.PI) / 180;
      var norm = 0.14 + (1 - clamp(item.combined, 0, 100) / 100) * 0.82;
      var r = rMax * norm;
      return {
        id: item.id,
        angle: deg,
        radius: r,
        x: cx + Math.cos(rad) * r,
        y: cy + Math.sin(rad) * r,
        cos: Math.cos(rad),
        sin: Math.sin(rad)
      };
    });
  }

  /** 서류 체크 진척 */
  function docProgress(grant, docState) {
    var docs = (grant && grant.documents) || [];
    var set = docState || {};
    var done = docs.filter(function (id) { return !!set[id]; }).length;
    return { done: done, total: docs.length, pct: docs.length ? Math.round(100 * done / docs.length) : 0 };
  }

  /**
   * 서류 준비 난이도 — 공고문에 없는 우리 자체 지표.
   * 서류 종류 수 + 확인서·연구계획서 같은 발급 대기 서류를 가중한다.
   */
  function docDifficulty(grant) {
    var docs = (grant && grant.documents) || [];
    var heavy = ['startup-confirm', 'venture-confirm', 'research-plan', 'investment', 'export-perf'];
    var extra = docs.filter(function (id) { return heavy.indexOf(id) !== -1; }).length * 0.8;
    var score = docs.length + extra;
    var level = score >= 8.6 ? '상' : score >= 6.4 ? '중' : '하';
    var notes = [];
    if (docs.indexOf('startup-confirm') !== -1) notes.push('창업기업확인서 발급(10영업일)');
    if (docs.indexOf('research-plan') !== -1) notes.push('연구개발계획서 작성');
    if (docs.indexOf('investment') !== -1) notes.push('투자 증빙');
    return { level: level, count: docs.length, note: notes.join(' · '), score: Math.round(score * 10) / 10 };
  }

  /** 대면 평가 여부 한 줄 */
  function evaluationLabel(grant) {
    var e = (grant && grant.evaluation) || {};
    if (e.inPerson === true) return '대면 발표·인터뷰';
    if (e.inPerson === false) return '서면·심사 중심';
    return '공고 확인';
  }

  /** 프로필 요약 문자열 */
  function profileSummary(profile) {
    var p = profile || {};
    var bits = [];
    bits.push(STAGE_LABEL[p.age] || '업력 미선택');
    if (p.region === 'capital') bits.push('수도권');
    else if (p.region === 'noncapital') bits.push('비수도권');
    if (p.location && p.location !== 'all') bits.push(p.location);
    if (p.companyType === 'pre') bits.push('예비');
    else if (p.companyType === 'sole') bits.push('개인사업자');
    else if (p.companyType === 'corp') bits.push('법인');
    var rev = revenueOf(p.revenue);
    if (p.revenue && p.revenue !== 'none') bits.push('매출 ' + rev.label);
    var certs = p.certs || [];
    if (certs.indexOf('youth') !== -1) bits.push('청년');
    if (certs.indexOf('venture') !== -1) bits.push('벤처');
    return bits.join(' · ');
  }

  /* ---------------- 실시간 공고 레이더 (지자체·TP·창경) ---------------- */

  /** 실시간 공고 마감 상태 — 접수 예정(starts_on > 오늘)과 접수중을 구분한다. */
  function liveDeadline(item, now) {
    var starts = item && item.starts_on;
    var ends = item && item.ends_on;
    var e = ends ? dday(ends, now) : null;
    var s = starts ? dday(starts, now) : null;
    if (e !== null && e < 0) return { kind: 'closed', label: '마감', dday: e, urgent: false };
    if (s !== null && s > 0) return { kind: 'upcoming', label: '접수 예정', dday: s, startDday: s, urgent: false };
    if (!ends) return { kind: 'unknown', label: '마감일 미정', dday: null, urgent: false };
    if (e === null) return { kind: 'unknown', label: '일정 확인', dday: null, urgent: false };
    return {
      kind: 'open',
      label: e === 0 ? '오늘 마감' : 'D-' + e,
      dday: e,
      urgent: e <= 7
    };
  }

  /** 실시간 공고 키워드 일치 */
  function liveKeywordHit(item, keywords) {
    if (!keywords || !keywords.length) return { score: 55, matched: [] };
    var it = item || {};
    var hay = [it.title, it.organization, it.category, it.region, it.target, it.support, it.excluded, SCOPE_LABEL[it.scope] || it.scope]
      .join(' ').toLowerCase();
    var matched = [];
    keywords.forEach(function (kw) {
      var k = String(kw).trim().toLowerCase();
      if (!k) return;
      if (hay.indexOf(k) !== -1) matched.push(kw);
    });
    var denom = Math.max(1, Math.min(keywords.length, 3));
    var score = clamp(Math.round(100 * matched.length / denom), 0, 100);
    return { score: score, matched: matched };
  }

  /**
   * 실시간 공고 목록 필터·정렬.
   * ui: { agency: 'all'|'central'|'local'|'ccei'|'private', status: 'all'|'open'|'upcoming'|'unknown',
   *       onlyMyRegion: bool, q: string }
   * 정렬: 접수중 → 접수 예정 → 마감일 미정 → 마감
   */
  function visibleLive(items, profile, keywords, ui, now) {
    var state = ui || {};
    var q = (state.q || '').trim().toLowerCase();
    var agency = state.agency || 'all';
    var status = state.status || 'all';
    var onlyMyRegion = !!state.onlyMyRegion;
    var loc = profile && profile.location && profile.location !== 'all' ? profile.location : null;
    var rows = (items || []).map(function (item) {
      return { item: item, dl: liveDeadline(item, now), kw: liveKeywordHit(item, keywords) };
    }).filter(function (row) {
      var it = row.item;
      if (agency !== 'all' && it.scope !== agency) return false;
      if (status === 'open' && row.dl.kind !== 'open') return false;
      if (status === 'upcoming' && row.dl.kind !== 'upcoming') return false;
      if (status === 'unknown' && row.dl.kind !== 'unknown') return false;
      if (onlyMyRegion && loc) {
        if (it.region !== loc && it.region !== '전국') return false;
      }
      if (q) {
        var hay = [it.title, it.organization, it.category, it.region, it.target, it.support, it.excluded, SCOPE_LABEL[it.scope]]
          .join(' ').toLowerCase();
        if (hay.indexOf(q) === -1) return false;
      }
      return true;
    });
    rows.sort(function (a, b) {
      var rankOf = function (r) {
        if (r.dl.kind === 'open') return 0;
        if (r.dl.kind === 'upcoming') return 1;
        if (r.dl.kind === 'unknown') return 2;
        return 3;
      };
      var ra = rankOf(a), rb = rankOf(b);
      if (ra !== rb) return ra - rb;
      if ((ra === 0 || ra === 1) && a.dl.dday !== null && b.dl.dday !== null && a.dl.dday !== b.dl.dday) {
        return a.dl.dday - b.dl.dday;
      }
      return String(a.item.title).localeCompare(String(b.item.title), 'ko');
    });
    return rows;
  }

  function firstReason(ev, type) {
    var list = (ev && ev.reasons) || [];
    for (var i = 0; i < list.length; i++) {
      if (list[i].type === type) return list[i].text;
    }
    return '';
  }

  /**
   * 수록 사업(18종) 카드용 '내 프로필 핵심 포인트' 1~2줄.
   * 자격 매칭 근거 + 이 공고에서 잡아야 할 어필 포인트.
   */
  function matchHint(grant, profile, keywords, now) {
    var g = grant || {};
    var p = profile || {};
    var ev = evaluate(g, p);
    var dl = deadlineInfo(g, now);
    var kw = keywordHit(g, keywords || []).matched;
    var lines = [];

    /* 1줄: 내 프로필 → 공고 매칭 근거 */
    var profileBits = [STAGE_LABEL[p.age] || '업력 미입력'];
    if (p.companyType === 'pre') profileBits.push('예비');
    else if (p.companyType === 'sole') profileBits.push('개인사업자');
    else if (p.companyType === 'corp') profileBits.push('법인');
    if (p.location && p.location !== 'all') profileBits.push(p.location + ' 소재');
    var who = '내 프로필(' + profileBits.join(' · ') + ')';
    if (ev.level === 'ok') {
      lines.push(who + ' → ' + stageText((g.rules || {}).age) + ' 신청 대상에 맞습니다.');
    } else if (ev.level === 'cond') {
      lines.push(who + ' → 조건부 확인: ' + firstReason(ev, 'cond'));
    } else if (ev.level === 'warn') {
      lines.push(who + ' → 중복 주의: ' + firstReason(ev, 'warn'));
    } else {
      lines.push(who + ' → 대상 아님: ' + firstReason(ev, 'no'));
    }

    /* 2줄: 이 공고에서 잡아야 할 어필 포인트 */
    var hooks = [];
    if (kw.length) hooks.push('관심 키워드 ' + kw.join('·') + ' 일치');
    var certs = p.certs || [];
    var pointsText = ((g.points || []).map(function (x) { return x.label || ''; }).join(' ') + ' ' + (g.summary || '')).toLowerCase();
    certs.forEach(function (c) {
      var label = CERT_LABEL[c];
      if (!label) return;
      if (label === '만 39세 이하' && (g.rules || {}).youthOnly) hooks.push(label + ' 조건 충족');
      else if (label !== '만 39세 이하' && pointsText.indexOf(label.split(' ')[0].toLowerCase()) !== -1) hooks.push(label + ' 가점·우대 항목 있음');
    });
    if (dl.kind === 'open' && dl.dday !== null && dl.dday <= 7) hooks.push(dl.label + ' 마감 — 오늘 자격·서류 확인');
    else if (dl.kind === 'expected') hooks.push('공고 대기' + (g.cycle && g.cycle.nextWindow ? ' (' + g.cycle.nextWindow + ')' : '') + ' — 공고문 나오면 자격 재확인');
    else if (dl.kind === 'open' && dl.dday !== null && dl.dday <= 21) hooks.push(dl.label + ' — 서류 준비 시작');

    var angle = CATEGORY_ANGLE[g.category] || STAGE_ANGLE[p.age] || '';
    var prefix = hooks.length ? hooks.join(' · ') + '. ' : '';
    lines.push((prefix + angle).trim());
    return lines;
  }

  /**
   * 실시간 공고 카드용 '내 프로필 핵심 포인트' 1~2줄.
   */
  function liveHint(item, profile, keywords, now) {
    var it = item || {};
    var p = profile || {};
    var dl = liveDeadline(it, now);
    var scope = it.scope || 'central';
    var region = it.region || '전국';
    var loc = p.location && p.location !== 'all' ? p.location : null;
    var lines = [];

    if (scope === 'ccei') {
      lines.push('창조경제혁신센터' + (region === '전국' ? '' : '(' + region + ')') + ' 공고 — 센터 프로그램·입주·상담은 상시 접수인 경우가 많습니다.');
    } else if (scope === 'local') {
      lines.push((region === '전국' ? '지역 기관' : region) + ' 공고 — 거주지·사업장 소재지 요건을 먼저 확인하세요.');
    } else if (scope === 'private') {
      lines.push('대학·민간 기관 공고 — 산학협력단·창업보육센터·협회·민간기업 프로그램입니다. 소속·업종 요건을 확인하세요.');
    } else {
      lines.push('중앙부처 공고 — 자격 요건과 중복 수혜 제한을 공고문에서 확인하세요.');
    }

    var bits = [];
    if (loc && region === loc) bits.push('내 소재지(' + loc + ') 일치');
    else if (region === '전국') bits.push('전국 대상');
    var kw = liveKeywordHit(it, keywords || []).matched;
    if (kw.length) bits.push('관심 키워드 ' + kw.join('·') + ' 일치');
    if (dl.kind === 'upcoming') bits.push('접수 예정' + (it.starts_on ? ' (' + String(it.starts_on).slice(0, 10) + ' 시작)' : '') + ' — 일정·서류 미리 확인');
    else if (dl.kind === 'open' && dl.dday !== null && dl.dday <= 7) bits.push(dl.label + ' — 지금 바로 확인');
    else if (dl.kind === 'open' && dl.dday !== null && dl.dday <= 21) bits.push(dl.label + ' — 서류·자격 준비 시작');
    if (it.category) bits.push(it.category + ' 분야');
    lines.push(bits.length ? bits.join(' · ') + '.' : '소재지·키워드를 넣으면 매칭 포인트가 여기에 표시됩니다.');
    return lines;
  }

  /* ---------------- 실시간 공고 심층 판독(참고) ---------------- */

  var LIVE_DEEP_TEMPLATES = {
    rnd: { label: 'R&D·기술개발', grant: 'didimdol-rd' },
    invest: { label: '투자·IR', grant: 'tips' },
    export: { label: '수출·글로벌', grant: 'export-voucher' },
    commercial: { label: '사업화', grant: 'early-startup-package' },
    finance: { label: '자금·융자', grant: 'semas-policy-fund' },
    voucher: { label: '바우처', grant: 'data-voucher' },
    manufacturing: { label: '제조혁신', grant: 'smart-factory' },
    edu: { label: '창업교육·멘토링', grant: 'youth-academy' },
    facility: { label: '시설·공간·보육', docs: ['biz-reg', 'sme-confirm', 'business-plan', 'insurance'] },
    event: { label: '행사·네트워크', docs: ['biz-reg', 'business-plan'] },
    general: { label: '일반·기타', docs: ['biz-reg', 'sme-confirm', 'business-plan', 'tax-national'] }
  };

  var LIVE_AGE_YEARS = { pre: 0, lt3: 2, lt7: 5, gte7: 9 };
  var CERT_WORDS = {
    venture: ['벤처'], innobiz: ['이노비즈'], mainbiz: ['메인비즈'],
    patent: ['특허'], women: ['여성기업', '여성'], youth: ['청년', '만 39', '39세']
  };

  /** 실시간 공고의 분야 버킷(유형 + 제목·본문 키워드 기반). */
  function liveCategory(item) {
    var it = item || {};
    var cat = String(it.category || '');
    var title = String(it.title || '').toLowerCase();
    var blob = [cat, it.title, it.support, it.target].join(' ').toLowerCase();
    var key = '';
    if (/r&d|기술개발|연구개발/i.test(cat)) key = 'rnd';
    else if (/수출|글로벌/.test(cat)) key = 'export';
    else if (/투자유치|데모데이|\bir\b/i.test(cat)) key = 'invest';
    else if (/융자|보증|금융/.test(cat)) key = 'finance';
    else if (/창업교육|멘토링|교육/.test(cat)) key = 'edu';
    else if (/사업화/.test(cat)) key = 'commercial';
    else if (/시설/.test(cat)) key = 'facility';
    else if (/행사/.test(cat)) key = 'event';
    else if (/자금지원/.test(cat)) key = 'finance';
    if (!key) {
      if (/r&d|연구개발|기술개발|기술 ?개발|과제 ?개발/.test(blob)) key = 'rnd';
      else if (/수출|해외진출|글로벌|박람회|전시회|시장개척/.test(blob)) key = 'export';
      else if (/바우처/.test(blob)) key = 'voucher';
      else if (/융자|보증|정책자금|대출|금융/.test(blob)) key = 'finance';
      else if (/투자유치|데모데이|엔젤|벤처투자|\bir\b/.test(blob)) key = 'invest';
      else if (/교육|멘토링|컨설팅|아카데미|캠프|양성|트레이닝|강좌/.test(blob)) key = 'edu';
      else if (/입주|공간|시설|보육|오피스|임대|장비/.test(blob)) key = 'facility';
      else if (/행사|네트워크|포럼|설명회|교류회/.test(blob)) key = 'event';
      else if (/제조|스마트공장|공장|설비|자동화|디지털전환/.test(blob)) key = 'manufacturing';
      else if (/사업화|시제품|마케팅|브랜드|인증|디자인|판로|홍보/.test(blob)) key = 'commercial';
      else key = 'general';
    }
    return { key: key, label: LIVE_DEEP_TEMPLATES[key].label };
  }

  /** 분야별 예상 구비서류 — grants.json의 grant.documents 템플릿과 documents 카탈로그를 연동한다. */
  function liveDeepDocuments(categoryKey, data) {
    var tpl = LIVE_DEEP_TEMPLATES[categoryKey] || LIVE_DEEP_TEMPLATES.general;
    var ids = tpl.docs;
    if (tpl.grant && data && Array.isArray(data.grants)) {
      for (var i = 0; i < data.grants.length; i++) {
        if (data.grants[i].id === tpl.grant && Array.isArray(data.grants[i].documents)) {
          ids = data.grants[i].documents;
          break;
        }
      }
    }
    var catalog = (data && Array.isArray(data.documents)) ? data.documents : [];
    var out = [];
    (ids || []).forEach(function (id) {
      for (var j = 0; j < catalog.length; j++) {
        if (catalog[j].id === id) { out.push(catalog[j]); break; }
      }
    });
    return out;
  }

  function _shortText(text, max) {
    var t = String(text || '').replace(/\s+/g, ' ').trim();
    if (t.length > max) t = t.slice(0, max - 1) + '…';
    return t;
  }

  /**
   * 실시간 공고 심층 판독(참고용).
   * target·excluded·region과 내 프로필을 대조한 자격 판독, 분야별 예상 구비서류,
   * 우대·중복수혜 확인사항을 반환한다. 실시간 공고는 가점 항목·점수 데이터를 제공하지
   * 않으므로 가점은 공고 원문 가점표에서 확인해야 한다.
   */
  function liveDeepRead(item, profile, data, now) {
    var it = item || {};
    var p = profile || {};
    var cat = liveCategory(it);
    var target = String(it.target || '').trim();
    var excluded = String(it.excluded || '').trim();
    var region = it.region || '전국';
    var loc = p.location && p.location !== 'all' ? p.location : null;
    var blob = [it.title, it.category, it.support, it.target, it.excluded, it.organization]
      .join(' ').toLowerCase();
    var eligibility = [];

    /* 1) 소재지 일치 */
    if (region === '전국') {
      eligibility.push({ key: 'region', type: 'ok', text: '소재지 일치: 전국 대상 — 거주지·소재지 제한 없음(지역 거점·현장 요건은 원문 확인)' });
    } else if (!loc) {
      eligibility.push({ key: 'region', type: 'cond', text: '소재지 확인: 공고 지역은 ' + region + ' — 내 조건에서 사업자 소재지(시·도)를 선택하면 일치 여부를 판정합니다.' });
    } else if (loc === region) {
      eligibility.push({ key: 'region', type: 'ok', text: '소재지 일치: 내 소재지(' + loc + ') = 공고 지역(' + region + ')' });
    } else {
      eligibility.push({ key: 'region', type: 'warn', text: '소재지 불일치: 공고 지역(' + region + ') ≠ 내 소재지(' + loc + ') — 지역 제한·거점 요건을 원문에서 확인하세요.' });
    }

    /* 2) 제외요건 체크 */
    if (excluded) {
      var hits = [];
      if (p.taxDelinquent && /체납/.test(excluded)) hits.push('국세·지방세 체납');
      if (p.onlyRental && /부동산|임대/.test(excluded)) hits.push('부동산임대업');
      if (hits.length) {
        eligibility.push({ key: 'excluded', type: 'no', text: '제외요건 해당: ' + hits.join(', ') + ' — 공고문 제외대상에 해당합니다.' });
      } else if (p.taxDelinquent) {
        eligibility.push({ key: 'excluded', type: 'warn', text: '제외요건 주의: 내 조건에 체납이 있습니다 — 공고문 제외·감점 여부를 원문에서 확인하세요.' });
      } else {
        eligibility.push({ key: 'excluded', type: 'ok', text: '제외요건 체크: 공고 제외대상(' + _shortText(excluded, 46) + ')에 내 조건은 직접 해당하지 않습니다. 세부 업종·조항은 원문 확인.' });
      }
    } else {
      eligibility.push({ key: 'excluded', type: 'cond', text: '제외요건 체크: 수집된 본문에 제외대상 정보가 없어 공고 원문에서 확인이 필요합니다.' });
    }

    /* 3) 업력 확인 */
    var ageMatch = /(?:창업|업력)[^0-9\n]{0,10}(\d+)\s*년\s*(미만|이하|초과|이내)/.exec(target)
      || /(\d+)\s*년\s*(미만|이하)/.exec(target);
    if (ageMatch) {
      var n = Number(ageMatch[1]);
      var op = ageMatch[2];
      var years = LIVE_AGE_YEARS[p.age];
      if (typeof years === 'number') {
        var okAge;
        if (op === '미만') okAge = years < n;
        else if (op === '초과') okAge = years > n;
        else okAge = years <= n;
        var label = STAGE_LABEL[p.age] || p.age || '업력 미입력';
        if (okAge) {
          eligibility.push({ key: 'age', type: 'ok', text: '업력 확인: 공고 기준 창업 ' + n + '년 ' + op + ' — 내 조건(' + label + ') 충족 가능.' });
        } else {
          eligibility.push({ key: 'age', type: 'warn', text: '업력 확인: 공고 기준 창업 ' + n + '년 ' + op + ' — 내 조건(' + label + ')과 다를 수 있어 원문 기준일을 확인하세요.' });
        }
      } else {
        eligibility.push({ key: 'age', type: 'cond', text: '업력 확인: 공고 기준 창업 ' + n + '년 ' + op + ' — 내 조건에서 업력을 선택하면 판정합니다.' });
      }
    } else if (/예비\s*창업/.test(target)) {
      if (p.age === 'pre') eligibility.push({ key: 'age', type: 'ok', text: '업력 확인: 예비창업 대상 공고 — 내 조건(예비창업)과 일치합니다.' });
      else eligibility.push({ key: 'age', type: 'cond', text: '업력 확인: 공고문에 예비창업 대상 문구 — 현재 업력도 신청 가능한지 원문 확인이 필요합니다.' });
    } else {
      eligibility.push({ key: 'age', type: 'cond', text: '업력 확인: 수집된 지원대상 문구에 업력 제한이 없거나 확인되지 않음 — 공고 원문을 확인하세요.' });
    }

    /* 예상 구비서류 */
    var documents = liveDeepDocuments(cat.key, data);

    /* 우대·중복수혜 확인사항 (가점 항목·점수는 수집하지 않는다) */
    var points = [];
    var certs = Array.isArray(p.certs) ? p.certs : [];
    certs.forEach(function (c) {
      var words = CERT_WORDS[c];
      if (!words) return;
      var hit = words.some(function (w) { return blob.indexOf(w.toLowerCase()) !== -1; });
      if (hit) {
        points.push({ type: 'ok', text: '보유 인증(' + (CERT_LABEL[c] || c) + ') 관련 우대·가점 문구가 공고 본문에 있습니다 — 가점표 원문 확인.' });
      }
    });
    if (certs.length) {
      var names = certs.map(function (c) { return CERT_LABEL[c] || c; }).join('·');
      points.push({ type: 'cond', text: '보유 인증(' + names + ') — 공고문 가점·우대 항목 해당 여부를 확인하세요.' });
    }
    var scope = it.scope || 'central';
    if (p.running) {
      points.push({ type: 'warn', text: '중기부 창업사업화 동시수행 제한: 현재 수행 중인 사업이 있어 중앙부처 창업사업화 공고는 중복 선정이 제한될 수 있습니다(지자체·TP 사업은 예외 확인).' });
    } else if (scope === 'central' && /창업사업화|사업화|패키지|모두의 창업/.test(blob)) {
      points.push({ type: 'cond', text: '중기부 창업사업화 동시수행 제한 해당 여부를 공고문에서 확인하세요(현재 수행 중 사업 없음).' });
    }
    if (p.history >= 2) {
      points.push({ type: 'warn', text: '창업사업화 수혜 ' + p.history + '회 — 3회째 선정 시 이후 초기·도약패키지·창업중심대학 신청이 제한됩니다.' });
    }
    if (/중복\s*(지원|수혜|신청)|동시\s*수행/.test(blob)) {
      points.push({ type: 'warn', text: '공고 본문에 중복 지원·동시 수행 제한 문구가 있습니다 — 원문에서 해당 여부를 확인하세요.' });
    }
    if (scope === 'local' || scope === 'ccei') {
      points.push({ type: 'cond', text: '지자체·TP·창경 사업은 타 지역·타 기관 유사 사업과 중복 지원 제한이 있을 수 있습니다 — 원문 확인.' });
    }
    if (!points.length) {
      points.push({ type: 'cond', text: '실시간 공고는 가점 항목·점수를 제공하지 않습니다 — 우대·중복수혜 제한은 공고 원문 가점표를 확인하세요.' });
    }

    return {
      category: cat,
      eligibility: eligibility,
      documents: documents,
      points: points,
      checks: { region: region, scope: scope, target: target, excluded: excluded, checkedAt: todayKST(now) }
    };
  }

  /* ---------------- 쓰기 브리지(중립 허브) 순수 함수 ---------------- */

  function getWritePartner(partnerId) {
    if (partnerId && typeof partnerId === 'object') return partnerId;
    var id = partnerId || (WRITE_BRIDGE_PARTNERS[0] && WRITE_BRIDGE_PARTNERS[0].id);
    for (var i = 0; i < WRITE_BRIDGE_PARTNERS.length; i++) {
      if (WRITE_BRIDGE_PARTNERS[i].id === id) return WRITE_BRIDGE_PARTNERS[i];
    }
    return null;
  }

  /** 패널에 표시할 파트너 라벨: '외부 작성 도우미 · 위비즈 (webiz.im)' */
  function writePartnerLabel(partner) {
    var p = getWritePartner(partner);
    if (!p) return '';
    var parenthesized = String(p.name || '').indexOf('(') !== -1;
    return '외부 작성 도우미 · ' + p.name + (parenthesized ? ' · ' + p.host : ' (' + p.host + ')');
  }

  function _appendQuery(url, query) {
    if (!query) return url;
    return url + (url.indexOf('?') === -1 ? '?' : '&') + query;
  }

  /** 파트너 링크 — UTM + grant 파라미터. deepLinkTemplate이 있으면 그 템플릿을 쓴다. */
  function writePartnerUrl(partner, grantId) {
    var p = getWritePartner(partner);
    if (!p) return '';
    var id = grantId == null ? '' : String(grantId);
    var base = p.url;
    if (p.deepLinkTemplate) {
      base = String(p.deepLinkTemplate)
        .replace(/\{grant\}/g, encodeURIComponent(id))
        .replace(/\{id\}/g, encodeURIComponent(id));
    }
    var query = 'utm_source=k-grant-radar&utm_medium=hub&utm_campaign=' +
      encodeURIComponent(p.utmCampaign || 'write_bridge') + '&grant=' + encodeURIComponent(id);
    return _appendQuery(base, query);
  }

  function writeBridgeUrl(grantId, partnerId) {
    return writePartnerUrl(partnerId || (WRITE_BRIDGE_PARTNERS[0] && WRITE_BRIDGE_PARTNERS[0].id), grantId);
  }

  function radarGrantUrl(grantId, isLive) {
    if (isLive) return RADAR_URL;
    return RADAR_URL + '#g-' + encodeURIComponent(String(grantId || ''));
  }

  function _docNames(ids, data) {
    var catalog = (data && Array.isArray(data.documents)) ? data.documents : [];
    var names = [];
    (ids || []).forEach(function (id) {
      for (var i = 0; i < catalog.length; i++) {
        if (catalog[i].id === id) {
          if (names.indexOf(catalog[i].name) === -1) names.push(catalog[i].name);
          break;
        }
      }
    });
    return names;
  }

  function _dotDate(iso) {
    return iso ? String(iso).slice(0, 10).replace(/-/g, '.') : '미정';
  }

  /**
   * 핵심 18종 공고 → 클립보드용 요약 텍스트(10~15줄).
   * 개인정보·실명 없이 공고 정보만 담는다.
   */
  function writeSummary(grant, data, now) {
    var g = grant || {};
    var c = g.cycle || {};
    var s = g.support || {};
    var r = g.rules || {};
    var lines = [];

    lines.push('[' + _shortText(g.name || '지원사업', 80) + ']');

    var summary = _shortText(g.summary, 170);
    if (summary) lines.push('요약: ' + summary);

    var org = [g.ministry, g.agency].filter(Boolean).join(' · ');
    if (org) lines.push('주관·운영: ' + org);

    var catBits = [];
    if (g.category) catBits.push(g.category);
    if (g.policyTrack) catBits.push('2027 8대 분류: ' + g.policyTrack);
    if (catBits.length) lines.push('분류: ' + catBits.join(' · '));

    var statusBits = [];
    if (c.label) statusBits.push(c.label);
    if (c.nextWindow) statusBits.push('다음 모집: ' + c.nextWindow);
    if (statusBits.length) lines.push('상태: ' + statusBits.join(' · '));

    var supportBits = [];
    if (s.amount) supportBits.push(s.amount);
    if (s.type) supportBits.push(s.type);
    if (s.selfFunding) supportBits.push('자기부담: ' + s.selfFunding);
    if (supportBits.length) lines.push('지원 규모·예산: ' + supportBits.join(' · '));

    if (g.scale) lines.push('규모: ' + _shortText(g.scale, 160));

    var qualBits = [];
    var ageTxt = stageText(r.age);
    if (ageTxt) qualBits.push(ageTxt);
    (Array.isArray(r.conditional) ? r.conditional : []).slice(0, 2).forEach(function (x) {
      qualBits.push(_shortText(x, 120));
    });
    if (qualBits.length) lines.push('핵심 자격: ' + qualBits.join(' / '));

    var cautionBits = [];
    (Array.isArray(g.exclusions) ? g.exclusions : []).slice(0, 2).forEach(function (x) {
      cautionBits.push(_shortText(x, 90));
    });
    if (!cautionBits.length && r.recommendation) cautionBits.push(_shortText(r.recommendation, 120));
    if (!cautionBits.length && Array.isArray(g.notes) && g.notes.length) cautionBits.push(_shortText(g.notes[0], 120));
    if (cautionBits.length) lines.push('주의사항: ' + cautionBits.join(' / '));

    var docNames = _docNames(g.documents, data);
    if (docNames.length) lines.push('구비서류: ' + docNames.join(', '));

    var src = (Array.isArray(g.sources) && g.sources.length) ? g.sources[0] : null;
    if (src) {
      lines.push('공식 출처: ' + _shortText(src.title, 140));
      lines.push('원문 링크: ' + src.url);
    }

    lines.push('K-Grant Radar: ' + radarGrantUrl(g.id, false));

    var stamp = (data && data.meta && data.meta.checkedAt) ? data.meta.checkedAt : todayKST(now);
    lines.push('※ 기준일 ' + stamp + ' 정리 · 참고용 요약입니다. 최종 자격·일정·서류는 공고 원문에서 확인하세요.');
    return lines.join('\n');
  }

  /** 실시간 공고 → 클립보드용 요약 텍스트 */
  function liveWriteSummary(item, data, now) {
    var it = item || {};
    var lines = [];

    lines.push('[' + _shortText(it.title || '실시간 공고', 120) + ']');

    var orgBits = [];
    if (it.organization) orgBits.push(it.organization);
    if (it.agency_type && it.agency_type !== it.organization) orgBits.push(it.agency_type);
    var metaBits = [];
    if (SCOPE_LABEL[it.scope]) metaBits.push(SCOPE_LABEL[it.scope]);
    if (it.region) metaBits.push(it.region);
    if (it.category) metaBits.push(it.category);
    if (orgBits.length || metaBits.length) lines.push('기관·분류: ' + orgBits.concat(metaBits).join(' · '));

    var dl = liveDeadline(it, now);
    var statusWord = dl.kind === 'open' ? '접수중' : dl.kind === 'upcoming' ? '접수 예정' : dl.kind === 'closed' ? '마감' : '일정 미정';
    if (dl.kind === 'open' && dl.label) statusWord += ' (' + dl.label + ')';
    var period = (it.starts_on || it.ends_on)
      ? (_dotDate(it.starts_on) + ' ~ ' + _dotDate(it.ends_on))
      : '공고문 확인';
    lines.push('상태: ' + statusWord + ' · 신청기간: ' + period);

    lines.push('지원대상: ' + (it.target ? _shortText(it.target, 220) : '공고 원문에서 확인'));
    if (it.support) lines.push('지원내용: ' + _shortText(it.support, 240));
    if (it.excluded) lines.push('제외대상: ' + _shortText(it.excluded, 180));

    var docs = liveDeepDocuments(liveCategory(it).key, data).map(function (d) { return d.name; });
    if (docs.length) lines.push('예상 구비서류(참고): ' + docs.join(', '));

    var srcLabel = { 'k-startup': 'K-Startup', 'bizinfo': '기업마당', 'ccei': '창조경제혁신센터' }[it.source] || it.source || '공개 목록';
    lines.push('출처: ' + srcLabel);
    if (it.url) lines.push('원문 링크: ' + it.url);
    lines.push('K-Grant Radar: ' + radarGrantUrl(it.id, true));
    var stamp = (data && data.meta && data.meta.checkedAt) ? data.meta.checkedAt : todayKST(now);
    lines.push('※ 실시간 공고는 수집된 공개 목록·요약 기반 참고 정보입니다(핵심 기준일 ' + stamp + '). 최종 내용은 공고 원문에서 확인하세요.');
    return lines.join('\n');
  }

  function buildWriteSummary(target, data, now) {
    if (!target) return '';
    return target.cycle ? writeSummary(target, data, now) : liveWriteSummary(target, data, now);
  }

  /** 미리보기용 앞 N줄 */
  function writePreview(text, maxLines) {
    var lines = String(text || '').split('\n');
    var n = maxLines || 5;
    if (lines.length <= n) return lines.join('\n');
    return lines.slice(0, n).join('\n') + '\n…';
  }

  /** 필터·정렬 */
  function visibleGrants(grants, profile, keywords, bookmarks, state, now) {
    var q = (state.q || '').trim().toLowerCase();
    var filter = state.filter || 'all';
    var rows = grants.map(function (g) {
      var ev = evaluate(g, profile);
      var sc = score(g, profile, keywords, bookmarks, now);
      var dl = deadlineInfo(g, now);
      return { grant: g, ev: ev, sc: sc, dl: dl };
    });
    rows = rows.filter(function (row) {
      var g = row.grant;
      if (q) {
        var hay = [g.name, g.summary, g.agency, g.category].concat(g.keywords || []).join(' ').toLowerCase();
        if (hay.indexOf(q) === -1) return false;
      }
      if (filter === 'open') return row.dl.kind === 'open' || row.dl.kind === 'rolling';
      if (filter === 'fit') return row.ev.level === 'ok' || row.ev.level === 'cond';
      if (filter === 'saved') return !!bookmarks[g.id];
      return true;
    });
    var sort = state.sort || 'fit';
    rows.sort(function (a, b) {
      if (sort === 'deadline') {
        var da = a.dl.dday === null ? 9999 : a.dl.dday;
        var db = b.dl.dday === null ? 9999 : b.dl.dday;
        if (a.dl.kind === 'open' && b.dl.kind !== 'open') return -1;
        if (b.dl.kind === 'open' && a.dl.kind !== 'open') return 1;
        if (da !== db) return da - db;
      }
      if (sort === 'name') return a.grant.name.localeCompare(b.grant.name, 'ko');
      /* 기본(적합도) 정렬: '모두의 창업 프로젝트'를 최상단 1순위로 고정한다 */
      var aTop = a.grant.id === TOP_GRANT_ID;
      var bTop = b.grant.id === TOP_GRANT_ID;
      if (aTop !== bTop) return aTop ? -1 : 1;
      if (b.sc.fit !== a.sc.fit) return b.sc.fit - a.sc.fit;
      return a.grant.name.localeCompare(b.grant.name, 'ko');
    });
    return rows;
  }

  return {
    TOP_GRANT_ID: TOP_GRANT_ID,
    WRITE_BRIDGE_PARTNERS: WRITE_BRIDGE_PARTNERS,
    RADAR_URL: RADAR_URL,
    getWritePartner: getWritePartner,
    writePartnerLabel: writePartnerLabel,
    writePartnerUrl: writePartnerUrl,
    writeBridgeUrl: writeBridgeUrl,
    radarGrantUrl: radarGrantUrl,
    writeSummary: writeSummary,
    liveWriteSummary: liveWriteSummary,
    buildWriteSummary: buildWriteSummary,
    writePreview: writePreview,
    STAGE_LABEL: STAGE_LABEL,
    REVENUE: REVENUE,
    EMPLOYEES: EMPLOYEES,
    REGION_BUCKETS: REGION_BUCKETS,
    CAPITAL_REGIONS: CAPITAL_REGIONS,
    SCOPE_LABEL: SCOPE_LABEL,
    todayKST: todayKST,
    dday: dday,
    deadlineInfo: deadlineInfo,
    liveDeadline: liveDeadline,
    liveKeywordHit: liveKeywordHit,
    visibleLive: visibleLive,
    matchHint: matchHint,
    liveHint: liveHint,
    liveCategory: liveCategory,
    liveDeepRead: liveDeepRead,
    stageText: stageText,
    revenueOf: revenueOf,
    evaluate: evaluate,
    pointsTotal: pointsTotal,
    keywordHit: keywordHit,
    score: score,
    radarPoints: radarPoints,
    docProgress: docProgress,
    docDifficulty: docDifficulty,
    evaluationLabel: evaluationLabel,
    profileSummary: profileSummary,
    visibleGrants: visibleGrants,
    hash: hash
  };
});
