import assert from "node:assert/strict";
import { gzipSync } from "node:zlib";
import { budgetErrors, htmlPageKind, inspectBundle } from "./bundle.ts";

const KiB = 1024;
const encoder = new TextEncoder();

// Fixed-seed text avoids a fixture that compresses to almost nothing, while
// keeping the same bytes and compressed sizes on every run.
function textPayload(length: number): string {
  const alphabet =
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  let state = 0x6d2b79f5;
  const chars = new Array<string>(length);
  for (let index = 0; index < length; index++) {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    chars[index] = alphabet[(state >>> 0) >>> 26];
  }
  return chars.join("");
}

function html(payload = "Guide", language = "en"): string {
  return `<!doctype html><html lang="${language}"><body><main>${payload}</main></body></html>`;
}

function gzipBytes(text: string): number {
  return gzipSync(encoder.encode(text)).byteLength;
}

async function fixture(
  files: Record<string, string | Uint8Array>,
  check: (root: string) => Promise<void>,
): Promise<void> {
  const root = await Deno.makeTempDir({ prefix: "docs-bundle-test-" });
  try {
    for (const [relative, content] of Object.entries(files)) {
      const path = `${root}/${relative}`;
      await Deno.mkdir(path.slice(0, path.lastIndexOf("/")), {
        recursive: true,
      });
      await Deno.writeFile(
        path,
        typeof content === "string" ? encoder.encode(content) : content,
      );
    }
    await check(root);
  } finally {
    await Deno.remove(root, { recursive: true });
  }
}

Deno.test("HTML budgets classify reference and history routes across locales", () => {
  const cases = [
    ["index.html", html(), "guide"],
    ["reference/index.html", html(), "reference"],
    ["reference/api/runtime/index.html", html(), "reference"],
    ["changelog/index.html", html(), "history"],
    [
      "zh-cn/reference/api/runtime/index.html",
      html("API", "zh-CN"),
      "reference",
    ],
    ["zh-CN/changelog/index.html", html("History", "ZH-cn"), "history"],
    [
      "ja/reference/index.html",
      "<HTML class='docs' LANG = 'ja'><body>API</body></HTML>",
      "reference",
    ],
    ["es/changelog/index.html", html("History", "es"), "history"],
    ["en/reference/index.html", html(), "reference"],
    ["reference-extra/index.html", html(), "guide"],
    ["changelog-extra/index.html", html(), "guide"],
    ["guide/reference/index.html", html(), "guide"],
    ["use/reference/index.html", html(), "guide"],
    ["guide/changelog/index.html", html(), "guide"],
    ["zh-cn/reference/index.html", "<html><body>API</body></html>", "guide"],
    ["zh-cn/reference/index.html", "<p lang='zh-CN'>API</p>", "guide"],
    [
      "zh-cn/reference/index.html",
      "<html data-lang='zh-CN'>API</html>",
      "guide",
    ],
    ["zh-cn/reference/index.html", html("API", "en"), "guide"],
    ["en/reference/index.html", html("API", "en-US"), "guide"],
    ["reference/index.html", "<html><body>API</body></html>", "reference"],
  ] as const;
  for (const [path, document, expected] of cases) {
    assert.equal(htmlPageKind(path, document), expected, path);
  }
});

Deno.test("complete reference and history pages can exceed the guide budget", async () => {
  const reference = html(textPayload(64 * KiB));
  const history = html(textPayload(96 * KiB), "zh-CN");
  assert.ok(gzipBytes(reference) > 32 * KiB && gzipBytes(reference) < 64 * KiB);
  assert.ok(gzipBytes(history) > 64 * KiB && gzipBytes(history) < 128 * KiB);

  await fixture({
    "index.html": html(),
    "reference/api/runtime/index.html": reference,
    "zh-cn/changelog/index.html": history,
    "app.js": "export const ready = true;",
  }, async (root) => {
    const report = await inspectBundle(root);
    assert.equal(report.htmlPages, 3);
    assert.deepEqual(budgetErrors(report), []);
    assert.deepEqual(report.oversizedHtmlPages, []);
    assert.equal(report.totals.largestHtmlGzipBytes, gzipBytes(history));
    assert.deepEqual(report.largestHtmlPages.reference, {
      path: "reference/api/runtime/index.html",
      kind: "reference",
      gzipBytes: gzipBytes(reference),
      limitBytes: 64 * KiB,
    });
    assert.deepEqual(report.largestHtmlPages.history, {
      path: "zh-cn/changelog/index.html",
      kind: "history",
      gzipBytes: gzipBytes(history),
      limitBytes: 128 * KiB,
    });
    assert.equal(report.largestHtmlPages.guide?.path, "index.html");
  });
});

