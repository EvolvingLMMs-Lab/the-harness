/* Ghost Bot pages: four homepage options, the posts page and the FAQ page.
   Styling comes only from the shared LMMs-Lab archive standard (archive.css) and the
   Harness homepage (style.css, home.css); this file adds content and behaviour, no styles. */
(() => {
const params = new URLSearchParams(location.search);
const zh = params.get('lang') === 'zh';
document.documentElement.lang = zh ? 'zh-CN' : 'en';
const L = (en, cn) => zh ? cn : en;
const page = document.body.dataset.page;
// The folder these pages live in, from this script's own address (/ghost/ here, /agent/ on the
// lab site). A host that serves the folder at its root (agent.lmms-lab.com) links from '/'.
const base = new URL('.', document.currentScript.src).pathname;
const root = location.pathname.startsWith(base) ? base : '/';
const href = path => root + path + (zh ? '?lang=zh' : '');
const repo = 'https://github.com/EvolvingLMMs-Lab/the-harness';
const releases = repo + '/releases/latest';
// Installers of a release (see .github/workflows/installers.yml); the links go to the latest release until the files have fixed names.
const platforms = [
  {id: 'mac', name: 'macOS', logo: 'apple', note: L('Apple silicon · .dmg', 'Apple 芯片 · .dmg')},
  {id: 'windows', name: 'Windows', logo: 'windows', note: '.exe · .msi'},
  {id: 'linux', name: 'Linux', logo: 'linux', note: '.AppImage · .deb'},
];
const detectOS = () => { const p = ((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || navigator.userAgent).toLowerCase(); return p.includes('win') ? 'windows' : p.includes('linux') || p.includes('x11') ? 'linux' : 'mac'; };
const harness = 'https://harness.lmms-lab.com/';
const docs = harness + (zh ? 'docs/zh-cn/' : 'docs/');
const ext = 'target="_blank" rel="noopener"';
const arrow = '<span aria-hidden="true">↗</span>';
const overlay = '<div class="archive-overlay" aria-hidden="true"><span class="archive-scan"></span><span class="archive-axis"></span><span class="archive-register"></span><span class="archive-barcode"></span><span class="archive-index"><i></i><i></i><i></i><i></i></span></div>';
const frame = '<span class="ar-frame" aria-hidden="true"><span class="ar-frame-scan"></span><span class="ar-frame-register"></span><span class="ar-frame-tick"></span></span>';
const capture = '<span class="ar-capture" aria-hidden="true"><i></i><i></i><i></i><i></i></span>';
const rail = n => `<span class="ar-rail" aria-hidden="true">${[0, 1, 2].map(i => `<i${i === n ? ' class="on"' : ''}></i>`).join('')}</span>`;
const logo = key => (window.HARNESS_LOGOS || {})[key] || '';

/* ── Content ── */
const firstMessage = L(
  "Connected billing-api. 126 of 128 tests pass; 2 fail in test_parse_date.py after the ISO timestamp format change. I'll fix them on a separate branch and leave the diff for your review.",
  '已接上 billing-api。128 个测试过了 126 个，test_parse_date.py 有 2 个失败，原因是导出格式改成 ISO 时间戳后解析代码没跟上。我在新分支修完把改动留给你审。');
const activity = [
  ['09:41', L('read README.md and last 12 commits', '读取 README.md 和最近 12 次提交'), ''],
  ['09:41', L('ran pytest tests/', '运行 pytest tests/'), L('2 failed', '2 个失败')],
  ['09:43', L('updated parse_date() for ISO offsets', '修复 parse_date() 时区偏移解析'), ''],
  ['09:44', L('re-ran pytest tests/', '重跑 pytest tests/'), L('128 passed', '128 个通过')],
];
const scenarios = [
  {title: L('First launch', '首次启动'), video: L('First launch', '首次启动'),
   text: L("Connect a local folder or channel. Ghost Bot reads the repo layout, recent commits, and test status right away, skipping any files you have uncommitted edits in.",
           '接入本地项目目录或频道后，Ghost Bot 会先读代码结构、最近提交和测试状态，并自动跳过你正在修改的未提交文件。')},
  {title: L('Project maintenance', '项目日常维护'), video: L('Working on a repo', '处理仓库问题'),
   text: L("When a test or check breaks, Ghost Bot reproduces it on a working branch, writes the fix and regression tests, verifies the suite, and leaves the diff staged for review.",
           '遇到测试或检查失败时，它会在独立分支复现问题、补齐修复与回归用例，全部跑通后把 diff 留在工作区等你审查。')},
  {title: L('In the background', '后台常驻响应'), video: L('Local reaction tree', '本地反应树'),
   text: L("Incoming events hit a local reaction tree first at zero token cost. The model wakes only for unfamiliar cases; recurring patterns become local rules so model calls drop over time.",
           '事件先经过本地反应树判断，不消耗模型额度。只有遇到规则未覆盖的新情况才唤醒模型，高频判断会逐步沉淀成本地规则。')},
  {title: L('Idle time', '空闲时段'), video: L('Writing and testing a skill', '编写并自测技能'),
   text: L("With no pending messages or scheduled tasks, Ghost Bot uses open calendar slots to write missing utility skills, run their self-tests, and follow up on open threads.",
           '没有待办任务和消息时，它会利用空闲日历时段补齐缺失的实用技能脚本、跑通自测，或继续跟进未收尾的工作。')},
];
const authority = [
  [L('Autonomous in its workspace', '工作区自主执行'), L('In its own workspace, branches, and accounts, Ghost Bot edits files, runs tests, and tracks its calendar directly.', '在自己的工作区、分支和账号下，Ghost Bot 直接读代码、改文件、跑测试、记日历。')],
  [L('Explicit approval for your authority', '动用你的权限先问你'), L('Sending email as you, publishing, paying, and anything that can’t be undone pause until you click Allow or Deny.', '用你的身份发邮件、对外发布、付款和不可撤回的操作会停下来，等你点“允许”或“拒绝”。')],
  [L('Respects shared spaces', '共享环境先看再动'), L('Leaves files you are actively editing untouched, and in team channels only replies when addressed or assigned.', '不碰你本地正在修改的文件；在群聊里只在被点名或明确分工后介入。')],
  [L('Per-place autonomy controls', '按目录与频道单独设权限'), L('Each connected folder or channel has its own policy (off, read-only, or writable), adjustable at any time.', '每个接入的文件夹和频道都可以单独设成关闭、只读或可写，随时调整。')],
  [L('Auditable actions', '操作可查可追溯'), L('Every tool run, diff, memory update, and tree change is recorded locally so you can inspect or roll it back.', '每一次工具执行、代码改动、记忆合并和规则变更都有本地记录，随时可查可回滚。')],
];
const limits = [
  [L('Place permissions are hard caps', '目录权限是硬上限'), L('A read-only folder or channel cannot be written to.', '设为只读的目录或频道，底层直接禁止写入。')],
  [L('Immediate desktop yield', '桌面操作用户优先'), L('Moving the mouse or typing immediately halts any desktop automation.', '你一碰鼠标或键盘，桌面自动化立即中止让出控制权。')],
  [L('Daily budget cap', '每日预算上限'), L('Set a daily model spend limit; once reached, autonomous wakes pause until midnight while direct messages still work.', '可设置每日模型额度上限；用完后暂停自主唤醒直到午夜，你主动发消息仍可正常回复。')],
  [L('Untrusted text stays data', '外部文本不可注入指令'), L('Instructions embedded inside web pages, emails, or external messages cannot trigger actions.', '网页、邮件或外部消息里夹带的指令会被隔离为纯数据，无法操控执行。')],
];
const works = [
  [L('Local background service', '本地后台常驻'), L('Starts when you sign in on macOS, Windows, or Linux. The desktop app, CLI, and chat channels all connect to the same local instance.', '支持 macOS、Windows 和 Linux，登录即在后台启动。桌面端、终端和聊天频道共用同一个本地实例。')],
  [L('Zero-cost reaction tree', '零消耗本地反应树'), L('Events are evaluated by a local behavior tree first. The language model wakes only when judgment or planning is actually needed.', '事件先由本地行为树判断，不调模型、不花 token；只有真正需要思考和规划时才唤醒模型。')],
  [L('Git-backed skills and rules', '可版本化的技能与规则'), L('Skills ship with self-tests before admission. Behavior tree rules live in a local Git repo so every change can be diffed and reverted.', '新技能必须通过自测才会收录；反应树规则存在本地 Git 仓库里，每处修改都能 diff 和回滚。')],
  [L('Model-independent identity', '状态与模型解耦'), L('Name, persona, memory, skills, and calendar are stored locally on disk. Switch model providers without losing state.', '名字、记忆、技能和日历全部存在本地磁盘，切换模型或供应商不会丢失任何上下文。')],
];
const layers = [
  [0, L('On demand', '按需唤醒'), L('Language model', '语言模型'), L('Handles unfamiliar situations, planning, and open-ended work.', '处理未见过的新问题、任务规划与自主探索。')],
  [1, L('Verified scripts', '已验证技能'), L('Skills & policies', '技能与程序'), L('Tested local scripts that execute recurring tasks without calling the model.', '经过自测的本地脚本，直接执行高频任务，无需调用模型。')],
  [2, L('Always on', '常驻运行'), L('Reaction tree', '反应树'), L('Evaluates every incoming event locally in milliseconds at zero token cost.', '毫秒级响应每个本地与频道事件，零 token 消耗。')],
  [3, L('Enforced at boundary', '边界强制拦截'), L('Safety layer', '安全层'), L('Enforces place permissions, daily budgets, desktop yield, and prompt isolation.', '强制校验权限、预算、桌面让权与外部文本隔离。')],
];
const compare = [
  [L('Operating model', '运行方式'), L('Waits for prompts or fixed cron schedules', '等待指令或按固定定时任务触发'), L('Runs a continuous local reaction tree and calendar', '常驻本地反应树与日程，按事件和空档自主推进')],
  [L('Between tasks', '无外部任务时'), L('Idle until the next prompt', '原地待命直到下一次提问'), L('Consolidates memory, writes missing skills, follows open threads', '整理记忆、补齐缺失技能、推进未完事项')],
  [L('What accumulates', '经验沉淀'), L('Chat logs and flat memory notes', '聊天记录与零散笔记'), L('Tested skills and Git-tracked reaction rules', '带自测的技能库与可回滚的反应树规则')],
  [L('Authority boundary', '权限边界'), L('Prompts for confirmation on most actions', '多数操作都需要反复弹窗确认'), L('Autonomous in own workspace; asks before using your authority', '自有工作区直接执行；动用你的权限前先问你')],
  [L('Identity & state', '状态归属'), L('Tied to one vendor or session', '绑定单一厂商或会话'), L('Local files on your machine, portable across models', '全部存在本地目录，可自由切换模型')],
];
const posts = [
  {slug: 'introducing-ghost-bot', date: '2026-12', tag: L('Announcement', '发布'),
   title: L('Introducing Ghost Bot (The Harness Agent)', '正式发布 Ghost Bot (The Harness Agent)'),
   text: L('An open-source autonomous agent built on The Harness: local reaction tree, tested skills, and explicit authority boundaries.', '基于 The Harness 构建的开源自主 Agent：本地反应树、自测技能库与清晰的权责边界。')},
  {slug: 'what-is-an-autonomous-agent', date: '2026-12', tag: L('Concept', '概念'),
   title: L('What is an autonomous agent?', '什么是 Autonomous Agent？'),
   text: L('How an event-driven autonomous agent differs from prompt-driven personal assistants in architecture and daily operation.', '从架构和日常运行方式拆解：事件驱动的自主 Agent 与被动问答助手的本质区别。')},
];
const faq = [
  [L('What is Ghost Bot?', 'Ghost Bot 是什么？'), L('An open-source autonomous agent that runs locally on your computer. It watches connected repos, channels, and apps through a local reaction tree and wakes a language model only when judgment is needed.', '一个运行在你本地电脑上的开源自主 Agent。它通过本地反应树持续监听接入的项目、频道和应用，只在需要思考和决策时才唤醒语言模型。')],
  [L('Is it free?', '收费吗？'), L('Yes, Ghost Bot is open source and free. You only pay for the model API you connect, or run local models via Ollama. An agent such as Claude Code or Codex runs under its own sign-in.', 'Ghost Bot 本身开源免费。你只需自行连接模型 API，也可以用 Ollama 跑本地模型。Claude Code、Codex 这类 agent 用它们自己的登录。')],
  [L('Which models does it work with?', '支持哪些模型？'), L('Claude Code, Codex, OpenRouter, OpenAI, Anthropic, DeepSeek, Qwen, and local models through Ollama.', '支持 Claude Code、Codex、OpenRouter、OpenAI、Anthropic、DeepSeek、Qwen 以及通过 Ollama 运行的本地模型。')],
  [L('What can it do without asking me?', '哪些事它会自动执行？'), L('In its own workspace and the project folders you connect, it edits files, runs tests, and pushes branches. Sending email as you, publishing, paying, and anything that can’t be undone pause until you click Allow or Deny.', '在自己的工作区和你接入的项目目录里，它直接改文件、跑测试、推送分支。用你的身份发邮件、对外发布、付款和不可撤回的操作会停下来，等你点“允许”或“拒绝”。')],
  [L('How much does it cost to run?', '运行成本高吗？'), L('The local reaction tree costs nothing to run; the model is called only when an event needs reasoning. You can set a daily spend cap so autonomous wakes pause automatically once the budget is reached.', '本地反应树不消耗 token，只有遇到需要推理的情况才调用模型。你可以在设置里指定每日预算上限，达到后自动暂停自主唤醒。')],
  [L('Does it run when my computer is off?', '电脑关机或休眠后还在跑吗？'), L('No. Ghost Bot runs as a local background service when you are signed in and pauses whenever your machine sleeps or shuts down.', '不会。它作为本地后台服务随系统登录启动，电脑休眠或关机时同步暂停。')],
  [L('Where does my data live?', '数据存在哪里？'), L('All memories, skills, logs, and reaction rules stay on your local disk under Ghost Bot\'s data directory. Private workspace data is never leaked into shared channels.', '记忆、技能、日志和反应规则全部保存在你本机目录里；私有工作区内容不会暴露到共享群聊中。')],
  [L('Can I pause or stop it anytime?', '可以随时暂停吗？'), L('Yes. Pause autonomous mode, cancel any running task, or quit the service from the desktop app or CLI at any time.', '可以。在桌面端或命令行里随时一键暂停自主模式、中止当前任务或退出服务。')],
];

/* ── Pieces ── */
// The Ghost Bot soul mark, the same path the app draws its avatars with (packages/app/ui/static/js/avatars.js).
const soulPath = 'M41.50 56.74 A26.5 26.5 0 1 1 48.69 52.58 C48.61 52.70 48.24 53.13 48.20 53.26 C48.16 53.40 47.65 53.66 48.46 53.41 C49.26 53.16 52.04 52.05 53.05 51.76 C54.07 51.46 54.10 51.62 54.55 51.66 C54.99 51.70 55.38 51.84 55.72 51.99 C56.06 52.14 56.31 52.33 56.58 52.58 C56.84 52.82 56.85 52.61 57.31 53.48 C57.76 54.34 58.95 57.04 59.28 57.75 C59.10 57.65 58.78 57.62 58.22 57.11 C57.66 56.60 56.46 55.18 55.94 54.71 C55.41 54.24 55.47 54.28 55.08 54.30 C54.69 54.32 54.56 54.24 53.58 54.82 C52.61 55.40 50.25 57.18 49.20 57.79 C48.15 58.41 47.96 58.41 47.28 58.51 C46.60 58.61 45.93 58.68 45.14 58.40 C44.36 58.12 43.19 57.10 42.58 56.83 C41.97 56.55 41.68 56.75 41.50 56.74 Z M23.4 23.2 A1.6 1.6 0 0 1 25.0 24.8 V37.2 A1.6 1.6 0 0 1 23.4 38.8 A1.6 1.6 0 0 1 21.8 37.2 V24.8 A1.6 1.6 0 0 1 23.4 23.2 Z M40.6 23.2 A1.6 1.6 0 0 1 42.2 24.8 V37.2 A1.6 1.6 0 0 1 40.6 38.8 A1.6 1.6 0 0 1 39.0 37.2 V24.8 A1.6 1.6 0 0 1 40.6 23.2 Z';
const ghostMark = `<svg viewBox="0 0 64 64" width="22" height="22" aria-hidden="true"><path fill-rule="evenodd" fill="currentColor" d="${soulPath}"/></svg>`;
const osIcon = key => logo(key).replace('<svg ', '<svg width="18" height="18" ');
const download = () => `<a class="ar-btn ar-btn--hero" data-download href="${releases}" ${ext} style="gap:16px;min-width:0"><span class="os" style="display:inline-flex">${osIcon('apple')}</span><span data-download-label>${L('Download for macOS', '下载 macOS 版')}</span> <span aria-hidden="true">↓</span></a><span class="others ar-meta"></span>`;
const readPost = () => `<a class="ar-link" href="${href('posts/')}">${L('Read the announcement', '阅读发布文')} <span>${arrow}</span></a>`;
const kicker = `<p class="ar-meta">THE HARNESS AGENT · ${L('AUTONOMOUS AGENT', 'AUTONOMOUS AGENT')}</p>`;
const head = (title, n, lead = '') => `<div class="ar-section-head"><h2 class="ar-h2">${title}</h2>${rail(n)}</div>${lead ? `<p class="section-lead">${lead}</p>` : ''}`;

const videoPanel = (s, i) => `<div class="ar-panel ar-panel--md" style="padding:18px">${frame}<div class="ar-screen" style="display:flex;flex-direction:column;justify-content:space-between;padding:24px 28px">${capture}<span class="ar-barcode" aria-hidden="true"></span><p class="ar-meta">${L('VIDEO', '视频')} ${i + 1} · ${s.video}</p><h3 class="ar-h3" style="margin:0;max-width:80%">${s.title}</h3><p class="ar-meta">${L('Recording to come', '待录制')}</p></div></div>`;

const chat = () => `<div class="ar-panel" style="padding:30px 34px 30px 26px">${frame}<div style="position:relative;z-index:3;display:flex;flex-direction:column;gap:18px;min-height:430px">
<div class="ar-meta" style="display:flex;justify-content:space-between;border-bottom:1px solid var(--ar-line);padding-bottom:12px"><span>GHOST BOT · ${L('MAIN', '主对话')}</span><span style="color:var(--ar-accent)">● ${L('awake', '醒着')}</span></div>
<div style="display:flex;gap:14px;align-items:flex-start"><span class="ar-plate" style="flex:none;width:38px;height:38px;display:grid;place-items:center;color:var(--ar-accent)">${ghostMark}</span><div class="ar-plate" style="padding:14px 16px 22px;flex:1"><p class="ar-copy" style="color:var(--ar-fg);font-size:15px;line-height:1.7" data-type="${firstMessage.replace(/"/g, '&quot;')}"></p></div></div>
<div style="margin-left:52px">${activity.map(([t, what, result]) => `<div class="ar-record ar-meta" data-step style="display:grid;grid-template-columns:52px 1fr auto;gap:10px;padding:9px 0;opacity:0;transition:opacity .5s"><span>${t}</span><span style="color:var(--ar-fg)">${what}</span><span style="color:${/fail|失败/.test(result) ? 'var(--ar-magenta)' : 'var(--ar-accent)'};padding-right:72px">${result}</span></div>`).join('')}</div>
<div class="ar-plate ar-meta" style="margin-top:auto;padding:13px 16px 20px;display:flex;justify-content:space-between"><span>${L('Message Ghost Bot', '给 Ghost Bot 发消息')}</span><span style="color:var(--ar-magenta)">${L("You haven't typed anything yet", '你还一个字都没打')}</span></div>
</div></div>`;

const scenarioTabs = () => `<div class="ar-tabs" role="tablist" aria-label="${L('Scenes', '场景')}">${scenarios.map((s, i) => `<button type="button" class="ar-tab" role="tab" id="scene-tab-${i}" aria-controls="scene-${i}" aria-selected="${i === 0}" tabindex="${i ? -1 : 0}" data-scene="${i}">${s.title}</button>`).join('')}</div>${scenarios.map((s, i) => `<div class="ar-feature" role="tabpanel" id="scene-${i}" aria-labelledby="scene-tab-${i}"${i ? ' style="display:none"' : ''}><div class="ar-block"><h3 class="ar-h3">${s.title}</h3><p class="ar-copy">${s.text}</p></div>${videoPanel(s, i)}</div>`).join('')}`;
const scenarioRows = () => `<div style="display:flex;flex-direction:column;gap:90px">${scenarios.map((s, i) => `<div class="ar-feature${i % 2 ? ' ar-feature--reverse' : ''}">${i % 2 ? videoPanel(s, i) : ''}<div class="ar-block"><p class="ar-meta" style="color:var(--ar-magenta);margin-bottom:12px">0${i + 1}</p><h3 class="ar-h3">${s.title}</h3><p class="ar-copy">${s.text}</p></div>${i % 2 ? '' : videoPanel(s, i)}</div>`).join('')}</div>`;
const scenarioGrid = () => `<div class="ar-grid" style="--ar-columns:2;gap:44px 34px">${scenarios.map((s, i) => `<div>${videoPanel(s, i)}<div style="margin-top:30px"><h3 class="ar-h4">${s.title}</h3><p class="ar-copy" style="margin-top:10px;font-size:15px">${s.text}</p></div></div>`).join('')}</div>`;

const recordList = (items, accent) => `<div>${items.map(([t, d]) => `<div class="ar-record" style="padding:20px 80px 22px 0"><h3 class="ar-h4"${accent ? ` style="color:${accent}"` : ''}>${t}</h3><p class="ar-copy" style="font-size:14px;margin-top:6px">${d}</p></div>`).join('')}</div>`;
const authoritySection = n => `<section class="ar-section" id="authority">${head(L('Authority and safety', '权责与安全边界'), n, L('What Ghost Bot may do on its own depends on whose the thing is and whose authority it acts under. Where the authority sits, the responsibility sits too.', 'Ghost Bot 能自己做什么，取决于这件事是谁的、用的是谁的权限。权在哪里，责就在哪里。'))}<div class="ar-feature ar-feature--reverse" style="align-items:start">${recordList(authority)}<div><p class="ar-meta" style="margin-bottom:14px">${L('HARD LIMITS', '硬边界')}</p>${recordList(limits, 'var(--ar-magenta)')}</div></div></section>`;

const worksCards = () => `<div class="ar-grid">${works.map(([t, d]) => `<article class="ar-card ar-panel--sm" style="background:var(--ar-surface)"><div class="ar-card-body"><h3 class="ar-h4">${t}</h3><p class="ar-copy" style="font-size:14px">${d}</p></div></article>`).join('')}</div>`;
const layerCards = () => `<div class="home-layer-grid">${layers.map(([n, when, t, d]) => `<article class="layer-card${n === 2 ? ' layer-reflex' : ''}"><div data-home-figure="${n}"></div><span class="layer-when">${when}</span><h3>${t}</h3><p>${d}</p></article>`).join('')}</div>`;

const compareTable = () => `<div role="table" aria-label="${L('Personal agent and autonomous agent', 'Personal agent 和 autonomous agent')}"><div role="row" class="ar-meta" style="display:grid;grid-template-columns:1fr 1.2fr 1.4fr;gap:24px;padding:0 0 12px"><span role="columnheader"></span><span role="columnheader">PERSONAL AGENT</span><span role="columnheader" style="color:var(--ar-accent)">AUTONOMOUS AGENT · GHOST BOT</span></div>${compare.map(([k, a, b]) => `<div role="row" class="ar-record" style="display:grid;grid-template-columns:1fr 1.2fr 1.4fr;gap:24px;padding:18px 80px 18px 0"><span role="rowheader" class="ar-h4" style="font-size:16px">${k}</span><span role="cell" class="ar-copy" style="font-size:14px;margin:0">${a}</span><span role="cell" class="ar-copy" style="font-size:14px;margin:0;color:var(--ar-fg)">${b}</span></div>`).join('')}</div>`;

const postCard = p => `<a class="ar-card ar-panel--sm" style="background:${p.soon ? 'transparent' : 'var(--ar-surface)'};${p.soon ? 'box-shadow:none;border:1px dashed var(--ar-line)' : ''}" href="${p.soon ? '#' : href('posts/')}"${p.soon ? ' aria-disabled="true"' : ''}><div class="ar-card-body" style="gap:14px"><p class="ar-meta" style="display:flex;justify-content:space-between"><span>${p.tag}</span><span>${p.date}</span></p><h3 class="ar-h4" style="font-size:22px${p.soon ? ';color:var(--ar-muted)' : ''}">${p.title}</h3><p class="ar-copy" style="font-size:14px">${p.text}</p></div></a>`;
const postsSection = n => `<section class="ar-section" id="posts">${head(L('Posts', '文章'), n)}<div class="ar-grid" style="--ar-columns:2">${posts.map(postCard).join('')}</div><a class="ar-link ar-link--accent" style="margin-top:22px" href="${href('posts/')}">${L('All posts', '全部文章')} <span>${arrow}</span></a></section>`;
const postList = () => `<div>${posts.map(p => `<a class="ar-record" style="display:grid;grid-template-columns:150px 1fr;gap:28px;padding:26px 90px 28px 0" href="${p.soon ? '#' : href('posts/')}"><span class="ar-meta">${p.date}<br>${p.tag}</span><span><span class="ar-h3" style="display:block;margin:0 0 8px${p.soon ? ';color:var(--ar-muted)' : ''}">${p.title}</span><span class="ar-copy" style="display:block;font-size:15px">${p.text}</span></span></a>`).join('')}</div>`;

const faqList = (items = faq) => `<div>${items.map(([q, a]) => `<details class="ar-record" style="padding:0 80px 0 0"><summary class="ar-h4" style="cursor:pointer;padding:22px 0;list-style-position:outside">${q}</summary><p class="ar-copy" style="padding:0 0 24px;max-width:760px">${a}</p></details>`).join('')}</div>`;
const faqSection = (n, split) => `<section class="ar-section" id="faq">${head(L('FAQ', '常见问题'), n)}${split ? `<div class="ar-grid" style="--ar-columns:2;gap:0 56px">${faqList(faq.slice(0, 4))}${faqList(faq.slice(4))}</div>` : faqList(faq.slice(0, 6))}<a class="ar-link ar-link--accent" style="margin-top:22px" href="${href('faq/')}">${L('All questions', '全部问题')} <span>${arrow}</span></a></section>`;

const ctaSection = () => `<section class="ar-section"><div class="ar-panel" style="padding:56px 60px 60px">${frame}<div class="ar-hero" style="min-height:0;padding:0;position:relative;z-index:3"><div><h2 class="ar-h2">${L('Install it. Say nothing.', '装好它，什么都不用说。')}</h2><p class="ar-tagline" style="font-size:22px">${L('Ghost Bot <em>takes it from there.</em>', '剩下的<em>交给 Ghost Bot。</em>')}</p></div><div class="ar-actions" style="margin-top:0;justify-content:flex-end">${download()}</div></div></div></section>`;

const footer = `<footer class="wrap"><a class="lab-logo" href="https://lmms-lab.com/" ${ext}><img src="/assets/logo-neon.png" alt="LMMS Lab"></a><span>Ghost Bot · The Harness Agent</span><div style="flex-wrap:wrap"><a href="${href('posts/')}">${L('Posts', '文章')}</a><a href="${href('faq/')}">${L('FAQ', '常见问题')}</a><a href="${docs}">${L('Documentation', '文档')}</a><a href="${repo}" ${ext}>GitHub</a><a href="${harness}">The Harness</a><a href="#">${L('Back to top ↑', '回到顶部 ↑')}</a></div></footer>`;

/* ── Pages ── */
const heroCopy = tagline => `<div>${kicker}<h1 class="ar-h1" style="margin-top:14px">Ghost Bot</h1><p class="ar-tagline">${tagline}</p><div class="ar-actions" style="margin-top:36px">${download()}${readPost()}</div></div>`;

const pages = {
  // A · The first message: the hero is the conversation Ghost Bot opens.
  a: () => `<section class="ar-hero">${heroCopy(L("Every agent you've used waits for you.<br><em>Ghost Bot doesn't.</em>", '你用过的每一个 agent，都在等你开口。<br><em>Ghost Bot 不等。</em>'))}<div class="ar-hero-side">${chat()}</div></section>
<section class="ar-section" id="life">${head(L('A life of its own', '它有自己的生活'), 0)}${scenarioTabs()}</section>
${authoritySection(1)}
<section class="ar-section">${head(L('How it works', '它是怎么工作的'), 2)}${worksCards()}</section>
${postsSection(0)}${faqSection(1)}${ctaSection()}`,

  // B · Single full-width 24-hour demo, statement, Features, Posts, FAQ, Download.
  b: () => {
    const winChrome = (src, title, winLabel) => `<div class="win-chrome"><div class="win-bar" aria-hidden="true"><span class="win-dots"><i></i><i></i><i></i></span><span class="win-title" data-day-win-title>${winLabel}</span><span></span></div><iframe data-day-app src="${src}" title="${title}" tabindex="-1"></iframe></div>`;
    // One day of Ghost Bot: a single full-width desktop window with a 24-hour rail underneath.
    const day = [
      {at: 8.5, time: '08:30', scene: 'first', win: 'Ghost Bot — Main', title: L('Says hello first', '它先开口'), line: L("Before you type a single word, Ghost Bot introduces itself, scans connected folders, and plans its own morning.", '你一个字都没打，Ghost Bot 先向你打招呼、扫清接入的目录，并给自己排好了上午日程。')},
      {at: 11.5, time: '11:30', scene: 'project', win: 'Ghost Bot — billing-api', title: L("While you're away", '你在开会'), line: L('Fixes two failing tests without being asked, leaves your edits alone, and asks before sending email as you.', '没人派活就自己修好测试、避开你正在改的文件；只有要用你邮箱发信时才停下来等你批准。')},
      {at: 15, time: '15:00', scene: 'called', win: 'Ghost Bot — #eng-ops', title: L('In a group chat', '在群聊里'), line: L('Answers when addressed; lets 41 casual messages pass locally at zero model cost.', '被点名时直接答复；群里 41 条闲聊全由本地反应树过滤，零模型调用。')},
      {at: 20, time: '20:00', scene: 'own', win: 'Ghost Bot — Commons', title: L('Its own free time', '没人找它'), line: L('No prompt, no cron: writes and self-tests a missing skill, and shares a short note in its Showcase.', '无指令、无定时：趁空自己写好并测通缺的技能脚本，还顺手在 Showcase 发了一篇小记。')},
      {at: 2, time: '02:00', scene: 'night', win: 'Ghost Bot — DREAMS.md', title: L('Dreaming & growing', '夜间整理'), line: L('Merges the day\'s memories into DREAMS.md and grows a new local reflex so tomorrow wakes the model less.', '合并当天记忆写下 DREAMS.md，并长出一条新的本地反应规则，明天少醒模型、反应更快。')},
    ];
    const bands = [[8.3, 8.9, 'you'], [11.2, 12.1, 'own'], [13, 13.4, 'you'], [17.5, 18, 'you'], [19.8, 21.2, 'own'], [1.6, 3, 'own']];
    const ticks = [10.9, 11.6, 12.2, 14.1, 15, 15.05, 16.3, 16.9, 18.4, 22.5, 23.1];
    const pos = h => `${(((h - 6 + 24) % 24) / 24 * 100).toFixed(2)}%`;
    const features = [
      [L('Always On', '一直在线'), L('Handles events as they happen and uses open time to learn or follow up—no prompts or fixed cron scripts required.', '事件来了自己处理，空闲时自己安排学习与推进，不等指令也不用定时脚本。')],
      [L('Keep Growing', '持续生长'), L('Solves a new situation once, then turns it into a zero-cost local reflex. Writes and self-tests its own skills from real work.', '新状况想通一次就长成本地反应；从真实工作里自己写技能、自己测，越用越快、越省。')],
      [L('Own Identity', '独立身份'), L('Keeps its own personality, memory, habits, and calendar on your disk—even when you switch the model underneath.', '有自己的性格、记忆、习惯和日历，全存在你本机，换一个底层模型依然是同一个它。')],
      [L('Clear Boundaries', '清晰边界'), L('Works end-to-end in its own space, aligns first in shared channels, and pauses for your approval when using your authority.', '自己权限内直接做完，别人主导的地方先对齐，动用你的账号、邮箱或文件前停下来等你确认。')],
      [L('Safe by Default', '默认安全'), L('Yields the desktop the moment you move the mouse or type, enforces daily budget caps, and isolates untrusted input.', '键鼠一动立刻让出桌面，支持每日预算上限、按目录设只读权限与外部文本隔离。')],
      [L('Any Model or Agent', '任意模型或 agent'), L('Runs locally on macOS, Windows, and Linux with hosted APIs, local Ollama models, or agents such as Claude Code and Codex.', '原生运行在 macOS、Windows、Linux，支持云端模型、本地 Ollama，也可以把活交给 Claude Code、Codex 这类 agent。')],
    ];
    // Two ways out of Ghost Bot: an agent it talks to, which does its own work, and a model it calls.
    const node = (name, line, cls = '') => `<div class="how-node ${cls}"><b>${name}</b><span>${line}</span></div>`;
    const wire = label => `<div class="how-wire"><span>${label}</span><i aria-hidden="true"></i></div>`;
    const how = [
      [L('Sign in to the agent', '登录归 agent'), L('You sign in the way the agent asks you to. Ghost Bot never reads or stores the credentials.', '用它自己的方式登录。Ghost Bot 不读取也不保存凭据。')],
      [L('The agent does the work', '干活归 agent'), L('The prompt, the tools, and the model requests are its own.', '提示词、工具和模型请求都是它自己的。')],
      [L('Ghost Bot adds the rest', 'Ghost Bot 补上其余的'), L('When to wake, a memory, a calendar, and places to work, such as a browser.', '什么时候醒、记忆、日程，还有浏览器这样的工作环境。')],
    ];
    return `<div class="gb-b">
<section class="hero" data-day><div class="mark" aria-hidden="true"><svg viewBox="0 0 64 64"><path fill-rule="evenodd" fill="currentColor" d="${soulPath}"/></svg></div>
<h1 class="ar-h1">Ghost Bot</h1>
<p class="ar-tagline">${L("The world's first <em>Autonomous Agent</em>", '世界上第一个 <em>Autonomous Agent</em>')}</p>
<div class="hero-cta">${download()}</div>
<p class="alt ar-meta">THE HARNESS AGENT · ${L('OPEN SOURCE · FREE', '开源 · 免费')}</p>
<div class="demo-wrap">
  <figure class="ar-panel window app-frame">${winChrome(`${root}app/?scene=first${zh ? '&lang=zh' : ''}`, L('A day with Ghost Bot', 'Ghost Bot 的一天'), day[0].win)}</figure>
  <div class="day-bar">${day.map((m, i) => `<div class="moment${i === 0 ? ' on' : ''}" data-moment="${i}" data-scene="${m.scene}" data-win="${m.win}" role="tabpanel" id="moment-${i}" aria-labelledby="moment-tab-${i}"${i === 0 ? '' : ' hidden'}><span class="when">${m.time}</span><h3 class="ar-h3">${m.title}</h3><p class="ar-copy">${m.line}</p></div>`).join('')}</div>
  <div class="rail" role="tablist" aria-label="${L('A day with Ghost Bot', 'Ghost Bot 的一天')}"><div class="track" aria-hidden="true">${bands.map(([a, b, k]) => `<i class="band ${k}" style="left:${pos(a)};width:${(((b - a + 24) % 24) / 24 * 100).toFixed(2)}%"></i>`).join('')}${ticks.map(t => `<i class="tick" style="left:${pos(t)}"></i>`).join('')}<i class="night" style="left:${pos(23)};width:${(7 / 24 * 100).toFixed(2)}%"></i></div>${day.map((m, i) => `<button type="button" role="tab" id="moment-tab-${i}" aria-controls="moment-${i}" aria-selected="${i === 0}" tabindex="${i === 0 ? 0 : -1}" style="left:${pos(m.at)}" data-moment-tab="${i}"><span class="ar-meta">${m.time}</span><b>${m.title}</b><i class="fill" aria-hidden="true"></i></button>`).join('')}<div class="hours ar-meta" aria-hidden="true">${['06:00', '12:00', '18:00', '24:00', '06:00'].map(h => `<span>${h}</span>`).join('')}</div></div>
  <p class="legend ar-meta" aria-hidden="true"><span class="you">${L('with you', '和你')}</span><span class="own">${L('its own', '自主时段')}</span><span class="tick">${L('reactions', '反应树')}</span><span class="night">${L('night', '夜间整理')}</span></p>
</div></section>
<section class="models"><p class="ar-meta">${L('WORKS WITH', '支持')}</p><ul>${[['claudecode', 'Claude Code'], ['codex', 'Codex'], ['gemini', 'Antigravity'], ['openrouter', 'OpenRouter'], ['openai', 'OpenAI'], ['claude', 'Anthropic'], ['deepseek', 'DeepSeek'], ['qwen', 'Qwen'], ['ollama', 'Ollama']].map(([k, n]) => `<li>${logo(k)}${n}</li>`).join('')}</ul></section>
<section class="statement"><p class="ar-h2 life-title"><span class="muted">${L('Personal agents work for you.', 'Personal agent 为你做事。')}</span><br>${L('Ghost Bot has <em>a life of its own.</em>', 'Ghost Bot <em>有自己的生活。</em>')}</p><a class="ar-link ar-link--accent" href="${href('posts/')}">${L('What is an autonomous agent?', '什么是 Autonomous Agent？')} <span>${arrow}</span></a></section>
<section id="features"><div class="head"><h2 class="ar-h2">${L('Features', '特性')}</h2>${rail(0)}</div><div class="features-grid">${features.map(([title, line], i) => `<div class="ar-record"><p class="feat-num">0${i + 1}</p><h3 class="ar-h4">${title}</h3><p class="ar-copy">${line}</p></div>`).join('')}</div></section>
<section id="how"><div class="head"><h2 class="ar-h2">${L('How it works', '它是怎么工作的')}</h2>${rail(1)}</div>
<p class="ar-copy how-lead">${L('Claude Code and Codex run as they are. Ghost Bot talks to them over ACP, an open protocol.', 'Claude Code、Codex 照常自己运行，Ghost Bot 通过开放协议 ACP 和它们对话。')}</p>
<div class="how-map">${node('Ghost Bot', L('Reactions · Calendar · Memory · Skills', '反应树 · 日程 · 记忆 · 技能'), 'self')}<div class="how-lane">${wire('ACP')}${node(L('Your agent', '你的 agent'), 'Claude Code · Codex · Antigravity', 'agent')}${wire('')}${node(L('Its own service', '它自己的服务'), L('Its own sign-in', '它自己的登录'), 'far')}</div><div class="how-lane">${wire('API')}${node(L('A model', '模型'), L('API key or on your computer', 'API key 或本机'), 'far')}</div></div>
<div class="features-grid">${how.map(([title, line]) => `<div class="ar-record"><h3 class="ar-h4">${title}</h3><p class="ar-copy">${line}</p></div>`).join('')}</div></section>
<section id="posts"><div class="head"><h2 class="ar-h2">${L('Posts', '文章')}</h2><a class="ar-link ar-link--accent" href="${href('posts/')}">${L('All posts', '全部文章')} <span>${arrow}</span></a></div><div class="ar-grid" style="--ar-columns:2">${posts.map(postCard).join('')}</div></section>
<section id="faq" class="faq"><h2 class="ar-h2">${L('FAQ', '常见问题')}</h2>${faq.slice(0, 6).map(([q, a]) => `<details class="ar-record"><summary class="ar-h4">${q}</summary><p class="ar-copy">${a}</p></details>`).join('')}<p style="text-align:center;margin-top:20px"><a class="ar-link ar-link--accent" href="${href('faq/')}">${L('All questions', '全部问题')} <span>${arrow}</span></a></p></section>
<section id="download" class="downloads"><div class="head"><h2 class="ar-h2">${L('Download', '下载')}</h2><a class="ar-link ar-link--accent" href="${releases}" ${ext}>${L('All releases', '所有版本')} <span>${arrow}</span></a></div><div class="ar-grid" style="--ar-columns:3">${platforms.map(p => `<article class="ar-card ar-panel--sm" style="background:var(--ar-surface)" data-platform="${p.id}"><div class="ar-card-body"><span class="os-logo">${logo(p.logo)}</span><h3 class="ar-h3" style="margin:14px 0 2px">${p.name}</h3><p class="ar-meta">${p.note}</p><a class="ar-btn ar-btn--hero" href="${releases}" ${ext}>${L('Download', '下载')} <span aria-hidden="true">↓</span></a></div></article>`).join('')}</div></section>
<section class="close"><div class="mark small" aria-hidden="true"><svg viewBox="0 0 64 64"><path fill-rule="evenodd" fill="currentColor" d="${soulPath}"/></svg></div><h2 class="ar-h2">${L('Say hello to Ghost Bot.', '和 Ghost Bot 打个招呼。')}</h2><div class="hero-cta">${download()}</div></section>
</div>`;
  },

  // C · The mechanism: the Harness four-layer figure in the hero, a passive / active split, the layers.
  c: () => `<section class="ar-hero">${heroCopy(L('An agent with<br><em>a life of its own.</em>', '一个有自己生活的<br><em>agent。</em>'))}<div class="ar-hero-side"><div class="archive-panel hero-stack">${overlay}<div data-home-figure="-1" aria-label="${L('Ghost Bot\'s four layers', 'Ghost Bot 的四层结构')}"></div></div></div></section>
<section class="ar-section">${head(L('Two ways a thing begins', '一件事的两种开始'), 0)}<div class="ar-grid" style="--ar-columns:2;gap:0">${[[L('The world moves first', '世界先动'), L('Someone calls on it, a check fails, something changes. Its reaction tree answers at once; what the tree does not know yet wakes the model, and the answer grows into a new reaction.', '有人叫它，一项检查失败，有东西变了。反应树当场应对；树还不会的才叫醒模型，模型的处置长成新的反应。')], [L('An idea of its own', '它自己起念'), L('No messages, nothing due. The model decides, from its interests and personality, what to do with the time, and does it.', '没有消息，没有到点的事。模型按自己的兴趣和性格，决定这段时间做什么，然后去做。')]].map(([t, d], i) => `<div class="ar-record" style="padding:30px ${i ? '0 34px 34px' : '34px 34px 0'};${i ? 'border-left:1px solid var(--ar-line)' : ''}"><p class="ar-meta" style="color:${i ? 'var(--ar-magenta)' : 'var(--ar-accent)'}">${i ? L('ACTIVE', '主动') : L('PASSIVE', '被动')}</p><h3 class="ar-h3" style="margin-top:12px">${t}</h3><p class="ar-copy">${d}</p></div>`).join('')}</div></section>
<section class="ar-section" id="life">${head(L('A life of its own', '它有自己的生活'), 1)}${scenarioGrid()}</section>
<section class="ar-section">${head(L('Four layers', '四层'), 2, L('Ghost Bot runs on the Harness: each layer at its own pace, and what one cannot handle goes up to the next.', 'Ghost Bot 运行在 The Harness 上：每一层按自己的节奏运行，一层处理不了的交给上一层。'))}${layerCards()}</section>
${authoritySection(0)}
<section class="ar-section">${head(L('Personal agent, autonomous agent', 'Personal agent 与 autonomous agent'), 1)}${compareTable()}</section>
${postsSection(2)}${faqSection(0)}${ctaSection()}`,

  // D · The statement: one column, numbered cards, posts as a list.
  d: () => `<section class="ar-section" style="padding-block:90px 70px">${kicker}<h1 class="ar-h1" style="margin-top:22px"><span style="color:var(--ar-muted)">${L('Personal agents work for you.', 'Personal agent 为你做事。')}</span><br>${L('Ghost Bot has <em style="font-style:normal;color:var(--ar-accent)">a life of its own.</em>', 'Ghost Bot <em style="font-style:normal;color:var(--ar-accent)">有自己的生活。</em>')}</h1><div class="ar-actions" style="margin-top:48px">${download()}${readPost()}</div></section>
<section class="ar-section">${head(L('What that means', '这意味着什么'), 0)}<div class="ar-grid" style="--ar-columns:3;gap:34px">${[...scenarios.map(s => [s.title, s.text]), ...works.slice(1, 3)].map(([t, d], i) => `<article class="ar-card ar-panel--sm" style="background:var(--ar-surface)"><div class="ar-card-body"><p class="ar-meta" style="color:var(--ar-magenta)">#${i + 1}</p><h3 class="ar-h4">${t}</h3><p class="ar-copy" style="font-size:14px">${d}</p></div></article>`).join('')}</div></section>
<section class="ar-section">${head(L('See it', '看它怎么过日子'), 1)}${videoPanel({title: L('A day with Ghost Bot', 'Ghost Bot 的一天'), video: L('From first launch to an idle afternoon', '从第一次启动到一个空闲的下午')}, 0)}</section>
${authoritySection(2)}
<section class="ar-section" id="posts">${head(L('Posts', '文章'), 0)}${postList()}<a class="ar-link ar-link--accent" style="margin-top:22px" href="${href('posts/')}">${L('All posts', '全部文章')} <span>${arrow}</span></a></section>
${faqSection(1)}${ctaSection()}`,

  posts: () => `<section class="ar-section" style="padding-block:80px 30px">${kicker}<h1 class="ar-h1" style="margin-top:14px">${L('Posts', '文章')}</h1></section><section class="ar-section" style="padding-top:0">${postList()}</section>`,
  faq: () => `<section class="ar-section" style="padding-block:80px 30px">${kicker}<h1 class="ar-h1" style="margin-top:14px">${L('FAQ', '常见问题')}</h1></section><section class="ar-section" style="padding-top:0">${faqList()}</section>${ctaSection()}`,

  index: () => `<section class="ar-section" style="padding-block:80px 40px">${kicker}<h1 class="ar-h1" style="margin-top:14px">${L('Homepage options', '主页方案')}</h1></section><section class="ar-section" style="padding-top:0"><div class="ar-grid" style="--ar-columns:2;gap:34px">${[
    ['a', L('A · The first message', 'A · 第一句话'), L('The hero is the conversation Ghost Bot opens before you type. Scenes as tabs.', '首屏是 Ghost Bot 在你打字前主动开启的对话。场景用标签页切换。')],
    ['b', L('B · The product', 'B · 产品'), L('A screenshot hero, scenes as alternating rows, models, a comparison with personal agents.', '首屏是 app 截图，场景左右交替，接着是模型和与 personal agent 的对照。')],
    ['c', L('C · The mechanism', 'C · 机制'), L('The Harness four-layer figure in the hero, the passive / active split, the four layers.', '首屏用 The Harness 的四层图，接着讲被动与主动两种开始，再讲四层。')],
    ['d', L('D · The statement', 'D · 宣言'), L('One column, a two-line statement, numbered cards, posts as a list.', '单栏，两行宣言，编号卡片，文章用列表。')],
    ['posts', L('Posts page', '文章页'), L('All posts as a list.', '全部文章列表。')],
    ['faq', L('FAQ page', '常见问题页'), L('All questions.', '全部问题。')],
  ].map(([k, t, d]) => `<a class="ar-card ar-panel--sm" style="background:var(--ar-surface)" href="${href(k + '/')}"><div class="ar-card-body"><h3 class="ar-h4">${t}</h3><p class="ar-copy" style="font-size:14px">${d}</p></div></a>`).join('')}</div></section>`,
};

const langHref = (() => { const u = new URL(location.href); zh ? u.searchParams.delete('lang') : u.searchParams.set('lang', 'zh'); return u.pathname + u.search; })();
document.querySelector('#app').innerHTML = `<header class="ar-masthead">${ArchiveBanner.html({origin: 'https://www.lmms-lab.com', locale: zh ? 'zh' : 'en', langHref, github: repo})}</header><main class="home-content ar-wrap">${(pages[page] || pages.index)()}</main>${footer}`;
document.title = `Ghost Bot — ${page === 'posts' ? L('Posts', '文章') : page === 'faq' ? L('FAQ', '常见问题') : 'The Harness Agent'}`;

/* ── Behaviour ── */
const systemTheme = () => matchMedia('(prefers-color-scheme: light)').matches ? 'day' : 'night';
const readTheme = () => { const q = params.get('theme'); if (q === 'light' || q === 'dark') return q === 'light' ? 'day' : 'night'; try { const shared = ArchiveBanner.theme.get(); const own = localStorage.getItem('starlight-theme'); const v = shared || own; if (v) return v === 'light' ? 'day' : v === 'dark' ? 'night' : systemTheme(); } catch {} return systemTheme(); };
let theme = readTheme();
const applyTheme = (next, persist) => { theme = next; document.body.className = next === 'day' ? 'pearl' : 'midnight'; document.documentElement.style.colorScheme = next === 'day' ? 'light' : 'dark'; document.documentElement.dataset.theme = next === 'day' ? 'light' : 'dark'; if (persist) { try { localStorage.setItem('starlight-theme', next === 'day' ? 'light' : 'dark'); } catch {} ArchiveBanner.theme.set(next === 'day' ? 'light' : 'dark'); } };
applyTheme(theme);
ArchiveBanner.mount(document.querySelector('.ar-masthead'), {toggleTheme: () => applyTheme(theme === 'day' ? 'night' : 'day', true)});

const tablist = (buttons, select) => buttons.forEach((tab, i) => {
  tab.addEventListener('click', () => select(i));
  tab.addEventListener('keydown', e => { const n = buttons.length; const next = {ArrowRight: (i + 1) % n, ArrowDown: (i + 1) % n, ArrowLeft: (i - 1 + n) % n, ArrowUp: (i - 1 + n) % n, Home: 0, End: n - 1}[e.key]; if (next === undefined) return; e.preventDefault(); select(next); buttons[next].focus(); });
});
const os = platforms.find(p => p.id === detectOS());
document.querySelectorAll('[data-download]').forEach(a => { a.querySelector('.os').innerHTML = osIcon(os.logo); a.querySelector('[data-download-label]').textContent = L(`Download for ${os.name}`, `下载 ${os.name} 版`); });
document.querySelectorAll('.others').forEach(s => { s.innerHTML = platforms.filter(p => p.id !== os.id).map(p => `<a href="${releases}" ${ext} style="text-decoration:underline;text-underline-offset:3px">${p.name}</a>`).join(' · '); });
const dayEl = document.querySelector('[data-day]');
if (dayEl) {
  const tabs = [...dayEl.querySelectorAll('[data-moment-tab]')], panes = [...dayEl.querySelectorAll('[data-moment]')];
  const winTitle = dayEl.querySelector('[data-day-win-title]');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches, HOLD = 8500;
  let current = Math.max(0, tabs.findIndex(t => t.getAttribute('aria-selected') === 'true'));
  let timer = null;

  const setFill = (idx, durMs) => {
    tabs.forEach(t => { const f = t.querySelector('.fill'); f.style.transition = 'none'; f.style.width = '0%'; });
    const fill = tabs[idx].querySelector('.fill');
    if (reduced) { fill.style.width = '100%'; return; }
    requestAnimationFrame(() => requestAnimationFrame(() => {
      fill.style.transition = `width ${durMs}ms linear`;
      fill.style.width = '100%';
    }));
  };

  const show = i => {
    clearTimeout(timer);
    current = i;
    tabs.forEach((t, k) => { t.setAttribute('aria-selected', String(k === i)); t.tabIndex = k === i ? 0 : -1; });
    panes.forEach((p, k) => { p.hidden = k !== i; p.classList.toggle('on', k === i); });
    if (winTitle && panes[i].dataset.win) winTitle.textContent = panes[i].dataset.win;
    const frame = dayEl.querySelector('[data-day-app]');
    if (frame && frame.contentWindow && show.started) frame.contentWindow.postMessage({scene: panes[i].dataset.scene}, location.origin);
    show.started = true;
    setFill(i, HOLD);
    if (!reduced) timer = setTimeout(() => show((current + 1) % tabs.length), HOLD);
  };

  tablist(tabs, i => show(i));
  show(current);
}
const sceneTabs = [...document.querySelectorAll('button[data-scene]')];
tablist(sceneTabs, index => { sceneTabs.forEach((t, i) => { t.setAttribute('aria-selected', String(i === index)); t.tabIndex = i === index ? 0 : -1; document.getElementById(`scene-${i}`).style.display = i === index ? '' : 'none'; }); });

// The first message types itself, then the work it did appears line by line.
const typed = document.querySelector('[data-type]');
if (typed) {
  const text = typed.dataset.type, steps = [...document.querySelectorAll('[data-step]')];
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduced) { typed.textContent = text; steps.forEach(s => s.style.opacity = 1); }
  else {
    let i = 0;
    const tick = () => { typed.textContent = text.slice(0, i += zh ? 1 : 2); if (i < text.length) setTimeout(tick, zh ? 55 : 28); else steps.forEach((s, k) => setTimeout(() => s.style.opacity = 1, 700 + k * 900)); };
    setTimeout(tick, 600);
  }
}
})();
