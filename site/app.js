'use strict';
const KST = 9 * 3600e3, MIN = 60e3, HOUR = 3600e3, DAY = 864e5;
const CATS = { event: '이벤트', endgame: '엔드콘텐츠', pass: '패스', pickup: '픽업' };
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
mem = { done: {}, week: {}, offGames: [], offCats: [], hideDone: false, view: 'board', ...mem };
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
let data = null, items = [], G = {};
function prepare(raw) {
  data = raw;
  G = Object.fromEntries(raw.games.map((g) => [g.id, g]));
  items = raw.events.filter((e) => G[e.game])
    .map((e) => ({ ...e, s: e.start ? Date.parse(e.start) : null, e: e.end ? Date.parse(e.end) : null, ids: [e.id] }));
  for (const [gid, st] of Object.entries(raw.status)) {
    if (st.release && Date.parse(st.release) > Date.now()) {
      items.push({ id: 'rel-' + gid, ids: ['rel-' + gid], game: gid, cat: 'event', title: `${G[gid].name} 정식 출시`, s: Date.parse(st.release), e: null, dayOnly: true, release: true, url: 'https://www.anantagame.com/kr/' });
    }
  }
}
/* 기간이 같은 픽업은 한 줄로 묶는다 */
function bundle(list) {
  const out = [], by = {};
  for (const x of list) {
    const k = x.cat === 'pickup' && !/블라인드|별을 줍는/.test(x.title) ? `${x.game}|${x.s}|${x.e}` : null;
    if (k && by[k]) { by[k].parts.push(x); by[k].ids.push(...x.ids); continue; }
    const y = { ...x, ids: [...x.ids], parts: [x] };
    if (k) by[k] = y;
    out.push(y);
  }
  for (const y of out) {
    if (y.parts.length < 2) continue;
    const label = (p) => p.sub || p.title.replace(/\s*(캐릭터|무기|에이전트|W-엔진|아크)?\s*픽업.*$/, '').replace(/^「([^」]+)」.*$/, '$1');
    const parts = [...y.parts].sort((a, b) => (b.sub ? 1 : 0) - (a.sub ? 1 : 0));
    y.title = `픽업 ${y.parts.length}종`;
    y.sub = parts.map(label).join(', ');
  }
  return out;
}
const isDone = (x) => x.ids.every((i) => mem.done[i]);
const visible = () => items.filter((x) => !mem.offGames.includes(x.game) && x.cat !== 'version' && !mem.offCats.includes(x.cat));

function setDone(x, on) {
  for (const i of x.ids) { if (on) mem.done[i] = Date.now(); else delete mem.done[i]; }
  save(); render();
}

