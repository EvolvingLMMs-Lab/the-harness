// Run with node --test packages/avatar/tests/iris_studio_pack.test.mjs
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";

import { coordinates, makeAtlas, pigment } from "../packs/iris-studio-v1/look/atlas.mjs";
import { gene, ink, material, radius, ray, tau, uv } from "../packs/iris-studio-v1/look/field.mjs";
import { lit } from "../packs/iris-studio-v1/look/paint.mjs";
import {
  collection,
  derive,
  mountSvg,
  outfit,
  portraitSvg,
} from "../packs/iris-studio-v1/look/portrait.mjs";
import daily, { dailyKeys, scan } from "../packs/iris-studio-v1/look/seeds.mjs";
import { createPortraitPlan } from "../packs/iris-studio-v1/projection.mjs";

const pack = new URL("../packs/iris-studio-v1/", import.meta.url);
const file = (name) => readFileSync(new URL(name, pack));
const sha = (data) => createHash("sha256").update(data).digest("hex");
const manifest = JSON.parse(file("manifest.json"));
const seeds = [...daily, ...scan.hits.map((hit) => hit.seed)];
const tex = { width: 1024, data: makeAtlas() };

test("manifest specifies the shared LUT, reference frames and structured asset projection", () => {
  assert.equal(manifest.pack_id, "iris-studio-v1");
  assert.equal(manifest.atlas_id, "atlas-natural-v7");
  assert.equal(manifest.asset_schema, "digital-asset-v1");
  assert.deepEqual(manifest.asset_projection, {
    fields: ["id", "instance_seed", "layers"],
    shapes: ["ellipse", "bezier"],
    eye_targets: [0, 1],
  });
  // The native gallery is the visual reference. A and B use the shared Q24 table.
  assert.equal(manifest.gallery.trigonometry, "native");
  const lut = Buffer.alloc(4096 * 4);
  for (let i = 0; i < 4096; i++) {
    lut.writeInt32LE(Math.round(Math.sin(tau * i / 4096) * 2 ** 24), 4 * i);
  }
  assert.equal(sha(lut), manifest.trig_lut_sha256);
  const { frames, optical_frames } = manifest.skeleton_3d;
  assert.deepEqual(optical_frames, ["optic_0", "optic_1"]);
  assert.deepEqual(manifest.projected_2d, { module: "projection.mjs", export: "createPortraitPlan" });
  assert.deepEqual(frames.map((f) => [f.name, f.parent]), [
    ["root", null],
    ["optic_core", "root"],
    ["optic_0", "optic_core"],
    ["optic_1", "optic_core"],
  ]);
  for (const f of frames) {
    assert.ok([f.x, f.y, f.z, f.rx_deg, f.ry_deg, f.rz_deg, f.scale].every(Number.isFinite));
    assert.equal(f.z, 0);
    assert.equal(f.scale, 1);
  }
  assert.ok(frames[2].x < 0 && frames[2].x === -frames[3].x);
  assert.deepEqual(manifest.gallery.sizes, [24, 34, 128, 256]);
});

const cosDeg = (degrees) => Math.cos(degrees * Math.PI / 180);

function checkPlane(t) {
  for (const n of [t.x, t.y, t.z]) assert.ok(Math.abs(n) <= 1);
  for (const n of [t.rx_deg, t.ry_deg, t.rz_deg]) assert.ok(Math.abs(n) <= 360);
  assert.ok(t.scale >= 0.0001 && t.scale <= 4);
  assert.equal(t.z, 0);
  assert.ok(t.rx_deg === 0 || t.ry_deg === 0);
  return [t.scale * cosDeg(t.ry_deg), t.scale * cosDeg(t.rx_deg)];
}

