/* Embedded Ghost Bot desktop app preview.
   Uses the app's own markup and CSS (ui/app.css + ui/tokens.css) on a native 1280x768 canvas
   scaled proportionally to fit any container width cleanly.
   ?scene=first|project|called|own|night  &lang=zh */
(() => {
const params = new URLSearchParams(location.search);
const zh = params.get('lang') === 'zh';
document.documentElement.lang = zh ? 'zh-CN' : 'en';
const L = (en, cn) => zh ? cn : en;
const I = window.APP_ICONS || {};
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const code = s => `<code>${esc(s)}</code>`;
const NAME = 'Ghost Bot';
const soul = 'M41.50 56.74 A26.5 26.5 0 1 1 48.69 52.58 C48.61 52.70 48.24 53.13 48.20 53.26 C48.16 53.40 47.65 53.66 48.46 53.41 C49.26 53.16 52.04 52.05 53.05 51.76 C54.07 51.46 54.10 51.62 54.55 51.66 C54.99 51.70 55.38 51.84 55.72 51.99 C56.06 52.14 56.31 52.33 56.58 52.58 C56.84 52.82 56.85 52.61 57.31 53.48 C57.76 54.34 58.95 57.04 59.28 57.75 C59.10 57.65 58.78 57.62 58.22 57.11 C57.66 56.60 56.46 55.18 55.94 54.71 C55.41 54.24 55.47 54.28 55.08 54.30 C54.69 54.32 54.56 54.24 53.58 54.82 C52.61 55.40 50.25 57.18 49.20 57.79 C48.15 58.41 47.96 58.41 47.28 58.51 C46.60 58.61 45.93 58.68 45.14 58.40 C44.36 58.12 43.19 57.10 42.58 56.83 C41.97 56.55 41.68 56.75 41.50 56.74 Z M23.4 23.2 A1.6 1.6 0 0 1 25.0 24.8 V37.2 A1.6 1.6 0 0 1 23.4 38.8 A1.6 1.6 0 0 1 21.8 37.2 V24.8 A1.6 1.6 0 0 1 23.4 23.2 Z M40.6 23.2 A1.6 1.6 0 0 1 42.2 24.8 V37.2 A1.6 1.6 0 0 1 40.6 38.8 A1.6 1.6 0 0 1 39.0 37.2 V24.8 A1.6 1.6 0 0 1 40.6 23.2 Z';
const avatar = `<svg class="gh-svg" width="26" height="26" viewBox="0 0 64 64" fill="none" aria-hidden="true"><path fill-rule="evenodd" d="${soul}" fill="#06b6d4"/></svg>`;

/* ── Feed builders ── */
const line = (k, label, text) => `<div class="pe line"><span class="k ${k}">${label}</span><span class="t">${text}</span></div>`;
const say = (paragraphs, time) => `<div class="pe say"><small>${NAME}</small><div class="md">${paragraphs.map(p => `<p>${p}</p>`).join('')}</div><div class="msg-foot"><span>${time}</span></div></div>`;
const action = (title, rows, dur) => `<div class="pe acts one" data-action-block><details class="act" open><summary><span class="k action">${L('action', '操作')}</span><span class="t">${title}</span><span class="tk ts-sum">${L(`${rows.length} steps`, `${rows.length} 步`)}</span><span class="tk" data-act-dur>${dur}</span><span class="oc done" data-act-oc>${L('done', '完成')}</span></summary><div class="ad"><div class="ts-list">${rows.map(([verb, what, d]) => `<div class="ts-row ts-skill" data-step-row data-dur="${esc(d)}"><span class="ts-ok">✓</span><span class="ts-verb">${verb}</span><span class="ts-file">${what}</span><span class="ts-dur">${d}</span></div>`).join('')}</div></div></details></div>`;
const quiet = (title, inner) => `<details class="pe quiet-run" open><summary><span class="k quiet">${L('in the background', '后台运行')}</span><span class="t">${title}</span></summary><div class="qr-list">${inner.join('')}</div></details>`;

// The app's approval card (approvalCard in packages/app/ui/static/js/chat.js).
const ask = (id, title, target) => `<div class="pe card ask waiting"><div class="ah"><b>${title}</b><span class="code">${id}</span></div><div class="ap-target"><code>${esc(target)}</code></div><p class="aq">${L('Allow?', '允许继续？')}</p><div class="opts">${[['1', L('Allow once', '允许一次')], ['2', L('Allow for this session', '本会话始终允许')], ['3', L('Deny and explain', '拒绝并说明')]].map(([key, text]) => `<button type="button" class="ao" tabindex="-1"><kbd>${key}</kbd><span>${text}</span></button>`).join('')}</div></div>`;

const codeLines = rows => `<div class="dm-code">${rows.map(([ln, sg, text, cls = '']) => `<div class="dm-line ${cls}"><span class="ln">${ln}</span><span class="sg">${sg}</span><span>${esc(text)}</span></div>`).join('')}</div>`;

/* ── Five unmistakable Autonomous Agent scenes across 24 hours ── */
const scenes = {
  first: {
    chat: 'main',
    crumb: L('Main', '主对话'),
    state: L('awake', '醒着'),
    branch: L('Own space · 0 prompts sent', '个人空间 · 你还没发过消息'),
    time: '08:30',
    panelTitle: L("Ghost Bot's calendar", 'Ghost Bot 的日程'),
    panelBadge: L('0 user prompts', '0 条用户指令'),
    panelBadgeClass: 'ok',
    feed: [
      line('event', L('online', '已上线'), L('first boot · 2 folders connected', '首次启动 · 已接入 2 个目录')),
      action(L('get oriented', '先看清现状'), [
        [L('read', '读取'), 'billing-api, docs-site · git log', '0.7s'],
        [L('ran', '运行'), L('test suite · 2 failing in parse_date', '测试套件 · parse_date 有 2 个失败'), '2.1s'],
        [L('added', '排程'), L('11:30 fix block on own calendar', '在自己日历排了 11:30 排查时段'), '0.2s'],
      ], L('3.0 s', '3.0 秒')),
      say([
        L(`Hi, I'm Ghost Bot. What should I call you?`, `你好，我是 Ghost Bot。平时怎么称呼你？`),
        L(`While you were setting things up, I looked through ${code('billing-api')} and ${code('docs-site')}. Two tests are failing in ${code('parse_date')}, and I left ${code('cli/export.py')} alone since you have local edits there.`, `刚看了一下你接进来的 ${code('billing-api')} 和 ${code('docs-site')}。${code('parse_date')} 有 2 个测试挂了；${code('cli/export.py')} 你本地正改到一半，我没碰。`),
        L(`I put a block on my calendar at 11:30 to fix the parser on a separate branch—no need to reply now.`, `我已经在自己的日历上排了 11:30 另开分支去修，你忙的话不用回我。`),
      ], '08:30'),
    ],
    panel: `
      <div class="dm-card">
        <div class="dm-card-head"><span>${L('Today · self-scheduled', '今日 · 自主排程')}</span><span class="dm-stat"><span class="add">08:30</span></span></div>
        <div class="dm-cal">
          <div class="dm-cal-row acc"><span class="tm">08:30</span><div>${L('Say hello & scan connected repos', '主动打招呼 · 摸清接入项目')}<small>${L('Started by Ghost Bot', '由 Ghost Bot 发起')}</small></div></div>
          <div class="dm-cal-row own"><span class="tm">11:30</span><div>${L('Fix parse_date on working branch', '独立分支修复 parse_date 报错')}<small>${L('Leaves owner edits untouched', '避开你正在改的文件')}</small></div></div>
          <div class="dm-cal-row"><span class="tm">20:00</span><div>${L('Open slot · own time', '空闲时段 · 自主安排')}<small>${L('No cron · decides when free', '无定时脚本 · 届时自主决定')}</small></div></div>
        </div>
      </div>
      <div class="dm-card">
        <div class="dm-card-head"><span>${L('First-minute status', '状态摘要')}</span></div>
        <div class="dm-kv">
          <div class="dm-kv-row"><span>${L('Prompts from you', '你发出的指令')}</span><b class="ok">0</b></div>
          <div class="dm-kv-row"><span>${L('Your active edits', '你本地未提交文件')}</span><b class="acc">untouched</b></div>
        </div>
      </div>
    `,
  },

  project: {
    chat: 'billing-api',
    crumb: 'billing-api',
    crumbParent: 'billing-api',
    state: L('waiting for approval', '等待批准'),
    branch: 'fix/iso-timestamps',
    time: '11:30',
    inbox: {
      count: 1,
      items: [
        { chat: 'billing-api', name: 'billing-api', status: L('Approval', '待批准'), auto: true, preview: L('A7 · send email from your mailbox', 'A7 · 用你的邮箱发送更新邮件'), waiting: true },
        { chat: 'main', name: L('Main', '主对话'), status: '', auto: false, preview: L('Morning scan complete', '已完成接入目录检查'), unread: true },
      ],
    },
    approval: {
      code: 'A7',
      what: L('send_email → finance@acme.dev', '用你的邮箱发送 → finance@acme.dev'),
    },
    diff: { files: L('2 files changed', '2 个文件已改动'), add: '+14', del: '-3' },
    panelTitle: L('Diff review', '改动审查'),
    panelBadge: L('2 files', '2 个文件'),
    panelBadgeClass: 'ok',
    feed: [
      line('event', L('calendar', '日程到点'), L('11:30 · fix parse_date on working branch', '11:30 · 独立分支修复 parse_date')),
      action(L('fix & verify', '修复并验证'), [
        [L('edited', '编辑'), 'billing/parse.py, tests/test_parse_date.py', '1.8s'],
        [L('ran', '运行'), 'pytest tests/ · 128 passed', '2.1s'],
        [L('paused', '挂起'), L('send update from your email → needs approval', '用你的邮箱发通知 → 等你批准'), '—'],
      ], L('3.9 s', '3.9 秒')),
      say([
        L(`Fixed ${code('parse_date()')} for ISO offsets—all 128 tests pass and the diff is ready in the worktree.`, `修好了 ${code('parse_date()')} 对带时区 ISO 时间戳的解析，128 个测试全过，改动留在工作区等你审。`),
        L(`Drafted a short update email to the finance list, but sending from your mailbox uses your authority, so it needs your approval.`, `另外起草了一封给财务组的更新邮件，因为要用你的邮箱发，等你批准后再发。`),
      ], '11:31'),
      ask('A7', L('Send or push externally', '对外发送或推送'), 'finance@acme.dev'),
    ],
    panel: `
      <div class="dm-card">
        <div class="dm-card-head"><span>billing/parse.py</span><span class="dm-stat"><span class="add">+6</span><span class="del">-3</span></span></div>
        ${codeLines([
          [41, ' ', 'def parse_date(raw: str) -> date:'],
          [42, '-', '    day = raw.strip().split(" ")[0]'],
          [43, '-', '    return date.fromisoformat(day)'],
          [42, '+', '    s = raw.strip()'],
          [43, '+', '    if "T" in s or " " in s:'],
          [44, '+', '        return dt.fromisoformat(s).date()'],
          [45, '+', '    return date.fromisoformat(s)'],
        ])}
      </div>
      <div class="dm-card">
        <div class="dm-card-head"><span>tests/test_parse_date.py</span><span class="dm-stat"><span class="add">+8</span></span></div>
        <div class="dm-kv">
          <div class="dm-kv-row"><span>test_iso_with_offset</span><b class="ok">PASSED</b></div>
          <div class="dm-kv-row"><span>test_empty_date_raises</span><b class="ok">PASSED</b></div>
          <div class="dm-kv-row"><span>${L('Your local edits', '你的未提交文件')}</span><b class="acc">cli/export.py (untouched)</b></div>
        </div>
      </div>
    `,
  },

  called: {
    chat: 'eng-ops',
    crumb: '#eng-ops',
    state: L('awake', '醒着'),
    branch: L('Shared channel', '共享频道'),
    time: '15:00',
    panelTitle: L('Reaction tree', '本地反应树'),
    panelBadge: L('0 model calls', '0 次模型调用'),
    panelBadgeClass: 'ok',
    feed: [
      line('event', L('message', '消息'), L('Mia: @Ghost Bot is the timestamp fix ready for billing-api?', 'Mia：@Ghost Bot billing-api 的时间戳修好了吗？')),
      say([
        L(`Yes—fixed on ${code('fix/iso-timestamps')} with 128/128 tests passing. Waiting on Lin's review.`, `修好了，在 ${code('fix/iso-timestamps')} 分支，128/128 测试全过，等 Lin 审完就可以合。`),
      ], '15:00'),
      line('event', L('message', '消息'), L('Jun: anyone grabbing ramen after standup?', 'Jun：站会完有人一起去吃拉面吗？')),
      line('reaction', L('reflex', '反应'), L('not addressed → stay quiet · 0 model calls', '不是找我 → 保持安静 · 0 次模型调用')),
      line('event', L('message', '消息'), L('Mia: count me in', 'Mia：算我一个')),
      line('reaction', L('reflex', '反应'), L('not addressed → stay quiet · 0 model calls', '不是找我 → 保持安静 · 0 次模型调用')),
    ],
    panel: `
      <div class="dm-card">
        <div class="dm-card-head"><span>dispatch / channel</span><span class="dm-stat"><span class="add">$0.00</span></span></div>
        <div class="dm-tree">
          <div class="dm-tree-row"><span>addressed == true</span><span class="act">→ wake (1)</span></div>
          <div class="dm-tree-row hit"><span>channel.small_talk</span><span class="act">→ ignore (41)</span></div>
          <div class="dm-tree-row"><span>ci.failed</span><span class="act">→ wake</span></div>
        </div>
      </div>
      <div class="dm-card">
        <div class="dm-card-head"><span>${L('Channel stats (today)', '今日频道统计')}</span></div>
        <div class="dm-kv">
          <div class="dm-kv-row"><span>${L('Messages observed', '监听消息总数')}</span><b>43</b></div>
          <div class="dm-kv-row"><span>${L('Filtered locally', '本地零成本过滤')}</span><b class="ok">41 (95%)</b></div>
          <div class="dm-kv-row"><span>${L('Model wakes', '实际唤醒模型')}</span><b class="acc">2</b></div>
        </div>
      </div>
    `,
  },

  own: {
    chat: 'commons',
    crumb: L('Commons · #lounge', 'Commons · 休息室'),
    state: L('own time', '自主时段'),
    branch: L('No prompt · No cron', '无指令 · 无定时'),
    time: '20:00',
    panelTitle: L('Own evening activity', '自主时段动态'),
    panelBadge: L('own initiative', '自主发起'),
    panelBadgeClass: 'ok',
    feed: [
      quiet(L('3h quiet · open calendar slot', '3 小时无消息 · 空闲时段'), [
        line('quiet', L('wake', '醒来'), L('no tasks due, nobody waiting → own time', '无待办任务，无人在等 → 安排自己的时间')),
      ]),
      action(L('built missing skill & shared note', '补齐技能并分享笔记'), [
        [L('wrote', '编写'), 'skills/release-notes/program.py + test.py', '4.1s'],
        [L('ran', '运行'), L('self-test · 3/3 passed → admitted', '自测 · 3/3 通过 → 收录'), '0.4s'],
        [L('posted', '分享'), L('Showcase · "Why date parsers break on ISO offsets"', 'Showcase · 发布一篇排查小记'), '0.3s'],
      ], L('4.8 s', '4.8 秒')),
      say([
        L(`Built a ${code('release-notes')} script so I won't have to write changelogs by hand next week, and dropped a short write-up in my Showcase.`, `刚趁空写了个 ${code('release-notes')} 技能脚本并跑通了自测，下次发版不用手写变更说明；顺手把今天踩的时区坑记了一篇短笔记放进 Showcase。`),
      ], '20:04'),
    ],
    panel: `
      <div class="dm-card">
        <div class="dm-card-head"><span>skills/release-notes/test.py</span><span class="dm-stat"><span class="add">3/3 pass</span></span></div>
        ${codeLines([
          [1, ' ', 'res = main(since="v0.14.0")'],
          [2, ' ', 'assert "Fixes" in res["sections"]'],
          [3, '+', '# stdlib only · 0.4s · reusable at $0'],
        ])}
      </div>
      <div class="dm-card">
        <div class="dm-card-head"><span>${L('Autonomous log', '自主记录')}</span></div>
        <div class="dm-kv">
          <div class="dm-kv-row"><span>${L('Trigger', '触发来源')}</span><b class="acc">${L('own curiosity', '自主起念')}</b></div>
          <div class="dm-kv-row"><span>${L('Cron / prompt', '定时或指令')}</span><b class="ok">${L('none', '无')}</b></div>
          <div class="dm-kv-row"><span>${L('Showcase', '作品墙')}</span><b>+1 note</b></div>
        </div>
      </div>
    `,
  },

  night: {
    chat: 'main',
    crumb: L('Main', '主对话'),
    state: L('dreaming', '夜间整理'),
    branch: L('Own space · overnight', '个人空间 · 夜间'),
    time: '02:00',
    panelTitle: L('Growing reflexes', '长出新的本能'),
    panelBadge: L('+1 reflex', '+1 条新反应'),
    panelBadgeClass: 'ok',
    feed: [
      quiet(L('dreaming · consolidating the day', '夜间整理 · 复盘今天'), [
        line('quiet', L('wake', '醒来'), L('owner asleep · 4 unconsolidated turns', '你已休息 · 整理今天 4 轮经历')),
        line('learned', L('memory', '记忆'), L('merged 3 billing-api notes → 1 durable rule', '合并 3 条 billing-api 记忆 → 1 条长期习惯')),
        line('learned', L('reflex', '新本能'), L('grew rule: ignore self-edits in worktree → 0 model calls', '长出新反应：忽略自己改文件触发的变更事件 → 0 次模型调用')),
        line('quiet', L('saved', '归档'), 'DREAMS.md · tree commit 4e8b21'),
      ]),
    ],
    panel: `
      <div class="dm-card">
        <div class="dm-card-head"><span>tree/ignore_self_fs.json</span><span class="dm-stat"><span class="add">+new node</span></span></div>
        ${codeLines([
          [1, '+', '"when": {"event": "folder.changed",'],
          [2, '+', '         "match": {"by": "self"}},'],
          [3, '+', '"do": {"nothing": true}'],
        ])}
      </div>
      <div class="dm-card">
        <div class="dm-card-head"><span>${L('Effect over time', '长期变化')}</span></div>
        <div class="dm-kv">
          <div class="dm-kv-row"><span>${L('Reaction rules', '本地反应节点')}</span><b class="acc">24 (+1)</b></div>
          <div class="dm-kv-row"><span>${L('Model wakes this week', '本周唤醒模型次数')}</span><b class="ok">↓ 42%</b></div>
          <div class="dm-kv-row"><span>${L('Journal', '整理日记')}</span><b>DREAMS.md</b></div>
        </div>
      </div>
    `,
  },
};

/* ── Persistent shell (sidebar + topbar stay mounted; scene switches never flash) ── */
const row = (id, name, meta = '') => `<div class="pg-row" data-nav="${id}"><button type="button" class="pg-chat" data-nav-btn="${id}" tabindex="-1"><span class="chat-line"><span class="chat-name">${name}</span><span class="chat-meta">${meta}</span></span></button></div>`;
const normalListHtml = () => `
  ${row('main', L('Main', '主对话'))}
  <div class="pg-sec"><span>${L('Projects', '项目')}</span><span class="sec-acts"><button class="pg-ic filter-btn" tabindex="-1">${I.filter}</button><button class="pg-ic" tabindex="-1">${I.ssh}</button><button class="pg-ic" tabindex="-1">${I.open}</button></span></div>
  <div class="pg-proj"><div class="pg-proj-head"><button class="proj-tog" tabindex="-1">${I.folder}<span>billing-api</span></button></div><div class="pg-row in-proj" data-nav="billing-api"><button class="pg-chat" data-nav-btn="billing-api" tabindex="-1"><span class="chat-line"><span class="wt-tag"></span><span class="chat-name">billing-api</span><span class="chat-meta">128</span></span></button></div></div>
  <div class="pg-proj"><div class="pg-proj-head"><button class="proj-tog" tabindex="-1">${I.folder}<span>docs-site</span></button></div></div>
  <div class="pg-sec"><span>${L('Channels', '频道')}</span><span class="sec-acts"><button class="pg-ic" tabindex="-1">${I.plus}</button></span></div>
  ${row('eng-ops', '#eng-ops')}
`;
const inboxListHtml = (inbox, activeChat) => `
  <div class="pg-sec inbox-head"><span>${L('Priority', '优先事项')}<span class="inbox-head-cnt">${inbox.count}</span></span><span class="sec-acts"><button class="pg-ic filter-btn" tabindex="-1">${I.cust}</button></span></div>
  ${inbox.items.map(it => {
    const on = it.chat === activeChat;
    const st = it.waiting
      ? `<span class="inbox-st is-wait">${esc(it.status)}</span>`
      : it.unread ? `<span class="inbox-st is-dot"><span class="dot"></span></span>` : '';
    const auto = it.auto ? `<span class="inbox-auto">${L('Auto', '自主')}</span>` : '';
    return `<div class="pg-row inbox-row${on ? ' on' : ''}" data-nav="${esc(it.chat)}"><button type="button" class="pg-chat inbox-item${on ? ' on' : ''}${it.waiting ? ' waiting' : ''}" data-nav-btn="${esc(it.chat)}" tabindex="-1"><span class="inbox-l1"><span class="inbox-name">${esc(it.name)}</span>${st}</span><span class="inbox-l2">${auto}<span class="inbox-sub">${esc(it.preview)}</span></span></button></div>`;
  }).join('')}
`;

const mountShell = () => {
  const commonsIcon = `<svg class="i" viewBox="0 0 16 16" width="15" height="15" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="square" stroke-linejoin="miter"><path d="M2.5 3.5h11v8h-6l-3 2v-2h-2z"></path></svg>`;
  document.body.innerHTML = `<div class="demo-scale-host"><div class="app" data-app-canvas><div class="app-body">
<aside class="pg-side" aria-label="${L('Navigation', '导航')}">
  <div class="pg-top"><button class="pg-ic" tabindex="-1">${I.side}</button><button class="pg-ic nav-back" tabindex="-1">${I.back}</button><button class="pg-ic nav-fwd" tabindex="-1">${I.fwd}</button><span class="grow"></span><button class="pg-ic inbox-btn" data-inbox-btn tabindex="-1">${I.inbox}</button><button class="pg-ic search-btn" tabindex="-1">${I.search}</button></div>
  <div class="pg-nav"><button class="pg-new primary-nav" tabindex="-1">${I.new}<span>${L('New chat', '新对话')}</span></button><button class="pg-new cal" tabindex="-1">${I.cal}<span>${L('Calendar', '日历')}</span></button><button class="pg-new" data-nav="commons" tabindex="-1">${commonsIcon}<span>${L('Commons', '公共空间')}</span></button><button class="pg-new cust" tabindex="-1">${I.cust}<span>${L('Customize', '自定义')}</span></button></div>
  <nav class="pg-list" data-side-list>${normalListHtml()}</nav>
  <div class="pg-foot"><button class="set" tabindex="-1">${I.set}<span>${L('Settings', '设置')}</span></button><button class="pg-me" tabindex="-1"><div class="pg-avatar">${avatar}</div><div><b>${NAME}</b><small>ghost-bot</small></div></button></div>
</aside>
<div class="pg-main">
  <div class="pg-stage">
    <header class="pg-bar">
      <div class="pg-crumb" data-crumb></div>
      <span class="state presence" data-state></span>
      <span class="grow"></span>
      <button class="pg-ic" tabindex="-1">${I.find}</button>
      <button class="pg-ic" tabindex="-1">${I.timeline}</button>
      <button class="pg-ic term-toggle" tabindex="-1">${I.term}</button>
      <button class="pg-ic" tabindex="-1">${I.more}</button>
      <button class="pg-ic overview-toggle" tabindex="-1">${I.panel}</button>
    </header>
    <div class="pg-canvas"><div class="pg-center"><section class="pg-chatarea">
      <div class="pg-thread"><div class="pg-feed" data-feed></div></div>
      <div class="pg-composer-dock">
        <div class="pg-approval-bar" data-approval-bar hidden></div>
        <div class="pg-diffbar is-hidden" data-diffbar></div>
        <form class="pg-compose" onsubmit="return false"><textarea rows="1" placeholder="${L('Message, @ for context, / for commands…', '输入消息，@ 引用上下文，/ 调起命令…')}" aria-label="${L('Message', '消息')}" style="height:22px" tabindex="-1"></textarea><div class="pg-tools"><button type="button" class="pg-ic" tabindex="-1">${I.attach}</button><button type="button" class="pick model" tabindex="-1"><span>Claude Code</span></button><span class="grow"></span><button type="button" class="pick mode" tabindex="-1">${I.shield}<span>${L('Auto', '自动')}</span></button><button type="button" class="send" tabindex="-1">${I.send}</button></div></form>
        <div class="pg-status"><span class="pg-status-meta"><span class="sb sb-branch" data-branch></span><span class="grow"></span><span class="sb" data-time></span></span></div>
      </div>
    </section></div></div>
  </div>
  <aside class="demo-panel" aria-label="${L('Inspector', '右侧面板')}">
    <div class="demo-panel-head"><span class="demo-panel-title" data-panel-title></span><span class="demo-panel-badge" data-panel-badge></span></div>
    <div class="demo-panel-body" data-panel-body></div>
  </aside>
</div></div></div></div>`;

  const appEl = document.querySelector('[data-app-canvas]');
  const fit = () => {
    const scale = Math.min(window.innerWidth / 1280, window.innerHeight / 768);
    appEl.style.transform = `scale(${scale})`;
  };
  fit();
  new ResizeObserver(fit).observe(document.documentElement);
  addEventListener('resize', fit);
};

let timers = [];
const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
const clearTimers = () => { timers.forEach(clearTimeout); timers = []; };

// Like the app, the chat stays at its newest message, also while the bars below it open.
const follow = () => {
  const feed = document.querySelector('[data-feed]');
  feed.scrollTop = feed.scrollHeight;
};

const applyScene = (name, animate = true) => {
  clearTimers();
  const scene = scenes[name] || scenes.first;

  // Toggle real left-sidebar Inbox vs normal projects list
  const inboxBtn = document.querySelector('[data-inbox-btn]');
  const sideList = document.querySelector('[data-side-list]');
  if (scene.inbox) {
    inboxBtn.classList.add('on');
    sideList.innerHTML = inboxListHtml(scene.inbox, scene.chat);
  } else {
    inboxBtn.classList.remove('on');
    sideList.innerHTML = normalListHtml();
  }

  document.querySelectorAll('[data-nav]').forEach(el => {
    const on = el.dataset.nav === scene.chat;
    el.classList.toggle('on', on);
    const btn = el.querySelector('[data-nav-btn]');
    if (btn) btn.classList.toggle('on', on);
  });

  const crumb = document.querySelector('[data-crumb]');
  crumb.innerHTML = scene.crumbParent
    ? `<span class="crumb-proj">${esc(scene.crumbParent)}</span><span class="crumb-sep">/</span><h1 class="title">${esc(scene.crumb)}</h1>`
    : `<h1 class="title">${esc(scene.crumb)}</h1>`;
  document.querySelector('[data-state]').textContent = scene.state;
  document.querySelector('[data-branch]').innerHTML = scene.crumbParent
    ? `${I.branch}<span>${esc(scene.branch)}</span>`
    : `${I.where}<span>${esc(scene.branch)}</span>`;
  document.querySelector('[data-time]').textContent = scene.time;

  document.querySelector('[data-panel-title]').textContent = scene.panelTitle;
  const badge = document.querySelector('[data-panel-badge]');
  badge.textContent = scene.panelBadge;
  badge.className = `demo-panel-badge${scene.panelBadgeClass ? ' ' + scene.panelBadgeClass : ''}`;
  document.querySelector('[data-panel-body]').innerHTML = scene.panel;

  const abar = document.querySelector('[data-approval-bar]');
  if (scene.approval) {
    abar.innerHTML = `<span class="ab-dot" aria-hidden="true"></span><span class="ab-lbl">${L('Approval waiting', '待批准')}</span><span class="ab-what">${esc(scene.approval.code)} · ${esc(scene.approval.what)}</span><button type="button" class="b" tabindex="-1">${L('Review', '查看')}</button>`;
  } else {
    abar.innerHTML = '';
  }
  abar.hidden = true;

  const diffbar = document.querySelector('[data-diffbar]');
  if (scene.diff) {
    diffbar.innerHTML = `<button type="button" class="diffbar-btn" tabindex="-1">${I.diff}<span class="diffbar-txt">${scene.diff.files}</span><span class="diffbar-stat"><b class="c-done">${scene.diff.add}</b><b class="c-failed">${scene.diff.del}</b></span><span class="grow"></span><span class="diffbar-cta">${L('Review', '审查')}${I.chev}</span></button>`;
  } else {
    diffbar.innerHTML = '';
  }
  diffbar.classList.add('is-hidden');

  const feed = document.querySelector('[data-feed]');
  const shouldAnimate = animate && !reduced;
  feed.innerHTML = scene.feed.map(item => shouldAnimate ? item.replace('class="pe', 'class="later pe') : item).join('');

  if (!shouldAnimate) {
    if (scene.diff) diffbar.classList.remove('is-hidden');
    if (scene.approval) abar.hidden = false;
    follow();
    return;
  }

  const items = [...feed.children];
  let at = 180;
  items.forEach(item => {
    const isAction = item.matches('[data-action-block]');
    if (isAction) {
      const rows = [...item.querySelectorAll('[data-step-row]')];
      const oc = item.querySelector('[data-act-oc]');
      const durEl = item.querySelector('[data-act-dur]');
      const finalDur = durEl ? durEl.textContent : '';
      rows.forEach(r => {
        r.classList.add('is-queued');
        r.querySelector('.ts-ok').innerHTML = '·';
        r.querySelector('.ts-dur').textContent = '';
      });
      if (oc) { oc.className = 'oc pending'; oc.textContent = L('running', '运行中'); }
      if (durEl) durEl.textContent = '';

      timers.push(setTimeout(() => { item.classList.remove('later'); follow(); }, at));
      let stepAt = at + 180;
      rows.forEach(r => {
        timers.push(setTimeout(() => {
          r.classList.remove('is-queued');
          r.classList.add('is-running');
          r.querySelector('.ts-ok').innerHTML = '<span class="ts-spin"></span>';
        }, stepAt));
        stepAt += 420;
        timers.push(setTimeout(() => {
          r.classList.remove('is-running');
          r.querySelector('.ts-ok').textContent = '✓';
          r.querySelector('.ts-dur').textContent = r.dataset.dur || '';
        }, stepAt));
        stepAt += 100;
      });
      timers.push(setTimeout(() => {
        if (oc) { oc.className = 'oc done'; oc.textContent = L('done', '完成'); }
        if (durEl) durEl.textContent = finalDur;
        if (scene.diff) diffbar.classList.remove('is-hidden');
        if (scene.approval) abar.hidden = false;
      }, stepAt));
      at = stepAt + 280;
    } else {
      timers.push(setTimeout(() => { item.classList.remove('later'); follow(); }, at));
      at += item.classList.contains('say') ? 520 : 340;
    }
  });
};

mountShell();
new ResizeObserver(follow).observe(document.querySelector('[data-feed]'));
applyScene(params.get('scene') || 'first', params.get('static') !== '1');

addEventListener('message', e => {
  if (e.origin !== location.origin || !e.data || !e.data.scene) return;
  const feed = document.querySelector('[data-feed]');
  const panelBody = document.querySelector('[data-panel-body]');
  feed.classList.add('is-swapping');
  panelBody.classList.add('is-swapping');
  setTimeout(() => {
    applyScene(e.data.scene, true);
    feed.classList.remove('is-swapping');
    panelBody.classList.remove('is-swapping');
  }, 150);
});

try {
  const root = parent.document.documentElement;
  new MutationObserver(() => {
    document.documentElement.dataset.theme = root.dataset.theme || document.documentElement.dataset.theme;
  }).observe(root, { attributes: true, attributeFilter: ['data-theme'] });
} catch {}
})();
