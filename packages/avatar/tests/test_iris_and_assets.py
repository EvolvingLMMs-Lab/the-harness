"""Ghost Bot v2 Milestone 3A: the offline native iris (`iris.py`) and open digital assets (`assets.py`).

Keys are derived from a counter, so every run sees the same thousand identities.
"""

from __future__ import annotations

import ast
from collections import OrderedDict
import copy
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
import unittest

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

from harness_avatar import assets as A  # noqa: E402
from harness_avatar import iris as I  # noqa: E402
from harness_avatar.embodiment import derive_birth_seed, ed25519_sign, public_key_from_seed  # noqa: E402

SOURCES = {name: PACKAGE_ROOT / "harness_avatar" / name for name in ("iris.py", "assets.py")}


def key(index: int) -> bytes:
    return hashlib.sha256(b"m3a-test-key:%d" % index).digest()


def pub(index: int) -> str:
    return public_key_from_seed(key(index)).hex()


def leaves(node, path=()):
    """Every path to a string or a number inside a JSON tree."""
    if isinstance(node, dict):
        for name in node:
            yield from leaves(node[name], (*path, name))
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from leaves(item, (*path, index))
    elif isinstance(node, (str, int, float)) and not isinstance(node, bool):
        yield path


def tampered(tree, path):
    """A copy of `tree` with the leaf at `path` changed by the smallest step its type allows."""
    out = copy.deepcopy(tree)
    node = out
    for step in path[:-1]:
        node = node[step]
    value = node[path[-1]]
    if isinstance(value, str):
        last = value[-1:] or "x"
        node[path[-1]] = value[:-1] + ("1" if last != "1" else "2")
    elif isinstance(value, float):
        node[path[-1]] = value + 1e-6
    else:
        node[path[-1]] = value + 1
    return out


def ellipse(**changes):
    return {"kind": "ellipse", "fill": "#336699", "cx": 0, "cy": 0, "rx": 10, "ry": 12, **changes}


def bezier(segments=None, **changes):
    if segments is None:
        segments = [
            {"op": "line", "to": [10, 0]},
            {"op": "quad", "c1": [12, 8], "to": [5, 10]},
            {"op": "cubic", "c1": [2, 12], "c2": [-2, 6], "to": [0, 0]},
        ]
    return {"kind": "bezier", "fill": "#AA5500", "start": [0, 0], "segments": segments, **changes}


def descriptor(**changes):
    return {"layers": [{"z": 10, "shapes": [ellipse(), bezier()]}], **changes}


