/* Between the homepage's two statements: four things Ghost Bot does, one row each. A row is a short
   heading and two lines of text beside one small element in the app's own look (tokens from archive.css).
   The elements keep the app's own structure (calendar, learned page, approval card) and only their key words;
   grey bars stand where an example's text would be.
   Styles are in b.css (.life-mid). ghost.js draws the empty section; this file fills it. */
(() => {
const host = document.querySelector('[data-life-mid]');
if (!host) return;
const zh = new URLSearchParams(location.search).get('lang') === 'zh';
const L = (en, cn) => zh ? cn : en;
const hh = h => String(h).padStart(2, '0') + ':00';

/* 1 · the calendar, cut down to two hours: one block of each kind, back to back */
const day = () => {
  const ev = (cls, from, name) => `<div class="lc-ev ${cls}" style="--from:${from}"><b>${name}</b><span>${hh(from)}–${hh(from + 1)}</span></div>`;
  return `<div class="lc lc-cal">
  <div class="lc-head"><b>${L('Thursday, December 3', '12月3日 周四')}</b><span>${L('Day', '日')}</span></div>
  <div class="lc-grid">${[14, 15, 16].map(h => `<i style="--h:${h}"><span>${hh(h)}</span></i>`).join('')}
    ${ev('sched', 14, L('Scheduled', '计划任务'))}${ev('auto', 15, L('Autonomous', '自主运行'))}</div>
  <div class="lc lc-budget"><b>${L('Today’s budget', '今日自主预算')}</b><div class="lc-bar"><i></i></div><span>${L('Autonomous $0.38 / $1.50<br>$0.50 reserved', '自主 $0.38 / $1.50<br>保留 $0.50')}</span></div></div>`;
};

/* 2 · a memory is a note to read; an ability is a new branch on the growing behavior tree.
   Left: a page of grey text lines. Right: the tree, its newest branch lit and runnable. */
const learn = () => {
  const lines = [L('Your preferences', '你的偏好'), L('Your habits', '你的习惯'), L('Where you left off', '上次聊到哪'), L('Project context', '项目背景'), L('Names you use', '常用的称呼')].map(t => `<span>${t}</span>`).join('');
  const n = (x, y, cls = '') => `<rect class="${cls}" x="${x - 15}" y="${y - 7}" width="30" height="14" rx="5"/>`;
  const e = (x1, y1, x2, y2, cls = '') => `<path class="${cls}" d="M${x1} ${y1 + 7}V${(y1 + y2) / 2}H${x2}V${y2 - 7}"/>`;
  return `<div class="lc-pair">
  <div class="lc lc-mem"><p class="lc-k">${L('Other agents', '别的 agent')}</p><b class="lc-t">${L('Memory', '记忆')}</b><div class="lc-note">${lines}</div></div>
  <div class="lc lc-skill"><p class="lc-k">Ghost Bot</p><b class="lc-t">${L('Ability', '能力')}</b>
    <svg class="lc-tree" viewBox="0 0 200 128" aria-hidden="true">
      <g class="ed">${e(100, 14, 42, 62)}${e(100, 14, 100, 62)}${e(42, 62, 20, 110)}${e(42, 62, 64, 110)}${e(100, 14, 158, 62)}</g>${e(158, 62, 158, 110, 'new')}
      <g class="nd">${n(100, 14)}${n(42, 62)}${n(100, 62)}${n(158, 62)}${n(20, 110)}${n(64, 110)}</g>
      <rect class="new" x="120" y="98" width="76" height="24" rx="7"/><path class="play" d="M131 104.5v11l9-5.5z"/><text x="146" y="114.5">${L('Ability', '能力')}</text>
    </svg><em class="lc-pass">${L('own test passed', '自测通过')}</em></div></div>`;
};

/* 3 · the night's runs as the app's list: each one done, grey bars where its name would be,
   and the model counter at the foot staying at zero */
const night = () => `<div class="lc lc-log">
  <div class="lc-lh"><b>${L('Autonomous', '自主运行')}</b></div>
  ${[L('Back up the workspace', '备份工作区'), L('File new downloads', '归档新下载的文件'), L('Check services are up', '检查服务是否在线'), L('Sync the calendar', '同步日历')].map(job => `<div class="lc-r"><i class="lc-ok">✓</i><span class="lc-run"><i></i>${job}</span><em>${L('done', '完成')}</em></div>`).join('')}
  <div class="lc-foot"><span>${L('Model calls', '调用模型')}</span><b>0</b></div></div>`;

/* 4 · yours waits on the app's approval card; its own is simply done */
const ask = () => `<div class="lc-stack">
  <div class="lc lc-ask"><b class="lc-at">${L('Uses your account', '要用你的账户')}</b><p class="lc-aq">${L('Allow?', '允许继续？')}</p>
    <div class="lc-opt"><kbd>1</kbd>${L('Allow once', '允许一次')}</div><div class="lc-opt"><kbd>2</kbd>${L('Allow for this session', '本会话始终允许')}</div><div class="lc-opt"><kbd>3</kbd>${L('Deny and explain', '拒绝并说明')}</div></div>
  <div class="lc lc-done"><svg viewBox="0 0 120 120" aria-hidden="true"><circle cx="60" cy="60" r="50"/><path d="M40 61l14 14 27-30"/></svg>
    <b>${L('Its own', '它自己的事')}</b><span>${L('all done', '全部做完')}</span></div></div>`;

const ROWS = [
  {k: L('CALENDAR', '日历'), v: day,
   h: L('What you ask for and what it decides,<br><em>on one calendar.</em>', '你交代的事，它自己想做的事，<br><em>排在同一本日历上。</em>'),
   p: L('What you ask for is Scheduled. What it decides on its own is Autonomous, paid from its own daily budget.',
        '你交代的是计划任务，它自己定的是自主运行。自主运行花的是它自己那份每日预算。')},
  {k: L('ABILITIES', '能力'), v: learn,
   h: L('Other agents learn memories.<br><em>Ghost Bot learns abilities.</em>', '别的 agent 学到的是记忆，<br><em>Ghost Bot 学到的是能力。</em>'),
   p: L('A memory helps an agent understand you next time. An ability is a skill that runs: tested, grown onto its behavior tree, and done by itself next time.',
        '记忆只能让 agent 下次更懂你。能力是一段能直接运行的技能，测过之后长到生长行为树上，下次同样的事它自己就能做。')},
  {k: L('WHILE YOU’RE AWAY', '你不在的时候'), v: night,
   h: L('While you’re away,<br><em>it keeps working.</em>', '你不在的时候，<br><em>它也在做事。</em>'),
   p: L('An ability it has learned runs on its own, without stopping to think or paying for a model. It tells you only when there is something to tell.',
        '学会的能力自己按时跑，不用停下来想，也不花模型的钱。有结果了，它才来告诉你。')},
  {k: L('APPROVALS', '审批'), v: ask,
   h: L('Yours, it asks first.<br><em>Its own, it finishes.</em>', '你的事，先问你。<br><em>它自己的事，它自己做完。</em>'),
   p: L('What is its own, it finishes. Anything that uses your accounts stops and waits for you.',
        '它自己的事，它自己做完。要用到你账户的事，它先停下来问你。')},
];

host.innerHTML = ROWS.map(r => `<div class="lm-row">
<div class="lm-text"><p class="ar-meta">${r.k}</p><h2>${r.h}</h2><p class="lm-p">${r.p}</p></div>
<div class="lm-vis">${r.v()}</div></div>`).join('');

/* rows fade in as they arrive */
const seen = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add('in'); seen.unobserve(e.target); } }), {threshold: .25});
host.querySelectorAll('.lm-row').forEach(r => seen.observe(r));
})();