test("one pre-issuance layout keeps both eyes on the head at all four sizes", () => {
  for (const seed of seeds) {
    for (const mascot of [false, true]) {
      const key = derive(seed, mascot ? "mascot" : "portrait");
      const v = outfit(key, mascot);
      const { skeleton_3d: rig, assets, mounts } = createPortraitPlan(key, mascot);
      const [x, y, sx, sy] = v.head ?? [150, 174, 1, 1];
      const [root, core, ...eyes] = rig.frames;
      assert.deepEqual(root, manifest.skeleton_3d.frames[0]);
      assert.equal(core.name, "optic_core");
      assert.equal(core.parent, root.name);
      assert.deepEqual(checkPlane(core), [1, 1]);
      assert.deepEqual(rig.optical_frames, ["optic_0", "optic_1"]);
      assert.deepEqual(eyes.map((f) => f.name), rig.optical_frames);
      assert.ok(Math.abs(core.rz_deg + v.tilt) < 1e-6);
      assert.equal(assets.length, v.assets.length);
      assert.equal(mounts.length, assets.length);
      for (const [i, { id, instance_seed, layers }] of v.assets.entries()) {
        assert.deepEqual(assets[i], { asset_id: id, instance_seed, descriptor: { layers } });
        const m = mounts[i];
        assert.equal(m.asset_id, id);
        assert.equal(m.frame_name, core.name);
        assert.deepEqual([m.opacity, m.blend_mode], [1, "normal"]);
        assert.deepEqual([m.transform.x, m.transform.y, m.transform.rz_deg], [0, 0, 0]);
        const [mx, my] = checkPlane(m.transform);
        assert.ok(Math.abs(mx * 300 / 400 - sx) < 1e-6);
        assert.ok(Math.abs(my * 300 / 400 - sy) < 1e-6);
      }
      // Project the frames independently of the adapter, before runtime LUT rounding.
      for (const [i, eye] of eyes.entries()) {
        assert.equal(eye.parent, core.name);
        assert.deepEqual([eye.y, eye.rz_deg], [0, 0]);
        const [ex, ey] = checkPlane(eye);
        const dx = (i - 0.5) * v.gap * sx;
        const angle = -core.rz_deg * Math.PI / 180;
        for (const n of manifest.gallery.sizes) {
          const px = (1 + core.x + eye.x * Math.cos(angle)) * n / 2;
          const py = (1 - core.y + eye.x * Math.sin(angle)) * n / 2;
          assert.ok(Math.abs(px - (x + dx * cosDeg(v.tilt)) * n / 300) < 0.001);
          const sinTilt = Math.sin(v.tilt * Math.PI / 180);
          assert.ok(Math.abs(py - (y + dx * sinTilt) * n / 300) < 0.001);
          const height = v.height * sy;
          const width = 0.18 * v.width * sx + 0.82 * height / (n < 48 ? 2.38 : 2.75);
          const projected = (n < 48 ? 15.67 : 14.13) * ex * n / 200;
          assert.ok(Math.abs(projected - width * n / 300) < (n < 48 ? 0.08 : 0.001));
          assert.ok(Math.abs(33 * ey * n / 200 - height * n / 300) < 0.001);
          if (seed === daily[0] && !mascot && i === 0 && n === 128) {
            assert.ok(Math.hypot(px - 34.49, py - 76.88) < 0.02);
            assert.ok(Math.abs(projected - 7.45) < 0.01);
          }
        }
      }
    }
  }
});

