import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';

const GHOST_JS = path.resolve('design/site-preview/web/ghost/ghost.js');
const SOURCE = fs.readFileSync(GHOST_JS, 'utf8');

function runGhost({ platform = 'MacIntel', search = '', fetchImpl, storage = new Map() } = {}) {
  const downloadLinks = [
    { href: '', title: '', osHtml: '', label: '', querySelector(sel) {
      if (sel === '.os') return { set innerHTML(v) { downloadLinks[0].osHtml = v; } };
      if (sel === '[data-download-label]') return { set textContent(v) { downloadLinks[0].label = v; } };
      return null;
    }},
  ];
  const releaseLinks = [{ href: '', textContent: '' }];
  const appEl = { innerHTML: '' };
  const mastheadEl = {};
  const sessionStorage = {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
  };
  const context = {
    URL,
    URLSearchParams,
    Date,
    Math,
    JSON,
    Object,
    Array,
    RegExp,
    String,
    setTimeout: () => 0,
    fetch: fetchImpl,
    sessionStorage,
    localStorage: { getItem: () => null, setItem: () => {} },
    matchMedia: () => ({ matches: false }),
    location: { href: `https://www.lmms-lab.com/agent/${search}`, pathname: '/agent/', search },
    navigator: { platform, userAgent: platform },
    window: { HARNESS_LOGOS: { apple: '<svg ></svg>', windows: '<svg ></svg>', linux: '<svg ></svg>', github: '<svg ></svg>' } },
    ArchiveBanner: {
      html: () => '',
      mount: () => {},
      theme: { get: () => null, set: () => {} },
    },
    document: {
      documentElement: { lang: 'en', style: {}, dataset: {} },
      body: { dataset: { page: 'b' }, className: '' },
      currentScript: { src: 'https://www.lmms-lab.com/agent/ghost.js?v=17' },
      title: '',
      querySelector(sel) {
        if (sel === '#app') return appEl;
        if (sel === '.ar-masthead') return mastheadEl;
        return null;
      },
      querySelectorAll(sel) {
        if (sel === '[data-download]') return downloadLinks;
        if (sel === '[data-release-link]') return releaseLinks;
        return [];
      },
      getElementById: () => null,
    },
  };
  vm.runInNewContext(SOURCE, context, { filename: 'ghost.js' });
  return { downloadLinks, releaseLinks, appEl, storage };
}

test('ghost.js upgrades download links and preview badge from latest GitHub release and caches', async () => {
  let fetches = 0;
  const payload = {
    tag_name: 'v0.91.0',
    html_url: 'https://github.com/EvolvingLMMs-Lab/the-harness/releases/tag/v0.91.0',
    assets: [
      { name: 'The.Harness_0.91.0_aarch64.dmg', browser_download_url: 'https://github.com/EvolvingLMMs-Lab/the-harness/releases/download/v0.91.0/The.Harness_0.91.0_aarch64.dmg' },
      { name: 'The.Harness_0.91.0_x64-setup.exe', browser_download_url: 'https://github.com/EvolvingLMMs-Lab/the-harness/releases/download/v0.91.0/The.Harness_0.91.0_x64-setup.exe' },
      { name: 'The.Harness_0.91.0_amd64.AppImage', browser_download_url: 'https://github.com/EvolvingLMMs-Lab/the-harness/releases/download/v0.91.0/The.Harness_0.91.0_amd64.AppImage' },
    ],
  };
  const storage = new Map();
  const fetchImpl = async () => {
    fetches += 1;
    return { ok: true, json: async () => payload };
  };

  const first = runGhost({ platform: 'MacIntel', search: '?lang=zh', fetchImpl, storage });
  await new Promise((r) => setImmediate(r));
  assert.equal(fetches, 1);
  assert.equal(first.downloadLinks[0].href, payload.assets[0].browser_download_url);
  assert.equal(first.releaseLinks[0].href, payload.html_url);
  assert.equal(first.releaseLinks[0].textContent, '预览版 0.91.0');

  // Second visit within TTL uses sessionStorage cache with zero extra API calls
  const second = runGhost({ platform: 'Win32', search: '', fetchImpl, storage });
  await new Promise((r) => setImmediate(r));
  assert.equal(fetches, 1);
  assert.equal(second.downloadLinks[0].href, payload.assets[1].browser_download_url);
  assert.equal(second.releaseLinks[0].textContent, 'PREVIEW 0.91.0');
});

test('ghost.js keeps fallback version while platform installer is still uploading (notarization window)', async () => {
  const partialPayload = {
    tag_name: 'v0.91.0',
    html_url: 'https://github.com/EvolvingLMMs-Lab/the-harness/releases/tag/v0.91.0',
    assets: [
      { name: 'The.Harness_0.91.0_x64-setup.exe', browser_download_url: 'https://github.com/EvolvingLMMs-Lab/the-harness/releases/download/v0.91.0/The.Harness_0.91.0_x64-setup.exe' },
    ],
  };
  const fetchImpl = async () => ({ ok: true, json: async () => partialPayload });

  // macOS installer missing -> stays on fallback 0.89.0 instead of 404ing
  const mac = runGhost({ platform: 'MacIntel', fetchImpl });
  await new Promise((r) => setImmediate(r));
  assert.match(mac.downloadLinks[0].href, /\/v0\.89\.0\/The\.Harness_0\.89\.0_aarch64\.dmg$/);
  assert.equal(mac.releaseLinks[0].textContent, '');

  // Windows installer present -> upgrades immediately to 0.91.0
  const win = runGhost({ platform: 'Win32', fetchImpl });
  await new Promise((r) => setImmediate(r));
  assert.equal(win.downloadLinks[0].href, partialPayload.assets[0].browser_download_url);
  assert.equal(win.releaseLinks[0].textContent, 'PREVIEW 0.91.0');
});

test('ghost.js ignores untrusted foreign download URLs and fetch failures', async () => {
  const evilPayload = {
    tag_name: 'v0.99.0',
    html_url: 'https://evil.example/releases/v0.99.0',
    assets: [
      { name: 'The.Harness_0.99.0_aarch64.dmg', browser_download_url: 'https://evil.example/malware.dmg' },
    ],
  };
  const res = runGhost({
    platform: 'MacIntel',
    fetchImpl: async () => ({ ok: true, json: async () => evilPayload }),
  });
  await new Promise((r) => setImmediate(r));
  assert.match(res.downloadLinks[0].href, /https:\/\/github\.com\/EvolvingLMMs-Lab\/the-harness\/releases\/download\/v0\.89\.0\//);
  assert.equal(res.releaseLinks[0].textContent, '');
});
