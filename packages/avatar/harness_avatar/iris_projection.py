"""Ghost Bot v2 Milestone 3B: cross-language natural-prior iris and open-geometry multi-target projection.

Pure Python 3.11+ standard library. Mirrors ``runtime/iris_projection_runtime.mjs`` bit for bit.

Determinism scheme (shared with the JS runtime):

* Trigonometry only through the shared ``TRIG_LUT_4096`` (``SIN_LUT[i] = floor(sin(2*pi*i/4096) *
  2**24 + 0.5)``; ``lut_sin(theta)`` reads index ``floor(theta / TAU * 4096 + 0.5) & 4095``,
  ``lut_cos`` the index plus 1024). ``exp`` is a range-reduced degree-13 Taylor polynomial with
  ``2**k`` by square-and-multiply, integer powers use one fixed square-and-multiply sequence and
  square roots use the correctly rounded ``sqrt``; everything else is IEEE ``+ - * /`` written in
  the same order on both sides, so Python and JS produce identical doubles. Nothing calls a
  platform ``sin``/``cos``/``pow``/``exp``/``atan2``/``hypot``.
* Every number that leaves the projection is an integer: coordinates in 1e-4 units, genome values
  in 1e-6 units, colors as ``#rrggbb``. ``projection_hash`` is SHA-256 of the sorted-key compact
  UTF-8 JSON of the frame without the hash field.

Iris: the owner-frozen ``iris-studio-v1`` look (``atlas.mjs @ 77faef313b07``, ``field.mjs @
b44baed90909``, ``paint.mjs @ 3235f96c28b0``, ``portrait.mjs @ afd8419dbea4``) ported onto the shared
LUT. ``atlas-natural-v7`` is the toroidal natural-prior pigment field (area-preserving shears, warm
double-Gaussian quantiles, cool ribbon with a rare gem/silver/gold tail, mineral texture). The
iris ink is the frozen ``ink()`` along the frozen ``ray()`` from slice A's genome, sampled from
the pigment field directly (the frozen page caches the same field in a 1024^2 bilinear texture).
``iris_disc`` draws the intrinsic colour as a polar mosaic plus the true pupil contour;
``hardware_round_oled`` lights the same samples with the frozen round-screen ``lit()`` (neutral
silver stays neutral) inside the bezel; ``projected_2d`` draws the frozen portrait's flat
two-tone bean eye (capsule, rim, upper and lower ink, no highlight, no pupil shape) that shares
only the iris pigment; ``descriptor_3d`` exports frames, mounts and iris material parameters.

Assets: ``digital-asset-v1`` ``descriptor.layers`` follow the frozen ``mountSvg``: closed
``ellipse`` and ``bezier`` shapes in units where the 2D character canvas spans [-200, 200];
per-layer ``transform`` / ``jitter`` with independent offset channels ``(layer_index, axis)``
drawn from ``instance_seed``. Layers are placed through the skeleton's ``Sim(3)`` cascade
(normalized ``[-1, 1]^3``, y up, right-handed, ``R = Rz * Ry * Rx``; one normalized unit = 200
units), then sorted across assets by final depth ``z + 200 * frame_z``, ties broken by
``(asset_id, layer_index)``. Optical assets (``descriptor.eye_targets`` or an ``iris`` /
``iris.N`` / declared optical frame) draw over the targeted eyes in eye units (x: 100 = eye
half-width, y: 100 = eye half-height), clipped to the eye like the frozen contact lens.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import math
import re
import struct
from collections.abc import Iterable, Mapping
from typing import Any

from .projection import FORBIDDEN_FIELDS, canonical_json, validate_physical_event

__all__ = [
    "ATLAS_ID",
    "ATLAS_SPEC",
    "ATLAS_SPEC_SHA256",
    "BLEND_MODES",
    "CONVENTION",
    "FIELD_ID",
    "IRIS_PROJECTION_SCHEMA",
    "IRIS_SELF_OBS_SCHEMA",
    "IRIS_TARGETS",
    "OPTICAL_STATE_KEYS",
    "SKIN_MOUNT_SCHEMA",
    "TRIG_LUT_SHA256",
    "atlas_spec_sha256",
    "build_iris_self_observation",
    "compose_frame_transforms",
    "eval_iris_sample",
    "hit_test_iris_projection",
    "lut_cos",
    "lut_sin",
    "project_iris_embodiment",
    "render_iris_svg",
    "sample_natural_atlas_rgb",
    "trig_lut_sha256",
    "validate_optical_state",
]

IRIS_PROJECTION_SCHEMA = "iris-projection-v3"
IRIS_SELF_OBS_SCHEMA = "iris-self-obs-v3"
SKIN_MOUNT_SCHEMA = "skin-mount-v2"
GENOME_SCHEMA = "iris-genome-v2"
ATLAS_ID = "atlas-natural-v7"
FIELD_ID = "field-natural-v7"
IRIS_TARGETS = ("iris_disc", "hardware_round_oled", "projected_2d", "descriptor_3d")
BLEND_MODES = ("normal", "tint", "screen", "multiply", "overlay", "replace")
OPTICAL_STATE_KEYS = ("target", "viewport_px", "theme", "gaze_dx", "gaze_dy", "ambient_lux", "activity_pulse", "eye_index")
CONVENTION = {"angles": "degrees_ccw", "handedness": "right", "rotation_order": "Rz*Ry*Rx", "unit": 10000, "up_axis": "y", "units_per_frame_unit": 200}
SAFE_ASSET_MIMES = frozenset({"image/png", "image/webp", "image/jpeg", "image/svg+xml"})
THEME_BG = {"light": "#ffffff", "dark": "#0d1117"}
THEME_SHELL = {"light": "#d0d7de", "dark": "#30363d"}
RECENT_INTERACTIONS_MAX = 16
OPTICAL_FRAMES = ("iris", "iris.0", "iris.1")
SIM3_KEYS = ("x", "y", "z", "rx_deg", "ry_deg", "rz_deg", "scale")
LAYER_AXES = ("x", "y", "scale", "turn")
RESERVED_IDS = frozenset({"__proto__", "constructor", "prototype", "toString", "valueOf", "hasOwnProperty", "isPrototypeOf",
                          "propertyIsEnumerable", "toLocaleString", "__defineGetter__", "__defineSetter__", "__lookupGetter__",
                          "__lookupSetter__"})
# slice A's genome: the frozen gene() keys (contour, sampling, drift) plus the describe() labels
CONTOUR_KEYS = ("tilt", "core", "aspect", "lift", "slant", "inward", "outward", "neck", "lip", "foot",
                "a3", "b3", "a4", "b4", "a5", "b5", "a6", "b6", "warp", "edge")
SAMPLE_KEYS = ("longitude", "v", "turn", "span", "phase", "curl", "haze", "grain", "cut", "mist", "mineral", "growth", "stain", "bloom",
               "drift")
GENOME_KEYS = CONTOUR_KEYS + SAMPLE_KEYS + ("u", "s", "m")

Q = 10000
Q6 = 1_000_000
UNITS = 200  # 2D character units per normalized frame unit; the canvas spans [-200, 200]
EYE_GAP_X = 0.2735  # default eye centres at x = -/+ 0.2735 (the frozen portrait's 82 of 300 units apart)
EYE_HALF_W = 14.13  # bean eye half-width in units (frozen: width 21.2 of 300 at n >= 48)
EYE_HALF_W_SMALL = 15.67  # n < 48 widens the bean (frozen divisor 2.38 instead of 2.75)
EYE_HALF_H = 33.0  # bean eye half-height in units (frozen: height 49.5 of 300)
EYE_Z = 55  # the frozen portrait's eye depth among asset layers
SMALL_BELOW_PX = 48  # frozen render(): n < 48 is the small variant
CONTOUR_POINTS = (48, 160)  # pupil contour vertices: small / full
SWATCH_RADII = (0.28, 0.38, 0.45)
SWATCH_N = 256
_STR_LIMIT = 4096
_ID_LIMIT = 128
_HEX64 = re.compile(r"[0-9a-f]{64}")
_FILL = re.compile(r"#[0-9a-fA-F]{6}")
_ASSET_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}")
_INJECTION = re.compile(
    r"<[ \t\r\n]*/?[ \t\r\n]*(?:[Ss][Cc][Rr][Ii][Pp][Tt]|[Ss][Vv][Gg]|[Ff][Oo][Rr][Ee][Ii][Gg][Nn][Oo][Bb][Jj][Ee][Cc][Tt]|[Ii][Ff][Rr][Aa][Mm][Ee]|[Oo][Bb][Jj][Ee][Cc][Tt]|[Ee][Mm][Bb][Ee][Dd])"
    r"|[Jj][Aa][Vv][Aa][Ss][Cc][Rr][Ii][Pp][Tt][ \t\r\n]*:"
    r"|[Vv][Bb][Ss][Cc][Rr][Ii][Pp][Tt][ \t\r\n]*:"
    r"|[Dd][Aa][Tt][Aa][ \t\r\n]*:[ \t\r\n]*[Tt][Ee][Xx][Tt]/[Hh][Tt][Mm][Ll]"
    r"|(?<![A-Za-z0-9_])[Oo][Nn][A-Za-z]+[ \t\r\n]*="
)
_SAFE_URI = re.compile(r"(?:https://[^ \t\r\n\"'<>]+|data:image/(?:png|webp|jpeg);base64,[A-Za-z0-9+/=]+|[A-Za-z0-9._\-/]+)")

# ── TRIG_LUT_4096 (quarter wave; the full table is rebuilt exactly and pinned by its hash) ─────
SIN_QUARTER = (
    0, 25736, 51472, 77208, 102943, 128678, 154413, 180148, 205882, 231616, 257349, 283082,
    308814, 334545, 360275, 386005, 411733, 437461, 463188, 488913, 514638, 540361, 566083, 591804,
    617523, 643240, 668957, 694671, 720384, 746096, 771805, 797513, 823219, 848923, 874625, 900325,
    926023, 951718, 977411, 1003103, 1028791, 1054478, 1080161, 1105843, 1131521, 1157197, 1182870, 1208541,
    1234209, 1259873, 1285535, 1311194, 1336849, 1362502, 1388151, 1413797, 1439440, 1465079, 1490715, 1516348,
    1541976, 1567602, 1593223, 1618841, 1644455, 1670065, 1695671, 1721273, 1746871, 1772465, 1798055, 1823640,
    1849222, 1874799, 1900371, 1925939, 1951503, 1977062, 2002616, 2028166, 2053710, 2079250, 2104785, 2130315,
    2155841, 2181361, 2206875, 2232385, 2257890, 2283389, 2308883, 2334371, 2359854, 2385331, 2410803, 2436269,
    2461729, 2487183, 2512632, 2538075, 2563511, 2588942, 2614367, 2639785, 2665197, 2690603, 2716003, 2741396,
    2766783, 2792163, 2817537, 2842904, 2868265, 2893618, 2918965, 2944305, 2969638, 2994964, 3020283, 3045595,
    3070900, 3096197, 3121487, 3146770, 3172046, 3197314, 3222574, 3247827, 3273072, 3298310, 3323540, 3348762,
    3373976, 3399182, 3424380, 3449570, 3474752, 3499926, 3525092, 3550249, 3575398, 3600538, 3625670, 3650794,
    3675909, 3701015, 3726113, 3751201, 3776281, 3801352, 3826415, 3851468, 3876512, 3901547, 3926572, 3951589,
    3976596, 4001594, 4026583, 4051562, 4076531, 4101491, 4126441, 4151381, 4176312, 4201233, 4226144, 4251045,
    4275936, 4300817, 4325688, 4350549, 4375399, 4400239, 4425069, 4449889, 4474698, 4499496, 4524284, 4549061,
    4573827, 4598583, 4623328, 4648062, 4672785, 4697497, 4722198, 4746888, 4771567, 4796234, 4820890, 4845535,
    4870169, 4894791, 4919401, 4944000, 4968587, 4993163, 5017727, 5042279, 5066819, 5091347, 5115864, 5140368,
    5164860, 5189340, 5213808, 5238263, 5262706, 5287137, 5311555, 5335961, 5360355, 5384735, 5409103, 5433459,
    5457801, 5482131, 5506447, 5530751, 5555042, 5579320, 5603584, 5627836, 5652074, 5676299, 5700510, 5724708,
    5748893, 5773064, 5797221, 5821365, 5845495, 5869612, 5893714, 5917803, 5941878, 5965939, 5989986, 6014018,
    6038037, 6062041, 6086031, 6110007, 6133968, 6157915, 6181848, 6205765, 6229669, 6253557, 6277431, 6301290,
    6325135, 6348964, 6372779, 6396578, 6420363, 6444132, 6467886, 6491625, 6515349, 6539057, 6562750, 6586428,
    6610090, 6633736, 6657367, 6680982, 6704582, 6728165, 6751733, 6775285, 6798821, 6822341, 6845845, 6869333,
    6892805, 6916260, 6939699, 6963122, 6986529, 7009919, 7033292, 7056649, 7079990, 7103313, 7126620, 7149911,
    7173184, 7196441, 7219680, 7242903, 7266109, 7289297, 7312468, 7335623, 7358759, 7381879, 7404981, 7428066,
    7451133, 7474183, 7497215, 7520230, 7543226, 7566205, 7589167, 7612110, 7635036, 7657943, 7680833, 7703704,
    7726557, 7749393, 7772209, 7795008, 7817788, 7840550, 7863294, 7886019, 7908725, 7931413, 7954082, 7976732,
    7999364, 8021976, 8044570, 8067145, 8089701, 8112238, 8134756, 8157255, 8179734, 8202195, 8224636, 8247057,
    8269459, 8291842, 8314205, 8336549, 8358873, 8381178, 8403462, 8425727, 8447972, 8470197, 8492403, 8514588,
    8536753, 8558898, 8581023, 8603128, 8625213, 8647277, 8669321, 8691345, 8713348, 8735330, 8757292, 8779234,
    8801154, 8823054, 8844934, 8866792, 8888630, 8910447, 8932242, 8954017, 8975771, 8997503, 9019214, 9040905,
    9062573, 9084221, 9105847, 9127452, 9149035, 9170597, 9192137, 9213655, 9235152, 9256627, 9278081, 9299512,
    9320922, 9342309, 9363675, 9385019, 9406340, 9427640, 9448917, 9470172, 9491405, 9512615, 9533803, 9554969,
    9576112, 9597232, 9618330, 9639406, 9660458, 9681488, 9702495, 9723480, 9744441, 9765380, 9786295, 9807188,
    9828057, 9848903, 9869727, 9890526, 9911303, 9932056, 9952786, 9973493, 9994176, 10014835, 10035471, 10056084,
    10076672, 10097237, 10117779, 10138296, 10158790, 10179259, 10199705, 10220127, 10240524, 10260898, 10281247, 10301572,
    10321873, 10342150, 10362402, 10382630, 10402834, 10423013, 10443167, 10463297, 10483403, 10503483, 10523539, 10543570,
    10563577, 10583558, 10603515, 10623447, 10643353, 10663235, 10683091, 10702923, 10722729, 10742510, 10762266, 10781996,
    10801701, 10821380, 10841035, 10860663, 10880266, 10899844, 10919395, 10938922, 10958422, 10977896, 10997345, 11016768,
    11036165, 11055536, 11074881, 11094200, 11113493, 11132759, 11152000, 11171214, 11190402, 11209563, 11228699, 11247807,
    11266890, 11285945, 11304975, 11323977, 11342953, 11361903, 11380825, 11399721, 11418590, 11437432, 11456247, 11475035,
    11493797, 11512531, 11531238, 11549918, 11568571, 11587196, 11605794, 11624365, 11642909, 11661425, 11679914, 11698375,
    11716809, 11735215, 11753594, 11771945, 11790268, 11808564, 11826831, 11845071, 11863283, 11881467, 11899623, 11917752,
    11935852, 11953924, 11971967, 11989983, 12007971, 12025930, 12043861, 12061763, 12079638, 12097483, 12115301, 12133089,
    12150850, 12168581, 12186284, 12203959, 12221604, 12239221, 12256809, 12274369, 12291899, 12309400, 12326873, 12344316,
    12361731, 12379116, 12396472, 12413799, 12431097, 12448366, 12465605, 12482815, 12499995, 12517147, 12534268, 12551360,
    12568423, 12585456, 12602460, 12619433, 12636378, 12653292, 12670177, 12687031, 12703856, 12720651, 12737417, 12754152,
    12770857, 12787532, 12804177, 12820792, 12837376, 12853931, 12870455, 12886949, 12903413, 12919846, 12936249, 12952621,
    12968963, 12985275, 13001556, 13017806, 13034026, 13050215, 13066373, 13082500, 13098597, 13114663, 13130698, 13146702,
    13162675, 13178618, 13194529, 13210409, 13226258, 13242076, 13257863, 13273619, 13289343, 13305036, 13320698, 13336329,
    13351928, 13367495, 13383032, 13398536, 13414009, 13429451, 13444861, 13460240, 13475586, 13490901, 13506185, 13521436,
    13536656, 13551844, 13566999, 13582123, 13597215, 13612276, 13627304, 13642299, 13657263, 13672195, 13687095, 13701962,
    13716797, 13731600, 13746370, 13761108, 13775814, 13790488, 13805129, 13819737, 13834313, 13848856, 13863367, 13877845,
    13892291, 13906703, 13921083, 13935431, 13949745, 13964027, 13978276, 13992492, 14006675, 14020825, 14034942, 14049026,
    14063077, 14077095, 14091080, 14105031, 14118950, 14132835, 14146687, 14160505, 14174291, 14188043, 14201761, 14215446,
    14229098, 14242716, 14256301, 14269852, 14283370, 14296854, 14310304, 14323721, 14337104, 14350453, 14363769, 14377050,
    14390298, 14403512, 14416692, 14429838, 14442951, 14456029, 14469073, 14482083, 14495059, 14508001, 14520909, 14533783,
    14546622, 14559427, 14572198, 14584935, 14597637, 14610305, 14622939, 14635538, 14648103, 14660633, 14673129, 14685590,
    14698017, 14710409, 14722767, 14735090, 14747378, 14759632, 14771850, 14784034, 14796184, 14808298, 14820378, 14832422,
    14844432, 14856407, 14868347, 14880252, 14892122, 14903957, 14915756, 14927521, 14939251, 14950945, 14962604, 14974228,
    14985817, 14997371, 15008889, 15020372, 15031819, 15043232, 15054608, 15065950, 15077256, 15088526, 15099761, 15110960,
    15122124, 15133253, 15144345, 15155402, 15166424, 15177409, 15188359, 15199273, 15210152, 15220995, 15231801, 15242572,
    15253308, 15264007, 15274670, 15285298, 15295889, 15306444, 15316964, 15327447, 15337895, 15348306, 15358681, 15369020,
    15379323, 15389589, 15399820, 15410014, 15420172, 15430293, 15440379, 15450427, 15460440, 15470416, 15480356, 15490260,
    15500126, 15509957, 15519751, 15529508, 15539229, 15548914, 15558561, 15568173, 15577747, 15587285, 15596786, 15606251,
    15615678, 15625069, 15634424, 15643741, 15653022, 15662266, 15671472, 15680643, 15689776, 15698872, 15707931, 15716954,
    15725939, 15734887, 15743799, 15752673, 15761510, 15770310, 15779073, 15787799, 15796488, 15805140, 15813754, 15822331,
    15830871, 15839374, 15847839, 15856268, 15864658, 15873012, 15881328, 15889607, 15897848, 15906052, 15914219, 15922348,
    15930439, 15938494, 15946510, 15954489, 15962431, 15970335, 15978201, 15986030, 15993821, 16001575, 16009291, 16016969,
    16024610, 16032213, 16039778, 16047305, 16054795, 16062247, 16069661, 16077037, 16084375, 16091676, 16098939, 16106163,
    16113350, 16120499, 16127610, 16134683, 16141719, 16148716, 16155675, 16162596, 16169479, 16176324, 16183131, 16189900,
    16196631, 16203324, 16209978, 16216595, 16223173, 16229713, 16236215, 16242679, 16249104, 16255492, 16261841, 16268151,
    16274424, 16280658, 16286854, 16293011, 16299131, 16305211, 16311254, 16317258, 16323224, 16329151, 16335040, 16340890,
    16346702, 16352476, 16358211, 16363907, 16369565, 16375185, 16380766, 16386308, 16391812, 16397277, 16402704, 16408092,
    16413442, 16418753, 16424025, 16429259, 16434454, 16439610, 16444727, 16449806, 16454846, 16459848, 16464811, 16469735,
    16474620, 16479466, 16484274, 16489043, 16493773, 16498464, 16503117, 16507731, 16512305, 16516841, 16521338, 16525797,
    16530216, 16534596, 16538938, 16543240, 16547504, 16551729, 16555914, 16560061, 16564169, 16568238, 16572268, 16576259,
    16580211, 16584124, 16587997, 16591832, 16595628, 16599385, 16603102, 16606781, 16610420, 16614021, 16617582, 16621104,
    16624588, 16628032, 16631436, 16634802, 16638129, 16641416, 16644664, 16647874, 16651044, 16654174, 16657266, 16660318,
    16663331, 16666305, 16669240, 16672136, 16674992, 16677809, 16680587, 16683325, 16686025, 16688685, 16691305, 16693887,
    16696429, 16698932, 16701396, 16703820, 16706205, 16708551, 16710857, 16713124, 16715352, 16717540, 16719689, 16721799,
    16723869, 16725900, 16727892, 16729844, 16731757, 16733631, 16735465, 16737260, 16739015, 16740731, 16742408, 16744045,
    16745643, 16747202, 16748721, 16750200, 16751640, 16753041, 16754403, 16755725, 16757007, 16758250, 16759454, 16760618,
    16761743, 16762828, 16763874, 16764881, 16765847, 16766775, 16767663, 16768512, 16769321, 16770091, 16770821, 16771512,
    16772163, 16772775, 16773347, 16773880, 16774374, 16774828, 16775242, 16775617, 16775953, 16776249, 16776505, 16776723,
    16776900, 16777038, 16777137, 16777196, 16777216,
)


def _full_lut() -> tuple[int, ...]:
    out = []
    for i in range(4096):
        if i <= 1024:
            out.append(SIN_QUARTER[i])
        elif i <= 2048:
            out.append(SIN_QUARTER[2048 - i])
        elif i <= 3072:
            out.append(-SIN_QUARTER[i - 2048])
        else:
            out.append(-SIN_QUARTER[4096 - i])
    return tuple(out)


SIN_LUT = _full_lut()
TRIG_LUT_SHA256 = "a27c332f93dac7313e2e0ec04c25edbb1198e028f962645bb1daefa8ae3ffd4e"
PI = 3.141592653589793
TAU = 2 * PI


def trig_lut_sha256() -> str:
    """SHA-256 of the full table as little-endian int32 (must equal ``TRIG_LUT_SHA256``)."""
    return hashlib.sha256(struct.pack("<4096i", *SIN_LUT)).hexdigest()


def _lut_index(theta: float) -> int:
    return math.floor((theta / TAU) * 4096 + 0.5) & 4095


def lut_sin(theta: float) -> float:
    return SIN_LUT[_lut_index(theta)] / 16777216


def lut_cos(theta: float) -> float:
    return SIN_LUT[(_lut_index(theta) + 1024) & 4095] / 16777216


def _ipow(x: float, n: int) -> float:
    """``x ** n`` for a small non-negative int by one fixed square-and-multiply sequence."""
    r = 1.0
    b = x
    while n:
        if n & 1:
            r = r * b
        b = b * b
        n >>= 1
    return r


_EXP_C = (1.0, 1.0, 0.5, 0.16666666666666666, 0.041666666666666664, 0.008333333333333333, 0.001388888888888889,
          0.0001984126984126984, 2.48015873015873e-05, 2.7557319223985893e-06, 2.755731922398589e-07,
          2.505210838544172e-08, 2.08767569878681e-09, 1.6059043836821613e-10)
_LN2_HI = 0.6931471803691238
_LN2_LO = 1.9082149292705877e-10
_INV_LN2 = 1.4426950408889634


def _exp(x: float) -> float:
    """``e ** x`` for ``|x| <= 700`` from IEEE ``+ - * /`` only: ``2**k * P13(r)``, ``|r| <= ln2 / 2``."""
    k = math.floor(x * _INV_LN2 + 0.5)
    r = (x - k * _LN2_HI) - k * _LN2_LO
    s = _EXP_C[13]
    for i in range(12, -1, -1):
        s = s * r + _EXP_C[i]
    return s * _ipow(2.0, k) if k >= 0 else s / _ipow(2.0, -k)


def _unit(x: float) -> float:
    return max(0.0, min(1.0, x))


def _smooth(x: float) -> float:
    return x * x * (3 - 2 * x)


def _ease(x: float) -> float:
    a = _unit(x)
    return a * a * (3 - 2 * a)


def _fract(x: float) -> float:
    return x - math.floor(x)


def _u32(x: int) -> int:
    return x & 0xFFFFFFFF


def _imul(a: int, b: int) -> int:
    """``Math.imul`` on the low 32 bits, kept as an unsigned bit pattern."""
    return (_u32(a) * _u32(b)) & 0xFFFFFFFF


def _jsmod(a: float, n: float) -> float:
    """JS ``%`` (sign of the dividend) for the integer-valued operands used here."""
    return math.fmod(a, n)


def _q4(x: float) -> int:
    return math.floor(x * 10000 + 0.5)


def _q6(x: float) -> int:
    return math.floor(x * 1000000 + 0.5)


def _byte(x: float) -> int:
    """Canvas byte of a 0..255 value: clamp, then round half up (``Math.round``)."""
    return math.floor(_unit(x / 255) * 255 + 0.5)


def _hex(rgb: Iterable[float]) -> str:
    return "#" + "".join(f"{_byte(c):02x}" for c in rgb)


# ── atlas-natural-v7 (port of the frozen atlas.mjs @ 77faef313b07) ──────────────


def _hash2(i: int, j: int) -> float:
    x = _imul(i + 273, 0x9E3779B1) ^ _imul(j + 77, 0x27D4EB2D)
    x = _imul(x ^ (x >> 15), 0x85EBCA6B)
    return (x ^ (x >> 16)) / 4294967296


def _waves(u: float, v: float, n: int) -> float:
    x = u * n
    y = v * n
    i = math.floor(x)
    j = math.floor(y)
    a = _smooth(x - i)
    b = _smooth(y - j)

    def knot(kx: int, ky: int) -> float:
        return _hash2(int(_jsmod(kx + n * 2, n)) + n, int(_jsmod(ky + 2 * n, n)) - n)

    def row(ky: int) -> float:
        return knot(i, ky) * (1 - a) + knot(i + 1, ky) * a

    return (1 - b) * row(j) + b * row(j + 1) - 0.5


def _coordinates(u: float, v: float) -> tuple[float, float]:
    a = u + 0.124 * lut_sin(TAU * v + 0.5) + 0.044 * lut_sin(2 * TAU * v - 0.8) + 0.012 * lut_sin(4 * TAU * v)
    y = v + 0.098 * lut_sin(TAU * a - 0.7) + 0.028 * lut_cos(3 * TAU * a + 0.33)
    x = a + 0.074 * lut_sin(TAU * y - 0.73) + 0.027 * lut_sin(3 * TAU * y + 1.1)
    return _fract(x + 0.47), _fract(y + 0.17)


def _quantiles(components: tuple[tuple[float, float, float], ...], lo: float, hi: float) -> list[float]:
    n = 2048
    cdf = [0.0] * (n + 1)
    dx = (hi - lo) / n
    for mass, mu, sigma in components:
        values = [0.0] * (n + 1)
        for i in range(1, n + 1):
            x = lo + (i - 0.5) * dx
            z = (x - mu) / sigma
            values[i] = values[i - 1] + _exp(-0.5 * (z * z))
        for i in range(1, n + 1):
            cdf[i] += mass * values[i] / values[n]
    lut = []
    j = 1
    for i in range(n + 1):
        p = cdf[n] * i / n
        while j < n and cdf[j] < p:
            j += 1
        lut.append(lo + dx * (j - 1 + (p - cdf[j - 1]) / (cdf[j] - cdf[j - 1])))
    return lut


def _interp(lut: list[float], t: float) -> float:
    n = 2048
    x = _unit(t) * n
    i = min(n - 1, math.floor(x))
    return lut[i] + (x - i) * (lut[i + 1] - lut[i])


_WARM_COMPONENTS = ((0.50, 57.0, 15.0), (0.30, 111.0, 21.0))
_NORMAL_COMPONENTS = ((1.0, 0.0, 1.0),)
_WARM_LUT = _quantiles(_WARM_COMPONENTS, 24.0, 163.0)
_NORMAL_LUT = _quantiles(_NORMAL_COMPONENTS, -2.38, 2.38)


def _wave_z(t: float) -> float:
    return _interp(_NORMAL_LUT, 2 * abs(_fract(t) - 0.5))


def _fade(x: float, mid: float, w: float) -> float:
    return _smooth(_unit(0.5 + 0.5 * (x - mid) / w))


def _blend(a: list[float], b: list[float] | tuple[float, ...], f: float) -> list[float]:
    return [a[k] + f * (b[k] - a[k]) for k in range(3)]


_RIVER = ((124, 125, 76), (61, 121, 98), (75, 126, 158), (103, 115, 135), (61, 95, 199), (141, 76, 187), (199, 72, 108))
_RARE = ((191, 201, 219), (242, 176, 53))


def _pigment(u: float, v: float) -> list[float]:
    u = _fract(u)
    v = _fract(v)
    x, y = _coordinates(u, v)
    p = _fract(x + 0.1) - 0.1
    q = _fract(x + 0.60) + 0.40
    w = 2 * abs(p - 0.4)
    warm_area = 1 - _fade(w, 0.8, 0.054)
    z = _wave_z(y + 0.32 * p + 0.054 * lut_sin(3 * TAU * p))
    l = _interp(_WARM_LUT, w / 0.8)  # noqa: E741
    warmth = _fade(l, 62, 42)
    copper = _wave_z(2 * y - 0.17 + 0.34 * p)
    red = 4 + warmth * 36 + z * (5 + 7 * warmth)
    blue = 5 + warmth * 30 - 6 * copper + z * 5
    brown = [l + red, l - 0.36 * red + 0.16 * blue, l - blue]
    across = _wave_z(4 * q + 0.17 * lut_sin(TAU * y) + 0.24)
    h = _wave_z(y + 0.3 * q)
    m = 18 * across + 9 * h
    river = _blend(list(_RIVER[0]), _RIVER[1], _fade(y, 0.18, 0.135))
    river = _blend(river, _RIVER[2], _fade(y, 0.4, 0.14))
    river = _blend(river, _RIVER[3], _fade(y, 0.626, 0.115))
    river = _blend(river, _RIVER[4], _fade(y, 0.75, 0.04))
    river = _blend(river, _RIVER[5], _fade(y, 0.81, 0.055))
    river = _blend(river, _RIVER[6], _fade(y, 0.887, 0.059))
    rare = _blend(list(_RARE[0]), _RARE[1], _fade(q, 0.90, 0.05))
    river = _blend(river, rare, _fade(y, 0.95, 0.021))
    river = _blend(river, rare, 1 - _fade(y, 0, 0.021))
    river = _blend(river, _RIVER[0], _fade(y, 1, 0.021))
    base = _blend(brown, [c + m for c in river], 1 - warm_area)
    a = u + 0.019 * lut_sin(2 * TAU * v) + 0.014 * _waves(u, v, 9)
    b = v + 0.025 * lut_cos(TAU * u) + 0.017 * _waves(v, u, 7)
    field = _waves(a, b, 9)
    grain = _waves(b, a, 37)
    silk = _waves(a, b, 112)
    vein = lut_sin(14 * field + 3 * grain + TAU * (a + 2 * b))
    facet = 1 / (1 + 144 * vein * vein)
    depth = 1 + 0.27 * field + 0.145 * grain + 0.075 * silk + 0.083 * (facet - 0.1)
    return [255 * _unit(c * depth / 255) for c in base]


# ── field (port of the frozen field.mjs @ b44baed90909 radius / ray / uv / ink / material) ──


def _radius(g: Mapping[str, float], t: float) -> float:
    a = t + TAU / 4 - g["tilt"]
    x = lut_cos(a)
    y = lut_sin(a)
    u = 1 - x
    v = 1 + x
    axis = (g["lift"] * x + g["slant"] * 2 * x * y
            - g["inward"] / (1 + g["neck"] * math.sqrt(2 * u + 0.0001) + g["lip"] * u)
            + g["outward"] / (1 + g["foot"] * math.sqrt(2 * v + 0.0004) + 2 * v))
    q = a + g["warp"] * 2 * x * y
    f = (g["b3"] * lut_cos(3 * q + g["a3"]) + g["b4"] * lut_cos(4 * q + g["a4"])
         + g["b5"] * lut_cos(5 * q + g["a5"]) + g["b6"] * lut_cos(6 * q + g["a6"]))
    h = axis + f + g["edge"] * f * f
    return g["core"] * (1 + h / math.sqrt(1 + 1.6 * h * h)) / math.sqrt(x * x + y * y / (g["aspect"] * g["aspect"]))


def _random2(i: int, j: int, s: int) -> float:
    a = _imul(i, 0x7FEB352D) ^ _imul(j, 0x846CA68B) ^ _u32(s)
    a = _imul(a ^ (a >> 16), 0x9E3779B1)
    return (a ^ (a >> 13)) / 4294967296


def _value(t: float, n: int, s: int) -> float:
    x = t * n
    i = math.floor(x)
    a = x - i
    w = a * a * (3 - 2 * a)

    def f(k: int) -> float:
        return _random2(int(_jsmod(_jsmod(k, n) + n, n)), n, s)

    return f(i) * (1 - w) + f(i + 1) * w


def _ray(g: Mapping[str, Any], t: float) -> dict[str, float]:
    a = t + g["phase"]
    q = a / TAU + 0.018 * lut_sin(3 * a + g["turn"]) + 0.008 * lut_sin(5 * a)
    salt = g["salt"]
    wide = _value(q, 13, salt)
    slim = _value(q, 45, salt)
    cut = _value(q, 105, salt)
    grain = _value(q, 211, salt)
    return {"t": t, "edge": _radius(g, t), "k": 0.041 * lut_sin(5 * a) + 0.019 * lut_sin(9 * a + g["turn"]),
            "twist": g["curl"] + 0.028 * lut_sin(4 * a), "q": q, "wide": wide, "slim": slim, "cut": cut, "grain": grain,
            "tip": 0.18 + 0.34 * g["growth"] + 0.19 * wide + 0.093 * (slim - 0.5) + 0.037 * (cut - 0.5),
            "tint": lut_sin(2 * a + 0.72 * lut_sin(3 * a) + g["turn"])}


def _uv(g: Mapping[str, Any], line: Mapping[str, float], f: float) -> tuple[float, float]:
    theta = line["t"] + g["turn"]
    a = theta + line["twist"] * f
    r = (0.22 + line["k"]) * (1 - f) + f
    p = line["edge"] + (1 - line["edge"]) * f
    x = p * lut_cos(theta)
    y = p * lut_sin(theta)
    cross = x + 0.11 * lut_sin(3 * y + g["phase"])
    band = 0.76 * lut_sin(1.4 * cross) + 0.10 * lut_sin(3.9 * cross)
    d = g["drift"]
    return (g["u"] + g["s"] * ((1 - d) * r * lut_cos(a) + d * band),
            g["v"] + g["s"] * ((1 - d) * r * lut_sin(a) + d * (0.39 * y + 0.08 * lut_sin(2.4 * x + g["phase"]))))


def _dust(a: float, f: float, s: int, n: int) -> float:
    x = n * a
    y = f * n / 7
    i = math.floor(x)
    j = math.floor(y)
    ii = int(_jsmod(_jsmod(i, n) + n, n))
    key = _random2(ii, j, s)
    dx = x - i - 0.3 - 0.4 * _random2(ii, j, _u32(s) ^ 93)
    dy = y - j - 0.3 - 0.4 * _random2(ii, j, _u32(s) ^ 7)
    r = _unit(1 - (dx * dx + dy * dy) * (11 + 12 * key))
    return r * r * _unit((key - 0.84) * 8)


_DEEP = (13, 11, 14)


def _ink(g: Mapping[str, Any], line: Mapping[str, float], f: float) -> list[float]:
    u, v = _uv(g, line, f)
    c = _pigment(u, v)
    q, tip, wide, slim, grain, cut, tint = (line[k] for k in ("q", "tip", "wide", "slim", "grain", "cut", "tint"))
    strength = max(c) / 255
    silk = g["stain"] * g["stain"]
    inner = 1 - _ease((f - tip + 0.04) / 0.09)
    fan = q + 0.046 * silk * lut_sin(6 * f + 3 * line["t"] + g["turn"]) + g["curl"] * f * 0.11
    salt = g["salt"]
    agate = _value(fan, 27, salt)
    strata = lut_sin((14 + 21 * g["bloom"]) * f + 7 * agate + wide * 3)
    inclusion = 1 / (1 + strata * strata * 18)
    radial = 0.66 * slim + 0.57 * cut + 0.39 * grain - 0.81
    seam = f - tip + 0.026 * lut_sin(18 * f + g["turn"] + 7 * wide)
    border = 1 / (1 + seam * seam * 1150)
    forks = _value(fan + 0.013 * f * lut_sin(4 * f + wide * 4), 76, salt)
    crystal = (0.115 + 0.51 * g["grain"]) * (radial * (0.55 + 0.45 * inner) + 0.41 * (forks - 0.5))
    facets = (0.04 + 0.51 * g["cut"]) * (_ease(4 * (slim - 0.36)) - 0.5) * (1 - _ease((f - 0.18 - 0.66 * cut) / 0.12))
    mist = g["mist"]
    deposit = (0.03 + 1.22 * mist * mist) * (_dust(q, f, salt, 106) + 0.71 * _dust(q + 0.17, f, _u32(salt) ^ 39, 228))
    extent = 0.53 + 0.47 * _ease(f / 0.22) - 0.7 * _ease((f - 0.71 - 0.12 * g["mineral"]) / (0.29 - 0.12 * g["mineral"]))
    density = extent * (0.78 + 0.29 * wide + (crystal + facets) * (1 - 0.89 * silk) + (0.04 + 0.28 * g["growth"]) * border
                        - 0.24 * mist * mist + silk * (0.78 * agate - 0.52 + 0.16 * inclusion) + 0.22 * (forks - 0.5))
    opal = _unit(deposit + border * (0.01 + 0.21 * g["cut"]) + inclusion * (0.01 + 0.12 * silk) * (0.35 + 0.65 * wide)
                 + (0.13 + 0.32 * g["bloom"]) * _ease((grain + cut + slim - 1.44) * 1.1) * (0.23 + 0.77 * inner)
                 + 0.17 * mist * _ease((forks + wide - 1.04) * 1.55))
    shift = 0.28 * (g["stain"] - 0.5) * (inner - 0.35) + 0.08 * tint * g["mineral"] + 0.30 * (g["haze"] - 0.5) * inner
    out = []
    for k in range(3):
        pig = c[k] + abs(shift) * (c[(k + (1 if shift < 0 else 2)) % 3] - c[k])
        band = _DEEP[k] + (pig - _DEEP[k]) * density
        mineral = 56 + 0.51 * c[k] + 0.39 * 255 * strength
        out.append(band + (mineral - band) * opal)
    return out


def _line_at(g: Mapping[str, Any], index: int) -> dict[str, float]:
    """The frozen material() precomputes 4096 rays at ``tau * i / 4096`` and reads the nearest."""
    return _ray(g, TAU * (index & 4095) / 4096)


def _core_rgb(g: Mapping[str, Any]) -> list[float]:
    acc = [0.0, 0.0, 0.0]
    for i in range(32):
        c = _ink(g, _ray(g, TAU * i / 32), 0.5)
        for k in range(3):
            acc[k] += c[k] / 32
    return [(10, 9, 14)[k] + 0.103 * acc[k] for k in range(3)]


def _material(g: Mapping[str, Any], pupil: list[float], index: int, r: float, n: int, scale: float) -> list[float]:
    """One pixel of the frozen material(): iris ink outside the scaled contour, blended into the pupil core."""
    line = _line_at(g, index)
    big_r = line["edge"] * scale
    u = _unit((r - big_r) * n * 0.46 + 0.5)
    mix = u * u * (3 - 2 * u)
    ink = _ink(g, line, _unit((r - big_r) / (1 - big_r))) if mix > 0 else [0.0, 0.0, 0.0]
    return [ink[k] * mix + pupil[k] * (1 - mix) for k in range(3)]


def _screen_lit(g: Mapping[str, Any], px: list[int], well: list[float], x: float, y: float, r: float, edge: float) -> list[float]:
    """One pixel of the frozen paint.lit() for the round screen (``style === 3``), from byte inputs."""
    slant = g["tilt"]
    glint = 0.5 + 0.5 * lut_cos(g["phase"])
    d = r - edge
    core = 1 - _ease((d + 0.004) / 0.021)
    y1 = y + x * slant * 0.5
    s = _ease((y1 + 0.46 + 0.12 * x * x) / 1.20)
    depth = _ease((d + 0.01) / 0.083)
    t = _ease((r - 0.79) / 0.17)
    rim = 1 - 0.21 * t - 0.76 * _ease((r - 0.875) / 0.125)
    offset = x + 0.09 - 0.18 * glint
    dome = _ease((y1 - 0.422 - 0.69 * offset * offset) / 0.043)
    dy = y1 - 0.62
    beam = _ease(1 - 1.12 * offset * offset - 5.2 * (dy * dy))
    arc = beam * (0.21 + 0.79 * dome)
    hi = max(px) / 255
    lo = min(px) / 255
    moon = arc * (0.42 + 0.58 * _ease(hi / 0.78))
    spread = hi - lo
    weight = _ease(spread / (0.08 + 0.54 * hi)) * (0.23 + 0.77 * _ease(hi / 0.78))
    transmission = (0.79 + 0.09 * s) / max(0.16, hi)
    absorption = lo / (hi + 0.01) * (0.32 + 0.51 * s)
    power = 0.75 + 0.28 * s
    near = 0.84 + 0.16 * depth
    ri = r - 0.32
    inner = _ease(1 - 7.35 * (ri * ri))
    contact = _ease((d + 0.004) / 0.025) * _ease((0.055 - d) / 0.062)
    spark = (0.54 + 0.46 * hi) * _ease(1 - 7.5 * offset * offset - 66 * (dy * dy))
    out = []
    for k in range(3):
        dye = px[k] / 255
        hue = (dye - lo) / max(0.05, spread)
        diffuse = dye * transmission
        tint = diffuse + weight * (absorption + (1 - absorption) * hue - diffuse)
        jewel = tint * (power + 0.64 * (1 - tint) * s) * near * (0.51 + 0.605 * hi)
        glass = dye * power * near * 0.965
        light = glass + weight * (jewel - glass)
        light += (1 - light) * ((0.18 + 0.55 * tint) * moon + 0.14 * spark)
        light += (1 - light) * (tint * 0.19 + 0.032) * (0.73 * inner + 0.27 * contact) * (1 - s) * 0.32
        light = light * rim + (1 - rim) * (0.02 + 0.04 * tint)
        pupil = well[k] * (0.44 + 0.78 * _ease((y + 0.36) / 0.7)) + 0.013 + 0.007 * s
        out.append(255 * (light * (1 - core) + core * pupil))
    return out


# ── per-pixel disc raster (frozen material() and round-screen lit()) as a deterministic PNG ─────

_ATAN_C = tuple((1.0 if n % 2 == 0 else -1.0) / (2 * n + 1) for n in range(24))
_TAN_PI_8 = 0.41421356237309503
RASTER_MAX_PX = 128


def _atan_unit(t: float) -> float:
    """``atan(t)`` for ``|t| <= tan(pi/8)``: odd Taylor series, 24 terms, Horner in ``t**2``."""
    z = t * t
    s = _ATAN_C[23]
    for i in range(22, -1, -1):
        s = s * z + _ATAN_C[i]
    return t * s


def _angle(x: float, y: float) -> float:
    """``atan2(y, x)`` from IEEE ``+ - * /`` only (octant reduction, then ``_atan_unit``)."""
    ax = abs(x)
    ay = abs(y)
    if ax == 0 and ay == 0:
        return 0.0
    swap = ay > ax
    z = ax / ay if swap else ay / ax
    a = PI / 4 + _atan_unit((z - 1) / (z + 1)) if z > _TAN_PI_8 else _atan_unit(z)
    if swap:
        a = PI / 2 - a
    if x < 0:
        a = PI - a
    return -a if y < 0 else a


_CRC_TABLE = []
for _n in range(256):
    _c = _n
    for _ in range(8):
        _c = (0xEDB88320 ^ (_c >> 1)) if _c & 1 else _c >> 1
    _CRC_TABLE.append(_c)


def _crc32(data: bytes) -> int:
    c = 0xFFFFFFFF
    for b in data:
        c = _CRC_TABLE[(c ^ b) & 0xFF] ^ (c >> 8)
    return c ^ 0xFFFFFFFF


def _png_rgba(n: int, rgba: bytes) -> bytes:
    """An ``n x n`` RGBA PNG: filter 0 rows in stored (uncompressed) DEFLATE blocks, so both languages emit the same bytes."""
    raw = bytearray()
    for j in range(n):
        raw.append(0)
        raw += rgba[4 * n * j:4 * n * (j + 1)]
    z = bytearray(b"\x78\x01")
    for off in range(0, len(raw), 65535):
        block = raw[off:off + 65535]
        z.append(1 if off + 65535 >= len(raw) else 0)
        z += struct.pack("<HH", len(block), len(block) ^ 0xFFFF)
        z += block
    a, b = 1, 0
    for byte in raw:
        a = (a + byte) % 65521
        b = (b + a) % 65521
    z += struct.pack(">I", (b << 16) | a)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", _crc32(kind + body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0)) + chunk(b"IDAT", bytes(z))
            + chunk(b"IEND", b""))


def _disc_raster(g: Mapping[str, Any], n: int, scale: float, screen: bool) -> bytes:
    """Per-pixel frozen material() at ``n x n`` (pixel centres, nearest of 4096 rays), optionally lit by the round-screen lit()."""
    pupil = _core_rgb(g)
    well = [_byte(c) / 255 for c in pupil]
    lines: dict[int, dict[str, float]] = {}
    edges: dict[int, float] = {}
    out = bytearray(4 * n * n)
    for j in range(n):
        y = (2 * j + 1) / n - 1
        for i in range(n):
            x = (2 * i + 1) / n - 1
            r = math.sqrt(x * x + y * y)
            if r >= 1 + 1 / n:
                continue
            a = _angle(x, y)
            idx = math.floor(a * 4096 / TAU + 0.5) & 4095
            line = lines.get(idx)
            if line is None:
                line = lines[idx] = _line_at(g, idx)
            big_r = line["edge"] * scale
            u = _unit((r - big_r) * n * 0.46 + 0.5)
            mix = u * u * (3 - 2 * u)
            ink = [_byte(c) for c in _ink(g, line, _unit((r - big_r) / (1 - big_r)))] if mix > 0 else [0, 0, 0]
            px = [_byte(ink[k] * mix + pupil[k] * (1 - mix)) for k in range(3)]
            alpha = _byte(255 * _unit((1 - r) * n / 2 + 0.5))
            if screen and alpha:
                e2 = math.floor(a * 2048 / TAU + 0.5) & 2047
                edge = edges.get(e2)
                if edge is None:
                    edge = edges[e2] = scale * _radius(g, e2 * TAU / 2048)
                px = [_byte(c) for c in _screen_lit(g, px, well, x, y, r, edge)]
            k0 = 4 * (j * n + i)
            out[k0:k0 + 4] = bytes((px[0], px[1], px[2], alpha))
    return bytes(out)


# ── atlas spec, public samplers, slice A's genome ───────────────────────────────

ATLAS_SPEC = {
    "atlas_id": ATLAS_ID,
    "exp": "range-reduced-taylor-13",
    "fades_e3": [[180, 135], [400, 140], [626, 115], [750, 40], [810, 55], [887, 59], [950, 21], [0, 21], [1000, 21]],
    "frozen": {"atlas.mjs": "77faef313b07", "field.mjs": "b44baed90909", "paint.mjs": "3235f96c28b0", "portrait.mjs": "afd8419dbea4"},
    "normal_quantiles_e3": {"components": [[1000, 0, 1000]], "range": [-2380, 2380], "size": 2048},
    "rare": [list(c) for c in _RARE],
    "river": [list(c) for c in _RIVER],
    "trig_lut_sha256": TRIG_LUT_SHA256,
    "warm_quantiles_e3": {"components": [[500, 57000, 15000], [300, 111000, 21000]], "range": [24000, 163000], "size": 2048},
    "waves": [9, 7, 9, 37, 112],
}
ATLAS_SPEC_SHA256 = hashlib.sha256(canonical_json(ATLAS_SPEC).encode("utf-8")).hexdigest()


def atlas_spec_sha256() -> str:
    return hashlib.sha256(canonical_json(ATLAS_SPEC).encode("utf-8")).hexdigest()


def _num_in(v: Any, where: str, lo: float, hi: float) -> float:
    if not _is_number(v) or not math.isfinite(float(v)) or not lo <= float(v) <= hi:
        raise ValueError(f"{where}: expected a finite number in [{lo}, {hi}]")
    return float(v)


def sample_natural_atlas_rgb(u: float, v: float) -> list[int]:
    """``atlas-natural-v7`` pigment at toroidal coordinates ``(u, v)`` as integer RGB ``[0..255]``."""
    return [_byte(c) for c in _pigment(_num_in(u, "u", -1e6, 1e6), _num_in(v, "v", -1e6, 1e6))]


_GENOME_RANGES = {"core": (0.05, 1.0), "aspect": (0.2, 5.0), "neck": (0.0, 100.0), "lip": (0.0, 100.0), "foot": (0.0, 100.0),
                  "edge": (0.0, 10.0), "span": (0.0, 1.0), "s": (0.0, 1.0), "drift": (0.0, 1.0), "m": (0.0, 1.0)}
_UNIT_KEYS = ("longitude", "v", "u", "haze", "grain", "cut", "mist", "mineral", "growth", "stain", "bloom")


def _genome(raw: Any, where: str = "iris_genome") -> dict[str, Any]:
    """Slice A's ``iris-genome-v2`` (the frozen ``gene()`` keys) as floats, re-quantized to 1e-6.

    ``u`` / ``s`` default to ``longitude`` / ``span * (1 + 1.38 * drift)`` like the frozen ``withDrift``;
    keys this projector does not read are ignored after the safety scan.
    """
    raw = _as_mapping(raw)
    if not isinstance(raw, Mapping):
        raise ValueError(f"{where}: expected a mapping")
    _reject_forbidden_keys(raw, where)
    _sanitize(raw, where)
    if raw.get("schema", GENOME_SCHEMA) != GENOME_SCHEMA:
        raise ValueError(f"{where}.schema: expected {GENOME_SCHEMA!r}")
    if raw.get("atlas_id", ATLAS_ID) != ATLAS_ID:
        raise ValueError(f"{where}.atlas_id: expected {ATLAS_ID!r}")
    for key, pinned in (("trig_lut_sha256", TRIG_LUT_SHA256), ("atlas_spec_sha256", ATLAS_SPEC_SHA256)):
        if raw.get(key, pinned) != pinned:
            raise ValueError(f"{where}.{key}: does not match this projector")
    g: dict[str, Any] = {}
    for key in CONTOUR_KEYS + SAMPLE_KEYS:
        if key not in raw:
            raise ValueError(f"{where}.{key}: missing")
        lo, hi = _GENOME_RANGES.get(key, (0.0, 1.0) if key in _UNIT_KEYS else (-1000.0, 1000.0))
        g[key] = _q6(_num_in(raw[key], f"{where}.{key}", lo, hi)) / 1000000
    defaults = {"u": g["longitude"], "s": g["span"] * (1 + 1.38 * g["drift"]), "m": 0.0}
    for key, default in defaults.items():
        lo, hi = _GENOME_RANGES.get(key, (0.0, 1.0))
        g[key] = _q6(_num_in(raw[key], f"{where}.{key}", lo, hi)) / 1000000 if key in raw else _q6(default) / 1000000
    salt = raw.get("salt")
    if not _is_number(salt) or not math.isfinite(float(salt)) or not float(salt).is_integer() or not 0 <= salt <= 0xFFFFFFFF:
        raise ValueError(f"{where}.salt: expected an integer in [0, 2**32)")
    g["salt"] = int(salt)
    label = raw.get("label")
    g["label"] = _check_str(label, f"{where}.label", limit=32) if label is not None else None
    for flag in ("rare", "heart"):
        if flag in raw and not isinstance(raw[flag], bool):
            raise ValueError(f"{where}.{flag}: expected a boolean")
        g[flag] = bool(raw.get(flag, False))
    return g


def _genome_out(g: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {key: _q6(g[key]) for key in GENOME_KEYS}
    out.update({"heart": g["heart"], "label": g["label"], "rare": g["rare"], "salt": g["salt"]})
    return out


def eval_iris_sample(genome: Any, theta: float, f: float) -> dict[str, Any]:
    """Frozen ``ink()`` where the ray at ``theta`` sits a fraction ``f`` of the way from the pupil contour to the limb.

    Returns integer RGB, the atlas coordinates, the contour radius and the angle, in 1e-6 units.
    """
    g = _genome(genome)
    theta = _num_in(theta, "theta", -1000.0, 1000.0)
    f = _num_in(f, "f", 0.0, 1.0)
    line = _ray(g, theta)
    u, v = _uv(g, line, f)
    return {"edge": _q6(line["edge"]), "f": _q6(f), "rgb": [_byte(c) for c in _ink(g, line, f)], "theta": _q6(theta),
            "u": _q6(u - math.floor(u)), "v": _q6(v - math.floor(v))}


# ── the frozen portrait's flat two-tone bean eye (jewelPair) ─────────────────────


def _fsum_seq(values: Iterable[float]) -> float:
    """Left-to-right float sum like JS ``reduce`` (Python 3.12+ ``sum`` compensates and would differ)."""
    acc = 0.0
    for x in values:
        acc += x
    return acc


def _luma(c: list[float]) -> float:
    return 0.27 * c[0] + 0.60 * c[1] + 0.13 * c[2]


def _mix3(a: list[float], b: list[float], t: float) -> list[float]:
    return [a[k] + (b[k] - a[k]) * t for k in range(3)]


def _flat_tone(pig: list[float], light: float, limit: float) -> str:
    neutral = _luma(pig)
    d = [c - neutral for c in pig]
    span = max(d) - min(d)
    fit = limit / math.sqrt(77 * 77 + span * span)
    for c in d:
        if c > 0:
            fit = min(fit, (255 - light) / c)
        elif c < 0:
            fit = min(fit, -light / c)
    return _hex([light + c * fit for c in d])


def _swatch(g: Mapping[str, Any], pupil: list[float], scale: float) -> dict[str, Any]:
    """The frozen swatch(): 64 directions x radii .28/.38/.45 of the intrinsic disc, split along the strongest axis."""
    tones = []
    for i in range(64):
        t = TAU * i / 64
        x, y = lut_cos(t), lut_sin(t)
        c = [0.0, 0.0, 0.0]
        for rho in SWATCH_RADII:
            px = [_byte(v) for v in _material(g, pupil, 64 * i, rho, SWATCH_N, scale)]
            for k in range(3):
                c[k] += px[k]
        tones.append(([c[0] / 3, c[1] / 3, c[2] / 3], x, y))
    mean = [_fsum_seq(p[0][k] for p in tones) / 64 for k in range(3)]
    best = None
    for k in range(3):
        ch = (_fsum_seq((p[0][k] - mean[k]) * p[1] for p in tones), _fsum_seq((p[0][k] - mean[k]) * p[2] for p in tones))
        if best is None or not best[0] * best[0] + best[1] * best[1] > ch[0] * ch[0] + ch[1] * ch[1]:
            best = ch
    dx, dy = best
    norm = math.sqrt(dx * dx + dy * dy)
    if norm == 0:
        norm = 1.0
    dx, dy = dx / norm, dy / norm

    def side(sign: int) -> list[float]:
        wsum = 0.0
        acc = [0.0, 0.0, 0.0]
        for c, x, y in tones:
            w = max(0.0, sign * (dx * x + dy * y))
            w = w * w
            wsum += w
            for k in range(3):
                acc[k] += w * c[k]
        if wsum == 0:
            wsum = 1.0
        return [acc[k] / wsum for k in range(3)]

    lft, rgt = side(-1), side(1)
    dl = [lft[k] - rgt[k] for k in range(3)]
    contrast = _unit((math.sqrt(dl[0] * dl[0] + dl[1] * dl[1] + dl[2] * dl[2]) - 34) / 62)
    return {"contrast": contrast, "mean": mean, "sides": [_mix3(mean, lft, contrast), _mix3(mean, rgt, contrast)]}


def _bean_inks(g: Mapping[str, Any], pupil: list[float], scale: float, n: int) -> dict[str, Any]:
    sw = _swatch(g, pupil, scale)
    mean, sides = sw["mean"], sw["sides"]
    deep, pale = (sides[0], sides[1]) if _luma(sides[0]) < _luma(sides[1]) else (sides[1], sides[0])
    tone = _luma(mean) / 255
    tiny = _unit((64 - n) / 40)
    return {"contrast": _q4(sw["contrast"]), "inset": _q4(0.275 + 0.075 * tiny),
            "lower": _flat_tone(_mix3(mean, pale, 0.58), 68 + 177 * tone - 4 * tiny, 79), "mean": _hex(mean),
            "rim": _flat_tone(mean, 22 + 118 * tone - 10 * tiny, 108),
            "upper": _flat_tone(_mix3(mean, deep, 0.38), 31 + 199 * tone - 7 * tiny, 101)}


# ── validation helpers ──────────────────────────────────────────────────────────


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _ascii_lower(text: str) -> str:
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text)


def _check_str(value: Any, field: str, *, limit: int = _STR_LIMIT, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field}: expected a string")
    if len(value) > limit:
        raise ValueError(f"{field}: longer than {limit} chars")
    if not allow_empty and not value:
        raise ValueError(f"{field}: must not be empty")
    for ch in value:
        o = ord(ch)
        if o < 0x20 or o == 0x7F or 0xD800 <= o <= 0xDFFF:
            raise ValueError(f"{field}: control characters or lone surrogates are not allowed")
    if _INJECTION.search(value):
        raise ValueError(f"{field}: script, markup or event-handler content is not allowed")
    return value


def _reject_forbidden_keys(raw: Mapping[str, Any], where: str) -> None:
    for key in raw:
        if not isinstance(key, str):
            raise ValueError(f"{where}: non-string key")
        low = _ascii_lower(key)
        if low in FORBIDDEN_FIELDS:
            raise ValueError(f"{where}: forbidden field {key!r}")
        if low.startswith("on"):
            raise ValueError(f"{where}: event-handler style key {key!r} is not allowed")


def _reject_unknown(raw: Mapping[str, Any], allowed: Iterable[str], where: str) -> None:
    _reject_forbidden_keys(raw, where)
    allowed_set = set(allowed)
    for key in raw:
        if key not in allowed_set:
            raise ValueError(f"{where}: unknown field {key!r}")


def _fields(raw: Any, where: str, required: Iterable[str], optional: Iterable[str] = ()) -> dict[str, Any]:
    """Plain JSON object with exactly the allowed keys (mount-533 ``fields``)."""
    if not isinstance(raw, Mapping):
        raise ValueError(f"{where}: expected an object")
    req = tuple(required)
    _reject_unknown(raw, (*req, *optional), where)
    for key in req:
        if key not in raw:
            raise ValueError(f"{where}: missing {key}")
    return dict(raw)


def _list(raw: Any, where: str, hi: int, lo: int = 1) -> list[Any]:
    if not isinstance(raw, (list, tuple)) or not lo <= len(raw) <= hi:
        raise ValueError(f"{where}: expected an array of length {lo}..{hi}")
    return list(raw)


def _num(raw: Mapping[str, Any], key: str, default: float, lo: float, hi: float, where: str) -> float:
    return _num_in(raw.get(key, default), f"{where}.{key}", lo, hi)


def _as_int(value: Any) -> Any:
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return value


def _sanitize(value: Any, where: str, depth: int = 0) -> None:
    """Open JSON subtree check: types, forbidden keys, markup and size."""
    if depth > 12:
        raise ValueError(f"{where}: nesting too deep")
    if value is None or isinstance(value, bool):
        return
    if _is_number(value):
        if not math.isfinite(float(value)) or abs(float(value)) > 1e11:
            raise ValueError(f"{where}: number must be finite and within +/-1e11")
        return
    if isinstance(value, str):
        _check_str(value, where)
        return
    if isinstance(value, Mapping):
        _reject_forbidden_keys(value, where)
        for k, v in value.items():
            _check_str(k, f"{where} key", limit=_ID_LIMIT, allow_empty=False)
            if k in RESERVED_IDS:
                raise ValueError(f"{where}: reserved key {k!r}")
            _sanitize(v, f"{where}.{k}", depth + 1)
        return
    if isinstance(value, (list, tuple)):
        if len(value) > 256:
            raise ValueError(f"{where}: too many items")
        for v in value:
            _sanitize(v, f"{where}[]", depth + 1)
        return
    raise ValueError(f"{where}: unsupported value type {type(value).__name__}")


def _as_mapping(obj: Any) -> Any:
    if obj is None or isinstance(obj, (Mapping, list, tuple, str, int, float)):
        return obj
    to_dict = getattr(obj, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    raise ValueError("expected a mapping or an object with to_dict()")


def _hex64(v: Any) -> str | None:
    return v if isinstance(v, str) and _HEX64.fullmatch(v) else None


# ── optical physical state ──────────────────────────────────────────────────────


def validate_optical_state(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Fail-closed ``OpticalPhysicalState``; returns the quantized canonical form."""
    raw = {} if raw is None else raw
    if not isinstance(raw, Mapping):
        raise ValueError("physical_state: expected a mapping")
    where = "physical_state"
    _reject_unknown(raw, OPTICAL_STATE_KEYS, where)
    target = raw.get("target", "iris_disc")
    if not isinstance(target, str) or target not in IRIS_TARGETS:
        raise ValueError(f"{where}.target: must be one of {IRIS_TARGETS}")
    theme = raw.get("theme", "light")
    if not isinstance(theme, str) or theme not in THEME_BG:
        raise ValueError(f"{where}.theme: must be 'light' or 'dark'")
    viewport = _as_int(raw.get("viewport_px", 128))
    if not isinstance(viewport, int) or isinstance(viewport, bool) or not 16 <= viewport <= 2048:
        raise ValueError(f"{where}.viewport_px: expected an int in [16, 2048]")
    eye = _as_int(raw.get("eye_index", 0))
    if eye not in (0, 1) or isinstance(eye, bool):
        raise ValueError(f"{where}.eye_index: must be 0 or 1")
    return {
        "activity_pulse": _q4(_num(raw, "activity_pulse", 0.0, 0.0, 1.0, where)),
        "ambient_lux": _q4(_num(raw, "ambient_lux", 0.5, 0.0, 1.0, where)),
        "eye_index": eye,
        "gaze_dx": _q4(_num(raw, "gaze_dx", 0.0, -1.0, 1.0, where)),
        "gaze_dy": _q4(_num(raw, "gaze_dy", 0.0, -1.0, 1.0, where)),
        "target": target,
        "theme": theme,
        "viewport_px": viewport,
    }


