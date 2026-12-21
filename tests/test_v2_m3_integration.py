"""Ghost Bot v2 Milestone 3: independent zero-stub cross-slice E2E cold acceptance.

Integrates Slice M3A (``harness_avatar.iris``, ``harness_avatar.assets``),
Slice M3B (``harness_avatar.iris_projection`` + ``runtime/iris_projection_runtime.mjs``),
and Slice M3C (frozen ``packs/iris-studio-v1`` 196 seeds & 39 stock outfits) with zero
mocks or stubs, verifying byte-identical Python/Node projection across all 4 targets,
100% offline tamper rejection, reversible contact-lens & open-asset self-observation,
flat white-dot-free bean eyes decoupled from rare pupil contours, and neutral silver
rendering on ``hardware_round_oled``.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
import zlib

ROOT = Path(__file__).resolve().parent.parent
AVATAR_PKG = ROOT / "packages" / "avatar"
RUNTIME_MJS = AVATAR_PKG / "runtime" / "iris_projection_runtime.mjs"
PACK_DIR = AVATAR_PKG / "packs" / "iris-studio-v1"

if str(AVATAR_PKG) not in sys.path:
    sys.path.insert(0, str(AVATAR_PKG))

import harness_avatar  # noqa: E402
from harness_avatar import (  # noqa: E402
    ATLAS_ID,
    ATLAS_SPEC_SHA256,
    BLEND_MODES,
    IRIS_PROJECTION_SCHEMA,
    IRIS_SELF_OBS_SCHEMA,
    IRIS_TARGETS,
    MOUNT_STATE_SCHEMA,
    SKIN_MOUNT_SCHEMA,
    TRIG_LUT_SHA256,
    AssetError,
    AssetLedger,
    IrisSkin,
    LedgerConflict,
    MountSpec,
    ReferenceFrame3D,
    Sim3Transform,
    SkinMountState,
    UniqueDigitalAsset,
    atlas_spec_sha256,
    build_iris_self_observation,
    canonical_json,
    clear_mounts,
    create_contact_lens_asset,
    create_iris_skin,
    default_reference_frame,
    derive_iris_genome,
    eval_iris_sample,
    eval_pupil_radius,
    generate_keypair,
    hit_test_iris_projection,
    lut_cos,
    lut_sin,
    mint_asset,
    mount_asset,
    project_iris_embodiment,
    public_key_from_seed,
    render_iris_svg,
    transfer_asset,
    transform_mount,
    trig_lut_sha256,
    unmount_asset,
    validate_structured_geometry,
    verify_asset,
    verify_iris_skin,
)
from harness_avatar import assets as A  # noqa: E402
from harness_avatar import iris as I  # noqa: E402
from harness_avatar import iris_projection as P  # noqa: E402

_NODE_BRIDGE_SCRIPT = r"""
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const runtimePath = process.argv[1];
const mod = await import(pathToFileURL(runtimePath).href);
const embMod = await import(pathToFileURL(path.join(path.dirname(runtimePath), "embodiment_runtime.mjs")).href);
const req = JSON.parse(fs.readFileSync(0, "utf8"));

if (req.op === "constants") {
  process.stdout.write(JSON.stringify({
    ATLAS_ID: mod.ATLAS_ID,
    ATLAS_SPEC_SHA256: mod.ATLAS_SPEC_SHA256,
    TRIG_LUT_SHA256: mod.TRIG_LUT_SHA256,
    trig_lut_sha256: mod.trigLutSha256(),
    atlas_spec_sha256: mod.atlasSpecSha256(),
    BLEND_MODES: mod.BLEND_MODES,
    IRIS_TARGETS: mod.IRIS_TARGETS,
    SKIN_MOUNT_SCHEMA: mod.SKIN_MOUNT_SCHEMA,
  }));
} else if (req.op === "evaluate_cases") {
  const results = [];
  for (const item of req.cases) {
    const frame = mod.projectIrisEmbodiment(item.state, item.phys);
    const svg = mod.renderIrisSvg(frame);
    const hits = (item.pts || []).map(([x, y]) => mod.hitTestIrisProjection(frame, x, y));
    const obs = mod.buildIrisSelfObservation(item.state, item.phys, item.events || []);
    results.push({
      name: item.name,
      projection_hash: frame.projection_hash,
      canonical_frame: embMod.canonicalJson(frame),
      svg,
      hits,
      canonical_obs: embMod.canonicalJson(obs),
    });
  }
  process.stdout.write(JSON.stringify({ results }));
} else if (req.op === "expect_rejects") {
  const outcomes = [];
  for (const item of req.cases) {
    let rejected = false;
    let error = "";
    try {
      mod.projectIrisEmbodiment(item.state, item.phys ?? null);
    } catch (err) {
      rejected = true;
      error = String(err?.message || err);
    }
    outcomes.push({ name: item.name, rejected, error });
  }
  process.stdout.write(JSON.stringify({ outcomes }));
} else {
  throw new Error(`Unknown op: ${req.op}`);
}
"""

_NODE_PACK_INSPECT_SCRIPT = r"""
import { pathToFileURL } from "node:url";

const packDir = process.argv[1];
const seedsMod = await import(pathToFileURL(`${packDir}/look/seeds.mjs`).href);
const fieldMod = await import(pathToFileURL(`${packDir}/look/field.mjs`).href);
const portraitMod = await import(pathToFileURL(`${packDir}/look/portrait.mjs`).href);
const projMod = await import(pathToFileURL(`${packDir}/projection.mjs`).href);

const daily = seedsMod.default;
const scanHits = seedsMod.scan.hits;
const allSeeds = [
  ...daily.map((seed, i) => ({ tag: `#${String(i + 1).padStart(3, "0")}`, seed, rare_expected: false })),
  ...scanHits.map((hit) => ({ tag: `#R${hit.n}`, seed: hit.seed, rare_expected: true })),
];
const jsLabels = allSeeds.map((entry) => {
  const g = fieldMod.gene(entry.seed);
  return { tag: entry.tag, seed: entry.seed, label: g.label, rare: g.rare, heart: g.heart, drift: g.drift };
});

const outfits = portraitMod.collection.map((entry, idx) => {
  const variant = portraitMod.outfit(entry.seed);
  return {
    name: String(entry.title || entry.label || entry.name || `outfit-${idx}`),
    seed: entry.seed,
    assets: variant.assets,
  };
});

const seed001Portrait = portraitMod.derive(daily[0], "portrait");
const variant001 = portraitMod.outfit(seed001Portrait, false);
const plan001 = projMod.createPortraitPlan(seed001Portrait, false);