test("frozen gallery is byte exact, LF only and self contained", () => {
  const names = [
    "atlas.mjs",
    "field.mjs",
    "index.html",
    "look.css",
    "look.mjs",
    "paint.mjs",
    "portrait.mjs",
    "seeds.mjs",
    "serve.py",
  ];
  const files = readdirSync(new URL("look/", pack), { withFileTypes: true });
  assert.deepEqual(files.filter((f) => f.isFile()).map((f) => f.name).sort(), names);
  const bytes = names.map((name) => file("look/" + name));
  assert.equal(
    sha(Buffer.concat(bytes.slice(0, -1))),
    "a910516f1e8955b610aeb1ba0a03bc3ea4c8397ac10ae3d827b4820ed9ec3751",
  );
  assert.equal(
    sha(Buffer.concat(bytes)),
    "ad0cd880f048ef186e729a926d9a253223a7aaa2552a89e5173effdf42f5beff",
  );
  for (const data of [...bytes, file("manifest.json"), file("projection.mjs"), readFileSync(new URL(import.meta.url))]) {
    assert.ok(!data.includes(13));
  }
  for (const data of bytes) {
    const source = data.toString().replaceAll("http://www.w3.org/2000/svg", "");
    assert.doesNotMatch(source, /https?:\/\/|(?:src|href)=["']\/\/|@import\b|url\(\s*["']?\/\//i);
    for (const [, name] of source.matchAll(/^import\s+.*?\s+from\s+['"]([^'"]+)['"]/gm)) {
      assert.ok(name.startsWith("./") && names.includes(name.slice(2)));
    }
  }
  assert.equal(manifest.entry, "look/index.html");
  const page = file(manifest.entry).toString();
  assert.doesNotMatch(page, /<select\b/i);
  for (const id of ["pure", "face", "anime", "oled"]) {
    assert.ok(page.includes('<canvas id="' + id + '"'));
  }
});

test("original public key order and all 96 witnesses of the 100,000-key scan", () => {
  const { gallery } = manifest;
  assert.equal(gallery.seed_domain, "ghost/iris/look/1\0");
  assert.deepEqual([daily.length, dailyKeys.length, scan.n, scan.hits.length], [100, 100, 100000, 96]);
  assert.deepEqual([gallery.daily, gallery.scan_size, gallery.rare, gallery.hearts], [
    100,
    100000,
    96,
    7,
  ]);
  assert.equal(
    sha(Buffer.from(dailyKeys.join(""), "hex")),
    "d5c19ff4f6ed7bf77a03ffcd7c5d2edda75fbe1e44c6a0b92524a66964006226",
  );
  // Only scan hits are distributed. The digest identifies the original full input.
  assert.equal(scan.hash, "daf56a02cb4ee7326c85bb0e1f0f0b47a67b2ae1ace89fc573703fbf36080288");
  const keys = [...dailyKeys, ...scan.hits.map((hit) => hit.pub)];
  assert.equal(new Set(keys).size, 196);
  assert.equal(new Set(seeds).size, 196);
  for (const [i, key] of keys.entries()) {
    assert.match(key, /^[a-f0-9]{64}$/);
    const seed = sha(Buffer.concat([Buffer.from(gallery.seed_domain), Buffer.from(key, "hex")]));
    assert.equal(seed, seeds[i]);
    assert.deepEqual(gene(seed), gene(seed));
  }
  let rank = 0, hearts = 0;
  const counts = {};
  for (const hit of scan.hits) {
    assert.ok(Number.isInteger(hit.rank) && rank < hit.rank && hit.rank <= scan.n);
    rank = hit.rank;
    const g = gene(hit.seed);
    assert.deepEqual([g.rare, g.label, g.heart], [true, hit.label, hit.heart]);
    counts[g.label] = (counts[g.label] ?? 0) + 1;
    hearts += Number(g.heart);
  }
  assert.equal(hearts, 7);
  assert.deepEqual(counts, scan.counts);
});

function region(u, v) {
  const [x, y] = coordinates(u, v);
  return x < .8 ? (Math.abs(x - .4) < .25 ? 0 : 1) : y < .75 ? 2 : y < .95 ? 3 : 4;
}

test("the atlas prior, the daily sampling centers and the toroidal seams", () => {
  assert.equal(sha(tex.data), "1a274831b591e87e0267a3d2c24ec4bc3249bfd4436d63501ac15c27a782cce7");
  const area = [0, 0, 0, 0, 0], centers = [0, 0, 0, 0, 0];
  for (let y = 0; y < 1024; y++) {
    for (let x = 0; x < 1024; x++) area[region(x / 1024, y / 1024)]++;
    const t = y / 1024;
    for (const [a, b] of [[pigment(t, 0), pigment(t, 1)], [pigment(0, t), pigment(1, t)]]) {
      assert.ok(a.every((v, i) => Math.abs(v - b[i]) < .001));
    }
  }
  for (const [i, target] of [.50, .30, .15, .04, .01].entries()) {
    assert.ok(Math.abs(area[i] / 1024 ** 2 - target) < .0005);
  }
  for (const seed of daily) {
    const { u, v } = gene(seed);
    centers[region(u, v)]++;
  }
  assert.deepEqual(centers, [47, 29, 20, 2, 2]);
});

test("all identities have finite, periodic pupil radii and bounded pigment coordinates", () => {
  for (const seed of seeds) {
    const g = gene(seed);
    for (const x of Object.values(g)) if (typeof x === "number") assert.ok(Number.isFinite(x));
    assert.ok(g.u >= 0 && g.u < 1 && g.v >= 0 && g.v < 1 && g.s > 0 && g.s < .125);
    for (let i = 0; i < 256; i++) {
      const t = i * tau / 256, line = ray(g, t);
      assert.ok(line.edge > 0 && line.edge < 1);
      assert.ok(Math.abs(line.edge - radius(g, t + tau)) < 1e-10);
      for (const f of [0, .5, 1]) {
        const [u, v] = uv(g, line, f);
        // Before toroidal wrapping each component stays within one window radius.
        assert.ok(Math.abs(u - g.u) <= g.s + 1e-12 && Math.abs(v - g.v) <= g.s + 1e-12);
        const rgb = [];
        ink(tex, g, line, f, rgb);
        assert.equal(rgb.length, 3);
        assert.ok(rgb.every(Number.isFinite));
      }
    }
  }
});

const ellipse = { kind: "ellipse", cx: 1, cy: -2, rx: 3, ry: 4, fill: "#7EA0ff" };
const path = {
  kind: "bezier",
  start: [1, 0],
  segments: [
    { op: "line", to: [-1, 0] },
    { op: "quad", c1: [0, 1], to: [1.25, 0] },
    { op: "cubic", c1: [1, 1], c2: [0, 1], to: [1, 0] },
  ],
  fill: "#002312",
};
const spec = {
  id: "Ribbon-V1_2",
  instance_seed: "0123456789abcdef".repeat(4),
  layers: [{ z: 200, shapes: [ellipse, path], transform: { x: -600, y: 600, turn: 25, scale: .5 } }, {
    z: -100,
    shapes: [ellipse],
  }],
};
const fresh = () => structuredClone(spec);
const deny = (x) => assert.throws(() => mountSvg(x), { name: "TypeError", message: /^挂件格式错误/ });
test("closed paths, positions, neutral defaults and layer ordering", () => {
  assert.deepEqual(mountSvg(spec), [
    {
      z: 200,
      art:
        '<g transform="translate(-600 600) rotate(25) scale(0.5)" stroke="none"><ellipse cx="1" cy="-2" rx="3" ry="4" fill="#7EA0ff"/><path d="M1 0L-1 0Q0 1 1.25 0C1 1 0 1 1 0Z" fill="#002312"/></g>',
    },
    {
      z: -100,
      art:
        '<g transform="translate(0 0) rotate(0) scale(1)" stroke="none"><ellipse cx="1" cy="-2" rx="3" ry="4" fill="#7EA0ff"/></g>',
    },
  ]);
  assert.deepEqual(mountSvg(spec), mountSvg(Object.assign(Object.create(null), spec)));
});
test("per-layer offset streams are deterministic and independent", () => {
  const a = fresh();
  a.layers = Array.from(
    { length: 32 },
    () => ({ z: 0, shapes: [ellipse], jitter: { x: 30, y: 40, turn: 20, scale: .2 } }),
  );
  const old = fresh(), state = structuredClone(a);
  const rows = mountSvg(a);
  assert.deepEqual(a, state);
  assert.equal(new Set(rows.map((v) => v.art)).size, 32);
  assert.deepEqual(mountSvg(a), rows);
  const values = (art) =>
    art.match(/translate\(([^)]+)\) rotate\(([^)]+)\) scale\(([^)]+)\)/).slice(1).join(" ").split(" ")
      .map(Number);
  for (const { art } of rows) {
    const [x, y, t, s] = values(art);
    assert.ok(Math.abs(x) <= 30 && Math.abs(y) <= 40 && Math.abs(t) <= 20 && s >= .8 && s <= 1.2);
  }
  delete a.layers[0].jitter.x;
  a.layers[0].z = 50;
  a.layers[0].shapes = [path, path];
  const change = mountSvg(a);
  assert.deepEqual(change.slice(1), rows.slice(1));
  assert.deepEqual(values(change[0].art), [0, ...values(rows[0].art).slice(1)]);
  for (let j = 0; j < 64; j++) {
    const hex = state.instance_seed.split("");
    hex[j] = hex[j] === "0" ? "1" : "0";
    assert.notEqual(mountSvg({ ...state, instance_seed: hex.join("") })[0].art, rows[0].art);
  }
  assert.deepEqual(spec, old);
});
test("works for 100 shapes of 128 segments each, rejects over-budget arrays", () => {
  const item = { ...path, segments: Array(128).fill(path.segments[2]) };
  const a = fresh();
  a.layers = [{ z: 0, shapes: Array(100).fill(item) }];
  const result = mountSvg(a)[0].art;
  assert.equal(result.match(/<path /g).length, 100);
  assert.equal(result.match(/C1 1 0 1 1 0/g).length, 12800);
  item.segments.push(path.segments[0]);
  deny(a);
  for (
    const layers of [[], Array(33).fill(spec.layers[0]), [{ z: 0, shapes: [] }], [{
      z: 0,
      shapes: Array(257).fill(ellipse),
    }], Array(3).fill({ z: 0, shapes: Array(100).fill(ellipse) })]
  ) deny({ ...spec, layers });
});
test("rejects strings, unrecognized keys, malformed numbers and excess segments", () => {
  for (
    const bad of [
      undefined,
      null,
      false,
      3,
      "<svg/>",
      [],
      {},
      ...["", "9x", "constructor", "prototype", "a".repeat(49), "a\n", '"', "__proto__"].map((id) => ({
        ...spec,
        id,
      })),
      ...["", "a".repeat(65), "b".repeat(63), "C".repeat(64), "f".repeat(63) + "\n", "n".repeat(64), 1]
        .map((instance_seed) => ({ ...spec, instance_seed })),
    ]
  ) deny(bad);
  const root = () => fresh().layers[0];
  const badLayer = (delta) => deny({ ...spec, layers: [{ ...root(), ...delta }] });
  const badShape = (delta) => badLayer({ shapes: [delta] });
  for (
    const k of [
      "raw",
      "d",
      "path",
      "svg",
      "style",
      "stroke",
      "onclick",
      "mask",
      "href",
      "__proto__",
      "prototype",
      "constructor",
    ]
  ) {
    const p = { [k]: '<svg onload="x"/>' };
    deny({ ...spec, ...p });
    badLayer(p);
    badLayer({ transform: p });
    badLayer({ jitter: p });
    badShape({ ...ellipse, ...p });
    badShape({ ...path, ...p });
    badShape({ ...path, segments: [{ ...path.segments[0], ...p }] });
  }
  for (
    const v of [
      null,
      false,
      undefined,
      [],
      {},
      NaN,
      Infinity,
      -Infinity,
      "1",
      '1" onload="x',
      601,
      -601,
    ]
  ) {
    badLayer({ z: v });
    badLayer({ transform: { x: v } });
    badLayer({ jitter: { x: v } });
    badShape({ ...ellipse, cx: v });
    badShape({ ...ellipse, rx: v });
    badShape({ ...path, start: [0, v] });
  }
  for (
    const fill of ["red", "#ddd", "#000000FF", "#abcdef\n", '#ff5500" onclick="x', "url(#x)", null]
  ) badShape({ ...ellipse, fill });
  for (
    const delta of [{ kind: "svg" }, { cy: Infinity }, { start: [0, 0] }, { rx: 0 }, { ry: -1 }, {
      ry: 600.01,
    }]
  ) badShape({ ...ellipse, ...delta });
  for (const delta of [{ cx: 1 }, { start: "M1 1" }, { start: [0, 1, 2] }, { segments: [] }]) {
    badShape({ ...path, ...delta });
  }
  for (
    const step of [
      "Z",
      {},
      null,
      { op: "line", c1: [0, 0], to: [1, 1] },
      { op: "quad", to: [0, 0] },
      { op: "cubic", c1: [1, 2], to: [0, 0] },
      { op: "line", to: [1] },
      { op: "move", to: [1, 1] },
    ]
  ) badShape({ ...path, segments: [step] });
  for (const z of [-100.1, 200.1]) badLayer({ z });
  for (
    const transform of [null, undefined, [], { scale: 0 }, { scale: 9 }, { turn: 361 }, { turn: -361 }]
  ) badLayer({ transform });
  for (const jitter of [null, undefined, [], { scale: -.1 }, { scale: .51 }, { x: 61 }, { turn: 46 }]) {
    badLayer({ jitter });
  }
});
test("rejects hidden keys, sparse arrays, pollution, accessors without calling getters", () => {
  let touched = false;
  const a = fresh();
  for (
    const target of [
      a,
      a.layers,
      a.layers[0],
      a.layers[0].transform,
      a.layers[0].shapes,
      a.layers[0].shapes[1],
      a.layers[0].shapes[1].start,
    ]
  ) {
    Object.defineProperty(target, "constructor", { value: "x", configurable: true });
    deny(a);
    delete target.constructor;
    const sym = Symbol("bad");
    target[sym] = 0;
    deny(a);
    delete target[sym];
    const key = Object.keys(target)[0], prev = Object.getOwnPropertyDescriptor(target, key);
    Object.defineProperty(target, key, {
      get() {
        touched = true;
        return 1;
      },
      configurable: true,
    });
    deny(a);
    Object.defineProperty(target, key, prev);
  }
  assert.equal(touched, false);
  deny(JSON.parse(JSON.stringify(spec).replace('{"id"', '{"__proto__":{"tainted":1},"id"')));
  deny(Object.setPrototypeOf(fresh(), { tainted: true }));
  assert.equal({}.tainted, undefined);
  delete a.layers[1];
  deny(a);
  a.layers.extra = 3;
  deny(a);
});