# ── reference frames: Sim(3) (floats from 1e-4 inputs; outputs quantized) ──────


def _sim3(raw: Any, where: str, *, xyz: float) -> dict[str, float]:
    raw = _as_mapping(raw)
    raw = {} if raw is None else raw
    if not isinstance(raw, Mapping):
        raise ValueError(f"{where}: expected a mapping")
    return {
        "rx": _q4(_num(raw, "rx_deg", 0.0, -36000.0, 36000.0, where)) / 10000,
        "ry": _q4(_num(raw, "ry_deg", 0.0, -36000.0, 36000.0, where)) / 10000,
        "rz": _q4(_num(raw, "rz_deg", 0.0, -36000.0, 36000.0, where)) / 10000,
        "s": _scale(raw.get("scale", 1.0), f"{where}.scale"),
        "x": _q4(_num(raw, "x", 0.0, -xyz, xyz, where)) / 10000,
        "y": _q4(_num(raw, "y", 0.0, -xyz, xyz, where)) / 10000,
        "z": _q4(_num(raw, "z", 0.0, -xyz, xyz, where)) / 10000,
    }


def _scale(v: Any, where: str) -> float:
    s = _q4(_num_in(v, where, 0.0, 4.0)) / 10000
    if s <= 0:
        raise ValueError(f"{where}: must be positive (1e-4 resolution)")
    return s


