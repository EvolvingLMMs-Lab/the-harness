"""Milestone 3B: cross-language natural-prior iris and open-geometry multi-target projection.

Python <-> Node parity runs ``runtime/iris_projection_runtime.mjs`` in a node subprocess over the same
cases (a fixed matrix plus >= 1000 random seeds) and compares projection hashes, SVG bytes, hit tests
and self-observation hashes; it is skipped only when no node binary is available.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from harness_avatar import iris_projection as P  # noqa: E402
from harness_avatar.projection import canonical_json  # noqa: E402

RUNTIME = PACKAGE_ROOT / "runtime" / "iris_projection_runtime.mjs"
SOURCE = PACKAGE_ROOT / "harness_avatar" / "iris_projection.py"
NODE = shutil.which("node")
ATLAS_SPEC_SHA256 = "ccef2b4eb61f478448fe5321af908127933727f8cee98bc6e34ed6c34dba7eb3"
SIZES = (24, 34, 128, 256)
THEMES = ("light", "dark")
H = lambda c: c * 32  # noqa: E731

# Genomes from the frozen gene() (field.mjs @ b44baed90909) for gallery seeds: everyday 001 / 008 / 043,
# an off-axis drift, two hearts, a five-point star, a two-lobe, the palest daily iris and a silver probe.
GENOMES = json.loads(
    '[{"tilt":-0.09135498046875,"core":0.28625475311279297,"aspect":0.9746546041871488,"lift":0.00403699309850088,"slant":0.00022681116274439147,"inward":0.015010419495860308,"outward":0.006474066191504238,"neck":2.686859130859375,"lip":6.19378662109375,"foot":4.7555908203125,"a3":1.3478418066556428,"b3":0.0035077887548306225,"a4":2.66188809907818,"b4":0.005548380187778913,"a5":0.8686645580398658,"b5":0.003672421761164247,"a6":1.0129546259003588,"b6":0.008846684791432568,"warp":-0.08414985656738282,"edge":0.7676172637939453,"longitude":0.7702178955078125,"v":0.946136474609375,"turn":3.517034451424804,"span":0.04408633422851563,"phase":1.3477938697560214,"curl":-0.025960693359375002,"haze":0.5648956298828125,"grain":0.5752716064453125,"cut":0.3140716552734375,"mist":0.15185546875,"mineral":0.3992156982421875,"growth":0.702850341796875,"stain":0.986114501953125,"salt":1819550564,"bloom":0.13824462890625,"rare":false,"heart":false,"label":"圆椭圆","m":0.03849527573058902,"u":0.7702178955078125,"s":0.04408637282909386,"drift":6.344694789631102e-07},{"tilt":-0.04202880859375,"core":0.3031901779174805,"aspect":0.9312115098024869,"lift":0.025287840093736087,"slant":-0.008118405517117856,"inward":0.1091785355673442,"outward":0.05407028501445281,"neck":1.552301025390625,"lip":9.01715087890625,"foot":2.3533935546875,"a3":2.3163589266069398,"b3":0.0030858275935482264,"a4":1.1270444469993535,"b4":0.004981208400615763,"a5":3.950431960902119,"b5":0.0031492143659350305,"a6":3.3775860104260746,"b6":0.0057042203063000715,"warp":0.04601127624511719,"edge":1.0012187957763672,"longitude":0.94537353515625,"v":0.107513427734375,"turn":4.959743382431249,"span":0.042381561279296875,"phase":2.316310989707318,"curl":-0.10901519775390625,"haze":0.029754638671875,"grain":0.20184326171875,"cut":0.81109619140625,"mist":0.9269561767578125,"mineral":0.75213623046875,"growth":0.2301177978515625,"stain":0.2354278564453125,"salt":770416884,"bloom":0.62872314453125,"rare":false,"heart":false,"label":"圆椭圆","m":0.08698070081174464,"u":0.94537353515625,"s":0.042381976524880294,"drift":7.099846905089343e-06},{"tilt":-0.01032958984375,"core":0.31805330657958986,"aspect":1.0168692119959246,"lift":0.004593259615438702,"slant":0.0008867928173798872,"inward":0.012814207957401269,"outward":0.007492113467519261,"neck":1.586541748046875,"lip":5.48638916015625,"foot":2.2188720703125,"a3":2.9387716312915386,"b3":0.0037877557532765165,"a4":1.0983781810257405,"b4":0.005335838219766812,"a5":4.230383454691248,"b5":0.004043940394982464,"a6":5.452870268836861,"b6":0.006082563458982372,"warp":-0.09252845764160156,"edge":0.821906509399414,"longitude":0.0976409912109375,"v":0.7869110107421875,"turn":2.6615525407808303,"span":0.046769317626953126,"phase":2.9387236943919173,"curl":-0.11056640625000001,"haze":0.7882080078125,"grain":0.9733734130859375,"cut":0.4295806884765625,"mist":0.504730224609375,"mineral":0.310791015625,"growth":0.244384765625,"stain":0.193389892578125,"salt":750824540,"bloom":0.67327880859375,"rare":false,"heart":false,"label":"圆椭圆","m":0.03528585141225361,"u":0.0976409912109375,"s":0.046769345640356855,"drift":4.340360079730414e-07},{"tilt":0.07791259765625,"core":0.323102897644043,"aspect":0.952823316315784,"lift":0.003755227540861901,"slant":-0.0010751214554943682,"inward":0.01691557651388268,"outward":0.008076055621305492,"neck":3.246649169921875,"lip":7.09613037109375,"foot":2.2729736328125,"a3":4.6714029312083705,"b3":0.0033737791321133623,"a4":5.251727038025357,"b4":0.00553869201598147,"a5":1.6972059310965977,"b5":0.0030509086823904703,"a6":6.1579261884687995,"b6":0.0058140070032583,"warp":-0.0018134307861328125,"edge":0.965855484008789,"longitude":0.485107421875,"v":0.4609832763671875,"turn":2.9137965065887754,"span":0.023341934204101564,"phase":4.671354994308749,"curl":0.11418243408203126,"haze":0.1454315185546875,"grain":0.3574981689453125,"cut":0.7358551025390625,"mist":0.643096923828125,"mineral":0.5120086669921875,"growth":0.93609619140625,"stain":0.210296630859375,"salt":3589883174,"bloom":0.270111083984375,"rare":false,"heart":false,"label":"圆椭圆","m":0.03162829223975202,"u":0.485107421875,"s":0.04736295318096024,"drift":0.7457194994328572},{"tilt":-0.11779052734375,"core":0.32314203643798833,"aspect":1.1874148059994192,"lift":0.2733001003332188,"slant":-0.06786905862416366,"inward":1.346058301972937,"outward":0.42397980815869213,"neck":3.165826416015625,"lip":8.01995849609375,"foot":2.1255126953125,"a3":0.8287810575548391,"b3":0.0036588232692287134,"a4":4.466137127029423,"b4":0.0036514625437855763,"a5":3.4980035022750977,"b5":0.0034061468349248086,"a6":6.163390995025642,"b6":0.006127414160819674,"warp":0.08877113342285156,"edge":0.7559131622314453,"longitude":0.9271697998046875,"v":0.8818511962890625,"turn":0.7709212197117775,"span":0.031074905395507814,"phase":0.8287331206552176,"curl":0.07167205810546876,"haze":0.1475372314453125,"grain":0.9064483642578125,"cut":0.2891693115234375,"mist":0.363433837890625,"mineral":0.6274871826171875,"growth":0.9024200439453125,"stain":0.164215087890625,"salt":3052899973,"bloom":0.5567169189453125,"rare":true,"heart":true,"label":"爱心","m":0.949190488072191,"u":0.9271697998046875,"s":0.03107492736825923,"drift":5.123839777792072e-07},{"tilt":-0.08808837890625,"core":0.32173166656494145,"aspect":1.1231138776522192,"lift":0.2673841972255772,"slant":0.05701323663140705,"inward":1.1765593709531517,"outward":0.43943221423920653,"neck":2.103924560546875,"lip":9.93853759765625,"foot":3.7511474609375,"a3":1.4119813783491113,"b3":0.003875755846122261,"a4":4.5244283969690775,"b4":0.004463530177145682,"a5":5.39064817312825,"b5":0.004897536783224819,"a6":5.966466211380823,"b6":0.004764177968743661,"warp":0.09463615417480468,"edge":0.7515384674072265,"longitude":0.57318115234375,"v":0.7485198974609375,"turn":5.6730444487980725,"span":0.04301351928710938,"phase":1.4119334414494897,"curl":0.07482635498046876,"haze":0.8431549072265625,"grain":0.5177001953125,"cut":0.2798614501953125,"mist":0.631927490234375,"mineral":0.8673095703125,"growth":0.4599609375,"stain":0.6722259521484375,"salt":3092765602,"bloom":0.857940673828125,"rare":true,"heart":true,"label":"爱心","m":0.6997589134185347,"u":0.57318115234375,"s":0.04301354283416578,"drift":3.9669119456102246e-07},{"tilt":0.07603759765625,"core":0.30821779632568364,"aspect":0.9299633942464207,"lift":0.013786402794116335,"slant":0.0037237147792349543,"inward":0.05450613452073292,"outward":0.019066174984041895,"neck":3.387091064453125,"lip":4.15008544921875,"foot":3.1704833984375003,"a3":4.634587392299115,"b3":0.010334909994689282,"a4":0.9541839869644902,"b4":0.003720615144413856,"a5":3.882265689640451,"b5":0.1738166175999711,"a6":4.079573968482241,"b6":0.004438202617690847,"warp":0.010081863403320313,"edge":1.033613052368164,"longitude":0.2826385498046875,"v":0.58001708984375,"turn":4.748533402699245,"span":0.04414593505859375,"phase":4.634539455399493,"curl":-0.11836914062500001,"haze":0.893768310546875,"grain":0.1907806396484375,"cut":0.8800201416015625,"mist":0.2509918212890625,"mineral":0.1437530517578125,"growth":0.9946136474609375,"stain":0.4907684326171875,"salt":652254765,"bloom":0.6178741455078125,"rare":true,"heart":false,"label":"五星","m":0.5761989978475824,"u":0.2826385498046875,"s":0.04433307852199531,"drift":0.0030718843124165045},{"tilt":0.08901611328125,"core":0.2853435745239258,"aspect":1.0671264599494323,"lift":0.14619775767556561,"slant":-0.01646429599851309,"inward":0.7221910052479746,"outward":0.2871982731278623,"neck":3.2714416503906247,"lip":5.25262451171875,"foot":2.2316162109375,"a3":4.889419950686617,"b3":0.003531680628585297,"a4":3.1332995699552866,"b4":0.003681359296019284,"a5":2.7378201480785194,"b5":0.003960641349153946,"a6":0.8857300943050935,"b6":0.0031605992964036113,"warp":0.06590248107910156,"edge":0.8555342864990234,"longitude":0.003631591796875,"v":0.753204345703125,"turn":3.153481004695907,"span":0.0262183837890625,"phase":4.889372013786995,"curl":-0.00045135498046875003,"haze":0.3487548828125,"grain":0.9023590087890625,"cut":0.501129150390625,"mist":0.6278076171875,"mineral":0.2815704345703125,"growth":0.9464263916015625,"stain":0.1973724365234375,"salt":2141810572,"bloom":0.43572998046875,"rare":true,"heart":false,"label":"双瓣","m":0.5161928620477158,"u":0.003631591796875,"s":0.026218444822787547,"drift":1.6868826601726034e-06},{"tilt":0.02617919921875,"core":0.28879671478271485,"aspect":0.9416904719124577,"lift":0.00395753860270665,"slant":0.00028007915746620715,"inward":0.015489761541959557,"outward":0.007843093893428747,"neck":1.717535400390625,"lip":9.88507080078125,"foot":4.0192138671875,"a3":3.6556200282303473,"b3":0.005212590285518169,"a4":5.865798722175827,"b4":0.003419958952632201,"a5":2.3854839358610365,"b5":0.0038584700639405682,"a6":1.3678794306973991,"b6":0.0048205250098334,"warp":-0.031379165649414065,"edge":0.8550179290771485,"longitude":0.3859710693359375,"v":0.338836669921875,"turn":5.075463058117372,"span":0.03883909606933594,"phase":3.655572091330726,"curl":0.1474114990234375,"haze":0.592529296875,"grain":0.2513885498046875,"cut":0.500030517578125,"mist":0.5994415283203125,"mineral":0.860626220703125,"growth":0.2989654541015625,"stain":0.7559967041015625,"salt":4009648433,"bloom":0.3796539306640625,"rare":false,"heart":false,"label":"圆椭圆","m":0.03538966723745054,"u":0.3859710693359375,"s":0.038840854570220955,"drift":3.2809105581600724e-05},{"tilt":-0.09135498046875,"core":0.28625475311279297,"aspect":0.9746546041871488,"lift":0.00403699309850088,"slant":0.00022681116274439147,"inward":0.015010419495860308,"outward":0.006474066191504238,"neck":2.686859130859375,"lip":6.19378662109375,"foot":4.7555908203125,"a3":1.3478418066556428,"b3":0.0035077887548306225,"a4":2.66188809907818,"b4":0.005548380187778913,"a5":0.8686645580398658,"b5":0.003672421761164247,"a6":1.0129546259003588,"b6":0.008846684791432568,"warp":-0.08414985656738282,"edge":0.7676172637939453,"longitude":0.5625,"v":0.7578125,"turn":3.517034451424804,"span":0.004,"phase":1.3477938697560214,"curl":-0.025960693359375002,"haze":0.5648956298828125,"grain":0.5752716064453125,"cut":0.3140716552734375,"mist":0.15185546875,"mineral":0.3992156982421875,"growth":0.702850341796875,"stain":0.986114501953125,"salt":1819550564,"bloom":0.13824462890625,"rare":false,"heart":false,"label":"圆椭圆","m":0.03849527573058902,"u":0.5625,"s":0.004,"drift":0.0}]'
)
REGULAR, OFF_AXIS, HEART, STAR, SILVER = 0, 3, 4, 6, 9


def genome(i: int) -> dict:
    return copy.deepcopy(GENOMES[i])


def skin(i: int = REGULAR, *, skeleton: dict | None = None, with_genome: bool = True) -> dict:
    s = {"schema": "iris-skin-v2", "pubkey_hex": H("a1"), "seed_hex": H("3f"), "skin_hash": H("c7")}
    if with_genome:
        s["iris_genome"] = genome(i)
    if skeleton is not None:
        s["skeleton_3d"] = skeleton
    return s


SKELETON = {"frames": [{"name": "head", "y": 0.05, "rz_deg": 4.0, "scale": 1.05},
                       {"name": "iris.0", "parent": "head", "x": -0.27, "y": 0.04},
                       {"name": "iris.1", "parent": "head", "x": 0.27, "y": 0.04}]}


def ellipse(cx: float, cy: float, rx: float, ry: float, fill: str = "#c0566e") -> dict:
    return {"kind": "ellipse", "fill": fill, "cx": cx, "cy": cy, "rx": rx, "ry": ry}


def bezier(fill: str = "#27262a") -> dict:
    return {"kind": "bezier", "fill": fill, "start": [-118, -22],
            "segments": [{"op": "cubic", "c1": [-128, 96], "c2": [-46, 108], "to": [0, 108]},
                         {"op": "quad", "c1": [70, 108], "to": [118, -22]}, {"op": "line", "to": [0, -90]}]}


def asset(asset_id: str, layers: list, *, eye_targets: list | None = None, seed: str = H("5e")) -> dict:
    desc = {"layers": layers}
    if eye_targets is not None:
        desc["eye_targets"] = eye_targets
    return {"schema": "digital-asset-v1", "asset_id": asset_id, "instance_seed": seed, "owner_pubkey": H("b2"), "content_hash": H("d4"),
            "descriptor": desc}


def mount(a: dict, **m) -> dict:
    return {"asset": a, "mount": {"asset_id": a["asset_id"], **m}}


HAIR = asset("hair", [{"z": 20, "shapes": [bezier()], "jitter": {"x": 6, "turn": 4}},
                      {"z": -30, "opacity": 0.8, "shapes": [ellipse(0, -40, 120, 90, "#3a2f45")], "transform": {"y": -10, "scale": 1.1}}])
LENS = asset("ice_lens", [{"z": 60, "eye_targets": [0, 1], "shapes": [ellipse(0, 0, 74, 74, "#9fd8ff")], "opacity": 0.7}])
MONOCLE = asset("monocle", [{"z": 70, "shapes": [ellipse(0, 0, 80, 80, "#d4af37")]}], eye_targets=[1])


def state(i: int = REGULAR, mounts: list | None = None, **kw) -> dict:
    return {"schema": "skin-mount-v2", "skin": skin(i, **kw), "mounts": list(mounts or [])}


def project(st: dict, **phys) -> dict:
    return P.project_iris_embodiment(st, phys)


def png_rgba(b64: str) -> tuple[int, bytes]:
    data = __import__("base64").b64decode(b64)
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, n, idat = 8, None, b""
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])
        assert zlib.crc32(kind + body) & 0xFFFFFFFF == crc
        if kind == b"IHDR":
            n = struct.unpack(">I", body[:4])[0]
            assert body[8:] == bytes((8, 6, 0, 0, 0))
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    raw = zlib.decompress(idat)
    rows = [raw[j * (4 * n + 1):(j + 1) * (4 * n + 1)] for j in range(n)]
    assert all(r[0] == 0 for r in rows)
    return n, b"".join(r[1:] for r in rows)


def svg_ids_resolve(tc: unittest.TestCase, svg: str) -> None:
    ids = set(re.findall(r'id="([^"]+)"', svg))
    for ref in re.findall(r"url\(#([^)]+)\)", svg):
        tc.assertIn(ref, ids)


def assert_clean_svg(tc: unittest.TestCase, svg: str) -> None:
    low = svg.lower()
    for bad in ("<script", "javascript:", "<foreignobject", "<iframe", "onload", "onerror", "onclick", "data:text", "href=\"http"):
        tc.assertNotIn(bad, low)
    for href in re.findall(r'href="([^"]*)"', svg):
        tc.assertTrue(href.startswith("data:image/png;base64,") or re.fullmatch(r"[A-Za-z0-9._\-/]+", href), href[:40])
    tc.assertTrue(svg.startswith("<svg xmlns=\"http://www.w3.org/2000/svg\"") and svg.endswith("</svg>"))
    svg_ids_resolve(tc, svg)


class IrisProjectionContractTests(unittest.TestCase):
    def test_shared_tables_and_atlas_spec_are_pinned(self):
        self.assertEqual(P.trig_lut_sha256(), P.TRIG_LUT_SHA256)
        self.assertEqual(P.TRIG_LUT_SHA256, "a27c332f93dac7313e2e0ec04c25edbb1198e028f962645bb1daefa8ae3ffd4e")
        self.assertEqual(P.ATLAS_SPEC_SHA256, ATLAS_SPEC_SHA256)
        self.assertEqual(P.atlas_spec_sha256(), ATLAS_SPEC_SHA256)
        self.assertEqual(hashlib.sha256(canonical_json(P.ATLAS_SPEC).encode()).hexdigest(), ATLAS_SPEC_SHA256)
        self.assertEqual(P.ATLAS_SPEC["frozen"], {"atlas.mjs": "77faef313b07", "field.mjs": "b44baed90909",
                                                   "paint.mjs": "3235f96c28b0", "portrait.mjs": "afd8419dbea4"})
        for k in range(0, 4096, 97):
            self.assertLess(abs(P.lut_sin(2 * math.pi * k / 4096) - math.sin(2 * math.pi * k / 4096)), 1e-7)

    def test_exp_and_angle_reproduce_libm_without_calling_it(self):
        for i in range(-3000, 700):
            x = i / 100
            self.assertLess(abs(P._exp(x) - math.exp(x)) / math.exp(x), 1e-15)
        rnd = random.Random(5)
        for _ in range(20000):
            x, y = rnd.uniform(-1, 1), rnd.uniform(-1, 1)
            self.assertLess(abs(P._angle(x, y) - math.atan2(y, x)), 1e-14)
        self.assertEqual(P._angle(0.0, 0.0), 0.0)

    def test_natural_prior_is_mostly_warm_with_a_cool_and_rare_tail(self):
        warm = cool = n = 0
        for i in range(64):
            for j in range(64):
                r, g, b = P.sample_natural_atlas_rgb((i + .5) / 64, (j + .5) / 64)
                self.assertTrue(all(0 <= c <= 255 for c in (r, g, b)))
                n += 1
                if r > b + 6 and r >= g - 4:
                    warm += 1
                elif b > r + 6 or g > r + 6:
                    cool += 1
        self.assertTrue(0.72 <= warm / n <= 0.88, warm / n)
        self.assertTrue(0.08 <= cool / n <= 0.24, cool / n)
        self.assertEqual(P.sample_natural_atlas_rgb(0.25, 0.5), P.sample_natural_atlas_rgb(1.25, -0.5))  # torus

    def test_eval_iris_sample_is_the_frozen_ink_along_the_frozen_ray(self):
        s = P.eval_iris_sample(genome(REGULAR), 1.0, 0.5)
        self.assertEqual(set(s), {"edge", "f", "rgb", "theta", "u", "v"})
        self.assertTrue(all(isinstance(v, int) for v in s["rgb"]) and 0 < s["edge"] < 1000000)
        self.assertEqual(s, P.eval_iris_sample(genome(REGULAR), 1.0, 0.5))
        self.assertNotEqual(s["rgb"], P.eval_iris_sample(genome(STAR), 1.0, 0.5)["rgb"])

    def test_one_state_drives_all_four_targets_and_is_left_untouched(self):
        st = state(HEART, [mount(HAIR, frame_name="head"), mount(LENS)], skeleton=SKELETON)
        before = copy.deepcopy(st)
        hashes = set()
        for target in P.IRIS_TARGETS:
            for v in SIZES:
                for theme in THEMES:
                    f = project(st, target=target, viewport_px=v, theme=theme)
                    self.assertEqual(f["tier"], "procedural_iris")
                    self.assertEqual(f["projection_hash"], hashlib.sha256(canonical_json({k: x for k, x in f.items() if k != "projection_hash"}).encode()).hexdigest())
                    self.assertEqual(f["lod"], "compact" if v < 48 else "full")
                    hashes.add(f["projection_hash"])
                    assert_clean_svg(self, P.render_iris_svg(f))
        self.assertEqual(len(hashes), len(P.IRIS_TARGETS) * len(SIZES) * len(THEMES))
        self.assertEqual(st, before)

    def test_slice_a_witness_ext_is_accepted_and_never_projected(self):
        # Slice A (iris.py, iris-skin-v2) writes witness_ext only when used; B accepts it and ignores it.
        plain = state(REGULAR, [mount(LENS)])
        witnessed = copy.deepcopy(plain)
        witnessed["skin"]["witness_ext"] = {"seen_by": ["k1", "k2"], "weight": 0.5, "nested": {"ok": [1, None, True]}}
        for target in P.IRIS_TARGETS:
            self.assertEqual(project(witnessed, target=target, viewport_px=34)["projection_hash"],
                             project(plain, target=target, viewport_px=34)["projection_hash"])
        bound = copy.deepcopy(plain)
        bound["skin"]["bound_asset_opt"] = {"render": {"mime": "image/png", "sha256": "ab" * 32, "uri": "a/eye.png"}}
        self.assertEqual(project(bound, target="iris_disc", viewport_px=34)["tier"], "bound_asset")
        for label, change in (("unknown skin key", ("extra", 1)), ("witness_ext not an object", ("witness_ext", [1])),
                              ("witness_ext string", ("witness_ext", "x"))):
            bad = copy.deepcopy(plain)
            bad["skin"][change[0]] = change[1]
            with self.subTest(case=label), self.assertRaises(ValueError):
                project(bad, target="iris_disc", viewport_px=34)
        inline = copy.deepcopy(bound)
        inline["skin"]["bound_asset_opt"]["render"]["inline"] = "x"  # slice A takes digests only, never inline bytes
        with self.assertRaises(ValueError):
            project(inline, target="iris_disc", viewport_px=34)

    def test_lens_hits_only_inside_its_clip_the_rim_stays_eye(self):
        # Slice A's default skeleton and its right-eye ice lens (rx 160 overflows the eye; drawing clips it to the inset capsule).
        frames = [{"name": n, "parent": par, "x": x, "y": 0.0} for n, par, x in (("root", None, 0.0), ("iris.0", "root", -0.2735), ("iris.1", "root", 0.2735))]
        lens = asset("IceLens", [{"z": 56, "opacity": 0.32, "eye_targets": [1], "shapes": [ellipse(0, 0, 160, 160, "#5477ee")]}])
        f = project(state(REGULAR, [mount(lens)], skeleton={"frames": frames, "optical_frames": ["iris.0", "iris.1"]}),
                    target="projected_2d", viewport_px=128)
        hits = [P.hit_test_iris_projection(f, x, 0.0) for x in (0.30, 0.33, 0.35)]
        self.assertEqual([h and (h["part"], h["asset_id"]) for h in hits], [("optical_asset", "IceLens"), ("eye", None), None])
        self.assertEqual(P.hit_test_iris_projection(f, -0.33, 0.0)["part"], "eye")  # the bare left eye is unchanged

    def test_curve_hits_follow_the_true_bezier_not_a_polyline(self):
        # x is linear in t for both curves, so the boundary y at a given x is closed form; probe 0.12 units either side.
        quad = {"kind": "bezier", "fill": "#6ce4fa", "start": [-125.0, 36.0], "segments": [  # the ice lens crescent
            {"op": "quad", "c1": [0.0, 103.0], "to": [125.0, 36.0]}, {"op": "line", "to": [125.0, 110.0]}, {"op": "line", "to": [-125.0, 110.0]}]}
        cubic = {"kind": "bezier", "fill": "#335577", "start": [-120.0, 0.0], "segments": [
            {"op": "cubic", "c1": [-40.0, 80.0], "c2": [40.0, -80.0], "to": [120.0, 0.0]}, {"op": "line", "to": [120.0, 100.0]},
            {"op": "line", "to": [-120.0, 100.0]}]}
        cases = (("moon", quad, 125, (1 / 16, 3 / 16, 5 / 16, 7 / 16), lambda s: 36 + 134 * s - 134 * s * s),
                 ("wave", cubic, 120, (1 / 16, 5 / 16, 11 / 16, 15 / 16), lambda s: 240 * s * (1 - s) * (1 - 2 * s)))
        for name, shape, half, ts, curve_y in cases:
            f = project(state(REGULAR, [mount(asset(name, [{"z": 80, "shapes": [shape]}]))]), target="projected_2d", viewport_px=128)
            for t in ts:
                ax = round(half * (2 * t - 1) / 0.02) * 0.02  # on the hit test's 1e-4 viewport grid (200 units per side)
                y = curve_y((ax / half + 1) / 2)
                for dy, inside in ((-0.12, False), (0.12, True)):
                    hit = P.hit_test_iris_projection(f, round(ax / 200, 4), round(-(y + dy) / 200, 4))
                    with self.subTest(shape=name, t=t, dy=dy):
                        self.assertEqual(bool(hit) and hit["asset_id"] == name, inside)

    def test_bound_medium_uri_is_a_string_or_absent_never_truthiness(self):
        # Missing or null: no uri. Anything else must be a string; [] / {} / 0 / false are rejected on both sides alike.
        def with_uri(**uri) -> dict:
            st = state(REGULAR)
            st["skin"]["bound_asset_opt"] = {"render": {"mime": "image/png", "sha256": "ab" * 32, **uri}}
            return st
        for label, kw in (("missing", {}), ("null", {"uri": None}), ("empty", {"uri": ""}), ("path", {"uri": "a/eye.png"})):
            with self.subTest(uri=label):
                self.assertEqual(project(with_uri(**kw), target="iris_disc", viewport_px=34)["tier"], "bound_asset")
        for label, bad in (("list", []), ("object", {}), ("zero", 0), ("false", False), ("number", 7)):
            with self.subTest(uri=label), self.assertRaises(ValueError):
                project(with_uri(uri=bad), target="iris_disc", viewport_px=34)

    def test_iris_disc_keeps_the_true_rare_pupil_and_has_no_light(self):
        f = project(state(HEART), target="iris_disc", viewport_px=256)
        gem = f["eyes"][0]["gem"]
        self.assertEqual(gem["lit"], "none")
        self.assertEqual(gem["raster_px"], 128)
        self.assertEqual(len(gem["contour"]), 160)
        n, rgba = png_rgba(gem["png_base64"])
        self.assertEqual(n, 128)
        self.assertEqual(hashlib.sha256(__import__("base64").b64decode(gem["png_base64"])).hexdigest(), gem["png_sha256"])
        heart = [r for r in gem["contour"]]
        round_ = project(state(REGULAR), target="iris_disc", viewport_px=256)["eyes"][0]["gem"]["contour"]
        spread = lambda c: (max(c) - min(c)) / max(c)  # noqa: E731
        self.assertGreater(spread(heart), 2 * spread(round_))
        self.assertEqual(f["genome"]["label"], "爱心")
        self.assertTrue(f["genome"]["heart"])
        self.assertNotIn("<circle", P.render_iris_svg(f))

    def test_round_screen_keeps_silver_neutral(self):
        g = P._genome(genome(SILVER))
        flat = P._disc_raster(g, 96, 1.0, False)
        lit = P._disc_raster(g, 96, 1.0, True)
        for k in range(0, len(flat), 4):
            if flat[k + 3] < 255:
                continue
            r, gg, b = lit[k:k + 3]
            self.assertLessEqual(gg - max(r, b), 2)
            self.assertLessEqual((max(lit[k:k + 3]) - min(lit[k:k + 3])) - (max(flat[k:k + 3]) - min(flat[k:k + 3])), 8)
        f = project(state(SILVER), target="hardware_round_oled", viewport_px=128, gaze_dx=1.0, gaze_dy=-0.5)
        self.assertEqual(f["eyes"][0]["gem"]["lit"], "round_screen")
        svg = P.render_iris_svg(f)
        self.assertIn('translate(0.16 0.08)', svg)

    def test_projected_2d_bean_eye_follows_the_owner_rules(self):
        frames = {i: project(state(i), target="projected_2d", viewport_px=128) for i in (REGULAR, HEART, STAR, SILVER)}
        geometry = set()
        for i, f in frames.items():
            self.assertEqual([e["eye_index"] for e in f["eyes"]], [0, 1])
            for e in f["eyes"]:
                bean = e["bean"]
                geometry.add((bean["aspect"], bean["inset"]))
                for key in ("rim", "upper", "lower"):
                    self.assertRegex(bean[key], r"^#[0-9a-f]{6}$")
                    self.assertNotEqual(bean[key], "#ffffff")
            svg = P.render_iris_svg(f)
            body = svg[svg.index("<g transform=\"translate"):]
            self.assertNotIn("#ffffff", body)
            self.assertNotIn("<circle", body)
            self.assertNotIn("<image", body)
        self.assertEqual(len(geometry), 1)  # one bean geometry for every pupil shape: decoupled from rare contours
        small = project(state(REGULAR), target="projected_2d", viewport_px=34)
        self.assertEqual(small["lod"], "compact")
        self.assertGreater(small["eyes"][0]["bean"]["inset"], frames[REGULAR]["eyes"][0]["bean"]["inset"])

    def test_contact_lens_is_reversible_and_targets_its_eyes(self):
        for target in ("projected_2d", "iris_disc", "hardware_round_oled"):
            base = project(state(), target=target, viewport_px=34)
            worn = project(state(mounts=[mount(LENS)]), target=target, viewport_px=34)
            self.assertNotEqual(base["projection_hash"], worn["projection_hash"])
            self.assertTrue(all(e["optical_layers"] for e in worn["eyes"]))
            self.assertEqual(project(state(mounts=[]), target=target, viewport_px=34)["projection_hash"], base["projection_hash"])
        mono = project(state(mounts=[mount(MONOCLE)]), target="projected_2d", viewport_px=128)
        self.assertEqual([bool(e["optical_layers"]) for e in mono["eyes"]], [False, True])
        obs = P.build_iris_self_observation(state(mounts=[mount(LENS), mount(HAIR, frame_name="head")]), {"target": "projected_2d"})
        self.assertEqual(obs["lens_eyes"], [0, 1])
        self.assertEqual({m["asset_id"]: m["lens_eyes"] for m in obs["mounts"]}, {"hair": [], "ice_lens": [0, 1]})
        self.assertEqual(P.build_iris_self_observation(state(), {"target": "projected_2d"})["lens_eyes"], [])

    def test_mount_533_offsets_are_independent_channels(self):
        def poses(layers):
            f = project(state(mounts=[mount(asset("a", layers, seed=H("7b")), frame_name="head")]), target="descriptor_3d", viewport_px=24)
            return [lay["pose"] for lay in f["scene_3d"]["mounts"][0]["layers"]]
        a = poses([{"z": 0, "shapes": [ellipse(0, 0, 5, 5)], "jitter": {"x": 30, "turn": 20}}, {"z": 1, "shapes": [ellipse(0, 0, 5, 5)], "jitter": {"y": 10}}])
        b = poses([{"z": 0, "shapes": [ellipse(0, 0, 5, 5)] * 9, "jitter": {"x": 30, "turn": 20}}, {"z": 1, "shapes": [bezier()], "jitter": {"y": 10, "x": 0}}])
        self.assertEqual(a, b)
        self.assertNotEqual(a[0][0], 0)
        self.assertEqual(a[0][1], 0)  # an axis without jitter never moves

    def test_layers_sort_across_assets_by_depth_then_asset_and_layer(self):
        x = asset("x", [{"z": 10, "shapes": [ellipse(0, 0, 9, 9)]}, {"z": -5, "shapes": [ellipse(0, 0, 9, 9)]}])
        y = asset("y", [{"z": 10, "shapes": [ellipse(0, 0, 9, 9)]}])
        f = project(state(mounts=[mount(y, frame_name="head"), mount(x, frame_name="head")]), target="projected_2d", viewport_px=128)
        order = [(lay.get("asset_id"), lay["layer_index"], lay["kind"]) for lay in f["layers"]]
        self.assertEqual(order[:3], [("x", 1, "asset"), ("x", 0, "asset"), ("y", 0, "asset")])
        self.assertEqual([k for _, _, k in order[3:]], ["eye", "eye"])

    def test_frame_cascade(self):
        w = P.compose_frame_transforms(SKELETON, "iris.1", {"x": 0.1})
        self.assertTrue(w["frame_found"])
        self.assertEqual(w["frame_name"], "iris.1")
        f = project(state(skeleton=SKELETON), target="projected_2d", viewport_px=128)
        xs = [lay["matrix"][4] for lay in f["layers"] if lay["kind"] == "eye"]
        self.assertLess(xs[0], 0)
        self.assertGreater(xs[1], 0)

    def test_fallback_chain(self):
        self.assertEqual(project(state(with_genome=False), target="iris_disc")["tier"], "monogram")
        self.assertEqual(project(None, target="iris_disc")["tier"], "neutral_shell")
        bound = state()
        bound["skin"]["bound_asset_opt"] = {"render": {"mime": "image/png", "sha256": H("ee"), "uri": "assets/eye.png"}}
        self.assertEqual(project(bound, target="iris_disc")["tier"], "bound_asset")
        for st in (None, state(with_genome=False), bound):
            for target in P.IRIS_TARGETS:
                assert_clean_svg(self, P.render_iris_svg(project(st, target=target, viewport_px=64)))

    def test_rejections_fail_closed(self):
        bad_layers = [
            [{"z": 0, "shapes": ["<svg onload=alert(1)>"]}],
            [{"z": 0, "shapes": [{"kind": "path", "fill": "#000000", "d": "M0 0L1 1Z"}]}],
            [{"z": 0, "shapes": [{**ellipse(0, 0, 1, 1), "d": "M0 0"}]}],
            [{"z": 0, "shapes": [ellipse(0, 0, 0, 1)]}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1, "red")]}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1, "#12345g")]}],
            [{"z": 0, "shapes": [ellipse(0, 700, 1, 1)]}],
            [{"z": 300, "shapes": [ellipse(0, 0, 1, 1)]}],
            [{"z": 0, "shapes": []}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)], "eye_targets": [2]}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)], "eye_targets": [0, 0]}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)], "eye_targets": []}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)], "opacity": 1.5}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)], "jitter": {"x": 61}}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)], "transform": {"scale": 9}}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)], "style": "x"}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)], "__proto__": {"polluted": True}}],
            [{"z": 0, "shapes": [{"kind": "bezier", "fill": "#000000", "start": [0, 0], "segments": [{"op": "line", "to": [1, 1]}] * 129}]}],
            [{"z": 0, "shapes": [{"kind": "bezier", "fill": "#000000", "start": [0, 0], "segments": [{"op": "quad", "to": [1, 1]}]}]}],
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)]}] * 33,
            [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)] * 200}, {"z": 1, "shapes": [ellipse(0, 0, 1, 1)] * 57}],
        ]
        for layers in bad_layers:
            with self.assertRaises(ValueError, msg=str(layers)[:80]):
                project(state(mounts=[mount(asset("bad", layers))]), target="projected_2d")
        bad_states = [
            {"schema": "skin-mount-v9", "skin": skin()},
            {**state(), "extra": 1},
            state(mounts=[mount(asset("__proto__", [{"z": 0, "shapes": [ellipse(0, 0, 1, 1)]}]))]),
            state(mounts=[mount(HAIR), mount(HAIR)]),
            state(mounts=[mount(HAIR, blend_mode="hard-light")]),
            state(mounts=[mount(HAIR, frame_name="<script>")]),
        ]
        g = genome(REGULAR)
        g.pop("core")
        bad_states.append({"schema": "skin-mount-v2", "skin": {**skin(), "iris_genome": g}})
        for patch in ({"atlas_spec_sha256": H("00")}, {"atlas_id": "atlas-gem-v5"}, {"salt": -1}, {"aspect": float("nan")}, {"mood": "happy"},
                      {"label": "<script>alert(1)</script>"}):
            bad_states.append({"schema": "skin-mount-v2", "skin": {**skin(), "iris_genome": {**genome(REGULAR), **patch}}})
        for st in bad_states:
            with self.assertRaises(ValueError, msg=str(st)[:100]):
                project(st, target="iris_disc", viewport_px=24)
        for phys in ({"mood": "x"}, {"emotion": 1}, {"target": "hologram"}, {"viewport_px": 15}, {"viewport_px": 2049}, {"theme": "sepia"},
                     {"gaze_dx": 1.5}, {"ambient_lux": -0.1}, {"eye_index": 2}, {"unknown": 1}):
            with self.assertRaises(ValueError, msg=str(phys)):
                project(state(), **phys)

    def test_hit_test(self):
        disc = project(state(STAR, [mount(MONOCLE)]), target="iris_disc", viewport_px=128, eye_index=1)
        self.assertEqual(P.hit_test_iris_projection(disc, 0.0, 0.0)["part"], "optical_asset")
        bare = project(state(STAR), target="iris_disc", viewport_px=128)
        self.assertEqual(P.hit_test_iris_projection(bare, 0.0, 0.0)["part"], "pupil")
        self.assertEqual(P.hit_test_iris_projection(bare, 0.7, 0.0)["part"], "iris")
        self.assertIsNone(P.hit_test_iris_projection(bare, 0.99, 0.99))
        oled = project(state(), target="hardware_round_oled", viewport_px=128)
        self.assertEqual(P.hit_test_iris_projection(oled, 0.0, 0.905)["part"], "bezel")
        p2d = project(state(mounts=[mount(HAIR, frame_name="head"), mount(LENS)]), target="projected_2d", viewport_px=128)
        self.assertEqual(P.hit_test_iris_projection(p2d, -0.2735, 0.0)["part"], "optical_asset")
        hair = P.hit_test_iris_projection(p2d, 0.0, 0.5)
        self.assertEqual((hair["part"], hair["asset_id"]), ("asset", "hair"))
        self.assertEqual(P.hit_test_iris_projection(project(state(), target="projected_2d", viewport_px=128), 0.2735, 0.0),
                         {"asset_id": None, "eye_index": 1, "layer_index": None, "part": "eye"})
        with self.assertRaises(ValueError):
            P.hit_test_iris_projection(bare, 1.5, 0.0)

    def test_self_observation_closes_the_loop(self):
        st = state(HEART, [mount(LENS), mount(HAIR, frame_name="head")], skeleton=SKELETON)
        phys = {"target": "projected_2d", "viewport_px": 128, "theme": "dark", "gaze_dx": 0.2}
        events = [{"kind": "pointer_contact", "x": -0.27, "y": 0.04, "timestamp": 1.5}, {"kind": "pointer_contact", "x": 0.0, "y": 0.5, "timestamp": 2.0}]
        obs = P.build_iris_self_observation(st, phys, events)
        self.assertEqual(obs["schema"], P.IRIS_SELF_OBS_SCHEMA)
        self.assertEqual(obs["skin_hash"], H("c7"))
        self.assertEqual(obs["projection_hash"], project(st, **phys)["projection_hash"])
        self.assertEqual(obs["iris_genome"]["label"], "爱心")
        self.assertEqual(obs["physical_state"]["theme"], "dark")
        self.assertEqual([i["hit"]["part"] for i in obs["recent_interactions"]], ["optical_asset", "asset"])
        self.assertEqual(sorted(m["asset_id"] for m in obs["mounts"]), ["hair", "ice_lens"])

    def test_descriptor_3d_exports_frames_mounts_and_iris_material(self):
        f = project(state(OFF_AXIS, [mount(HAIR, frame_name="head"), mount(MONOCLE)], skeleton=SKELETON), target="descriptor_3d", viewport_px=34)
        sc = f["scene_3d"]
        self.assertEqual((sc["atlas_id"], sc["atlas_spec_sha256"], sc["trig_lut_sha256"]), (P.ATLAS_ID, ATLAS_SPEC_SHA256, P.TRIG_LUT_SHA256))
        self.assertEqual([fr["name"] for fr in sc["frames"]], ["head", "iris.0", "iris.1"])
        self.assertEqual([m["asset_id"] for m in sc["mounts"]], ["hair", "monocle"])
        self.assertEqual(len(sc["iris_materials"]), 2)
        for e, mat in zip(f["eyes"], sc["iris_materials"]):
            self.assertEqual(mat["iris_png_sha256"], e["gem"]["png_sha256"])
            self.assertGreaterEqual(mat["sample"]["drift"], 500000)

    def test_float_sums_run_left_to_right_like_js(self):
        # Python 3.12+ sum() compensates; JS reduce does not. This genome's bean mean differs by one code if they disagree.
        g = json.loads('{"tilt":0.13068115234375,"core":0.312457145690918,"aspect":0.9269559260123174,"lift":0.003622889455914231,"slant":0.000359929883093338,"inward":0.015346583563711382,"outward":0.007573263541740864,"neck":2.8558288574218746,"lip":8.94525146484375,"foot":3.5249755859375003,"a3":5.707511079625878,"b3":0.0035801902425533134,"a4":2.7833602027188746,"b4":0.003193008216769283,"a5":1.2188915466740062,"b5":0.004860252941398768,"a6":4.671498805007613,"b6":0.004173205918504058,"warp":-0.036209182739257814,"edge":1.0785863494873047,"longitude":0.7584381103515625,"v":0.934722900390625,"turn":3.824597599395875,"span":0.032344970703125,"phase":5.707463142726256,"curl":-0.019387512207031252,"haze":0.618255615234375,"grain":0.14227294921875,"cut":0.9757080078125,"mist":0.5370635986328125,"mineral":0.7431488037109375,"growth":0.77325439453125,"stain":0.6015472412109375,"salt":1902588329,"bloom":0.1939849853515625,"rare":false,"heart":false,"label":"圆椭圆","m":0.023848486063635908,"u":0.7584381103515625,"s":0.032345796717932244,"drift":1.8505549441369375e-05}')
        phys = json.loads('{"target":"projected_2d","viewport_px":24,"theme":"light","gaze_dx":-0.743,"gaze_dy":-0.407,"ambient_lux":0.232,"eye_index":1}')
        f = P.project_iris_embodiment({"schema": "skin-mount-v2", "skin": {"iris_genome": g}, "mounts": []}, phys)
        self.assertEqual(f["eyes"][0]["bean"]["mean"], "#4c342f")

    def test_source_uses_no_platform_math_clock_or_randomness(self):
        py = SOURCE.read_text(encoding="utf-8")
        for bad in ("math.sin(", "math.cos(", "math.tan(", "math.exp(", "math.atan", "math.hypot", "math.pow(", "math.log", "import random",
                    "import time", "datetime"):
            self.assertNotIn(bad, py)
        js = RUNTIME.read_text(encoding="utf-8")
        for bad in ("Math.sin(", "Math.cos(", "Math.tan(", "Math.exp(", "Math.atan", "Math.hypot", "Math.pow(", "Math.log", "Math.random",
                    "Date.now", "new Date", "eval(", "Function("):
            self.assertNotIn(bad, js)


# Pinned outputs (projection hash, SVG sha256) for a fixed battery; the Node suite carries the same table.
GOLDEN = json.loads(
    '[["regular",{"target":"iris_disc","viewport_px":24,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"e3cc4327373cfefe07d4109fe9f6449691f9e2c07a20e715c52d2166c4acb5ec","e5a5c52a437257c7dea3c1dff6b3247c657969f3ca1eefa13eae2bfce9fec475"],["regular",{"target":"iris_disc","viewport_px":128,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"c2ff4fdd7050f6afe40689d6b3e8fc6edbd0650294c2cb6987d983c958db01d4","e9920eca2403c5860dce81b7a308c7c8d7b31d47034c3f93fa824f351ec90be1"],["regular",{"target":"hardware_round_oled","viewport_px":24,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"cbb00987a40d316c1c26197f309985704655aa808ae2d015300f51fdbec61462","b277713d9204f917959a50433c4207a465d948c1f95c3bc3deca408050de3292"],["regular",{"target":"hardware_round_oled","viewport_px":128,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"ef8de1baa3fbc9b7d25f0c30f3a1bb566e8c53bb077c45a800b14788e581ad50","90572e5a6d9c0498d0e71f7d10bffb7cda443e16f5e4f753eab46c7dac86756a"],["regular",{"target":"projected_2d","viewport_px":24,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"f30d687b5b84b7a56729728573c367a36883732495cd1f86525e164b66cefe8e","e41198e9afd726f2b52c033203bef0e4e42f7e8d37747d75f9e985a9e3ba077c"],["regular",{"target":"projected_2d","viewport_px":128,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"f9e711d6500b72fdda73581dee6259a202326fe56177a1eff13048c672579e1a","ca0033756d6cc8c1e062f2d7fc313c0283be1ff5f096b4753197f60e0c08c1b5"],["regular",{"target":"descriptor_3d","viewport_px":24,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"abcf542aba325299970def3abc9c96fb8ab37b73f72527689b98f5d387e59288","0e3cb1285fa9f0032902adf31d9a12903dadb2a8715115df5bf6d88378aee9b3"],["regular",{"target":"descriptor_3d","viewport_px":128,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"f1de09aa0c49b82f5cd58f6c23e89a4bdccf71e355207863cc57c86126668733","2a8554533d34ae77aef6c44cd6641a2dcbe96427c853dfcf3b000a92148d1b22"],["heart_worn",{"target":"iris_disc","viewport_px":24,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"50940c0c0e3eab359a8129ce422a2a98c6d04112b88a90f39cdd49daa9e2e61c","84f1b01aa63c9ceca73fd5ac83e9582d628caac94fa460ae93cd2b23a11314c0"],["heart_worn",{"target":"iris_disc","viewport_px":128,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"a4fe87b1c0580dafe44e168d640ee174fda4c16c59b35e453ebf5942eccc4420","2fe034a31949cc5d03f1e612424cdfba5976d8f82c48654a6814d239e71fc07a"],["heart_worn",{"target":"hardware_round_oled","viewport_px":24,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"01d1e8261eb3a8dce0307f03633e0a72327528ec2eed2b38fd339c4927c199ab","83b9429d65c77b8b7c5984b0b76457f98734eea52d2be0d8fd09bd153368e554"],["heart_worn",{"target":"hardware_round_oled","viewport_px":128,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"d848a2ec4f0925394b91851572735b46f5cca1ac1995c2bb3d9a541f9008485b","f3c6d06799e0da82004fa4a65eb4877f3f67af1ea6aa06a20f77b411d1717f60"],["heart_worn",{"target":"projected_2d","viewport_px":24,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"382b45531e982b9f387857e553af99d4d6e6a87e841beb4398ff27ff8032fbea","3bc991b92922c6bf907a27db6fcf683509e7c986dc51954efde1dd9c715fe8a1"],["heart_worn",{"target":"projected_2d","viewport_px":128,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"c88b78b55f5361c02290352b556aff6d9f03a50ad30b2bc5f91a1b908e06ee21","a97566600dc53123a74a477e3a30f41fd63bf8480b65f4b0522792e4c907069f"],["heart_worn",{"target":"descriptor_3d","viewport_px":24,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"7d7bbe9f4906522737a9caacbe46ecba435dbe5a97b64d3399228982527fa6ce","a012823bed9a7efc18e3535ce28ff89df79b90a48d8759ab1faadddd0b598592"],["heart_worn",{"target":"descriptor_3d","viewport_px":128,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"ff030a7a1604c21c9b118fb0dfeb9f4b7bc0b7ab738846981be795405f06ebb5","126954ded54bdb6e91b855e642b325ead98a439717ba45e550222f804fb7d022"],["off_axis_monocle",{"target":"iris_disc","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"68d99fb9354c5935f0289747d7b1df928fed8493b68521edf5bb9f186e00c89d","f3c7405ad688248cb13de9f4df85f0ac8ad1d9f009d6c8686ad875d2791f2003"],["off_axis_monocle",{"target":"iris_disc","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"329c580f2a1653f3afa8d98b929170d71ed6d52ff19a08bccbcdf56acf2740ca","8b181aa7142d3c1718c10b8894e2c696107091a9e868cc49d798149b2ab49254"],["off_axis_monocle",{"target":"hardware_round_oled","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"66b54f42702242c864620f2f4c221ba7253d7f52d5e5defc632763af139784d5","5e3aede9b07507c0459ea1e685d54b6a8bbdb96a23849d35e7584e327600b592"],["off_axis_monocle",{"target":"hardware_round_oled","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"3b3a549e341ff8b7df67d0217f4e7a30f417fcf368a4033092869c4f989045c3","909d604749c79d99c0df4298055a0897acc5ad09aa3362628bb7bde1e602827b"],["off_axis_monocle",{"target":"projected_2d","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"92484788489e924e74e182bb9883742ec162ffd67a9fc89285a8c33747b6376f","5c5c7a24d403e2d4ca6d94a12b95c1715587c8b331560fb1acae3af4fc3d4385"],["off_axis_monocle",{"target":"projected_2d","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"cd8acba830bd76a789446b74509fcb413fc8d0790663501e8a4b04dc16c65d22","b4ce8f3c91144069cfc9e2520a151903f6a883efe4965faf1073745126e418be"],["off_axis_monocle",{"target":"descriptor_3d","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"053fedefc110e14a8859a5e0ce0ec6f8b462958566c82ca81fcd27594833bb05","e0b1727e765aef9e79144826070b1a1f0eb954629a555ce74dfea08baf868cff"],["off_axis_monocle",{"target":"descriptor_3d","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"4184d2c2e36a1e429df1bcd9aacbdb0cb629909a2a1a8fa81e014d75c318a208","d617280a36876506d81a3361254968263d1402c7387fd45e8e469aaad507221a"],["star",{"target":"iris_disc","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"002ddc5123cfa75dffd0ca6a99498ed033cfdb073da9614ea070c9af05c5d9d9","67529c1346de84c81c256f13a8f834a6e442bfe3ea3af789ce2a2060bba13493"],["star",{"target":"iris_disc","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"f06dddccb322a77cc462047007757c99ce6034ad6b729a8cb8d3f6f07cbbcc76","205ae21518ab6121cb4ad8033fe69723d2c894a7238d9097ebae6987bf72837b"],["star",{"target":"hardware_round_oled","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"31f644c2af7e9fcf5264da1d17eba9fd11bf472d71cd4a53721bfef547d2c793","8e0d61d8fb8e14ef82f1b10e7ce3cff59d0e0065a43bf404973109a28e04b48c"],["star",{"target":"hardware_round_oled","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"bc3bb17f2fd0fb892de3632158329e47dbca29315cdf82c4589b306f420f50ab","8903ad5e72fab15cdf947d84bb76401ae9857ec4f727ccaab2c3900dd4a5d2f1"],["star",{"target":"projected_2d","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"8909c20fd075024657aaa5207afc2b468b0e799a5dd91c0846c244b58c3cba65","bffac9cb4731ab571b73f0ee7746c1f91a6fc1a97285848539a027f91bce5a90"],["star",{"target":"projected_2d","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"4f3ae7e19c6ad1333c6a6bbc2d02079c02152d4edec79939a97c3c3b1058a720","89d4b2b7fe097bc422a9a962d06646053007208b55c7cb4ccd15ffc0595cce5f"],["star",{"target":"descriptor_3d","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"647187c96a7f85116fe030f50ec980ad5b625ff4d5c75e0539e03ba6e2f4ee34","0fade43529b85e368ee39b5bdececde0058c86ef16f548f4dbbab5f3faecc5c4"],["star",{"target":"descriptor_3d","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"66c53ee5210a1ef7f019cd7a243cd5442aed66a0600f3fb93e16e0d12aa4c58d","5ca95170d2c6d1b81f681eec9fba7494a3c22398ed3cd7dbced5ef7053b01172"],["silver",{"target":"iris_disc","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"6091172dde86af442e3c1911424ad956a330b3e6650e7bd9f5fad75f27fc670c","2953355783b21bc110ccf59165eddb328fe2a855bd0d951d29b8be3563d70ea8"],["silver",{"target":"iris_disc","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"1950d04b9abfbbc886c6c770a9c4ea72ff154364b539e01778501222badf3108","bfcf070e4395e8ac508d63df80e6043032cd50a6931724a9e9bd27229268dc78"],["silver",{"target":"hardware_round_oled","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"93170a29fb8af83d8cc01352425a4a4d497c31f032fe0908c4d7f365988555d1","cf8a01cf262cea042811267b517a406160ad3f37554be61544842631a986681d"],["silver",{"target":"hardware_round_oled","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"06d3de0d832afd555c9da9453c552dccb97df08bc736c9ca19985b9b2e10469c","abcf62f9f14a1f8472028fcd5593c3b1ed3ebafcbef316b6063c54eb6d72a91c"],["silver",{"target":"projected_2d","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"6eee6fd0e2f3f42f5efcffad0653a58fc4140b67516e971b9dc22fa868f29f49","1fae05922a70db1bfc6ebdef75d57d4e131995d159345cba1ea77ce700266950"],["silver",{"target":"projected_2d","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"2143a43841039b1e2eabafcee2fc8b2d84fcdac123bbc9546f029c42cd6ad62b","8bfae299cc72304fed64ee5ccd5e7ff48f45dd0d7ae0186999dee39a922c5bb2"],["silver",{"target":"descriptor_3d","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"e5ab5f46d6f2615c8224d8f825c9a1193692200214d89f20a94648db519afa02","ee6d47ad5b0b2e4892f8059a1428c6a5eb797eac23bb7c42617adc5648d993f9"],["silver",{"target":"descriptor_3d","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"df1a335497bc74713d0665cdd3c3dc8ff0b062ad424ff112dde51221d66d1a4b","7a6a4bcce5846acb0997feb1a97f729deffd91dc193ba544dd8d7953f0dbf26f"],["no_genome",{"target":"iris_disc","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"2c7305847a080087be2a12a5a89594e28a4c45b3ec58671fc990103a29347645","b847ae4fe766071b1fa60dbb39ca227306bae7cf812fd7ec990e3e152a939724"],["no_genome",{"target":"iris_disc","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"e9c24e341a37e1859970f7ae2522ca11633b864c2c437cd0bc07eaa59ee3bddc","6c6a8b919fc3c92e697fc6b581abf6adc9cf0efb19918179c6447257e0c042f5"],["no_genome",{"target":"hardware_round_oled","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"c7cdf4227460754f7594df146d7bda48f9cde0ed47d7d722fdbf2594f4864d9f","6b0349e9af998082f1765655400814ff16d703b4454b91081b37f2600594ebb5"],["no_genome",{"target":"hardware_round_oled","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"87c31798b19d54240b73d7de6b1bb565ef1632456acfaf80ec42816c3b2f5497","9e710c9a69fb62a3deab7c56d4145c9c73a81258d573aabaaabebd278c8394fe"],["no_genome",{"target":"projected_2d","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"b042efe7e6dc79758961fe159729024249290a604b9d4638af06d2d51a53b98b","6f7fc63b9da483c335b9444bd7e9f3e4e04f3a1a1d95f29d01edfd774c22cc8f"],["no_genome",{"target":"projected_2d","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"c6aaec785c379efe60b509dd12f3cae4414ea558567fd80c9f5afeeb748b3ad1","4badea254650524dcf0cfba904309e898d3c0648614b03ad3914e774fc6c5e01"],["no_genome",{"target":"descriptor_3d","viewport_px":34,"theme":"light","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":1},"6bdc2bb688e0a69ab23a82644bc1d24165eb1a5d68334b4594cb2139ef317aeb","38d1d3f7b153bb0d7eef71957b862d0a668f46550225951f0c24875ebb0d5475"],["no_genome",{"target":"descriptor_3d","viewport_px":96,"theme":"dark","gaze_dx":0.3,"gaze_dy":-0.6,"ambient_lux":0.4,"eye_index":0},"03faadb3554085a39879d6688c8afce48cc545b9ac3f40cef88f40eca85d71c3","a1a5382bdce7ae729c3f1b409c672cd535e39d398a7a6f94a9c52c17e6e03620"]]'
)
BUILDS = {
    "regular": lambda: state(REGULAR),
    "heart_worn": lambda: state(HEART, [mount(LENS), mount(HAIR, frame_name="head")], skeleton=SKELETON),
    "off_axis_monocle": lambda: state(OFF_AXIS, [mount(MONOCLE)]),
    "star": lambda: state(STAR),
    "silver": lambda: state(SILVER),
    "no_genome": lambda: state(REGULAR, with_genome=False),
}


class IrisProjectionGoldenTests(unittest.TestCase):
    def test_golden_projection_and_svg_hashes(self):
        self.assertEqual(len(GOLDEN), 48)
        for build, phys, digest, svg in GOLDEN:
            f = P.project_iris_embodiment(BUILDS[build](), phys)
            self.assertEqual(f["projection_hash"], digest, (build, phys))
            self.assertEqual(hashlib.sha256(P.render_iris_svg(f).encode()).hexdigest(), svg, (build, phys))


# ── Python <-> Node parity ─────────────────────────────────────────────────────────

JS_DRIVER = r"""
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';
const P = await import(pathToFileURL(process.argv[2]).href);
const cases = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const out = cases.map((c) => {
  try {
    const f = P.projectIrisEmbodiment(c.state, c.phys);
    return { hash: f.projection_hash, svg: P.renderIrisSvg(f), hit: c.pts.map(([x, y]) => P.hitTestIrisProjection(f, x, y)),
      obs: P.buildIrisSelfObservation(c.state, c.phys, c.events).projection_hash };
  } catch (e) {
    return { error: true };
  }
});
fs.writeFileSync(process.argv[4], JSON.stringify(out));
"""


def py_result(c: dict) -> dict:
    try:
        f = P.project_iris_embodiment(c["state"], c["phys"])
        return {"hash": f["projection_hash"], "svg": P.render_iris_svg(f), "hit": [P.hit_test_iris_projection(f, x, y) for x, y in c["pts"]],
                "obs": P.build_iris_self_observation(c["state"], c["phys"], c["events"])["projection_hash"]}
    except ValueError:
        return {"error": True}


def random_case(rnd: random.Random, i: int, viewport: int) -> dict:
    hexc = lambda: "#%06x" % rnd.getrandbits(24)  # noqa: E731
    pt = lambda: [round(rnd.uniform(-150, 150), 2), round(rnd.uniform(-150, 150), 2)]  # noqa: E731

    def shape() -> dict:
        if rnd.random() < 0.5:
            return ellipse(round(rnd.uniform(-150, 150), 3), round(rnd.uniform(-150, 150), 3), round(rnd.uniform(1, 90), 3), round(rnd.uniform(1, 90), 3), hexc())
        segs = []
        for _ in range(rnd.randint(1, 5)):
            op = rnd.choice(["line", "quad", "cubic"])
            s = {"op": op, "to": pt()}
            if op != "line":
                s["c1"] = pt()
            if op == "cubic":
                s["c2"] = pt()
            segs.append(s)
        return {"kind": "bezier", "fill": hexc(), "start": pt(), "segments": segs}

    def layer(lens: bool) -> dict:
        lay = {"z": round(rnd.uniform(-100, 200), 2), "shapes": [shape() for _ in range(rnd.randint(1, 4))]}
        if rnd.random() < 0.5:
            lay["transform"] = {"x": round(rnd.uniform(-60, 60), 2), "y": round(rnd.uniform(-60, 60), 2), "scale": round(rnd.uniform(0.5, 1.5), 3),
                                "turn": round(rnd.uniform(-45, 45), 2)}
        if rnd.random() < 0.5:
            lay["jitter"] = {"x": round(rnd.uniform(0, 10), 2), "turn": round(rnd.uniform(0, 8), 2), "scale": round(rnd.uniform(0, 0.2), 3)}
        if rnd.random() < 0.3:
            lay["opacity"] = round(rnd.random(), 3)
        if lens:
            lay["eye_targets"] = rnd.choice([[0], [1], [0, 1], [1, 0]])
        return lay

    g = genome(rnd.randrange(len(GENOMES)))
    if rnd.random() < 0.4:
        for k in ("haze", "stain", "mist", "drift", "growth"):
            g[k] = min(1.0, max(0.0, g[k] + rnd.uniform(-0.1, 0.1)))
        for k in ("turn", "phase", "curl", "tilt"):
            g[k] += rnd.uniform(-0.3, 0.3)
        g["salt"] = rnd.getrandbits(32)
        g["u"] = rnd.random()
        g["v"] = rnd.random()
    sk = {"schema": "iris-skin-v2", "iris_genome": g, "seed_hex": "%064x" % rnd.getrandbits(256), "skin_hash": "%064x" % rnd.getrandbits(256)}
    if rnd.random() < 0.5:
        sk["skeleton_3d"] = copy.deepcopy(SKELETON)
    mounts = []
    for k in range(rnd.randint(0, 4)):
        optical = rnd.random() < 0.2
        desc_layers = [layer(not optical and rnd.random() < 0.25) for _ in range(rnd.randint(1, 3))]
        a = asset(f"a{k}x{rnd.randrange(1000)}", desc_layers, eye_targets=rnd.choice([[0], [1], [0, 1]]) if optical else None,
                  seed="%064x" % rnd.getrandbits(256))
        m = {"transform": {"x": round(rnd.uniform(-0.3, 0.3), 3), "y": round(rnd.uniform(-0.3, 0.3), 3), "z": round(rnd.uniform(-0.2, 0.2), 3),
                           "rz_deg": round(rnd.uniform(-20, 20), 2), "scale": round(rnd.uniform(0.5, 1.5), 3)},
             "blend_mode": rnd.choice(["normal", "normal", "multiply", "screen", "tint"]), "opacity": round(rnd.uniform(0.3, 1), 3)}
        if not optical and rnd.random() < 0.6:
            m["frame_name"] = "head"
        mounts.append(mount(a, **m))
    phys = {"target": P.IRIS_TARGETS[i % 4], "viewport_px": viewport, "theme": rnd.choice(THEMES), "gaze_dx": round(rnd.uniform(-1, 1), 3),
            "gaze_dy": round(rnd.uniform(-1, 1), 3), "ambient_lux": round(rnd.random(), 3), "activity_pulse": round(rnd.random(), 3),
            "eye_index": rnd.choice([0, 1])}
    return {"state": {"schema": "skin-mount-v2", "skin": sk, "mounts": mounts}, "phys": phys,
            "pts": [[round(rnd.uniform(-1, 1), 4), round(rnd.uniform(-1, 1), 4)] for _ in range(6)],
            "events": [{"kind": "pointer_contact", "x": round(rnd.uniform(-1, 1), 4), "y": round(rnd.uniform(-1, 1), 4), "timestamp": float(i)}]}


def matrix_cases() -> list[dict]:
    """4 targets x 24/34/128/256 x light/dark x regular / heart / off-axis x lens worn / removed."""
    cases = []
    for target in P.IRIS_TARGETS:
        for v in SIZES:
            for theme in THEMES:
                for gi in (REGULAR, HEART, OFF_AXIS):
                    for worn in (False, True):
                        mounts = [mount(LENS), mount(HAIR, frame_name="head")] if worn else []
                        cases.append({"state": state(gi, mounts, skeleton=SKELETON if worn else None),
                                      "phys": {"target": target, "viewport_px": v, "theme": theme, "gaze_dx": 0.4, "gaze_dy": -0.2},
                                      "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905]], "events": []})
    return cases


@unittest.skipIf(NODE is None, "node binary not available")
class IrisProjectionNodeParityTests(unittest.TestCase):
    def _compare(self, cases: list[dict]) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            driver = Path(tmp) / "driver.mjs"
            driver.write_text(JS_DRIVER, encoding="utf-8")
            src, dst = Path(tmp) / "cases.json", Path(tmp) / "js.json"
            src.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
            subprocess.run(
                [NODE, str(driver), str(RUNTIME), str(src), str(dst)],
                check=True,
                timeout=1200,
                env={**os.environ},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            js = json.loads(dst.read_text(encoding="utf-8"))
        self.assertEqual(len(js), len(cases))
        disagreements = [i for i, c in enumerate(cases) if json.dumps(py_result(c), sort_keys=True) != json.dumps(js[i], sort_keys=True)]
        self.assertEqual(disagreements, [])

    def test_matrix_parity(self):
        cases = matrix_cases()
        self.assertEqual(len(cases), 4 * 4 * 2 * 3 * 2)
        self._compare(cases)

    def test_random_seed_differential_parity(self):
        rnd = random.Random(20261221)
        cases = [random_case(rnd, i, rnd.choice((16, 20, 24, 30, 34, 40, 47))) for i in range(1000)]
        rnd2 = random.Random(7)
        cases += [random_case(rnd2, i, rnd2.choice((64, 96, 128))) for i in range(24)]
        self._compare(cases)


if __name__ == "__main__":
    unittest.main()