class TrigTableTests(unittest.TestCase):
    def test_the_table_is_the_locked_one(self):
        self.assertEqual((I.TRIG_N, I.TRIG_SCALE, len(I.SIN_LUT)), (4096, 16777216, 4096))
        packed = struct.pack("<4096i", *I.SIN_LUT)
        self.assertEqual(hashlib.sha256(packed).hexdigest(), I.TRIG_LUT_SHA256)
        self.assertEqual(I.TRIG_LUT_SHA256, "a27c332f93dac7313e2e0ec04c25edbb1198e028f962645bb1daefa8ae3ffd4e")
        self.assertEqual((I.SIN_LUT[0], I.SIN_LUT[1024], I.SIN_LUT[2048], I.SIN_LUT[3072]),
                         (0, 16777216, 0, -16777216))

    def test_lookups_are_nearest_entry_and_periodic(self):
        self.assertEqual([I.lut_sin(0.0), I.lut_sin(math.pi / 2), I.lut_sin(math.pi), I.lut_sin(-math.pi / 2)],
                         [0.0, 1.0, 0.0, -1.0])
        self.assertEqual([I.lut_cos(0.0), I.lut_cos(math.pi / 2), I.lut_cos(math.pi)], [1.0, 0.0, -1.0])
        worst = 0.0
        for step in range(-9000, 9001):
            theta = step * 0.0017
            index = math.floor((theta / I.TAU) * 4096 + 0.5) & 4095
            self.assertEqual(I.lut_sin(theta), I.SIN_LUT[index] / 16777216)
            self.assertEqual(I.lut_cos(theta), I.SIN_LUT[(index + 1024) & 4095] / 16777216)
            worst = max(worst, abs(I.lut_sin(theta) - math.sin(theta)), abs(I.lut_cos(theta) - math.cos(theta)))
        self.assertLess(worst, math.pi / 4096 + 1e-7)  # half a table step
        self.assertEqual(I.lut_sin(1.25 + 5 * I.TAU), I.lut_sin(1.25))
        for bad in (float("nan"), float("inf"), True, "1", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                I.lut_sin(bad)

    def test_quantization_is_half_up_on_the_micro_grid(self):
        self.assertEqual([I.quantize_u6(value) for value in (0.0, 1.0, 0.1234564, 0.1234565, -0.0000005, -0.0000015)],
                         [0, 1000000, 123456, 123457, 0, -1])
        self.assertEqual([I.snap_u6(value) for value in (0.14, 0.1400000001, -0.0, 2)], [0.14, 0.14, 0.0, 2.0])
        self.assertEqual(math.copysign(1.0, I.snap_u6(-0.0000001)), 1.0)
        for bad in (float("nan"), float("-inf"), False, "0.5"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                I.quantize_u6(bad)

    def test_the_amplitude_sine_is_arithmetic_and_survives_where_the_table_reads_zero(self):
        worst = max(abs(abs(I.sin_pi_exact(step / 100000)) - abs(math.sin(math.pi * step / 100000)))
                    for step in range(-150000, 150001, 7))
        self.assertLess(worst, 4.4e-14)
        # Just inside 1/4096 of an integer the nearest table entry is zero; the amplitude must not jump to 1.
        x = 3.0 + 1 / 4096 - 1e-9
        self.assertEqual(I.lut_sin(math.pi * x), 0.0)
        c = 0.0068
        exact = c / math.sqrt(c * c + math.sqrt((I.sin_pi_exact(x) / math.pi) ** 2 + 1e-20))
        table = c / math.sqrt(c * c + math.sqrt((I.lut_sin(math.pi * x) / math.pi) ** 2 + 1e-20))
        self.assertAlmostEqual(exact, 0.399, places=3)
        self.assertGreater(table, 0.999)

    def test_prf_unit_is_the_first_eight_digest_bytes(self):
        seed = "ab" * 32
        expected = int.from_bytes(hashlib.sha256(f"{seed}:hue".encode()).digest()[:8], "big") / 2**64
        self.assertEqual(I.prf_unit(seed, "hue"), expected)
        values = {I.prf_unit(seed, f"t{n}") for n in range(500)}
        self.assertEqual(len(values), 500)
        self.assertTrue(all(0.0 <= value < 1.0 for value in values))
        with self.assertRaises(ValueError):
            I.prf_unit(b"ab", "hue")


# The 96 rare seeds of the frozen scan (seeds.mjs @ 02c032ae2389, 100000 keys) with the label the frozen
# describe() gives each: 3/4/5/6 lobes, P paired, H heart.
FROZEN_RARE = (
    "485b947cc179bf24e4ce8d95a63730d7e149404124cdfe9f7da3bcd426e09e2d5",
    "514e5dac08c821ac4a51975e94ad32005288a5731f949e23e90a280c3da3d1644",
    "91cca7eae664df3249c498363bd7425f36a43b5592ba91ba4452b79c84fff41e4",
    "00eec0d2807c2b185948d8cb2416e701804aa0b84815f2493287c7367fa96f8cP",
    "8fa8462533281da6e6ded8bcea3d961dad84bd936ef84e42a39c71ee52743704P",
    "7be4db54f76b9d24d6e851fff68e5cfe3c45663873217639c142aa7ec821eb375",
    "8685ea167b24e0eac8805285c1fdcee1fee7c98156c4e04be827744009c7cfba4",
    "7f70dbb521b1c25e95f13cb5675c6c21a0919a8e0f4dd34ae24c36885a1f70e56",
    "f0124f989afc62fca9d28f3a90843458d71d43e366555f56ca0d0d3628de8445P",
    "05d33be70a6e2afe3c0d54164b70a456f0f9e8b5ef2b7603b0c36c4c0efec28dP",
    "69783cec44f4e1c29e7701e01e1d6b40f51c17c32bc1a75525409ba207c21af75",
    "77ce3fa608fd053cf487ca77b41d1e2cf4043d68d5f58d770e066cf1db52a75a4",
    "ed5be1c11f69533325c5f79bfb1ee80d4a075d0aa0a3e7052a0a21c4b5f78e85H",
    "b50c2da59b0850c5e219affecf1145b6544bcfbce601973f77f4eab8b06a92c75",
    "b43facbd03e22cd2c0255c666a3a8e6409d1a18cc0820f9ecfa7dd41b8f3bd245",
    "cc77c4c69ba21dae71f638aa43779b46d1c72652b70bc365d02ee907fcf5dcb93",
    "75f6f637f73b5b8c49a98a807ea5fe1cb9169253c3f50095aa24a553676e06393",
    "b9fbcaf542f91fb3c82e2803956e2024acec98256eae039be929e5437239f59e3",
    "10fcdd83199d4e3a9564a45893444eceaab77f8b160398edce7eecbbabfed4753",
    "11349558d3536c513c75b118513ab64e1e7fb2166b33bc0ea8518905af6872b24",
    "15dfda6a09358601503b4e09051aba29459ad225dfa83de269cc1dc004b88dcb4",
    "484ea3fdeaff5235a36b490b8a77af920d08c18f051c9b9e805c2eac089b35cf3",
    "92bcbf9fe724b5cad7d9ff82f318848847a5a1c6de0875c0ac173987b857dba2H",
    "21b4869c8c6235ca624dbf5df681f3f99efd72f5e5344ed06ada9302b1b9db4f3",
    "6bbc769e81cef9e8f9b7e5ef62f7bd938f44edc26186b1b30de45060118000b73",
    "1bfa7b2a3b40d0f185fce8d26a284aba6575a3cb38d3e42bc8d57a5831d92a5a3",
    "afba66e2b33a929d0823204dc8b2c183a808e14499d6ea07eb21308e732ee0ee5",
    "259fc6de968b57d1c21afa615d261c2fda316f036c3ae2250a9a74c509bfb15c5",
    "f564df730a34a3797b496d3ee5db1107978bfd489013247d97aa0ec959bf2b3f5",
    "4c91cca18c4cb6eb55057ccb54211bc06e2018d73acc11d16bedb3aac39163895",
    "49ce57a28df8b2afe220eeac0143e364f9461a3981ef7dcca31bf13f0ec5d6f93",
    "be54835da01a77de5c8e259c49ef0afa5051a336069e499cb7e78883fbde93805",
    "0bec511007487e74e0a89ec204efafdb22ef3630a51b4415615997a5443485963",
    "4930ee9b26ff005061980c7f20b7210a955583ea6564919341fef409c371eb954",
    "c5d103ab07580c85605e984f640ed22892ac3bad9dec709d07e10953235c9f584",
    "1f9cbf0779c4de137a84e022b0951de19c97c865d8d04d013143b5397348d9f34",
    "bd34b52792ed585ff4e3eda235f6627c1215e13e765b3840f2b9371c1cfc3c126",
    "3f963b9666a2fa6800ee7c2d5d44ed84cbf6f4cb6708172cc69e11493f86cbb03",
    "72cbe52234427a744cd47c0c4af648c2f8ed431240e0c8deea0ef19ce5dfc5c05",
    "d99580adf40be830f9fb15bbd08ffc86551b27dd1da23bc67b7a6b3aa291358e3",
    "cac7055cb848167c51ad5c15fc1668cf0e2fa2cad41dfe1c2ebe3eb1767296b26",
    "43bfa772c18aa69c02f10feb679384168d92de99920be431411bbedb4209df573",
    "5ebe7747b1ec2edab2a83ab4cf06edd3fdb2e3f6d0f5158ec103a44420f4432a5",
    "f6eb095945ca99e70f38514f043b17a51b82700382224bd03464c2e4ac3be8d44",
    "7257bc948d51aa0d11fd3bb0565bd12131d6bafbb7ee71e148d9236465d9711d4",
    "9e2ea98168c0ac5a8e9b1e4ad420cb46c3c255f518dd360d21e5f75bcb8ede793",
    "1938eec00c652b952ace8a318d5b1c7ad6be7a7ab567057affe100bb29447b87P",
    "9dd512274d542ee3922c496686756b95d9daf3feaea7a445fe3d7044fb0381b16",
    "84acd6f3742a511c86a190e81571976d76644897e4b1a0ba224da54f89919725P",
    "11ca306244e14becdef4eb0285b2d1acaab90363a0599320ccb03704c3449c036",
    "e0dea167559231e794e3d677e91e4e2cbb71e9f78b23e0edb3df3be5b9995d9d4",
    "b4526bedfaffc1392a2c5ab5f77c5a07ea39b63ffb557241bc3bc830f4b0d3c36",
    "e192824c464fcf4906a2d06cd44bef31c12a43518e510a2e8ffcb70592da774b6",
    "a26f0c5d933c0f726bdec489358b9f9ff173746524861d792b63f537c3dac42f6",
    "ccfcd8553cd46938b81bb39fa5ca5dc3ca1c228c3bdc6662b175e040823007d05",
    "bbc9f7d5ad422b905ae4672a28155155cee6c7a613824eac6186369831161197P",
    "4f9a719721cd89de17dd8b1977c48cf470b8305030acfd46182abf92b914188d5",
    "854933577ca483dcb561905b7a57f3ef0797b0d7669783fe118f1396aa03d11c6",
    "20237f98d616c60081e2c0c31185cb747abf9c161fe035b6484bb228c3f6bcee6",
    "00122ecce673e7e327c3cdd2306137c8bec943ba7636d56bbfec7a1894066b026",
    "224b2a586a3bc5f820750d1ea7db273210630f8e8392afe71d81d91f2ec2c1ac3",
    "14fe45a82645dc9b1f05ff51ffcd00e1032a2743ecc6db652670bd5afcd7a461H",
    "091959365ae027d6ef4af7796bce6a59c59bd6184f73e7223def47705a36ab284",
    "a5afd6f5cc22d7e1809bf51ca6bcb70d5b1ff308fb16670f35458742a4e7c172H",
    "4466b8237ac0e81c29ca89987ac1c6a5af236de1b0f363f80ead1b97045e8dba3",
    "79503f424fdaa9b2b1ce02bb2918c7c585bb30da256c11a0bb5f7710845d2b1d4",
    "cbe00e4904f23cba391be82732f31594892baca82af4f79fc1d348cd322321333",
    "95cf42a38ef6eac1e87ca0334c75ee303d1d9bc952c5f31702291d36121d53955",
    "c95860210cab701eeed6269d940c48f53fc2dd84b016cfb003638af8d4f173ca5",
    "2de628b78d7158b747332d2a0e4fadcf609add494d2aeb6ce1ee28769ce3d28e5",
    "67326cada9960422930663069d86326efb3f5e5cb2c53e604ab95858f1b7eff65",
    "ea54194bbcafc1b69aa0ad0f3bc9bebaca2c0461c2d4bd16bae916e5abbfdd105",
    "dd2a41bb578e934f21e6818e29343de258596c1cb6778240c08d045b204cc7c96",
    "0c6303589073fcebe53f74093e8de2f65295bcc8c236e2a320947d56c063beb04",
    "7de1ec9d52f1ee1741c0621efba0163db78a5b54455193c23e5c237c976f91a34",
    "6830c08d60c9cd444c7919e9488343f9424a1530a239e097afacbc4e66487a836",
    "6caf6ea19e57a8a0fc9808c922cdde3d311abd3f9e525e5e023cb6fdbd6952214",
    "11c88dbb8b68f1b20297233476da5fb9167536492d68a2fe83ac2162c189eeb36",
    "085acd5cac96d6edef4dc9abb1b910d124f41552d98790b9a09e5317dca0db905",
    "daf9604ef34d285ed22a5b4473b764a27f639adbcd341d9c81e1e5c5809aee1bH",
    "f920be8d135dbeb0d8ba4afc50f83ff3c2e2ecf98bf6119be91450e5e7622ba03",
    "a656fa2aea6511626c95fbbd360fd49606de88f20207fdee51462c16a8062af84",
    "1e48d51ae9e51c443c6df604058afa44f0b024354fb6496297e136560f4c224bH",
    "3e91bc90c47cb2a03920705d6208f39a611ae6f5df64f2ac466fb3f04d47e9ac4",
    "090febd932a4dee4cc9530749723cafe95107c3f95440daa990053a435dee97c5",
    "16701bb1749444b6aad574f8df849ac937db40001f370e729ddb7aa2e0195b255",
    "0314ebe13a8e73a156ac1c28cc2223b1ad832342ff535aa87b523b6c0fe078624",
    "3ef72dfdd8e19f4f9d24f7d036e1a4d4a152b5abc84bb7879c1884615eb14dd7H",
    "ddd0c00c6081e5948babafeede8a2df9e4ec72db2b078d79734d73c0b142eb165",
    "ff0145c60b1c85d98215eeb83189318ad663825313ef7b2f2a01567c30404d6b3",
    "2774f7ecb413ed84429212777aae159eb130de93d140331e77b503c60da5908e4",
    "d7d830b1d13895fdc403760d5f8c75e9f17075b22945d1c39ce3eda4bd10cd3e3",
    "d039846aa9ea4506872d9d6ce52ffeaedfc1493a45b0f2a3903a3fd3d177e54c3",
    "cc592bfcc7c5d0ef4a047cd72293214fa6013b6b179263a4d447e5af7c13b6284",
    "3a62ec56d6697b0bae827c44811ea61615c9021a260f8a38032dfee4bd1340d73",
    "6f6d4a092957436642fe834e2504f35a704cc25b7b1070e5bd48e5acd60857754",
)
# The first twelve everyday seeds of the frozen gallery: all plain round-to-oval pupils.
FROZEN_DAILY = (
    "c52df2368f4cbea6909d0e9e29459345506726e06633b3eefc7236ea6c742364",
    "bd5f439488ce172a7b0b9970eacc211f2693deb1c73c795be9e2289e55b9e151",
    "54397226049eebe3e2b22b6361f4258d3966a6c183f02f278a61bcee8a1ed30f",
    "8c5209d8f40ac58822370d874bed7ce6a689cf906695999df7b76b5e334e52c7",
    "b5eb4ce61e9a6a433ca0b7800af4c5513271cc8d8ec79067239ea14fcb187ad9",
    "571dda8edb19dc83e1d0ee7860129679cea9efd560c95be12d9c9c9c34f5ffb6",
    "0061be7ed9efb04ca78a8af6fe60c0d1db942b67e8bef582530ecaa999114cf4",
    "f2041b86ca14b092079ebdfe899d33accfa4ed4dc08c3ae93c455e602deba0f4",
    "9d4e0150d391d6d1d70cda607bdbf31a70ed566692b01880f51cb1b656d6c896",
    "720ceb27f60f49516a8cc685eb85240d8f3f4a3cb2f694b5b781c4920c35947b",
    "8ab2042435b2acfb02d38b9c7e61dbffbe2b3336a37e45ce45f0809da1f62cf0",
    "48402f78ad80ee0572d23718cc7b865a3a39738db806a6109405dae7819d6924",
)
# Frozen radius(g, tau * i / 8) for two everyday seeds, a heart, a five-point star, a paired and a six-lobed pupil (Math.sin / Math.cos).
FROZEN_RADII = {
    "c52df2368f4cbea6909d0e9e29459345506726e06633b3eefc7236ea6c742364": (
        0.27740742212013786, 0.2814627651809915, 0.2844720978962533, 0.2856228737343928,
        0.2776141013867584, 0.28276955472193255, 0.28312960461535996, 0.2849886855117537,
    ),
    "f2041b86ca14b092079ebdfe899d33accfa4ed4dc08c3ae93c455e602deba0f4": (
        0.28548817065703525, 0.29115038996263254, 0.30862415361948686, 0.28570052368201604,
        0.2831275631231808, 0.29713800277373625, 0.2793126999032863, 0.28813839160553034,
    ),
    "ed5be1c11f69533325c5f79bfb1ee80d4a075d0aa0a3e7052a0a21c4b5f78e85": (
        0.3707138181678195, 0.3204702114908687, 0.3224179614222009, 0.29474989329033335,
        0.38024095167207733, 0.3609957964941012, 0.16351976356764059, 0.3414097277729081,
    ),
    "485b947cc179bf24e4ce8d95a63730d7e149404124cdfe9f7da3bcd426e09e2d": (
        0.30432132471262674, 0.2545722635145134, 0.3652807782426972, 0.275629572850558,
        0.27337763034695584, 0.3439118295869712, 0.25793457047228824, 0.32097391946999676,
    ),
    "00eec0d2807c2b185948d8cb2416e701804aa0b84815f2493287c7367fa96f8c": (
        0.2955376846804754, 0.28489841438385016, 0.30166521158953225, 0.2704878274036707,
        0.2954282505534963, 0.30109169085460463, 0.18896489619576473, 0.28655249777297204,
    ),
    "7f70dbb521b1c25e95f13cb5675c6c21a0919a8e0f4dd34ae24c36885a1f70e5": (
        0.34339174629549185, 0.3015899926510559, 0.2532000296087265, 0.30741455655499933,
        0.3414590299615536, 0.3080149020549842, 0.24416404949744694, 0.3106897959231694,
    ),
}
# Frozen ray(g, 0.3) and uv(g, line, 0.37) of the heart above.
FROZEN_RAY = {"edge": 0.3599987786686595, "k": -0.043427779383889614, "twist": 0.044216133862529844, "q": 0.15957331293389565, "wide": 0.9789791476903079, "slim": 0.023849737024455676, "cut": 0.6907720661531638, "grain": 0.8972703512434014, "tip": 0.6356054449935062, "tint": 0.283623827828011}
FROZEN_UV = [0.934122070655982, 0.8950914152980003]
# A frozen seed whose dye is taken almost wholly off axis (drift 0.947): atlas coordinates on the line at 0.3, at 0.37 and 1.
DRIFT_SEED = "dd2a41bb578e934f21e6818e29343de258596c1cb6778240c08d045b204cc7c9"
FROZEN_DRIFT_UV = {0.37: (0.8244610161394076, 0.2649948786877151), 1.0: (0.8042881485687146, 0.2745707468424483)}
# Frozen gene() of the same heart: every key that involves no trigonometry is reproduced bit for bit.
FROZEN_HEART_GENE = json.loads(
    '{"tilt": -0.11779052734375, "core": 0.32314203643798833, "aspect": 1.1874148059994192, "lift": 0.2733001003332188, "slant": -0.06786905862416366, "inward": 1.346058301972937, "outward": 0.42397980815869213, "neck": 3.165826416015625, "lip": 8.01995849609375, "foot": 2.1255126953125, "a3": 0.8287810575548391, "b3": 0.0036588232692287134, "a4": 4.466137127029423, "b4": 0.0036514625437855763, "a5": 3.4980035022750977, "b5": 0.0034061468349248086, "a6": 6.163390995025642, "b6": 0.006127414160819674, "warp": 0.08877113342285156, "edge": 0.7559131622314453, "longitude": 0.9271697998046875, "v": 0.8818511962890625, "turn": 0.7709212197117775, "span": 0.031074905395507814, "phase": 0.8287331206552176, "curl": 0.07167205810546876, "haze": 0.1475372314453125, "grain": 0.9064483642578125, "cut": 0.2891693115234375, "mist": 0.363433837890625, "mineral": 0.6274871826171875, "growth": 0.9024200439453125, "stain": 0.164215087890625, "salt": 3052899973, "bloom": 0.5567169189453125, "rare": true, "heart": true, "m": 0.949190488072191, "u": 0.9271697998046875, "s": 0.03107492736825923, "drift": 5.123839777792072e-07}'
)

LABEL_CODE = {"三叶": "3", "四芒": "4", "五星": "5", "六瓣": "6", "双瓣": "P", "爱心": "H"}
HEART_SEED = list(FROZEN_RADII)[2]
# The strength `m` the frozen look measures on four frozen seeds that stay below saturation: two plain, a pair, a heart.
FROZEN_STRENGTH = {
    "bd5f439488ce172a7b0b9970eacc211f2693deb1c73c795be9e2289e55b9e151": 0.029128342780950577,
    "54397226049eebe3e2b22b6361f4258d3966a6c183f02f278a61bcee8a1ed30f": 0.04875289658807819,
    "8fa8462533281da6e6ded8bcea3d961dad84bd936ef84e42a39c71ee52743704": 0.5641216675178328,
    "92bcbf9fe724b5cad7d9ff82f318848847a5a1c6de0875c0ac173987b857dba2": 0.6997589134185347,
}
# Contours with hand-set round values, wider than any seed yields, and what the frozen `describe` reads on them
# (node, field.mjs @ b44baed90909). Each is decided by a part of the measurement that no frozen seed reaches.
FROZEN_READINGS = (
    # the right shoulder is highest past the seventh of the sixty-four samples
    ({"tilt": -0.1, "core": 0.3, "aspect": 1.06, "lift": 0.08, "slant": 0.07, "inward": 0.79, "outward": 0.34,
      "neck": 2.2, "lip": 6, "foot": 2.7, "a3": 2.1, "b3": 0.02, "a4": 1.4, "b4": 0.15, "a5": 6.2, "b5": 0.11,
      "a6": 5.3, "b6": 0.02, "warp": 0.04, "edge": 0.73}, "双瓣", False, 0.8502902194555839),
    # the lower tip lies outside the refined arc
    ({"tilt": -0.35, "core": 0.3, "aspect": 0.87, "lift": 0.17, "slant": -0.17, "inward": 0.39, "outward": 0.1,
      "neck": 3.1, "lip": 4.6, "foot": 3.1, "a3": 1.2, "b3": 0.03, "a4": 3.3, "b4": 0.13, "a5": 0.5, "b5": 0.09,
      "a6": 0.5, "b6": 0.16, "warp": 0.09, "edge": 0.92}, "爱心", True, 0.7820904092628096),
    # the strongest harmonic is not the third, and is weak enough beside the residual for the notch to pair the lobes
    ({"tilt": -0.37, "core": 0.3, "aspect": 0.99, "lift": 0.27, "slant": 0.07, "inward": 0.21, "outward": 0.2,
      "neck": 1.1, "lip": 10.1, "foot": 2.3, "a3": 4.7, "b3": 0.08, "a4": 0.5, "b4": 0.07, "a5": 1.1, "b5": 0.23,
      "a6": 6.3, "b6": 0.13, "warp": -0.03, "edge": 1.07}, "双瓣", False, 0.9742316098631711),
    # the cleft, the right shoulder and the tip each sit on the first or last sample of their window
    ({"tilt": -0.58, "core": 0.3, "aspect": 1.1, "lift": 0.33, "slant": -0.08, "inward": 1.2, "outward": 0.16,
      "neck": 2.3, "lip": 6.8, "foot": 3.2, "a3": 0.4, "b3": 0.16, "a4": 1.2, "b4": 0.34, "a5": 3.7, "b5": 0.24,
      "a6": 1.9, "b6": 0.26, "warp": 0, "edge": 0.93}, "爱心", True, 1.0),
    ({"tilt": -0.18, "core": 0.3, "aspect": 1.05, "lift": 0.04, "slant": 0.2, "inward": 0.63, "outward": 0.13,
      "neck": 1.1, "lip": 9.1, "foot": 4.3, "a3": 1.4, "b3": 0.08, "a4": 0.2, "b4": 0.06, "a5": 5.8, "b5": 0.1,
      "a6": 0.4, "b6": 0.26, "warp": -0.07, "edge": 0.67}, "双瓣", False, 0.9333212357115294),
    ({"tilt": -0.03, "core": 0.3, "aspect": 1.1, "lift": 0.16, "slant": 0.18, "inward": 0.21, "outward": 0.57,
      "neck": 3.1, "lip": 10.7, "foot": 4, "a3": 5.5, "b3": 0.19, "a4": 1.9, "b4": 0.13, "a5": 2.1, "b5": 0.04,
      "a6": 2.2, "b6": 0.22, "warp": -0.04, "edge": 1.04}, "爱心", True, 0.7571440198702423),
)
# gene keys that involve no trigonometry at all, and those that carry one of the five contour amplitudes
EXACT_KEYS = ("tilt", "core", "neck", "lip", "foot", "a3", "a4", "a5", "a6", "warp", "edge", "longitude", "v", "turn",
              "span", "phase", "curl", "haze", "grain", "cut", "mist", "mineral", "growth", "stain", "salt", "bloom",
              "u", "s", "drift")
AMPLITUDE_KEYS = ("aspect", "lift", "slant", "inward", "outward", "b3", "b4", "b5", "b6")


class GenomeTests(unittest.TestCase):
    def test_the_genome_lays_the_frozen_gene_keys_flat_beside_its_digests(self):
        genome = I.derive_iris_genome(FROZEN_DAILY[0])
        wire = genome.to_dict()
        self.assertEqual(list(wire), ["schema", "seed_hex", "atlas_id", "atlas_spec_sha256", "trig_lut_sha256", *I.GENE_KEYS])
        self.assertEqual(I.CONTOUR_KEYS, ("tilt", "core", "aspect", "lift", "slant", "inward", "outward", "neck", "lip", "foot",
                                          "a3", "b3", "a4", "b4", "a5", "b5", "a6", "b6", "warp", "edge"))
        self.assertEqual(set(I.GENE_KEYS), set(EXACT_KEYS) | set(AMPLITUDE_KEYS) | {"rare", "heart", "label", "m"})
        self.assertEqual((wire["schema"], wire["seed_hex"], wire["atlas_id"], wire["trig_lut_sha256"]),
                         ("iris-genome-v2", FROZEN_DAILY[0], "atlas-natural-v7", I.TRIG_LUT_SHA256))
        self.assertEqual(wire["atlas_spec_sha256"], "ccef2b4eb61f478448fe5321af908127933727f8cee98bc6e34ed6c34dba7eb3")
        self.assertEqual(json.loads(json.dumps(wire)), wire)
        self.assertEqual((genome["core"], genome.label, genome.rare, genome.heart),
                         (wire["core"], wire["label"], wire["rare"], wire["heart"]))
        self.assertEqual(I.derive_iris_genome(FROZEN_DAILY[0]), genome)  # a pure function of the seed
        for bad in ("ab" * 31, "AB" * 32, "zz" * 32, 5, None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                I.derive_iris_genome(bad)

    def test_the_seed_is_read_as_sixteen_words(self):
        seed = "".join(f"{n:04x}" for n in (0, 1, 2, 3, 32768, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 65535))
        g = I.derive_iris_genome(seed)
        tau = 2 * math.pi
        self.assertEqual((g["longitude"], g["v"], g["turn"], g["span"]), (0.0, 1 / 65536, tau * 2 / 65536, 0.021 + 0.031 * 3 / 65536))
        self.assertEqual((g["haze"], g["grain"], g["cut"], g["mist"]), (0.5, 7 / 65536, 8 / 65536, 9 / 65536))
        self.assertEqual((g["mineral"], g["growth"], g["stain"], g["bloom"]), (10 / 65536, 11 / 65536, 12 / 65536, 65535 / 65536))
        self.assertEqual((g["phase"], g["curl"], g["salt"]), (tau * 13 / 65536, 0.34 * (14 / 65536 - 0.5), int(seed[-8:], 16)))
        drift = 1 / (1 + ((5 / 65536 - 0.5) / 0.0125) ** 4)
        self.assertEqual((g["drift"], g["u"], g["s"]), (drift, g["longitude"], g["span"] * (1 + 1.38 * drift)))
        v = [(n + 0.5) / 65536 for n in (0, 1, 2, 3, 32768, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 65535)]
        self.assertEqual((g["tilt"], g["core"], g["neck"], g["lip"], g["foot"], g["warp"], g["edge"]),
                         ((v[13] - 0.5) * 0.32, 0.279 + 0.045 * v[6], 1 + 2.4 * v[11], 3 + 8 * v[10], 1.6 + 3.2 * v[12],
                          0.19 * (v[5] - 0.5), 0.62 + 0.47 * v[8]))
        self.assertEqual((g["a3"], g["a4"], g["a5"], g["a6"]), (tau * v[13], tau * v[14], tau * v[15], tau * v[6]))

    def test_the_gene_of_a_frozen_heart_is_reproduced(self):
        g = I.derive_iris_genome(HEART_SEED)
        for name in EXACT_KEYS:
            with self.subTest(key=name):
                self.assertEqual(g[name], FROZEN_HEART_GENE[name])          # bit for bit
        for name in AMPLITUDE_KEYS:
            with self.subTest(key=name):
                self.assertAlmostEqual(g[name] / FROZEN_HEART_GENE[name], 1.0, delta=1e-9)   # the amplitude polynomial
        self.assertEqual((g["rare"], g["heart"], g["label"]), (True, True, "爱心"))
        self.assertAlmostEqual(g["m"], FROZEN_HEART_GENE["m"], delta=2e-3)
        # The five amplitudes sit between 0 and 1 and reach the contour only through these keys.
        self.assertGreater(g["inward"], 0.5)
        self.assertLess(I.derive_iris_genome(FROZEN_DAILY[0])["inward"], 0.05)

    def test_the_frozen_scan_is_reproduced_label_for_label(self):
        counts: dict[str, int] = {}
        for entry in FROZEN_RARE:
            g = I.derive_iris_genome(entry[:64])
            with self.subTest(seed=entry[:8]):
                self.assertEqual((g.rare, LABEL_CODE.get(g.label), g.heart), (True, entry[64], entry[64] == "H"))
            counts[entry[64]] = counts.get(entry[64], 0) + 1
            self.assertEqual(I.describe_pupil_contour(g), {key: g[key] for key in ("rare", "heart", "label", "m")})
        self.assertEqual((len(FROZEN_RARE), len(set(FROZEN_RARE))), (96, 96))
        self.assertEqual(counts, {"5": 23, "4": 23, "P": 7, "6": 14, "H": 7, "3": 22})
        for seed in FROZEN_DAILY:
            g = I.derive_iris_genome(seed)
            with self.subTest(daily=seed[:8]):
                self.assertEqual((g.rare, g.heart, g.label), (False, False, "圆椭圆"))
                self.assertLess(g["m"], 0.5)

    def test_the_measurement_follows_the_frozen_one_off_the_frozen_labels(self):
        for seed, strength in FROZEN_STRENGTH.items():
            with self.subTest(seed=seed[:8]):
                self.assertAlmostEqual(I.derive_iris_genome(seed)["m"], strength, delta=5e-4)
        for contour, label, heart, strength in FROZEN_READINGS:
            with self.subTest(tilt=contour["tilt"]):
                reading = I.describe_pupil_contour(contour)
                self.assertEqual((reading["rare"], reading["label"], reading["heart"]), (True, label, heart))
                self.assertAlmostEqual(reading["m"], strength, delta=5e-4)

    def test_radii_stay_within_the_table_resolution_of_the_frozen_curve(self):
        for seed, frozen in FROZEN_RADII.items():
            g = I.derive_iris_genome(seed)
            for i, expected in enumerate(frozen):
                with self.subTest(seed=seed[:8], i=i):
                    self.assertAlmostEqual(I.eval_pupil_radius(g, I.TAU * i / 8), expected, delta=3e-4)
            self.assertEqual(I.eval_pupil_radius(g.to_dict(), 1.25), I.eval_pupil_radius(g, 1.25))
            self.assertEqual(I.eval_pupil_radius(g, 1.25 + 3 * I.TAU), I.eval_pupil_radius(g, 1.25))
        with self.assertRaises(ValueError):
            I.eval_pupil_radius("genome", 0.0)
        with self.assertRaises(ValueError):
            I.eval_pupil_radius(I.derive_iris_genome(HEART_SEED), float("nan"))

    def test_the_contour_is_one_expression_with_no_shape_switch(self):
        tree = ast.parse(SOURCES["iris.py"].read_text(encoding="utf-8"))
        functions = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        for name in ("_contour", "_radius"):
            branching = [type(node).__name__ for node in ast.walk(functions[name])
                         if isinstance(node, (ast.If, ast.IfExp, ast.Compare, ast.BoolOp, ast.Match, ast.While, ast.Try))]
            with self.subTest(function=name):
                self.assertEqual(branching, [])
        read = {node.slice.value for node in ast.walk(functions["_radius"])
                if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant)}
        self.assertEqual(read, set(I.CONTOUR_KEYS))       # every coefficient takes part in every outline, and nothing else does
        powers = [node for node in ast.walk(tree) if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow)]
        exponents = [node.right.value for node in powers if isinstance(node.right, ast.Constant)]
        self.assertEqual(len(exponents), len(powers))     # every exponent is a literal, so the bound below is complete
        self.assertTrue(all(isinstance(value, int) and value <= 64 for value in exponents), exponents)
        calls = [node.func.attr for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)]
        self.assertNotIn("pow", calls)
        # What the contour measures as is never an input to it.
        heart = I.derive_iris_genome(HEART_SEED).to_dict()
        relabelled = {**heart, "rare": False, "heart": False, "label": "圆椭圆", "m": 0.0}
        self.assertEqual([I.eval_pupil_radius(relabelled, t / 7) for t in range(44)],
                         [I.eval_pupil_radius(heart, t / 7) for t in range(44)])

    def test_two_thousand_keys_give_distinct_genomes_and_almost_all_are_plain(self):
        seeds = [derive_birth_seed(public_key_from_seed(key(index))) for index in range(2000)]
        self.assertEqual(len(set(seeds)), 2000)
        genomes = [I.derive_iris_genome(seed) for seed in seeds]
        self.assertEqual(len({json.dumps(genome.to_dict(), sort_keys=True) for genome in genomes}), 2000)
        labels = {"圆椭圆", *LABEL_CODE}
        rare = 0
        for genome in genomes:
            self.assertIn(genome.label, labels)
            self.assertEqual(genome.rare, genome.label != "圆椭圆")
            self.assertTrue(0.0 <= genome["m"] <= 1.0 and 0.0 <= genome["drift"] <= 1.0)
            rare += genome.rare
            for step in range(0, 64, 4):
                radius = I.eval_pupil_radius(genome, I.TAU * step / 64)
                self.assertTrue(0.05 < radius < 0.95, (genome.seed_hex, step, radius))
        self.assertLessEqual(rare, 10)     # the frozen scan finds 96 in 100000; half a percent leaves room for chance

    def test_rays_and_atlas_coordinates_follow_the_frozen_look(self):
        for i, j, s, expected in ((0, 13, 0, 0.7709077585022897), (3, 13, 3052899973, 0.15389306331053376),
                                  (104, 105, 4294967295, 0.12922262283973396), (210, 211, 2147483648, 0.5475152570288628),
                                  (12, 45, 1, 0.058199371909722686)):
            with self.subTest(hash=(i, j, s)):
                self.assertEqual(I._random2(i, j, s), expected)       # Math.imul arithmetic, bit for bit
        g = I.derive_iris_genome(HEART_SEED)
        line = I.eval_iris_ray(g, 0.3)
        self.assertEqual(set(line), {"t", "edge", "k", "twist", "q", "wide", "slim", "cut", "grain", "tip", "tint"})
        self.assertEqual((line["t"], line["edge"]), (0.3, I.eval_pupil_radius(g, 0.3)))
        tolerance = {"edge": 3e-4, "k": 1e-4, "twist": 1e-4, "q": 1e-4, "wide": 5e-3, "slim": 5e-3, "cut": 5e-3, "grain": 5e-3,
                     "tip": 1e-3, "tint": 3e-3}
        for name, delta in tolerance.items():
            with self.subTest(key=name):
                self.assertAlmostEqual(line[name], FROZEN_RAY[name], delta=delta)
        u, v = I.eval_atlas_uv(g, line, 0.37)
        self.assertAlmostEqual(u, FROZEN_UV[0], delta=1e-4)
        self.assertAlmostEqual(v, FROZEN_UV[1], delta=1e-4)
        # At the pupil edge and at the limb the coordinates differ, and a plain dict is read like the genome itself.
        self.assertNotEqual(I.eval_atlas_uv(g, line, 0.0), I.eval_atlas_uv(g, line, 1.0))
        self.assertEqual(I.eval_iris_ray(g.to_dict(), 0.3), line)
        # One full turn later the line is the same line: the noise cells wrap.
        again = I.eval_iris_ray(g, 0.3 + I.TAU)
        for name in ("wide", "slim", "cut", "grain", "tip", "tint", "q"):
            with self.subTest(turn=name):
                self.assertAlmostEqual(again[name] - (1.0 if name == "q" else 0.0), line[name], delta=1e-9)
        drifting = I.derive_iris_genome(DRIFT_SEED)
        self.assertAlmostEqual(drifting["drift"], 0.9472252965574537, delta=1e-12)
        for f, (u, v) in FROZEN_DRIFT_UV.items():
            with self.subTest(drift=f):
                got = I.eval_atlas_uv(drifting, I.eval_iris_ray(drifting, 0.3), f)
                self.assertAlmostEqual(got[0], u, delta=1e-4)
                self.assertAlmostEqual(got[1], v, delta=1e-4)