Deno.test("guide, reference and history overruns report their file, actual size and limit", async () => {
  const pages = [
    {
      path: "use/terminal/index.html",
      kind: "guide",
      document: html(textPayload(64 * KiB)),
      limit: 32 * KiB,
    },
    {
      path: "zh-cn/use/terminal/index.html",
      kind: "guide",
      document: html(textPayload(64 * KiB), "zh-CN"),
      limit: 32 * KiB,
    },
    {
      path: "reference/api/runtime/index.html",
      kind: "reference",
      document: html(textPayload(96 * KiB)),
      limit: 64 * KiB,
    },
    {
      path: "changelog/index.html",
      kind: "history",
      document: html(textPayload(192 * KiB)),
      limit: 128 * KiB,
    },
  ];
  await fixture({
    ...Object.fromEntries(pages.map((page) => [page.path, page.document])),
    "app.js": "export const ready = true;",
  }, async (root) => {
    const report = await inspectBundle(root);
    const errors = budgetErrors(report);
    assert.equal(errors.length, pages.length);
    assert.deepEqual(
      [...report.oversizedHtmlPages].sort((left, right) =>
        left.path.localeCompare(right.path)
      ),
      pages.map((page) => ({
        path: page.path,
        kind: page.kind,
        gzipBytes: gzipBytes(page.document),
        limitBytes: page.limit,
      })).sort((left, right) => left.path.localeCompare(right.path)),
    );
    for (const page of pages) {
      const error = errors.find((message) => message.includes(page.path));
      assert.ok(error, `Missing diagnostic for ${page.path}`);
      assert.ok(error.includes(String(gzipBytes(page.document))), error);
      assert.ok(error.includes(String(page.limit)), error);
    }
  });
});

Deno.test("asset totals use per-file gzip bytes and raw font bytes", async () => {
  const scripts = [
    "export const ready = true;",
    "export const search = 'deferred';",
  ];
  const css = "body { color: black; background: white; }";
  await fixture({
    "index.html": html(),
    "app.js": scripts[0],
    "assets/search.js": scripts[1],
    "assets/theme.css": css,
    "fonts/regular.woff2": new Uint8Array(19),
    "fonts/bold.woff2": new Uint8Array(23),
  }, async (root) => {
    const report = await inspectBundle(root);
    assert.equal(
      report.totals.javascriptGzipBytes,
      scripts.reduce((sum, script) => sum + gzipBytes(script), 0),
    );
    assert.equal(report.totals.cssGzipBytes, gzipBytes(css));
    assert.equal(report.totals.fontBytes, 42);
    assert.equal(report.largestHtmlPages.reference, null);
    assert.equal(report.largestHtmlPages.history, null);

    const boundary = structuredClone(report);
    boundary.totals.javascriptGzipBytes = boundary.limits.javascriptGzipBytes;
    boundary.totals.cssGzipBytes = boundary.limits.cssGzipBytes;
    boundary.totals.fontBytes = boundary.limits.fontBytes;
    assert.deepEqual(budgetErrors(boundary), []);

    for (
      const key of ["javascriptGzipBytes", "cssGzipBytes", "fontBytes"] as const
    ) {
      const over = structuredClone(boundary);
      over.totals[key]++;
      const errors = budgetErrors(over);
      assert.equal(errors.length, 1);
      assert.ok(errors[0].includes(key), errors[0]);
      assert.ok(errors[0].includes(String(over.totals[key])), errors[0]);
      assert.ok(errors[0].includes(String(over.limits[key])), errors[0]);
    }
  });
});

Deno.test("pagefind and root version directories remain outside one build's budgets", async () => {
  const script = "export const ready = true;";
  const ignored = textPayload(256 * KiB);
  await fixture({
    "index.html": html(),
    "app.js": script,
    "pagefind/index.html": html(ignored),
    "pagefind/search.js": ignored,
    "nested/pagefind/search.js": ignored,
    "dev/index.html": html(ignored),
    "dev/app.js": ignored,
    "0.90.0/index.html": html(ignored),
    "0.90.0/app.js": ignored,
    "0.90.0/font.woff2": new Uint8Array(300 * KiB),
    "nested/dev/index.html": html(),
    "nested/0.90.0/index.html": html(),
    "0.90/index.html": html(),
    "pagefind-guide/index.html": html(),
  }, async (root) => {
    const report = await inspectBundle(root);
    assert.equal(report.htmlPages, 5);
    assert.equal(report.totals.javascriptGzipBytes, gzipBytes(script));
    assert.equal(report.totals.fontBytes, 0);
    assert.deepEqual(budgetErrors(report), []);
  });
});

Deno.test("empty builds and builds missing either HTML or bundled JavaScript are rejected", async () => {
  const incompleteBuilds: Record<string, string>[] = [
    {},
    { "index.html": html() },
    { "app.js": "export const ready = true;" },
  ];
  for (const files of incompleteBuilds) {
    await fixture(files, async (root) => {
      await assert.rejects(
        () => inspectBundle(root),
        /Build the documentation first/,
      );
    });
  }
});

Deno.test("importing the bundle inspector does not inspect files, log or set an exit code", async () => {
  const messages: unknown[][] = [];
  const previousLog = console.log;
  const previousError = console.error;
  const previousExitCode = Deno.exitCode;
  try {
    console.log = (...args: unknown[]) => messages.push(args);
    console.error = (...args: unknown[]) => messages.push(args);
    await import(new URL("./bundle.ts?import-contract", import.meta.url).href);
    assert.deepEqual(messages, []);
    assert.equal(Deno.exitCode, previousExitCode);
  } finally {
    console.log = previousLog;
    console.error = previousError;
    Deno.exitCode = previousExitCode;
  }
});
