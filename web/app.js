/* 살림줍줍 특가 보드 — 정적 데이터(data/deals.json)를 요일별 탭으로 그린다. */
(function () {
  'use strict';

  var DATA_URL = 'data/deals.json';
  var WEEK = ['월', '화', '수', '목', '금', '토', '일'];
  var TABS = [{ key: 'today', label: '오늘' }].concat(WEEK.map(function (w) {
    return { key: w, label: w };
  }));

  var state = { data: null, deals: [], tab: 'today' };

  function $(id) { return document.getElementById(id); }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function safeUrl(u) {
    return typeof u === 'string' && /^https?:\/\//i.test(u) ? u : '';
  }

  function fmtUpdated(iso) {
    try {
      var d = new Date(iso);
      if (isNaN(d.getTime())) return '';
      var p = {};
      new Intl.DateTimeFormat('ko-KR', {
        timeZone: 'Asia/Seoul', month: 'numeric', day: 'numeric',
        hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
      }).formatToParts(d).forEach(function (x) { p[x.type] = x.value; });
      return (p.month + '/' + p.day + ' ' + p.hour + ':' + p.minute + ' KST');
    } catch (e) {
      return '';
    }
  }

  function shortTime(d) {
    var m = /(\d{1,2}):(\d{2})/.exec(d.posted_display || '');
    return m ? (('0' + m[1]).slice(-2) + ':' + m[2]) : '';
  }

  function dateLabel(d) {
    var parts = String(d.date || '').split('-');
    if (parts.length !== 3) return d.date || '';
    return Number(parts[1]) + '월 ' + Number(parts[2]) + '일 (' + d.weekday + '요일)';
  }

  /* ---------- 탭별 목록 ---------- */
  var BUCKET_RANK = { main: 0, mid: 1, bait: 2 };

  function bucketRank(d) {
    return Object.prototype.hasOwnProperty.call(BUCKET_RANK, d.price_bucket) ? BUCKET_RANK[d.price_bucket] : 1;
  }

  /* 오늘 탭은 날짜와 상관없이 지금 살아 있는 특가 전부 — 본 게임 → 중간가 → 미끼, 같은 가격대는 높은 가격 순 */
  function dealsForToday() {
    return state.deals.slice().sort(function (a, b) {
      var r = bucketRank(a) - bucketRank(b);
      if (r) return r;
      var pa = typeof a.price_krw === 'number' ? a.price_krw : 0;
      var pb = typeof b.price_krw === 'number' ? b.price_krw : 0;
      if (pb !== pa) return pb - pa;
      return String(b.posted_at || '').localeCompare(String(a.posted_at || ''));
    });
  }

  function dealsForTab(key) {
    var deals = state.deals;
    if (key === 'today') {
      return dealsForToday();
    }
    var idx = WEEK.indexOf(key);
    if (idx < 0) return [];
    var list = deals.filter(function (d) { return d.weekday_num === idx; });
    if (!list.length) return [];
    var latest = list.reduce(function (m, d) { return d.date > m ? d.date : m; }, '');
    return list.filter(function (d) { return d.date === latest; });
  }

  /* ---------- 탭 ---------- */
  function renderTabs() {
    var tabs = $('tabs');
    tabs.textContent = '';
    TABS.forEach(function (t) {
      var count = dealsForTab(t.key).length;
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'tab';
      b.setAttribute('role', 'tab');
      b.setAttribute('aria-selected', t.key === state.tab ? 'true' : 'false');
      b.setAttribute('aria-controls', 'cards');
      b.tabIndex = t.key === state.tab ? 0 : -1;
      b.dataset.key = t.key;
      b.appendChild(document.createTextNode(t.label));
      if (count > 0) b.appendChild(el('span', 'cnt', String(count)));
      b.addEventListener('click', function () { selectTab(t.key, true); });
      b.addEventListener('keydown', onTabKey);
      tabs.appendChild(b);
    });
  }

  function onTabKey(ev) {
    var i = TABS.findIndex(function (t) { return t.key === state.tab; });
    var next = -1;
    if (ev.key === 'ArrowRight') next = (i + 1) % TABS.length;
    else if (ev.key === 'ArrowLeft') next = (i - 1 + TABS.length) % TABS.length;
    else if (ev.key === 'Home') next = 0;
    else if (ev.key === 'End') next = TABS.length - 1;
    if (next < 0) return;
    ev.preventDefault();
    selectTab(TABS[next].key, true);
    var btn = $('tabs').querySelector('.tab[data-key="' + TABS[next].key + '"]');
    if (btn) btn.focus();
  }

  function selectTab(key, pushHash) {
    state.tab = key;
    if (pushHash) {
      try {
        var url = key === 'today' ? location.pathname + location.search : '#' + encodeURIComponent(key);
        history.replaceState(null, '', url);
      } catch (e) { /* ignore */ }
    }
    renderTabs();
    renderList();
  }

  /* ---------- 카드 ---------- */
  var SVG_NS = 'http://www.w3.org/2000/svg';

  /* 가격 블록에 겹쳐 그리는 한 획 빨간 화살표 (장식, aria-hidden).
     원가 왼쪽 위에서 오른쪽 아래로 대각선 관통(취소선) → 오른쪽 끝에서 왼쪽 아래로 꺾어
     할인가 중앙~오른쪽 위를 향해 꽂힌다. 선 좌표는 글자 폭을 재서 drawPriceArrow 가 채운다. */
  function buildPriceArrow() {
    var svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('class', 'price-arrow-svg');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    var line = document.createElementNS(SVG_NS, 'path');
    line.setAttribute('class', 'arrow-line');
    svg.appendChild(line);
    var head = document.createElementNS(SVG_NS, 'path');
    head.setAttribute('class', 'arrow-head');
    svg.appendChild(head);
    return svg;
  }

  function round1(n) { return Math.round(n * 10) / 10; }

  function drawPriceArrow(block) {
    var svg = block.querySelector('.price-arrow-svg');
    var orig = block.querySelector('.price-orig');
    // 할인가 숫자만(.price-deal) 잰다 — 오른쪽에 붙는 -OO% 는 화살표 기준에서 뺀다
    var sale = block.querySelector('.price-deal');
    if (!svg || !orig || !sale) return;
    var w = block.offsetWidth;
    var h = block.offsetHeight;
    if (!w || !h) return;
    var oL = orig.offsetLeft, oT = orig.offsetTop, oW = orig.offsetWidth, oH = orig.offsetHeight;
    var sL = sale.offsetLeft, sT = sale.offsetTop, sW = sale.offsetWidth;

    // ① 원가 왼쪽 위 → 오른쪽 끝 아래로 비스듬히 관통(취소선)
    var x0 = oL - 1;
    var y0 = oT + oH * 0.10;
    var vx = oL + oW + 5;
    var vy = oT + oH * 0.90;
    // ② 꺾임 — 할인가 중앙~오른쪽 위를 향해 왼쪽 아래로
    var tx = sL + sW * 0.62;
    var ty = sT - 2;

    var dx = tx - vx, dy = ty - vy;
    var len = Math.sqrt(dx * dx + dy * dy) || 1;
    var ux = dx / len, uy = dy / len;
    var px = -uy, py = ux;            // 진행 방향의 수직 벡터
    var headLen = 11, headHalf = 5.6;
    var bx = tx - ux * headLen, by = ty - uy * headLen;
    var c1x = bx + px * headHalf, c1y = by + py * headHalf;
    var c2x = bx - px * headHalf, c2y = by - py * headHalf;
    // 선은 화살촉 안쪽까지만 — 촉 끝이 뾰족하게 보이도록
    var ex = tx - ux * (headLen * 0.55), ey = ty - uy * (headLen * 0.55);

    svg.setAttribute('viewBox', '0 0 ' + w + ' ' + h);
    svg.setAttribute('width', w);
    svg.setAttribute('height', h);
    svg.querySelector('.arrow-line').setAttribute('d',
      'M' + round1(x0) + ' ' + round1(y0) +
      ' L' + round1(vx) + ' ' + round1(vy) +
      ' L' + round1(ex) + ' ' + round1(ey));
    svg.querySelector('.arrow-head').setAttribute('d',
      'M' + round1(tx) + ' ' + round1(ty) +
      ' L' + round1(c1x) + ' ' + round1(c1y) +
      ' L' + round1(c2x) + ' ' + round1(c2y) + ' Z');
  }

  function paintArrows(root) {
    requestAnimationFrame(function () {
      var blocks = root.querySelectorAll('.price-block');
      for (var i = 0; i < blocks.length; i++) drawPriceArrow(blocks[i]);
    });
  }

  function buildCard(d) {
    var card = el('article', 'card');

    var top = el('div', 'card-top');
    top.appendChild(el('span', 'badge badge-partner', '쿠팡 파트너스'));
    var st = shortTime(d);
    if (st) {
      var time = el('time', 'card-time', st);
      time.dateTime = d.posted_at || '';
      top.appendChild(time);
    }
    card.appendChild(top);

    // 할인 표시는 검증된 원가가 판매가보다 클 때만 — 원가·번개·퍼센트를 지어내지 않는다
    var saleKrw = (typeof d.price_krw === 'number' && d.price_krw > 0) ? d.price_krw : null;
    var origKrw = (typeof d.original_price_krw === 'number' && d.original_price_krw > 0) ? d.original_price_krw : null;
    var pct = (typeof d.discount_pct === 'number' && d.discount_pct > 0) ? d.discount_pct : null;
    var hasDiscount = !!(saleKrw && origKrw && origKrw > saleKrw && pct);

    // 상품명만 (할인율 배지는 상품명 옆에서 빼고 할인가 옆으로 옮겼다)
    var nameEl = el('h3', 'card-name');
    nameEl.appendChild(el('span', 'card-name-text', d.product_name || '상품명 없음'));
    card.appendChild(nameEl);

    if (hasDiscount) {
      // 위: 원가(진한 남색) → 아래: 할인가(빨강 굵은 글씨) — 그 위에 한 획 빨간 화살표 SVG를 겹쳐 그린다
      // (원가를 대각선으로 관통해 취소선 → 오른쪽 끝에서 꺾어 할인가 위로 꽂힘)
      var block = el('div', 'price-block');
      var orig = el('div', 'price-orig');
      orig.appendChild(el('span', 'price-orig-num', origKrw.toLocaleString('ko-KR') + '원'));
      block.appendChild(orig);
      // 할인가 줄: 할인가 숫자(.price-deal) + 바로 오른쪽에 -OO% 크게(.price-discount)
      var sale = el('div', 'price-sale');
      var deal = el('span', 'price-deal');
      deal.appendChild(el('span', 'price-sale-num', saleKrw.toLocaleString('ko-KR')));
      deal.appendChild(el('span', 'price-sale-won', '원'));
      sale.appendChild(deal);
      sale.appendChild(el('span', 'price-discount', '-' + pct + '%'));
      block.appendChild(sale);
      block.appendChild(buildPriceArrow());
      card.appendChild(block);
    } else {
      // 할인 없는 상품(정가 = 판매가)은 원가·번개 없이 판매가만 깔끔하게
      var price = el('p', 'card-price');
      if (saleKrw) {
        price.appendChild(el('span', 'price-num', saleKrw.toLocaleString('ko-KR')));
        price.appendChild(el('span', 'price-won', '원'));
      } else {
        price.appendChild(el('span', 'price-text', d.price_display || '가격 확인 필요'));
      }
      card.appendChild(price);
    }

    if (d.point_line) card.appendChild(el('p', 'card-point', d.point_line));

    var tags = el('div', 'card-tags');
    if (d.delivery) tags.appendChild(el('span', 'tag', d.delivery));
    if (d.discount) tags.appendChild(el('span', 'tag', d.discount));
    card.appendChild(tags);

    var meta = el('div', 'card-meta');
    if (d.posted_display) meta.appendChild(el('span', null, d.posted_display));
    card.appendChild(meta);

    var actions = el('div', 'card-actions');
    var url = safeUrl(d.partners_url);
    if (url) {
      var buy = el('a', 'cta cta-primary', '쿠팡 최저가 보기 →');
      buy.href = url;
      buy.target = '_blank';
      buy.rel = 'sponsored noopener noreferrer';
      actions.appendChild(buy);
      actions.appendChild(el('span', 'cta-note', '쿠팡 파트너스 제휴 링크'));
    }
    card.appendChild(actions);

    return card;
  }

  function makeEmpty(title, sub, emoji) {
    var box = el('div', 'empty');
    box.appendChild(el('div', 'empty-emoji', emoji || '🛒'));
    box.appendChild(el('p', 'empty-title', title));
    if (sub) box.appendChild(el('p', 'empty-sub', sub));
    return box;
  }

  function renderList() {
    var cardsEl = $('cards');
    var titleEl = $('dayTitle');
    var chipEl = $('dayChip');
    var noteEl = $('dayNote');
    cardsEl.textContent = '';
    cardsEl.setAttribute('aria-busy', 'false');
    chipEl.hidden = true;
    noteEl.hidden = true;

    var list = dealsForTab(state.tab);
    var isTodayTab = state.tab === 'today';

    if (!list.length) {
      titleEl.textContent = isTodayTab ? '오늘의 특가' : state.tab + '요일 특가';
      cardsEl.appendChild(makeEmpty(
        '아직 수집된 특가가 없어요',
        '매일 09·13·18·21시 자동 갱신',
        '🛒'
      ));
      return;
    }

    var first = list[0];
    if (isTodayTab) {
      titleEl.textContent = '오늘의 특가 · ' + list.length + '건';
      chipEl.textContent = '지금 구매 가능';
      chipEl.className = 'day-chip';
      chipEl.hidden = false;
    } else {
      titleEl.textContent = dateLabel(first) + ' · ' + list.length + '건';
      if (first.date === state.data.today) {
        chipEl.textContent = '오늘 진행 중';
        chipEl.className = 'day-chip';
        chipEl.hidden = false;
      } else {
        chipEl.textContent = '지난 요일 · 가격 변동 가능';
        chipEl.className = 'day-chip past';
        chipEl.hidden = false;
        noteEl.textContent = '지난 요일 특가예요. 품절·가격이 바뀌었을 수 있으니 구매 전에 꼭 확인하세요.';
        noteEl.hidden = false;
      }
    }

    list.forEach(function (d) { cardsEl.appendChild(buildCard(d)); });
    paintArrows(cardsEl);
  }

  /* ---------- 헤더·푸터 ---------- */
  function fillChrome(data) {
    var b = data.board || {};
    if (b.title) document.title = b.title + ' — 오늘의 쿠팡 특가';
    if (b.subtitle) $('tagline').textContent = b.subtitle;
    if (b.notice) {
      $('ftc').textContent = b.notice;
      $('ftcBar').textContent = b.notice;
    }
    var upd = fmtUpdated(data.generated_at);
    $('updated').textContent = upd ? ('최근 갱신 ' + upd) : '';

    var oc = $('openchat');
    var ocUrl = safeUrl(b.openchat_url);
    if (ocUrl) {
      oc.textContent = '';
      oc.appendChild(el('p', null, '오픈채팅방에서 새 특가를 가장 먼저 받아보세요'));
      var a = el('a', null, '오픈채팅방 입장 →');
      a.href = ocUrl;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      oc.appendChild(a);
      oc.hidden = false;
    } else {
      oc.hidden = true; // 링크 미정 — 허위 링크 금지, 자리만 숨겨 둔다
    }

    var closed = data.counts && typeof data.counts.closed === 'number' ? data.counts.closed : 0;
    var cc = $('closedCount');
    if (closed > 0) {
      cc.textContent = '종료·품절로 보드에서 내려간 특가 ' + closed + '건';
      cc.hidden = false;
    }
  }

  function init(data) {
    if (!data || !Array.isArray(data.deals)) throw new Error('bad data');
    // 제휴 링크가 있는 특가만 그린다 — 링크 없는 특가는 남 좋은 일이 되므로 숨긴다
    state.data = data;
    state.deals = data.deals.filter(function (d) {
      return d && d.status === 'active' && safeUrl(d.partners_url);
    });
    fillChrome(data);

    var hash = '';
    try { hash = decodeURIComponent((location.hash || '').replace(/^#/, '')); } catch (e) { hash = ''; }
    if (hash && TABS.some(function (t) { return t.key === hash; })) state.tab = hash;

    renderTabs();
    renderList();
  }

  function showError() {
    $('dayTitle').textContent = '특가 보드';
    $('cards').setAttribute('aria-busy', 'false');
    $('cards').textContent = '';
    $('cards').appendChild(makeEmpty(
      '특가 데이터를 불러오지 못했어요',
      '잠시 후 다시 열어 주세요',
      '⚠️'
    ));
  }

  function load() {
    fetch(DATA_URL, { cache: 'no-store' })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(init)
      .catch(showError);
  }

  // 화면 폭·글꼴이 바뀌면 화살표 좌표를 다시 잰다
  var resizeTick = 0;
  window.addEventListener('resize', function () {
    if (resizeTick) cancelAnimationFrame(resizeTick);
    resizeTick = requestAnimationFrame(function () {
      resizeTick = 0;
      var cardsEl = $('cards');
      if (cardsEl) paintArrows(cardsEl);
    });
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', load);
  } else {
    load();
  }
  window.addEventListener('load', function () {
    var cardsEl = $('cards');
    if (cardsEl) paintArrows(cardsEl);
  });
})();
