/** The app's pages the homepage film shows, taken from the app itself.
 *
 *   node capture.mjs            (PYTHON: one with the app's dependencies; CHROME_PATH: a Chromium)
 *
 * It starts this checkout's host with the film's story (host.py), opens each page in a browser and writes
 * what the app rendered to ../web/ghost/film/app/, beside the app's styles and its icon. Run it again when
 * the interface changes; nothing in that folder is written by hand. */
import {spawn} from 'node:child_process';
import {cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url)), repo = join(here, '..', '..', '..');
const out = join(here, '..', 'web', 'ghost', 'film', 'app'), ui = join(repo, 'packages', 'app', 'ui', 'static');
const size = {width: 1200, height: 752};   // the window's own title bar is 32 of it
const sleep = ms => new Promise(r => setTimeout(r, ms));
const tmp = mkdtempSync(join(tmpdir(), 'film-'));
const click = s => `document.querySelector(${JSON.stringify(s)}).click()`;
const open = "document.querySelectorAll('.pg-feed details').forEach(d => { d.open = true })";
// [name, the page's address, what is done there, theme]: of the day, and of the next morning
const day = [
  ['main', '', ''],
  ['work', '&chat=place-tinyq', open],
  ['answered', '&chat=answered', open],
  ['calendar', '&view=calendar', "[...document.querySelectorAll('button')].find(b => ['日', 'Day'].includes(b.textContent.trim())).click()"],
  ['skill', '&view=customizations:skills', ''],
  ['tree', '&view=customizations:tree', click('[data-bt-sel="rerun_flaky_ci"]'), 'dark'],
];
const after = [
  ['night', '&chat=place-github-lin-tinyq', open.replace('details', '.quiet-run'), 'dark'],
  ['morning', '', ''],
];

const browser = async () => {
  const port = 9400 + Math.floor(Math.random() * 500);
  const chrome = spawn(process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe', ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${join(tmp, 'chrome' + port)}`, '--hide-scrollbars', 'about:blank'], {stdio: 'ignore'});
  let page; for (let i = 0; i < 80 && !page; i++) { await sleep(200); try { page = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(p => p.type === 'page'); } catch {} }
  const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise(r => { ws.onopen = r; });
  let id = 0; const wait = new Map();
  ws.onmessage = m => { const d = JSON.parse(m.data); if (wait.has(d.id)) { wait.get(d.id)(d.result ?? d); wait.delete(d.id); } };
  const send = (method, params = {}) => new Promise(r => { wait.set(++id, r); ws.send(JSON.stringify({id, method, params})); });
  const run = async expression => { const r = await send('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true}); if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || expression); return r.result?.value; };
  await send('Page.enable'); await send('Emulation.setDeviceMetricsOverride', {...size, deviceScaleFactor: 1, mobile: false});
  await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-color-scheme', value: 'light'}]});
  // the app draws its window's title bar only inside the desktop shell
  await send('Page.addScriptToEvaluateOnNewDocument', {source: 'window.__TAURI_INTERNALS__ = {invoke: async () => false, transformCallback: () => 0, metadata: {}}'});
  return {send, run, close: () => { ws.close(); chrome.kill(); }};
};
// What the app drew, without what makes it run: links to its styles, no scripts.
const snapshot = `(() => {
  const root = document.documentElement.cloneNode(true);
  root.querySelectorAll('script, link, .tip, .toast, noscript').forEach(n => n.remove());
  root.querySelectorAll('[data-act]').forEach(n => n.removeAttribute('data-act'));
  return root.querySelector('body').outerHTML;
})()`;

rmSync(out, {recursive: true, force: true}); mkdirSync(out, {recursive: true});
cpSync(join(ui, 'archive'), join(out, 'archive'), {recursive: true});
for (const f of ['tokens.css', 'app.css']) cpSync(join(ui, f), join(out, f));
cpSync(join(ui, 'icon.svg'), join(out, 'icon.svg'));
for (const [i, lang] of ['zh', 'en'].entries()) {
  const port = 8871 + i, host = spawn(process.env.PYTHON || 'python', ['-X', 'utf8', join(here, 'host.py'), lang, join(tmp, lang), String(port)], {stdio: ['ignore', 'pipe', 'inherit']});
  const says = word => new Promise((ok, no) => { host.stdout.on('data', d => { if (String(d).includes(word)) ok(); }); host.on('exit', c => no(new Error(`the host ended: ${c}`))); });
  host.stdout.on('data', d => process.stdout.write(`${lang}: ${d}`));
  await says('ready');
  const page = await browser(), home = `http://127.0.0.1:${port}/?token=film`;
  await page.send('Page.navigate', {url: home}); await sleep(2500);
  await page.run("localStorage.setItem('harness.app.overview.card', 'false')");
  // where this computer keeps the project is nobody else's business
  const folder = join(tmp, lang), homeless = html => [folder, folder.replaceAll('\\', '/'), folder.replaceAll('\\', '\\\\')].reduce((h, f) => h.replaceAll(f, '~'), html);
  const take = async pages => { for (const [name, address, act, theme = 'light'] of pages) {
    await page.send('Page.navigate', {url: home + address}); await sleep(3000);
    if (act) { await page.run(`(() => { ${act} })()`); await sleep(900); }
    await page.run(`document.documentElement.dataset.theme = '${theme}'`); await sleep(400);
    writeFileSync(join(out, `${name}.${lang}.html`), `<!doctype html>\n<html lang="${lang === 'zh' ? 'zh-CN' : 'en'}" data-theme="${theme}"><head><meta charset="utf-8"><link rel="stylesheet" href="archive/archive.css"><link rel="stylesheet" href="tokens.css"><link rel="stylesheet" href="app.css"></head>\n${homeless(await page.run(snapshot))}</html>\n`);
    if (process.env.SHOTS) writeFileSync(join(process.env.SHOTS, `${name}.${lang}.png`), Buffer.from((await page.send('Page.captureScreenshot', {format: 'png'})).data, 'base64'));
  } };
  await take(day);
  writeFileSync(join(tmp, lang, 'night'), ''); await says('morning');
  await take(after);
  page.close(); host.removeAllListeners('exit'); host.kill();
}
await sleep(1000); try { rmSync(tmp, {recursive: true, force: true}); } catch {}
console.log(`taken to ${out}`); process.exit(0);