def _deg(d: float) -> float:
    return d * math.pi / 180


def _mat_mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j] for j in range(3)] for i in range(3)]


def _sim3_matrix(t: Mapping[str, float]) -> dict[str, Any]:
    ax, ay, az = _deg(t["rx"]), _deg(t["ry"]), _deg(t["rz"])
    cx, sx = lut_cos(ax), lut_sin(ax)
    cy, sy = lut_cos(ay), lut_sin(ay)
    cz, sz = lut_cos(az), lut_sin(az)
    rx = [[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]]
    ry = [[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]]
    rz = [[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]]
    return {"r": _mat_mul(_mat_mul(rz, ry), rx), "s": t["s"], "t": [t["x"], t["y"], t["z"]]}


def _apply(m: Mapping[str, Any], p: list[float]) -> list[float]:
    r, s, t = m["r"], m["s"], m["t"]
    return [(r[i][0] * p[0] + r[i][1] * p[1] + r[i][2] * p[2]) * s + t[i] for i in range(3)]


def _compose(parent: Mapping[str, Any], child: Mapping[str, Any]) -> dict[str, Any]:
    out = {"r": _mat_mul(parent["r"], child["r"]), "s": parent["s"] * child["s"], "t": _apply(parent, child["t"])}
    if out["s"] > 64 or any(abs(v) > 100 for v in out["t"]):
        raise ValueError("reference frame chain: composed transform out of range")
    return out