process.stdout.write(JSON.stringify({
  daily_count: daily.length,
  rare_count: scanHits.length,
  seeds: jsLabels,
  outfits,
  portrait_001: {
    seed: daily[0],
    outfit_seed: seed001Portrait,
    variant: {
      head: variant001.head,
      tilt: variant001.tilt,
      gap: variant001.gap,
      width: variant001.width,
      height: variant001.height,
    },
    plan: plan001,
  },
}));
"""


def _node_bin() -> str:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node binary is required for M3 cross-language E2E verification")
    return node


def _run_node_bridge(payload: dict) -> dict:
    proc = subprocess.run(
        [_node_bin(), "--input-type=module", "-e", _NODE_BRIDGE_SCRIPT, str(RUNTIME_MJS)],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Node bridge failed (exit {proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


def _load_frozen_pack_data() -> dict:
    proc = subprocess.run(
        [_node_bin(), "--input-type=module", "-e", _NODE_PACK_INSPECT_SCRIPT, str(PACK_DIR)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return json.loads(proc.stdout)


def _decode_png_rgba(b64: str) -> tuple[int, bytes]:
    data = base64.b64decode(b64)
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError("invalid PNG signature")
    pos = 8
    size = 0
    idat = bytearray()
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])
        if (zlib.crc32(kind + body) & 0xFFFFFFFF) != crc:
            raise AssertionError("PNG chunk CRC mismatch")
        if kind == b"IHDR":
            size = struct.unpack(">I", body[:4])[0]
        elif kind == b"IDAT":
            idat.extend(body)
        pos += 12 + length
    raw = zlib.decompress(bytes(idat))
    px = bytearray()
    stride = 4 * size + 1
    for row_idx in range(size):
        row = raw[row_idx * stride:(row_idx + 1) * stride]
        if row[0] != 0:
            raise AssertionError("unexpected PNG filter byte")
        px.extend(row[1:])
    return size, bytes(px)


def _deterministic_seed(tag: int) -> bytes:
    return hashlib.sha256(f"ghost-bot-v2:m3-cold-audit:key:{tag}".encode("utf-8")).digest()


def _make_crown_descriptor() -> dict:
    return {
        "recipe": {"recipe_id": "open_crown", "recipe_version": 1, "params": {"style": "clean"}},
        "layers": [
            {
                "z": 72,
                "opacity": 0.92,
                "transform": {"y": -68.0, "scale": 1.0},
                "jitter": {"x": 4.0, "turn": 3.0},
                "shapes": [
                    {
                        "kind": "bezier",
                        "fill": "#d4af37",
                        "start": [-42, 16],
                        "segments": [
                            {"op": "line", "to": [-30, -24]},
                            {"op": "quad", "c1": [-10, 4], "to": [0, -30]},
                            {"op": "quad", "c1": [10, 4], "to": [30, -24]},
                            {"op": "line", "to": [42, 16]},
                        ],
                    },
                    {"kind": "ellipse", "fill": "#f4d77e", "cx": 0, "cy": -28, "rx": 6, "ry": 6},
                ],
            }
        ],
    }


def _make_monocle_asset(creator_seed: bytes, *, asset_id: str = "AmberMonocle") -> UniqueDigitalAsset:
    descriptor = {
        "eye_targets": [1],
        "recipe": {"recipe_id": "contact_lens_single", "recipe_version": 1},
        "layers": [
            {
                "z": 58,
                "eye_targets": [1],
                "opacity": 0.45,
                "shapes": [{"kind": "ellipse", "fill": "#d4a448", "cx": 0, "cy": 0, "rx": 140, "ry": 140}],
            }
        ],
    }
    return mint_asset(creator_seed, asset_id=asset_id, descriptor=descriptor)


class Milestone3CrossSliceColdAcceptanceTests(unittest.TestCase):
    """Independent zero-stub cross-slice E2E acceptance suite for M3A + M3B + M3C."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.pack_data = _load_frozen_pack_data()

    def _assert_py_node_parity(self, cases: list[dict]) -> list[dict]:
        node_resp = _run_node_bridge({"op": "evaluate_cases", "cases": cases})
        node_results = node_resp["results"]
        self.assertEqual(len(node_results), len(cases))

        outputs: list[dict] = []
        for item, node_res in zip(cases, node_results):
            st = item["state"]
            phys = item["phys"]
            pts = item.get("pts", [])
            events = item.get("events", [])

            py_frame = project_iris_embodiment(st, phys)
            py_svg = render_iris_svg(py_frame)
            py_hits = [hit_test_iris_projection(py_frame, x, y) for x, y in pts]
            py_obs = build_iris_self_observation(st, phys, events)

            name = item["name"]
            self.assertEqual(py_frame["schema"], IRIS_PROJECTION_SCHEMA, name)
            self.assertEqual(py_obs["schema"], IRIS_SELF_OBS_SCHEMA, name)
            self.assertEqual(py_frame["projection_hash"], node_res["projection_hash"], f"hash drift: {name}")
            self.assertEqual(canonical_json(py_frame), node_res["canonical_frame"], f"frame drift: {name}")
            self.assertEqual(py_svg, node_res["svg"], f"SVG drift: {name}")
            self.assertEqual(py_hits, node_res["hits"], f"hit-test drift: {name}")
            self.assertEqual(canonical_json(py_obs), node_res["canonical_obs"], f"self-obs drift: {name}")

            root = ET.fromstring(py_svg)
            self.assertTrue(root.tag.endswith("svg"), name)
            low_svg = py_svg.lower()
            for banned in ("<script", "javascript:", "vbscript:", "foreignobject", "onload=", "onclick="):
                self.assertNotIn(banned, low_svg, f"unsafe SVG markup {banned!r} in {name}")

            outputs.append({"name": name, "frame": py_frame, "svg": py_svg, "hits": py_hits, "obs": py_obs})
        return outputs

    def test_01_shared_constants_exports_and_lut_contract_lock(self) -> None:
        manifest = json.loads((PACK_DIR / "manifest.json").read_text(encoding="utf-8"))
        node_const = _run_node_bridge({"op": "constants"})

        # Public top-level exports across M3A + M3B
        for sym in (
            "ATLAS_ID", "ATLAS_SPEC_SHA256", "TRIG_LUT_SHA256", "IRIS_TARGETS",
            "IrisSkin", "UniqueDigitalAsset", "SkinMountState", "AssetLedger",
            "create_iris_skin", "verify_iris_skin", "create_contact_lens_asset",
            "project_iris_embodiment", "render_iris_svg", "build_iris_self_observation",
        ):
            self.assertTrue(hasattr(harness_avatar, sym), f"missing top-level export {sym}")

        # Bit-exact constant lock across A, B (Py & Node), and C manifest
        self.assertEqual(I.ATLAS_ID, P.ATLAS_ID)
        self.assertEqual(I.ATLAS_ID, node_const["ATLAS_ID"])
        self.assertEqual(I.ATLAS_ID, manifest["atlas_id"])
        self.assertEqual(I.ATLAS_SPEC_SHA256, P.ATLAS_SPEC_SHA256)
        self.assertEqual(I.ATLAS_SPEC_SHA256, atlas_spec_sha256())
        self.assertEqual(I.ATLAS_SPEC_SHA256, node_const["ATLAS_SPEC_SHA256"])
        self.assertEqual(I.ATLAS_SPEC_SHA256, node_const["atlas_spec_sha256"])
        self.assertEqual(I.TRIG_LUT_SHA256, P.TRIG_LUT_SHA256)
        self.assertEqual(I.TRIG_LUT_SHA256, trig_lut_sha256())
        self.assertEqual(I.TRIG_LUT_SHA256, node_const["TRIG_LUT_SHA256"])
        self.assertEqual(I.TRIG_LUT_SHA256, node_const["trig_lut_sha256"])
        self.assertEqual(I.TRIG_LUT_SHA256, manifest["trig_lut_sha256"])
        self.assertEqual(A.MOUNT_STATE_SCHEMA, SKIN_MOUNT_SCHEMA)
        self.assertEqual(MOUNT_STATE_SCHEMA, node_const["SKIN_MOUNT_SCHEMA"])
        self.assertEqual(A.BLEND_MODES, P.BLEND_MODES)
        self.assertEqual(list(BLEND_MODES), node_const["BLEND_MODES"])

        # Shared trig LUT exact equality across M3A and M3B
        for k in range(0, 4096, 64):
            theta = (2.0 * math.pi * k) / 4096.0
            self.assertEqual(I.lut_sin(theta), P.lut_sin(theta))
            self.assertEqual(I.lut_cos(theta), P.lut_cos(theta))
            self.assertEqual(lut_sin(theta), I.lut_sin(theta))
            self.assertEqual(lut_cos(theta), I.lut_cos(theta))

        # M3A eval_pupil_radius matches M3B eval_iris_sample edge across angles
        skin = create_iris_skin(_deterministic_seed(1))
        genome_dict = skin.iris_genome.to_dict()
        for idx in range(12):
            theta = (2.0 * math.pi * idx) / 12.0
            sample = eval_iris_sample(genome_dict, theta, 0.5)
            radius_a = eval_pupil_radius(skin.iris_genome, theta)
            self.assertAlmostEqual(sample["edge"] / 1_000_000.0, radius_a, places=4)

    def test_02_signed_skin_contact_lens_and_extensions_4target_py_node_parity(self) -> None:
        owner_seed = _deterministic_seed(11)
        maker_seed = _deterministic_seed(12)
        owner_pub = public_key_from_seed(owner_seed).hex()

        # Skin with witness_ext populated (verifies cross-slice skin extension wiring)
        skin_witness = create_iris_skin(
            owner_seed,
            skeleton_3d=default_reference_frame(),
            witness_ext={"protocol": "offline-ed25519", "revision": 3},
        )
        self.assertTrue(verify_iris_skin(skin_witness))
        self.assertTrue(verify_iris_skin(skin_witness.to_dict()))

        # Skin with empty optical_frames=() (valid in M3A ReferenceFrame3D)
        empty_opt_skeleton = ReferenceFrame3D(
            frames=(("root", None, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0),),
            optical_frames=(),
        )
        skin_empty_opt = create_iris_skin(owner_seed, skeleton_3d=empty_opt_skeleton)
        self.assertTrue(verify_iris_skin(skin_empty_opt))

        # Mint lens and crown with maker_seed, transfer via AssetLedger to owner_pub
        ledger = AssetLedger()
        lens = create_contact_lens_asset(maker_seed, asset_id="IceLensM3")
        crown = mint_asset(maker_seed, asset_id="CrownM3", descriptor=_make_crown_descriptor())
        ledger.accept(lens)
        ledger.accept(crown)
        lens_owned = ledger.transfer("IceLensM3", maker_seed, owner_pub, nonce="m3-x1")
        crown_owned = ledger.transfer("CrownM3", maker_seed, owner_pub, nonce="m3-x2")
        self.assertTrue(verify_asset(lens_owned))
        self.assertTrue(verify_asset(crown_owned))

        bare_state = SkinMountState(skin=skin_witness)
        worn_state = mount_asset(bare_state, crown_owned, ledger=ledger)
        worn_state = mount_asset(worn_state, lens_owned, ledger=ledger)

        # Direct Python SkinMountState object must match .to_dict() identically
        direct_frame = project_iris_embodiment(worn_state, {"target": "projected_2d", "viewport_px": 34, "theme": "dark"})
        dict_frame = project_iris_embodiment(worn_state.to_dict(), {"target": "projected_2d", "viewport_px": 34, "theme": "dark"})
        self.assertEqual(direct_frame["projection_hash"], dict_frame["projection_hash"])

        cases: list[dict] = []
        for target in IRIS_TARGETS:
            for theme in ("light", "dark"):
                viewport = 34 if theme == "light" else 128
                cases.append(
                    {
                        "name": f"m3a-to-m3b-{target}-{theme}-{viewport}",
                        "state": worn_state.to_dict(),
                        "phys": {
                            "target": target,
                            "viewport_px": viewport,
                            "theme": theme,
                            "gaze_dx": 0.25,
                            "gaze_dy": -0.15,
                            "ambient_lux": 0.6,
                            "eye_index": 0,
                        },
                        "pts": [[0.0, 0.0], [-0.2735, 0.0], [0.2735, 0.0], [0.0, 0.4]],
                        "events": [
                            {"kind": "pointer_contact", "x": -0.2735, "y": 0.0, "timestamp": 100.0},
                        ],
                    }
                )
        cases.append(
            {
                "name": "m3a-empty-optical-frames-projected2d",
                "state": SkinMountState(skin=skin_empty_opt).to_dict(),
                "phys": {"target": "projected_2d", "viewport_px": 34, "theme": "light"},
                "pts": [[-0.2735, 0.0]],
            }
        )
        outputs = self._assert_py_node_parity(cases)
        self.assertEqual(len({o["frame"]["projection_hash"] for o in outputs}), len(cases))

        # Non-object witness_ext & legacy inline bound_asset_opt rejected fail-closed in BOTH Python and Node,
        # and witness_ext never perturbs projection_hash (opaque signed slot from M3A).
        bare_without_witness = copy.deepcopy(bare_state.to_dict())
        bare_without_witness["skin"].pop("witness_ext", None)
        self.assertEqual(
            project_iris_embodiment(bare_state.to_dict(), {"target": "iris_disc", "viewport_px": 34})["projection_hash"],
            project_iris_embodiment(bare_without_witness, {"target": "iris_disc", "viewport_px": 34})["projection_hash"],
        )
        bad_witness_list = copy.deepcopy(bare_state.to_dict())
        bad_witness_list["skin"]["witness_ext"] = [1, 2, 3]
        bad_inline_media = copy.deepcopy(bare_state.to_dict())
        bad_inline_media["skin"]["bound_asset_opt"] = {
            "card": {"mime": "image/png", "sha256": "ab" * 32, "inline": "legacy"},
        }
        reject_cases = [
            {"name": "witness-non-object", "state": bad_witness_list, "phys": {"target": "iris_disc", "viewport_px": 24}},
            {"name": "bound-asset-inline-rejected", "state": bad_inline_media, "phys": {"target": "iris_disc", "viewport_px": 24}},
        ]
        for rc in reject_cases:
            with self.assertRaises(ValueError, msg=rc["name"]):
                project_iris_embodiment(rc["state"], rc["phys"])
        node_rejects = _run_node_bridge({"op": "expect_rejects", "cases": reject_cases})["outcomes"]
        for item in node_rejects:
            self.assertTrue(item["rejected"], f"Node did not reject {item['name']}")

    def test_03_offline_verification_100pct_tamper_rejection(self) -> None:
        sk1, _ = generate_keypair()
        sk2, pk2 = generate_keypair()
        _, pk3 = generate_keypair()

        skin = create_iris_skin(
            sk1,
            bound_asset_opt={"card": {"mime": "image/png", "sha256": hashlib.sha256(b"png-bytes").hexdigest()}},
            witness_ext={"note": "v1"},
        )
        self.assertTrue(verify_iris_skin(skin))
        base_skin_dict = skin.to_dict()
        flipped_skin_sig = ("0" if base_skin_dict["signature_hex"][0] != "0" else "1") + base_skin_dict["signature_hex"][1:]
        flipped_skin_hash = ("0" if base_skin_dict["skin_hash"][0] != "0" else "1") + base_skin_dict["skin_hash"][1:]
        flipped_seed = ("0" if base_skin_dict["seed_hex"][0] != "0" else "1") + base_skin_dict["seed_hex"][1:]

        skin_tampers = [
            ("pubkey_hex", {**base_skin_dict, "pubkey_hex": pk2.hex()}),
            ("seed_hex", {**base_skin_dict, "seed_hex": flipped_seed}),
            ("signature_hex", {**base_skin_dict, "signature_hex": flipped_skin_sig}),
            ("skin_hash", {**base_skin_dict, "skin_hash": flipped_skin_hash}),
            ("iris_genome_core", {**base_skin_dict, "iris_genome": {**base_skin_dict["iris_genome"], "core": 0.45}}),
            ("witness_ext", {**base_skin_dict, "witness_ext": {"note": "v2"}}),
            ("bound_asset_sha", {**base_skin_dict, "bound_asset_opt": {"card": {"mime": "image/png", "sha256": "a" * 64}}}),
            ("skeleton_frame_x", {
                **base_skin_dict,
                "skeleton_3d": {
                    **base_skin_dict["skeleton_3d"],
                    "frames": [
                        base_skin_dict["skeleton_3d"]["frames"][0],
                        {**base_skin_dict["skeleton_3d"]["frames"][1], "x": -0.5},
                        base_skin_dict["skeleton_3d"]["frames"][2],
                    ],
                },
            }),
        ]
        for label, bad in skin_tampers:
            self.assertFalse(verify_iris_skin(bad), f"verify_iris_skin accepted tampered {label}")
            with self.assertRaises(ValueError, msg=f"IrisSkin.from_dict accepted tampered {label}"):
                IrisSkin.from_dict(bad)

        # Asset mint + transfer chain tamper rejection + ledger double-spend rejection
        payload_hash = hashlib.sha256(b"preview-payload").hexdigest()
        asset = mint_asset(sk1, asset_id="TamperAsset", descriptor=_make_crown_descriptor(), payloads={"thumb": payload_hash})
        handed = transfer_asset(asset, sk1, pk2.hex(), nonce="n-1")
        self.assertTrue(verify_asset(handed))
        base_asset = handed.to_dict()
        flipped_mint = ("0" if base_asset["mint_sig"][0] != "0" else "1") + base_asset["mint_sig"][1:]
        flipped_xfer = ("0" if base_asset["transfer_chain"][0]["sig"][0] != "0" else "1") + base_asset["transfer_chain"][0]["sig"][1:]

        asset_tampers = [
            ("asset_id", {**base_asset, "asset_id": "OtherAsset"}),
            ("creator_pubkey", {**base_asset, "creator_pubkey": pk2.hex()}),
            ("owner_pubkey", {**base_asset, "owner_pubkey": pk3.hex()}),
            ("instance_seed", {**base_asset, "instance_seed": "b" * 64}),
            ("content_hash", {**base_asset, "content_hash": "c" * 64}),
            ("mint_sig", {**base_asset, "mint_sig": flipped_mint}),
            ("payloads", {**base_asset, "payloads": {"thumb": "d" * 64}}),
            ("descriptor_fill", {
                **base_asset,
                "descriptor": {
                    **base_asset["descriptor"],
                    "layers": [
                        {
                            **base_asset["descriptor"]["layers"][0],
                            "shapes": [
                                {**base_asset["descriptor"]["layers"][0]["shapes"][0], "fill": "#000000"},
                                base_asset["descriptor"]["layers"][0]["shapes"][1],
                            ],
                        }
                    ],
                },
            }),
            ("transfer_sig", {
                **base_asset,
                "transfer_chain": [{**base_asset["transfer_chain"][0], "sig": flipped_xfer}],
            }),
            ("transfer_to_pubkey", {
                **base_asset,
                "transfer_chain": [{**base_asset["transfer_chain"][0], "to_pubkey": pk3.hex()}],
            }),
        ]
        for label, bad in asset_tampers:
            self.assertFalse(verify_asset(bad), f"verify_asset accepted tampered {label}")
            with self.assertRaises(AssetError, msg=f"UniqueDigitalAsset.from_dict accepted tampered {label}"):
                UniqueDigitalAsset.from_dict(bad)

        # Ledger double-spend rejection
        ledger = AssetLedger()
        ledger.accept(handed)
        forked = transfer_asset(asset, sk1, pk3.hex(), nonce="n-fork")
        with self.assertRaises(LedgerConflict):
            ledger.accept(forked)

    def test_04_reversible_lens_and_open_assets_invariance_and_self_obs_closure(self) -> None:
        sk = _deterministic_seed(21)
        skin = create_iris_skin(sk)
        ice_lens = create_contact_lens_asset(sk, asset_id="IceLensRev")
        monocle = _make_monocle_asset(sk, asset_id="RightMonocle")
        crown = mint_asset(sk, asset_id="CrownRev", descriptor=_make_crown_descriptor())

        bare = SkinMountState(skin=skin)
        with_crown = mount_asset(bare, crown)
        with_ice = mount_asset(with_crown, ice_lens)
        with_ice_moved = transform_mount(with_ice, "CrownRev", Sim3Transform(y=0.05, scale=1.05))
        with_mono = mount_asset(unmount_asset(with_ice_moved, "IceLensRev"), monocle)
        restored_unmount = unmount_asset(unmount_asset(with_mono, "RightMonocle"), "CrownRev")
        restored_clear = clear_mounts(with_ice_moved)

        # skin_hash and skin object NEVER change across any wear / transform / remove step
        for label, st in (
            ("bare", bare),
            ("with_crown", with_crown),
            ("with_ice", with_ice),
            ("with_ice_moved", with_ice_moved),
            ("with_mono", with_mono),
            ("restored_unmount", restored_unmount),
            ("restored_clear", restored_clear),
        ):
            self.assertEqual(st.skin_hash, bare.skin_hash, label)
            self.assertEqual(st.skin, bare.skin, label)

        # Self-observation + projection across projected_2d, iris_disc, hardware_round_oled
        phys_2d = {"target": "projected_2d", "viewport_px": 64, "theme": "dark"}
        eye_events = [
            {"kind": "pointer_contact", "x": -0.2735, "y": 0.0, "timestamp": 1.0},
            {"kind": "pointer_contact", "x": 0.2735, "y": 0.0, "timestamp": 2.0},
        ]
        cases = [
            {"name": "rev-bare-2d", "state": bare.to_dict(), "phys": phys_2d, "pts": [[-0.2735, 0.0], [0.2735, 0.0]], "events": eye_events},
            {"name": "rev-ice-2d", "state": with_ice.to_dict(), "phys": phys_2d, "pts": [[-0.2735, 0.0], [0.2735, 0.0]], "events": eye_events},
            {"name": "rev-mono-2d", "state": with_mono.to_dict(), "phys": phys_2d, "pts": [[-0.2735, 0.0], [0.2735, 0.0]], "events": eye_events},
            {"name": "rev-restored-unmount-2d", "state": restored_unmount.to_dict(), "phys": phys_2d, "pts": [[-0.2735, 0.0], [0.2735, 0.0]], "events": eye_events},
            {"name": "rev-restored-clear-2d", "state": restored_clear.to_dict(), "phys": phys_2d, "pts": [[-0.2735, 0.0], [0.2735, 0.0]], "events": eye_events},
            {"name": "rev-bare-disc", "state": bare.to_dict(), "phys": {"target": "iris_disc", "viewport_px": 34, "theme": "light", "eye_index": 1}},
            {"name": "rev-mono-disc-eye1", "state": with_mono.to_dict(), "phys": {"target": "iris_disc", "viewport_px": 34, "theme": "light", "eye_index": 1}},
            {"name": "rev-restored-disc", "state": restored_clear.to_dict(), "phys": {"target": "iris_disc", "viewport_px": 34, "theme": "light", "eye_index": 1}},
        ]
        by_name = {o["name"]: o for o in self._assert_py_node_parity(cases)}

        # Self-observation eye_targets / lens_eyes closure
        self.assertEqual(by_name["rev-bare-2d"]["obs"]["lens_eyes"], [])
        self.assertEqual(by_name["rev-ice-2d"]["obs"]["lens_eyes"], [0, 1])
        self.assertEqual(by_name["rev-mono-2d"]["obs"]["lens_eyes"], [1])
        self.assertEqual(by_name["rev-restored-unmount-2d"]["obs"]["lens_eyes"], [])
        self.assertEqual(by_name["rev-restored-clear-2d"]["obs"]["lens_eyes"], [])

        # Eye hit-test closure: monocle hits eye 1 as optical_asset while eye 0 remains bare eye
        self.assertEqual(by_name["rev-mono-2d"]["obs"]["recent_interactions"][0]["hit"]["part"], "eye")
        self.assertEqual(by_name["rev-mono-2d"]["obs"]["recent_interactions"][1]["hit"]["part"], "optical_asset")
        self.assertEqual(by_name["rev-mono-2d"]["obs"]["recent_interactions"][1]["hit"]["asset_id"], "RightMonocle")
        self.assertEqual(by_name["rev-ice-2d"]["obs"]["recent_interactions"][0]["hit"]["asset_id"], "IceLensRev")
        self.assertEqual(by_name["rev-ice-2d"]["obs"]["recent_interactions"][1]["hit"]["asset_id"], "IceLensRev")

        # Reversibility: wearing changes hash, removing restores exact base hash & SVG
        self.assertNotEqual(by_name["rev-ice-2d"]["frame"]["projection_hash"], by_name["rev-bare-2d"]["frame"]["projection_hash"])
        self.assertEqual(by_name["rev-restored-unmount-2d"]["frame"]["projection_hash"], by_name["rev-bare-2d"]["frame"]["projection_hash"])
        self.assertEqual(by_name["rev-restored-unmount-2d"]["svg"], by_name["rev-bare-2d"]["svg"])
        self.assertEqual(by_name["rev-restored-clear-2d"]["frame"]["projection_hash"], by_name["rev-bare-2d"]["frame"]["projection_hash"])
        self.assertEqual(by_name["rev-restored-clear-2d"]["svg"], by_name["rev-bare-2d"]["svg"])
        self.assertNotEqual(by_name["rev-mono-disc-eye1"]["frame"]["projection_hash"], by_name["rev-bare-disc"]["frame"]["projection_hash"])
        self.assertEqual(by_name["rev-restored-disc"]["frame"]["projection_hash"], by_name["rev-bare-disc"]["frame"]["projection_hash"])

    def test_05_bean_eye_decoupled_clean_and_silver_oled_zero_green_cast(self) -> None:
        by_tag = {row["tag"]: row for row in self.pack_data["seeds"]}
        regular_seed = by_tag["#001"]["seed"]
        pale_048_seed = by_tag["#048"]["seed"]
        heart_seed = next(row["seed"] for row in self.pack_data["seeds"] if row["heart"])
        off_axis_seed = max(self.pack_data["seeds"], key=lambda r: r["drift"])["seed"]

        g_regular = derive_iris_genome(regular_seed)
        g_heart = derive_iris_genome(heart_seed)
        g_off_axis = derive_iris_genome(off_axis_seed)
        g_pale_048 = derive_iris_genome(pale_048_seed)
        self.assertTrue(g_heart.heart)
        self.assertEqual(g_heart.label, "爱心")
        self.assertGreater(g_off_axis["drift"], 0.2)

        def _state_for_genome(g_dict: dict, tag_hex: str) -> dict:
            return {
                "schema": SKIN_MOUNT_SCHEMA,
                "skin": {
                    "schema": I.SKIN_SCHEMA,
                    "pubkey_hex": tag_hex,
                    "seed_hex": g_dict.get("seed_hex", regular_seed),
                    "iris_genome": g_dict,
                    "skeleton_3d": default_reference_frame().to_dict(),
                    "bound_asset_opt": None,
                    "skin_hash": tag_hex,
                },
                "mounts": [],
            }

        # 5a. Bean eyes on projected_2d: clean flat classic ellipse, zero white dot, decoupled from rare pupil shape
        bean_cases: list[dict] = []
        for size in (24, 34, 128):
            for theme in ("light", "dark"):
                for label, g_obj in (("regular", g_regular), ("heart", g_heart), ("off_axis", g_off_axis)):
                    bean_cases.append(
                        {
                            "name": f"bean-{label}-{theme}-{size}",
                            "state": _state_for_genome(g_obj.to_dict(), hashlib.sha256(label.encode()).hexdigest()),
                            "phys": {"target": "projected_2d", "viewport_px": size, "theme": theme},
                        }
                    )

        # Swap ONLY contour keys of heart onto regular pigment -> projected_2d bean eye must stay identical
        hybrid = g_regular.to_dict()
        for key in I.CONTOUR_KEYS:
            hybrid[key] = g_heart.to_dict()[key]
        hybrid["rare"], hybrid["heart"], hybrid["label"] = True, True, "爱心"
        ref_hash = hashlib.sha256(b"regular").hexdigest()
        bean_cases.append(
            {
                "name": "bean-hybrid-heart-contour-regular-pigment-dark-128",
                "state": _state_for_genome(hybrid, ref_hash),
                "phys": {"target": "projected_2d", "viewport_px": 128, "theme": "dark"},
            }
        )

        bean_out = {o["name"]: o for o in self._assert_py_node_parity(bean_cases)}
        for size in (24, 34, 128):
            for theme in ("light", "dark"):
                geometries = set()
                for label in ("regular", "heart", "off_axis"):
                    entry = bean_out[f"bean-{label}-{theme}-{size}"]
                    for eye in entry["frame"]["eyes"]:
                        bean = eye["bean"]
                        geometries.add((bean["aspect"], bean["inset"]))
                        for tone_key in ("rim", "upper", "lower"):
                            self.assertNotEqual(bean[tone_key], "#ffffff")
                    body = entry["svg"][entry["svg"].index('<g transform="translate'):]
                    self.assertNotIn("#ffffff", body.lower())
                    self.assertNotIn("<circle", body.lower())
                    self.assertNotIn("<image", body.lower())
                self.assertEqual(len(geometries), 1, f"bean geometry drifted at {theme}/{size}")

        # Verify pure geometric decoupling: replacing hex pigment fills yields 100% identical bean
        # capsule SVG geometry across regular, heart, off-axis, and hybrid (zero pupil-shape leak).
        def _strip_bean_colors_and_ids(svg: str) -> str:
            body = svg[svg.index('<g transform="translate'):]
            import re as _re
            body = _re.sub(r"ig[0-9a-f]{12}", "igHASH", body)
            return _re.sub(r"#[0-9a-f]{6}", "#HEX", body)

        reg_128 = bean_out["bean-regular-dark-128"]
        heart_128 = bean_out["bean-heart-dark-128"]
        off_128 = bean_out["bean-off_axis-dark-128"]
        hyb_128 = bean_out["bean-hybrid-heart-contour-regular-pigment-dark-128"]
        expected_outline = _strip_bean_colors_and_ids(reg_128["svg"])
        self.assertEqual(_strip_bean_colors_and_ids(heart_128["svg"]), expected_outline)
        self.assertEqual(_strip_bean_colors_and_ids(off_128["svg"]), expected_outline)
        self.assertEqual(_strip_bean_colors_and_ids(hyb_128["svg"]), expected_outline)

        # 5b. Pale silver (#048 + pure silver probe) on hardware_round_oled: zero bright-green cast
        pure_silver_dict = g_pale_048.to_dict()
        pure_silver_dict.update({"longitude": 0.5625, "u": 0.5625, "v": 0.7578125, "span": 0.004, "s": 0.004, "drift": 0.0})
        silver_cases = [
            {
                "name": "oled-pale-048",
                "state": _state_for_genome(g_pale_048.to_dict(), hashlib.sha256(b"048").hexdigest()),
                "phys": {"target": "hardware_round_oled", "viewport_px": 96, "theme": "dark"},
            },
            {
                "name": "disc-pale-048",
                "state": _state_for_genome(g_pale_048.to_dict(), hashlib.sha256(b"048").hexdigest()),
                "phys": {"target": "iris_disc", "viewport_px": 96, "theme": "dark"},
            },
            {
                "name": "oled-pure-silver",
                "state": _state_for_genome(pure_silver_dict, hashlib.sha256(b"silver").hexdigest()),
                "phys": {"target": "hardware_round_oled", "viewport_px": 96, "theme": "dark"},
            },
            {
                "name": "disc-pure-silver",
                "state": _state_for_genome(pure_silver_dict, hashlib.sha256(b"silver").hexdigest()),
                "phys": {"target": "iris_disc", "viewport_px": 96, "theme": "dark"},
            },
        ]
        silver_out = {o["name"]: o for o in self._assert_py_node_parity(silver_cases)}
        for name in ("pale-048", "pure-silver"):
            n_lit, lit_px = _decode_png_rgba(silver_out[f"oled-{name}"]["frame"]["eyes"][0]["gem"]["png_base64"])
            n_base, base_px = _decode_png_rgba(silver_out[f"disc-{name}"]["frame"]["eyes"][0]["gem"]["png_base64"])
            self.assertEqual((n_lit, n_base), (96, 96))
            max_green_excess = -255
            opaque = 0
            for idx in range(0, len(lit_px), 4):
                if base_px[idx + 3] < 255:
                    continue
                opaque += 1
                r, g, b = lit_px[idx], lit_px[idx + 1], lit_px[idx + 2]
                max_green_excess = max(max_green_excess, g - max(r, b))
            self.assertGreater(opaque, 4000)
            self.assertLessEqual(max_green_excess, 2, f"{name} OLED green excess={max_green_excess}")

    def test_06_frozen_iris_studio_v1_196_seeds_and_39_stock_outfits(self) -> None:
        self.assertEqual(self.pack_data["daily_count"], 100)
        self.assertEqual(self.pack_data["rare_count"], 96)
        seeds = self.pack_data["seeds"]
        self.assertEqual(len(seeds), 196)

        # Every single one of the 196 frozen seeds matches M3A derive_iris_genome labels 100%
        rare_count = 0
        heart_count = 0
        for row in seeds:
            g = derive_iris_genome(row["seed"])
            self.assertEqual(g.label, row["label"], f"label mismatch on {row['tag']}")
            self.assertEqual(g.rare, row["rare"], f"rare mismatch on {row['tag']}")
            self.assertEqual(g.heart, row["heart"], f"heart mismatch on {row['tag']}")
            if g.rare:
                rare_count += 1
            if g.heart:
                heart_count += 1
        self.assertEqual(rare_count, 96)
        self.assertEqual(heart_count, 7)

        # All 39 stock outfits pass M3A structured-geometry validation + mint + verify
        outfits = self.pack_data["outfits"]
        self.assertEqual(len(outfits), 39)
        maker = _deterministic_seed(99)
        total_assets = 0
        sample_mounted_cases: list[dict] = []
        skin = create_iris_skin(maker)
        ice_lens = create_contact_lens_asset(maker, asset_id="IceLensPack")

        for idx, entry in enumerate(outfits):
            self.assertGreater(len(entry["assets"]), 0, entry["name"])
            state = SkinMountState(skin=skin)
            for asset_idx, raw_asset in enumerate(entry["assets"]):
                descriptor = {"layers": raw_asset["layers"]}
                clean = validate_structured_geometry(descriptor)
                self.assertGreater(len(clean["layers"]), 0)
                minted = mint_asset(
                    maker,
                    asset_id=f"Pack{idx:02d}_{asset_idx:02d}_{raw_asset['id']}",
                    descriptor=descriptor,
                    instance_seed=raw_asset["instance_seed"],
                )
                self.assertTrue(verify_asset(minted))
                total_assets += 1
                if idx in (0, 19, 38):
                    state = mount_asset(state, minted)
            if idx in (0, 19, 38):
                state = mount_asset(state, ice_lens)
                sample_mounted_cases.append(
                    {
                        "name": f"stock-outfit-{idx}-{entry['name']}",
                        "state": state.to_dict(),
                        "phys": {"target": "projected_2d", "viewport_px": 34, "theme": "dark"},
                        "pts": [[-0.2735, 0.0], [0.2735, 0.0]],
                    }
                )

        self.assertGreaterEqual(total_assets, 200)
        outputs = self._assert_py_node_parity(sample_mounted_cases)
        for out in outputs:
            self.assertEqual(out["obs"]["lens_eyes"], [0, 1])

    def test_07_real_128px_001_eye_alignment_and_depth_below_bangs(self) -> None:
        # Cold-audit M3C createPortraitPlan (#001) fed end-to-end through M3A signed skin/assets
        # and M3B Python+Node projected_2d at 128px: eye center <= 0.05px, width ~7.45px, z == 55 below bangs.
        p001 = self.pack_data["portrait_001"]
        plan = p001["plan"]
        v = p001["variant"]
        sk = _deterministic_seed(101)

        skeleton = ReferenceFrame3D.from_dict(plan["skeleton_3d"])
        self.assertEqual(skeleton.optical_frames, ("optic_0", "optic_1"))
        skin = create_iris_skin(sk, skeleton_3d=skeleton)
        self.assertTrue(verify_iris_skin(skin))

        state = SkinMountState(skin=skin)
        for raw_asset, raw_mount in zip(plan["assets"], plan["mounts"]):
            minted = mint_asset(
                sk,
                asset_id=raw_asset["asset_id"],
                descriptor=raw_asset["descriptor"],
                instance_seed=raw_asset["instance_seed"],
            )
            self.assertTrue(verify_asset(minted))
            state = mount_asset(state, minted, MountSpec.from_dict(raw_mount))

        # Project at 128px in both Python and Node and verify byte-identical output
        cases = [
            {
                "name": "portrait-001-128-light",
                "state": state.to_dict(),
                "phys": {"target": "projected_2d", "viewport_px": 128, "theme": "light"},
            },
            {
                "name": "portrait-001-128-dark",
                "state": state.to_dict(),
                "phys": {"target": "projected_2d", "viewport_px": 128, "theme": "dark"},
            },
        ]
        outputs = self._assert_py_node_parity(cases)
        frame = outputs[0]["frame"]

        # Extract the two projected eye layers and verify exact pixel centers, widths, and z == 55
        eye_layers = {layer["eye_index"]: layer for layer in frame["layers"] if layer["kind"] == "eye"}
        self.assertEqual(sorted(eye_layers), [0, 1])

        hx, hy, sx, sy = v["head"]
        tilt_rad = math.radians(v["tilt"])
        expected_w_px = (0.18 * v["width"] * sx + 0.82 * v["height"] * sy / 2.75) * 128.0 / 300.0
        for eye_idx in (0, 1):
            layer = eye_layers[eye_idx]
            self.assertEqual(layer["z"], 55 * 10000, f"eye {eye_idx} z must stay 55.0 (below bangs)")
            a, b, c, d, e, f_val = [val / 10000.0 for val in layer["matrix"]]
            # Canvas units [-200, 200] map to viewport pixels [0, 128]: px = (e + 200) * 128 / 400
            cx_px = (e + 200.0) * 128.0 / 400.0
            cy_px = (f_val + 200.0) * 128.0 / 400.0
            # Eye capsule spans x in [-1, 1] in eye-local units, so full width in pixels = 2 * hypot(a, b) * 128 / 400
            width_px = 2.0 * math.hypot(a, b) * 128.0 / 400.0

            dx = (eye_idx - 0.5) * v["gap"] * sx
            exp_cx = (hx + dx * math.cos(tilt_rad)) * 128.0 / 300.0
            exp_cy = (hy + dx * math.sin(tilt_rad)) * 128.0 / 300.0
            self.assertLessEqual(math.hypot(cx_px - exp_cx, cy_px - exp_cy), 0.05, f"eye {eye_idx} center drifted")
            self.assertLessEqual(abs(width_px - expected_w_px), 0.02, f"eye {eye_idx} width drifted")
            if eye_idx == 0:
                self.assertLessEqual(math.hypot(cx_px - 34.49, cy_px - 76.88), 0.05)
                self.assertLessEqual(abs(width_px - 7.45), 0.02)

        # Verify front bangs / foreground hair layers (z > 55) strictly draw AFTER both eyes
        last_eye_pos = max(idx for idx, layer in enumerate(frame["layers"]) if layer["kind"] == "eye")
        over_eye_assets = [
            (idx, layer["asset_id"], layer["z"])
            for idx, layer in enumerate(frame["layers"])
            if layer["kind"] == "asset" and layer["z"] > 55 * 10000
        ]
        self.assertGreater(len(over_eye_assets), 0, "portrait #001 must have foreground layers above z=55")
        for idx, asset_id, z_val in over_eye_assets:
            self.assertGreater(idx, last_eye_pos, f"foreground asset {asset_id} (z={z_val}) must render above eyes")

    def test_08_right_eye_ice_lens_clip_hit_test_boundary_py_node_parity(self) -> None:
        # Cross-slice regression for #644/#649: M3A default skeleton + M3A create_contact_lens_asset(eye_targets=(1,))
        # projected at 128px on projected_2d must restrict lens hits strictly to the inset clip capsule in both
        # Python and Node: x=0.30 -> IceLens, x=0.33 -> eye 1 rim, x=0.35 -> None, x=-0.33 -> bare eye 0.
        sk = _deterministic_seed(102)
        skin = create_iris_skin(sk)
        lens = create_contact_lens_asset(sk, asset_id="IceLens", eye_targets=(1,))
        state = mount_asset(SkinMountState(skin=skin), lens)

        probes = [(0.30, 0.0), (0.33, 0.0), (0.35, 0.0), (-0.33, 0.0)]
        events = [
            {"kind": "pointer_contact", "x": x, "y": y, "timestamp": float(i + 1)}
            for i, (x, y) in enumerate(probes)
        ]
        outputs = self._assert_py_node_parity(
            [
                {
                    "name": "lens-clip-boundary-128-light",
                    "state": state.to_dict(),
                    "phys": {"target": "projected_2d", "viewport_px": 128, "theme": "light"},
                    "pts": probes,
                    "events": events,
                },
                {
                    "name": "lens-clip-boundary-128-dark",
                    "state": state.to_dict(),
                    "phys": {"target": "projected_2d", "viewport_px": 128, "theme": "dark"},
                    "pts": probes,
                    "events": events,
                },
            ]
        )
        for out in outputs:
            hits = out["hits"]
            self.assertEqual(
                [h and (h["part"], h["asset_id"], h["eye_index"]) for h in hits],
                [
                    ("optical_asset", "IceLens", 1),
                    ("eye", None, 1),
                    None,
                    ("eye", None, 0),
                ],
                out["name"],
            )
            obs = out["obs"]
            self.assertEqual(obs["lens_eyes"], [1])
            self.assertEqual(
                [item["hit"] and (item["hit"]["part"], item["hit"]["asset_id"], item["hit"]["eye_index"]) for item in obs["recent_interactions"]],
                [
                    ("optical_asset", "IceLens", 1),
                    ("eye", None, 1),
                    None,
                    ("eye", None, 0),
                ],
                out["name"],
            )

    def test_09_cross_outfit_same_asset_id_coexistence_via_uid(self) -> None:
        # Cross-slice regression for #645/#657: multiple frozen M3C outfits sharing raw part IDs
        # must coexist cleanly in ONE M3A AssetLedger keyed by asset.uid, require uid disambiguation
        # on ambiguous names, and mount + project identically across Python and Node.
        outfits = self.pack_data["outfits"]
        by_id: dict[str, list[tuple[int, dict]]] = {}
        for idx, entry in enumerate(outfits):
            for raw_asset in entry["assets"]:
                by_id.setdefault(raw_asset["id"], []).append((idx, raw_asset))
        shared_id, entries = next((aid, items) for aid, items in by_id.items() if len(items) >= 2)
        (_, raw_a), (_, raw_b) = entries[0], entries[1]

        sk1 = _deterministic_seed(111)
        sk2 = _deterministic_seed(112)
        skin1 = create_iris_skin(sk1)
        skin2 = create_iris_skin(sk2)

        asset_a = mint_asset(
            sk1,
            asset_id=shared_id,
            descriptor={"layers": raw_a["layers"]},
            instance_seed=raw_a["instance_seed"],
        )
        asset_b = mint_asset(
            sk2,
            asset_id=shared_id,
            descriptor={"layers": raw_b["layers"]},
            instance_seed=raw_b["instance_seed"],
        )
        self.assertEqual(asset_a.asset_id, asset_b.asset_id)
        self.assertNotEqual(asset_a.uid, asset_b.uid)

        ledger = AssetLedger()
        ledger.accept(asset_a)
        ledger.accept(asset_b)
        self.assertEqual(len(ledger), 2)
        self.assertEqual(len(ledger.named(shared_id)), 2)
        self.assertEqual(ledger.get(asset_a.uid), asset_a)
        self.assertEqual(ledger.get(asset_b.uid), asset_b)
        with self.assertRaises(AssetError):
            ledger.get(shared_id)

        state1 = mount_asset(SkinMountState(skin=skin1), asset_a, ledger=ledger)
        state2 = mount_asset(SkinMountState(skin=skin2), asset_b, ledger=ledger)
        outputs = self._assert_py_node_parity(
            [
                {
                    "name": "uid-coexist-skin1",
                    "state": state1.to_dict(),
                    "phys": {"target": "projected_2d", "viewport_px": 34, "theme": "dark"},
                },
                {
                    "name": "uid-coexist-skin2",
                    "state": state2.to_dict(),
                    "phys": {"target": "projected_2d", "viewport_px": 34, "theme": "dark"},
                },
            ]
        )
        self.assertNotEqual(outputs[0]["frame"]["projection_hash"], outputs[1]["frame"]["projection_hash"])


if __name__ == "__main__":
    unittest.main()