class SkinTests(unittest.TestCase):
    def test_a_skin_is_issued_and_verified_offline(self):
        skin = I.create_iris_skin(key(1))
        self.assertEqual((skin.schema, skin.pubkey_hex), ("iris-skin-v2", pub(1)))
        self.assertEqual(skin.seed_hex, derive_birth_seed(public_key_from_seed(key(1))))
        self.assertEqual(skin.iris_genome, I.derive_iris_genome(skin.seed_hex))
        self.assertEqual((skin.bound_asset_opt, skin.witness_ext), (None, None))
        self.assertEqual((skin.skeleton_3d.names, skin.skeleton_3d.optical_frames),
                         (("root", "iris.0", "iris.1"), ("iris.0", "iris.1")))
        self.assertTrue(I.verify_iris_skin(skin))
        self.assertEqual(I.create_iris_skin(key(1)), skin)  # no clock, no randomness
        wire = json.loads(json.dumps(skin.to_dict()))
        self.assertEqual(set(wire), {"schema", "pubkey_hex", "seed_hex", "iris_genome", "skeleton_3d",
                                     "bound_asset_opt", "skin_hash", "signature_hex"})   # no witness: no key
        self.assertTrue(I.verify_iris_skin(wire))
        self.assertEqual(I.IrisSkin.from_dict(wire), skin)
        self.assertNotEqual(I.create_iris_skin(key(2)).skin_hash, skin.skin_hash)

    def test_the_optional_fields_are_signed_too(self):
        plain = I.create_iris_skin(key(1))
        bound = {"render": {"mime": "image/png", "sha256": "cd" * 32, "uri": "assets/eye.png"},
                 "vector": {"mime": "image/svg+xml", "sha256": "ef" * 32}}
        full = I.create_iris_skin(key(1), bound_asset_opt=bound, witness_ext={"seen_by": ["k1", "k2"], "weight": 0.5})
        empty = I.create_iris_skin(key(1), witness_ext={})
        self.assertTrue(I.verify_iris_skin(full) and I.verify_iris_skin(empty))
        self.assertEqual((full.to_dict()["bound_asset_opt"], full.to_dict()["witness_ext"], empty.to_dict()["witness_ext"]),
                         (bound, {"seen_by": ["k1", "k2"], "weight": 0.5}, {}))
        self.assertTrue(I.verify_iris_skin(json.loads(json.dumps(full.to_dict()))))
        self.assertEqual(len({plain.skin_hash, full.skin_hash, empty.skin_hash}), 3)
        self.assertFalse(I.verify_iris_skin(replace(plain, witness_ext={})))
        self.assertFalse(I.verify_iris_skin(replace(full, bound_asset_opt=None)))
        self.assertFalse(I.verify_iris_skin(replace(full, witness_ext={"seen_by": ["k1", "k3"], "weight": 0.5})))
        png = {"mime": "image/png", "sha256": "cd" * 32}
        for bad in ({}, ["a"], {"render": "eye.png"}, {"render": {"mime": "image/png"}}, {"render": {**png, "sha256": "CD" * 32}},
                    {"render": {**png, "mime": "text/html"}}, {"render": {**png, "inline": "<svg/>"}},
                    {"render": {**png, "uri": "javascript:alert(1)"}}, {"render": {**png, "uri": "data:image/png;base64,AAAA"}},
                    {"a b": png}, {f"m{n}": png for n in range(9)}):
            with self.subTest(bound=bad), self.assertRaises(ValueError):
                I.create_iris_skin(key(1), bound_asset_opt=bad)
        for bad in ({"blob": b"x"}, {"n": float("nan")}, {1: "x"}, ["x"], {"big": "x" * 20000}, OrderedDict(a=1)):
            with self.subTest(witness=type(bad).__name__), self.assertRaises(ValueError):
                I.create_iris_skin(key(1), witness_ext=bad)

    def test_every_changed_leaf_of_a_skin_is_refused(self):
        skin = I.create_iris_skin(key(3), bound_asset_opt={"render": {"mime": "image/png", "sha256": "ab" * 32, "uri": "a/eye.png"}},
                                  witness_ext={"note": "w", "level": 2, "ratio": 0.25})
        wire = skin.to_dict()
        paths = list(leaves(wire))
        self.assertGreater(len(paths), 80)
        accepted = [path for path in paths if I.verify_iris_skin(tampered(wire, path))]
        self.assertEqual(accepted, [])
        # Numbers below the grid are not a hiding place either.
        for path in (("skeleton_3d", "frames", 2, "scale"), ("witness_ext", "ratio"), ("iris_genome", "span")):
            nudged = copy.deepcopy(wire)
            node = nudged
            for step in path[:-1]:
                node = node[step]
            node[path[-1]] += 1e-10
            with self.subTest(path=path):
                self.assertFalse(I.verify_iris_skin(nudged))
        for change in ({"extra": 1}, {"schema": "iris-skin-v1"}, {"witness_ext": {}}, {"witness_ext": None},
                       {"bound_asset_opt": None}):
            with self.subTest(change=change):
                self.assertFalse(I.verify_iris_skin({**wire, **change}))
        for dropped in ("witness_ext", "bound_asset_opt", "skeleton_3d", "iris_genome"):
            missing = dict(wire)
            missing.pop(dropped)
            with self.subTest(dropped=dropped):
                self.assertFalse(I.verify_iris_skin(missing))
                with self.assertRaises(ValueError):
                    I.IrisSkin.from_dict(missing)

    def test_a_skin_signed_by_another_key_or_rebuilt_by_hand_is_refused(self):
        mine, other = I.create_iris_skin(key(1)), I.create_iris_skin(key(2))
        self.assertFalse(I.verify_iris_skin(replace(mine, signature_hex=other.signature_hex)))
        self.assertFalse(I.verify_iris_skin(replace(mine, pubkey_hex=other.pubkey_hex)))
        self.assertFalse(I.verify_iris_skin(replace(mine, seed_hex=other.seed_hex, iris_genome=other.iris_genome)))
        self.assertFalse(I.verify_iris_skin(replace(mine, iris_genome=other.iris_genome)))
        moved = I.ReferenceFrame3D(frames=tuple((*frame[:2], frame[2] + 0.01, *frame[3:])
                                                for frame in mine.skeleton_3d.frames),
                                   optical_frames=mine.skeleton_3d.optical_frames)
        self.assertFalse(I.verify_iris_skin(replace(mine, skeleton_3d=moved)))
        self.assertTrue(I.verify_iris_skin(I.create_iris_skin(key(1), skeleton_3d=moved)))
        for junk in (None, 5, "skin", [], {}, {"schema": "iris-skin-v2"}, mine.skin_hash):
            with self.subTest(junk=junk):
                self.assertFalse(I.verify_iris_skin(junk))

    def test_a_key_cannot_claim_the_seed_of_another_identity(self):
        mine, coveted = I.create_iris_skin(key(1)), I.create_iris_skin(key(2))
        genome = I.derive_iris_genome(coveted.seed_hex)
        # Everything is consistent and signed by the claimant's own key; only the seed is not theirs.
        claimed = I._skin_hash(mine.pubkey_hex, coveted.seed_hex, genome, mine.skeleton_3d, None, None)
        signature = ed25519_sign(key(1), I._SKIN_SIGN_DOMAIN + bytes.fromhex(claimed)).hex()
        forged = replace(mine, seed_hex=coveted.seed_hex, iris_genome=genome, skin_hash=claimed,
                         signature_hex=signature)
        self.assertFalse(I.verify_iris_skin(forged))
        self.assertFalse(I.verify_iris_skin(forged.to_dict()))
        honest = I._skin_hash(mine.pubkey_hex, mine.seed_hex, mine.iris_genome, mine.skeleton_3d, None, None)
        self.assertEqual(honest, mine.skin_hash)
        # The hash names the atlas the iris is drawn from: the same key under another atlas is another skin.
        other_atlas = replace(mine.iris_genome, atlas_spec_sha256="00" * 32)
        self.assertNotEqual(I._skin_hash(mine.pubkey_hex, mine.seed_hex, other_atlas, mine.skeleton_3d, None, None),
                            mine.skin_hash)

    def test_reference_frames_form_one_tree(self):
        frames = I.default_reference_frame()
        self.assertEqual((frames.names, frames.optical_frames), (("root", "iris.0", "iris.1"), ("iris.0", "iris.1")))
        self.assertEqual([frame[2] for frame in frames.frames], [0.0, -0.2735, 0.2735])
        self.assertEqual(I.ReferenceFrame3D.from_dict(json.loads(json.dumps(frames.to_dict()))), frames)
        root = ("root", None, 0, 0, 0, 0, 0, 0, 1)
        for name, bad_frames, optical in (
            ("no frames", (), ()),
            ("second root", (root, ("b", None, 0, 0, 0, 0, 0, 0, 1)), ()),
            ("parent after child", (root, ("a", "b", 0, 0, 0, 0, 0, 0, 1), ("b", "root", 0, 0, 0, 0, 0, 0, 1)), ()),
            ("duplicate", (root, ("a", "root", 0, 0, 0, 0, 0, 0, 1), ("a", "root", 0, 0, 0, 0, 0, 0, 1)), ()),
            ("zero scale", (root, ("a", "root", 0, 0, 0, 0, 0, 0, 0)), ()),
            ("not finite", (root, ("a", "root", float("inf"), 0, 0, 0, 0, 0, 1)), ()),
            ("bad name", (root, ("a b", "root", 0, 0, 0, 0, 0, 0, 1)), ()),
            ("unknown optical", (root,), ("eye",)),
            ("three optical frames", (root, ("a", "root", 0, 0, 0, 0, 0, 0, 1), ("b", "root", 0, 0, 0, 0, 0, 0, 1)), ("root", "a", "b")),
            ("out of reach", (root, ("a", "root", 1.5, 0, 0, 0, 0, 0, 1)), ()),
            ("scale above four", (root, ("a", "root", 0, 0, 0, 0, 0, 0, 4.5)), ()),
        ):
            with self.subTest(case=name), self.assertRaises(ValueError):
                I.ReferenceFrame3D(frames=bad_frames, optical_frames=optical)

    def test_both_modules_import_nothing_that_could_reach_a_server(self):
        allowed = {"__future__", "collections", "dataclasses", "hashlib", "json", "math", "re", "struct", "typing",
                   "embodiment", "iris"}
        for name, path in SOURCES.items():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            found = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    found |= {alias.name.split(".")[0] for alias in node.names}
                elif isinstance(node, ast.ImportFrom):
                    found.add((node.module or "").split(".")[0])
            with self.subTest(module=name):
                self.assertLessEqual(found, allowed)