_IDENTITY = {"r": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], "s": 1.0, "t": [0.0, 0.0, 0.0]}


def _world_out(w: Mapping[str, Any]) -> dict[str, Any]:
    return {"rotation": [[_q4(v) for v in row] for row in w["r"]], "scale": _q4(w["s"]), "translation": [_q4(v) for v in w["t"]]}


def _skeleton(raw: Any) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Frames by name with world transforms, plus the declared optical frames (eye 0, eye 1)."""
    raw = _as_mapping(raw)
    if raw is None:
        return {}, []
    optical: list[str] = []
    if isinstance(raw, Mapping):
        _reject_unknown(raw, ("frames", "optical_frames"), "skeleton_3d")
        decl = raw.get("optical_frames")
        if decl is not None:
            decl = _list(decl, "skeleton_3d.optical_frames", 2, 0)
            optical = [_check_str(n, "skeleton_3d.optical_frames[]", limit=_ID_LIMIT, allow_empty=False) for n in decl]
            if len(set(optical)) != len(optical):
                raise ValueError("skeleton_3d.optical_frames: duplicate frame")
        raw = raw.get("frames")
        raw = [] if raw is None else raw
    if not isinstance(raw, (list, tuple)) or len(raw) > 128:
        raise ValueError("skeleton_3d: expected a list of at most 128 frames")
    local: dict[str, dict[str, Any]] = {}
    for i, f in enumerate(raw):
        where = f"skeleton_3d[{i}]"
        f = _as_mapping(f)
        if not isinstance(f, Mapping):
            raise ValueError(f"{where}: expected a mapping")
        _reject_unknown(f, ("name", "parent", *SIM3_KEYS), where)
        name = _check_str(f.get("name"), f"{where}.name", limit=_ID_LIMIT, allow_empty=False)
        parent = f.get("parent")
        if parent is not None:
            _check_str(parent, f"{where}.parent", limit=_ID_LIMIT)
        if name in local:
            raise ValueError(f"{where}: duplicate frame {name!r}")
        local[name] = {"parent": parent or None, **_sim3(f, where, xyz=1.0)}
    resolved: dict[str, dict[str, Any]] = {}

    def resolve(name: str, chain: tuple[str, ...]) -> dict[str, Any]:
        if name in resolved:
            return resolved[name]
        if name in chain:
            raise ValueError(f"skeleton_3d: parent cycle at {name!r}")
        node = local[name]
        own = _sim3_matrix(node)
        parent = node["parent"]
        world = _compose(resolve(parent, chain + (name,)), own) if parent in local else own
        resolved[name] = world
        return world

    for name in local:
        resolve(name, ())
    for name in optical:
        if name not in resolved:
            raise ValueError(f"skeleton_3d.optical_frames: unknown frame {name!r}")
    return resolved, optical


def compose_frame_transforms(skeleton_3d: Any, frame_name: str, local_transform: Any = None) -> dict[str, Any]:
    """World ``Sim(3)`` of ``local_transform`` placed in ``frame_name`` (rotation, scale, translation x1e4).

    Unknown frames resolve to the root (``frame_found`` is False). ``units_per_frame_unit`` maps the
    normalized frame space onto the 2D character canvas.
    """
    frames, _ = _skeleton(skeleton_3d)
    _check_str(frame_name, "frame_name", limit=_ID_LIMIT, allow_empty=False)
    lt = _as_mapping(local_transform)
    lt = {} if lt is None else lt
    if not isinstance(lt, Mapping):
        raise ValueError("local_transform: expected a mapping")
    _reject_unknown(lt, SIM3_KEYS, "local_transform")
    local = _sim3_matrix(_sim3(lt, "local_transform", xyz=2.0))
    parent = frames.get(frame_name)
    world = _compose(parent, local) if parent is not None else local
    return {"convention": dict(CONVENTION), "frame_found": parent is not None, "frame_name": frame_name, **_world_out(world)}


def _matrix2d(w: Mapping[str, Any]) -> list[float]:
    """Orthographic projection of a world Sim(3) onto the y-down 2D canvas: SVG ``matrix(a b c d e f)``."""
    r, s, t = w["r"], w["s"], w["t"]
    return [s * r[0][0], -s * r[1][0], -s * r[0][1], s * r[1][1], UNITS * t[0], -UNITS * t[1]]


def _mul2d(m: list[float], n: list[float]) -> list[float]:
    return [m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1], m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
            m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5]]


def _pose2d(x: float, y: float, turn: float, scale: float) -> list[float]:
    """SVG ``translate(x y) rotate(turn) scale(scale)``."""
    a = _deg(turn)
    c, s = lut_cos(a), lut_sin(a)
    return [c * scale, s * scale, -s * scale, c * scale, x, y]


# ── digital-asset-v1 open structured geometry (mount-533) ──────────────────────


def _offset(words: list[int], channel: int) -> float:
    t = ((channel + 1) * 0x9E3779B1) & 0xFFFFFFFF
    for word in words:
        t = ((t ^ word) * 0x85EBCA6B) & 0xFFFFFFFF
        t ^= t >> 13
    t = (t * 0xC2B2AE35) & 0xFFFFFFFF
    return (t ^ (t >> 16)) / 2147483648 - 1


def _point(raw: Any, where: str) -> list[int]:
    xy = _list(raw, where, 2, 2)
    return [_q4(_num_in(xy[0], where, -600.0, 600.0)), _q4(_num_in(xy[1], where, -600.0, 600.0))]


def _segment(raw: Any, where: str) -> list[Any]:
    s = _fields(raw, where, ("op", "to"), ("c1", "c2"))
    has1, has2 = "c1" in s, "c2" in s
    end = _point(s["to"], f"{where}.to")
    if s["op"] == "line" and not has1 and not has2:
        return ["L", *end]
    if s["op"] == "quad" and has1 and not has2:
        return ["Q", *_point(s["c1"], f"{where}.c1"), *end]
    if s["op"] == "cubic" and has1 and has2:
        return ["C", *_point(s["c1"], f"{where}.c1"), *_point(s["c2"], f"{where}.c2"), *end]
    raise ValueError(f"{where}: op and control points do not match (line | quad + c1 | cubic + c1 + c2)")


def _shape(raw: Any, where: str) -> dict[str, Any]:
    item = _fields(raw, where, ("kind", "fill"), ("cx", "cy", "rx", "ry", "start", "segments"))
    fill = item["fill"]
    if not isinstance(fill, str) or len(fill) != 7 or not _FILL.fullmatch(fill):
        raise ValueError(f"{where}.fill: expected #RRGGBB")
    fill = _ascii_lower(fill)
    if item["kind"] == "ellipse":
        s = _fields(item, where, ("kind", "fill", "cx", "cy", "rx", "ry"))
        rx, ry = _num_in(s["rx"], f"{where}.rx", 0.0, 600.0), _num_in(s["ry"], f"{where}.ry", 0.0, 600.0)
        if rx == 0 or ry == 0:
            raise ValueError(f"{where}: ellipse radii must be positive")
        return {"cx": _q4(_num_in(s["cx"], f"{where}.cx", -600.0, 600.0)), "cy": _q4(_num_in(s["cy"], f"{where}.cy", -600.0, 600.0)),
                "fill": fill, "kind": "ellipse", "rx": _q4(rx), "ry": _q4(ry)}
    if item["kind"] == "bezier":
        s = _fields(item, where, ("kind", "fill", "start", "segments"))
        segs = _list(s["segments"], f"{where}.segments", 128)
        return {"fill": fill, "kind": "bezier", "path": [["M", *_point(s["start"], f"{where}.start")]]
                + [_segment(v, f"{where}.segments[{j}]") for j, v in enumerate(segs)]}
    raise ValueError(f"{where}.kind: only ellipse and bezier are supported")


def _layers(raw: Any, seed: str | None, where: str) -> list[dict[str, Any]]:
    layers = _list(raw, where, 32)
    words = [int(seed[i:i + 8], 16) for i in range(0, 64, 8)] if seed else None
    total = 0
    out = []
    for i, entry in enumerate(layers):
        at = f"{where}[{i}]"
        layer = _fields(entry, at, ("z", "shapes"), ("transform", "jitter", "frame_name", "opacity", "eye_targets"))
        z = _num_in(layer["z"], f"{at}.z", -100.0, 200.0)
        shapes = _list(layer["shapes"], f"{at}.shapes", 256)
        total += len(shapes)
        if total > 256:
            raise ValueError(f"{where}: at most 256 shapes per asset")
        pose = _fields(layer["transform"], f"{at}.transform", (), LAYER_AXES) if "transform" in layer else {}
        jitter = _fields(layer["jitter"], f"{at}.jitter", (), LAYER_AXES) if "jitter" in layer else {}
        if jitter and words is None:
            raise ValueError(f"{at}.jitter: needs the asset's instance_seed")
        frame = None
        if "frame_name" in layer:
            frame = _check_str(layer["frame_name"], f"{at}.frame_name", limit=_ID_LIMIT, allow_empty=False)
        vals = []
        for k, (lo, hi, amp) in enumerate(((-600.0, 600.0, 60.0), (-600.0, 600.0, 60.0), (0.01, 8.0, 0.5), (-360.0, 360.0, 45.0))):
            name = LAYER_AXES[k]
            base = _num_in(pose[name], f"{at}.transform.{name}", lo, hi) if name in pose else (1.0 if k == 2 else 0.0)
            rng = _num_in(jitter[name], f"{at}.jitter.{name}", 0.0, amp) if name in jitter else 0.0
            variation = rng * _offset(words, 4 * i + k) if rng else 0.0
            v = base * (1 + variation) if k == 2 else base + variation
            vals.append(max(lo, min(hi, v)))
        opacity = _num_in(layer["opacity"], f"{at}.opacity", 0.0, 1.0) if "opacity" in layer else 1.0
        out.append({"eye_targets": _eye_targets(layer.get("eye_targets"), f"{at}.eye_targets"), "frame_name": frame, "opacity": _q4(opacity),
                    "pose": [_q4(v) for v in vals], "shapes": [_shape(s, f"{at}.shapes[{j}]") for j, s in enumerate(shapes)], "z": _q4(z)})
    return out


def _recipe(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    df = raw.get("derived_from")
    rid = raw.get("recipe_id")
    ver = _as_int(raw.get("recipe_version"))
    return {
        "derived_from": {"asset_id": df.get("asset_id") if isinstance(df.get("asset_id"), str) else None,
                         "content_hash": _hex64(df.get("content_hash"))} if isinstance(df, Mapping) else None,
        "recipe_id": rid if isinstance(rid, str) else None,
        "recipe_version": ver if isinstance(ver, str) or (isinstance(ver, int) and not isinstance(ver, bool) and abs(ver) < 2**31) else None,
        "spec_hash": _hex64(raw.get("spec_hash")),
    }


def _eye_targets(raw: Any, where: str) -> list[int] | None:
    if raw is None:
        return None
    vals = [_as_int(e) for e in _list(raw, where, 2)]
    if any(isinstance(e, bool) or e not in (0, 1) for e in vals) or len(set(vals)) != len(vals):
        raise ValueError(f"{where}: expected [0], [1] or [0, 1]")
    return sorted(vals)


ASSET_KEYS = ("schema", "asset_id", "creator_pubkey", "owner_pubkey", "instance_seed", "content_hash", "descriptor", "payloads",
              "mint_sig", "transfer_chain")
MOUNT_KEYS = ("asset_id", "frame_name", "transform", "blend_mode", "opacity")


def _mount(raw: Any, index: int, optical_names: tuple[str, ...]) -> dict[str, Any]:
    where = f"mounts[{index}]"
    entry = _fields(_as_mapping(raw), where, ("asset", "mount"))
    asset = _fields(_as_mapping(entry["asset"]), f"{where}.asset", ("asset_id",), ASSET_KEYS)
    mount = _fields(_as_mapping(entry["mount"]), f"{where}.mount", (), MOUNT_KEYS)
    asset_id = asset["asset_id"]
    if not isinstance(asset_id, str) or not _ASSET_ID.fullmatch(asset_id) or asset_id in RESERVED_IDS:
        raise ValueError(f"{where}.asset.asset_id: a short name starting with a letter ([A-Za-z][A-Za-z0-9_-], <= 48)")
    if asset.get("schema", "digital-asset-v1") != "digital-asset-v1":
        raise ValueError(f"{where}.asset.schema: expected 'digital-asset-v1'")
    if mount.get("asset_id", asset_id) != asset_id:
        raise ValueError(f"{where}: mount.asset_id does not match asset.asset_id")
    seed = asset.get("instance_seed")
    if seed is not None and _hex64(seed) is None:
        raise ValueError(f"{where}.asset.instance_seed: 64 lowercase hex digits")
    for key in ("creator_pubkey", "owner_pubkey", "content_hash"):
        if asset.get(key) is not None and _hex64(asset[key]) is None:
            raise ValueError(f"{where}.asset.{key}: 64 lowercase hex digits")
    for key in ("payloads", "transfer_chain", "mint_sig"):
        if key in asset:
            _sanitize(asset[key], f"{where}.asset.{key}")
    desc = _fields(_as_mapping(asset.get("descriptor", {})), f"{where}.asset.descriptor", (), ("layers", "recipe", "eye_targets"))
    if "recipe" in desc:
        _sanitize(desc["recipe"], f"{where}.asset.descriptor.recipe")
    frame = _check_str(mount.get("frame_name", "root"), f"{where}.mount.frame_name", limit=_ID_LIMIT, allow_empty=False)
    blend = mount.get("blend_mode", "normal")
    if not isinstance(blend, str) or blend not in BLEND_MODES:
        raise ValueError(f"{where}.mount.blend_mode: must be one of {BLEND_MODES}")
    transform = _as_mapping(mount.get("transform", {}))
    if not isinstance(transform, Mapping):
        raise ValueError(f"{where}.mount.transform: expected a mapping")
    _reject_unknown(transform, SIM3_KEYS, f"{where}.mount.transform")
    eyes = _eye_targets(desc.get("eye_targets"), f"{where}.asset.descriptor.eye_targets")
    frame_eyes = ([0, 1] if frame == "iris" else [int(frame[-1])] if frame in ("iris.0", "iris.1")
                  else [optical_names.index(frame)] if frame in optical_names else None)
    if eyes is None:
        eyes = frame_eyes
    elif frame_eyes is not None and not set(eyes) <= set(frame_eyes):
        raise ValueError(f"{where}: eye_targets {eyes} do not fit frame {frame!r}")
    layers = _layers(desc["layers"], seed, f"{where}.asset.descriptor.layers") if "layers" in desc else []
    return {
        "asset_id": asset_id,
        "blend_mode": blend,
        "content_hash": _hex64(asset.get("content_hash")),
        "eye_targets": eyes,
        "frame_name": frame,
        "layers": layers,
        "opacity": _q4(_num(mount, "opacity", 1.0, 0.0, 1.0, f"{where}.mount")),
        "optical": eyes is not None,
        "owner_pubkey": _hex64(asset.get("owner_pubkey")),
        "recipe": _recipe(desc.get("recipe")),
        "transform": _sim3(transform, f"{where}.mount.transform", xyz=2.0),
    }


def _normalize(state: Any) -> dict[str, Any]:
    raw = _as_mapping(state)
    norm: dict[str, Any] = {"tier": "neutral_shell", "fallback_reason": None, "skin_hash": None, "seed_hex": None, "pubkey_hex": None,
                            "genome": None, "asset": None, "frames": {}, "optical_frames": [], "mounts": [], "label": None}
    if raw is None:
        norm["fallback_reason"] = "no_state"
        return norm
    if not isinstance(raw, Mapping):
        raise ValueError("state: expected a mapping")
    if "skin" not in raw:
        _reject_unknown(raw, ("fallback_tier", "label", "seed_hex"), "state")
        tier = raw.get("fallback_tier", "neutral_shell")
        if tier not in ("monogram", "neutral_shell"):
            raise ValueError("state.fallback_tier: must be 'monogram' or 'neutral_shell'")
        label = raw.get("label")
        if label is not None:
            _check_str(label, "state.label", limit=64)
        norm["seed_hex"] = _hex64(raw.get("seed_hex"))
        if tier == "monogram" and (label or norm["seed_hex"]):
            norm["tier"], norm["label"] = "monogram", label
        else:
            norm["fallback_reason"] = "explicit_neutral_shell" if tier == "neutral_shell" else "monogram_without_label"
        return norm
    _reject_unknown(raw, ("schema", "skin", "mounts"), "state")
    if raw.get("schema", SKIN_MOUNT_SCHEMA) != SKIN_MOUNT_SCHEMA:
        raise ValueError(f"state.schema: expected {SKIN_MOUNT_SCHEMA!r}")
    skin = _as_mapping(raw["skin"])
    if not isinstance(skin, Mapping):
        raise ValueError("state.skin: expected a mapping")
    _reject_unknown(skin, ("schema", "pubkey_hex", "seed_hex", "iris_genome", "skeleton_3d", "bound_asset_opt", "witness_ext",
                           "skin_hash", "signature_hex"), "state.skin")
    witness = skin.get("witness_ext")
    if witness is not None and not (isinstance(witness, Mapping) and all(isinstance(k, str) for k in witness)):
        raise ValueError("state.skin.witness_ext: expected an object or null")  # slice A's opaque, signed slot; never projected
    norm["skin_hash"] = _hex64(skin.get("skin_hash"))
    norm["seed_hex"] = _hex64(skin.get("seed_hex"))
    norm["pubkey_hex"] = _hex64(skin.get("pubkey_hex"))
    norm["frames"], norm["optical_frames"] = _skeleton(skin.get("skeleton_3d"))
    mounts_raw = raw.get("mounts")
    mounts_raw = [] if mounts_raw is None else _list(mounts_raw, "state.mounts", 64, 0)
    mounts = [_mount(m, i, tuple(norm["optical_frames"])) for i, m in enumerate(mounts_raw)]
    if len({m["asset_id"] for m in mounts}) != len(mounts):
        raise ValueError("state.mounts: an asset may be mounted only once")
    norm["mounts"] = mounts
    reasons = []
    if skin.get("iris_genome") is not None:
        norm["genome"] = _genome(skin["iris_genome"], "state.skin.iris_genome")
    bound = skin.get("bound_asset_opt")
    if bound is not None:
        medium = _bound_medium(bound)
        if medium:
            norm["tier"], norm["asset"] = "bound_asset", medium
            return norm
        reasons.append("bound_asset_unusable")
    if norm["genome"] is not None:
        norm["tier"] = "procedural_iris"
    elif norm["seed_hex"]:
        norm["tier"] = "monogram"
        reasons.append("no_iris_genome")
    else:
        reasons.append("no_iris_genome_or_seed")
    norm["fallback_reason"] = ",".join(reasons) or None
    return norm


def _bound_medium(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, Mapping):
        raise ValueError("skin.bound_asset_opt: expected a mapping")
    _reject_forbidden_keys(raw, "skin.bound_asset_opt")
    for name in sorted(raw, key=lambda n: str(n).encode("utf-8")):
        medium = raw[name]
        if not isinstance(medium, Mapping):
            raise ValueError(f"skin.bound_asset_opt.{name}: expected a mapping")
        _reject_unknown(medium, ("mime", "sha256", "uri"), f"skin.bound_asset_opt.{name}")
        mime, sha, uri = medium.get("mime"), _hex64(medium.get("sha256")), medium.get("uri")
        # Missing or null means no uri; anything else must be a string (no truthiness folding: [] and {} differ in JS).
        uri = "" if uri is None else _check_str(uri, f"skin.bound_asset_opt.{name}.uri")
        if isinstance(mime, str) and mime in SAFE_ASSET_MIMES and sha:
            return {"medium": _check_str(name, "skin.bound_asset_opt key", limit=_ID_LIMIT), "mime": mime, "sha256": sha,
                    "uri": uri if uri and _SAFE_URI.fullmatch(uri) else ""}
    return None


# ── projection ──────────────────────────────────────────────────────────────────


def _layer_matrix(norm: Mapping[str, Any], m: Mapping[str, Any], layer: Mapping[str, Any]) -> tuple[list[float], float, bool]:
    name = layer["frame_name"] or m["frame_name"]
    frame = norm["frames"].get(name)
    world = _compose(frame, _sim3_matrix(m["transform"])) if frame is not None else _sim3_matrix(m["transform"])
    x, y, scale, turn = (v / 10000 for v in layer["pose"])
    return _mul2d(_matrix2d(world), _pose2d(x, y, turn, scale)), world["t"][2], frame is None


def _opacity(m: Mapping[str, Any], layer: Mapping[str, Any]) -> int:
    return _q4((m["opacity"] / 10000) * (layer["opacity"] / 10000))


def _structural_layers(norm: Mapping[str, Any]) -> list[dict[str, Any]]:
    out = []
    for m in norm["mounts"]:
        if m["optical"]:
            continue
        for i, layer in enumerate(m["layers"]):
            if layer["eye_targets"] is not None:
                continue
            mat, wz, missing = _layer_matrix(norm, m, layer)
            out.append({"asset_id": m["asset_id"], "blend_mode": m["blend_mode"], "frame_missing": missing, "kind": "asset",
                        "layer_index": i, "matrix": [_q4(v) for v in mat], "opacity": _opacity(m, layer), "shapes": layer["shapes"],
                        "z": _q4(layer["z"] / 10000 + UNITS * wz)})
    return out


def _optical_layers(norm: Mapping[str, Any], eye: int) -> list[dict[str, Any]]:
    """Lens layers in eye units (x: 100 = eye half-width or iris radius; y: 100 = eye half-height or iris radius), y down.

    A layer is optical when its asset targets eyes (descriptor ``eye_targets`` or an optical frame) or when the layer
    itself carries ``eye_targets`` (the frozen ``mountSvg`` contact lens).
    """
    out = []
    for m in norm["mounts"]:
        w = _sim3_matrix(m["transform"])
        r, s, t = w["r"], w["s"], w["t"]
        base = [s * r[0][0], -s * r[1][0], -s * r[0][1], s * r[1][1], 100 * t[0], -100 * t[1]]
        for i, layer in enumerate(m["layers"]):
            targets = layer["eye_targets"] if layer["eye_targets"] is not None else (m["eye_targets"] if m["optical"] else None)
            if targets is None or eye not in targets:
                continue
            x, y, scale, turn = (v / 10000 for v in layer["pose"])
            mat = _mul2d(base, _pose2d(x, y, turn, scale))
            out.append({"asset_id": m["asset_id"], "blend_mode": m["blend_mode"], "layer_index": i, "matrix": [_q4(v) for v in mat],
                        "opacity": _opacity(m, layer), "shapes": layer["shapes"], "z": _q4(layer["z"] / 10000 + 100 * t[2])})
    out.sort(key=lambda x: (x["z"], x["asset_id"], x["layer_index"]))
    return out


def _pupil_scale(phys: Mapping[str, Any]) -> float:
    """Light adaptation of the frozen material(scale): brighter surroundings contract the pupil."""
    return 1.12 - 0.24 * (phys["ambient_lux"] / 10000)


def _disc_eye(norm: Mapping[str, Any], phys: Mapping[str, Any], eye: int, screen: bool) -> dict[str, Any]:
    """Per-pixel frozen material() (lit by the frozen round-screen lit() on the OLED) plus the vector pupil contour."""
    v = phys["viewport_px"]
    out: dict[str, Any] = {"aperture_px": _q4(0.92 * v), "eye_index": eye, "lod": "compact" if v < SMALL_BELOW_PX else "full",
                           "optical_layers": _optical_layers(norm, eye)}
    g = norm["genome"]
    if g is None:
        out["gem"] = None
        return out
    n = min(v, RASTER_MAX_PX)
    contour = CONTOUR_POINTS[0] if v < SMALL_BELOW_PX else CONTOUR_POINTS[1]
    scale = _pupil_scale(phys)
    pupil_b = [_byte(c) for c in _core_rgb(g)]
    well = [c / 255 for c in pupil_b]
    png = _png_rgba(n, _disc_raster(g, n, scale, screen))
    out["gem"] = {
        "contour": [_q4(min(0.95, _radius(g, TAU * k / contour) * scale)) for k in range(contour)],
        "lit": "round_screen" if screen else "none",
        "png_base64": base64.b64encode(png).decode("ascii"),
        "png_sha256": hashlib.sha256(png).hexdigest(),
        "pupil": _hex(_screen_lit(g, pupil_b, well, 0.0, 0.0, 0.0, 1.0)) if screen else _hex(pupil_b),
        "raster_px": n,
    }
    return out


def _bean_eye(norm: Mapping[str, Any], phys: Mapping[str, Any], eye: int, half_w: float) -> dict[str, Any]:
    """The frozen portrait's flat bean eye: rim, inset capsule, upper and lower ink. No highlight, no pupil shape."""
    v = phys["viewport_px"]
    small = v < SMALL_BELOW_PX
    out: dict[str, Any] = {"aperture_px": _q4(2 * half_w * v / (2 * UNITS)), "eye_index": eye, "lod": "compact" if small else "full",
                           "optical_layers": _optical_layers(norm, eye)}
    g = norm["genome"]
    if g is None:
        out["bean"] = None
        return out
    inks = _bean_inks(g, _core_rgb(g), _pupil_scale(phys), v)
    inks["aspect"] = _q4(EYE_HALF_H / half_w)
    out["bean"] = inks
    return out


