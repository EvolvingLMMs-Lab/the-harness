/* One day of Ghost Bot as one take. Every page in it is the app's own (app/, taken by
   design/site-preview/film-capture); the film shows the part of it that matters, and the rest of the
   window when there is time for it. Everything on screen follows from the time alone: draw(t).
   ?lang=zh  ?t=12.5 holds a moment. The page that embeds it sends {seek: seconds} and hears {film: seconds, length}. */
(() => {
const params = new URLSearchParams(location.search);
const zh = params.get('lang') === 'zh', lang = zh ? 'zh' : 'en';
document.documentElement.lang = zh ? 'zh-CN' : 'en';
const L = (en, cn) => zh ? cn : en;
const W = 1600, H = 960, END = 48;
const $ = (s, root = document) => root.querySelector(s), $$ = (s, root = document) => [...root.querySelectorAll(s)];
const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
const lerp = (a, b, u) => a + (b - a) * u;
const ease = u => { u = clamp(u); return u * u * u * (u * (u * 6 - 15) + 10); };
const go = (t, a, d) => ease((t - a) / d);                              // 0 to 1 from a, over d seconds
const pop = (t, a, d = .4) => 1 - Math.pow(1 - clamp((t - a) / d), 3);  // the same, quick at first
const within = (t, a, b, d) => Math.min(clamp((t - a) / d), clamp((b - t) / d));
/** The values of [[t, ...values], ...] at t, eased from one to the next. */
const keys = (t, list) => {
  const i = list.findIndex(k => k[0] > t);
  if (i === 0) return list[0].slice(1);
  if (i < 0) return list[list.length - 1].slice(1);
  const a = list[i - 1], b = list[i], u = ease((t - a[0]) / (b[0] - a[0]));
  return a.slice(1).map((v, k) => lerp(v, b[k + 1], u));
};
const seeded = s => () => { s = (s * 16807) % 2147483647; return s / 2147483647; };

/* ── the sky: one landscape, whatever the hour ── */
const sky = $('#sky').getContext('2d'), SW = 320, SH = 192, image = sky.createImageData(SW, SH);
const rgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
// hour (past 24 is the next morning), top of the sky, horizon, four rows of hills from far to near
const light = [
  [5.5, '#1f2a5c', '#e39bb0', '#5a5f95', '#424a7c', '#2c3563', '#1b2347'],
  [7.5, '#8ecbe0', '#ffe3cb', '#b3cdd6', '#8bb4bf', '#5f95a2', '#3d7482'],
  [12, '#74c1e2', '#e4f5f5', '#a6d2da', '#7bb5bf', '#4f929d', '#2f6f7c'],
  [16, '#86c0dc', '#fbeed0', '#b5cbc6', '#89aeac', '#5c8c90', '#396b74'],
  [19, '#4d3d86', '#ff9fae', '#9a6a9e', '#70508a', '#4d3a70', '#322853'],
  [20.5, '#231f55', '#c8609a', '#63478a', '#473672', '#30285a', '#1e1b40'],
  [23, '#0a1030', '#34407c', '#263465', '#1b2851', '#121d3e', '#0a122b'],
  [27, '#070c20', '#263a6b', '#1d2d58', '#152347', '#0e1936', '#080f24'],
  [29.5, '#1f2a5c', '#e39bb0', '#5a5f95', '#424a7c', '#2c3563', '#1b2347'],
  [31.5, '#8ecbe0', '#ffe3cb', '#b3cdd6', '#8bb4bf', '#5f95a2', '#3d7482'],
].map(([h, ...c]) => [h, ...c.flatMap(rgb)]);
const bayer = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5].map(v => (v + .5) / 16 - .5);
const ridge = (seed, height, base) => {
  const r = seeded(seed), waves = [[6, .55], [17, .28], [51, .12], [140, .05]].map(([k, a]) => [k, a, Array.from({length: k}, r)]);
  return Array.from({length: 1024}, (_, x) => base - height * waves.reduce((sum, [k, a, v]) => { const p = x / 1024 * k, i = Math.floor(p), u = p - i; return sum + a * lerp(v[i % k], v[(i + 1) % k], u * u * (3 - 2 * u)); }, 0));
};
const hills = [ridge(11, 74, 150), ridge(29, 66, 166), ridge(53, 58, 182), ridge(97, 46, 198)];
const stars = (r => Array.from({length: 110}, () => [Math.floor(r() * SW), Math.floor(r() * 120), r()]))(seeded(7));
let skyKey = '';
const drawSky = (hour, shift, lift, t) => {
  const key = [hour.toFixed(2), Math.round(shift), Math.round(lift), Math.floor(t * 4)].join();
  if (key === skyKey) return;
  skyKey = key;
  const c = keys(hour, light), d = image.data, first = new Int16Array(SW);
  const day = hour > 6 && hour < 20 ? (hour - 6) / 14 : hour > 30 ? (hour - 30) / 14 : null, night = clamp(Math.min(hour - 20.2, 30.2 - hour) / 2);
  const sun = day === null ? null : [318 - day * 230, 150 - Math.sqrt(Math.sin(day * Math.PI)) * 124, 9, rgb(hour > 17.5 && hour < 24 ? '#ffe0b0' : '#fffbe8')];
  const u = clamp((hour - 20.4) / 9.4), moon = night > 0 ? [254 + u * 66, 70 - Math.sin(u * Math.PI) * 34, 9, [242, 241, 223]] : null;
  const inDisc = (o, x, y) => o && (x - o[0]) ** 2 + (y - o[1]) ** 2 < o[2] * o[2];
  for (let x = 0; x < SW; x++) {
    const tops = hills.map((h, k) => Math.round(h[(Math.round(x + shift * (.25 + k * .25)) % 1024 + 1024) % 1024] + lift * (.3 + k * .25)));
    first[x] = Math.min(...tops);
    for (let y = 0; y < SH; y++) {
      const k = y >= tops[3] ? 3 : y >= tops[2] ? 2 : y >= tops[1] ? 1 : y >= tops[0] ? 0 : -1, i = (y * SW + x) * 4;
      let r, g, b;
      if (k >= 0) {
        const near = y === tops[k] ? 10 : 0, o = 6 + k * 3;
        r = c[o] + near; g = c[o + 1] + near; b = c[o + 2] + near;
      } else if (inDisc(sun, x, y)) [r, g, b] = sun[3];
      else if (inDisc(moon, x, y) && !inDisc([moon[0] + 4, moon[1] - 3, 8], x, y)) [r, g, b] = moon[3];
      else {
        const v = clamp(Math.round(clamp(y / 130) * 12 + bayer[(x & 3) + (y & 3) * 4]) / 12);
        r = lerp(c[0], c[3], v); g = lerp(c[1], c[4], v); b = lerp(c[2], c[5], v);
      }
      d[i] = r; d[i + 1] = g; d[i + 2] = b; d[i + 3] = 255;
    }
  }
  sky.putImageData(image, 0, 0);
  if (night > 0) for (const [x, y, s] of stars) if (y < first[x] - 2) { sky.fillStyle = `rgba(225,236,255,${(night * (.3 + .6 * Math.abs(Math.sin(s * 40 + t * (.4 + s))))).toFixed(2)})`; sky.fillRect(x, y, s > .92 ? 2 : 1, s > .92 ? 2 : 1); }
};

drawSky(7.6, 0, 0, 0);   // the first frame, while the app's pages load

/* ── the app's pages, each on a card that shows one part of it ── */
// the page, and the size of its window: the app lays itself out for it
const pages = {main: ['main', 752], work: ['work', 1700, 620], answered: ['answered', 1700, 620], calendar: ['calendar', 752], skill: ['skill', 752], tree: ['tree', 752], night: ['night', 2900, 620], morning: ['morning', 752]};
const card = {}, doc = {};
for (const [id, [file, height, width = 1200]] of Object.entries(pages)) {
  const el = document.createElement('div'); el.className = `card ${id}`;
  el.innerHTML = `<iframe src="app/${file}.${lang}.html" style="width:${width}px;height:${height}px" title="" tabindex="-1"></iframe>`;
  $('#cards').append(el); card[id] = el;
}
/* Ghost Bot, its avatar in the app. */
const body = 'M41.50 56.74 A26.5 26.5 0 1 1 48.69 52.58 C48.61 52.70 48.24 53.13 48.20 53.26 C48.16 53.40 47.65 53.66 48.46 53.41 C49.26 53.16 52.04 52.05 53.05 51.76 C54.07 51.46 54.10 51.62 54.55 51.66 C54.99 51.70 55.38 51.84 55.72 51.99 C56.06 52.14 56.31 52.33 56.58 52.58 C56.84 52.82 56.85 52.61 57.31 53.48 C57.76 54.34 58.95 57.04 59.28 57.75 C59.10 57.65 58.78 57.62 58.22 57.11 C57.66 56.60 56.46 55.18 55.94 54.71 C55.41 54.24 55.47 54.28 55.08 54.30 C54.69 54.32 54.56 54.24 53.58 54.82 C52.61 55.40 50.25 57.18 49.20 57.79 C48.15 58.41 47.96 58.41 47.28 58.51 C46.60 58.61 45.93 58.68 45.14 58.40 C44.36 58.12 43.19 57.10 42.58 56.83 C41.97 56.55 41.68 56.75 41.50 56.74 Z';
$('#top').innerHTML = `<div data-ghost><svg width="64" height="64" viewBox="0 0 64 64"><path d="${body}" fill="#06b6d4"/><g data-eyes fill="#f0f2f6"><rect x="21.8" y="23.2" width="3.2" height="15.6" rx="1.6"/><rect x="39" y="23.2" width="3.2" height="15.6" rx="1.6"/></g></svg></div><div data-cursor><svg width="44" height="44" viewBox="0 0 24 24"><path d="M5 3l14 10-6.2.9 3.4 6.3-2.6 1.3-3.3-6.3L5 19.6z" fill="#14182b" stroke="#fff" stroke-width="1.5" stroke-linejoin="round"/></svg></div>`;
const icon = $('[data-icon]'), ghost = $('[data-ghost]'), eyes = $('[data-eyes]'), cursor = $('[data-cursor]');
const show = (el, o, x = 0, y = 0, s = 1) => { el.style.opacity = o; el.style.visibility = o > .004 ? 'visible' : 'hidden'; el.style.transform = `translate(${x}px,${y}px) scale(${s})`; };

/* Text that is written: all of it is there from the start, and shows character by character. */
const split = node => [...node.childNodes].flatMap(n => {
  if (n.nodeType !== 3) return n.nodeName === 'CODE' ? [n] : split(n);
  const made = [], parts = (n.textContent.match(/[\x21-\x7e]+|[^\x21-\x7e]/g) || []).map(w => {
    const chars = [...w].map(ch => { const s = n.ownerDocument.createElement('span'); s.textContent = ch; made.push(s); return s; });
    if (chars.length === 1) return chars[0];
    const box = n.ownerDocument.createElement('span'); box.style.whiteSpace = 'nowrap'; box.append(...chars); return box;
  });
  n.replaceWith(...parts);
  return made;
});
const written = new Map();
const write = (el, u) => {
  if (!written.has(el)) written.set(el, {list: split(el), n: -1});
  const w = written.get(el), n = Math.round(clamp(u) * w.list.length);
  if (w.n !== n) { w.n = n; w.list.forEach((s, i) => { s.style.opacity = i < n ? 1 : 0; }); }
};

/* ── what each card shows: [time, x, y, width, height of the page, and the stage it fills: left, right, top, bottom] ── */
let cuts, q;
/** Where something is on its page. With `text`, only as wide as what is written in it. */
const box = (el, text) => {
  if (!text) { const r = el.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }
  const range = el.ownerDocument.createRange(), walk = el.ownerDocument.createTreeWalker(el, 4), found = [];
  while (walk.nextNode()) if (walk.currentNode.textContent.trim()) { range.selectNodeContents(walk.currentNode); found.push(...range.getClientRects()); }
  return join(found.filter(r => r.width && r.height).map(r => [r.left, r.top, r.right, r.bottom]));
};
const join = list => [0, 1, 2, 3].map(k => Math[k < 2 ? 'min' : 'max'](...list.map(r => r[k])));
const pad = ([a, b, c, d], x, y = x, below = y) => { const left = Math.max(0, a - x); return [left, b - y, c + x - left, d - b + y + below]; };
const SIDE = [330, 1530, 90, 870], WHOLE = [110, 1490, 48, 912];
const setup = () => {
  const all = (id, s) => $$(s, doc[id]), one = (id, s) => $(s, doc[id]);
  const says = all('main', '.pg-feed .pe.say'), again = all('morning', '.pg-feed .pe.say');
  for (const id of ['work', 'answered', 'night']) one(id, '.pg-side').style.display = 'none';   // put away in a narrow window, its shadow still shows
  const first = box(says[0], true), both = join([first, box(says[1], true)]), last = box(again[again.length - 1], true);
  const steps = all('work', '.ts-det'), run = s => join([box($('summary', s)), ...$$('.ts-cmd, .ts-kv, .ts-out, .ts-diff', s).map(e => box(e, true))]);
  const narrow = (r, w) => [r[0], r[1], Math.min(r[2], r[0] + w), r[3]];
  const ask = one('work', '.pe.card.ask'), done = one('answered', '.pe.card.ask'), told = $$('.pg-feed > .pe.say', doc.work).pop();
  // each failure of the night: what came in, what answered it, what that did
  const came = all('night', '.pg-feed > .quiet-run'), did = all('night', '.pg-feed > .acts'), times = came.map((c, i) => [c, did[i]]), upTo = n => { const a = Math.max(0, n - 2); return join([...times[a], ...times[n]].map(e => box(e))); };
  one('calendar', '.pc-scroll').scrollTop = 2000;
  const events = all('calendar', '.pc-ev'), from = hour => events.find(e => $('small', e).textContent.startsWith(hour)), chores = from('17:00'), mine = from('20:00');
  const grid = box(one('calendar', '.pc-scroll')), day = box(one('calendar', '.pc-col')), hour = h => day[1] + h * 44, blank = box(mine);
  const head = one('skill', '.cu-ins-head'), program = all('skill', '.cu-code').pop(), title = $('h3', head), passed = $('.cu-ins-acts .ev, .cu-ins-acts > :first-child', head), used = $('.cu-ins-acts .fv', head);
  const fresh = one('tree', '[data-bt-node="rerun_flaky_ci"]'), dispatch = one('tree', '[data-bt-node="dispatch"]'), rows = all('tree', '.bt-row'), at = rows.indexOf(dispatch);
  // in those windows Ghost Bot itself sits where its avatar is
  const seats = Object.fromEntries(['main', 'tree', 'morning'].map(id => [id, one(id, '.pg-avatar svg')]));
  Object.values(seats).forEach(e => { e.style.visibility = 'hidden'; });
  q = {seats, says, again, steps, after: rows.slice(rows.indexOf(fresh) + 1).map(r => $('.bt-ord', r)).filter(e => e && +e.textContent).map(e => [e, +e.textContent]), ask, allow: $('.ao', ask), told, times, chores, mine, now: one('calendar', '.pc-now'), program: $('code', program), passed, fresh, out: $('.ts-out', steps[2]), added: $$('.ts-diff *', steps[1]).filter(e => e.children.length && e.textContent.includes('port=0')).pop(), detail: one('tree', '.cu-inspector, .cu-ins, .bt-inspector')};
  const branch = join([box(dispatch), ...rows.slice(at, at + 7).map(r => box(r))]), whole = id => [0, 0, 1200, pages[id][1]];
  const letter = join([box(told, true), box($('.ap-det', ask))]), answer = join([box($('.ap-det', ask)), box(ask)].map((r, i) => i ? [r[0], box($('.ap-det', ask))[1], r[2], r[3]] : r)), end = join([box($('.ah', done)), box(done)]);
  const code = box(program, true), tested = join([box(title, true), box($('.cu-sub', head), true), box(passed), box(used, true)]);
  cuts = {
    main: [[0, ...pad(first, 26, 20), ...SIDE], [3.9, ...pad(first, 26, 20), ...SIDE], [4.5, ...pad(both, 26, 20), ...SIDE], [6.3, ...pad(both, 26, 20), ...SIDE], [7.1, ...whole('main'), ...WHOLE]],
    work: [[8, ...pad(narrow(run(steps[0]), 430), 14, 3, 12), ...SIDE], [10.3, ...pad(narrow(run(steps[0]), 430), 14, 3, 12), ...SIDE], [11, ...pad(narrow(run(steps[1]), 560), 14, 3, 12), ...SIDE], [13.1, ...pad(narrow(run(steps[1]), 560), 14, 3, 12), ...SIDE], [13.8, ...pad(narrow(run(steps[2]), 600), 14, 3, 12), ...SIDE], [15.3, ...pad(narrow(run(steps[2]), 600), 14, 3, 12), ...SIDE], [16, ...pad(letter, 18, 10, 3), ...SIDE], [17, ...pad(letter, 18, 10, 3), ...SIDE], [17.5, ...pad(answer, 18, 8), ...SIDE]],
    calendar: [[19.4, grid[0], hour(15.6), 520, 5.9 * 44, ...SIDE], [21.9, grid[0], hour(15.6), 520, 5.9 * 44, ...SIDE], [22.6, grid[0], hour(18.6), 400, 2.8 * 44, ...SIDE], [23.4, grid[0], hour(18.6), 400, 2.8 * 44, ...SIDE], [23.9, blank[0] + 320, blank[1] + 4, 300, 34, ...SIDE]],
    skill: [[23.9, code[0] + 240, code[1], 300, 34, ...SIDE], [24.7, ...pad(code, 16, 12), ...SIDE], [26.5, ...pad(code, 16, 12), ...SIDE], [27.2, ...pad(narrow(tested, tested[2] - tested[0] - 12), 20, 14), ...SIDE]],
    tree: [[28.1, ...pad(branch, 6, 8), ...SIDE], [32.2, ...pad(branch, 6, 8), ...SIDE], [33.1, ...whole('tree'), ...WHOLE]],
    night: [[34.4, ...pad(upTo(0), 10, 10), ...SIDE], [36.3, ...pad(upTo(0), 10, 10), ...SIDE], [37, ...pad(upTo(1), 10, 10), ...SIDE], ...times.slice(2).map((_, i) => [37.6 + i * .28, ...pad(upTo(i + 2), 10, 10), ...SIDE])],
    morning: [[41.6, ...pad(last, 26, 20), ...SIDE], [44.5, ...pad(last, 26, 20), ...SIDE], [45.3, ...whole('morning'), ...WHOLE]],
  };
  cuts.answered = [[18.3, ...pad(end, 18, 10), ...SIDE]];
};
// when a card is there, and how it moves: [time, right, down, size, opacity]
const moves = {
  main: [[1.15, 0, 0, .1, 0], [1.3, 0, 0, .25, 1], [1.95, 0, 0, 1, 1], [8, 0, 0, 1, 1], [8.9, 0, -1050, 1, 1]],
  work: [[8, 0, 1050, 1, 1], [8.9, 0, 0, 1, 1], [18.3, 0, 0, 1, 1]],
  answered: [[18.3, 0, 0, 1, 1], [19.4, 0, 0, 1, 1], [20.3, -1700, 0, 1, 1]],
  calendar: [[19.4, 1700, 0, 1, 1], [20.3, 0, 0, 1, 1], [24.1, 0, 0, 1, 1]],
  skill: [[23.85, 0, 0, 1, 0], [24.05, 0, 0, 1, 1], [28.1, 0, 0, 1, 1], [29, 0, 1050, 1, 1]],
  tree: [[28.1, 0, -1050, 1, 1], [29, 0, 0, 1, 1], [34.4, 0, 0, 1, 1], [35.3, 0, -1050, 1, 1]],
  night: [[34.4, 0, 1050, 1, 1], [35.3, 0, 0, 1, 1], [41.3, 0, 0, 1, 1], [42.2, 1700, 0, 1, 1]],
  morning: [[41.3, -1700, 0, 1, 1], [42.2, 0, 0, 1, 1], [46.9, 0, 0, 1, 1], [47.6, 0, 0, .1, 1], [47.7, 0, 0, .1, 0]],
};
const at = {};   // where each card is on the stage: left, top, scale, and the page's corner it shows
const blinks = [3.3, 5.9, 9.4, 12.3, 14.7, 17, 19, 21.2, 22.9, 25.6, 27.6, 43.5, 46];
const came = i => i < 2 ? 35.4 + i * 1.3 : 37.4 + (i - 2) * .28;   // when each failure of the night comes in

const draw = t => {
  const [hour] = keys(t, [[0, 7.6], [8, 8.2], [9, 11.4], [19.4, 12.4], [20.3, 15.8], [21.7, 16.4], [23.2, 19.8], [24.1, 20.2], [28.1, 21], [30.2, 25], [41.2, 27.6], [42.6, 31.4], [END, 31.6]]);
  const [pan, lift] = keys(t, [[0, 0, 0], [8, 8, 0], [8.9, 10, -24], [19.4, 14, -24], [20.3, 110, -24], [28.1, 116, -24], [29, 118, -4], [34.4, 120, -4], [35.3, 121, -24], [41.3, 126, -24], [42.2, 0, 0], [END, 0, 0]]);
  drawSky(hour, pan, lift, t);
  for (const id in cuts) {
    const m = moves[id], on = t >= m[0][0] && t < (id === 'work' ? 18.3 : m[m.length - 1][0]), el = card[id];
    el.style.visibility = on ? 'visible' : 'hidden';
    const [x, y, w, h, l, r, a, b] = keys(t, cuts[id]), [dx, dy, size, o] = keys(t, m), z = Math.min((r - l) / w, (b - a) / h, 3.1) * size;
    const left = (l + r) / 2 + dx - w * z / 2, top = (a + b) / 2 + dy - h * z / 2;
    at[id] = [left, top, z, x, y, w, h];
    if (!on) continue;
    el.style.width = `${w}px`; el.style.height = `${h}px`; el.style.opacity = o;
    el.style.transform = `translate(${left}px,${top}px) scale(${z})`;
    el.firstChild.style.transform = `translate(${-x}px,${-y}px)`;
  }
  /** A place on an app's page, on the stage. */
  const on = (id, x, y) => { const [left, top, z, ox, oy] = at[id]; return [left + (x - ox) * z, top + (y - oy) * z]; };
  const middle = (id, el, fx = .5, fy = .5) => { const r = el.getBoundingClientRect(); return on(id, lerp(r.left, r.right, fx), lerp(r.top, r.bottom, fy)); };

  // the app opens, and it speaks first
  show(icon, Math.max(1 - clamp((t - 1.3) / .3), clamp((t - 47.5) / .3)), 0, 0, 1 - .1 * within(t, .72, .95, .08));
  if (t < 9) { write($('.md', q.says[0]), (t - 2) / .9); q.says[1].style.opacity = pop(t, 4.2, .3); write($('.md', q.says[1]), (t - 4.4) / 1.2); }
  // it fixes the test
  if (t > 8 && t < 18.4) {
    q.added.style.opacity = pop(t, 11.9, .3); write(q.out, (t - 13.9) / .7);
    const yes = t > 18.05, near = t > 17.5; q.allow.style.background = yes ? 'var(--ar-accent)' : near ? 'var(--ar-raise)' : ''; q.allow.style.color = yes ? 'var(--ar-surface)' : '';
  }
  // it makes its own plans
  if (t > 19.3 && t < 24.2) { q.now.style.top = `${keys(t, [[21.7, 16.4], [23.2, 20]])[0] * 44}px`; for (const [e, from] of [[q.chores, 20.5], [q.mine, 21.2]]) { const u = go(t, from, .6); e.style.height = `${42 * u}px`; e.style.opacity = clamp(u * 4); } }
  // it learns, and tests what it learned
  if (t > 23.8 && t < 29.1) { write(q.program, (t - 24.3) / 1.6); q.passed.style.opacity = pop(t, 27.3, .3); }
  // what it learned becomes a reaction
  if (t > 28.1 && t < 35.4) { const u = go(t, 30.7, .6); q.after.forEach(([e, n]) => { e.textContent = u > .5 ? n : n - 1; }); q.fresh.style.height = `${30 * u}px`; q.fresh.style.minHeight = 0; q.fresh.style.overflow = 'hidden'; q.fresh.style.opacity = clamp(u * 3 - 1); q.fresh.style.background = `rgba(238,61,150,${.42 * (1 - go(t, 32.1, .8)) * u})`; }
  bits.forEach(([el, y, from]) => { const a = pop(t, from, .4), u = go(t, from + .8, .9), [tx, ty] = middle('tree', q.fresh, .35, 0); show(el, a * (1 - clamp((u - .75) / .25)), lerp(80, tx, u), lerp(y, ty, u) + (1 - a) * 20, lerp(1, .3, u)); });
  // which answers for it while it sleeps
  if (t > 34.3 && t < 42.3) q.times.forEach(([event, done], i) => { event.style.opacity = pop(t, came(i), .25); done.style.opacity = pop(t, came(i) + (i < 2 ? .6 : .12), .25); });
  // the next morning
  if (t > 41) write($('.md', q.again[q.again.length - 1]), (t - 42.5) / 1.1);

  // Ghost Bot stays beside the card it has to do with; the pointer is the owner's
  const by = (id, f, size) => () => { const [left, top, z, , , , h] = at[id]; return [Math.max(size * .56, left - size * .62), top + h * z * f]; }, scr = (x, y) => () => [x, y];
  const track = list => {
    const i = list.findIndex(k => k[0] > t), b = i < 0 ? list[list.length - 1] : list[i], a = i < 1 ? b : list[i - 1], u = a === b ? 0 : ease((t - a[0]) / (b[0] - a[0])), p = a[1](), r = b[1]();
    return [lerp(p[0], r[0], u), lerp(p[1], r[1], u), ...a.slice(2).map((v, k) => lerp(v, b[k + 2], u))];
  };
  // its seat in the window's corner: exactly where, and as large as, the app draws its avatar
  const avatar = id => () => middle(id, q.seats[id]), seat = id => q.seats[id].getBoundingClientRect().width * at[id][2];
  // time, where, size, eyes open, looking right, looking down
  const [gx, gy, size, open, lookX, lookY] = track([
    [0, scr(800, 470), 1, .12, 0, 0], [1.2, scr(800, 470), 1, .12, 0, 0], [2, by('main', .45, 210), 210, .12, 0, 0], [2.2, by('main', .45, 210), 210, 1, 1, 0], [6.3, by('main', .5, 210), 210, 1, 1, .2], [7.1, avatar('main'), seat('main'), 1, 0, 0], [8, avatar('main'), seat('main'), 1, 0, 0],
    [8.9, by('work', .5, 190), 190, 1, 1, -.2], [18.2, by('work', .5, 190), 190, 1, 1, .1], [18.3, by('answered', .5, 190), 190, 1, 1, .1], [19.4, scr(205, 500), 190, 1, 1, 0],
    [20.3, scr(190, 480), 200, 1, 1, 0], [23.4, scr(190, 480), 200, 1, 1, .1], [24.2, scr(180, 540), 190, 1, 1, -.2], [28.1, scr(180, 540), 190, 1, 1, .1],
    [29, scr(190, 640), 200, .9, 0, 0], [29.8, scr(190, 640), 200, .1, 0, 0], [32.2, scr(190, 640), 200, .1, 0, 0], [33.1, avatar('tree'), seat('tree'), .1, 0, 0], [34.4, avatar('tree'), seat('tree'), .1, 0, 0],
    [35.3, scr(180, 560), 200, .1, 0, 0], [41.3, scr(180, 560), 200, .1, 0, 0],
    [42.2, scr(200, 480), 210, 1, 1, 0], [44.5, scr(200, 480), 210, 1, 1, .1], [45.3, avatar('morning'), seat('morning'), 1, 0, 0], [46.9, avatar('morning'), seat('morning'), 1, 0, 0], [47.6, scr(800, 470), 1, .1, 0, 0],
  ]);
  const blink = open > .6 && blinks.some(b => Math.abs(t - b) < .075) ? .1 : 1;
  show(ghost, clamp((size - 2) / 10), gx - size / 2, gy - size / 2 + Math.sin(t * 2.1) * size * .015 * clamp(size / 60), size / 64);
  eyes.setAttribute('transform', `translate(${32 + lookX * 4} ${31 + lookY * 4}) scale(1 ${open * blink}) translate(-32 -31)`);
  const button = () => middle('work', q.allow, .42, .6);
  const [cx, cy, seen] = track([[0, scr(1180, 1010), 1], [.2, scr(1180, 1010), 1], [.7, scr(820, 500), 1], [1.1, scr(820, 500), 1], [1.6, scr(1250, 1050), 0],
    [16.6, scr(1500, 1000), 0], [16.8, scr(1450, 950), 1], [17.6, button, 1], [18.3, button, 1], [18.9, scr(1500, 1000), 0]]);
  show(cursor, seen, cx, cy, 1.25 * (1 - .14 * Math.max(within(t, .72, .86, .06), within(t, .92, 1.06, .06), within(t, 17.95, 18.2, .08))));
};
const bits = [[L('CI failed again', 'CI 又失败了'), 150, 29.4], [L('Ran it again', '重跑一次'), 220, 29.6], [L('It passed', '通过了'), 290, 29.8]].map(([text, y, from]) => { const el = document.createElement('div'); el.className = 'bit'; el.textContent = text; $('#top').append(el); return [el, y, from]; });

/* ── playing ── */
const fit = () => { const s = Math.max(innerWidth / W, innerHeight / H); $('#stage').style.transform = `translate(${(innerWidth - W * s) / 2}px,${(innerHeight - H * s) / 2}px) scale(${s})`; };
fit(); addEventListener('resize', fit);
let start = 0, held = null, left = null;   // when it started; a moment that is held; where it was when it went out of view
const clockNow = () => performance.now() / 1000;
window.film = {length: END, seek: t => { held = t; draw(t); }, play: t => { held = null; start = clockNow() - t; if (left !== null) left = t; }};
const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
Promise.all(Object.keys(pages).map(id => new Promise(ok => { const f = card[id].firstChild, there = () => { doc[id] = f.contentDocument; ok(doc[id].fonts.ready); }; if (f.contentDocument && f.contentDocument.readyState === 'complete' && f.contentDocument.body && f.contentDocument.body.children.length) there(); else f.onload = there; }))).then(() => {
  setup();
  film.play(0);
  if (params.has('t')) held = +params.get('t'); else if (still) held = 6;
  new IntersectionObserver(([e]) => { if (e.isIntersecting && left !== null) { start = clockNow() - left; left = null; } else if (!e.isIntersecting) left ??= clockNow() - start; }, {threshold: .15}).observe(document.documentElement);
  const tick = () => {
    requestAnimationFrame(tick);
    if (left !== null && held === null) return;
    const t = held ?? (clockNow() - start) % END;
    draw(t);
    if (parent !== window) parent.postMessage({film: t, length: END}, location.origin);
  };
  tick();
});
addEventListener('message', e => { if (e.origin === location.origin && e.data && typeof e.data.seek === 'number') { if (still) film.seek(e.data.seek + 4); else film.play(e.data.seek); } });
})();