class StructuredGeometryTests(unittest.TestCase):
    def test_a_valid_descriptor_comes_back_normalized(self):
        raw = descriptor(
            recipe={"recipe_id": "bob_hair", "recipe_version": "1.0.0", "spec_hash": "12" * 32,
                    "params": {"puff": 0.64, "strands": 5, "mirror": True, "style": "soft"},
                    "derived_from": {"asset_id": "hair-00", "content_hash": "fe" * 32}},
            eye_targets=[1, 0],
        )
        raw["layers"][0].update(opacity=0.5, eye_targets=[1], transform={"x": 3, "turn": -90, "scale": 2},
                                jitter={"x": 1.5, "turn": 45})
        clean = A.validate_structured_geometry(raw)
        self.assertEqual(clean["eye_targets"], [0, 1])
        layer = clean["layers"][0]
        self.assertEqual((layer["z"], layer["opacity"], layer["eye_targets"]), (10.0, 0.5, [1]))
        self.assertEqual((layer["transform"], layer["jitter"]),
                         ({"x": 3.0, "turn": -90.0, "scale": 2.0}, {"x": 1.5, "turn": 45.0}))
        self.assertEqual(layer["shapes"][0], {"kind": "ellipse", "fill": "#336699", "cx": 0.0, "cy": 0.0,
                                              "rx": 10.0, "ry": 12.0})
        self.assertEqual([seg["op"] for seg in layer["shapes"][1]["segments"]], ["line", "quad", "cubic"])
        self.assertEqual(A.validate_structured_geometry(clean), clean)
        self.assertEqual(A.validate_structured_geometry(json.loads(json.dumps(clean))), clean)

    def test_the_budgets_hold_exactly(self):
        full = {"layers": [{"z": n, "shapes": [ellipse() for _ in range(8)]} for n in range(32)]}
        self.assertEqual(sum(len(layer["shapes"]) for layer in A.validate_structured_geometry(full)["layers"]), 256)
        long_path = bezier(segments=[{"op": "line", "to": [n, 1]} for n in range(128)])
        A.validate_structured_geometry({"layers": [{"z": 0, "shapes": [long_path]}]})
        edge = ellipse(cx=-600, cy=600, rx=600, ry=0.000001)
        A.validate_structured_geometry({"layers": [{"z": -100, "shapes": [edge]}, {"z": 200, "shapes": [edge]}]})
        over = {
            "33 layers": {"layers": [{"z": 0, "shapes": [ellipse()]} for _ in range(33)]},
            "257 shapes": {"layers": [{"z": 0, "shapes": [ellipse() for _ in range(129)]},
                                      {"z": 1, "shapes": [ellipse() for _ in range(128)]}]},
            "129 segments": {"layers": [{"z": 0, "shapes": [
                bezier(segments=[{"op": "line", "to": [n, 1]} for n in range(129)])]}]},
            "no layers": {"layers": []},
            "no shapes": {"layers": [{"z": 0, "shapes": []}]},
            "no segments": {"layers": [{"z": 0, "shapes": [bezier(segments=[])]}]},
        }
        for name, bad in over.items():
            with self.subTest(case=name), self.assertRaises(A.AssetError):
                A.validate_structured_geometry(bad)

    def test_markup_script_and_path_data_have_no_way_in(self):
        svg = "<svg onload=alert(1)><path d='M0 0L9 9Z'/></svg>"
        cases = {
            "svg as fill": descriptor(layers=[{"z": 0, "shapes": [ellipse(fill=svg)]}]),
            "svg as a shape": descriptor(layers=[{"z": 0, "shapes": [svg]}]),
            "svg as the layers": {"layers": svg},
            "svg as a descriptor": svg,
            "path string for a bezier": descriptor(layers=[{"z": 0, "shapes": [
                {"kind": "bezier", "fill": "#000000", "d": "M0 0L9 9Z"}]}]),
            "path kind": descriptor(layers=[{"z": 0, "shapes": [{"kind": "path", "fill": "#000000", "d": "M0 0Z"}]}]),
            "raw svg key": descriptor(svg=svg),
            "html in a recipe param": descriptor(recipe={"recipe_id": "r", "recipe_version": "1",
                                                         "params": {"note": "<b>x</b>"}}),
            "script in a recipe param": descriptor(recipe={"recipe_id": "r", "recipe_version": "1",
                                                           "params": {"note": "javascript:alert(1)"}}),
            "path data in a recipe param": descriptor(recipe={"recipe_id": "r", "recipe_version": "1",
                                                              "params": {"d": "M 0 0 L 9 9"}}),
            "url fill": descriptor(layers=[{"z": 0, "shapes": [ellipse(fill="url(#g)")]}]),
            "named fill": descriptor(layers=[{"z": 0, "shapes": [ellipse(fill="red")]}]),
            "short fill": descriptor(layers=[{"z": 0, "shapes": [ellipse(fill="#abc")]}]),
            "nested object in params": descriptor(recipe={"recipe_id": "r", "recipe_version": "1",
                                                          "params": {"deep": {"x": 1}}}),
        }
        for name, bad in cases.items():
            with self.subTest(case=name), self.assertRaises(A.AssetError):
                A.validate_structured_geometry(bad)

    def test_unknown_keys_and_polluting_keys_are_refused_at_every_level(self):
        def with_key(level, name):
            raw = descriptor(recipe={"recipe_id": "r", "recipe_version": 1, "params": {},
                                     "derived_from": {"asset_id": "a", "content_hash": "ab" * 32}})
            raw["layers"][0].update(transform={"x": 1}, jitter={"y": 1})
            target = {
                "descriptor": raw, "layer": raw["layers"][0], "ellipse": raw["layers"][0]["shapes"][0],
                "bezier": raw["layers"][0]["shapes"][1], "segment": raw["layers"][0]["shapes"][1]["segments"][0],
                "transform": raw["layers"][0]["transform"], "jitter": raw["layers"][0]["jitter"],
                "recipe": raw["recipe"], "params": raw["recipe"]["params"], "derived_from": raw["recipe"]["derived_from"],
            }[level]
            target[name] = 1
            return raw

        levels = ("descriptor", "layer", "ellipse", "bezier", "segment", "transform", "jitter", "recipe",
                  "params", "derived_from")
        for level in levels:
            for name in ("__proto__", "constructor", "prototype", "stroke"):
                if level == "params" and name == "stroke":
                    continue  # recipe parameters are free-form names with plain values
                with self.subTest(level=level, key=name), self.assertRaises(A.AssetError):
                    A.validate_structured_geometry(with_key(level, name))
        not_plain = descriptor()
        not_plain["layers"][0] = OrderedDict(not_plain["layers"][0])
        for name, bad in (("mapping subclass", not_plain), ("list", [descriptor()]), ("none", None),
                          ("non-string key", {"layers": [{"z": 0, "shapes": [ellipse()], 5: 1}]})):
            with self.subTest(case=name), self.assertRaises(A.AssetError):
                A.validate_structured_geometry(bad)

    def test_every_number_and_every_segment_has_its_rule(self):
        def layer(**changes):
            return {"layers": [{"z": 0, "shapes": [ellipse()], **changes}]}

        def shape(item):
            return {"layers": [{"z": 0, "shapes": [item]}]}

        bad_cases = {
            "z low": layer(z=-100.1), "z high": layer(z=200.5), "z text": layer(z="1"), "z bool": layer(z=True),
            "z nan": layer(z=float("nan")), "z inf": layer(z=float("inf")), "z missing": {"layers": [{"shapes": [ellipse()]}]},
            "opacity high": layer(opacity=1.01), "opacity low": layer(opacity=-0.1),
            "eyes empty": layer(eye_targets=[]), "eyes twice": layer(eye_targets=[0, 0]),
            "eyes other": layer(eye_targets=[2]), "eyes float": layer(eye_targets=[0.0]),
            "eyes three": layer(eye_targets=[0, 1, 0]), "eyes not a list": layer(eye_targets=0),
            "transform x": layer(transform={"x": 600.5}), "transform turn": layer(transform={"turn": 361}),
            "transform scale low": layer(transform={"scale": 0.009}), "transform scale high": layer(transform={"scale": 8.1}),
            "jitter negative": layer(jitter={"x": -1}), "jitter x": layer(jitter={"x": 61}),
            "jitter turn": layer(jitter={"turn": 45.1}), "jitter scale": layer(jitter={"scale": 0.51}),
            "cx out": shape(ellipse(cx=600.000001)), "rx zero": shape(ellipse(rx=0)), "rx tiny": shape(ellipse(rx=1e-9)),
            "ry over": shape(ellipse(ry=601)), "rx missing": shape({"kind": "ellipse", "fill": "#000000", "cx": 0, "cy": 0, "ry": 1}),
            "fill missing": shape({"kind": "ellipse", "cx": 0, "cy": 0, "rx": 1, "ry": 1}),
            "kind missing": shape({"fill": "#000000", "cx": 0, "cy": 0, "rx": 1, "ry": 1}),
            "ellipse with segments": shape(ellipse(segments=[])),
            "line with a control": shape(bezier(segments=[{"op": "line", "c1": [0, 0], "to": [1, 1]}])),
            "quad without a control": shape(bezier(segments=[{"op": "quad", "to": [1, 1]}])),
            "quad with two": shape(bezier(segments=[{"op": "quad", "c1": [0, 0], "c2": [0, 0], "to": [1, 1]}])),
            "cubic with one": shape(bezier(segments=[{"op": "cubic", "c1": [0, 0], "to": [1, 1]}])),
            "arc": shape(bezier(segments=[{"op": "arc", "to": [1, 1]}])),
            "no to": shape(bezier(segments=[{"op": "line"}])),
            "point of three": shape(bezier(segments=[{"op": "line", "to": [1, 1, 1]}])),
            "point out of range": shape(bezier(segments=[{"op": "line", "to": [1, -601]}])),
            "point of text": shape(bezier(segments=[{"op": "line", "to": ["1", 1]}])),
            "start missing": shape({"kind": "bezier", "fill": "#000000", "segments": [{"op": "line", "to": [1, 1]}]}),
            "bezier with a radius": shape(bezier(rx=1)),
        }
        for name, bad in bad_cases.items():
            with self.subTest(case=name), self.assertRaises(A.AssetError):
                A.validate_structured_geometry(bad)


