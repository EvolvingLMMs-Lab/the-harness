import { join, relative, resolve, sep } from "node:path";
import { gzipSync } from "node:zlib";

// Whole-build budgets include deferred JS/CSS. Browser measurements separately
// verify that search stays out of ordinary page loads; these are not LCP claims.
const assetLimits = {
  javascriptGzipBytes: 64 * 1024,
  cssGzipBytes: 24 * 1024,
  fontBytes: 256 * 1024,
};

export const limits = {
  ...assetLimits,
  // Reference pages and release history retain complete records and can be longer
  // than guides. These remain bounded; a growing page must still pass its budget.
  htmlGzipBytes: {
    guide: 32 * 1024,
    reference: 64 * 1024,
    history: 128 * 1024,
  },
};

export type HtmlPageKind = keyof typeof limits.htmlGzipBytes;
export type HtmlPageSize = {
  path: string;
  kind: HtmlPageKind;
  gzipBytes: number;
  limitBytes: number;
};
export type BundleReport = {
  htmlPages: number;
  totals: Record<keyof typeof assetLimits | "largestHtmlGzipBytes", number>;
  limits: typeof limits;
  largestHtmlPages: Record<HtmlPageKind, HtmlPageSize | null>;
  oversizedHtmlPages: HtmlPageSize[];
};

export function htmlPageKind(path: string, html: string): HtmlPageKind {
  // The built page declares its language. Use it instead of keeping a second
  // locale registry here, and do not mistake ordinary folders for locale prefixes.
  const language = /<html\b[^>]*\slang\s*=\s*["']([^"']+)["']/i.exec(html)?.[1];
  const parts = path.split("/");
  if (language && parts[0].toLowerCase() === language.toLowerCase()) {
    parts.shift();
  }
  const route = parts.join("/");
  if (route === "changelog/index.html") return "history";
  if (route.startsWith("reference/")) return "reference";
  return "guide";
}

export async function inspectBundle(directory: string): Promise<BundleReport> {
  const root = resolve(directory);
  const report: BundleReport = {
    htmlPages: 0,
    totals: {
      javascriptGzipBytes: 0,
      cssGzipBytes: 0,
      fontBytes: 0,
      largestHtmlGzipBytes: 0,
    },
    limits,
    largestHtmlPages: { guide: null, reference: null, history: null },
    oversizedHtmlPages: [],
  };
  let bundledScripts = 0;
  const decoder = new TextDecoder();

  async function inspect(directory: string): Promise<void> {
    for await (const entry of Deno.readDir(directory)) {
      const path = join(directory, entry.name);
      if (entry.isDirectory) {
        // Other versions (tools/site.ts) are separate builds; check each by naming
        // its folder. Nested directories with these names remain part of this build.
        const version = directory === root &&
          (entry.name === "dev" || /^\d+\.\d+\.\d+$/.test(entry.name));
        if (entry.name !== "pagefind" && !version) await inspect(path);
        continue;
      }
      if (!entry.isFile) continue;
      if (entry.name.endsWith(".woff2")) {
        report.totals.fontBytes += (await Deno.stat(path)).size;
        continue;
      }
      if (!/\.(js|css|html)$/.test(entry.name)) continue;
      const bytes = await Deno.readFile(path);
      const compressed = gzipSync(bytes).byteLength;
      if (entry.name.endsWith(".js")) {
        report.totals.javascriptGzipBytes += compressed;
        bundledScripts++;
      } else if (entry.name.endsWith(".css")) {
        report.totals.cssGzipBytes += compressed;
      } else {
        const relativePath = relative(root, path).split(sep).join("/");
        const kind = htmlPageKind(relativePath, decoder.decode(bytes));
        const page = {
          path: relativePath,
          kind,
          gzipBytes: compressed,
          limitBytes: limits.htmlGzipBytes[kind],
        };
        report.htmlPages++;
        report.totals.largestHtmlGzipBytes = Math.max(
          report.totals.largestHtmlGzipBytes,
          compressed,
        );
        const largest = report.largestHtmlPages[kind];
        if (
          !largest || compressed > largest.gzipBytes ||
          (compressed === largest.gzipBytes && relativePath < largest.path)
        ) {
          report.largestHtmlPages[kind] = page;
        }
        if (compressed > page.limitBytes) report.oversizedHtmlPages.push(page);
      }
    }
  }

  await inspect(root);
  if (!report.htmlPages || !bundledScripts) {
    throw new Error("Build the documentation first");
  }
  report.oversizedHtmlPages.sort((a, b) => a.path.localeCompare(b.path));
  return report;
}

export function budgetErrors(report: BundleReport): string[] {
  const errors: string[] = [];
  for (const key of Object.keys(assetLimits) as (keyof typeof assetLimits)[]) {
    if (report.totals[key] > report.limits[key]) {
      errors.push(
        `Documentation budget exceeded: ${key} (${report.totals[key]} bytes > ${
          report.limits[key]
        })`,
      );
    }
  }
  for (const page of report.oversizedHtmlPages) {
    errors.push(
      `Documentation budget exceeded: ${page.path} (${page.kind} HTML: ${page.gzipBytes} gzip bytes > ${page.limitBytes})`,
    );
  }
  return errors;
}

if (import.meta.main) {
  const report = await inspectBundle(Deno.args[0] ?? "dist/docs");
  console.log(JSON.stringify(report, null, 2));
  const errors = budgetErrors(report);
  for (const error of errors) console.error(error);
  if (errors.length) Deno.exitCode = 1;
}
