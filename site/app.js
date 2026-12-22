'use strict';
const KST = 9 * 3600e3, MIN = 60e3, HOUR = 3600e3, DAY = 864e5;
const CATS = { event: '이벤트', endgame: '엔드콘텐츠', pass: '패스', pickup: '픽업' };
const VIEWS = ['board', 'pickup', 'line', 'week', 'live'];
const WD = '일월화수목금토';
const $ = (id) => document.getElementById(id);

/* 공지에서 온 문자열은 항상 textContent로만 넣는다 */
function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === 'class') n.className = v;
    else if (k === 'style') n.style.cssText = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else if (k in n && k !== 'role') n[k] = v;
    else n.setAttribute(k, v);
  }
  n.append(...kids.flat().filter((x) => x != null && x !== false));
  return n;
}
const safeUrl = (u) => (/^https:\/\//.test(u || '') ? u : null);

/* ---------- 저장 상태 ---------- */
let mem = {};
try { mem = JSON.parse(localStorage.getItem('makcha') || '{}'); } catch { /* 저장소 차단 시 이번 방문에만 유지 */ }
const { done, week, hideDone, view, theme } = mem;
mem = { done: done || {}, week: week || {}, hideDone: !!hideDone, view: VIEWS.includes(view) ? view : 'board', theme, games: mem.games || [], cats: mem.cats || [] };   // games·cats가 비어 있으면 전체
const save = () => { try { localStorage.setItem('makcha', JSON.stringify(mem)); } catch { /* 위와 같음 */ } };
const toggleIn = (arr, v) => (arr.includes(v) ? arr.filter((x) => x !== v) : [...arr, v]);

/* ---------- 시간 ---------- */
const kst = (t) => new Date(t + KST);           // getUTC*로 읽으면 한국 시각
const pad = (n) => String(n).padStart(2, '0');
const day0 = (t) => Math.floor((t + KST) / DAY) * DAY - KST;
function fmt(t, dayOnly) {
  const d = kst(t);
  const s = `${d.getUTCMonth() + 1}/${d.getUTCDate()}(${WD[d.getUTCDay()]})`;
  return dayOnly ? s : `${s} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}
const startText = (t) => fmt(t, (t + KST) % DAY === 0);      // 0시 시작은 날짜만 공개된 일정
const period = (x) => `${x.s ? startText(x.s) : '진행 중'} ~ ${x.e ? fmt(x.e, x.dayOnly) : '미공개'}`;
function left(ms) {
  if (ms < MIN) return '1분 미만';
  const d = Math.floor(ms / DAY), h = Math.floor(ms % DAY / HOUR), m = Math.floor(ms % HOUR / MIN);
  return d >= 3 ? `${d}일` : d ? `${d}일 ${h}시간` : h ? `${h}시간 ${m}분` : `${m}분`;
}
const nextWeekly = (hour, now) => {              // 다음 월요일 hour시(KST)
  let t = day0(now) + hour * HOUR;
  while (t <= now || kst(t).getUTCDay() !== 1) t += DAY;
  return t;
};
const nextMonthly = (dom, hour, now) => {
  const d = kst(now);
  let t = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), dom, hour) - KST;
  if (t <= now) t = Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, dom, hour) - KST;
  return t;
};

/* ---------- 데이터 ---------- */
let data = null, items = [], G = {}, art = {}, coming = [];
/* 픽업은 배너 이름 대신 캐릭터·무기 이름을 앞세우고, 여러 명이 함께 나오면 한 명씩 나눈다 */
function byName(e) {
  if (!e.name) return [e];
  const names = e.kind === '캐릭터' ? e.name.split(', ') : [e.name];
  return names.map((n, i) => {
    const id = names.length > 1 ? `${e.id}:${i}` : e.id;
    if (mem.done[e.id]) mem.done[id] = mem.done[e.id];
    return { ...e, id, ids: [id], title: n, tag: e.tags?.[n], label: `${e.kind} 픽업`,
      sub: /^「/.test(e.title) && !e.title.includes(`「${n}」`) ? e.title.replace(/^(「[^」]+」).*$/, '$1') : '' };
  });
}
function prepare(raw) {
  data = raw; art = raw.art || {};
  G = Object.fromEntries(raw.games.map((g) => [g.id, g]));
  items = raw.events.filter((e) => G[e.game])
    .map((e) => ({ ...e, s: e.start ? Date.parse(e.start) : null, e: e.end ? Date.parse(e.end) : null, ids: [e.id] })).flatMap(byName);
  coming = (raw.forecast || []).filter((f) => G[f.game])
    .map((f) => ({ ...f, id: `fc-${f.game}-${f.name}`, cat: 'forecast', title: f.name, s: f.start ? Date.parse(f.start + 'T00:00+09:00') : null, e: f.end ? Date.parse(f.end + 'T23:59+09:00') : null, dayOnly: true }));
  for (const [gid, st] of Object.entries(raw.status)) {
    if (st.release && Date.parse(st.release) > Date.now()) {
      items.push({ id: 'rel-' + gid, ids: ['rel-' + gid], game: gid, cat: 'event', title: `${G[gid].name} 정식 출시`, s: Date.parse(st.release), e: null, dayOnly: true, once: true, url: 'https://www.anantagame.com/kr/' });
    }
  }
  for (const [gid, l] of Object.entries(raw.live || {})) {       // 날짜가 확정된 공방은 일정에도 함께 보여 준다
    if (G[gid] && l.next?.at) items.push({ id: 'live-' + gid, ids: ['live-' + gid], game: gid, cat: 'live', label: '공식 방송', title: l.next.title, s: Date.parse(l.next.at), e: Date.parse(l.next.at) + HOUR, once: true, url: l.next.url });
  }
}
/* 캐릭터 픽업은 한 명씩 보여 주고, 기간이 같은 무기 픽업은 한 줄로 묶는다 */
function bundle(list) {
  const out = [], by = {};
  for (const x of list) {
    const k = x.cat === 'pickup' && x.name && x.kind !== '캐릭터' ? `${x.game}|${x.kind}|${x.s}|${x.e}` : null;
    if (k && by[k]) { by[k].parts.push(x); by[k].ids.push(...x.ids); continue; }
    const y = { ...x, ids: [...x.ids], parts: [x] };
    if (k) by[k] = y;
    out.push(y);
  }
  for (const y of out) {
    if (y.parts.length < 2) continue;
    y.title = y.parts.map((p) => p.title).join(', ');
    y.sub = '';
    if (y.parts.some((p) => p.tag !== y.tag)) y.tag = undefined;
  }
  return out;
}
const isDone = (x) => x.ids.every((i) => mem.done[i]);
const showGame = (id) => !mem.games.length || mem.games.includes(id);
const visible = () => items.filter((x) => showGame(x.game) && x.cat !== 'version' && (!mem.cats.length || mem.cats.includes(x.cat)));

function setDone(x, on) {
  for (const i of x.ids) { if (on) mem.done[i] = Date.now(); else delete mem.done[i]; }
  save(); render();
}

/* ---------- 게임 아이콘과 표시 ---------- */
const gv = (id) => `--g:var(--${id})`;
function icon(gid) {
  const src = safeUrl(art[gid]?.icon);
  return el('span', { class: 'ico', style: gv(gid) }, src && el('img', { src, alt: '', onerror: (e) => e.target.remove() }));
}
const game = (gid) => el('span', { class: 'gm' }, icon(gid), el('span', {}, G[gid].short));
const TAG = { 신규: 'new', 복각: 're', 예측: 'fc', 예상: 'fc', 확정: 'ok', 공방: 'new' };
const tag = (t) => t && el('span', { class: `tag ${TAG[t]}` }, t);
const link = (url, text, props = {}) => (safeUrl(url) ? el('a', { href: url, target: '_blank', rel: 'noopener noreferrer', ...props }, text) : text);

/* ---------- 화면 ---------- */
function renderFilters(now) {
  const urgent = (gid) => items.filter((x) => x.game === gid && x.cat !== 'version' && x.e > now && x.e - now < DAY && (!x.s || x.s <= now) && !isDone(x)).length;
  $('games').replaceChildren(...data.games.map((g) => {
    const n = urgent(g.id);
    return el('button', { class: 'game', type: 'button', style: gv(g.id), 'data-k': 'g-' + g.id, 'aria-pressed': String(mem.games.includes(g.id)), 'aria-label': `${g.name}만 보기${n ? `, 24시간 안에 끝나는 일정 ${n}개` : ''}`,
      onclick: () => { mem.games = toggleIn(mem.games, g.id); if (mem.games.length === data.games.length) mem.games = []; save(); render(); } },
    icon(g.id), el('span', { class: 'nm' }, g.short), n > 0 && el('b', { class: 'cnt' }, String(n)));
  }));
  $('games').classList.toggle('some', mem.games.length > 0);
  $('cats').replaceChildren(
    el('button', { class: 'chip', type: 'button', 'data-k': 'c-all', 'aria-pressed': String(!mem.cats.length && !mem.games.length), onclick: () => { mem.cats = []; mem.games = []; save(); render(); } }, '전체'),
    ...Object.entries(CATS).map(([k, v]) => el('button', { class: 'chip', type: 'button', 'data-k': 'c-' + k, 'aria-pressed': String(mem.cats.includes(k)), onclick: () => { mem.cats = toggleIn(mem.cats, k); save(); render(); } }, v)));
  $('hideDone').checked = mem.hideDone;
  $('catRow').hidden = !['board', 'line'].includes(mem.view);
  for (const b of document.querySelectorAll('.views button')) {
    const on = b.dataset.view === mem.view;
    b.setAttribute('aria-selected', String(on)); b.tabIndex = on ? 0 : -1;
  }
  $('view').setAttribute('aria-labelledby', 'tab-' + mem.view);
}

let target = null;
function renderSign(now) {
  target = visible().filter((x) => x.e > now && (!x.s || x.s <= now) && x.cat !== 'pickup' && !isDone(x)).sort((a, b) => a.e - b.e)[0] || null;
  const box = $('sign');
  box.hidden = !target;
  if (!target) return;
  const same = visible().filter((x) => x.e === target.e && x.game === target.game && x.id !== target.id && x.cat !== 'pickup' && !isDone(x) && (!x.s || x.s <= now)).length;
  box.style.cssText = gv(target.game);
  const t = target;
  box.replaceChildren(
    icon(t.game),
    el('div', { class: 'info' },
      el('p', { class: 'lead' }, `가장 먼저 끝나는 일정 · ${G[t.game].name} ${CATS[t.cat]}`),
      el('p', { class: 'name' }, t.title),
      same > 0 && el('p', { class: 'lead' }, `같은 시각에 끝나는 일정 ${same}개 더`)),
    el('p', { class: 'count' }, el('b', { id: 'tick' }), el('span', {}, `${fmt(t.e, t.dayOnly)} 종료`)),
    el('div', { class: 'act' },
      el('button', { class: 'btn', type: 'button', 'data-k': 'signDone', onclick: () => setDone(t, true) }, '끝냈어요'),
      link(t.url, '공지 보기', { class: 'btn ghost' })));
  tick();
}
function tick() {
  if (!target || !$('tick')) return;
  const ms = target.e - Date.now();
  if (ms <= 0) return render();
  $('tick').textContent = ms >= 3 * DAY ? left(ms) : `${pad(Math.floor(ms / HOUR))}:${pad(Math.floor(ms % HOUR / MIN))}:${pad(Math.floor(ms % MIN / 1000))}`;
}

function row(x, now, upcoming) {
  const t = upcoming ? x.s - now : x.e ? x.e - now : null;
  const heat = upcoming || t == null ? '' : t < DAY ? ' hot' : t < 3 * DAY ? ' warm' : '';
  const meta = [x.label || CATS[x.cat], x.sub, x.endEst && '종료 시각은 예상'].filter(Boolean).join(' · ');
  return el('li', { class: `row${heat}${isDone(x) ? ' done' : ''}` },
    game(x.game),
    el('div', { class: 'main' }, el('p', { class: 't' }, link(x.url, x.title), tag(x.tag)), el('p', { class: 'm' }, meta)),
    el('div', { class: 'when' }, x.once ? startText(x.s) : period(x)),
    el('div', { class: 'left' }, t == null ? '' : left(t) + (upcoming ? ' 뒤' : '')),
    x.once || (upcoming && !isDone(x)) ? el('span') : el('label', { class: 'tick' }, el('input', { type: 'checkbox', checked: isDone(x), 'data-k': 'd-' + x.id, 'aria-label': `${G[x.game].name} ${x.title} 끝냄`, onchange: (ev) => setDone(x, ev.target.checked) })));
}
const arms = (x) => (x.cat === 'pickup' && x.kind !== '캐릭터' ? 1 : 0);   // 같은 시각이면 캐릭터 픽업을 먼저
const MORE = 8, opened = new Set();            // 급하지 않은 묶음은 8개까지만 먼저 보여 준다
function renderBoard(now) {
  const all = bundle(visible()).filter((x) => !(mem.hideDone && isDone(x)));
  const open = all.filter((x) => (!x.s || x.s <= now) && (!x.e || x.e > now));
  const cut = (a, b) => open.filter((x) => x.e && x.e - now >= a && x.e - now < b).sort((p, q) => p.e - q.e || arms(p) - arms(q));
  const groups = [
    ['24시간 안에 끝남', cut(0, DAY), 'hot'],
    ['3일 안에 끝남', cut(DAY, 3 * DAY)],
    ['7일 안에 끝남', cut(3 * DAY, 7 * DAY)],
    ['아직 여유 있음', cut(7 * DAY, Infinity)],
    ['종료일 미공개', open.filter((x) => !x.e)],
    ['곧 시작', all.filter((x) => x.s > now).sort((p, q) => p.s - q.s || arms(p) - arms(q)), '', true],
  ].filter((g) => g[1].length);
  if (!groups.length) return [el('p', { class: 'empty' }, '표시할 일정이 없습니다. 위에서 게임이나 일정 종류를 더 켜 보세요.')];
  return groups.map(([name, list, cls, up]) => {
    const calm = !/안에 끝남/.test(name), fold = calm && !opened.has(name) && list.length > MORE + 1;
    return el('section', { class: `group ${cls || ''}` },
      el('h2', {}, name, el('span', {}, `${list.length}개`)),
      el('ul', { class: 'rows' }, (fold ? list.slice(0, MORE) : list).map((x) => row(x, now, up))),
      fold && el('button', { class: 'more', type: 'button', onclick: () => { opened.add(name); render(); } }, `${list.length - MORE}개 더 보기`));
  });
}

/* 게임별 픽업: 진행 중 → 예정 → 예측 */
function renderPickup(now) {
  const line = (x, up) => el('li', { class: `pk${x.kind !== '캐릭터' ? ' sub' : ''}${!up && x.e && x.e - now < DAY ? ' hot' : ''}` },
    el('p', { class: 't' }, link(x.url, x.title), tag(x.tag), x.kind && x.kind !== '캐릭터' && el('small', {}, x.kind)),
    el('p', { class: 'left' }, up ? `${left(x.s - now)} 뒤` : x.e ? `${left(x.e - now)} 남음` : ''),
    el('p', { class: 'when' }, period(x), x.endEst && ' (종료 예상)'));
  const guess = (x) => el('li', { class: 'pk fc' },
    el('p', { class: 't' }, x.title, tag('예측'), tag(x.rerun ? '복각' : '신규'), x.kind !== '캐릭터' && el('small', {}, x.kind)),
    el('p', { class: 'left' }, `신빙성 ${x.trust}`),
    el('p', { class: 'when' }, x.when + (x.s ? ` · ${fmt(x.s, true)}쯤 ~ ${fmt(x.e, true)}쯤` : ' · 날짜 미공개')),
    el('p', { class: 'why' }, x.basis, x.src.flatMap((l) => [' · ', link(l.url, l.name)])));
  const part = (name, list) => list.length > 0 && [el('h4', {}, name), el('ul', {}, list)];
  const panels = data.games.filter((g) => showGame(g.id)).map((g) => {
    const mine = bundle(items.filter((x) => x.game === g.id && x.cat === 'pickup' && (!x.e || x.e > now)));
    const order = (key) => (a, b) => (a[key] || Infinity) - (b[key] || Infinity) || arms(a) - arms(b);
    const open = mine.filter((x) => !x.s || x.s <= now).sort((a, b) => arms(a) - arms(b) || order('e')(a, b)), soon = mine.filter((x) => x.s > now).sort(order('s'));
    const fc = coming.filter((x) => x.game === g.id && !(x.e && x.e < now));
    const ver = items.find((x) => x.game === g.id && x.cat === 'version' && (!x.s || x.s <= now) && x.e > now);
    return el('section', { class: 'panel', style: gv(g.id) },
      el('header', {}, icon(g.id), el('div', {}, el('h3', {}, g.name), ver && el('p', {}, `${ver.title} · ${fmt(ver.e, true)}${ver.endEst ? '쯤' : ''}까지`))),
      part('진행 중', open.map((x) => line(x))), part('예정', soon.map((x) => line(x, true))), part('다음 버전 예측', fc.map(guess)),
      !open.length && !soon.length && el('p', { class: 'none' }, g.upcoming ? '아직 출시 전입니다.' : '공개된 픽업이 없습니다.'),
      !fc.length && !g.upcoming && el('p', { class: 'none' }, '다음 픽업은 믿을 만한 자료가 아직 없습니다.'));
  });
  return [el('p', { class: 'hint' }, '예측은 공식 예고와 여러 매체가 함께 다룬 유출만 골라 적은 것으로, 실제와 다를 수 있습니다. 공식 픽업이 공개되면 자동으로 바뀝니다.'), el('div', { class: 'panels' }, panels)];
}

/* 공방 일정과 리딤코드 */
function copy(ev, code) {
  const b = ev.currentTarget, say = (t) => { b.textContent = t; setTimeout(() => { b.textContent = '복사'; }, 1500); };
  (navigator.clipboard ? navigator.clipboard.writeText(code) : Promise.reject()).then(() => say('복사됨'), () => {
    getSelection().selectAllChildren(b.closest('.code').querySelector('code')); say('선택됨');      // 복사가 막힌 브라우저에서는 글자를 골라 준다
  });
}
function renderLive(now) {
  const live = data.live || {}, games = data.games.filter((g) => showGame(g.id) && live[g.id]);
  const when = (l) => (l.next?.at ? Date.parse(l.next.at) : l.next?.day ? Date.parse(l.next.day + 'T00:00+09:00') : null);
  const shows = games.map((g) => ({ g, l: live[g.id], t: when(live[g.id]) })).sort((a, b) => (a.t ?? Infinity) - (b.t ?? Infinity));
  const show = ({ g, l, t }) => {
    const n = l.next, days = t && Math.round((day0(t) - day0(now)) / DAY);
    return el('li', { class: 'row air' }, game(g.id),
      el('div', { class: 'main' },
        el('p', { class: 't' }, n ? link(n.url, n.title || '다음 버전 특별 방송') : '다음 방송 미정', n && tag(n.est ? '예상' : '확정')),
        el('p', { class: 'm' }, n?.est ? `평소 간격으로 계산한 날짜, 보통 ${n.usual} 시작` : l.note || ''),
        l.last && el('p', { class: 'm' }, '지난 방송 ', link(l.last.url, `${fmt(Date.parse(l.last.at))} ${l.last.title}`))),
      el('div', { class: 'when' }, t ? (n.est ? `${fmt(t, true)} 무렵` : fmt(t)) : ''),
      el('div', { class: 'left' }, t == null ? '' : days > 0 ? `${days}일 뒤` : days === 0 ? '오늘' : ''));
  };
  const code = (g) => (c) => {
    const k = `code:${g.id}:${c.code}`, end = c.end && Date.parse(c.end);
    return el('li', { class: `code${mem.done[k] ? ' done' : ''}` },
      el('div', {}, el('p', {}, el('code', {}, c.code), c.live && tag('공방')),
        el('p', { class: 'm' }, [c.reward, end && `${fmt(end)}까지`, c.note, c.doubt && '안 된다는 제보 있음'].filter(Boolean).join(' · '))),
      el('button', { class: 'mini', type: 'button', 'aria-label': `${c.code} 복사`, onclick: (ev) => copy(ev, c.code) }, '복사'),
      safeUrl(c.url) && link(c.url, '입력', { class: 'mini', 'aria-label': `${c.code} 입력 페이지 열기` }),
      el('label', { class: 'tick' }, el('input', { type: 'checkbox', checked: !!mem.done[k], 'data-k': k, 'aria-label': `${c.code} 받음`, onchange: (ev) => { if (ev.target.checked) mem.done[k] = now; else delete mem.done[k]; save(); render(); } })));
  };
  const box = (g) => {
    const l = live[g.id], codes = (l.codes || []).filter((c) => !c.end || Date.parse(c.end) > now), old = (l.last?.codes || []).filter((c) => c.expired || (c.end && Date.parse(c.end) <= now));
    return el('section', { class: 'panel', style: gv(g.id) },
      el('header', {}, icon(g.id), el('div', {}, el('h3', {}, g.name), el('p', {}, codes.length ? `쓸 수 있는 코드 ${codes.length}개` : '지금 쓸 수 있는 코드 없음'))),
      codes.length > 0 && el('ul', {}, [...codes].sort((a, b) => !!b.live - !!a.live || (a.end ? 0 : 1) - (b.end ? 0 : 1)).map(code(g))),
      old.length > 0 && el('p', { class: 'none' }, '지난 방송 코드(만료): ', old.map((c) => c.code).join(', ')),
      l.codeSrc && el('p', { class: 'none' }, link(l.codeSrc, '코드 출처'), l.codesOld && ' (이번에는 응답이 없어 이전 목록을 표시 중)'));
  };
  const some = games.filter((g) => !g.upcoming);
  return [el('section', { class: 'group' }, el('h2', {}, '공방 일정'), el('ul', { class: 'rows' }, shows.map(show))),
    some.length > 0 && el('section', { class: 'group' }, el('h2', {}, '리딤코드'), el('div', { class: 'panels' }, some.map(box)))].filter(Boolean);
}

function renderLine(now) {
  const from = day0(now) - 3 * DAY, days = 52, to = from + days * DAY;
  const guess = !mem.cats.length || mem.cats.includes('pickup') ? coming.filter((x) => x.s && showGame(x.game)).map((x) => ({ ...x, ids: [x.id], url: x.src[0]?.url })) : [];
  const vis = [...bundle(visible()).filter((x) => x.cat !== 'live'), ...guess, ...items.filter((x) => x.cat === 'version' && showGame(x.game) && !mem.cats.length)]
    .filter((x) => (x.e || to) > now && (x.s || 0) < to && !(mem.hideDone && isDone(x)));
  if (!vis.length) return [el('p', { class: 'empty' }, '표시할 일정이 없습니다. 위에서 게임이나 일정 종류를 더 켜 보세요.')];
  const head = el('div', { class: 'days' }, Array.from({ length: days }, (_, i) => {
    const t = from + i * DAY, d = kst(t), w = d.getUTCDay();
    return el('div', { class: t === day0(now) ? 'today' : w === 6 ? 'sat' : w === 0 ? 'sun' : '' },
      d.getUTCDate() === 1 || i === 0 ? `${d.getUTCMonth() + 1}/${d.getUTCDate()}` : String(d.getUTCDate()), el('br'), WD[w]);
  }));
  const pct = (t) => (Math.min(Math.max(t, from), to) - from) / (to - from) * 100;
  const order = { version: 0, event: 1, endgame: 1, pass: 2, pickup: 3 };
  const rank = (x) => (x.cat === 'forecast' ? 10 : x.cat !== 'version' && x.s > now ? 9 : order[x.cat]);   // 시작 전 일정은 구역 맨 아래로
  const lanes = data.games.flatMap((g) => {
    const list = vis.filter((x) => x.game === g.id).sort((a, b) => rank(a) - rank(b) || (rank(a) >= 9 ? a.s - b.s : (a.e || Infinity) - (b.e || Infinity)));
    if (!list.length) return [];
    const rows = [];
    const bars = list.map((x) => {
      const s = x.s || from, e = x.e || (x.once ? s + DAY : to);
      // 막대가 짧으면 이름이 잘리므로 뒤 공간까지 차지한 것으로 보고 줄을 나눈다
      let r = rows.findIndex((end) => end <= s);
      if (r < 0) r = rows.length;
      rows[r] = e;
      const text = [x.cat === 'forecast' && '예측', x.title, (x.rerun || x.tag === '복각') && '복각'].filter(Boolean).join(' · ');
      const tip = `${text}${x.sub ? ` (${x.sub})` : ''}\n${period(x)}${x.endEst ? ' (예상)' : ''}${x.basis ? `\n${x.when}, ${x.basis}` : ''}`;
      return el('a', { class: `bar ${x.cat}${x.endEst || !x.e ? ' est' : ''}${isDone(x) && x.cat !== 'version' ? ' done' : ''}`, href: safeUrl(x.url), target: '_blank', rel: 'noopener noreferrer', title: tip,
        style: `left:${pct(s)}%;width:calc(${pct(e) - pct(s)}% - 2px);top:${r * 38}px` }, el('span', {}, el('em', {}, text)));
    });
    return [el('div', { style: gv(g.id) }, el('div', { class: 'lane-name' }, icon(g.id), g.name), el('div', { class: 'lane', style: `--n:${rows.length}` }, bars))];
  });
  return [el('div', { class: 'line', tabIndex: 0, role: 'region', 'aria-label': '일정 타임라인, 가로로 스크롤' },
    el('div', { class: 'line-in', style: `--days:${days}` }, head, lanes, el('div', { class: 'now', style: `left:${pct(now)}%` }))),
  el('p', { class: 'hint' }, '테두리만 있는 막대는 픽업과 버전 기간, 점선 테두리는 예측 픽업, 오른쪽 끝이 점선인 막대는 종료 시각이 예상값이거나 공개되지 않은 일정입니다.')];
}

/* 게임별 주간·월간 숙제: [저장 키, 이름] */
function chores(g, now) {
  const wk = nextWeekly(g.resetHour, now);
  return [...g.weekly.map(([k, label]) => [`${g.id}:${k}:${wk}`, label]),
    ...(g.monthly || []).map(([k, label, dom]) => { const t = nextMonthly(dom, g.resetHour, now); return [`${g.id}:m:${k}:${t}`, `${label} (매월, ${left(t - now)} 남음)`]; })];
}
function renderWeekly(now) {
  const games = data.games.filter((g) => showGame(g.id) && g.weekly.length);
  if (!games.length) return [el('p', { class: 'empty' }, '이 게임은 아직 주간 숙제가 없습니다.')];
  return [el('div', { class: 'weeks' }, games.map((g) => {
    const wk = nextWeekly(g.resetHour, now), list = chores(g, now), n = list.filter(([k]) => mem.week[k]).length;
    return el('section', { class: `wk${n === list.length ? ' all' : ''}`, style: gv(g.id) },
      el('header', {}, icon(g.id), el('div', {}, el('h3', {}, g.name), el('p', { class: wk - now < DAY ? 'hot' : '' }, `월요일 ${pad(g.resetHour)}:00 초기화 · ${left(wk - now)} 남음`)), el('b', {}, `${n}/${list.length}`)),
      el('div', { class: 'bar-p' }, el('i', { style: `width:${n / list.length * 100}%` })),
      list.map(([key, label]) => el('label', {}, el('input', { type: 'checkbox', checked: !!mem.week[key], 'data-k': key, onchange: (ev) => { if (ev.target.checked) mem.week[key] = 1; else delete mem.week[key]; save(); render(); } }), label)));
  }))];
}

function renderStatus() {
  $('status').replaceChildren(...data.games.map((g) => {
    const st = data.status[g.id];
    if (!st) return '';
    const n = items.filter((x) => x.game === g.id).length;
    return el('section', { class: 'src' },
      el('h3', {}, g.name, el('small', { class: st.ok ? '' : 'bad' }, st.ok ? `${g.server} 서버, 일정 ${n}건` : `수집 실패. ${st.lastSuccess ? fmt(Date.parse(st.lastSuccess)) + '에 받은 일정을 표시 중' : '표시할 이전 일정 없음'}`)),
      el('ul', {}, st.tried.map((r) => el('li', { class: r.ok ? '' : 'bad' }, `${r.stage}단계 ${r.label}: ${r.ok ? `${r.count}건${r.missed ? `, 문서 ${r.missed}개 응답 없음` : ''}` : '응답 없음'}${r.why ? ` (이전 단계의 빈틈: ${r.why})` : ''}`))),
      st.issues.length ? el('p', { style: 'margin-top:6px' }, '날짜를 자동으로 확인하지 못한 항목: ', st.issues.flatMap((i, k) => [k ? ', ' : '', el('a', { href: safeUrl(i.url), target: '_blank', rel: 'noopener noreferrer' }, i.title), ` (${i.reason})`])) : null);
  }));
}

function render() {
  if (!data) return;
  const now = Date.now();
  // 다시 그려도 키보드 포커스와 타임라인 위치를 유지
  const key = document.activeElement?.dataset?.k, x = document.querySelector('.line')?.scrollLeft;
  renderFilters(now); renderSign(now);
  $('view').replaceChildren(...{ board: renderBoard, pickup: renderPickup, line: renderLine, week: renderWeekly, live: renderLive }[mem.view](now));
  const all = data.games.flatMap((g) => chores(g, now)), n = all.filter(([k]) => mem.week[k]).length;
  $('weekCount').textContent = `${n}/${all.length}`;
  renderStatus();
  if (x != null && document.querySelector('.line')) document.querySelector('.line').scrollLeft = x;
  if (key) [...document.querySelectorAll('[data-k]')].find((n) => n.dataset.k === key)?.focus({ preventScroll: true });
  const age = now - Date.parse(data.generatedAt);
  $('fresh').textContent = `${fmt(Date.parse(data.generatedAt))} 자동 수집`;
  $('banner').hidden = age < 30 * HOUR;
  $('banner').textContent = `자동 수집이 ${left(age)} 동안 멈춰 있습니다. 그사이 바뀐 일정이 빠졌을 수 있습니다.`;
}

async function load() {
  try {
    const r = await fetch('data/schedule.json', { cache: 'no-cache' });
    if (!r.ok) throw new Error(r.status);
    prepare(await r.json());
    // 끝난 지 오래된 체크 기록 정리
    for (const [k, t] of Object.entries(mem.done)) if (Date.now() - t > 120 * DAY) delete mem.done[k];
    for (const k of Object.keys(mem.week)) if (Number(k.split(':').pop()) < Date.now() - 7 * DAY) delete mem.week[k];
    save(); render();
  } catch {
    if (data) return;                          // 갱신 실패 시 화면의 일정은 유지
    $('fresh').textContent = '';
    $('banner').hidden = false;
    $('banner').textContent = '일정을 불러오지 못했습니다. 인터넷 연결을 확인하고 새로고침해 주세요.';
  }
}

for (const b of document.querySelectorAll('.views button')) b.addEventListener('click', () => { mem.view = b.dataset.view; save(); render(); });
document.querySelector('.views').addEventListener('keydown', (e) => {
  if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
  mem.view = VIEWS[(VIEWS.indexOf(mem.view) + (e.key === 'ArrowRight' ? 1 : VIEWS.length - 1)) % VIEWS.length]; save(); render(); $('tab-' + mem.view).focus();
});
$('hideDone').addEventListener('change', (e) => { mem.hideDone = e.target.checked; save(); render(); });
const dark = () => (document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')) === 'dark';
const themeLabel = () => { $('theme').textContent = dark() ? '밝게' : '어둡게'; };
$('theme').addEventListener('click', () => { mem.theme = dark() ? 'light' : 'dark'; document.documentElement.dataset.theme = mem.theme; save(); themeLabel(); });
themeLabel();

load();
setInterval(tick, 1000);
setInterval(render, MIN);
setInterval(load, 10 * MIN);
document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
