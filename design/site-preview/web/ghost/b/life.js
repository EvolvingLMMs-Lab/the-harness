/* Between the homepage's two statements: one day of Ghost Bot in four tabs (DAY, REFLEX, NIGHT,
   YOUR CALL) over one window that shows the app's own pages (film/app/, taken from the app by
   film-capture), scaled whole, with one spotlight per tab. Styles are in b.css (.life-mid).
   ghost.js draws the empty section; this file fills and runs it. The tabs rotate while the
   window is on screen; a click on a tab stays on that tab. */
(() => {
const host = document.querySelector('[data-life-mid]');
if (!host) return;
const zh = new URLSearchParams(location.search).get('lang') === 'zh';
const lang = zh ? 'zh' : 'en';
const L = v => Array.isArray(v) ? v[zh ? 1 : 0] : v;
const app = new URL('../film/app/', document.currentScript.src).href;
const theme = () => document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];

const T = {
  a: [["CI failed 14 times last night. <em>Nobody was woken up.</em>", "昨晚 CI 挂了 14 次，<em>谁也没被叫醒。</em>"],
      ["Each failure arrived as an event. Ghost Bot’s behavior tree already had an answer for it, so it ran <code>rerun_flaky_ci</code> on the spot, without waking the model. In the morning it tells you once.", "每次失败都是一个事件进来。Ghost Bot 的行为树已经有现成的应对，当场跑 <code>rerun_flaky_ci</code>，不叫醒模型。早上再跟你说一声。"]],
  b: [["Your day and its day, <em>on one calendar.</em>", "你的安排和它的安排，<em>在同一本日历上。</em>"],
      ["Scheduled is what you asked for. Autonomous is what it decided to do. Switch on Autonomous mode and it spends its own daily budget, with a share kept back for you.", "“计划任务”是你交代的，“自主运行”是它自己定的。打开自主执行，它花的是自己那份每日预算，还给你留着一份。"]],
  c: [["The first time, it thinks. <em>After that, it’s a reflex.</em>", "第一次靠想，<em>之后就是反射。</em>"],
      ["Red CI cost a model call, three steps and a one-line diff. That evening it wrote the flaky case down as a skill, tested it, and hung it on its behavior tree with a condition. Next time, the tree answers before the model is asked.", "第一次 CI 红了，花了一次模型、三步操作、一行改动。当晚它把偶发失败写成一个技能，测过，再带着触发条件挂到行为树上。下次同样的事件进来，树先接住，不用问模型。"]],
  d: [["Its own work, it finishes. <em>Yours, it asks.</em>", "自己的事，自己做完。<em>你的事，先问你。</em>"],
      ["Fixing a test is inside its own space. Publishing tinyq 0.4.1 to PyPI uses your account, so it stops with the exact command and waits: allow once, for this session, or say no and why.", "修测试在它自己的范围里。把 tinyq 0.4.1 发到 PyPI 用的是你的账号，所以它停下来，把要跑的命令摆出来等你：允许一次、本次会话都允许，或者拒绝并说明原因。"]],
  stats: [['14', ['reruns', '次重跑']], ['0', ['model calls', '次调模型']], ['1', ['message', '条消息']]],
};

/* ── where things are on a page ── */
const rect = el => { const r = el.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
const join = list => [0, 1, 2, 3].map(k => Math[k < 2 ? 'min' : 'max'](...list.map(r => r[k])));
const els = (d, sels) => sels.flatMap(s => typeof s === 'string' ? $$(s, d) : [s].flat()).filter(Boolean);
const box = (d, ...sels) => join(els(d, sels).map(rect));
const pad = (r, x, y = x) => [r[0] - x, r[1] - y, r[2] + x, r[3] + y];
const scroller = el => { for (let p = el.parentElement; p; p = p.parentElement) { const o = getComputedStyle(p).overflowY; if ((o === 'auto' || o === 'scroll') && p.scrollHeight > p.clientHeight) return p; } };
/* scroll the app's own list so these elements sit in view, and return where they will end up */
const reveal = (d, sels, where = .5) => {
  const list = els(d, sels); if (!list.length) return [0, 0, 0, 0];
  const r = join(list.map(rect)), sc = scroller(list[0]); if (!sc) return r;
  (d.scrolled ??= new Set()).add(sc);
  const v = rect(sc), want = v[1] + Math.max(16, (v[3] - v[1] - (r[3] - r[1])) * where);
  const to = Math.max(0, Math.min(sc.scrollHeight - sc.clientHeight, sc.scrollTop + r[1] - want));
  const dy = to - sc.scrollTop; sc.scrollTo({top: to, behavior: d.instant ? 'instant' : 'smooth'});
  return [r[0], Math.max(v[1], r[1] - dy), r[2], Math.min(v[3], r[3] - dy)];
};

/* ── per page: put it into a state ── */
const usd = v => '$' + v.toFixed(2);
const setup = {calendar(d) { const s = $('.pc-scroll', d); if (s) s.scrollTop = 14.6 * 44; }};
const autonomous = (d, on) => {
  const c = $('[data-own]', d); if (c) c.checked = on;
  const b = $('.pc-budget', d); if (!b) return;
  b.hidden = !on;
  const own = .38, total = 2, reserve = .5, free = total - reserve;
  $('.ubar i', b).style.cssText = `width:${on ? own / free * 100 : 0}%;transition:width 1.2s .3s`;
  $('small', b).innerHTML = zh ? `自主 ${usd(own)} / ${usd(free)} · <span style="white-space:nowrap">保留 ${usd(reserve)}</span>`
                              : `Autonomous ${usd(own)} / ${usd(free)} · <span style="white-space:nowrap">${usd(reserve)} reserved</span>`;
};
/* each night run is "Events → event → reaction" followed directly by its own "action" row */
const nightAt = (d, k) => {
  const runs = $$('.pg-feed > .quiet-run', d), run = runs[k], act = run?.nextElementSibling?.matches('.acts') ? run.nextElementSibling : null;
  runs.forEach((r, i) => r.classList.toggle('still', i === k));
  return pad(reveal(d, [run, act], .4), 8, 4);
};
/* the first task: its step header down to the end of the one-line diff */
const taskBox = d => { const a = $('details.act', d); if (!a) return [0, 0, 0, 0]; a.open = true; $$('.ts-det', a).forEach(x => x.open = true); return pad(reveal(d, [$('summary', a), ...$$('.ts-det', a)], .3), 10, 8); };
const learnEv = d => $$('.pc-ev', d).find(e => /^20:00/.test($('small', e)?.textContent || ''));
/* the day's blocks, from the first one down to the 20:00 learning block */
const dayBox = d => { const all = $$('.pc-ev', d), last = learnEv(d); const list = last ? all.filter(e => rect(e)[1] <= rect(last)[1]) : all; return pad(reveal(d, list, .5), 10, 10); };
const askBox = d => pad(reveal(d, [$$('.pg-feed > .pe.say', d).pop(), $('.pe.card.ask', d)], .6), 12, 10);

/* ── the steps: page, spotlight (and state), caption, how long ── */
const S = {
  day0: {page: 'calendar', cap: [['Calendar', '日历'], ['Autonomous mode on', '自主执行已开']], focus: d => { autonomous(d, true); return dayBox(d); }, hold: 3200},
  day1: {page: 'calendar', cap: [['Calendar', '日历'], ['20:00 · Learn to handle flaky CI', '20:00 · 学会处理偶发的 CI 失败']], focus: d => { autonomous(d, true); return dayBox(d); }, hold: 3600},
  task: {page: 'work', cap: ['tinyq / tinyq', ['Task · 3 steps', '任务 · 3 步']], focus: taskBox, hold: 3600},
  skill: {page: 'skill', cap: [['Customizations · Skills', '自定义 · 技能'], 'rerun_flaky_ci'], focus: d => pad(box(d, '.cu-ins-head', $$('.cu-code', d).pop()), 14, 10), hold: 3600},
  tree: {page: 'tree', cap: [['Customizations · Behavior Tree', '自定义 · 行为树'], 'rerun_flaky_ci'], focus: d => { $$('.cu-right textarea', d).forEach(a => { a.style.height = 'auto'; a.style.height = a.scrollHeight + 4 + 'px'; }); return pad(box(d, '.cu-right .cu-ins-head', '.cu-right .cu-form-foot'), 14, 10); }, hold: 4000},
  /* the box stays on one run (event → reaction → action) while the caption counts through the night */
  night0: {page: 'night', cap: ['GitHub · lin/tinyq', ['01:12 · 1 of 14', '01:12 · 第 1 次，共 14 次']], focus: d => nightAt(d, 0), hold: 2200},
  night1: {page: 'night', cap: ['GitHub · lin/tinyq', ['02:47 · 5 of 14', '02:47 · 第 5 次，共 14 次']], focus: d => nightAt(d, 0), hold: 2000},
  night2: {page: 'night', cap: ['GitHub · lin/tinyq', ['04:05 · 9 of 14', '04:05 · 第 9 次，共 14 次']], focus: d => nightAt(d, 0), hold: 2000},
  night3: {page: 'night', cap: ['GitHub · lin/tinyq', ['06:31 · 14 of 14', '06:31 · 第 14 次，共 14 次']], focus: d => nightAt(d, 0), hold: 2200},
  morning: {page: 'morning', cap: ['Main', '08:02'], focus: d => { $$('.pg-feed > .quiet-run', d).forEach(e => e.open = true); const s = $$('.pg-feed .pe.say', d); return pad(reveal(d, [$$('.pg-feed > .quiet-run', d).pop(), s[s.length - 1]], .6), 12, 10); }, hold: 4200},
  ask: {page: 'work', cap: ['tinyq / tinyq', ['Waiting for you', '等你批准']], focus: askBox, hold: 3600},
  done: {page: 'answered', cap: ['tinyq / tinyq', ['Approved', '已批准']], focus: askBox, hold: 3000},
};
/* one day, in order: it books time to learn → learns it that evening → the tree handles the night → your call */
const TABS = [
  {k: ['DAY', '白天'], t: ['Its own calendar', '自己的日历'], steps: ['day0', 'day1'], copy: T.b},
  {k: ['REFLEX', '反射'], t: ['Solve once', '做一次就会'], steps: ['task', 'skill', 'tree'], copy: T.c},
  {k: ['NIGHT', '夜里'], t: ['While you sleep', '你睡着的时候'], steps: ['night0', 'night1', 'night2', 'night3', 'morning'], copy: T.a, stats: true},
  {k: ['YOUR CALL', '你拍板'], t: ['It asks first', '先问你'], steps: ['ask', 'done'], copy: T.d},
];
const all = TABS.flatMap(t => t.steps), starts = TABS.map((t, i) => TABS.slice(0, i).reduce((n, x) => n + x.steps.length, 0));

host.innerHTML = `<div class="lm-tabs" role="tablist">${TABS.map(t => `<button type="button" role="tab"><small>${L(t.k)}</small>${L(t.t)}</button>`).join('')}</div>
<div class="lm-stack">${TABS.map(t => `<div class="lm-copy"><div><h2>${L(t.copy[0])}</h2>${t.stats ? `<div class="lm-stats">${T.stats.map(([n, s]) => `<div><b>${n}</b><span>${L(s)}</span></div>`).join('')}</div>` : ''}</div><p>${L(t.copy[1])}</p></div>`).join('')}</div>
<div class="lm-win"><div class="lm-shot" role="img" aria-label="${L('The Ghost Bot app', 'Ghost Bot 应用界面')}"></div><div class="lm-under"><span><b data-cap></b><span data-capr></span></span><span class="lm-dots"></span></div></div>`;
const tabs = $('.lm-tabs', host), shot = $('.lm-shot', host), dots = $('.lm-dots', host);

/* the app's own macOS title bar: traffic lights and the brand, no menus or window buttons */
const macBar = d => {
  const h = $('.pg-titlebar', d); if (!h || h.classList.contains('is-mac')) return;
  h.classList.add('is-mac');
  h.innerHTML = '<span class="tb-mac-inset"><i style="background:#ff5f57"></i><i style="background:#febc2e"></i><i style="background:#28c840"></i></span><span class="tb-brand">The Harness</span><span class="tb-drag"></span>';
  const st = d.createElement('style');
  st.textContent = '.tb-mac-inset{display:flex;align-items:center;gap:8px;padding-left:13px;box-sizing:border-box}.tb-mac-inset i{width:12px;height:12px;border-radius:50%;box-shadow:inset 0 0 0 .5px rgba(0,0,0,.14)}';
  d.head.append(st);
};

const W = 1200, H = 752;
const spot = document.createElement('div'); spot.className = 'lm-spot'; shot.append(spot);
/* title bar and sidebar are the same on every page: dim them one step */
const chrome = document.createElement('div'); chrome.className = 'lm-chrome';
chrome.innerHTML = '<i style="left:0;top:0;width:1200px;height:32px"></i><i style="left:0;top:32px;width:232px;height:720px"></i>';
shot.append(chrome);
const frames = {};
let i = 0, timer = 0, visible = false, started = false, seq = 0, tab = -1, pinned = -1, k = 1, ox = 0, oy = 0, r = null;

const load = () => Promise.all([...new Set(all.map(s => S[s].page))].map(p => new Promise(ok => {
  const f = document.createElement('iframe');
  f.tabIndex = -1; f.setAttribute('aria-hidden', 'true'); f.title = '';
  f.onload = () => { const d = f.contentDocument; if (d) { d.documentElement.dataset.theme = theme(); macBar(d); setup[p]?.(d); } setTimeout(ok, 350); };
  f.src = `${app}${p}.${lang}.html`;
  shot.prepend(f); frames[p] = f; fit();
})));
/* wide: the whole window scaled to fit. phone (fixed 340px height): zoomed to the box, never below 70%, and panned to it */
const fit = () => {
  const w = shot.clientWidth, h = shot.clientHeight, phone = h / H > w / W * 1.05;
  ox = oy = 0; k = w / W;
  if (phone) {
    const b = r || [0, 0, W, H], bw = b[2] - b[0], bh = b[3] - b[1];
    k = Math.max(.7, Math.min(1, (w - 16) / bw, (h - 16) / bh));
    /* center the box if it fits; if it is wider or taller than the screen, start from its left or top edge */
    const want = (lo, hi, view) => (hi - lo) * k <= view - 16 ? view / 2 - (lo + hi) / 2 * k : 8 - lo * k;
    ox = Math.max(w - W * k, Math.min(0, want(b[0], b[2], w)));
    oy = Math.max(h - H * k, Math.min(0, want(b[1], b[3], h)));
  }
  const tf = `translate(${ox}px,${oy}px) scale(${k})`;
  for (const f of Object.values(frames)) f.style.transform = tf;
  chrome.style.transform = tf;
  if (r) place(r);
};
const place = b => {
  const c = [Math.max(0, b[0]), Math.max(0, b[1]), Math.min(W, b[2]), Math.min(H, b[3])];
  Object.assign(spot.style, {left: ox + c[0] * k + 'px', top: oy + c[1] * k + 'px', width: (c[2] - c[0]) * k + 'px', height: (c[3] - c[1]) * k + 'px'});
};
const light = b => {
  r = b;
  /* a box that is not showing appears in place; on a page change the page lands in place too, then fades in */
  const jump = !spot.classList.contains('on'), movers = [...Object.values(frames), chrome];
  if (jump) { spot.style.transition = 'opacity .35s'; movers.forEach(e => e.style.transition = 'opacity .28s ease'); }
  fit();
  if (jump) { spot.offsetWidth; spot.style.transition = ''; movers.forEach(e => e.style.transition = ''); }
  spot.classList.add('on');
};
const showTab = t => {
  if (t === tab) return;
  tab = t;
  const hold = TABS[t].steps.reduce((n, s) => n + S[s].hold, 0);
  $$('button', tabs).forEach((b, j) => { b.classList.remove('on'); b.setAttribute('aria-selected', j === t); b.style.setProperty('--hold', hold + 'ms'); if (j === t) { b.offsetWidth; b.classList.add('on'); } });
  $$('.lm-copy', host).forEach((c, j) => c.classList.toggle('on', j === t));
  dots.innerHTML = TABS[t].steps.map(() => '<i></i>').join('');
};
const next = n => { if (pinned < 0) return (n + 1) % all.length; const a = starts[pinned], b = starts[pinned + 1] ?? all.length; return n + 1 < b ? n + 1 : a; };
const go = n => {
  clearTimeout(timer);
  const my = ++seq, s = S[all[n]], f = frames[s.page];
  i = n;
  if (f) {
    const fresh = !f.classList.contains('on');
    /* the box lands only after the app's list has finished scrolling */
    const scrolls = () => [...(f.contentDocument?.scrolled || [])].map(e => e.scrollTop).join();
    const settle = (m = 0, last = null) => setTimeout(() => {
      if (my !== seq || !f.contentDocument?.body) return;
      const now = scrolls();
      if (now === last || m > 14) light(s.focus(f.contentDocument)); else settle(m + 1, now);
    }, m ? 90 : 250);
    if (fresh) {
      /* page change: fade the old page out completely, land the new page and its box while hidden, then fade in */
      spot.classList.remove('on');
      for (const g of Object.values(frames)) g.classList.remove('on');
      setTimeout(() => {
        const d = f.contentDocument; if (my !== seq || !d?.body) return;
        d.instant = true; const r0 = s.focus(d); d.instant = false;
        if (r0) light(r0); f.classList.add('on'); settle();
      }, 300);
    } else if (f.contentDocument?.body) { s.focus(f.contentDocument); settle(); }
  }
  const t = starts.findLastIndex(x => x <= n);
  showTab(t);
  $$('i', dots).forEach((e, j) => e.classList.toggle('on', j === n - starts[t]));
  $('[data-cap]', host).textContent = L(s.cap[0]);
  $('[data-capr]', host).textContent = L(s.cap[1]);
  if (visible) timer = setTimeout(() => go(next(i)), s.hold);
};
$$('button', tabs).forEach((b, j) => b.addEventListener('click', () => { pinned = j; tabs.classList.add('paused'); if (started) go(starts[j]); else i = starts[j]; }));

/* nothing loads or rotates until the window is on screen */
new IntersectionObserver(([e]) => {
  visible = e.isIntersecting;
  if (!visible) { clearTimeout(timer); return; }
  if (!started) { started = true; load().then(() => go(i)); } else go(i);
}, {threshold: .3}).observe(shot);
new ResizeObserver(() => started && fit()).observe(shot);
/* the page's day/night switch reaches the app's pages too */
new MutationObserver(() => { for (const f of Object.values(frames)) { const d = f.contentDocument; if (d) d.documentElement.dataset.theme = theme(); } })
  .observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});
showTab(0);
})();