test("lens targeting is a nonempty set of eye indices, with bounded opacity", () => {
  for (const eye_targets of [[], [0, 0], [2], [-1], [0, 1, 0], ["1"], [null], false, "0"]) {
    const item = fresh();
    item.layers[0].eye_targets = eye_targets;
    deny(item);
  }
  for (const opacity of [-.01, 1.01, "1", NaN, null]) {
    const item = fresh();
    item.layers[1].opacity = opacity;
    deny(item);
  }
  const item = fresh();
  const eyes = [0, 1];
  Object.defineProperty(eyes, 0, {
    get() {
      assert.fail("accessor read");
    },
  });
  item.layers[0].eye_targets = eyes;
  deny(item);
});

function iceLens(seed) {
  return {
    id: "IceLens",
    instance_seed: seed,
    layers: [
      {
        z: 56,
        eye_targets: [0, 1],
        opacity: .32,
        shapes: [
          { kind: "ellipse", cx: 0, cy: 0, rx: 160, ry: 160, fill: "#5477ee" },
        ],
      },
      {
        z: 57,
        eye_targets: [0, 1],
        opacity: .64,
        jitter: { y: 6 },
        shapes: [
          {
            kind: "bezier",
            fill: "#6ce4fa",
            start: [-125, 36],
            segments: [
              { op: "quad", c1: [0, 103], to: [125, 36] },
              { op: "line", to: [125, 110] },
              { op: "line", to: [-125, 110] },
            ],
          },
        ],
      },
    ],
  };
}