class AssetTests(unittest.TestCase):
    def test_minting_signs_the_content_and_the_instance(self):
        asset = A.mint_asset(key(1), asset_id="hair-01", descriptor=descriptor(), payloads={"thumb": "aa" * 32})
        self.assertEqual((asset.schema, asset.creator_pubkey, asset.owner_pubkey), ("digital-asset-v1", pub(1), pub(1)))
        self.assertEqual((asset.transfer_chain, asset.payloads), ((), {"thumb": "aa" * 32}))
        self.assertTrue(A.verify_asset(asset))
        self.assertEqual(A.mint_asset(key(1), asset_id="hair-01", descriptor=descriptor(),
                                      payloads={"thumb": "aa" * 32}), asset)
        twin = A.mint_asset(key(1), asset_id="hair-02", descriptor=descriptor(), payloads={"thumb": "aa" * 32})
        self.assertEqual(twin.content_hash, asset.content_hash)        # the same thing made twice
        self.assertNotEqual(twin.instance_seed, asset.instance_seed)   # is two instances
        chosen = A.mint_asset(key(1), asset_id="hair-03", descriptor=descriptor(), instance_seed="5f" * 32)
        self.assertEqual(chosen.instance_seed, "5f" * 32)
        longest = "Hat_" + "a-9" * 14 + "zz"                               # a letter first, then letters, digits, _ and -, 48 in all
        self.assertEqual((len(longest), A.verify_asset(A.mint_asset(key(1), asset_id=longest, descriptor=descriptor()))), (48, True))
        self.assertNotEqual(A.mint_asset(key(2), asset_id="hair-01", descriptor=descriptor()).mint_sig, asset.mint_sig)
        wire = json.loads(json.dumps(asset.to_dict()))
        self.assertEqual(set(wire), {"schema", "asset_id", "creator_pubkey", "owner_pubkey", "instance_seed",
                                     "content_hash", "mint_sig", "transfer_chain", "descriptor", "payloads"})
        self.assertTrue(A.verify_asset(wire))
        self.assertEqual(A.UniqueDigitalAsset.from_dict(wire), asset)
        self.assertEqual(asset.mount_input(), {"id": "hair-01", "instance_seed": asset.instance_seed,
                                               "layers": asset.descriptor["layers"]})
        for bad in ({"asset_id": "bad id"}, {"asset_id": ""}, {"asset_id": "9lives"}, {"asset_id": "a.b"}, {"asset_id": "x" * 49},
                    {"asset_id": "toString"}, {"asset_id": "__proto__"}, {"instance_seed": "5F" * 32},
                    {"descriptor": descriptor(derived_from={"asset_id": "a", "content_hash": "ab" * 32})},
                    {"descriptor": descriptor(recipe={"recipe_id": "r", "recipe_version": 2**31})},
                    {"descriptor": descriptor(recipe={"recipe_id": "r", "recipe_version": True})},
                    {"payloads": {"thumb": "<svg/>"}}, {"payloads": {"__proto__": "aa" * 32}},
                    {"payloads": {f"p{n}": "aa" * 32 for n in range(17)}}, {"descriptor": {"layers": []}}):
            args = {"asset_id": "x-1", "descriptor": descriptor(), **bad}
            with self.subTest(bad=list(bad)), self.assertRaises(A.AssetError):
                A.mint_asset(key(1), **args)

    def test_every_changed_leaf_of_an_asset_is_refused(self):
        asset = A.mint_asset(
            key(1), asset_id="hat-01", payloads={"thumb": "aa" * 32},
            descriptor=descriptor(recipe={"recipe_id": "hat", "recipe_version": 2, "params": {"brim": 0.4},
                                          "derived_from": {"asset_id": "hat-00", "content_hash": "bc" * 32}},
                                  eye_targets=[0]),
        )
        asset = A.transfer_asset(asset, key(1), pub(2), nonce="gift-1")
        asset = A.transfer_asset(asset, key(2), pub(3), nonce="gift-2")
        wire = asset.to_dict()
        self.assertTrue(A.verify_asset(wire))
        paths = list(leaves(wire))
        self.assertGreater(len(paths), 45)
        accepted = [path for path in paths if A.verify_asset(tampered(wire, path))]
        self.assertEqual(accepted, [])
        nudged = copy.deepcopy(wire)
        nudged["descriptor"]["layers"][0]["shapes"][0]["rx"] += 1e-10
        self.assertFalse(A.verify_asset(nudged))
        for change in ({"extra": 1}, {"schema": "digital-asset-v0"}, {"payloads": {}}, {"transfer_chain": []},
                       {"descriptor": descriptor(layers=[{"z": 11, "shapes": [ellipse()]}])}):
            with self.subTest(change=list(change)):
                self.assertFalse(A.verify_asset({**wire, **change}))
        for junk in (None, 5, "asset", [], {}, wire["mint_sig"]):
            with self.subTest(junk=junk):
                self.assertFalse(A.verify_asset(junk))

    def test_only_the_owner_hands_an_asset_on_and_the_chain_cannot_be_edited(self):
        minted = A.mint_asset(key(1), asset_id="ring-01", descriptor=descriptor())
        first = A.transfer_asset(minted, key(1), pub(2), nonce="n1")
        second = A.transfer_asset(first, key(2), pub(3), nonce="n2")
        third = A.transfer_asset(second, key(3), pub(1), nonce="n3")
        self.assertEqual([asset.owner_pubkey for asset in (minted, first, second, third)], [pub(1), pub(2), pub(3), pub(1)])
        self.assertTrue(all(A.verify_asset(asset) for asset in (first, second, third)))
        self.assertEqual([(step.step, step.prev_sig) for step in third.transfer_chain],
                         [(1, minted.mint_sig), (2, first.transfer_chain[0].sig), (3, second.transfer_chain[1].sig)])
        refusals = {
            "the maker after giving it away": lambda: A.transfer_asset(first, key(1), pub(3), nonce="n9"),
            "a stranger": lambda: A.transfer_asset(first, key(4), pub(4), nonce="n9"),
            "to oneself": lambda: A.transfer_asset(first, key(2), pub(2), nonce="n9"),
            "a used nonce": lambda: A.transfer_asset(second, key(3), pub(1), nonce="n1"),
            "a bad receiver": lambda: A.transfer_asset(first, key(2), "zz" * 32, nonce="n9"),
            "a bad nonce": lambda: A.transfer_asset(first, key(2), pub(3), nonce="<n>"),
        }
        for name, attempt in refusals.items():
            with self.subTest(case=name), self.assertRaises(A.AssetError):
                attempt()
        chain = third.transfer_chain

        def signed_step(asset, signer, number, sender, receiver, prev_sig, nonce):
            message = A._transfer_message(asset, number, sender, receiver, prev_sig, nonce)
            return A.TransferStep(number, sender, receiver, prev_sig, nonce, ed25519_sign(key(signer), message).hex())

        other_history = A.transfer_asset(A.transfer_asset(minted, key(1), pub(2), nonce="other"), key(2), pub(3), nonce="n2")
        forged = {
            "a transfer by somebody who never held it": replace(minted, owner_pubkey=pub(5), transfer_chain=(
                signed_step(minted, 4, 1, pub(4), pub(5), minted.mint_sig, "x1"),)),
            "a step grafted from another history": replace(first, owner_pubkey=pub(3), transfer_chain=(
                chain[0], other_history.transfer_chain[1])),
            "a nonce signed twice by hand": replace(first, owner_pubkey=pub(3), transfer_chain=(
                chain[0], signed_step(first, 2, 2, pub(2), pub(3), chain[0].sig, "n1"))),
            "owner without a transfer": replace(minted, owner_pubkey=pub(2)),
            "last step dropped but owner kept": replace(third, transfer_chain=chain[:2]),
            "middle step dropped": replace(third, transfer_chain=(chain[0], chain[2])),
            "steps swapped": replace(third, transfer_chain=(chain[1], chain[0], chain[2])),
            "step renumbered": replace(third, transfer_chain=(chain[0], replace(chain[1], step=3), chain[2])),
            "receiver rewritten": replace(second, owner_pubkey=pub(4),
                                          transfer_chain=(chain[0], replace(chain[1], to_pubkey=pub(4)))),
            "chain moved to another asset": replace(A.mint_asset(key(1), asset_id="ring-02", descriptor=descriptor()),
                                                    owner_pubkey=pub(2), transfer_chain=(chain[0],)),
            "step signed by the receiver": replace(first, transfer_chain=(replace(
                chain[0], sig=A.transfer_asset(A.mint_asset(key(2), asset_id="ring-01", descriptor=descriptor()),
                                               key(2), pub(3), nonce="n1").transfer_chain[0].sig),)),
        }
        for name, asset in forged.items():
            with self.subTest(case=name):
                self.assertFalse(A.verify_asset(asset))


