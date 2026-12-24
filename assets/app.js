/*!
 * K-Grant Radar — app.js
 * 화면 렌더링·저장(localStorage)·레이더 상호작용.
 * 자격 판독과 점수 계산은 core.js(KGR)가 담당한다.
 * (c) 2026 jjoljjol <jjoljjol@users.noreply.github.com> · MIT
 */
(function () {
  'use strict';

  var K = window.KGR;
  var DATA_URL = 'data/grants.json';
  var LIVE_URL = 'data/live_announcements.json';
  var RECOMMENDED = ['AI', '바이오', 'R&D', '수출', '초기창업', '바우처', '제조', '소상공인', '재창업', '청년'];

  var DEFAULT_PROFILE = {
    age: 'pre',
    region: 'capital',
    location: 'all',
    companyType: 'pre',
    revenue: 'none',
    employees: 'none',
    certs: [],
    history: 0,
    running: false,
    taxDelinquent: false,
    onlyRental: false,
    newIndustry: false
  };

  var SOURCE_LABEL = {
    'k-startup': 'K-Startup',
    'bizinfo': '기업마당',
    'ccei': '창조경제혁신센터'
  };

  var state = {
    data: null,
    live: null,
    profile: Object.assign({}, DEFAULT_PROFILE),
    keywords: [],
    bookmarks: {},
    ui: {
      q: '', filter: 'all', sort: 'fit', view: 'core',
      live: { agency: 'all', status: 'all', onlyMyRegion: false, q: '' }
    },
    points: {},
    docs: {},
    liveDocs: {},
    openDetails: {},
    openLiveDetails: {},
    writeOpen: {},
    now: new Date()
  };

  /* ---------------- 저장소 ---------------- */

  var store = {
    get: function (key, fallback) {
      try {
        var raw = localStorage.getItem(key);
        return raw ? JSON.parse(raw) : fallback;
      } catch (e) { return fallback; }
    },
    set: function (key, value) {
      try {
        localStorage.setItem(key, JSON.stringify(value));
        return true;
      } catch (e) {
        toast('브라우저 저장 공간을 쓸 수 없어 이번 방문에만 적용됩니다.');
        return false;
      }
    }
  };

  function saveProfile() { store.set('kgr.profile.v1', state.profile); }
  function saveKeywords() { store.set('kgr.keywords.v1', state.keywords); }
  function saveBookmarks() { store.set('kgr.bookmarks.v1', state.bookmarks); }
  function savePoints(id, value) { state.points[id] = value; store.set('kgr.points.v1.' + id, value); }
  function saveDocs(id, value) { state.docs[id] = value; store.set('kgr.docs.v1.' + id, value); }

  /* ---------------- 유틸 ---------------- */

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function esc(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function shortName(grant) {
    if (grant.short) return grant.short;
    var n = grant.name
      .replace(/^2027년\s*/, '')
      .replace(/\s*\([^)]*\)/g, '')
      .replace(/\s*·.*$/, '')
      .trim();
    if (n.length > 10) n = n.slice(0, 9) + '…';
    return n;
  }

  var toastTimer = null;
  function toast(message) {
    var el = $('#toast');
    if (!el) return;
    el.textContent = message;
    el.classList.add('is-on');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove('is-on'); }, 2200);
  }

  function announce(message) {
    var el = $('#liveRegion');
    if (el) el.textContent = message;
  }

  /* ---------------- 초기 상태 복원 ---------------- */

  function sanitizeProfile(raw) {
    var p = Object.assign({}, DEFAULT_PROFILE);
    if (!raw || typeof raw !== 'object') return p;
    if (['pre', 'lt3', 'lt7', 'gte7'].indexOf(raw.age) !== -1) p.age = raw.age;
    if (['capital', 'noncapital'].indexOf(raw.region) !== -1) p.region = raw.region;
    if (K.REGION_BUCKETS.indexOf(raw.location) !== -1) p.location = raw.location;
    if (['pre', 'sole', 'corp'].indexOf(raw.companyType) !== -1) p.companyType = raw.companyType;
    if (K.REVENUE.some(function (r) { return r.id === raw.revenue; })) p.revenue = raw.revenue;
    if (K.EMPLOYEES.some(function (r) { return r.id === raw.employees; })) p.employees = raw.employees;
    if (Array.isArray(raw.certs)) p.certs = raw.certs.filter(function (c) { return typeof c === 'string'; }).slice(0, 12);
    if (typeof raw.history === 'number' && raw.history >= 0 && raw.history <= 3) p.history = raw.history;
    ['running', 'taxDelinquent', 'onlyRental', 'newIndustry'].forEach(function (k) {
      if (typeof raw[k] === 'boolean') p[k] = raw[k];
    });
    return p;
  }

  function restore() {
    state.profile = sanitizeProfile(store.get('kgr.profile.v1', null));
    var kws = store.get('kgr.keywords.v1', []);
    state.keywords = Array.isArray(kws) ? kws.filter(function (k) { return typeof k === 'string' && k.trim(); }).slice(0, 12) : [];
    var bm = store.get('kgr.bookmarks.v1', {});
    state.bookmarks = (bm && typeof bm === 'object' && !Array.isArray(bm)) ? bm : {};
    state.ui.sort = store.get('kgr.sort.v1', 'fit') || 'fit';
  }

  /* ---------------- 렌더: 프로필 UI ---------------- */

  function fillSelects() {
    var rev = $('#revenueSelect');
    rev.innerHTML = K.REVENUE.map(function (r) {
      return '<option value="' + r.id + '">' + esc(r.label) + '</option>';
    }).join('');
    var emp = $('#employeeSelect');
    emp.innerHTML = K.EMPLOYEES.map(function (e) {
      return '<option value="' + e.id + '">' + esc(e.label) + '</option>';
    }).join('');
    var loc = $('#locationSelect');
    if (loc) {
      loc.innerHTML = '<option value="all">전국/미정</option>' + K.REGION_BUCKETS.filter(function (r) {
        return r !== '전국';
      }).map(function (r) {
        return '<option value="' + esc(r) + '">' + esc(r) + '</option>';
      }).join('');
    }
  }

  function syncProfileUI() {
    var p = state.profile;
    $$('[data-field]').forEach(function (group) {
      var field = group.getAttribute('data-field');
      if (group.tagName === 'SELECT') return;
      $$('button', group).forEach(function (btn) {
        var val = btn.getAttribute('data-value');
        var on = field === 'history' ? String(p.history) === val : String(p[field]) === val;
        btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    });
    $('#revenueSelect').value = p.revenue;
    $('#employeeSelect').value = p.employees;
    var locSel = $('#locationSelect');
    if (locSel) locSel.value = p.location || 'all';
    $$('#certChips .mini-chip').forEach(function (chip) {
      var on = p.certs.indexOf(chip.getAttribute('data-cert')) !== -1;
      chip.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    $$('[data-bool]').forEach(function (input) {
      input.checked = !!p[input.getAttribute('data-bool')];
    });
    $('#profileSummary').textContent = K.profileSummary(p);
    $('#ageEcho').textContent = K.STAGE_LABEL[p.age] || '업력';
    $('#profileStamp').textContent = '자동 저장';
  }

  /* ---------------- 렌더: 레이더 ---------------- */

  function buildGrid() {
    var grid = $('#radarGrid');
    if (!grid) return;
    var parts = [];
    var radii = [44, 88, 132, 176];
    radii.forEach(function (r, i) {
      parts.push('<circle class="radar-grid-line' + (i === radii.length - 1 ? ' radar-grid-line--major' : '') +
        '" cx="200" cy="200" r="' + r + '"/>');
    });
    [0, 45, 90, 135].forEach(function (deg) {
      var rad = (deg * Math.PI) / 180;
      var x = Math.cos(rad) * 186;
      var y = Math.sin(rad) * 186;
      parts.push('<line class="radar-axis" x1="' + (200 - x) + '" y1="' + (200 - y) + '" x2="' + (200 + x) + '" y2="' + (200 + y) + '"/>');
    });
    parts.push('<text class="radar-tick" x="204" y="30">FAR</text>');
    parts.push('<text class="radar-tick" x="204" y="378">NEAR</text>');
    grid.innerHTML = parts.join('');
  }

  function renderRadar(rows) {
    var holder = $('#radarBlips');
    if (!holder) return;

    var byId = {};
    rows.forEach(function (r) { byId[r.grant.id] = r; });
    Object.keys(state.bookmarks).forEach(function (id) {
      if (!byId[id]) {
        var g = state.data.grants.filter(function (x) { return x.id === id; })[0];
        if (g) byId[id] = { grant: g, sc: K.score(g, state.profile, state.keywords, state.bookmarks, state.now), ev: K.evaluate(g, state.profile), dl: K.deadlineInfo(g, state.now) };
      }
    });

    var items = Object.keys(byId).map(function (id) {
      return { id: id, combined: byId[id].sc.combined, pin: id === K.TOP_GRANT_ID ? 1 : 0 };
    });
    var pts = K.radarPoints(items, 200, 200, 176);

    holder.innerHTML = pts.map(function (pt) {
      var row = byId[pt.id];
      var g = row.grant;
      var anchor = pt.cos > 0.22 ? 'start' : pt.cos < -0.22 ? 'end' : 'middle';
      var dx = pt.cos > 0.22 ? 9 : pt.cos < -0.22 ? -9 : 0;
      var dy = pt.sin > 0.35 ? 14 : pt.sin < -0.35 ? -8 : 3;
      var cls = 'blip blip--' + row.ev.level + (row.sc.saved ? ' blip--saved' : '') + (row.dl.urgent ? ' blip--urgent' : '');
      var label = shortName(g);
      var aria = label + ' · ' + row.ev.label + ' · ' + row.dl.label;
      return '<g class="' + cls + '" tabindex="0" role="button" data-id="' + esc(g.id) + '" aria-label="' + esc(aria) + '">' +
        '<circle class="halo" cx="' + pt.x.toFixed(1) + '" cy="' + pt.y.toFixed(1) + '" r="9"/>' +
        '<circle class="dot" cx="' + pt.x.toFixed(1) + '" cy="' + pt.y.toFixed(1) + '" r="4.2"/>' +
        '<text class="blip-label" x="' + (pt.x + dx).toFixed(1) + '" y="' + (pt.y + dy).toFixed(1) + '" text-anchor="' + anchor + '">' + esc(label) + '</text>' +
        '</g>';
    }).join('');

    /* 상단 '접수중' 통계와 같은 기준(전체 수록 사업 중 open·rolling)으로 센다 */
    var openCount = state.data.grants.filter(function (g) {
      var k = K.deadlineInfo(g, state.now).kind;
      return k === 'open' || k === 'rolling';
    }).length;
    $('#radarCount').textContent = '포착 ' + items.length + '건 · 접수중 ' + openCount + '건';
    $('#radarTimestamp').textContent = '핵심 기준일 ' + state.data.meta.checkedAt;
  }

  /* ---------------- 렌더: 카드 ---------------- */

  function badge(level, label) {
    return '<span class="badge badge--' + level + '">' + esc(label) + '</span>';
  }

  function deadlineFact(row) {
    var dl = row.dl;
    var c = row.grant.cycle;
    if (dl.kind === 'open') {
      var date = (c.deadline || '').slice(0, 10).replace(/-/g, '.');
      return { text: dl.label + (date ? ' · ' + date : ''), hot: dl.urgent || dl.dday <= 21 };
    }
    if (dl.kind === 'rolling') return { text: '예산 소진 시까지', hot: false };
    if (dl.kind === 'expected') return { text: '공고 대기', hot: false };
    return { text: '마감', hot: false };
  }

  function renderReasons(ev) {
    var weight = { no: 0, warn: 1, cond: 2, ok: 3 };
    var sorted = ev.reasons.slice().sort(function (a, b) { return weight[a.type] - weight[b.type]; });
    var top = sorted.slice(0, 3);
    var rest = sorted.length - top.length;
    var html = top.map(function (r) {
      return '<li data-type="' + r.type + '">' + esc(r.text) + '</li>';
    }).join('');
    if (rest > 0) html += '<li class="more-reasons">그 외 확인 사항 ' + rest + '건 · 아래 `자세히`에서 전체 보기</li>';
    return '<ul class="verdict">' + html + '</ul>';
  }

  function docBlock(grant) {
    var docs = state.data.documents;
    var docState = state.docs[grant.id] || {};
    var prog = K.docProgress(grant, docState);
    var rows = grant.documents.map(function (id) {
      var d = docs.filter(function (x) { return x.id === id; })[0];
      if (!d) return '';
      var checked = !!docState[id];
      var link = d.url ? ' · <a href="' + esc(d.url) + '" target="_blank" rel="noopener">발급 바로가기 ↗</a>' : '';
      return '<label class="doc" data-done="' + (checked ? 'true' : 'false') + '">' +
        '<input type="checkbox" data-doc="' + esc(id) + '"' + (checked ? ' checked' : '') + '>' +
        '<span><span class="doc__name">' + esc(d.name) + '</span>' +
        '<span class="doc__meta">' + esc(d.where) + link + ' · ' + esc(d.note) + '</span></span>' +
        '<span class="doc__val">' + esc(d.validity) + '</span>' +
        '</label>';
    }).join('');
    return '<div class="detail-block detail-block--wide">' +
      '<h4>구비서류 체크리스트</h4>' +
      '<div class="doc-progress"><span>서류 <b class="mono">' + prog.done + '/' + prog.total + '</b></span>' +
      '<span class="bar"><i style="width:' + prog.pct + '%"></i></span><span class="mono">' + prog.pct + '%</span></div>' +
      '<div class="docs">' + rows + '</div>' +
      '<p class="subtle" style="margin-top:8px">체크 상태는 이 브라우저에만 저장됩니다. 유효기간이 짧은 서류(납세증명 30일)는 접수 직전에 발급하세요.</p>' +
      '</div>';
  }

  function pointsBlock(grant) {
    var checked = state.points[grant.id] || {};
    var points = grant.points || [];
    if (!points.length) {
      return '<div class="detail-block"><h4>가점</h4><p class="subtle">' + esc(grant.pointsNote || '공고문 기준 가점 항목이 없습니다.') + '</p></div>';
    }
    var rows = points.map(function (pt) {
      var on = !!checked[pt.id];
      var scoreTxt = typeof pt.score === 'number' ? '+' + pt.score : '점수 미확인';
      return '<label class="calc__row"><input type="checkbox" data-point="' + esc(pt.id) + '"' + (on ? ' checked' : '') + '>' +
        '<span>' + esc(pt.label) + '</span>' +
        '<span class="score' + (typeof pt.score === 'number' ? '' : ' score--unknown') + '">' + esc(scoreTxt) + '</span></label>';
    }).join('');
    var total = K.pointsTotal(grant, checked);
    var capTxt = total.cap === null ? '' : ' / 최대 ' + total.cap + '점';
    return '<div class="detail-block"><h4>가점 계산기</h4>' +
      '<div class="calc__rows">' + rows + '</div>' +
      '<div class="calc__total"><span>예상 가점' + (total.unknown ? ' <small>점수 미확인 ' + total.unknown + '건 제외</small>' : '') + '</span>' +
      '<span><b data-point-total="' + esc(grant.id) + '">' + total.capped + '</b>' + esc(capTxt) + '</span></div>' +
      '<p class="subtle" style="margin-top:6px">' + esc(grant.pointsNote || '') + '</p></div>';
  }

  function detailBlock(title, bodyHtml, wide) {
    return '<div class="detail-block' + (wide ? ' detail-block--wide' : '') + '"><h4>' + esc(title) + '</h4>' + bodyHtml + '</div>';
  }

  /* ---------------- 작성 브리지 (중립 허브) ---------------- */

  var WRITE_PARTNERS = (K && K.WRITE_BRIDGE_PARTNERS) || [];

  function writeKey(kind, id) { return kind + ':' + id; }
  function writePanelId(key) { return 'write-panel-' + String(key).replace(/[^a-zA-Z0-9_-]/g, '-'); }

  function partnerStyle(p) {
    return '--brand:' + esc(p.brandColor) + ';--brand-strong:' + esc(p.brandStrong) +
      ';--brand-text:' + esc(p.brandText) + ';--brand-soft:' + esc(p.brandSoft) + ';';
  }

  function writePanelHtml(kind, item) {
    var id = item.id;
    var key = writeKey(kind, id);
    var open = !!state.writeOpen[key];
    var text = kind === 'live'
      ? K.liveWriteSummary(item, state.data, state.now)
      : K.writeSummary(item, state.data, state.now);
    var preview = K.writePreview(text, 5);
    var pid = writePanelId(key);
    var spectrum = WRITE_PARTNERS.map(function (p) {
      return '<i style="background:' + esc(p.brandColor) + '"></i>';
    }).join('');
    var dots = WRITE_PARTNERS.map(function (p) {
      return '<i style="background:' + esc(p.brandColor) + '"></i>';
    }).join('');
    var partnerCards = WRITE_PARTNERS.map(function (p) {
      return '<div class="write-partner" data-write-partner="' + esc(p.id) + '" style="' + partnerStyle(p) + '">' +
        '<span class="write-partner__dot" aria-hidden="true"></span>' +
        '<div class="write-partner__body">' +
          '<span class="write-partner__label">' + esc(K.writePartnerLabel(p)) + '</span>' +
          '<span class="write-partner__desc">' + esc(p.description || '') + '</span>' +
        '</div>' +
        (p.badge ? '<span class="write-partner__badge">' + esc(p.badge) + '</span>' : '') +
      '</div>';
    }).join('');
    var partnerButtons = WRITE_PARTNERS.map(function (p) {
      var href = K.writePartnerUrl(p.id, id);
      var shortName = String(p.name || '').replace(/\s*\([^)]*\)\s*/g, ' ').trim() || p.name;
      return '<a class="btn write-panel__open" href="' + esc(href) + '" target="_blank" rel="noopener noreferrer"' +
        ' data-write-open="' + esc(p.id) + '" data-write-kind="' + esc(kind) + '" data-write-id="' + esc(id) + '"' +
        ' style="' + partnerStyle(p) + '" title="' + esc('복사하고 ' + p.name + ' 열기') + '"' +
        ' aria-label="' + esc('공고 정보를 복사하고 ' + p.name + ' 열기 (새 탭)') + '">' + esc('복사하고 ' + shortName + ' 열기 ↗') + '</a>';
    }).join('');
    return '<div class="write-bridge" data-write-bridge="' + esc(key) + '">' +
      '<div class="write-bridge__bar">' +
        '<button class="write-toggle" type="button" data-write-toggle="' + esc(key) + '" aria-expanded="' + (open ? 'true' : 'false') + '" aria-controls="' + esc(pid) + '">' +
          '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17v3z"/><path d="M13.5 6.5l3 3"/></svg>' +
          '<span class="write-toggle__label">작성</span>' +
          '<span class="write-toggle__dots" aria-hidden="true">' + dots + '</span>' +
        '</button>' +
        '<span class="write-bridge__hint">공고 요약을 복사해 외부 작성 도우미로 연결</span>' +
      '</div>' +
      '<div class="write-panel" id="' + esc(pid) + '" data-write-panel="' + esc(key) + '"' + (open ? '' : ' hidden') + '>' +
        '<span class="write-panel__spectrum" aria-hidden="true">' + spectrum + '</span>' +
        '<p class="write-panel__notice">지원서는 직접 고민해서 작성하세요 · K-Grant Radar는 공고 요약만 복사해 외부 작성 도우미로 연결하는 중립 허브입니다.</p>' +
        '<div class="write-panel__partners">' + partnerCards + '</div>' +
        '<div class="write-panel__preview-wrap">' +
          '<span class="write-panel__label">복사될 공고 요약</span>' +
          '<pre class="write-panel__preview" data-write-preview="' + esc(key) + '">' + esc(preview) + '</pre>' +
          '<button class="write-panel__more" type="button" data-write-more="' + esc(key) + '" aria-expanded="false" aria-controls="' + esc(pid) + '-full">전체 요약 보기</button>' +
          '<pre class="write-panel__fulltext" id="' + esc(pid) + '-full" data-write-full="' + esc(key) + '" hidden>' + esc(text) + '</pre>' +
        '</div>' +
        '<div class="write-panel__actions">' +
          '<button class="btn write-panel__copy" type="button" data-write-copy="' + esc(key) + '" aria-label="공고 정보만 복사 — 클립보드에 복사">공고 정보만 복사</button>' +
          partnerButtons +
        '</div>' +
        '<p class="write-panel__status" role="status" aria-live="polite" data-write-status="' + esc(key) + '"></p>' +
      '</div>' +
    '</div>';
  }

  function legacyCopy(text) {
    try {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.setAttribute('aria-hidden', 'true');
      ta.style.position = 'fixed';
      ta.style.top = '0';
      ta.style.left = '-9999px';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      try { ta.setSelectionRange(0, text.length); } catch (e) {}
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      document.body.removeChild(ta);
      return ok;
    } catch (e) { return false; }
  }

  /* navigator.clipboard 우선 → 실패·미지원(비보안 컨텍스트·구형 웹뷰)이면 textarea + execCommand 폴백 */
  function copyTextToClipboard(text) {
    var value = String(text == null ? '' : text);
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      try {
        return navigator.clipboard.writeText(value)
          .then(function () { return true; })
          .catch(function () { return legacyCopy(value); });
      } catch (e) {
        return Promise.resolve(legacyCopy(value));
      }
    }
    return Promise.resolve(legacyCopy(value));
  }

  function findWritePanel(key) {
    return document.getElementById(writePanelId(key));
  }

  function toggleWritePanel(key) {
    var panel = findWritePanel(key);
    if (!panel) return;
    var open = !state.writeOpen[key];
    state.writeOpen[key] = open;
    panel.hidden = !open;
    var bridge = panel.closest('.write-bridge');
    var toggle = bridge ? $('[data-write-toggle]', bridge) : null;
    if (toggle) toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    announce(open
      ? '작성 도우미 패널을 열었습니다. 공고 요약을 복사해 외부 작성 도우미로 연결할 수 있습니다.'
      : '작성 도우미 패널을 닫았습니다.');
  }

  function writeTargetFor(key) {
    var raw = String(key || '');
    var cut = raw.indexOf(':');
    var kind = cut === -1 ? 'core' : raw.slice(0, cut);
    var id = cut === -1 ? raw : raw.slice(cut + 1);
    if (kind === 'live') {
      var items = (state.live && Array.isArray(state.live.items)) ? state.live.items : [];
      for (var i = 0; i < items.length; i++) {
        if (items[i].id === id) return { kind: 'live', item: items[i], text: K.liveWriteSummary(items[i], state.data, state.now) };
      }
      return null;
    }
    var grants = (state.data && Array.isArray(state.data.grants)) ? state.data.grants : [];
    for (var j = 0; j < grants.length; j++) {
      if (grants[j].id === id) return { kind: 'core', item: grants[j], text: K.writeSummary(grants[j], state.data, state.now) };
    }
    return null;
  }

  function showWriteFull(panel, show) {
    if (!panel) return;
    var pre = $('[data-write-full]', panel);
    var more = $('[data-write-more]', panel);
    if (pre) pre.hidden = !show;
    if (more) {
      more.setAttribute('aria-expanded', show ? 'true' : 'false');
      more.textContent = show ? '요약 접기' : '전체 요약 보기';
    }
  }

  function toggleWriteFull(button) {
    var panel = button.closest('.write-panel');
    var pre = panel ? $('[data-write-full]', panel) : null;
    if (!pre) return;
    showWriteFull(panel, pre.hidden);
  }

  function selectWriteText(key) {
    var panel = findWritePanel(key);
    var pre = panel ? $('[data-write-full]', panel) : null;
    if (!pre || !window.getSelection) return;
    try {
      showWriteFull(panel, true);
      var range = document.createRange();
      range.selectNodeContents(pre);
      var sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    } catch (e) { /* 선택 실패는 무시 */ }
  }

  function setWriteStatus(key, message, ok) {
    var panel = findWritePanel(key);
    var el = panel ? $('[data-write-status]', panel) : null;
    if (el) {
      el.textContent = message;
      el.classList.toggle('is-error', !ok);
    }
    toast(message);
    announce(message);
  }

  function handleWriteCopy(key) {
    var target = writeTargetFor(key);
    if (!target) return;
    copyTextToClipboard(target.text).then(function (ok) {
      if (ok) {
        setWriteStatus(key, '공고 정보 복사됨! 붙여넣기 하세요', true);
      } else {
        selectWriteText(key);
        setWriteStatus(key, '복사에 실패했습니다. 표시된 요약을 길게 눌러 직접 복사하세요.', false);
      }
    });
  }

  function handleWriteClick(e) {
    var toggle = e.target.closest('[data-write-toggle]');
    if (toggle) {
      toggleWritePanel(toggle.getAttribute('data-write-toggle'));
      return true;
    }
    var more = e.target.closest('[data-write-more]');
    if (more) {
      e.preventDefault();
      toggleWriteFull(more);
      return true;
    }
    var copy = e.target.closest('[data-write-copy]');
    if (copy) {
      e.preventDefault();
      handleWriteCopy(copy.getAttribute('data-write-copy'));
      return true;
    }
    var opener = e.target.closest('[data-write-open]');
    if (opener) {
      /* 앵커 기본 동작(새 탭 + noopener noreferrer)은 그대로 두고 복사만 먼저 실행한다 */
      handleWriteCopy(writeKey(opener.getAttribute('data-write-kind'), opener.getAttribute('data-write-id')));
      return true;
    }
    return false;
  }

  function cardHtml(row) {
    var g = row.grant;
    var ev = row.ev;
    var dl = row.dl;
    var saved = !!state.bookmarks[g.id];
    var factDeadline = deadlineFact(row);
    var difficulty = K.docDifficulty(g);
    var metaBits = [g.agency, g.ministry, g.category].filter(Boolean);
    if (g.policyTrack) metaBits.push('2027 8대 분류 · ' + g.policyTrack);
    var open = !!state.openDetails[g.id];
    var hintLines = K.matchHint(g, state.profile, state.keywords, state.now);
    var hintHtml = '<div class="match-hint"><span class="match-hint__label">내 프로필 핵심 포인트</span><ul>' +
      hintLines.map(function (line) { return '<li>' + esc(line) + '</li>'; }).join('') +
      '</ul></div>';

    var cycleLine = g.cycle.label + (g.cycle.nextWindow ? ' · 다음: ' + g.cycle.nextWindow : '');
    var exclusionHtml = (g.exclusions || []).length
      ? '<ul>' + g.exclusions.map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('') + '</ul>'
      : '<p class="subtle">공고문의 신청 제외 대상을 확인하세요.</p>';
    var notesHtml = (g.notes || []).length
      ? '<ul>' + g.notes.map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('') + '</ul>'
      : '';
    var relatedHtml = (g.related || []).length
      ? '<p class="subtle">함께 보기: ' + g.related.map(function (id) {
        var rel = state.data.grants.filter(function (x) { return x.id === id; })[0];
        return rel ? '<a href="#g-' + esc(id) + '" data-jump="' + esc(id) + '">' + esc(rel.name) + '</a>' : esc(id);
      }).join(', ') + '</p>'
      : '';
    var sourcesHtml = '<ul>' + g.sources.map(function (s) {
      return '<li><a href="' + esc(s.url) + '" target="_blank" rel="noopener">' + esc(s.title) + '</a></li>';
    }).join('') + '</ul>';

    var supportHtml =
      '<p><strong>' + esc(g.support.amount) + '</strong> · ' + esc(g.support.type) + '</p>' +
      '<p>' + esc(g.support.detail) + '</p>' +
      (g.scale ? '<p class="subtle">규모: ' + esc(g.scale) + '</p>' : '') +
      '<p class="subtle">자기부담: ' + esc(g.support.selfFunding) + '</p>';

    var eligibilityHtml =
      '<p class="subtle">' + esc(K.stageText(g.rules.age) || '') + ' · ' + esc(g.category) +
      (g.policyTrack ? ' · 2027 통합공고 8대 분류: ' + esc(g.policyTrack) : '') + '</p>' +
      '<ul>' + (g.rules.conditional || []).map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('') + '</ul>';

    var detail =
      '<details class="grant__detail"' + (open ? ' open' : '') + '>' +
      '<summary>자격·가점·구비서류 자세히 <span class="hint">' +
      esc(K.docProgress(g, state.docs[g.id] || {}).done + '/' + g.documents.length) + ' 서류' +
      (g.points && g.points.length ? ' · 가점' : '') + '</span></summary>' +
      '<div class="detail-grid">' +
      detailBlock('지원 내용', supportHtml) +
      detailBlock('자격·조건', eligibilityHtml) +
      pointsBlock(g) +
      detailBlock('신청 제외 대상', exclusionHtml) +
      docBlock(g) +
      detailBlock('일정·심사·중복 유의',
        '<p class="subtle">' + esc(cycleLine) + '</p>' +
        '<p><strong>심사:</strong> ' + esc(K.evaluationLabel(g)) +
        ((g.evaluation && g.evaluation.stages && g.evaluation.stages.length) ? ' — ' + esc(g.evaluation.stages.join(' → ')) : '') + '</p>' +
        '<p class="subtle">' + esc((g.evaluation && g.evaluation.note) || '') + '</p>' +
        '<p><strong>서류 난이도 ' + esc(difficulty.level) + '</strong> · ' + difficulty.count + '종' +
        (difficulty.note ? ' (' + esc(difficulty.note) + ')' : '') + '</p>' +
        notesHtml + relatedHtml, true) +
      detailBlock('출처 (공고 원문)', sourcesHtml + '<p class="subtle">기준: ' + esc(g.cycle.basis) + ' · 확인일 ' + esc(state.data.meta.checkedAt) + '</p>', true) +
      '</div></details>';

    return '<article class="grant' + (saved ? ' is-saved' : '') + '" id="g-' + esc(g.id) + '" data-id="' + esc(g.id) + '" data-level="' + ev.level + '">' +
      '<div class="grant__head">' +
        '<div>' +
          '<div class="grant__badges">' +
            badge(ev.level, ev.label) +
            (dl.kind === 'open' ? '<span class="badge badge--seal">' + esc(dl.label) + '</span>' : '') +
            (dl.kind === 'expected' ? '<span class="badge badge--soft">공고 대기</span>' : '') +
            (row.sc.matchedKeywords.length ? '<span class="badge badge--soft">키워드 ' + esc(row.sc.matchedKeywords.join('·')) + '</span>' : '') +
          '</div>' +
          '<h3 class="grant__name">' + esc(g.name) + '</h3>' +
          '<div class="grant__meta">' + metaBits.map(function (b) { return '<span>' + esc(b) + '</span>'; }).join('') + '</div>' +
        '</div>' +
        '<button class="star" type="button" data-star="' + esc(g.id) + '" aria-pressed="' + (saved ? 'true' : 'false') + '" aria-label="' + esc(g.name) + ' 관심 등록">' + (saved ? '★' : '☆') + '</button>' +
      '</div>' +
      '<div class="grant__body">' +
        '<p class="grant__summary">' + esc(g.summary) + '</p>' +
        hintHtml +
        '<dl class="facts">' +
          '<div class="fact"><dt>지원</dt><dd>' + esc(g.support.amount) + '</dd></div>' +
          '<div class="fact' + (factDeadline.hot ? ' fact--hot' : '') + '"><dt>마감</dt><dd>' + esc(factDeadline.text) + '</dd></div>' +
          '<div class="fact"><dt>심사</dt><dd>' + esc(K.evaluationLabel(g)) + '</dd></div>' +
          '<div class="fact"><dt>서류 난이도</dt><dd>' + esc(difficulty.level) + ' · ' + difficulty.count + '종</dd></div>' +
        '</dl>' +
        renderReasons(ev) +
      '</div>' +
      writePanelHtml('core', g) +
      detail +
      '</article>';
  }

  /* ---------------- 렌더: 실시간 공고 레이더 ---------------- */

  function liveDateText(iso) {
    return iso ? String(iso).slice(0, 10).replace(/-/g, '.') : '미정';
  }

  /* UTC ISO 시각을 KST 수집 기준일시로 표기 */
  function kstStamp(iso) {
    if (!iso) return '–';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso).slice(0, 10);
    try {
      var parts = {};
      new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', hour12: false
      }).formatToParts(d).forEach(function (p) { parts[p.type] = p.value; });
      return parts.year + '-' + parts.month + '-' + parts.day + ' ' + parts.hour + ':' + parts.minute + ' KST';
    } catch (e) {
      return String(iso).slice(0, 16).replace('T', ' ') + ' UTC';
    }
  }

  function liveDocState(id) {
    if (!id) return {};
    if (!state.liveDocs[id]) {
      var saved = store.get('kgr.livedocs.v1.' + id, null);
      state.liveDocs[id] = (saved && typeof saved === 'object' && !Array.isArray(saved)) ? saved : {};
    }
    return state.liveDocs[id];
  }

  function liveBriefHtml(it) {
    var rows = [];
    var target = String(it.target || '').trim();
    var support = String(it.support || '').trim();
    var excluded = String(it.excluded || '').trim();
    var category = String(it.category || '').trim();
    if (target) rows.push(['지원대상', target]);
    if (support) rows.push(['지원내용', support]);
    if (excluded) rows.push(['제외대상', excluded]);
    if (category) rows.push(['분야', category]);
    if (!rows.length) rows.push(['분야·대상', '목록 메타만 수집됨 — 공고 원문에서 확인']);
    return '<dl class="live-brief__list">' + rows.map(function (r) {
      return '<div><dt>' + esc(r[0]) + '</dt><dd>' + esc(r[1]) + '</dd></div>';
    }).join('') + '</dl>';
  }

  function liveDeepHtml(it) {
    var deep = K.liveDeepRead(it, state.profile, state.data, state.now);
    var docState = liveDocState(it.id);
    var done = deep.documents.filter(function (d) { return !!docState[d.id]; }).length;
    var total = deep.documents.length;
    var eligHtml = deep.eligibility.map(function (x) {
      return '<li data-type="' + esc(x.type) + '" data-check="' + esc(x.key) + '">' + esc(x.text) + '</li>';
    }).join('');
    var docRows = deep.documents.map(function (d) {
      var checked = !!docState[d.id];
      var link = d.url ? ' · <a href="' + esc(d.url) + '" target="_blank" rel="noopener">발급 바로가기 ↗</a>' : '';
      return '<label class="doc" data-done="' + (checked ? 'true' : 'false') + '">' +
        '<input type="checkbox" data-live-doc="' + esc(d.id) + '"' + (checked ? ' checked' : '') + '>' +
        '<span><span class="doc__name">' + esc(d.name) + '</span>' +
        '<span class="doc__meta">' + esc(d.where) + link + ' · ' + esc(d.note) + '</span></span>' +
        '<span class="doc__val">' + esc(d.validity) + '</span></label>';
    }).join('');
    var pointsHtml = deep.points.map(function (x) {
      return '<li data-type="' + esc(x.type) + '">' + esc(x.text) + '</li>';
    }).join('');
    var open = !!state.openLiveDetails[it.id];
    return '<details class="live-deep"' + (open ? ' open' : '') + '>' +
      '<summary>심층 판독 · 자격·우대·구비서류 보기 <span class="hint">' + esc(deep.category.label) +
        ' · 서류 <span class="live-deep__prog mono">' + done + '/' + total + '</span></span></summary>' +
      '<div class="live-deep__body">' +
        '<div class="detail-block"><h4>자격 판독 <small>참고</small></h4><ul class="verdict">' + eligHtml + '</ul></div>' +
        '<div class="detail-block"><h4>예상 구비서류 체크리스트</h4>' +
          '<div class="docs">' + (docRows || '<p class="subtle">예상 서류를 확인하지 못했습니다 — 공고 원문에서 확인하세요.</p>') + '</div>' +
          '<p class="subtle" style="margin-top:6px">분야·본문 유형 기반 예상 목록입니다. 체크 상태는 이 브라우저에만 저장되며 실제 제출서류는 공고 원문을 따릅니다.</p></div>' +
        '<div class="detail-block"><h4>우대·중복수혜 확인사항</h4><ul class="verdict">' + pointsHtml + '</ul>' +
          '<p class="subtle" style="margin-top:6px">실시간 공고는 가점 항목·점수 데이터를 제공하지 않습니다 — 가점 항목·점수는 공고 원문 가점표에서 확인하세요.</p></div>' +
        '<p class="subtle live-deep__note">수집된 본문·유형 기반 참고 판독입니다. 최종 신청 전 공고 원문을 확인하세요.</p>' +
      '</div></details>';
  }

  function liveCardHtml(row) {
    var it = row.item;
    var dl = row.dl;
    var scope = it.scope || 'central';
    var scopeLabel = K.SCOPE_LABEL[scope] || scope;
    var region = it.region || '전국';
    var sourceLabel = SOURCE_LABEL[it.source] || it.source || '공개 목록';
    var hintLines = K.liveHint(it, state.profile, state.keywords, state.now);
    var period = (it.starts_on || it.ends_on)
      ? liveDateText(it.starts_on) + ' ~ ' + liveDateText(it.ends_on)
      : '공고문 확인';
    var deadlineText = dl.kind === 'upcoming'
      ? dl.label + (it.starts_on ? ' · 시작 ' + liveDateText(it.starts_on) : '')
      : dl.label + (it.ends_on ? ' · ' + liveDateText(it.ends_on) : '');
    var facts = [
      { k: '마감', v: deadlineText, hot: dl.urgent || (dl.kind === 'open' && dl.dday !== null && dl.dday <= 21) },
      { k: '신청기간', v: period, hot: false },
      { k: '기관', v: it.organization || '공고문 확인', hot: false },
      { k: '출처', v: sourceLabel, hot: false }
    ];
    return '<article class="live-card" data-id="' + esc(it.id || '') + '" data-scope="' + esc(scope) +
      '" data-region="' + esc(region) + '" data-source="' + esc(it.source || '') + '" data-status="' + esc(dl.kind) + '">' +
      '<div class="live-card__head">' +
        '<div class="grant__badges">' +
          '<span class="badge badge--scope badge--scope-' + esc(scope) + '">' + esc(scopeLabel) + '</span>' +
          '<span class="badge badge--soft">' + esc(region) + '</span>' +
          (dl.kind === 'open' ? '<span class="badge badge--seal">' + esc(dl.label) + '</span>' : '') +
          (dl.kind === 'upcoming' ? '<span class="badge badge--upcoming">접수 예정</span>' : '') +
          (dl.kind === 'unknown' ? '<span class="badge badge--soft">마감일 미정</span>' : '') +
          '<span class="badge badge--soft">' + esc(sourceLabel) + '</span>' +
        '</div>' +
        '<h3 class="live-card__title"><a href="' + esc(it.url || '#') + '" target="_blank" rel="noopener">' + esc(it.title) + ' ↗</a></h3>' +
        '<div class="grant__meta">' +
          [it.organization, it.category, it.agency_type].filter(Boolean).map(function (b) { return '<span>' + esc(b) + '</span>'; }).join('') +
        '</div>' +
      '</div>' +
      '<div class="grant__body">' +
        '<div class="match-hint"><span class="match-hint__label">내 프로필 핵심 포인트</span><ul>' +
          hintLines.map(function (line) { return '<li>' + esc(line) + '</li>'; }).join('') +
        '</ul></div>' +
        '<div class="live-brief"><span class="match-hint__label">지원대상/분야 요약</span>' + liveBriefHtml(it) + '</div>' +
        '<dl class="facts">' +
          facts.map(function (f) {
            return '<div class="fact' + (f.hot ? ' fact--hot' : '') + '"><dt>' + esc(f.k) + '</dt><dd>' + esc(f.v) + '</dd></div>';
          }).join('') +
        '</dl>' +
      '</div>' +
      writePanelHtml('live', it) +
      liveDeepHtml(it) +
      '</article>';
  }

  function renderLive() {
    if (!state.live) return;
    var liveUi = state.ui.live;
    var loc = state.profile.location && state.profile.location !== 'all' ? state.profile.location : null;
    var toggle = $('#myRegionToggle');
    if (!loc) {
      /* 전국/미정일 때만 비활성화하고, 저장된 체크 상태는 지우지 않는다 */
      if (toggle) { toggle.disabled = true; toggle.checked = !!liveUi.onlyMyRegion; }
    } else if (toggle) {
      toggle.disabled = false;
      toggle.checked = !!liveUi.onlyMyRegion;
    }
    var echo = $('#myRegionEcho');
    if (echo) echo.textContent = '소재지: ' + (loc || '전국/미정') + (loc && liveUi.onlyMyRegion ? ' · 전국 공고 포함' : '');

    $$('#agencyChips .chip').forEach(function (chip) {
      chip.setAttribute('aria-pressed', chip.getAttribute('data-agency') === liveUi.agency ? 'true' : 'false');
    });
    $$('#statusChips .chip').forEach(function (chip) {
      chip.setAttribute('aria-pressed', chip.getAttribute('data-status') === (liveUi.status || 'all') ? 'true' : 'false');
    });

    var items = state.live.items || [];
    var rows = K.visibleLive(items, state.profile, state.keywords, liveUi, state.now);
    $('#liveList').innerHTML = rows.map(liveCardHtml).join('');
    $('#liveResultCount').textContent = rows.length;
    var baseRows = K.visibleLive(items, state.profile, state.keywords, Object.assign({}, liveUi, { status: 'all' }), state.now);
    var counts = { open: 0, upcoming: 0, unknown: 0, closed: 0 };
    baseRows.forEach(function (r) {
      if (counts[r.dl.kind] !== undefined) counts[r.dl.kind] += 1;
    });
    var summaryParts = ['접수중 ' + counts.open, '접수 예정 ' + counts.upcoming, '일정 미정 ' + counts.unknown];
    if (counts.closed) summaryParts.push('마감 ' + counts.closed);
    var summaryEl = $('#liveStatusSummary');
    if (summaryEl) summaryEl.textContent = summaryParts.join(' · ');
    $('#liveEmptyState').hidden = rows.length > 0;
    $('#liveCountN').textContent = items.length;
    var statLive = $('#statLive');
    if (statLive) statLive.textContent = items.length;
    $('#liveUpdatedAt').textContent = kstStamp(state.live.generated_at);
    var srcLabels = (state.live.sources || []).map(function (s) { return SOURCE_LABEL[s] || s; });
    $('#liveSourceNote').textContent = srcLabels.length ? '출처: ' + srcLabels.join(' · ') : '';
  }

  function setView(view) {
    state.ui.view = view === 'live' ? 'live' : 'core';
    var core = $('#coreView');
    var live = $('#liveView');
    if (core) core.hidden = state.ui.view !== 'core';
    if (live) live.hidden = state.ui.view !== 'live';
    $$('#viewTabs .view-tab').forEach(function (tab) {
      tab.setAttribute('aria-selected', tab.getAttribute('data-view') === state.ui.view ? 'true' : 'false');
    });
    if (state.ui.view === 'live') renderLive();
    announce(state.ui.view === 'live' ? '실시간 공고 레이더 ' + $('#liveResultCount').textContent + '건' : '핵심 공고 레이더 ' + $('#resultCount').textContent + '건');
  }

  /* ---------------- 렌더: 목록·통계 ---------------- */

  function computeRows() {
    return K.visibleGrants(state.data.grants, state.profile, state.keywords, state.bookmarks, state.ui, state.now);
  }

  function allRowsWithQuery() {
    return K.visibleGrants(state.data.grants, state.profile, state.keywords, state.bookmarks, { q: state.ui.q, filter: 'all', sort: 'fit' }, state.now);
  }

  function renderList() {
    var rows = computeRows();
    $('#grants').innerHTML = rows.map(cardHtml).join('');
    $('#emptyState').hidden = rows.length > 0;
    $('#resultCount').textContent = rows.length;
    renderRadar(rows);
    updateStats();
  }

  function updateStats() {
    var all = state.data.grants.map(function (g) {
      return {
        g: g,
        ev: K.evaluate(g, state.profile),
        dl: K.deadlineInfo(g, state.now)
      };
    });
    var open = all.filter(function (x) { return x.dl.kind === 'open' || x.dl.kind === 'rolling'; }).length;
    var fit = all.filter(function (x) { return x.ev.level === 'ok' || x.ev.level === 'cond'; }).length;
    var saved = Object.keys(state.bookmarks).filter(function (id) { return state.bookmarks[id]; }).length;

    $('#statTotal').textContent = all.length;
    $('#statOpen').textContent = open;
    $('#statFit').textContent = fit;
    $('#statSaved').textContent = saved;

    var qRows = allRowsWithQuery();
    $('#tabAllN').textContent = qRows.length;
    $('#tabOpenN').textContent = qRows.filter(function (r) { return r.dl.kind === 'open' || r.dl.kind === 'rolling'; }).length;
    $('#tabFitN').textContent = qRows.filter(function (r) { return r.ev.level === 'ok' || r.ev.level === 'cond'; }).length;
    $('#tabSavedN').textContent = qRows.filter(function (r) { return !!state.bookmarks[r.grant.id]; }).length;
  }

  /* ---------------- 렌더: 파이프라인 ---------------- */

  function renderPipeline() {
    var track = $('#pipelineTrack');
    var p = state.profile;
    track.innerHTML = state.data.stages.map(function (s) {
      return '<div class="stage-track__item" data-stage="' + s.id + '" data-active="' + (s.id === p.age ? 'true' : 'false') + '">' +
        '<b>' + esc(s.label) + '</b><span>' + esc(s.range) + '</span></div>';
    }).join('');

    var rules = state.data.pipeline.rules.slice();
    if (p.running) {
      rules.unshift({
        title: '지금 수행 중인 사업이 있습니다',
        detail: '중앙부처 창업사업화 지원사업을 수행 중이면 같은 해 다른 창업사업화 사업에 선정될 수 없습니다. 지자체 사업은 예외로 신청할 수 있습니다.',
        hot: true
      });
    }
    if (p.history >= 2) {
      rules.unshift({
        title: '창업사업화 수혜 ' + p.history + '회',
        detail: '3회째 선정되면 이후 초기창업패키지·창업도약패키지·창업중심대학 신청이 막힙니다. 이번 선택이 마지막일 수 있습니다.',
        hot: true
      });
    }
    $('#pipelineRules').innerHTML = rules.map(function (r) {
      return '<div class="rule' + (r.hot ? ' rule--hot' : '') + '"><h5>' + esc(r.title) + '</h5><p>' + esc(r.detail) + '</p></div>';
    }).join('');
  }

  /* ---------------- 렌더: 키워드 ---------------- */

  function renderChips() {
    var custom = state.keywords.filter(function (k) { return RECOMMENDED.indexOf(k) === -1; });
    var html = RECOMMENDED.map(function (k) {
      var on = state.keywords.indexOf(k) !== -1;
      return '<button type="button" class="chip" data-kw="' + esc(k) + '" aria-pressed="' + (on ? 'true' : 'false') + '">' + esc(k) + '</button>';
    }).join('');
    html += custom.map(function (k) {
      return '<button type="button" class="chip" data-kw="' + esc(k) + '" aria-pressed="true">' + esc(k) + ' <span class="chip__x" aria-hidden="true">×</span></button>';
    }).join('');
    $('#chipList').innerHTML = html;
    $('#chipHelp').textContent = state.keywords.length
      ? state.keywords.length + '개 키워드로 스캔 중'
      : '칩을 누르면 레이더가 다시 스캔합니다';
  }

  /* ---------------- 상호작용 ---------------- */

  function refresh(full) {
    syncProfileUI();
    renderChips();
    renderPipeline();
    if (full) renderList();
    else renderList();
    renderLive();
  }

  function setProfileField(field, value) {
    if (field === 'history') state.profile.history = Number(value);
    else state.profile[field] = value;
    saveProfile();
    refresh(true);
    announce('조건이 바뀌었습니다. ' + K.profileSummary(state.profile));
  }

  function setLocation(value) {
    state.profile.location = K.REGION_BUCKETS.indexOf(value) !== -1 ? value : 'all';
    if (state.profile.location !== 'all') {
      /* 시·도 선택 시 기존 수도권/비수도권 구분도 맞춰 준다 (서울·경기·인천 = 수도권) */
      state.profile.region = K.CAPITAL_REGIONS.indexOf(value) !== -1 ? 'capital' : 'noncapital';
    }
    saveProfile();
    refresh(true);
    announce('소재지가 바뀌었습니다. ' + K.profileSummary(state.profile));
  }

  function toggleCert(cert) {
    var idx = state.profile.certs.indexOf(cert);
    if (idx === -1) state.profile.certs.push(cert);
    else state.profile.certs.splice(idx, 1);
    saveProfile();
    refresh(true);
  }

  function toggleKeyword(kw) {
    kw = String(kw).trim();
    if (!kw) return;
    var idx = state.keywords.indexOf(kw);
    if (idx === -1) {
      if (state.keywords.length >= 12) { toast('키워드는 12개까지 저장됩니다.'); return; }
      state.keywords.push(kw);
    } else {
      state.keywords.splice(idx, 1);
    }
    saveKeywords();
    renderChips();
    renderList();
    announce('키워드 ' + state.keywords.length + '개. 검색 결과 ' + $('#resultCount').textContent + '건.');
  }

  function toggleBookmark(id) {
    if (state.bookmarks[id]) delete state.bookmarks[id];
    else state.bookmarks[id] = true;
    saveBookmarks();
    renderList();
    var g = state.data.grants.filter(function (x) { return x.id === id; })[0];
    toast(state.bookmarks[id] ? (g ? g.name : '사업') + '을 관심에 담았습니다.' : '관심에서 뺐습니다.');
  }

  function focusGrant(id, opts) {
    var el = document.getElementById('g-' + id);
    if (!el) {
      state.ui.q = '';
      state.ui.filter = 'all';
      syncTabs();
      renderList();
      el = document.getElementById('g-' + id);
    }
    if (!el) return;
    var details = $('details', el);
    if (details) details.open = true;
    state.openDetails[id] = true;
    $$('.grant.is-focus').forEach(function (n) { n.classList.remove('is-focus'); });
    el.classList.add('is-focus');
    el.scrollIntoView({ behavior: opts && opts.instant ? 'auto' : 'smooth', block: 'start' });
    if (!opts || !opts.silent) toast('레이더 포착: ' + (state.data.grants.filter(function (g) { return g.id === id; })[0] || {}).name);
    $$('.blip.is-focus').forEach(function (n) { n.classList.remove('is-focus'); });
    var blip = $('.blip[data-id="' + id + '"]');
    if (blip) blip.classList.add('is-focus');
  }

  function syncTabs() {
    $$('#tabs .tab').forEach(function (tab) {
      tab.setAttribute('aria-selected', tab.getAttribute('data-filter') === state.ui.filter ? 'true' : 'false');
    });
  }

  function setFilter(filter) {
    state.ui.filter = filter;
    syncTabs();
    renderList();
  }

  /* ---------------- 이벤트 ---------------- */

  function bindEvents() {
    /* 프로필 세그먼트 */
    $$('[data-field]').forEach(function (group) {
      if (group.tagName === 'SELECT') return;
      group.addEventListener('click', function (e) {
        var btn = e.target.closest('button[data-value]');
        if (!btn) return;
        setProfileField(group.getAttribute('data-field'), btn.getAttribute('data-value'));
      });
    });

    $('#revenueSelect').addEventListener('change', function (e) { setProfileField('revenue', e.target.value); });
    $('#employeeSelect').addEventListener('change', function (e) { setProfileField('employees', e.target.value); });
    $('#locationSelect').addEventListener('change', function (e) { setLocation(e.target.value); });

    /* 레이더 보기 전환 (핵심 18종 ↔ 실시간 공고) */
    $('#viewTabs').addEventListener('click', function (e) {
      var tab = e.target.closest('.view-tab');
      if (tab) setView(tab.getAttribute('data-view'));
    });

    /* 실시간 공고 기관 필터 칩 */
    $('#agencyChips').addEventListener('click', function (e) {
      var chip = e.target.closest('[data-agency]');
      if (!chip) return;
      state.ui.live.agency = chip.getAttribute('data-agency');
      renderLive();
      announce('실시간 공고 ' + $('#liveResultCount').textContent + '건');
    });

    /* 실시간 공고 상태 필터 칩 (전체 / 접수중 / 접수 예정) */
    var statusChips = $('#statusChips');
    if (statusChips) {
      statusChips.addEventListener('click', function (e) {
        var chip = e.target.closest('[data-status]');
        if (!chip) return;
        state.ui.live.status = chip.getAttribute('data-status') || 'all';
        renderLive();
        announce('실시간 공고 ' + $('#liveResultCount').textContent + '건');
      });
    }

    /* 내 지역만 보기 토글 */
    $('#myRegionToggle').addEventListener('change', function (e) {
      if (!state.profile.location || state.profile.location === 'all') {
        e.target.checked = false;
        toast('먼저 내 조건에서 사업자 소재지(시·도)를 선택하세요.');
        return;
      }
      state.ui.live.onlyMyRegion = e.target.checked;
      renderLive();
      announce('내 지역(' + state.profile.location + ') 공고 ' + $('#liveResultCount').textContent + '건');
    });

    /* 실시간 공고 심층 판독: 예상 구비서류 체크 저장 */
    $('#liveList').addEventListener('change', function (e) {
      var target = e.target;
      if (!target.matches || !target.matches('[data-live-doc]')) return;
      var card = target.closest('.live-card');
      if (!card) return;
      var id = card.getAttribute('data-id');
      var docs = liveDocState(id);
      var docId = target.getAttribute('data-live-doc');
      if (target.checked) docs[docId] = true;
      else delete docs[docId];
      store.set('kgr.livedocs.v1.' + id, docs);
      var label = target.closest('.doc');
      if (label) label.setAttribute('data-done', target.checked ? 'true' : 'false');
      var deep = $('.live-deep', card);
      var all = deep ? $$('[data-live-doc]', deep) : [];
      var done = all.filter(function (x) { return x.checked; }).length;
      var prog = deep ? $('.live-deep__prog', deep) : null;
      if (prog) prog.textContent = done + '/' + all.length;
      announce('구비서류 체크 ' + done + '/' + all.length);
    });

    $('#liveList').addEventListener('toggle', function (e) {
      var d = e.target;
      if (!d.matches || !d.matches('details.live-deep')) return;
      var card = d.closest('.live-card');
      if (!card) return;
      state.openLiveDetails[card.getAttribute('data-id')] = d.open;
    }, true);

    /* 실시간 공고 검색 */
    var liveSearchTimer = null;
    $('#liveSearchInput').addEventListener('input', function (e) {
      var value = e.target.value;
      clearTimeout(liveSearchTimer);
      liveSearchTimer = setTimeout(function () {
        state.ui.live.q = value;
        renderLive();
        announce('실시간 공고 검색 결과 ' + $('#liveResultCount').textContent + '건');
      }, 140);
    });

    $('#certChips').addEventListener('click', function (e) {
      var btn = e.target.closest('[data-cert]');
      if (btn) toggleCert(btn.getAttribute('data-cert'));
    });

    $('[data-bool="running"]').addEventListener('change', function (e) { state.profile.running = e.target.checked; saveProfile(); refresh(true); });
    $('[data-bool="taxDelinquent"]').addEventListener('change', function (e) { state.profile.taxDelinquent = e.target.checked; saveProfile(); refresh(true); });
    $('[data-bool="onlyRental"]').addEventListener('change', function (e) { state.profile.onlyRental = e.target.checked; saveProfile(); refresh(true); });
    $('[data-bool="newIndustry"]').addEventListener('change', function (e) { state.profile.newIndustry = e.target.checked; saveProfile(); refresh(true); });

    $('#profileReset').addEventListener('click', function () {
      state.profile = Object.assign({}, DEFAULT_PROFILE);
      saveProfile();
      refresh(true);
      toast('내 조건을 초기화했습니다.');
    });

    /* 키워드 */
    $('#chipList').addEventListener('click', function (e) {
      var btn = e.target.closest('[data-kw]');
      if (btn) toggleKeyword(btn.getAttribute('data-kw'));
    });
    $('#chipAdd').addEventListener('click', addCustomKeyword);
    $('#chipInput').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); addCustomKeyword(); }
    });

    /* 검색 */
    var searchTimer = null;
    $('#searchInput').addEventListener('input', function (e) {
      var value = e.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(function () {
        state.ui.q = value;
        renderList();
        announce('검색 결과 ' + $('#resultCount').textContent + '건');
      }, 140);
    });

    /* 탭 */
    $('#tabs').addEventListener('click', function (e) {
      var tab = e.target.closest('.tab');
      if (tab) setFilter(tab.getAttribute('data-filter'));
    });

    /* 정렬 */
    $('#sortSelect').value = state.ui.sort;
    $('#sortSelect').addEventListener('change', function (e) {
      state.ui.sort = e.target.value;
      store.set('kgr.sort.v1', state.ui.sort);
      renderList();
    });

    /* 실시간 공고 카드: 작성 브리지 토글·복사 */
    $('#liveList').addEventListener('click', function (e) {
      handleWriteClick(e);
    });

    /* 카드 내부 */
    $('#grants').addEventListener('click', function (e) {
      if (handleWriteClick(e)) return;
      var star = e.target.closest('[data-star]');
      if (star) {
        e.preventDefault();
        toggleBookmark(star.getAttribute('data-star'));
        return;
      }
      var jump = e.target.closest('[data-jump]');
      if (jump) {
        e.preventDefault();
        focusGrant(jump.getAttribute('data-jump'));
        return;
      }
    });

    $('#grants').addEventListener('change', function (e) {
      var target = e.target;
      if (target.matches('[data-point]')) {
        var card = target.closest('.grant');
        var id = card.getAttribute('data-id');
        var checked = state.points[id] || {};
        if (target.checked) checked[target.getAttribute('data-point')] = true;
        else delete checked[target.getAttribute('data-point')];
        savePoints(id, checked);
        var grant = state.data.grants.filter(function (g) { return g.id === id; })[0];
        var total = K.pointsTotal(grant, checked);
        var out = $('[data-point-total="' + id + '"]', card);
        if (out) out.textContent = total.capped;
        announce('예상 가점 ' + total.capped + '점');
        return;
      }
      if (target.matches('[data-doc]')) {
        var dcard = target.closest('.grant');
        var did = dcard.getAttribute('data-id');
        var docs = state.docs[did] || {};
        if (target.checked) docs[target.getAttribute('data-doc')] = true;
        else delete docs[target.getAttribute('data-doc')];
        saveDocs(did, docs);
        var label = target.closest('.doc');
        if (label) label.setAttribute('data-done', target.checked ? 'true' : 'false');
        var g2 = state.data.grants.filter(function (g) { return g.id === did; })[0];
        var prog = K.docProgress(g2, docs);
        var bar = $('.doc-progress .bar i', dcard);
        if (bar) bar.style.width = prog.pct + '%';
        var nums = $$('.doc-progress .mono', dcard);
        if (nums[0]) nums[0].textContent = prog.done + '/' + prog.total;
        if (nums[1]) nums[1].textContent = prog.pct + '%';
        var hint = $('details.grant__detail > summary .hint', dcard);
        if (hint) hint.textContent = prog.done + '/' + prog.total + ' 서류' + (g2.points && g2.points.length ? ' · 가점' : '');
        announce('서류 ' + prog.done + '/' + prog.total + ' 완료');
      }
    });

    $('#grants').addEventListener('toggle', function (e) {
      var d = e.target;
      if (!d.matches || !d.matches('details.grant__detail')) return;
      var card = d.closest('.grant');
      if (!card) return;
      state.openDetails[card.getAttribute('data-id')] = d.open;
    }, true);

    /* 레이더 블립 */
    var blips = $('#radarBlips');
    blips.addEventListener('click', function (e) {
      var blip = e.target.closest('.blip');
      if (blip) focusGrant(blip.getAttribute('data-id'));
    });
    blips.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      var blip = e.target.closest('.blip');
      if (!blip) return;
      e.preventDefault();
      focusGrant(blip.getAttribute('data-id'));
    });

    /* 테마 */
    $('#themeToggle').addEventListener('click', function () {
      var next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
      document.documentElement.dataset.theme = next;
      store.set('kgr.theme.v1', next);
      $('#themeLabel').textContent = next === 'light' ? '다크' : '라이트';
      var meta = document.querySelector('meta[name="theme-color"]:not([media])');
      if (meta) meta.setAttribute('content', next === 'light' ? '#f3efe6' : '#060c13');
    });

    /* 해시 딥링크 */
    window.addEventListener('hashchange', function () {
      var m = /^#g-(.+)$/.exec(location.hash);
      if (m) focusGrant(m[1], { silent: true });
    });
  }

  function addCustomKeyword() {
    var input = $('#chipInput');
    var value = input.value.trim();
    if (!value) return;
    if (state.keywords.indexOf(value) === -1) toggleKeyword(value);
    else toast('이미 추가된 키워드입니다.');
    input.value = '';
  }

  /* ---------------- 설치·서비스워커 ---------------- */

  function setupPwa() {
    var note = document.createElement('div');
    note.className = 'install-note';
    note.id = 'installNote';
    note.textContent = '홈 화면에 추가하려면 브라우저 메뉴에서 "앱 설치" 또는 "홈 화면에 추가"를 선택하세요.';
    var host = $('#radarCard');
    if (host) host.appendChild(note);

    /* event.preventDefault()를 호출하지 않는다 — 크롬 자동 설치 배너를 막지 않기 위함 */
    window.addEventListener('beforeinstallprompt', function () {
      note.classList.add('is-on');
    });
    window.addEventListener('appinstalled', function () {
      note.classList.remove('is-on');
      toast('홈 화면에 추가되었습니다.');
    });

    if ('serviceWorker' in navigator && (location.protocol === 'https:' || location.hostname === 'localhost' || location.hostname === '127.0.0.1')) {
      window.addEventListener('load', function () {
        navigator.serviceWorker.register('sw.js').catch(function () { /* 오프라인 캐시는 없어도 동작 */ });
      });
    }
  }

  /* ---------------- 부트 ---------------- */

  function updateThemeLabel() {
    $('#themeLabel').textContent = document.documentElement.dataset.theme === 'light' ? '다크' : '라이트';
  }

  function stripTemporalForTest() {}

  function boot() {
    restore();
    fillSelects();
    buildGrid();
    syncProfileUI();
    updateThemeLabel();
    bindEvents();
    setupPwa();

    $('#basisDate').textContent = '–';

    fetch(DATA_URL, { cache: 'no-cache' })
      .then(function (res) {
        if (!res.ok) throw new Error('HTTP ' + res.status);
        return res.json();
      })
      .then(function (data) {
        state.data = data;
        window.__KGR_DATA__ = data;
        state.now = new Date();
        $('#basisDate').textContent = (data.meta && data.meta.checkedAt) || '–';
        var coreN = document.querySelector('#viewTabCore .n');
        if (coreN) coreN.textContent = data.grants.length;

        var params = new URLSearchParams(location.search);
        var preset = params.get('filter');
        if (preset && ['all', 'open', 'fit', 'saved'].indexOf(preset) !== -1) {
          state.ui.filter = preset;
          syncTabs();
        }
        var kw = params.get('kw');
        if (kw && state.keywords.indexOf(kw) === -1 && state.keywords.length < 12) {
          state.keywords.push(kw);
          renderChips();
        }
        state.data.grants.forEach(function (g) {
          var p = store.get('kgr.points.v1.' + g.id, null);
          if (p && typeof p === 'object') state.points[g.id] = p;
          var d = store.get('kgr.docs.v1.' + g.id, null);
          if (d && typeof d === 'object') state.docs[g.id] = d;
        });
        $('#statTotal').textContent = data.grants.length;
        renderChips();
        renderPipeline();
        renderList();
        var m = /^#g-(.+)$/.exec(location.hash);
        if (m) setTimeout(function () { focusGrant(m[1], { silent: true, instant: true }); }, 60);
        if (!data.grants.length) {
          $('#grants').innerHTML = '<div class="empty"><b>데이터가 비어 있습니다</b>data/grants.json을 확인하세요.</div>';
        }
        /* 실시간 공고(지자체·TP·창경)는 별도 파일 — 없거나 실패해도 핵심 레이더는 동작 */
        return fetch(LIVE_URL, { cache: 'no-cache' })
          .then(function (res) { return res.ok ? res.json() : null; })
          .catch(function () { return null; });
      })
      .then(function (live) {
        state.live = (live && Array.isArray(live.items))
          ? live
          : { generated_at: '', sources: [], items: [] };
        window.__KGR_LIVE__ = state.live;
        renderLive();
      })
      .catch(function (err) {
        $('#grants').innerHTML = '<div class="empty"><b>데이터를 불러오지 못했습니다</b>' +
          'HTTP 서버로 열어 주세요(예: <code>python3 -m http.server</code>). 오류: ' + esc(err.message) + '</div>';
        $('#radarCount').textContent = '데이터 없음';
      });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();

  /* 테스트에서 내부 상태를 읽을 수 있게 최소 노출 */
  window.__KGR_APP__ = {
    state: state, focusGrant: focusGrant, computeRows: computeRows, setView: setView, renderLive: renderLive,
    toggleWritePanel: toggleWritePanel, handleWriteCopy: handleWriteCopy, copyTextToClipboard: copyTextToClipboard
  };
})();