function checkOutfit(variant) {
  assert.ok(variant.assets.length > 0);
  for (const asset of variant.assets) {
    assert.match(asset.instance_seed, /^[a-f0-9]{64}$/);
    const mounted = mountSvg(asset);
    assert.equal(mounted.length, asset.layers.length);
    for (const { art } of mounted) {
      assert.match(art, /<(?:ellipse|path) /);
      assert.doesNotMatch(art, /NaN|Infinity|undefined|<script|\bon\w+=/);
    }
  }
}

function checkEyes(svg) {
  for (const side of [0, 1]) {
    const id = "optic" + side + "cap";
    const start = svg.indexOf('<clipPath id="' + id + '">');
    assert.ok(start >= 0);
    const eye = svg.slice(start, svg.indexOf("</g></g>", start));
    const [rim, inside] = eye.split('<g clip-path="url(#' + id + ')">');
    assert.match(rim, /<rect [^>]*rx="1" fill="rgb\(\d+,\d+,\d+\)"\/>$/);
    assert.doesNotMatch(eye, /#fff|white|rgb\(255,255,255\)|<circle|<ellipse|gradient/i);
    // Match both panels in full: no additional highlights or subpaths for pupils.
    assert.match(
      inside,
      /^<path fill="rgb\(\d+,\d+,\d+\)" d="M-1 [-.\d]+H1V[.\d]+H-1Z"\/><path fill="rgb\(\d+,\d+,\d+\)" d="M-1 [.\d]+ Q[-. \d]+ T1 [.\d]+V[.\d]+H-1Z"\/>$/,
    );
  }
}

function installGlobal(t, key, value) {
  const saved = Object.getOwnPropertyDescriptor(globalThis, key);
  Object.defineProperty(globalThis, key, { configurable: true, value });
  t.after(() => {
    if (saved) Object.defineProperty(globalThis, key, saved);
    else delete globalThis[key];
  });
}

function baseCanvas(width, getImageData) {
  return { width, height: width, getContext: () => ({ getImageData }) };
}

test("all 39 stock designs and 196 derived portraits and mascots mount, lenses round-trip", (t) => {
  installGlobal(
    t,
    "ImageData",
    class {
      constructor(width, height) {
        this.width = width;
        this.height = height;
        this.data = new Uint8ClampedArray(4 * width * height);
      }
    },
  );
  assert.equal(collection.length, 39);
  assert.equal(new Set(collection.map((row) => row.seed)).size, 39);
  for (const { seed } of collection) checkOutfit(outfit(seed));
  const ordinary = gene(daily[0]);
  const pose = { ...outfit(collection[0].seed), assets: [] };
  const outlines = new Set(), palettes = new Set();
  for (const seed of seeds) {
    const g = gene(seed);
    const frame = material(tex, g, 64);
    const base = baseCanvas(64, () => frame);
    const person = outfit(derive(seed, "portrait"));
    const mascot = outfit(derive(seed, "mascot"), true);
    checkOutfit(person);
    checkOutfit(mascot);
    const draw = (variant) => portraitSvg(base, g, variant, 128, false);
    // Hold the pose fixed and let the real material vary across all 196 keys.
    const eyes = draw(pose);
    const rgb = /rgb\(\d+,\d+,\d+\)/g;
    outlines.add(eyes.replace(rgb, "ink"));
    palettes.add(eyes.match(rgb).join(" "));
    for (const variant of [person, mascot]) {
      const plain = draw(variant);
      checkEyes(plain);
      // Fix the material and pose. Switching the analytic contour alone must
      // leave the entire SVG unchanged, even for the rarest heart silhouettes.
      assert.equal(plain, portraitSvg(base, ordinary, variant, 128, false));
      const lens = iceLens(derive(seed, "ice"));
      const wearing = { ...variant, assets: [...variant.assets, lens] };
      const on = draw(wearing);
      assert.notEqual(sha(on), sha(plain));
      for (const { art } of mountSvg(lens)) assert.equal(on.split(art).length - 1, 2);
      const restored = { ...wearing, assets: wearing.assets.filter((a) => a.id !== lens.id) };
      assert.equal(draw(restored), plain);
    }
  }
  assert.equal(outlines.size, 1);
  assert.equal(palettes.size, 196);
});

test("open assets compose by global z, then id and layer order, with one-eye clipping", () => {
  const g = gene(daily[0]);
  const base = baseCanvas(32, () => ({ data: new Uint8ClampedArray(32 * 32 * 4).fill(120) }));
  const variant = outfit(derive(g.seed, "portrait"));
  const draw = (assets) => portraitSvg(base, g, { ...variant, assets }, 34, true);
  const a = fresh(), b = fresh();
  b.id = "A_Custom";
  b.layers = [
    { z: 200, shapes: [{ ...ellipse, fill: "#ff0073" }], eye_targets: [1] },
    { z: 200, shapes: [{ ...ellipse, fill: "#33ff72" }] },
  ];
  const svg = draw([a, b]);
  assert.equal(draw([b, a]), svg);
  const [front, back] = mountSvg(a), [onlyRight, next] = mountSvg(b);
  const positions = [back.art, 'id="optic0cap"', 'id="optic1cap"', onlyRight.art, next.art, front.art]
    .map((mark) => svg.indexOf(mark));
  assert.ok(positions.every((pos, i) => pos >= 0 && (!i || pos > positions[i - 1])));
  assert.equal(svg.split(onlyRight.art).length, 2);
  assert.equal(svg.split('clip-path="url(#optic0cap)"').length, 2);
  assert.equal(svg.split('clip-path="url(#optic1cap)"').length, 3);
});

test("lit keeps near-silver pigments neutral in anime and OLED pixel passes", (t) => {
  // Capture the actual RGB pass before the canvas draws white reflections.
  let pixels;
  const ctx = {
    putImageData(image) {
      pixels = image.data;
    },
    translate() {},
    scale() {},
    beginPath() {},
    ellipse() {},
    fill() {},
    createRadialGradient: () => ({ addColorStop() {} }),
  };
  installGlobal(t, "document", { createElement: () => ({ getContext: () => ctx }) });
  for (const rgba of [[221, 224, 220, 255], [193, 195, 193, 255], [238, 238, 238, 255]]) {
    const data = new Uint8ClampedArray(64 * 64 * 4);
    for (let i = 0; i < data.length; i += 4) data.set(rgba, i);
    const base = baseCanvas(64, () => ({ data: data.slice() }));
    for (const style of [2, 3]) {
      pixels = undefined;
      lit(base, style, true);
      assert.equal(pixels.length, data.length);
      let brightest = 0, darkest = 255, green = 0;
      for (let i = 0; i < pixels.length; i += 4) {
        const red = pixels[i], value = pixels[i + 1], blue = pixels[i + 2];
        brightest = Math.max(brightest, value);
        darkest = Math.min(darkest, value);
        green = Math.max(green, value - Math.max(red, blue));
      }
      assert.ok(brightest > 180 && darkest < 80);
      assert.ok(green <= 8, "excess green = " + green);
    }
  }
});