/* ---------- 화면 ---------- */
const gv = (id) => `--g:var(--${id})`;
function chip(on, label, fn, g) {
  return el('button', { class: 'chip', type: 'button', 'aria-pressed': String(on), style: g ? gv(g) : null, onclick: fn }, g && el('i'), label);
}
function renderFilters() {
  $('games').replaceChildren(...data.games.map((g) => chip(!mem.offGames.includes(g.id), g.name.replace(/ \(.*/, ''), () => { mem.offGames = toggleIn(mem.offGames, g.id); save(); render(); }, g.id)));
  $('cats').replaceChildren(...Object.entries(CATS).map(([k, v]) => chip(!mem.offCats.includes(k), v, () => { mem.offCats = toggleIn(mem.offCats, k); save(); render(); })));
  $('hideDone').checked = mem.hideDone;
  for (const b of document.querySelectorAll('.views button')) b.setAttribute('aria-selected', String(b.dataset.view === mem.view));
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
  box.replaceChildren(
    el('div', { class: 'stop' }, G[target.game].short),
    el('div', {}, el('p', { class: 'lead' }, '가장 먼저 끝나는 일정'), el('p', { class: 'name' }, target.title), el('p', { class: 'lead' }, `${CATS[target.cat]}${same ? `, 같은 시각에 끝나는 일정 ${same}개 더` : ''}`)),
    el('div', { class: 'count' }, el('b', { id: 'tick' }), el('span', {}, `${fmt(target.e, target.dayOnly)} 종료`)));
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
  const when = upcoming ? `${fmt(x.s, x.dayOnly && kst(x.s).getUTCHours() === 0)} 시작` : x.e ? `${fmt(x.e, x.dayOnly)}까지` : '종료일 미공개';
  const meta = [CATS[x.cat], x.sub, x.endEst && '종료 시각은 버전 주기로 계산한 예상값'].filter(Boolean).join(' · ');
  const url = safeUrl(x.url);
  return el('li', { class: `row${heat}${isDone(x) ? ' done' : ''}`, style: gv(x.game) },
    el('div', { class: 'g' }, el('span', { class: 'badge' }, G[x.game].short)),
    el('div', { class: 'main' },
      el('p', { class: 't' }, url ? el('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, x.title) : x.title),
      el('p', { class: 'm' }, meta)),
    el('div', { class: 'when' }, when),
    el('div', { class: 'left' }, t == null ? '' : left(t) + (upcoming ? ' 뒤' : '')),
    x.release ? el('span') : el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: isDone(x), 'aria-label': `${G[x.game].name} ${x.title} 끝냄`, onchange: (ev) => setDone(x, ev.target.checked) })));
}
function renderBoard(now) {
  const all = bundle(visible()).filter((x) => !(mem.hideDone && isDone(x)));
  const open = all.filter((x) => (!x.s || x.s <= now) && (!x.e || x.e > now));
  const cut = (a, b) => open.filter((x) => x.e && x.e - now >= a && x.e - now < b).sort((p, q) => p.e - q.e);
  const groups = [
    ['24시간 안에 끝남', cut(0, DAY), 'hot'],
    ['3일 안에 끝남', cut(DAY, 3 * DAY)],
    ['7일 안에 끝남', cut(3 * DAY, 7 * DAY)],
    ['아직 여유 있음', cut(7 * DAY, Infinity)],
    ['종료일 미공개', open.filter((x) => !x.e)],
    ['곧 시작', all.filter((x) => x.s > now).sort((p, q) => p.s - q.s), '', true],
  ].filter((g) => g[1].length);
  if (!groups.length) return [el('p', { class: 'empty' }, '표시할 일정이 없습니다. 위에서 게임이나 일정 종류를 더 켜 보세요.')];
  return groups.map(([name, list, cls, up]) => el('section', { class: `group ${cls || ''}` },
    el('h2', {}, name, el('span', {}, `${list.length}개`)), el('ul', { class: 'rows' }, list.map((x) => row(x, now, up)))));
}