def _eye_frames(norm: Mapping[str, Any]) -> list[tuple[int, str, dict[str, Any]]]:
    frames = norm["frames"]
    if norm["optical_frames"]:
        return [(i, name, frames[name]) for i, name in enumerate(norm["optical_frames"])]
    named = [n for n in ("iris.0", "iris.1") if n in frames]
    if named:
        return [(int(n[-1]), n, frames[n]) for n in named]
    if "iris" in frames:
        return [(0, "iris", frames["iris"])]
    return [(i, f"iris.{i}", {"r": _IDENTITY["r"], "s": 1.0, "t": [(2 * i - 1) * EYE_GAP_X, 0.0, 0.0]}) for i in (0, 1)]


def _projected(norm: Mapping[str, Any], phys: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    layers = _structural_layers(norm)
    half_w = EYE_HALF_W_SMALL if phys["viewport_px"] < SMALL_BELOW_PX else EYE_HALF_W
    eyes = []
    for eye, name, world in _eye_frames(norm):
        mat = _mul2d(_matrix2d(world), [half_w, 0.0, 0.0, half_w, 0.0, 0.0])
        entry = {"eye_index": eye, "frame_name": name, "kind": "eye", "layer_index": eye, "matrix": [_q4(v) for v in mat],
                 "scale": _q4(world["s"]), "z": _q4(EYE_Z + UNITS * world["t"][2])}
        layers.append(entry)
        eyes.append(_bean_eye(norm, phys, eye, half_w))
    layers.sort(key=lambda x: (x["z"], x.get("asset_id", ""), x["layer_index"]))
    eyes.sort(key=lambda e: e["eye_index"])
    return layers, eyes


def _scene_3d(norm: Mapping[str, Any], eyes: list[Mapping[str, Any]]) -> dict[str, Any]:
    frames = [{"name": name, **_world_out(norm["frames"][name])} for name in sorted(norm["frames"], key=lambda n: n.encode("utf-8"))]
    mounts = []
    for m in sorted(norm["mounts"], key=lambda m: m["asset_id"]):
        frame = norm["frames"].get(m["frame_name"])
        world = _compose(frame, _sim3_matrix(m["transform"])) if frame is not None else _sim3_matrix(m["transform"])
        layers = []
        for i, layer in enumerate(m["layers"]):
            mat, wz, missing = _layer_matrix(norm, m, layer)
            layers.append({"eye_targets": layer["eye_targets"], "frame_missing": missing, "layer_index": i, "matrix": [_q4(v) for v in mat],
                           "opacity": layer["opacity"], "pose": layer["pose"], "shapes": layer["shapes"], "z": _q4(layer["z"] / 10000 + UNITS * wz)})
        mounts.append({"asset_id": m["asset_id"], "blend_mode": m["blend_mode"], "eye_targets": m["eye_targets"],
                       "frame_missing": frame is None, "frame_name": m["frame_name"], "layers": layers, "opacity": m["opacity"],
                       "world": _world_out(world)})
    materials = []
    g = norm["genome"]
    for e in eyes:
        gem = e.get("gem")
        if gem is None:
            continue
        materials.append({"clearcoat": Q, "eye_index": e["eye_index"], "ior": 13760, "iris_png_sha256": gem["png_sha256"], "metallic": 0,
                          "pupil_color": gem["pupil"], "pupil_contour": gem["contour"], "roughness": 1500,
                          "sample": {"curl": _q6(g["curl"]), "drift": _q6(g["drift"]), "phase": _q6(g["phase"]), "s": _q6(g["s"]),
                                     "salt": g["salt"], "turn": _q6(g["turn"]), "u": _q6(g["u"]), "v": _q6(g["v"])}})
    return {"atlas_id": ATLAS_ID, "atlas_spec_sha256": ATLAS_SPEC_SHA256, "convention": dict(CONVENTION), "field_id": FIELD_ID,
            "frames": frames, "iris_materials": materials, "mounts": mounts, "trig_lut_sha256": TRIG_LUT_SHA256}


def _frame_without_hash(norm: Mapping[str, Any], phys: Mapping[str, Any]) -> dict[str, Any]:
    target = phys["target"]
    v = phys["viewport_px"]
    layers: list[dict[str, Any]] = []
    if target == "projected_2d":
        layers, eyes = _projected(norm, phys)
    elif target == "descriptor_3d":
        eyes = [_disc_eye(norm, phys, e, False) for e in (0, 1)]
    else:
        eyes = [_disc_eye(norm, phys, phys["eye_index"], target == "hardware_round_oled")]
    return {
        "asset": norm["asset"],
        "eyes": eyes,
        "fallback_reason": norm["fallback_reason"],
        "genome": None if norm["genome"] is None else _genome_out(norm["genome"]),
        "identity": {"pubkey_hex": norm["pubkey_hex"], "seed_hex": norm["seed_hex"], "skin_hash": norm["skin_hash"]},
        "label": norm["label"],
        "layers": layers,
        "lod": "compact" if any(e["lod"] == "compact" for e in eyes) else "full",
        "physical": dict(phys),
        "scene_3d": _scene_3d(norm, eyes) if target == "descriptor_3d" else None,
        "schema": IRIS_PROJECTION_SCHEMA,
        "target": target,
        "theme": phys["theme"],
        "tier": norm["tier"],
        "viewport_px": v,
    }


def _hash(frame: Mapping[str, Any]) -> str:
    body = {k: v for k, v in frame.items() if k != "projection_hash"}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def project_iris_embodiment(state: Any, physical_state: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Stateless 0-LLM multi-target projection of a ``skin-mount-v2`` state. Pure and deterministic."""
    norm = _normalize(state)
    phys = validate_optical_state(physical_state)
    frame = _frame_without_hash(norm, phys)
    frame["projection_hash"] = _hash(frame)
    return frame


# ── SVG ─────────────────────────────────────────────────────────────────────────


def _fmt_q(q: int) -> str:
    sign = "-" if q < 0 else ""
    a = -q if q < 0 else q
    whole, frac = divmod(a, Q)
    if frac == 0:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{frac:04d}".rstrip("0")


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;")


_BLEND_CSS = {"normal": "normal", "tint": "color", "screen": "screen", "multiply": "multiply", "overlay": "overlay", "replace": "normal"}


def _shape_svg(s: Mapping[str, Any]) -> str:
    if s["kind"] == "ellipse":
        return f'<ellipse cx="{_fmt_q(s["cx"])}" cy="{_fmt_q(s["cy"])}" rx="{_fmt_q(s["rx"])}" ry="{_fmt_q(s["ry"])}" fill="{s["fill"]}"/>'
    d = "".join(cmd[0] + " ".join(_fmt_q(v) for v in cmd[1:]) for cmd in s["path"])
    return f'<path d="{d}Z" fill="{s["fill"]}"/>'


def _group_svg(layer: Mapping[str, Any]) -> str:
    mat = " ".join(_fmt_q(v) for v in layer["matrix"])
    blend = _BLEND_CSS[layer["blend_mode"]]
    op = Q if layer["blend_mode"] == "replace" else layer["opacity"]
    style = f' style="mix-blend-mode:{blend}"' if blend != "normal" else ""
    opacity = f' opacity="{_fmt_q(op)}"' if op != Q else ""
    return f'<g transform="matrix({mat})" stroke="none"{opacity}{style}>' + "".join(_shape_svg(s) for s in layer["shapes"]) + "</g>"


def _poly(points: list[int]) -> str:
    return "M" + "L".join(f"{_fmt_q(points[i])} {_fmt_q(points[i + 1])}" for i in range(0, len(points), 2)) + "Z"


def _polar_pt(r_q: int, t: float) -> tuple[int, int]:
    r = r_q / 10000
    return _q4(r * lut_cos(t)), _q4(r * lut_sin(t))


def _disc_svg(eye: Mapping[str, Any], gid: str) -> str:
    """Disc units (radius 1, y down): the per-pixel iris raster, optical layers over the iris, the pupil contour on top."""
    gem = eye["gem"]
    parts = [f'<image href="data:image/png;base64,{gem["png_base64"]}" x="-1" y="-1" width="2" height="2" preserveAspectRatio="none"/>']
    for layer in eye["optical_layers"]:
        parts.append(f'<g transform="scale(0.01)">{_group_svg(layer)}</g>')
    n = len(gem["contour"])
    pts = []
    for k in range(n):
        pts += _polar_pt(gem["contour"][k], TAU * k / n)
    parts.append(f'<path d="{_poly(pts)}" fill="{gem["pupil"]}"/>')
    return f'<g data-eye="{eye["eye_index"]}">' + "".join(parts) + "</g>"


def _bean_svg(eye: Mapping[str, Any], gid: str) -> str:
    """The frozen jewelPair capsule in eye units (x in [-1, 1], y in [-h, h], y down)."""
    b = eye["bean"]
    h = b["aspect"]
    t = b["inset"]

    def rect(tq: int) -> str:
        return (f'<rect x="{_fmt_q(tq - Q)}" y="{_fmt_q(tq - h)}" width="{_fmt_q(2 * Q - 2 * tq)}" height="{_fmt_q(2 * h - 2 * tq)}" '
                f'rx="{_fmt_q(Q - tq)}"')

    line = _q4(h * 0.18 / 10000)
    hs = _fmt_q(h)
    art = (f'<path d="M-1 {_fmt_q(-h)}H1V{hs}H-1Z" fill="{b["upper"]}"/>'
           f'<path d="M-1 {_fmt_q(line)}Q-0.52 {_fmt_q(line - 900)} 0 {_fmt_q(line)}T1 {_fmt_q(line)}V{hs}H-1Z" fill="{b["lower"]}"/>')
    for layer in eye["optical_layers"]:
        art += f'<g transform="scale(1 {hs})"><g transform="scale(0.01)">{_group_svg(layer)}</g></g>'
    return (f'<defs><clipPath id="{gid}c">{rect(t)}/></clipPath></defs>{rect(0)} fill="{b["rim"]}"/>'
            f'<g clip-path="url(#{gid}c)">{art}</g>')


def _fallback_svg(frame: Mapping[str, Any]) -> str:
    theme = frame["theme"]
    tier = frame["tier"]
    if tier == "bound_asset" and frame["asset"]["uri"]:
        return f'<image href="{_xml(frame["asset"]["uri"])}" x="-1" y="-1" width="2" height="2" preserveAspectRatio="xMidYMid meet"/>'
    if tier == "monogram":
        seed = frame["identity"]["seed_hex"] or ""
        label = frame["label"] or seed[:2]
        label = "".join(list(label)[:2])
        rgb = sample_natural_atlas_rgb(int(seed[:4], 16) / 65536, 0.5) if seed else [86, 157, 245]
        text = (f'<text x="0" y="0" text-anchor="middle" dominant-baseline="central" font-family="system-ui, sans-serif" '
                f'font-size="0.8" font-weight="600" fill="{THEME_BG[theme]}">{_xml(label)}</text>') if label else ""
        return f'<circle cx="0" cy="0" r="0.92" fill="{_hex(rgb)}"/>' + text
    return f'<circle cx="0" cy="0" r="0.92" fill="{THEME_SHELL[theme]}"/>'


def _oled_svg(frame: Mapping[str, Any], eye: Mapping[str, Any], gid: str) -> str:
    phys = frame["physical"]
    full = frame["lod"] == "full"
    gx, gy = _q4(0.16 * phys["gaze_dx"] / 10000), _q4(-0.16 * phys["gaze_dy"] / 10000)
    defs = (f'<linearGradient id="{gid}b" x1="-0.58" y1="-0.78" x2="0.49" y2="0.88" gradientUnits="userSpaceOnUse">'
            '<stop offset="0" stop-color="#636777"/><stop offset="0.14" stop-color="#12161c"/><stop offset="0.45" stop-color="#020207"/>'
            '<stop offset="0.86" stop-color="#151724"/><stop offset="1" stop-color="#4b5261"/></linearGradient>'
            f'<radialGradient id="{gid}h" cx="0" cy="0" r="0.97" fx="0" fy="0" gradientUnits="userSpaceOnUse">'
            '<stop offset="0.8454" stop-color="#010109" stop-opacity="0"/><stop offset="0.9536" stop-color="#01020a" stop-opacity="0.5412"/>'
            '<stop offset="1" stop-color="#030306" stop-opacity="0.9804"/></radialGradient>'
            f'<clipPath id="{gid}k"><circle cx="0" cy="0" r="0.962"/></clipPath>')
    body = _disc_svg(eye, gid) if eye["gem"] is not None else _fallback_svg(frame)
    art = (f'<circle cx="0" cy="0" r="0.998" fill="url(#{gid}b)"/><circle cx="0" cy="0" r="0.982" fill="#020206"/>'
           f'<g clip-path="url(#{gid}k)"><g transform="translate({_fmt_q(gx)} {_fmt_q(gy)}) scale(0.915)">{body}</g>'
           f'<circle cx="0" cy="0" r="0.97" fill="url(#{gid}h)"/>')
    if full:
        defs += (f'<linearGradient id="{gid}y" x1="-0.34" y1="-0.94" x2="-0.12" y2="-0.54" gradientUnits="userSpaceOnUse">'
                 '<stop offset="0" stop-color="#effbff" stop-opacity="0.349"/><stop offset="0.28" stop-color="#e3f4ff" stop-opacity="0.1529"/>'
                 '<stop offset="1" stop-color="#e3f4ff" stop-opacity="0"/></linearGradient>')
        art += (f'<path d="M-0.97 -0.15Q-0.32 -0.93 0.9 -0.47V-1H-0.97Z" fill="url(#{gid}y)"/>'
                '<path d="M-0.8657 -0.3342A0.928 0.928 0 0 1 0.443 -0.8155" fill="none" stroke="#f3f9ff" stroke-opacity="0.64" stroke-width="0.009"/>')
    return f"<defs>{defs}</defs>" + art + "</g>"


def render_iris_svg(frame: Mapping[str, Any]) -> str:
    """Deterministic SVG for any target. No script, no event attributes, no foreign markup."""
    v = frame["viewport_px"]
    theme = frame["theme"]
    gid = "ig" + frame["projection_hash"][:12]
    half = _fmt_q(v * 5000)
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{v}" height="{v}" viewBox="0 0 {v} {v}" '
            f'data-projection="{frame["projection_hash"]}" data-target="{frame["target"]}">'
            f'<rect width="{v}" height="{v}" fill="{THEME_BG[theme]}"/>')
    target = frame["target"]
    if target == "projected_2d":
        eyes = {e["eye_index"]: e for e in frame["eyes"]}
        parts = []
        for i, layer in enumerate(frame["layers"]):
            if layer["kind"] == "eye":
                eye = eyes[layer["eye_index"]]
                mat = " ".join(_fmt_q(x) for x in layer["matrix"])
                body = _bean_svg(eye, f"{gid}e{layer['eye_index']}") if eye["bean"] is not None else _fallback_svg(frame)
                parts.append(f'<g transform="matrix({mat})">{body}</g>')
            else:
                parts.append(_group_svg(layer))
        unit = _fmt_q(_q4(v / (2 * UNITS)))
        inner = f'<g transform="translate({half} {half}) scale({unit})">' + "".join(parts) + "</g>"
    else:
        unit = _fmt_q(v * 4600)
        eye = frame["eyes"][0]
        if target == "hardware_round_oled":
            body = _oled_svg(frame, eye, gid)
        else:
            body = _disc_svg(eye, gid) if eye["gem"] is not None else _fallback_svg(frame)
        inner = f'<g transform="translate({half} {half}) scale({unit})">{body}</g>'
    return head + inner + "</svg>"


# ── hit test and self-observation ───────────────────────────────────────────────


def _inside(pts: list[tuple[float, float]], x: float, y: float) -> bool:
    inside = False
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _bez_at(c: list[float], t: float) -> float:
    u = 1 - t
    if len(c) == 3:
        return u * u * c[0] + 2 * u * t * c[1] + t * t * c[2]
    return u * u * u * c[0] + 3 * u * u * t * c[1] + 3 * u * t * t * c[2] + t * t * t * c[3]


def _bez_y_turns(ys: list[float]) -> list[float]:
    """Parameters in (0, 1) where the curve's y turns, so the pieces between them are monotone in y."""
    if len(ys) == 3:
        den = ys[0] - 2 * ys[1] + ys[2]
        roots = [] if den == 0 else [(ys[0] - ys[1]) / den]
    else:
        a = -ys[0] + 3 * ys[1] - 3 * ys[2] + ys[3]
        b = 2 * (ys[0] - 2 * ys[1] + ys[2])
        c = ys[1] - ys[0]
        if a == 0:
            roots = [] if b == 0 else [-c / b]
        else:
            disc = b * b - 4 * a * c
            roots = [] if disc < 0 else [(-b - math.sqrt(disc)) / (2 * a), (-b + math.sqrt(disc)) / (2 * a)]
    return sorted({r for r in roots if 0 < r < 1})


def _curve_crossings(xs: list[float], ys: list[float], x: float, y: float) -> int:
    """Crossings of the ray from (x, y) toward +x with the true curve (not a polyline), same half-open rule as lines."""
    ts = [0.0, *_bez_y_turns(ys), 1.0]
    count = 0
    for i in range(len(ts) - 1):
        lo, hi = ts[i], ts[i + 1]
        above = _bez_at(ys, lo) > y
        if above == (_bez_at(ys, hi) > y):
            continue
        for _ in range(60):  # bisection: only +, *, / on floats, so Python and Node agree bit for bit
            mid = (lo + hi) / 2
            if (_bez_at(ys, mid) > y) == above:
                lo = mid
            else:
                hi = mid
        if x < _bez_at(xs, (lo + hi) / 2):
            count += 1
    return count


def _path_hit(path: list[list[Any]], x: float, y: float) -> bool:
    """Even-odd fill of a closed path with exact quadratic and cubic segments, as the SVG renders it."""
    count = 0
    sx = sy = cx = cy = 0.0
    for cmd in path + [["Z"]]:
        nums = [v / 10000 for v in cmd[1:]]
        if cmd[0] in ("M", "Z") and (cx, cy) != (sx, sy):
            if (cy > y) != (sy > y) and x < cx + (y - cy) * (sx - cx) / (sy - cy):
                count += 1
        if cmd[0] == "M":
            sx, sy = cx, cy = nums[0], nums[1]
        elif cmd[0] == "L":
            if (cy > y) != (nums[1] > y) and x < cx + (y - cy) * (nums[0] - cx) / (nums[1] - cy):
                count += 1
            cx, cy = nums[0], nums[1]
        elif cmd[0] in ("Q", "C"):
            xs, ys = [cx, *nums[0::2]], [cy, *nums[1::2]]
            count += _curve_crossings(xs, ys, x, y)
            cx, cy = xs[-1], ys[-1]
    return count % 2 == 1


def _shape_hit(s: Mapping[str, Any], x: float, y: float) -> bool:
    if s["kind"] == "ellipse":
        dx = (x - s["cx"] / 10000) / (s["rx"] / 10000)
        dy = (y - s["cy"] / 10000) / (s["ry"] / 10000)
        return dx * dx + dy * dy <= 1
    return _path_hit(s["path"], x, y)


def _local(mat: list[int], x: float, y: float) -> tuple[float, float] | None:
    a, b, c, d, e, f = (v / 10000 for v in mat)
    det = a * d - b * c
    if det == 0:
        return None
    px, py = x - e, y - f
    return (d * px - c * py) / det, (a * py - b * px) / det


def _layer_hit(layer: Mapping[str, Any], x: float, y: float) -> bool:
    p = _local(layer["matrix"], x, y)
    return p is not None and any(_shape_hit(s, p[0], p[1]) for s in layer["shapes"])


def _contour_pts(gem: Mapping[str, Any]) -> list[tuple[float, float]]:
    n = len(gem["contour"])
    out = []
    for k in range(n):
        px, py = _polar_pt(gem["contour"][k], TAU * k / n)
        out.append((px / 10000, py / 10000))
    return out


def _hit(part: str, *, asset_id: str | None = None, eye_index: int | None = None, layer_index: int | None = None) -> dict[str, Any]:
    return {"asset_id": asset_id, "eye_index": eye_index, "layer_index": layer_index, "part": part}


def _in_capsule(ex: float, ey: float, h: float, inset_q: int) -> bool:
    """Inside the bean capsule of half-height ``h`` shrunk by ``inset_q`` (q4): the same shape as ``_bean_svg``'s rect(t)."""
    r = 1 - inset_q / 10000
    yy = abs(ey) - (h - 1)
    return abs(ex) <= r and (yy <= 0 or ex * ex + yy * yy <= r * r)


def hit_test_iris_projection(frame: Mapping[str, Any], x: float, y: float) -> dict[str, Any] | None:
    """What a normalized viewport point ``(x, y)`` in ``[-1, 1]^2`` (y up) lands on, topmost first."""
    if not (_is_number(x) and _is_number(y)) or not (-1.0 <= float(x) <= 1.0 and -1.0 <= float(y) <= 1.0):
        raise ValueError("hit test point must be numbers in [-1, 1]")
    xq, yq = _q4(float(x)) / 10000, -_q4(float(y)) / 10000  # y down from here on
    if frame["target"] == "projected_2d":
        px, py = xq * UNITS, yq * UNITS
        eyes = {e["eye_index"]: e for e in frame["eyes"]}
        for layer in reversed(frame["layers"]):
            if layer["kind"] != "eye":
                if _layer_hit(layer, px, py):
                    return _hit("asset", asset_id=layer["asset_id"], layer_index=layer["layer_index"])
                continue
            eye = eyes[layer["eye_index"]]
            p = _local(layer["matrix"], px, py)
            if p is None or eye["bean"] is None:
                continue
            ex, ey = p
            h = eye["bean"]["aspect"] / 10000
            if _in_capsule(ex, ey, h, 0):
                # Lens layers are drawn clipped to the inset capsule (_bean_svg), so only points inside it can reach them.
                for ol in (reversed(eye["optical_layers"]) if _in_capsule(ex, ey, h, eye["bean"]["inset"]) else ()):
                    if _layer_hit(ol, ex * 100, ey * 100 / h):
                        return _hit("optical_asset", asset_id=ol["asset_id"], eye_index=eye["eye_index"], layer_index=ol["layer_index"])
                return _hit("eye", eye_index=eye["eye_index"])
        return None
    eye = frame["eyes"][0]
    ux, uy = xq / 0.92, yq / 0.92
    if frame["target"] == "hardware_round_oled":
        phys = frame["physical"]
        if ux * ux + uy * uy > 0.962 * 0.962:
            return _hit("bezel", eye_index=eye["eye_index"]) if ux * ux + uy * uy <= 0.998 * 0.998 else None
        ux = (ux - _q4(0.16 * phys["gaze_dx"] / 10000) / 10000) / 0.915
        uy = (uy - _q4(-0.16 * phys["gaze_dy"] / 10000) / 10000) / 0.915
    if ux * ux + uy * uy > 1:
        return None
    if eye.get("gem") is None:
        return _hit("shell", eye_index=eye["eye_index"])
    for ol in reversed(eye["optical_layers"]):
        if _layer_hit(ol, ux * 100, uy * 100):
            return _hit("optical_asset", asset_id=ol["asset_id"], eye_index=eye["eye_index"], layer_index=ol["layer_index"])
    return _hit("pupil" if _inside(_contour_pts(eye["gem"]), ux, uy) else "iris", eye_index=eye["eye_index"])


def _lens_eyes(m: Mapping[str, Any]) -> list[int]:
    """Eyes this mount covers with a lens: the asset's eye_targets when optical, plus any layer's own eye_targets."""
    eyes = set(m["eye_targets"] or []) if m["optical"] else set()
    for layer in m["layers"]:
        eyes.update(layer["eye_targets"] or [])
    return sorted(eyes)


def build_iris_self_observation(state: Any, physical_state: Mapping[str, Any] | None = None, recent_events: Iterable[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Structural self-observation: skin hash, genome, mounts, physics, interactions. No prose."""
    norm = _normalize(state)
    phys = validate_optical_state(physical_state)
    frame = _frame_without_hash(norm, phys)
    frame["projection_hash"] = _hash(frame)
    events = [validate_physical_event(e) for e in recent_events][-RECENT_INTERACTIONS_MAX:]
    interactions = []
    for ev in events:
        interactions.append({"hit": hit_test_iris_projection(frame, ev["x"], ev["y"]), "kind": ev["kind"], "timestamp": _q4(float(ev["timestamp"])),
                             "x": _q4(float(ev["x"])), "y": _q4(float(ev["y"]))})
    mounts = [{"asset_id": m["asset_id"], "blend_mode": m["blend_mode"], "content_hash": m["content_hash"], "eye_targets": m["eye_targets"],
               "frame_name": m["frame_name"], "layer_count": len(m["layers"]), "lens_eyes": _lens_eyes(m), "opacity": m["opacity"],
               "optical": m["optical"], "owner_pubkey": m["owner_pubkey"], "recipe": m["recipe"]}
              for m in sorted(norm["mounts"], key=lambda m: m["asset_id"])]
    worn = sorted({e for m in mounts for e in m["lens_eyes"]})
    return {
        "eyes": [{"aperture_px": e["aperture_px"], "eye_index": e["eye_index"], "lod": e["lod"]} for e in frame["eyes"]],
        "iris_genome": frame["genome"],
        "lens_eyes": worn,
        "mounts": mounts,
        "physical_state": dict(phys),
        "projection_hash": frame["projection_hash"],
        "recent_interactions": interactions,
        "schema": IRIS_SELF_OBS_SCHEMA,
        "skin_hash": norm["skin_hash"],
        "tier": norm["tier"],
    }