class LedgerTests(unittest.TestCase):
    def test_every_asset_has_exactly_one_owner_through_any_run_of_transfers(self):
        ledger = A.AssetLedger()
        # Twelve assets under six names, one drawing: a name is shared, an asset is not.
        uids = [ledger.accept(A.mint_asset(key(index % 4), asset_id=f"thing-{index % 6:02d}", descriptor=descriptor())).uid
                for index in range(12)]
        self.assertEqual((len(set(uids)), len(ledger)), (12, 12))
        self.assertEqual(ledger.named("thing-00"), tuple(sorted((uids[0], uids[6]))))
        with self.assertRaises(A.AssetError):
            ledger.get("thing-00")                                           # two assets carry the name
        pick = int.from_bytes(hashlib.sha256(b"ledger-run").digest(), "big")
        owners = {pub(n): n for n in range(5)}
        for turn in range(60):
            pick, asset_index = divmod(pick, 12)
            pick, receiver = divmod(pick or int.from_bytes(hashlib.sha256(b"%d" % turn).digest(), "big"), 5)
            uid = uids[asset_index]
            holder = owners[ledger.owner_of(uid)]
            if receiver == holder:
                receiver = (receiver + 1) % 5
            before = len(ledger)
            moved = ledger.transfer(uid, key(holder), pub(receiver), nonce=f"t{turn}")
            self.assertEqual((ledger.owner_of(uid), len(ledger), moved.uid), (pub(receiver), before, uid))
            self.assertTrue(A.verify_asset(moved))
            holdings = ledger.holdings()
            listed = sorted(asset for assets in holdings.values() for asset in assets)
            self.assertEqual(listed, sorted(uids))                           # nothing lost, nothing doubled
            self.assertNotIn(uid, ledger.assets_of(pub(holder)))
        restored = A.AssetLedger.from_dict(json.loads(json.dumps(ledger.to_dict())))
        self.assertEqual(restored.holdings(), ledger.holdings())
        self.assertEqual(restored.get(uids[0]), ledger.get(uids[0]))
        self.assertEqual(restored.to_dict(), ledger.to_dict())
        shuffled = A.AssetLedger()
        for uid in sorted(uids, reverse=True):                               # the order of arrival leaves no trace
            shuffled.accept(ledger.get(uid))
        self.assertEqual(shuffled.to_dict(), ledger.to_dict())

    def test_a_double_spend_and_a_stale_history_are_refused_and_a_shared_name_is_not(self):
        ledger = A.AssetLedger()
        minted = ledger.accept(A.mint_asset(key(1), asset_id="coin-01", descriptor=descriptor()))
        uid = minted.uid
        statement = {"schema": "digital-asset-v1", "asset_id": "coin-01", "creator_pubkey": pub(1),
                     "instance_seed": minted.instance_seed, "content_hash": minted.content_hash}
        signed = b"ghost-bot-v2:avatar:asset:mint:v1:" + json.dumps(statement, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(uid, hashlib.sha256(signed).hexdigest())           # the digest of what the maker signed
        to_bob = A.transfer_asset(minted, key(1), pub(2), nonce="a")
        to_carol = A.transfer_asset(minted, key(1), pub(3), nonce="b")   # the same asset given twice
        self.assertEqual((to_bob.uid, to_carol.uid), (uid, uid))         # handing on does not change which asset it is
        ledger.accept(to_bob)
        with self.assertRaises(A.LedgerConflict):
            ledger.accept(to_carol)
        with self.assertRaises(A.LedgerConflict):
            ledger.accept(A.transfer_asset(to_carol, key(3), pub(4), nonce="c"))
        with self.assertRaises(A.AssetError) as stale:
            ledger.accept(minted)                                         # shorter than what is known
        self.assertNotIsInstance(stale.exception, A.LedgerConflict)       # out of date, not contradictory
        self.assertEqual(ledger.owner_of(uid), pub(2))
        self.assertIs(ledger.accept(to_bob), to_bob)                      # hearing the same history again is fine
        with self.assertRaises(A.AssetError):
            ledger.transfer(uid, key(1), pub(3), nonce="d")               # the maker no longer holds it
        with self.assertRaises(A.AssetError):
            ledger.accept(replace(to_bob, owner_pubkey=pub(3)))
        for unknown in ("coin-99", "0" * 64):
            with self.assertRaises(A.AssetError):
                ledger.get(unknown)
            self.assertNotIn(unknown, ledger)
        # While one asset carries a name, the name stands for it wherever a uid is asked for.
        self.assertEqual((ledger.get("coin-01"), ledger.owner_of("coin-01"), "coin-01" in ledger), (to_bob, pub(2), False))
        self.assertEqual((len(ledger), ledger.holdings(), uid in ledger), (1, {pub(2): (uid,)}, True))
        # The same name and the same drawing again: another maker's, and the same maker's with another
        # instance seed, are other assets. So is another name over the same instance seed, or another drawing.
        theirs = ledger.accept(A.mint_asset(key(2), asset_id="coin-01", descriptor=descriptor(),
                                            instance_seed=minted.instance_seed))
        second = ledger.accept(A.mint_asset(key(1), asset_id="coin-01", descriptor=descriptor(), instance_seed="5a" * 32))
        renamed = ledger.accept(A.mint_asset(key(1), asset_id="coin-02", descriptor=descriptor(),
                                             instance_seed=minted.instance_seed))
        redrawn = ledger.accept(A.mint_asset(key(1), asset_id="coin-01", descriptor=descriptor(eye_targets=[0]),
                                             instance_seed=minted.instance_seed))
        self.assertEqual(len({uid, theirs.uid, second.uid, renamed.uid, redrawn.uid}), 5)
        self.assertEqual((theirs.content_hash, second.content_hash, renamed.content_hash), (minted.content_hash,) * 3)
        self.assertEqual(ledger.named("coin-01"), tuple(sorted((uid, theirs.uid, second.uid, redrawn.uid))))
        self.assertEqual((ledger.named("coin-02"), ledger.named("coin-03")), ((renamed.uid,), ()))
        self.assertEqual(ledger.holdings(), {pub(1): tuple(sorted((second.uid, renamed.uid, redrawn.uid))),
                                             pub(2): tuple(sorted((uid, theirs.uid)))})
        self.assertEqual((ledger.get("coin-02"), ledger.get(uid)), (renamed, to_bob))
        for call in (lambda: ledger.get("coin-01"), lambda: ledger.owner_of("coin-01"),
                     lambda: ledger.transfer("coin-01", key(2), pub(3), nonce="n")):
            with self.assertRaises(A.AssetError) as shared:               # four assets carry it now
                call()
            self.assertIn("4 assets", str(shared.exception))
        self.assertEqual(ledger.transfer("coin-02", key(1), pub(1 + 4), nonce="by-name").owner_pubkey, pub(5))
        self.assertEqual(ledger.transfer(renamed.uid, key(5), pub(1), nonce="back").owner_pubkey, pub(1))
        # The same statement signed again is the same asset, taken in once.
        again = A.mint_asset(key(2), asset_id="coin-01", descriptor=descriptor(), instance_seed=minted.instance_seed)
        self.assertEqual((again, ledger.accept(again), len(ledger)), (theirs, theirs, 5))
        # A namesake moves without touching the others.
        ledger.transfer(second.uid, key(1), pub(4), nonce="e")
        self.assertEqual((ledger.owner_of(second.uid), ledger.owner_of(uid), ledger.owner_of(theirs.uid)),
                         (pub(4), pub(2), pub(2)))
        bad = ledger.to_dict()
        bad["assets"].append(to_carol.to_dict())
        with self.assertRaises(A.LedgerConflict):
            A.AssetLedger.from_dict(bad)


class MountTests(unittest.TestCase):
    def setUp(self) -> None:
        self.skin = I.create_iris_skin(key(1))
        self.bare = A.SkinMountState(self.skin)
        self.lens = A.create_contact_lens_asset(key(1))
        self.hat = A.mint_asset(key(1), asset_id="hat-01", descriptor=descriptor())
        self.scarf = A.mint_asset(key(1), asset_id="scarf-01", descriptor=descriptor())

    def test_the_lens_is_the_frozen_ice_lens_and_an_asset_like_any_other(self):
        self.assertTrue(A.verify_asset(self.lens))
        self.assertEqual((self.lens.asset_id, self.lens.descriptor["eye_targets"]), ("IceLens", [0, 1]))
        self.assertEqual(self.lens.mount_input()["layers"], [      # look.mjs @ e3cf9130f19e, lens()
            {"z": 56.0, "opacity": 0.32, "eye_targets": [0, 1],
             "shapes": [{"kind": "ellipse", "fill": "#5477ee", "cx": 0.0, "cy": 0.0, "rx": 160.0, "ry": 160.0}]},
            {"z": 57.0, "opacity": 0.64, "eye_targets": [0, 1], "jitter": {"y": 6.0},
             "shapes": [{"kind": "bezier", "fill": "#6ce4fa", "start": [-125.0, 36.0], "segments": [
                 {"op": "quad", "c1": [0.0, 103.0], "to": [125.0, 36.0]}, {"op": "line", "to": [125.0, 110.0]},
                 {"op": "line", "to": [-125.0, 110.0]}]}]},
        ])
        left = A.create_contact_lens_asset(key(1), asset_id="LeftLens", eye_targets=(0,), tint="#aa33cc")
        self.assertEqual((left.descriptor["eye_targets"], left.descriptor["layers"][0]["shapes"][0]["fill"]), ([0], "#aa33cc"))
        self.assertEqual(self.bare.eye_assets(0), ())                    # unedited: the native iris shows
        worn = A.mount_asset(self.bare, self.lens)
        self.assertEqual((worn.mounts[0][1].frame_name, worn.eye_assets(0), worn.eye_assets(1)),
                         ("root", ("IceLens",), ("IceLens",)))
        self.assertEqual(worn.mounts[0][1].to_dict(), {
            "asset_id": "IceLens", "frame_name": "root", "blend_mode": "normal", "opacity": 1.0,
            "transform": {"x": 0.0, "y": 0.0, "z": 0.0, "rx_deg": 0.0, "ry_deg": 0.0, "rz_deg": 0.0, "scale": 1.0}})
        one_eye = A.mount_asset(self.bare, left)
        self.assertEqual((one_eye.eye_assets(0), one_eye.eye_assets(1)), (("LeftLens",), ()))
        # An eye frame takes only what is made for that eye; which eyes an asset covers is said by the asset.
        self.assertEqual(A.mount_asset(self.bare, left, A.MountSpec("LeftLens", "iris.0")).eye_assets(0), ("LeftLens",))
        for name, asset, frame in (("both eyes on one eye frame", self.lens, "iris.0"), ("left lens on the right eye", left, "iris.1")):
            with self.subTest(case=name), self.assertRaises(A.AssetError):
                A.mount_asset(self.bare, asset, A.MountSpec(asset.asset_id, frame))
        # A layer that names an eye makes the asset an eye covering, whatever else it holds.
        patch = A.mint_asset(key(1), asset_id="patch-right", descriptor={"layers": [
            {"z": 5, "shapes": [ellipse()]}, {"z": 70, "eye_targets": [1], "shapes": [ellipse(fill="#101010")]}]})
        with_patch = A.mount_asset(self.bare, patch, A.MountSpec("patch-right", "iris.1", blend_mode="multiply"))
        self.assertEqual((with_patch.eye_assets(0), with_patch.eye_assets(1), with_patch.mounts[0][1].blend_mode),
                         ((), ("patch-right",), "multiply"))
        wire = self.lens.to_dict()
        self.assertEqual([path for path in leaves(wire) if A.verify_asset(tampered(wire, path))], [])
        for bad in ({"eye_targets": ()}, {"eye_targets": (2,)}, {"eye_targets": (0, 0)}, {"tint": "blue"}, {"sheen": "#fff"},
                    {"asset_id": "constructor"}, {"asset_id": "ice.lens"}):
            with self.subTest(bad=bad), self.assertRaises(A.AssetError):
                A.create_contact_lens_asset(key(1), **bad)

    def test_wearing_and_taking_off_never_touch_the_skin(self):
        skin_bytes = json.dumps(self.skin.to_dict(), sort_keys=True)
        state = self.bare
        history = [state]
        steps = [
            ("on", self.lens), ("on", self.hat), ("move", "hat-01"), ("on", self.scarf), ("off", "IceLens"),
            ("on", self.lens), ("move", "IceLens"), ("off", "hat-01"), ("off", "scarf-01"), ("off", "IceLens"),
        ]
        for action, what in steps:
            if action == "on":
                state = A.mount_asset(state, what)
            elif action == "off":
                state = A.unmount_asset(state, what)
            else:
                state = A.transform_mount(state, what, A.Sim3Transform(x=0.1, rz_deg=15, scale=1.2))
            history.append(state)
            self.assertEqual(state.skin_hash, self.skin.skin_hash)
            self.assertEqual(json.dumps(state.to_dict()["skin"], sort_keys=True), skin_bytes)
            self.assertTrue(I.verify_iris_skin(state.to_dict()["skin"]))
            self.assertEqual(A.clear_mounts(state), self.bare)
        self.assertEqual(state, self.bare)                               # everything off: exactly the start
        self.assertEqual(json.dumps(state.to_dict(), sort_keys=True), json.dumps(self.bare.to_dict(), sort_keys=True))
        self.assertEqual(history[3].mounted_ids(), ("IceLens", "hat-01"))
        self.assertEqual(history[6].mounted_ids(), ("hat-01", "scarf-01", "IceLens"))

    def test_taking_one_thing_off_restores_the_state_before_it_was_put_on(self):
        with_hat = A.mount_asset(self.bare, self.hat, A.MountSpec("hat-01", "root", A.Sim3Transform(y=0.4), 0.9, "screen"))
        with_both = A.mount_asset(with_hat, self.lens)
        self.assertEqual(A.unmount_asset(with_both, "IceLens"), with_hat)
        self.assertEqual(with_both.eye_assets(0), ("IceLens",))
        self.assertEqual(A.unmount_asset(with_both, "IceLens").eye_assets(0), ())
        moved = A.transform_mount(with_both, "hat-01", A.Sim3Transform(y=0.5))
        self.assertEqual(moved.mounts[1], with_both.mounts[1])
        self.assertEqual((moved.mounts[0][1].transform.y, moved.mounts[0][1].opacity, moved.mounts[0][0]),
                         (0.5, 0.9, self.hat))
        self.assertEqual(A.transform_mount(moved, "hat-01", A.Sim3Transform(y=0.4)), with_both)
        wire = json.loads(json.dumps(with_both.to_dict()))
        self.assertEqual((wire["schema"], [entry["mount"]["asset_id"] for entry in wire["mounts"]]),
                         ("skin-mount-v2", ["hat-01", "IceLens"]))
        self.assertEqual(A.SkinMountState.from_dict(wire), with_both)

    def test_what_cannot_be_worn(self):
        theirs = A.mint_asset(key(2), asset_id="cape-01", descriptor=descriptor())
        given = A.transfer_asset(self.hat, key(1), pub(2), nonce="g1")
        worn = A.mount_asset(self.bare, self.hat)
        refusals = {
            "somebody else's asset": lambda: A.mount_asset(self.bare, theirs),
            "an asset given away": lambda: A.mount_asset(self.bare, given),
            "the same asset twice": lambda: A.mount_asset(worn, self.hat),
            "a frame the skin lacks": lambda: A.mount_asset(self.bare, self.hat, A.MountSpec("hat-01", "tail")),
            "a mount naming another asset": lambda: A.mount_asset(self.bare, self.hat, A.MountSpec("scarf-01", "root")),
            "a forged asset": lambda: A.mount_asset(self.bare, replace(theirs, owner_pubkey=pub(1))),
            "a dict in place of an asset": lambda: A.mount_asset(self.bare, self.hat.to_dict()),
            "taking off what is not on": lambda: A.unmount_asset(self.bare, "hat-01"),
            "moving what is not on": lambda: A.transform_mount(self.bare, "hat-01", A.Sim3Transform()),
            "a zero scale": lambda: A.Sim3Transform(scale=0),
            "a spin past a turn": lambda: A.Sim3Transform(rz_deg=361),
            "a shift out of the frame": lambda: A.Sim3Transform(x=2.5),
            "a scale above four": lambda: A.Sim3Transform(scale=4.5),
            "an unknown blend": lambda: A.MountSpec("hat-01", "root", blend_mode="glow"),
            "an opacity above one": lambda: A.MountSpec("hat-01", "root", opacity=1.5),
            "a skin that does not verify": lambda: A.SkinMountState(replace(self.skin, witness_ext={})),
        }
        for name, attempt in refusals.items():
            with self.subTest(case=name), self.assertRaises(A.AssetError):
                attempt()
        receiver = A.SkinMountState(I.create_iris_skin(key(2)))
        self.assertEqual(A.mount_asset(receiver, given).mounted_ids(), ("hat-01",))   # it is worn where it went
        wire = A.mount_asset(self.bare, self.lens).to_dict()
        for path in (("skin", "skin_hash"), ("mounts", 0, "asset", "owner_pubkey"), ("mounts", 0, "mount", "frame_name"),
                     ("mounts", 0, "asset", "descriptor", "layers", 0, "shapes", 0, "fill")):
            with self.subTest(tampered=path), self.assertRaises(A.AssetError):
                A.SkinMountState.from_dict(tampered(wire, path))
        with self.assertRaises(A.AssetError):
            A.SkinMountState.from_dict({**wire, "schema": "skin-mount-v1"})

    def test_with_a_ledger_only_what_the_ledger_holds_in_this_form_is_worn(self):
        ledger = A.AssetLedger()
        ledger.accept(self.hat)
        self.assertEqual(A.mount_asset(self.bare, self.hat, ledger=ledger).mounted_ids(), ("hat-01",))
        with self.assertRaises(A.AssetError):
            A.mount_asset(self.bare, self.scarf, ledger=ledger)           # never registered
        with self.assertRaises(A.AssetError):
            A.mount_asset(self.bare, replace(self.hat, asset_id=b"hat-01"), ledger=ledger)   # not an asset that holds
        namesake = ledger.accept(A.mint_asset(key(1), asset_id="hat-01", descriptor=descriptor(), instance_seed="7c" * 32))
        self.assertEqual(A.mount_asset(self.bare, namesake, ledger=ledger).mounts[0][0], namesake)
        with self.assertRaises(A.AssetError):                              # one name is worn once at a time
            A.mount_asset(A.mount_asset(self.bare, self.hat, ledger=ledger), namesake, ledger=ledger)
        ledger.transfer(self.hat.uid, key(1), pub(2), nonce="g1")
        with self.assertRaises(A.AssetError):
            A.mount_asset(self.bare, self.hat, ledger=ledger)             # the copy in hand is out of date
        receiver = A.SkinMountState(I.create_iris_skin(key(2)))
        self.assertEqual(A.mount_asset(receiver, ledger.get(self.hat.uid), ledger=ledger).mounted_ids(), ("hat-01",))
        self.assertEqual(A.mount_asset(self.bare, namesake, ledger=ledger).mounted_ids(), ("hat-01",))   # still the maker's


class HygieneTests(unittest.TestCase):
    def test_the_three_files_use_unix_line_endings(self):
        for path in (*SOURCES.values(), Path(__file__)):
            with self.subTest(file=path.name):
                self.assertNotIn(b"\r", path.read_bytes())


if __name__ == "__main__":
    unittest.main()