function renderLine(now) {
  const from = day0(now) - 3 * DAY, days = 52, to = from + days * DAY;
  const vis = [...bundle(visible()), ...items.filter((x) => x.cat === 'version' && !mem.offGames.includes(x.game))]
    .filter((x) => (x.e || to) > now && (x.s || 0) < to && !(mem.hideDone && isDone(x)));
  if (!vis.length) return [el('p', { class: 'empty' }, '표시할 일정이 없습니다. 위에서 게임이나 일정 종류를 더 켜 보세요.')];
  const head = el('div', { class: 'days' }, Array.from({ length: days }, (_, i) => {
    const t = from + i * DAY, d = kst(t), w = d.getUTCDay();
    return el('div', { class: t === day0(now) ? 'today' : w === 6 ? 'sat' : w === 0 ? 'sun' : '' },
      d.getUTCDate() === 1 || i === 0 ? `${d.getUTCMonth() + 1}/${d.getUTCDate()}` : String(d.getUTCDate()), el('br'), WD[w]);
  }));
  const pct = (t) => (Math.min(Math.max(t, from), to) - from) / (to - from) * 100;
  const order = { version: 0, event: 1, endgame: 1, pass: 2, pickup: 3 };
  const rank = (x) => (x.cat !== 'version' && x.s > now ? 9 : order[x.cat]);   // 시작 전 일정은 구역 맨 아래로
  const lanes = data.games.flatMap((g) => {
    const list = vis.filter((x) => x.game === g.id).sort((a, b) => rank(a) - rank(b) || (rank(a) === 9 ? a.s - b.s : (a.e || Infinity) - (b.e || Infinity)));
    if (!list.length) return [];
    const rows = [];
    const bars = list.map((x) => {
      const s = x.s || from, e = x.e || (x.release ? s + DAY : to);
      // 막대가 짧으면 이름이 잘리므로 뒤 공간까지 차지한 것으로 보고 줄을 나눈다
      let r = rows.findIndex((end) => end <= s);
      if (r < 0) r = rows.length;
      rows[r] = e;
      const text = x.sub && x.cat === 'pickup' ? `${x.title}: ${x.sub}` : x.title;
      const tip = `${x.title}${x.sub ? ` (${x.sub})` : ''}\n${x.s ? fmt(x.s) : '?'} ~ ${x.e ? fmt(x.e, x.dayOnly) : '미공개'}${x.endEst ? ' (예상)' : ''}`;
      return el('a', { class: `bar ${x.cat}${x.endEst || !x.e ? ' est' : ''}${isDone(x) && x.cat !== 'version' ? ' done' : ''}`, href: safeUrl(x.url), target: '_blank', rel: 'noopener noreferrer', title: tip,
        style: `left:${pct(s)}%;width:calc(${pct(e) - pct(s)}% - 2px);top:${r * 32}px` }, el('span', {}, text));
    });
    return [el('div', { style: gv(g.id) }, el('div', { class: 'lane-name' }, g.name), el('div', { class: 'lane', style: `--n:${rows.length}` }, bars))];
  });
  return [el('div', { class: 'line', tabIndex: 0, role: 'region', 'aria-label': '일정 타임라인, 가로로 스크롤' },
    el('div', { class: 'line-in', style: `--days:${days}` }, head, lanes, el('div', { class: 'now', style: `left:${pct(now)}%` }))),
  el('p', { class: 'hint' }, '테두리만 있는 막대는 픽업과 버전 기간, 오른쪽 끝이 점선인 막대는 종료 시각이 예상값이거나 공개되지 않은 일정입니다.')];
}

function renderWeekly(now) {
  $('weekly').replaceChildren(...data.games.filter((g) => !mem.offGames.includes(g.id) && g.weekly.length).map((g) => {
    const wk = nextWeekly(g.resetHour, now);
    const line = (key, label) => el('label', {}, el('input', { type: 'checkbox', checked: !!mem.week[key], onchange: (ev) => { if (ev.target.checked) mem.week[key] = 1; else delete mem.week[key]; save(); } }), label);
    const monthly = (g.monthly || []).map(([k, label, dom]) => {
      const t = nextMonthly(dom, g.resetHour, now);
      return line(`${g.id}:m:${k}:${t}`, `${label} (매월, ${left(t - now)} 남음)`);
    });
    return el('section', { class: 'wk', style: gv(g.id) }, el('h3', {}, g.name),
      el('p', { class: `reset${wk - now < DAY ? ' hot' : ''}` }, `월요일 ${pad(g.resetHour)}:00 초기화, ${left(wk - now)} 남음`),
      g.weekly.map(([k, label]) => line(`${g.id}:${k}:${wk}`, label)), monthly);
  }));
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
  const act = document.activeElement, key = act && (act.getAttribute('aria-label') || (act.classList.contains('chip') && act.textContent));
  const x = document.querySelector('.line')?.scrollLeft;
  renderFilters(); renderSign(now);
  $('view').replaceChildren(...(mem.view === 'line' ? renderLine(now) : renderBoard(now)));
  renderWeekly(now); renderStatus();
  if (x != null && document.querySelector('.line')) document.querySelector('.line').scrollLeft = x;
  if (key) [...document.querySelectorAll('input[aria-label], .chip, .line')].find((n) => n.getAttribute('aria-label') === key || n.textContent === key)?.focus({ preventScroll: true });
  const age = now - Date.parse(data.generatedAt);
  $('fresh').textContent = `${fmt(Date.parse(data.generatedAt))} 자동 수집`;
  $('banner').hidden = age < 6 * HOUR;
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
  mem.view = mem.view === 'board' ? 'line' : 'board'; save(); render(); $('tab-' + mem.view).focus();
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
