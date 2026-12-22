// Ghost Bot v2 Milestone 3B: cross-language natural-prior iris and open-geometry multi-target projection.
//
// Zero-dependency ES module (Node.js 20+ and browsers). Mirrors harness_avatar/iris_projection.py
// bit for bit: trigonometry only through the shared TRIG_LUT_4096, exp by one range-reduced
// degree-13 Taylor polynomial, integer powers by one fixed square-and-multiply sequence, square
// roots by Math.sqrt (correctly rounded), and every other floating-point expression written in the
// same order as the Python module. Every number that leaves the projection is an integer (1e-4
// coordinates, 1e-6 genome and sample values). The iris is the owner-frozen iris-studio-v1 look
// (atlas.mjs @ 77faef313b07, field.mjs @ b44baed90909, paint.mjs @ 3235f96c28b0,
// portrait.mjs @ afd8419dbea4) ported onto the shared LUT; see the Python module docstring.

import { FORBIDDEN_FIELDS, canonicalJson, sha256Hex, validatePhysicalEvent } from "./embodiment_runtime.mjs";

export const IRIS_PROJECTION_SCHEMA = "iris-projection-v3";
export const IRIS_SELF_OBS_SCHEMA = "iris-self-obs-v3";
export const SKIN_MOUNT_SCHEMA = "skin-mount-v2";
const GENOME_SCHEMA = "iris-genome-v2";
export const ATLAS_ID = "atlas-natural-v7";
export const FIELD_ID = "field-natural-v7";
export const IRIS_TARGETS = Object.freeze(["iris_disc", "hardware_round_oled", "projected_2d", "descriptor_3d"]);
export const BLEND_MODES = Object.freeze(["normal", "tint", "screen", "multiply", "overlay", "replace"]);
export const OPTICAL_STATE_KEYS = Object.freeze(["target", "viewport_px", "theme", "gaze_dx", "gaze_dy", "ambient_lux", "activity_pulse", "eye_index"]);
export const CONVENTION = Object.freeze({ angles: "degrees_ccw", handedness: "right", rotation_order: "Rz*Ry*Rx", unit: 10000, up_axis: "y", units_per_frame_unit: 200 });
const SAFE_ASSET_MIMES = new Set(["image/png", "image/webp", "image/jpeg", "image/svg+xml"]);
const THEME_BG = { light: "#ffffff", dark: "#0d1117" };
const THEME_SHELL = { light: "#d0d7de", dark: "#30363d" };
const RECENT_INTERACTIONS_MAX = 16;
const SIM3_KEYS = ["x", "y", "z", "rx_deg", "ry_deg", "rz_deg", "scale"];
const LAYER_AXES = ["x", "y", "scale", "turn"];
const RESERVED_IDS = new Set(["__proto__", "constructor", "prototype", "toString", "valueOf", "hasOwnProperty", "isPrototypeOf",
  "propertyIsEnumerable", "toLocaleString", "__defineGetter__", "__defineSetter__", "__lookupGetter__", "__lookupSetter__"]);
const CONTOUR_KEYS = ["tilt", "core", "aspect", "lift", "slant", "inward", "outward", "neck", "lip", "foot",
  "a3", "b3", "a4", "b4", "a5", "b5", "a6", "b6", "warp", "edge"];
const SAMPLE_KEYS = ["longitude", "v", "turn", "span", "phase", "curl", "haze", "grain", "cut", "mist", "mineral", "growth", "stain", "bloom",
  "drift"];
const GENOME_KEYS = [...CONTOUR_KEYS, ...SAMPLE_KEYS, "u", "s", "m"];
const FORBIDDEN = new Set(FORBIDDEN_FIELDS);

const Q = 10000;
const UNITS = 200;
const EYE_GAP_X = 0.2735;
const EYE_HALF_W = 14.13;
const EYE_HALF_W_SMALL = 15.67;
const EYE_HALF_H = 33.0;
const EYE_Z = 55;
const SMALL_BELOW_PX = 48;
const CONTOUR_POINTS = [48, 160];
const SWATCH_RADII = [0.28, 0.38, 0.45];
const SWATCH_N = 256;
const STR_LIMIT = 4096;
const ID_LIMIT = 128;
const HEX64 = /^[0-9a-f]{64}$/;
const FILL = /^#[0-9a-fA-F]{6}$/;
const ASSET_ID = /^[A-Za-z][A-Za-z0-9_-]{0,47}$/;
const INJECTION = new RegExp(
  "<[ \\t\\r\\n]*/?[ \\t\\r\\n]*(?:[Ss][Cc][Rr][Ii][Pp][Tt]|[Ss][Vv][Gg]|[Ff][Oo][Rr][Ee][Ii][Gg][Nn][Oo][Bb][Jj][Ee][Cc][Tt]|[Ii][Ff][Rr][Aa][Mm][Ee]|[Oo][Bb][Jj][Ee][Cc][Tt]|[Ee][Mm][Bb][Ee][Dd])" +
    "|[Jj][Aa][Vv][Aa][Ss][Cc][Rr][Ii][Pp][Tt][ \\t\\r\\n]*:" +
    "|[Vv][Bb][Ss][Cc][Rr][Ii][Pp][Tt][ \\t\\r\\n]*:" +
    "|[Dd][Aa][Tt][Aa][ \\t\\r\\n]*:[ \\t\\r\\n]*[Tt][Ee][Xx][Tt]/[Hh][Tt][Mm][Ll]" +
    "|(?<![A-Za-z0-9_])[Oo][Nn][A-Za-z]+[ \\t\\r\\n]*=",
);
const SAFE_URI = /^(?:https:\/\/[^ \t\r\n"'<>]+|data:image\/(?:png|webp|jpeg);base64,[A-Za-z0-9+/=]+|[A-Za-z0-9._\-/]+)$/;

// ── TRIG_LUT_4096 (quarter wave; the full table is rebuilt exactly and pinned by its hash) ─────

const SIN_QUARTER = Object.freeze([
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
]);
function fullLut() {
  const out = new Int32Array(4096)
  for (let i = 0; i < 4096; i++) {
    out[i] = i <= 1024 ? SIN_QUARTER[i] : i <= 2048 ? SIN_QUARTER[2048 - i] : i <= 3072 ? -SIN_QUARTER[i - 2048] : -SIN_QUARTER[4096 - i]
  }
  return out
}

const SIN_LUT = fullLut()
export const TRIG_LUT_SHA256 = 'a27c332f93dac7313e2e0ec04c25edbb1198e028f962645bb1daefa8ae3ffd4e'
const PI = 3.141592653589793
const TAU = 2 * PI

export function trigLutSha256() {
  const bytes = new Uint8Array(4096 * 4)
  const view = new DataView(bytes.buffer)
  for (let i = 0; i < 4096; i++) view.setInt32(4 * i, SIN_LUT[i], true)
  return sha256Bytes(bytes)
}

const lutIndex = theta => Math.floor((theta / TAU) * 4096 + 0.5) & 4095
export function lutSin(theta) { return SIN_LUT[lutIndex(theta)] / 16777216 }
export function lutCos(theta) { return SIN_LUT[(lutIndex(theta) + 1024) & 4095] / 16777216 }

function ipow(x, n) {
  let r = 1.0
  let b = x
  while (n) {
    if (n & 1) r = r * b
    b = b * b
    n >>= 1
  }
  return r
}

const EXP_C = [1.0, 1.0, 0.5, 0.16666666666666666, 0.041666666666666664, 0.008333333333333333, 0.001388888888888889,
  0.0001984126984126984, 2.48015873015873e-05, 2.7557319223985893e-06, 2.755731922398589e-07,
  2.505210838544172e-08, 2.08767569878681e-09, 1.6059043836821613e-10]
const LN2_HI = 0.6931471803691238
const LN2_LO = 1.9082149292705877e-10
const INV_LN2 = 1.4426950408889634

function detExp(x) {
  const k = Math.floor(x * INV_LN2 + 0.5)
  const r = (x - k * LN2_HI) - k * LN2_LO
  let s = EXP_C[13]
  for (let i = 12; i >= 0; i--) s = s * r + EXP_C[i]
  return k >= 0 ? s * ipow(2.0, k) : s / ipow(2.0, -k)
}

const unit = x => Math.max(0.0, Math.min(1.0, x))
const smooth = x => x * x * (3 - 2 * x)
const ease = x => { const a = unit(x); return a * a * (3 - 2 * a) }
const fract = x => x - Math.floor(x)
const q4 = x => Math.floor(x * 10000 + 0.5)
const q6 = x => Math.floor(x * 1000000 + 0.5)
const byte = x => Math.floor(unit(x / 255) * 255 + 0.5)
const hex = rgb => '#' + rgb.map(c => byte(c).toString(16).padStart(2, '0')).join('')

// ── atlas-natural-v7 (port of the frozen atlas.mjs @ 77faef313b07) ──

function hash2(i, j) {
  let x = Math.imul(i + 273, 0x9e3779b1) ^ Math.imul(j + 77, 0x27d4eb2d)
  x = Math.imul(x ^ (x >>> 15), 0x85ebca6b)
  return ((x ^ (x >>> 16)) >>> 0) / 4294967296
}

function waves(u, v, n) {
  const x = u * n, y = v * n, i = Math.floor(x), j = Math.floor(y)
  const a = smooth(x - i), b = smooth(y - j)
  const knot = (kx, ky) => hash2((kx + n * 2) % n + n, (ky + 2 * n) % n - n)
  const row = ky => knot(i, ky) * (1 - a) + knot(i + 1, ky) * a
  return (1 - b) * row(j) + b * row(j + 1) - 0.5
}

function coordinates(u, v) {
  const a = u + 0.124 * lutSin(TAU * v + 0.5) + 0.044 * lutSin(2 * TAU * v - 0.8) + 0.012 * lutSin(4 * TAU * v)
  const y = v + 0.098 * lutSin(TAU * a - 0.7) + 0.028 * lutCos(3 * TAU * a + 0.33)
  const x = a + 0.074 * lutSin(TAU * y - 0.73) + 0.027 * lutSin(3 * TAU * y + 1.1)
  return [fract(x + 0.47), fract(y + 0.17)]
}

function quantiles(components, lo, hi) {
  const n = 2048, cdf = new Float64Array(n + 1), dx = (hi - lo) / n, lut = []
  for (const [mass, mu, sigma] of components) {
    const values = new Float64Array(n + 1)
    for (let i = 1; i <= n; i++) {
      const x = lo + (i - 0.5) * dx
      const z = (x - mu) / sigma
      values[i] = values[i - 1] + detExp(-0.5 * (z * z))
    }
    for (let i = 1; i <= n; i++) cdf[i] += mass * values[i] / values[n]
  }
  for (let i = 0, j = 1; i <= n; i++) {
    const p = cdf[n] * i / n
    while (j < n && cdf[j] < p) j++
    lut.push(lo + dx * (j - 1 + (p - cdf[j - 1]) / (cdf[j] - cdf[j - 1])))
  }
  return lut
}

function interp(lut, t) {
  const n = 2048, x = unit(t) * n, i = Math.min(n - 1, Math.floor(x))
  return lut[i] + (x - i) * (lut[i + 1] - lut[i])
}

const WARM_COMPONENTS = [[0.50, 57.0, 15.0], [0.30, 111.0, 21.0]]
const NORMAL_COMPONENTS = [[1.0, 0.0, 1.0]]
const WARM_LUT = quantiles(WARM_COMPONENTS, 24.0, 163.0)
const NORMAL_LUT = quantiles(NORMAL_COMPONENTS, -2.38, 2.38)
const waveZ = t => interp(NORMAL_LUT, 2 * Math.abs(fract(t) - 0.5))
const fade = (x, mid, w) => smooth(unit(0.5 + 0.5 * (x - mid) / w))
const blend = (a, b, f) => [0, 1, 2].map(k => a[k] + f * (b[k] - a[k]))

const RIVER = [[124, 125, 76], [61, 121, 98], [75, 126, 158], [103, 115, 135], [61, 95, 199], [141, 76, 187], [199, 72, 108]]
const RARE = [[191, 201, 219], [242, 176, 53]]

function pigment(u, v) {
  u = fract(u); v = fract(v)
  const [x, y] = coordinates(u, v)
  const p = fract(x + 0.1) - 0.1, q = fract(x + 0.60) + 0.40
  const w = 2 * Math.abs(p - 0.4)
  const warmArea = 1 - fade(w, 0.8, 0.054)
  const z = waveZ(y + 0.32 * p + 0.054 * lutSin(3 * TAU * p))
  const l = interp(WARM_LUT, w / 0.8)
  const warmth = fade(l, 62, 42)
  const copper = waveZ(2 * y - 0.17 + 0.34 * p)
  const red = 4 + warmth * 36 + z * (5 + 7 * warmth)
  const blue = 5 + warmth * 30 - 6 * copper + z * 5
  const brown = [l + red, l - 0.36 * red + 0.16 * blue, l - blue]
  const across = waveZ(4 * q + 0.17 * lutSin(TAU * y) + 0.24)
  const h = waveZ(y + 0.3 * q)
  const m = 18 * across + 9 * h
  let river = blend(RIVER[0], RIVER[1], fade(y, 0.18, 0.135))
  river = blend(river, RIVER[2], fade(y, 0.4, 0.14))
  river = blend(river, RIVER[3], fade(y, 0.626, 0.115))
  river = blend(river, RIVER[4], fade(y, 0.75, 0.04))
  river = blend(river, RIVER[5], fade(y, 0.81, 0.055))
  river = blend(river, RIVER[6], fade(y, 0.887, 0.059))
  const rare = blend(RARE[0], RARE[1], fade(q, 0.90, 0.05))
  river = blend(river, rare, fade(y, 0.95, 0.021))
  river = blend(river, rare, 1 - fade(y, 0, 0.021))
  river = blend(river, RIVER[0], fade(y, 1, 0.021))
  const base = blend(brown, river.map(c => c + m), 1 - warmArea)
  const a = u + 0.019 * lutSin(2 * TAU * v) + 0.014 * waves(u, v, 9)
  const b = v + 0.025 * lutCos(TAU * u) + 0.017 * waves(v, u, 7)
  const field = waves(a, b, 9), grain = waves(b, a, 37), silk = waves(a, b, 112)
  const vein = lutSin(14 * field + 3 * grain + TAU * (a + 2 * b))
  const facet = 1 / (1 + 144 * vein * vein)
  const depth = 1 + 0.27 * field + 0.145 * grain + 0.075 * silk + 0.083 * (facet - 0.1)
  return base.map(c => 255 * unit(c * depth / 255))
}

// ── field (port of the frozen field.mjs @ b44baed90909) ──

function radius(g, t) {
  const a = t + TAU / 4 - g.tilt, x = lutCos(a), y = lutSin(a)
  const u = 1 - x, v = 1 + x
  const axis = g.lift * x + g.slant * 2 * x * y
    - g.inward / (1 + g.neck * Math.sqrt(2 * u + 0.0001) + g.lip * u)
    + g.outward / (1 + g.foot * Math.sqrt(2 * v + 0.0004) + 2 * v)
  const q = a + g.warp * 2 * x * y
  const f = g.b3 * lutCos(3 * q + g.a3) + g.b4 * lutCos(4 * q + g.a4)
    + g.b5 * lutCos(5 * q + g.a5) + g.b6 * lutCos(6 * q + g.a6)
  const h = axis + f + g.edge * f * f
  return g.core * (1 + h / Math.sqrt(1 + 1.6 * h * h)) / Math.sqrt(x * x + y * y / (g.aspect * g.aspect))
}

function random2(i, j, s) {
  let a = Math.imul(i, 0x7feb352d) ^ Math.imul(j, 0x846ca68b) ^ s
  a = Math.imul(a ^ (a >>> 16), 0x9e3779b1)
  return ((a ^ (a >>> 13)) >>> 0) / 4294967296
}

function value(t, n, s) {
  const x = t * n, i = Math.floor(x), a = x - i, w = a * a * (3 - 2 * a)
  const f = k => random2((k % n + n) % n, n, s)
  return f(i) * (1 - w) + f(i + 1) * w
}

function ray(g, t) {
  const a = t + g.phase
  const q = a / TAU + 0.018 * lutSin(3 * a + g.turn) + 0.008 * lutSin(5 * a)
  const wide = value(q, 13, g.salt), slim = value(q, 45, g.salt)
  const cut = value(q, 105, g.salt), grain = value(q, 211, g.salt)
  return {t, edge: radius(g, t), k: 0.041 * lutSin(5 * a) + 0.019 * lutSin(9 * a + g.turn),
    twist: g.curl + 0.028 * lutSin(4 * a), q, wide, slim, cut, grain,
    tip: 0.18 + 0.34 * g.growth + 0.19 * wide + 0.093 * (slim - 0.5) + 0.037 * (cut - 0.5),
    tint: lutSin(2 * a + 0.72 * lutSin(3 * a) + g.turn)}
}

function uvOf(g, line, f) {
  const theta = line.t + g.turn, a = theta + line.twist * f
  const r = (0.22 + line.k) * (1 - f) + f, p = line.edge + (1 - line.edge) * f
  const x = p * lutCos(theta), y = p * lutSin(theta)
  const cross = x + 0.11 * lutSin(3 * y + g.phase)
  const band = 0.76 * lutSin(1.4 * cross) + 0.10 * lutSin(3.9 * cross), d = g.drift
  return [g.u + g.s * ((1 - d) * r * lutCos(a) + d * band),
    g.v + g.s * ((1 - d) * r * lutSin(a) + d * (0.39 * y + 0.08 * lutSin(2.4 * x + g.phase)))]
}

function dust(a, f, s, n) {
  const x = n * a, y = f * n / 7, i = Math.floor(x), j = Math.floor(y)
  const ii = (i % n + n) % n
  const key = random2(ii, j, s)
  const dx = x - i - 0.3 - 0.4 * random2(ii, j, s ^ 93), dy = y - j - 0.3 - 0.4 * random2(ii, j, s ^ 7)
  const r = unit(1 - (dx * dx + dy * dy) * (11 + 12 * key))
  return r * r * unit((key - 0.84) * 8)
}

const DEEP = [13, 11, 14]

function ink(g, line, f) {
  const [u, v] = uvOf(g, line, f)
  const c = pigment(u, v)
  const {q, tip, wide, slim, grain, cut, tint} = line
  const strength = Math.max(c[0], c[1], c[2]) / 255
  const silk = g.stain * g.stain
  const inner = 1 - ease((f - tip + 0.04) / 0.09)
  const fan = q + 0.046 * silk * lutSin(6 * f + 3 * line.t + g.turn) + g.curl * f * 0.11
  const agate = value(fan, 27, g.salt)
  const strata = lutSin((14 + 21 * g.bloom) * f + 7 * agate + wide * 3)
  const inclusion = 1 / (1 + strata * strata * 18)
  const radial = 0.66 * slim + 0.57 * cut + 0.39 * grain - 0.81
  const seam = f - tip + 0.026 * lutSin(18 * f + g.turn + 7 * wide)
  const border = 1 / (1 + seam * seam * 1150)
  const forks = value(fan + 0.013 * f * lutSin(4 * f + wide * 4), 76, g.salt)
  const crystal = (0.115 + 0.51 * g.grain) * (radial * (0.55 + 0.45 * inner) + 0.41 * (forks - 0.5))
  const facets = (0.04 + 0.51 * g.cut) * (ease(4 * (slim - 0.36)) - 0.5) * (1 - ease((f - 0.18 - 0.66 * cut) / 0.12))
  const mist = g.mist
  const deposit = (0.03 + 1.22 * mist * mist) * (dust(q, f, g.salt, 106) + 0.71 * dust(q + 0.17, f, g.salt ^ 39, 228))
  const extent = 0.53 + 0.47 * ease(f / 0.22) - 0.7 * ease((f - 0.71 - 0.12 * g.mineral) / (0.29 - 0.12 * g.mineral))
  const density = extent * (0.78 + 0.29 * wide + (crystal + facets) * (1 - 0.89 * silk) + (0.04 + 0.28 * g.growth) * border
    - 0.24 * mist * mist + silk * (0.78 * agate - 0.52 + 0.16 * inclusion) + 0.22 * (forks - 0.5))
  const opal = unit(deposit + border * (0.01 + 0.21 * g.cut) + inclusion * (0.01 + 0.12 * silk) * (0.35 + 0.65 * wide)
    + (0.13 + 0.32 * g.bloom) * ease((grain + cut + slim - 1.44) * 1.1) * (0.23 + 0.77 * inner)
    + 0.17 * mist * ease((forks + wide - 1.04) * 1.55))
  const shift = 0.28 * (g.stain - 0.5) * (inner - 0.35) + 0.08 * tint * g.mineral + 0.30 * (g.haze - 0.5) * inner
  const out = []
  for (let k = 0; k < 3; k++) {
    const pig = c[k] + Math.abs(shift) * (c[(k + (shift < 0 ? 1 : 2)) % 3] - c[k])
    const band = DEEP[k] + (pig - DEEP[k]) * density
    const mineral = 56 + 0.51 * c[k] + 0.39 * 255 * strength
    out.push(band + (mineral - band) * opal)
  }
  return out
}

const lineAt = (g, index) => ray(g, TAU * (index & 4095) / 4096)

function coreRgb(g) {
  const acc = [0.0, 0.0, 0.0]
  for (let i = 0; i < 32; i++) {
    const c = ink(g, ray(g, TAU * i / 32), 0.5)
    for (let k = 0; k < 3; k++) acc[k] += c[k] / 32
  }
  return [0, 1, 2].map(k => [10, 9, 14][k] + 0.103 * acc[k])
}

function material(g, pupil, index, r, n, scale) {
  const line = lineAt(g, index)
  const bigR = line.edge * scale
  const u = unit((r - bigR) * n * 0.46 + 0.5)
  const mix = u * u * (3 - 2 * u)
  const c = mix > 0 ? ink(g, line, unit((r - bigR) / (1 - bigR))) : [0.0, 0.0, 0.0]
  return [0, 1, 2].map(k => c[k] * mix + pupil[k] * (1 - mix))
}

function screenLit(g, px, well, x, y, r, edge) {
  const slant = g.tilt
  const glint = 0.5 + 0.5 * lutCos(g.phase)
  const d = r - edge
  const core = 1 - ease((d + 0.004) / 0.021)
  const y1 = y + x * slant * 0.5
  const s = ease((y1 + 0.46 + 0.12 * x * x) / 1.20)
  const depth = ease((d + 0.01) / 0.083)
  const t = ease((r - 0.79) / 0.17)
  const rim = 1 - 0.21 * t - 0.76 * ease((r - 0.875) / 0.125)
  const offset = x + 0.09 - 0.18 * glint
  const dome = ease((y1 - 0.422 - 0.69 * offset * offset) / 0.043)
  const dy = y1 - 0.62
  const beam = ease(1 - 1.12 * offset * offset - 5.2 * (dy * dy))
  const arc = beam * (0.21 + 0.79 * dome)
  const hi = Math.max(px[0], px[1], px[2]) / 255
  const lo = Math.min(px[0], px[1], px[2]) / 255
  const moon = arc * (0.42 + 0.58 * ease(hi / 0.78))
  const spread = hi - lo
  const weight = ease(spread / (0.08 + 0.54 * hi)) * (0.23 + 0.77 * ease(hi / 0.78))
  const transmission = (0.79 + 0.09 * s) / Math.max(0.16, hi)
  const absorption = lo / (hi + 0.01) * (0.32 + 0.51 * s)
  const power = 0.75 + 0.28 * s
  const near = 0.84 + 0.16 * depth
  const ri = r - 0.32
  const inner = ease(1 - 7.35 * (ri * ri))
  const contact = ease((d + 0.004) / 0.025) * ease((0.055 - d) / 0.062)
  const spark = (0.54 + 0.46 * hi) * ease(1 - 7.5 * offset * offset - 66 * (dy * dy))
  const out = []
  for (let k = 0; k < 3; k++) {
    const dye = px[k] / 255
    const hue = (dye - lo) / Math.max(0.05, spread)
    const diffuse = dye * transmission
    const tint = diffuse + weight * (absorption + (1 - absorption) * hue - diffuse)
    const jewel = tint * (power + 0.64 * (1 - tint) * s) * near * (0.51 + 0.605 * hi)
    const glass = dye * power * near * 0.965
    let light = glass + weight * (jewel - glass)
    light += (1 - light) * ((0.18 + 0.55 * tint) * moon + 0.14 * spark)
    light += (1 - light) * (tint * 0.19 + 0.032) * (0.73 * inner + 0.27 * contact) * (1 - s) * 0.32
    light = light * rim + (1 - rim) * (0.02 + 0.04 * tint)
    const pupil = well[k] * (0.44 + 0.78 * ease((y + 0.36) / 0.7)) + 0.013 + 0.007 * s
    out.push(255 * (light * (1 - core) + core * pupil))
  }
  return out
}

// SHA-256 over raw bytes (sha256Hex in embodiment_runtime takes text).
function sha256Bytes(bytes) {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return sha256Latin1(s);
}
function sha256Latin1(bin) {
  const K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  ];
  const H = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
  const len = bin.length;
  const total = ((len + 9 + 63) >> 6) << 6;
  const m = new Uint8Array(total);
  for (let i = 0; i < len; i += 1) m[i] = bin.charCodeAt(i);
  m[len] = 0x80;
  const bits = len * 8;
  const dv = new DataView(m.buffer);
  dv.setUint32(total - 8, Math.floor(bits / 4294967296));
  dv.setUint32(total - 4, bits >>> 0);
  const w = new Uint32Array(64);
  const rotr = (x, n) => (x >>> n) | (x << (32 - n));
  for (let off = 0; off < total; off += 64) {
    for (let i = 0; i < 16; i += 1) w[i] = dv.getUint32(off + 4 * i);
    for (let i = 16; i < 64; i += 1) {
      const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
      const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, h] = H;
    for (let i = 0; i < 64; i += 1) {
      const t1 = (h + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i]) >>> 0;
      const t2 = ((rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) >>> 0;
      h = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
    }
    H[0] = (H[0] + a) >>> 0; H[1] = (H[1] + b) >>> 0; H[2] = (H[2] + c) >>> 0; H[3] = (H[3] + d) >>> 0;
    H[4] = (H[4] + e) >>> 0; H[5] = (H[5] + f) >>> 0; H[6] = (H[6] + g) >>> 0; H[7] = (H[7] + h) >>> 0;
  }
  return H.map((x) => x.toString(16).padStart(8, "0")).join("");
}


// ── per-pixel disc raster (frozen material() and round-screen lit()) as a deterministic PNG ─────

const ATAN_C = Array.from({ length: 24 }, (_, n) => (n % 2 === 0 ? 1.0 : -1.0) / (2 * n + 1));
const TAN_PI_8 = 0.41421356237309503;
const RASTER_MAX_PX = 128;

function atanUnit(t) {
  const z = t * t;
  let s = ATAN_C[23];
  for (let i = 22; i >= 0; i -= 1) s = s * z + ATAN_C[i];
  return t * s;
}

function angleOf(x, y) {
  const ax = Math.abs(x);
  const ay = Math.abs(y);
  if (ax === 0 && ay === 0) return 0.0;
  const swap = ay > ax;
  const z = swap ? ax / ay : ay / ax;
  let a = z > TAN_PI_8 ? PI / 4 + atanUnit((z - 1) / (z + 1)) : atanUnit(z);
  if (swap) a = PI / 2 - a;
  if (x < 0) a = PI - a;
  return y < 0 ? -a : a;
}

const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? (0xedb88320 ^ (c >>> 1)) >>> 0 : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();

function crc32(bytes) {
  let c = 0xffffffff;
  for (const b of bytes) c = (CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8)) >>> 0;
  return (c ^ 0xffffffff) >>> 0;
}

function pngRgba(n, rgba) {
  const raw = new Uint8Array(n * (4 * n + 1));
  for (let j = 0; j < n; j += 1) {
    raw[j * (4 * n + 1)] = 0;
    raw.set(rgba.subarray(4 * n * j, 4 * n * (j + 1)), j * (4 * n + 1) + 1);
  }
  const parts = [Uint8Array.of(0x78, 0x01)];
  for (let off = 0; off < raw.length; off += 65535) {
    const block = raw.subarray(off, off + 65535);
    const len = block.length;
    parts.push(Uint8Array.of(off + 65535 >= raw.length ? 1 : 0, len & 0xff, len >>> 8, (len ^ 0xffff) & 0xff, (len ^ 0xffff) >>> 8), block);
  }
  let a = 1;
  let b = 0;
  for (const v of raw) {
    a = (a + v) % 65521;
    b = (b + a) % 65521;
  }
  const adler = ((b << 16) | a) >>> 0;
  parts.push(Uint8Array.of(adler >>> 24, (adler >>> 16) & 0xff, (adler >>> 8) & 0xff, adler & 0xff));
  const z = concatBytes(parts);
  const be32 = (v) => Uint8Array.of(v >>> 24, (v >>> 16) & 0xff, (v >>> 8) & 0xff, v & 0xff);
  const ascii = (s) => Uint8Array.from(s, (ch) => ch.charCodeAt(0));
  const chunk = (kind, body) => {
    const kb = concatBytes([ascii(kind), body]);
    return concatBytes([be32(body.length), kb, be32(crc32(kb))]);
  };
  const ihdr = concatBytes([be32(n), be32(n), Uint8Array.of(8, 6, 0, 0, 0)]);
  return concatBytes([Uint8Array.of(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a), chunk("IHDR", ihdr), chunk("IDAT", z), chunk("IEND", new Uint8Array(0))]);
}

function concatBytes(parts) {
  let total = 0;
  for (const p of parts) total += p.length;
  const out = new Uint8Array(total);
  let off = 0;
  for (const p of parts) {
    out.set(p, off);
    off += p.length;
  }
  return out;
}

const B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
function base64Of(bytes) {
  let s = "";
  let i = 0;
  for (; i + 2 < bytes.length; i += 3) {
    const v = (bytes[i] << 16) | (bytes[i + 1] << 8) | bytes[i + 2];
    s += B64[v >>> 18] + B64[(v >>> 12) & 63] + B64[(v >>> 6) & 63] + B64[v & 63];
  }
  if (i < bytes.length) {
    const v = (bytes[i] << 16) | ((i + 1 < bytes.length ? bytes[i + 1] : 0) << 8);
    s += B64[v >>> 18] + B64[(v >>> 12) & 63] + (i + 1 < bytes.length ? B64[(v >>> 6) & 63] : "=") + "=";
  }
  return s;
}

function discRaster(g, n, scale, screen) {
  const pupil = coreRgb(g);
  const well = pupil.map((c) => byte(c) / 255);
  const lines = new Map();
  const edges = new Map();
  const out = new Uint8Array(4 * n * n);
  for (let j = 0; j < n; j += 1) {
    const y = (2 * j + 1) / n - 1;
    for (let i = 0; i < n; i += 1) {
      const x = (2 * i + 1) / n - 1;
      const r = Math.sqrt(x * x + y * y);
      if (r >= 1 + 1 / n) continue;
      const a = angleOf(x, y);
      const idx = Math.floor(a * 4096 / TAU + 0.5) & 4095;
      let line = lines.get(idx);
      if (line === undefined) {
        line = lineAt(g, idx);
        lines.set(idx, line);
      }
      const bigR = line.edge * scale;
      const u = unit((r - bigR) * n * 0.46 + 0.5);
      const mix = u * u * (3 - 2 * u);
      const inkB = mix > 0 ? ink(g, line, unit((r - bigR) / (1 - bigR))).map(byte) : [0, 0, 0];
      let px = [0, 1, 2].map((k) => byte(inkB[k] * mix + pupil[k] * (1 - mix)));
      const alpha = byte(255 * unit((1 - r) * n / 2 + 0.5));
      if (screen && alpha) {
        const e2 = Math.floor(a * 2048 / TAU + 0.5) & 2047;
        let edge = edges.get(e2);
        if (edge === undefined) {
          edge = scale * radius(g, e2 * TAU / 2048);
          edges.set(e2, edge);
        }
        px = screenLit(g, px, well, x, y, r, edge).map(byte);
      }
      const k0 = 4 * (j * n + i);
      out[k0] = px[0];
      out[k0 + 1] = px[1];
      out[k0 + 2] = px[2];
      out[k0 + 3] = alpha;
    }
  }
  return out;
}

// ── atlas spec, public samplers, slice A's genome ───────────────────────────────

export const ATLAS_SPEC = Object.freeze({
  atlas_id: ATLAS_ID,
  exp: "range-reduced-taylor-13",
  fades_e3: [[180, 135], [400, 140], [626, 115], [750, 40], [810, 55], [887, 59], [950, 21], [0, 21], [1000, 21]],
  frozen: { "atlas.mjs": "77faef313b07", "field.mjs": "b44baed90909", "paint.mjs": "3235f96c28b0", "portrait.mjs": "afd8419dbea4" },
  normal_quantiles_e3: { components: [[1000, 0, 1000]], range: [-2380, 2380], size: 2048 },
  rare: RARE.map((c) => [...c]),
  river: RIVER.map((c) => [...c]),
  trig_lut_sha256: TRIG_LUT_SHA256,
  warm_quantiles_e3: { components: [[500, 57000, 15000], [300, 111000, 21000]], range: [24000, 163000], size: 2048 },
  waves: [9, 7, 9, 37, 112],
});

export function atlasSpecSha256() {
  return sha256Hex(canonicalJson(ATLAS_SPEC));
}
export const ATLAS_SPEC_SHA256 = atlasSpecSha256();

function numIn(v, where, lo, hi) {
  if (typeof v !== "number" || !Number.isFinite(v) || !(lo <= v && v <= hi)) throw new Error(`${where}: expected a finite number in [${lo}, ${hi}]`);
  return v;
}

export function sampleNaturalAtlasRgb(u, v) {
  return pigment(numIn(u, "u", -1e6, 1e6), numIn(v, "v", -1e6, 1e6)).map(byte);
}

const GENOME_RANGES = { core: [0.05, 1.0], aspect: [0.2, 5.0], neck: [0.0, 100.0], lip: [0.0, 100.0], foot: [0.0, 100.0],
  edge: [0.0, 10.0], span: [0.0, 1.0], s: [0.0, 1.0], drift: [0.0, 1.0], m: [0.0, 1.0] };
const UNIT_KEYS = new Set(["longitude", "v", "u", "haze", "grain", "cut", "mist", "mineral", "growth", "stain", "bloom"]);
const rangeOf = (key, dflt) => GENOME_RANGES[key] || (UNIT_KEYS.has(key) ? [0.0, 1.0] : dflt);

function genomeOf(raw0, where = "iris_genome") {
  const raw = asMapping(raw0);
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) throw new Error(`${where}: expected a mapping`);
  rejectForbiddenKeys(raw, where);
  sanitize(raw, where);
  if (get(raw, "schema", GENOME_SCHEMA) !== GENOME_SCHEMA) throw new Error(`${where}.schema: expected '${GENOME_SCHEMA}'`);
  if (get(raw, "atlas_id", ATLAS_ID) !== ATLAS_ID) throw new Error(`${where}.atlas_id: expected '${ATLAS_ID}'`);
  for (const [key, pinned] of [["trig_lut_sha256", TRIG_LUT_SHA256], ["atlas_spec_sha256", ATLAS_SPEC_SHA256]]) {
    if (get(raw, key, pinned) !== pinned) throw new Error(`${where}.${key}: does not match this projector`);
  }
  const g = {};
  for (const key of [...CONTOUR_KEYS, ...SAMPLE_KEYS]) {
    if (!Object.hasOwn(raw, key)) throw new Error(`${where}.${key}: missing`);
    const [lo, hi] = rangeOf(key, [-1000.0, 1000.0]);
    g[key] = q6(numIn(raw[key], `${where}.${key}`, lo, hi)) / 1000000;
  }
  const defaults = [["u", g.longitude], ["s", g.span * (1 + 1.38 * g.drift)], ["m", 0.0]];
  for (const [key, dflt] of defaults) {
    const [lo, hi] = rangeOf(key, [0.0, 1.0]);
    g[key] = Object.hasOwn(raw, key) ? q6(numIn(raw[key], `${where}.${key}`, lo, hi)) / 1000000 : q6(dflt) / 1000000;
  }
  const salt = raw.salt;
  if (!Number.isInteger(salt) || salt < 0 || salt > 0xffffffff) throw new Error(`${where}.salt: expected an integer in [0, 2**32)`);
  g.salt = salt;
  const label = get(raw, "label", null);
  g.label = label !== null ? checkStr(label, `${where}.label`, { limit: 32 }) : null;
  for (const flag of ["rare", "heart"]) {
    if (Object.hasOwn(raw, flag) && typeof raw[flag] !== "boolean") throw new Error(`${where}.${flag}: expected a boolean`);
    g[flag] = Object.hasOwn(raw, flag) ? raw[flag] : false;
  }
  return g;
}

function genomeOut(g) {
  const out = {};
  for (const key of GENOME_KEYS) out[key] = q6(g[key]);
  out.heart = g.heart;
  out.label = g.label;
  out.rare = g.rare;
  out.salt = g.salt;
  return out;
}

export function evalIrisSample(genome, theta, f) {
  const g = genomeOf(genome);
  theta = numIn(theta, "theta", -1000.0, 1000.0);
  f = numIn(f, "f", 0.0, 1.0);
  const line = ray(g, theta);
  const [u, v] = uvOf(g, line, f);
  return { edge: q6(line.edge), f: q6(f), rgb: ink(g, line, f).map(byte), theta: q6(theta), u: q6(u - Math.floor(u)), v: q6(v - Math.floor(v)) };
}

// ── the frozen portrait's flat two-tone bean eye (jewelPair) ─────────────────────

const luma = (c) => 0.27 * c[0] + 0.60 * c[1] + 0.13 * c[2];
const mix3 = (a, b, t) => [0, 1, 2].map((k) => a[k] + (b[k] - a[k]) * t);

function flatTone(pig, light, limit) {
  const neutral = luma(pig);
  const d = pig.map((c) => c - neutral);
  const span = Math.max(d[0], d[1], d[2]) - Math.min(d[0], d[1], d[2]);
  let fit = limit / Math.sqrt(77 * 77 + span * span);
  for (const c of d) {
    if (c > 0) fit = Math.min(fit, (255 - light) / c);
    else if (c < 0) fit = Math.min(fit, -light / c);
  }
  return hex(d.map((c) => light + c * fit));
}

function swatchOf(g, pupil, scale) {
  const tones = [];
  for (let i = 0; i < 64; i += 1) {
    const t = TAU * i / 64;
    const x = lutCos(t);
    const y = lutSin(t);
    const c = [0.0, 0.0, 0.0];
    for (const rho of SWATCH_RADII) {
      const px = material(g, pupil, 64 * i, rho, SWATCH_N, scale).map(byte);
      for (let k = 0; k < 3; k += 1) c[k] += px[k];
    }
    tones.push([[c[0] / 3, c[1] / 3, c[2] / 3], x, y]);
  }
  const mean = [0, 1, 2].map((k) => tones.reduce((s, p) => s + p[0][k], 0) / 64);
  let best = null;
  for (let k = 0; k < 3; k += 1) {
    const ch = [tones.reduce((s, p) => s + (p[0][k] - mean[k]) * p[1], 0), tones.reduce((s, p) => s + (p[0][k] - mean[k]) * p[2], 0)];
    if (best === null || !(best[0] * best[0] + best[1] * best[1] > ch[0] * ch[0] + ch[1] * ch[1])) best = ch;
  }
  let [dx, dy] = best;
  let norm = Math.sqrt(dx * dx + dy * dy);
  if (norm === 0) norm = 1.0;
  dx /= norm;
  dy /= norm;
  const side = (sign) => {
    let wsum = 0.0;
    const acc = [0.0, 0.0, 0.0];
    for (const [c, x, y] of tones) {
      let w = Math.max(0.0, sign * (dx * x + dy * y));
      w = w * w;
      wsum += w;
      for (let k = 0; k < 3; k += 1) acc[k] += w * c[k];
    }
    if (wsum === 0) wsum = 1.0;
    return acc.map((a) => a / wsum);
  };
  const lft = side(-1);
  const rgt = side(1);
  const dl = [0, 1, 2].map((k) => lft[k] - rgt[k]);
  const contrast = unit((Math.sqrt(dl[0] * dl[0] + dl[1] * dl[1] + dl[2] * dl[2]) - 34) / 62);
  return { contrast, mean, sides: [mix3(mean, lft, contrast), mix3(mean, rgt, contrast)] };
}

function beanInks(g, pupil, scale, n) {
  const sw = swatchOf(g, pupil, scale);
  const { mean, sides } = sw;
  const [deep, pale] = luma(sides[0]) < luma(sides[1]) ? [sides[0], sides[1]] : [sides[1], sides[0]];
  const tone = luma(mean) / 255;
  const tiny = unit((64 - n) / 40);
  return { contrast: q4(sw.contrast), inset: q4(0.275 + 0.075 * tiny),
    lower: flatTone(mix3(mean, pale, 0.58), 68 + 177 * tone - 4 * tiny, 79), mean: hex(mean),
    rim: flatTone(mean, 22 + 118 * tone - 10 * tiny, 108),
    upper: flatTone(mix3(mean, deep, 0.38), 31 + 199 * tone - 7 * tiny, 101) };
}

// ── validation helpers ──────────────────────────────────────────────────────────

const isPlainObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

function asciiLower(text) {
  let out = "";
  for (const ch of text) out += ch >= "A" && ch <= "Z" ? String.fromCharCode(ch.charCodeAt(0) + 32) : ch;
  return out;
}

function cpLength(text) {
  let n = 0;
  for (const _ of text) n += 1;
  return n;
}

function cmpCodePoints(a, b) {
  const ai = a[Symbol.iterator]();
  const bi = b[Symbol.iterator]();
  for (;;) {
    const x = ai.next();
    const y = bi.next();
    if (x.done && y.done) return 0;
    if (x.done) return -1;
    if (y.done) return 1;
    const cx = x.value.codePointAt(0);
    const cy = y.value.codePointAt(0);
    if (cx !== cy) return cx < cy ? -1 : 1;
  }
}

// Own, enumerable data properties only: accessors are never invoked.
function get(raw, key, dflt) {
  const d = Object.getOwnPropertyDescriptor(raw, key);
  if (!d) return dflt;
  if (!d.enumerable || !Object.prototype.hasOwnProperty.call(d, "value")) throw new Error(`'${key}': only plain JSON data is accepted`);
  return d.value;
}
const has = (raw, key) => Object.prototype.hasOwnProperty.call(raw, key);

function checkStr(value, field, { limit = STR_LIMIT, allowEmpty = true } = {}) {
  if (typeof value !== "string") throw new Error(`${field}: expected a string`);
  if (cpLength(value) > limit) throw new Error(`${field}: longer than ${limit} chars`);
  if (!allowEmpty && value.length === 0) throw new Error(`${field}: must not be empty`);
  for (let i = 0; i < value.length; i += 1) {
    const c = value.charCodeAt(i);
    if (c < 0x20 || c === 0x7f) throw new Error(`${field}: control characters or lone surrogates are not allowed`);
    if (c >= 0xd800 && c <= 0xdbff) {
      const n = value.charCodeAt(i + 1);
      if (!(n >= 0xdc00 && n <= 0xdfff)) throw new Error(`${field}: control characters or lone surrogates are not allowed`);
      i += 1;
    } else if (c >= 0xdc00 && c <= 0xdfff) {
      throw new Error(`${field}: control characters or lone surrogates are not allowed`);
    }
  }
  if (INJECTION.test(value)) throw new Error(`${field}: script, markup or event-handler content is not allowed`);
  return value;
}

function plain(raw, where) {
  if (!isPlainObject(raw)) throw new Error(`${where}: expected an object`);
  const proto = Object.getPrototypeOf(raw);
  if (proto !== Object.prototype && proto !== null) throw new Error(`${where}: custom prototypes are not accepted`);
  for (const key of Reflect.ownKeys(raw)) {
    if (typeof key !== "string") throw new Error(`${where}: symbol keys are not accepted`);
    get(raw, key, undefined);
  }
}

function rejectForbiddenKeys(raw, where) {
  plain(raw, where);
  for (const key of Object.keys(raw)) {
    const low = asciiLower(key);
    if (FORBIDDEN.has(low)) throw new Error(`${where}: forbidden field '${key}'`);
    if (low.startsWith("on")) throw new Error(`${where}: event-handler style key '${key}' is not allowed`);
  }
}

function rejectUnknown(raw, allowed, where) {
  rejectForbiddenKeys(raw, where);
  const allowedSet = new Set(allowed);
  for (const key of Object.keys(raw)) if (!allowedSet.has(key)) throw new Error(`${where}: unknown field '${key}'`);
}

function fields(raw, where, required, optional = []) {
  if (!isPlainObject(raw)) throw new Error(`${where}: expected an object`);
  rejectUnknown(raw, [...required, ...optional], where);
  const copy = Object.create(null);
  for (const key of Object.keys(raw)) copy[key] = get(raw, key, undefined);
  for (const key of required) if (!has(copy, key)) throw new Error(`${where}: missing ${key}`);
  return copy;
}

function list(raw, where, hi, lo = 1) {
  if (!Array.isArray(raw) || Object.getPrototypeOf(raw) !== Array.prototype || raw.length < lo || raw.length > hi) {
    throw new Error(`${where}: expected an array of length ${lo}..${hi}`);
  }
  if (Reflect.ownKeys(raw).length !== raw.length + 1) throw new Error(`${where}: holes or extra fields in the array`);
  const out = [];
  for (let i = 0; i < raw.length; i += 1) out.push(get(raw, String(i), undefined));
  return out;
}

const num = (raw, key, dflt, lo, hi, where) => numIn(get(raw, key, dflt), `${where}.${key}`, lo, hi);

function sanitize(value, where, depth = 0) {
  if (depth > 12) throw new Error(`${where}: nesting too deep`);
  if (value === null || typeof value === "boolean") return;
  if (typeof value === "number") {
    if (!Number.isFinite(value) || Math.abs(value) > 1e11) throw new Error(`${where}: number must be finite and within +/-1e11`);
    return;
  }
  if (typeof value === "string") {
    checkStr(value, where);
    return;
  }
  if (Array.isArray(value)) {
    if (value.length > 256) throw new Error(`${where}: too many items`);
    for (const v of list(value, where, 256, 0)) sanitize(v, `${where}[]`, depth + 1);
    return;
  }
  if (isPlainObject(value)) {
    rejectForbiddenKeys(value, where);
    for (const k of Object.keys(value)) {
      checkStr(k, `${where} key`, { limit: ID_LIMIT, allowEmpty: false });
      if (RESERVED_IDS.has(k)) throw new Error(`${where}: reserved key '${k}'`);
      sanitize(get(value, k, undefined), `${where}.${k}`, depth + 1);
    }
    return;
  }
  throw new Error(`${where}: unsupported value type ${typeof value}`);
}

function asMapping(obj) {
  if (obj === null || obj === undefined) return null;
  if (typeof obj === "object" && typeof obj.toDict === "function") return obj.toDict();
  if (typeof obj === "object" && typeof obj.to_dict === "function") return obj.to_dict();
  return obj;
}

const hex64 = (v) => (typeof v === "string" && HEX64.test(v) ? v : null);

// ── optical physical state ────────────────────────────────────────────────────

export function validateOpticalState(raw) {
  if (raw === null || raw === undefined) raw = {};
  if (!isPlainObject(raw)) throw new Error("physical_state: expected a mapping");
  const where = "physical_state";
  rejectUnknown(raw, OPTICAL_STATE_KEYS, where);
  const target = get(raw, "target", "iris_disc");
  if (!IRIS_TARGETS.includes(target)) throw new Error(`${where}.target: must be one of ${IRIS_TARGETS.join(", ")}`);
  const theme = get(raw, "theme", "light");
  if (theme !== "light" && theme !== "dark") throw new Error(`${where}.theme: must be 'light' or 'dark'`);
  const viewport = get(raw, "viewport_px", 128);
  if (!Number.isInteger(viewport) || viewport < 16 || viewport > 2048) throw new Error(`${where}.viewport_px: expected an int in [16, 2048]`);
  const eye = get(raw, "eye_index", 0);
  if (eye !== 0 && eye !== 1) throw new Error(`${where}.eye_index: must be 0 or 1`);
  return {
    activity_pulse: q4(num(raw, "activity_pulse", 0.0, 0.0, 1.0, where)),
    ambient_lux: q4(num(raw, "ambient_lux", 0.5, 0.0, 1.0, where)),
    eye_index: eye,
    gaze_dx: q4(num(raw, "gaze_dx", 0.0, -1.0, 1.0, where)),
    gaze_dy: q4(num(raw, "gaze_dy", 0.0, -1.0, 1.0, where)),
    target,
    theme,
    viewport_px: viewport,
  };
}

// ── reference frames: Sim(3) ────────────────────────────────────────────────────

function sim3(raw0, where, xyz) {
  let raw = asMapping(raw0);
  if (raw === null) raw = {};
  if (!isPlainObject(raw)) throw new Error(`${where}: expected a mapping`);
  return {
    rx: q4(num(raw, "rx_deg", 0.0, -36000.0, 36000.0, where)) / 10000,
    ry: q4(num(raw, "ry_deg", 0.0, -36000.0, 36000.0, where)) / 10000,
    rz: q4(num(raw, "rz_deg", 0.0, -36000.0, 36000.0, where)) / 10000,
    s: scaleOf(get(raw, "scale", 1.0), `${where}.scale`),
    x: q4(num(raw, "x", 0.0, -xyz, xyz, where)) / 10000,
    y: q4(num(raw, "y", 0.0, -xyz, xyz, where)) / 10000,
    z: q4(num(raw, "z", 0.0, -xyz, xyz, where)) / 10000,
  };
}

function scaleOf(v, where) {
  const s = q4(numIn(v, where, 0.0, 4.0)) / 10000;
  if (s <= 0) throw new Error(`${where}: must be positive (1e-4 resolution)`);
  return s;
}

const deg = (d) => d * Math.PI / 180;

function matMul(a, b) {
  const out = [];
  for (let i = 0; i < 3; i += 1) {
    const row = [];
    for (let j = 0; j < 3; j += 1) row.push(a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j]);
    out.push(row);
  }
  return out;
}

function sim3Matrix(t) {
  const ax = deg(t.rx);
  const ay = deg(t.ry);
  const az = deg(t.rz);
  const cx = lutCos(ax);
  const sx = lutSin(ax);
  const cy = lutCos(ay);
  const sy = lutSin(ay);
  const cz = lutCos(az);
  const sz = lutSin(az);
  const rx = [[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]];
  const ry = [[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]];
  const rz = [[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]];
  return { r: matMul(matMul(rz, ry), rx), s: t.s, t: [t.x, t.y, t.z] };
}

function apply(m, p) {
  return [0, 1, 2].map((i) => (m.r[i][0] * p[0] + m.r[i][1] * p[1] + m.r[i][2] * p[2]) * m.s + m.t[i]);
}

function compose(parent, child) {
  const out = { r: matMul(parent.r, child.r), s: parent.s * child.s, t: apply(parent, child.t) };
  if (out.s > 64 || out.t.some((v) => Math.abs(v) > 100)) throw new Error("reference frame chain: composed transform out of range");
  return out;
}

const IDENTITY = { r: [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], s: 1.0, t: [0.0, 0.0, 0.0] };

function worldOut(w) {
  return { rotation: w.r.map((row) => row.map(q4)), scale: q4(w.s), translation: w.t.map(q4) };
}

function skeleton(raw0) {
  let raw = asMapping(raw0);
  if (raw === null) return [new Map(), []];
  let optical = [];
  if (isPlainObject(raw)) {
    rejectUnknown(raw, ["frames", "optical_frames"], "skeleton_3d");
    const decl = get(raw, "optical_frames", null);
    if (decl !== null) {
      optical = list(decl, "skeleton_3d.optical_frames", 2, 0).map((n) => checkStr(n, "skeleton_3d.optical_frames[]", { limit: ID_LIMIT, allowEmpty: false }));
      if (new Set(optical).size !== optical.length) throw new Error("skeleton_3d.optical_frames: duplicate frame");
    }
    raw = get(raw, "frames", null);
    if (raw === null) raw = [];
  }
  if (!Array.isArray(raw) || raw.length > 128) throw new Error("skeleton_3d: expected a list of at most 128 frames");
  const local = new Map();
  list(raw, "skeleton_3d", 128, 0).forEach((f0, i) => {
    const where = `skeleton_3d[${i}]`;
    const f = asMapping(f0);
    if (!isPlainObject(f)) throw new Error(`${where}: expected a mapping`);
    rejectUnknown(f, ["name", "parent", ...SIM3_KEYS], where);
    const name = checkStr(get(f, "name", null), `${where}.name`, { limit: ID_LIMIT, allowEmpty: false });
    const parent = get(f, "parent", null);
    if (parent !== null) checkStr(parent, `${where}.parent`, { limit: ID_LIMIT });
    if (local.has(name)) throw new Error(`${where}: duplicate frame '${name}'`);
    local.set(name, { parent: parent || null, ...sim3(f, where, 1.0) });
  });
  const resolved = new Map();
  const resolve = (name, chain) => {
    if (resolved.has(name)) return resolved.get(name);
    if (chain.includes(name)) throw new Error(`skeleton_3d: parent cycle at '${name}'`);
    const node = local.get(name);
    const own = sim3Matrix(node);
    const world = local.has(node.parent) ? compose(resolve(node.parent, [...chain, name]), own) : own;
    resolved.set(name, world);
    return world;
  };
  for (const name of local.keys()) resolve(name, []);
  for (const name of optical) if (!resolved.has(name)) throw new Error(`skeleton_3d.optical_frames: unknown frame '${name}'`);
  return [resolved, optical];
}

export function composeFrameTransforms(skeleton3d, frameName, localTransform = null) {
  const [frames] = skeleton(skeleton3d);
  checkStr(frameName, "frame_name", { limit: ID_LIMIT, allowEmpty: false });
  let lt = asMapping(localTransform);
  if (lt === null) lt = {};
  if (!isPlainObject(lt)) throw new Error("local_transform: expected a mapping");
  rejectUnknown(lt, SIM3_KEYS, "local_transform");
  const local = sim3Matrix(sim3(lt, "local_transform", 2.0));
  const parent = frames.has(frameName) ? frames.get(frameName) : null;
  const world = parent !== null ? compose(parent, local) : local;
  return { convention: { ...CONVENTION }, frame_found: parent !== null, frame_name: frameName, ...worldOut(world) };
}

function matrix2d(w) {
  const r = w.r;
  const s = w.s;
  return [s * r[0][0], -s * r[1][0], -s * r[0][1], s * r[1][1], UNITS * w.t[0], -UNITS * w.t[1]];
}

function mul2d(m, n) {
  return [m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1], m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
    m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5]];
}

function pose2d(x, y, turn, scale) {
  const a = deg(turn);
  const c = lutCos(a);
  const s = lutSin(a);
  return [c * scale, s * scale, -s * scale, c * scale, x, y];
}

// ── digital-asset-v1 open structured geometry (mount-533) ──────────────────────

function offset(words, channel) {
  let t = Math.imul(channel + 1, 0x9e3779b1);
  for (const word of words) {
    t = Math.imul(t ^ word, 0x85ebca6b);
    t ^= t >>> 13;
  }
  t = Math.imul(t, 0xc2b2ae35);
  return ((t ^ (t >>> 16)) >>> 0) / 2147483648 - 1;
}

function point(raw, where) {
  const xy = list(raw, where, 2, 2);
  return [q4(numIn(xy[0], where, -600.0, 600.0)), q4(numIn(xy[1], where, -600.0, 600.0))];
}

function segment(raw, where) {
  const s = fields(raw, where, ["op", "to"], ["c1", "c2"]);
  const has1 = has(s, "c1");
  const has2 = has(s, "c2");
  const end = point(s.to, `${where}.to`);
  if (s.op === "line" && !has1 && !has2) return ["L", ...end];
  if (s.op === "quad" && has1 && !has2) return ["Q", ...point(s.c1, `${where}.c1`), ...end];
  if (s.op === "cubic" && has1 && has2) return ["C", ...point(s.c1, `${where}.c1`), ...point(s.c2, `${where}.c2`), ...end];
  throw new Error(`${where}: op and control points do not match (line | quad + c1 | cubic + c1 + c2)`);
}

function shapeOf(raw, where) {
  const item = fields(raw, where, ["kind", "fill"], ["cx", "cy", "rx", "ry", "start", "segments"]);
  let fill = item.fill;
  if (typeof fill !== "string" || fill.length !== 7 || !FILL.test(fill)) throw new Error(`${where}.fill: expected #RRGGBB`);
  fill = asciiLower(fill);
  if (item.kind === "ellipse") {
    const s = fields(item, where, ["kind", "fill", "cx", "cy", "rx", "ry"]);
    const rx = numIn(s.rx, `${where}.rx`, 0.0, 600.0);
    const ry = numIn(s.ry, `${where}.ry`, 0.0, 600.0);
    if (rx === 0 || ry === 0) throw new Error(`${where}: ellipse radii must be positive`);
    return { cx: q4(numIn(s.cx, `${where}.cx`, -600.0, 600.0)), cy: q4(numIn(s.cy, `${where}.cy`, -600.0, 600.0)), fill, kind: "ellipse", rx: q4(rx), ry: q4(ry) };
  }
  if (item.kind === "bezier") {
    const s = fields(item, where, ["kind", "fill", "start", "segments"]);
    const segs = list(s.segments, `${where}.segments`, 128);
    return { fill, kind: "bezier", path: [["M", ...point(s.start, `${where}.start`)], ...segs.map((v, j) => segment(v, `${where}.segments[${j}]`))] };
  }
  throw new Error(`${where}.kind: only ellipse and bezier are supported`);
}

const AXIS_LIMITS = [[-600.0, 600.0, 60.0], [-600.0, 600.0, 60.0], [0.01, 8.0, 0.5], [-360.0, 360.0, 45.0]];

function layersOf(raw, seed, where) {
  const layers = list(raw, where, 32);
  const words = seed ? seed.match(/.{8}/g).map((v) => parseInt(v, 16)) : null;
  let total = 0;
  return layers.map((entry, i) => {
    const at = `${where}[${i}]`;
    const layer = fields(entry, at, ["z", "shapes"], ["transform", "jitter", "frame_name", "opacity", "eye_targets"]);
    const z = numIn(layer.z, `${at}.z`, -100.0, 200.0);
    const shapes = list(layer.shapes, `${at}.shapes`, 256);
    total += shapes.length;
    if (total > 256) throw new Error(`${where}: at most 256 shapes per asset`);
    const pose = has(layer, "transform") ? fields(layer.transform, `${at}.transform`, [], LAYER_AXES) : Object.create(null);
    const jitter = has(layer, "jitter") ? fields(layer.jitter, `${at}.jitter`, [], LAYER_AXES) : Object.create(null);
    if (Object.keys(jitter).length && words === null) throw new Error(`${at}.jitter: needs the asset's instance_seed`);
    let frame = null;
    if (has(layer, "frame_name")) frame = checkStr(layer.frame_name, `${at}.frame_name`, { limit: ID_LIMIT, allowEmpty: false });
    const vals = AXIS_LIMITS.map(([lo, hi, amp], k) => {
      const name = LAYER_AXES[k];
      const base = has(pose, name) ? numIn(pose[name], `${at}.transform.${name}`, lo, hi) : k === 2 ? 1.0 : 0.0;
      const rng = has(jitter, name) ? numIn(jitter[name], `${at}.jitter.${name}`, 0.0, amp) : 0.0;
      const variation = rng ? rng * offset(words, 4 * i + k) : 0.0;
      const v = k === 2 ? base * (1 + variation) : base + variation;
      return Math.max(lo, Math.min(hi, v));
    });
    const opacity = has(layer, "opacity") ? numIn(layer.opacity, `${at}.opacity`, 0.0, 1.0) : 1.0;
    return { eye_targets: eyeTargetsOf(has(layer, "eye_targets") ? layer.eye_targets : null, `${at}.eye_targets`), frame_name: frame,
      opacity: q4(opacity), pose: vals.map(q4), shapes: shapes.map((s, j) => shapeOf(s, `${at}.shapes[${j}]`)), z: q4(z) };
  });
}

function recipeOf(raw) {
  if (!isPlainObject(raw)) return null;
  const df = get(raw, "derived_from", null);
  const rid = get(raw, "recipe_id", null);
  const ver = get(raw, "recipe_version", null);
  let derived = null;
  if (isPlainObject(df)) {
    const aid = get(df, "asset_id", null);
    derived = { asset_id: typeof aid === "string" ? aid : null, content_hash: hex64(get(df, "content_hash", null)) };
  }
  return {
    derived_from: derived,
    recipe_id: typeof rid === "string" ? rid : null,
    recipe_version: typeof ver === "string" || (Number.isInteger(ver) && Math.abs(ver) < 2 ** 31) ? ver : null,
    spec_hash: hex64(get(raw, "spec_hash", null)),
  };
}

function eyeTargetsOf(raw, where) {
  if (raw === null || raw === undefined) return null;
  const vals = list(raw, where, 2);
  if (vals.some((e) => e !== 0 && e !== 1) || new Set(vals).size !== vals.length) throw new Error(`${where}: expected [0], [1] or [0, 1]`);
  return [...vals].sort((a, b) => a - b);
}

const ASSET_KEYS = ["schema", "asset_id", "creator_pubkey", "owner_pubkey", "instance_seed", "content_hash", "descriptor", "payloads", "mint_sig", "transfer_chain"];
const MOUNT_KEYS = ["asset_id", "frame_name", "transform", "blend_mode", "opacity"];

function mountOf(raw, index, opticalNames) {
  const where = `mounts[${index}]`;
  const entry = fields(asMapping(raw), where, ["asset", "mount"]);
  const asset = fields(asMapping(entry.asset), `${where}.asset`, ["asset_id"], ASSET_KEYS);
  const mount = fields(asMapping(entry.mount), `${where}.mount`, [], MOUNT_KEYS);
  const assetId = asset.asset_id;
  if (typeof assetId !== "string" || !ASSET_ID.test(assetId) || RESERVED_IDS.has(assetId)) {
    throw new Error(`${where}.asset.asset_id: a short name starting with a letter ([A-Za-z][A-Za-z0-9_-], <= 48)`);
  }
  if ((has(asset, "schema") ? asset.schema : "digital-asset-v1") !== "digital-asset-v1") throw new Error(`${where}.asset.schema: expected 'digital-asset-v1'`);
  if ((has(mount, "asset_id") ? mount.asset_id : assetId) !== assetId) throw new Error(`${where}: mount.asset_id does not match asset.asset_id`);
  const seed = has(asset, "instance_seed") ? asset.instance_seed : null;
  if (seed !== null && hex64(seed) === null) throw new Error(`${where}.asset.instance_seed: 64 lowercase hex digits`);
  for (const key of ["creator_pubkey", "owner_pubkey", "content_hash"]) {
    if (has(asset, key) && asset[key] !== null && hex64(asset[key]) === null) throw new Error(`${where}.asset.${key}: 64 lowercase hex digits`);
  }
  for (const key of ["payloads", "transfer_chain", "mint_sig"]) if (has(asset, key)) sanitize(asset[key], `${where}.asset.${key}`);
  const desc = fields(asMapping(has(asset, "descriptor") ? asset.descriptor : {}), `${where}.asset.descriptor`, [], ["layers", "recipe", "eye_targets"]);
  if (has(desc, "recipe")) sanitize(desc.recipe, `${where}.asset.descriptor.recipe`);
  const frame = checkStr(has(mount, "frame_name") ? mount.frame_name : "root", `${where}.mount.frame_name`, { limit: ID_LIMIT, allowEmpty: false });
  const blend = has(mount, "blend_mode") ? mount.blend_mode : "normal";
  if (!BLEND_MODES.includes(blend)) throw new Error(`${where}.mount.blend_mode: must be one of ${BLEND_MODES.join(", ")}`);
  const transform = asMapping(has(mount, "transform") ? mount.transform : {});
  if (!isPlainObject(transform)) throw new Error(`${where}.mount.transform: expected a mapping`);
  rejectUnknown(transform, SIM3_KEYS, `${where}.mount.transform`);
  let eyes = eyeTargetsOf(has(desc, "eye_targets") ? desc.eye_targets : null, `${where}.asset.descriptor.eye_targets`);
  const frameEyes = frame === "iris" ? [0, 1] : frame === "iris.0" || frame === "iris.1" ? [Number(frame.slice(-1))]
    : opticalNames.includes(frame) ? [opticalNames.indexOf(frame)] : null;
  if (eyes === null) eyes = frameEyes;
  else if (frameEyes !== null && !eyes.every((e) => frameEyes.includes(e))) throw new Error(`${where}: eye_targets [${eyes.join(", ")}] do not fit frame '${frame}'`);
  const layers = has(desc, "layers") ? layersOf(desc.layers, seed, `${where}.asset.descriptor.layers`) : [];
  return {
    asset_id: assetId,
    blend_mode: blend,
    content_hash: hex64(has(asset, "content_hash") ? asset.content_hash : null),
    eye_targets: eyes,
    frame_name: frame,
    layers,
    opacity: q4(num(mount, "opacity", 1.0, 0.0, 1.0, `${where}.mount`)),
    optical: eyes !== null,
    owner_pubkey: hex64(has(asset, "owner_pubkey") ? asset.owner_pubkey : null),
    recipe: recipeOf(has(desc, "recipe") ? desc.recipe : null),
    transform: sim3(transform, `${where}.mount.transform`, 2.0),
  };
}

function normalize(state) {
  const raw = asMapping(state);
  const norm = { tier: "neutral_shell", fallback_reason: null, skin_hash: null, seed_hex: null, pubkey_hex: null, genome: null, asset: null,
    frames: new Map(), optical_frames: [], mounts: [], label: null };
  if (raw === null) {
    norm.fallback_reason = "no_state";
    return norm;
  }
  if (!isPlainObject(raw)) throw new Error("state: expected a mapping");
  if (!has(raw, "skin")) {
    rejectUnknown(raw, ["fallback_tier", "label", "seed_hex"], "state");
    const tier = get(raw, "fallback_tier", "neutral_shell");
    if (tier !== "monogram" && tier !== "neutral_shell") throw new Error("state.fallback_tier: must be 'monogram' or 'neutral_shell'");
    const label = get(raw, "label", null);
    if (label !== null) checkStr(label, "state.label", { limit: 64 });
    norm.seed_hex = hex64(get(raw, "seed_hex", null));
    if (tier === "monogram" && (label || norm.seed_hex)) {
      norm.tier = "monogram";
      norm.label = label;
    } else {
      norm.fallback_reason = tier === "neutral_shell" ? "explicit_neutral_shell" : "monogram_without_label";
    }
    return norm;
  }
  rejectUnknown(raw, ["schema", "skin", "mounts"], "state");
  if (get(raw, "schema", SKIN_MOUNT_SCHEMA) !== SKIN_MOUNT_SCHEMA) throw new Error(`state.schema: expected '${SKIN_MOUNT_SCHEMA}'`);
  const skin = asMapping(get(raw, "skin", null));
  if (!isPlainObject(skin)) throw new Error("state.skin: expected a mapping");
  rejectUnknown(skin, ["schema", "pubkey_hex", "seed_hex", "iris_genome", "skeleton_3d", "bound_asset_opt", "witness_ext",
    "skin_hash", "signature_hex"], "state.skin");
  const witness = get(skin, "witness_ext", null);
  if (witness !== null) plain(witness, "state.skin.witness_ext"); // slice A's opaque, signed slot; never projected
  norm.skin_hash = hex64(get(skin, "skin_hash", null));
  norm.seed_hex = hex64(get(skin, "seed_hex", null));
  norm.pubkey_hex = hex64(get(skin, "pubkey_hex", null));
  [norm.frames, norm.optical_frames] = skeleton(get(skin, "skeleton_3d", null));
  const mountsRaw0 = get(raw, "mounts", null);
  const mountsRaw = mountsRaw0 === null ? [] : list(mountsRaw0, "state.mounts", 64, 0);
  const mounts = mountsRaw.map((m, i) => mountOf(m, i, norm.optical_frames));
  if (new Set(mounts.map((m) => m.asset_id)).size !== mounts.length) throw new Error("state.mounts: an asset may be mounted only once");
  norm.mounts = mounts;
  const reasons = [];
  if (get(skin, "iris_genome", null) !== null) norm.genome = genomeOf(get(skin, "iris_genome", null), "state.skin.iris_genome");
  const bound = get(skin, "bound_asset_opt", null);
  if (bound !== null) {
    const medium = boundMedium(bound);
    if (medium) {
      norm.tier = "bound_asset";
      norm.asset = medium;
      return norm;
    }
    reasons.push("bound_asset_unusable");
  }
  if (norm.genome !== null) {
    norm.tier = "procedural_iris";
  } else if (norm.seed_hex) {
    norm.tier = "monogram";
    reasons.push("no_iris_genome");
  } else {
    reasons.push("no_iris_genome_or_seed");
  }
  norm.fallback_reason = reasons.length ? reasons.join(",") : null;
  return norm;
}

function boundMedium(raw) {
  if (!isPlainObject(raw)) throw new Error("skin.bound_asset_opt: expected a mapping");
  rejectForbiddenKeys(raw, "skin.bound_asset_opt");
  for (const name of Object.keys(raw).sort(cmpCodePoints)) {
    const medium = get(raw, name, null);
    if (!isPlainObject(medium)) throw new Error(`skin.bound_asset_opt.${name}: expected a mapping`);
    rejectUnknown(medium, ["mime", "sha256", "uri"], `skin.bound_asset_opt.${name}`);
    const mime = get(medium, "mime", null);
    const sha = hex64(get(medium, "sha256", null));
    const rawUri = get(medium, "uri", null);
    // Missing or null means no uri; anything else must be a string (no truthiness folding: [] and {} differ in Python).
    const uri = rawUri === null ? "" : checkStr(rawUri, `skin.bound_asset_opt.${name}.uri`);
    if (typeof mime === "string" && SAFE_ASSET_MIMES.has(mime) && sha) {
      return { medium: checkStr(name, "skin.bound_asset_opt key", { limit: ID_LIMIT }), mime, sha256: sha, uri: uri && SAFE_URI.test(uri) ? uri : "" };
    }
  }
  return null;
}

// ── projection ──────────────────────────────────────────────────────────────────

function layerMatrix(norm, m, layer) {
  const name = layer.frame_name || m.frame_name;
  const frame = norm.frames.has(name) ? norm.frames.get(name) : null;
  const world = frame !== null ? compose(frame, sim3Matrix(m.transform)) : sim3Matrix(m.transform);
  const [x, y, scale, turn] = layer.pose.map((v) => v / 10000);
  return [mul2d(matrix2d(world), pose2d(x, y, turn, scale)), world.t[2], frame === null];
}

const opacityOf = (m, layer) => q4((m.opacity / 10000) * (layer.opacity / 10000));

function structuralLayers(norm) {
  const out = [];
  for (const m of norm.mounts) {
    if (m.optical) continue;
    m.layers.forEach((layer, i) => {
      if (layer.eye_targets !== null) return;
      const [mat, wz, missing] = layerMatrix(norm, m, layer);
      out.push({ asset_id: m.asset_id, blend_mode: m.blend_mode, frame_missing: missing, kind: "asset", layer_index: i, matrix: mat.map(q4),
        opacity: opacityOf(m, layer), shapes: layer.shapes, z: q4(layer.z / 10000 + UNITS * wz) });
    });
  }
  return out;
}

const cmpStr = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

function opticalLayers(norm, eye) {
  const out = [];
  for (const m of norm.mounts) {
    const w = sim3Matrix(m.transform);
    const r = w.r;
    const s = w.s;
    const base = [s * r[0][0], -s * r[1][0], -s * r[0][1], s * r[1][1], 100 * w.t[0], -100 * w.t[1]];
    m.layers.forEach((layer, i) => {
      const targets = layer.eye_targets !== null ? layer.eye_targets : m.optical ? m.eye_targets : null;
      if (targets === null || !targets.includes(eye)) return;
      const [x, y, scale, turn] = layer.pose.map((v) => v / 10000);
      const mat = mul2d(base, pose2d(x, y, turn, scale));
      out.push({ asset_id: m.asset_id, blend_mode: m.blend_mode, layer_index: i, matrix: mat.map(q4), opacity: opacityOf(m, layer), shapes: layer.shapes,
        z: q4(layer.z / 10000 + 100 * w.t[2]) });
    });
  }
  return out.sort((a, b) => a.z - b.z || cmpStr(a.asset_id, b.asset_id) || a.layer_index - b.layer_index);
}

const pupilScale = (phys) => 1.12 - 0.24 * (phys.ambient_lux / 10000);

function discEye(norm, phys, eye, screen) {
  const v = phys.viewport_px;
  const out = { aperture_px: q4(0.92 * v), eye_index: eye, lod: v < SMALL_BELOW_PX ? "compact" : "full", optical_layers: opticalLayers(norm, eye) };
  const g = norm.genome;
  if (g === null) {
    out.gem = null;
    return out;
  }
  const n = Math.min(v, RASTER_MAX_PX);
  const contour = v < SMALL_BELOW_PX ? CONTOUR_POINTS[0] : CONTOUR_POINTS[1];
  const scale = pupilScale(phys);
  const pupilB = coreRgb(g).map(byte);
  const well = pupilB.map((c) => c / 255);
  const png = pngRgba(n, discRaster(g, n, scale, screen));
  out.gem = {
    contour: Array.from({ length: contour }, (_, k) => q4(Math.min(0.95, radius(g, TAU * k / contour) * scale))),
    lit: screen ? "round_screen" : "none",
    png_base64: base64Of(png),
    png_sha256: sha256Bytes(png),
    pupil: screen ? hex(screenLit(g, pupilB, well, 0.0, 0.0, 0.0, 1.0)) : hex(pupilB),
    raster_px: n,
  };
  return out;
}

function beanEye(norm, phys, eye, halfW) {
  const v = phys.viewport_px;
  const out = { aperture_px: q4(2 * halfW * v / (2 * UNITS)), eye_index: eye, lod: v < SMALL_BELOW_PX ? "compact" : "full",
    optical_layers: opticalLayers(norm, eye) };
  const g = norm.genome;
  if (g === null) {
    out.bean = null;
    return out;
  }
  const inks = beanInks(g, coreRgb(g), pupilScale(phys), v);
  inks.aspect = q4(EYE_HALF_H / halfW);
  out.bean = inks;
  return out;
}

function eyeFrames(norm) {
  const frames = norm.frames;
  if (norm.optical_frames.length) return norm.optical_frames.map((name, i) => [i, name, frames.get(name)]);
  const named = ["iris.0", "iris.1"].filter((n) => frames.has(n));
  if (named.length) return named.map((n) => [Number(n[n.length - 1]), n, frames.get(n)]);
  if (frames.has("iris")) return [[0, "iris", frames.get("iris")]];
  return [0, 1].map((i) => [i, `iris.${i}`, { r: IDENTITY.r, s: 1.0, t: [(2 * i - 1) * EYE_GAP_X, 0.0, 0.0] }]);
}

function projected(norm, phys) {
  const layers = structuralLayers(norm);
  const halfW = phys.viewport_px < SMALL_BELOW_PX ? EYE_HALF_W_SMALL : EYE_HALF_W;
  const eyes = [];
  for (const [eye, name, world] of eyeFrames(norm)) {
    const mat = mul2d(matrix2d(world), [halfW, 0.0, 0.0, halfW, 0.0, 0.0]);
    layers.push({ eye_index: eye, frame_name: name, kind: "eye", layer_index: eye, matrix: mat.map(q4), scale: q4(world.s),
      z: q4(EYE_Z + UNITS * world.t[2]) });
    eyes.push(beanEye(norm, phys, eye, halfW));
  }
  layers.sort((a, b) => a.z - b.z || cmpStr(a.asset_id || "", b.asset_id || "") || a.layer_index - b.layer_index);
  eyes.sort((a, b) => a.eye_index - b.eye_index);
  return [layers, eyes];
}

function scene3d(norm, eyes) {
  const frames = [...norm.frames.keys()].sort(cmpCodePoints).map((name) => ({ name, ...worldOut(norm.frames.get(name)) }));
  const mounts = [...norm.mounts].sort((a, b) => cmpStr(a.asset_id, b.asset_id)).map((m) => {
    const frame = norm.frames.has(m.frame_name) ? norm.frames.get(m.frame_name) : null;
    const world = frame !== null ? compose(frame, sim3Matrix(m.transform)) : sim3Matrix(m.transform);
    const layers = m.layers.map((layer, i) => {
      const [mat, wz, missing] = layerMatrix(norm, m, layer);
      return { eye_targets: layer.eye_targets, frame_missing: missing, layer_index: i, matrix: mat.map(q4), opacity: layer.opacity, pose: layer.pose,
        shapes: layer.shapes, z: q4(layer.z / 10000 + UNITS * wz) };
    });
    return { asset_id: m.asset_id, blend_mode: m.blend_mode, eye_targets: m.eye_targets, frame_missing: frame === null, frame_name: m.frame_name,
      layers, opacity: m.opacity, world: worldOut(world) };
  });
  const g = norm.genome;
  const materials = [];
  for (const e of eyes) {
    const gem = e.gem;
    if (!gem) continue;
    materials.push({ clearcoat: Q, eye_index: e.eye_index, ior: 13760, iris_png_sha256: gem.png_sha256, metallic: 0, pupil_color: gem.pupil,
      pupil_contour: gem.contour, roughness: 1500,
      sample: { curl: q6(g.curl), drift: q6(g.drift), phase: q6(g.phase), s: q6(g.s), salt: g.salt, turn: q6(g.turn), u: q6(g.u), v: q6(g.v) } });
  }
  return { atlas_id: ATLAS_ID, atlas_spec_sha256: ATLAS_SPEC_SHA256, convention: { ...CONVENTION }, field_id: FIELD_ID, frames,
    iris_materials: materials, mounts, trig_lut_sha256: TRIG_LUT_SHA256 };
}

function frameWithoutHash(norm, phys) {
  const target = phys.target;
  const v = phys.viewport_px;
  let layers = [];
  let eyes;
  if (target === "projected_2d") [layers, eyes] = projected(norm, phys);
  else if (target === "descriptor_3d") eyes = [0, 1].map((e) => discEye(norm, phys, e, false));
  else eyes = [discEye(norm, phys, phys.eye_index, target === "hardware_round_oled")];
  return {
    asset: norm.asset,
    eyes,
    fallback_reason: norm.fallback_reason,
    genome: norm.genome === null ? null : genomeOut(norm.genome),
    identity: { pubkey_hex: norm.pubkey_hex, seed_hex: norm.seed_hex, skin_hash: norm.skin_hash },
    label: norm.label,
    layers,
    lod: eyes.some((e) => e.lod === "compact") ? "compact" : "full",
    physical: { ...phys },
    scene_3d: target === "descriptor_3d" ? scene3d(norm, eyes) : null,
    schema: IRIS_PROJECTION_SCHEMA,
    target,
    theme: phys.theme,
    tier: norm.tier,
    viewport_px: v,
  };
}

function hashFrame(frame) {
  const body = {};
  for (const [k, v] of Object.entries(frame)) if (k !== "projection_hash") body[k] = v;
  return sha256Hex(canonicalJson(body));
}

export function projectIrisEmbodiment(state, physicalState = null) {
  const norm = normalize(state);
  const phys = validateOpticalState(physicalState);
  const frame = frameWithoutHash(norm, phys);
  frame.projection_hash = hashFrame(frame);
  return frame;
}

// ── SVG ─────────────────────────────────────────────────────────────────────────

function floorDiv(a, b) {
  let q = Math.trunc(a / b);
  while (q * b > a) q -= 1;
  while ((q + 1) * b <= a) q += 1;
  return q;
}

function fmtQ(q) {
  const sign = q < 0 ? "-" : "";
  const a = q < 0 ? -q : q;
  const whole = floorDiv(a, Q);
  const frac = a - whole * Q;
  if (frac === 0) return `${sign}${whole}`;
  return `${sign}${whole}.${String(frac).padStart(4, "0")}`.replace(/0+$/, "");
}

function xml(text) {
  return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

const BLEND_CSS = { normal: "normal", tint: "color", screen: "screen", multiply: "multiply", overlay: "overlay", replace: "normal" };

function shapeSvg(s) {
  if (s.kind === "ellipse") return `<ellipse cx="${fmtQ(s.cx)}" cy="${fmtQ(s.cy)}" rx="${fmtQ(s.rx)}" ry="${fmtQ(s.ry)}" fill="${s.fill}"/>`;
  const d = s.path.map((cmd) => cmd[0] + cmd.slice(1).map(fmtQ).join(" ")).join("");
  return `<path d="${d}Z" fill="${s.fill}"/>`;
}

function groupSvg(layer) {
  const mat = layer.matrix.map(fmtQ).join(" ");
  const blend = BLEND_CSS[layer.blend_mode];
  const op = layer.blend_mode === "replace" ? Q : layer.opacity;
  const style = blend !== "normal" ? ` style="mix-blend-mode:${blend}"` : "";
  const opacity = op !== Q ? ` opacity="${fmtQ(op)}"` : "";
  return `<g transform="matrix(${mat})" stroke="none"${opacity}${style}>` + layer.shapes.map(shapeSvg).join("") + "</g>";
}

function poly(points) {
  const out = [];
  for (let i = 0; i < points.length; i += 2) out.push(`${fmtQ(points[i])} ${fmtQ(points[i + 1])}`);
  return "M" + out.join("L") + "Z";
}

function polarPt(rQ, t) {
  const r = rQ / 10000;
  return [q4(r * lutCos(t)), q4(r * lutSin(t))];
}

function discSvg(eye) {
  const gem = eye.gem;
  const parts = [`<image href="data:image/png;base64,${gem.png_base64}" x="-1" y="-1" width="2" height="2" preserveAspectRatio="none"/>`];
  for (const layer of eye.optical_layers) parts.push(`<g transform="scale(0.01)">${groupSvg(layer)}</g>`);
  const n = gem.contour.length;
  const pts = [];
  for (let k = 0; k < n; k += 1) pts.push(...polarPt(gem.contour[k], TAU * k / n));
  parts.push(`<path d="${poly(pts)}" fill="${gem.pupil}"/>`);
  return `<g data-eye="${eye.eye_index}">` + parts.join("") + "</g>";
}

function beanSvg(eye, gid) {
  const b = eye.bean;
  const h = b.aspect;
  const t = b.inset;
  const rect = (tq) => `<rect x="${fmtQ(tq - Q)}" y="${fmtQ(tq - h)}" width="${fmtQ(2 * Q - 2 * tq)}" height="${fmtQ(2 * h - 2 * tq)}" rx="${fmtQ(Q - tq)}"`;
  const line = q4(h * 0.18 / 10000);
  const hs = fmtQ(h);
  let art = `<path d="M-1 ${fmtQ(-h)}H1V${hs}H-1Z" fill="${b.upper}"/>`
    + `<path d="M-1 ${fmtQ(line)}Q-0.52 ${fmtQ(line - 900)} 0 ${fmtQ(line)}T1 ${fmtQ(line)}V${hs}H-1Z" fill="${b.lower}"/>`;
  for (const layer of eye.optical_layers) art += `<g transform="scale(1 ${hs})"><g transform="scale(0.01)">${groupSvg(layer)}</g></g>`;
  return `<defs><clipPath id="${gid}c">${rect(t)}/></clipPath></defs>${rect(0)} fill="${b.rim}"/>`
    + `<g clip-path="url(#${gid}c)">${art}</g>`;
}

function fallbackSvg(frame) {
  const theme = frame.theme;
  const tier = frame.tier;
  if (tier === "bound_asset" && frame.asset.uri) {
    return `<image href="${xml(frame.asset.uri)}" x="-1" y="-1" width="2" height="2" preserveAspectRatio="xMidYMid meet"/>`;
  }
  if (tier === "monogram") {
    const seed = frame.identity.seed_hex || "";
    let label = frame.label || seed.slice(0, 2);
    label = Array.from(label).slice(0, 2).join("");
    const rgb = seed ? sampleNaturalAtlasRgb(parseInt(seed.slice(0, 4), 16) / 65536, 0.5) : [86, 157, 245];
    const text = label
      ? `<text x="0" y="0" text-anchor="middle" dominant-baseline="central" font-family="system-ui, sans-serif" ` +
        `font-size="0.8" font-weight="600" fill="${THEME_BG[theme]}">${xml(label)}</text>`
      : "";
    return `<circle cx="0" cy="0" r="0.92" fill="${hex(rgb)}"/>` + text;
  }
  return `<circle cx="0" cy="0" r="0.92" fill="${THEME_SHELL[theme]}"/>`;
}

function oledSvg(frame, eye, gid) {
  const phys = frame.physical;
  const full = frame.lod === "full";
  const gx = q4(0.16 * phys.gaze_dx / 10000);
  const gy = q4(-0.16 * phys.gaze_dy / 10000);
  let defs =
    `<linearGradient id="${gid}b" x1="-0.58" y1="-0.78" x2="0.49" y2="0.88" gradientUnits="userSpaceOnUse">` +
    '<stop offset="0" stop-color="#636777"/><stop offset="0.14" stop-color="#12161c"/><stop offset="0.45" stop-color="#020207"/>' +
    '<stop offset="0.86" stop-color="#151724"/><stop offset="1" stop-color="#4b5261"/></linearGradient>' +
    `<radialGradient id="${gid}h" cx="0" cy="0" r="0.97" fx="0" fy="0" gradientUnits="userSpaceOnUse">` +
    '<stop offset="0.8454" stop-color="#010109" stop-opacity="0"/><stop offset="0.9536" stop-color="#01020a" stop-opacity="0.5412"/>' +
    '<stop offset="1" stop-color="#030306" stop-opacity="0.9804"/></radialGradient>' +
    `<clipPath id="${gid}k"><circle cx="0" cy="0" r="0.962"/></clipPath>`;
  const body = eye.gem !== null ? discSvg(eye) : fallbackSvg(frame);
  let art =
    `<circle cx="0" cy="0" r="0.998" fill="url(#${gid}b)"/><circle cx="0" cy="0" r="0.982" fill="#020206"/>` +
    `<g clip-path="url(#${gid}k)"><g transform="translate(${fmtQ(gx)} ${fmtQ(gy)}) scale(0.915)">${body}</g>` +
    `<circle cx="0" cy="0" r="0.97" fill="url(#${gid}h)"/>`;
  if (full) {
    defs +=
      `<linearGradient id="${gid}y" x1="-0.34" y1="-0.94" x2="-0.12" y2="-0.54" gradientUnits="userSpaceOnUse">` +
      '<stop offset="0" stop-color="#effbff" stop-opacity="0.349"/><stop offset="0.28" stop-color="#e3f4ff" stop-opacity="0.1529"/>' +
      '<stop offset="1" stop-color="#e3f4ff" stop-opacity="0"/></linearGradient>';
    art +=
      `<path d="M-0.97 -0.15Q-0.32 -0.93 0.9 -0.47V-1H-0.97Z" fill="url(#${gid}y)"/>` +
      '<path d="M-0.8657 -0.3342A0.928 0.928 0 0 1 0.443 -0.8155" fill="none" stroke="#f3f9ff" stroke-opacity="0.64" stroke-width="0.009"/>';
  }
  return `<defs>${defs}</defs>` + art + "</g>";
}

export function renderIrisSvg(frame) {
  const v = frame.viewport_px;
  const theme = frame.theme;
  const gid = "ig" + frame.projection_hash.slice(0, 12);
  const half = fmtQ(v * 5000);
  const head =
    `<svg xmlns="http://www.w3.org/2000/svg" width="${v}" height="${v}" viewBox="0 0 ${v} ${v}" ` +
    `data-projection="${frame.projection_hash}" data-target="${frame.target}">` +
    `<rect width="${v}" height="${v}" fill="${THEME_BG[theme]}"/>`;
  const target = frame.target;
  let inner;
  if (target === "projected_2d") {
    const eyes = new Map(frame.eyes.map((e) => [e.eye_index, e]));
    const parts = frame.layers.map((layer) => {
      if (layer.kind === "eye") {
        const eye = eyes.get(layer.eye_index);
        const mat = layer.matrix.map(fmtQ).join(" ");
        const body = eye.bean !== null ? beanSvg(eye, `${gid}e${layer.eye_index}`) : fallbackSvg(frame);
        return `<g transform="matrix(${mat})">${body}</g>`;
      }
      return groupSvg(layer);
    });
    const unitS = fmtQ(q4(v / (2 * UNITS)));
    inner = `<g transform="translate(${half} ${half}) scale(${unitS})">` + parts.join("") + "</g>";
  } else {
    const unitS = fmtQ(v * 4600);
    const eye = frame.eyes[0];
    let body;
    if (target === "hardware_round_oled") body = oledSvg(frame, eye, gid);
    else body = eye.gem !== null ? discSvg(eye) : fallbackSvg(frame);
    inner = `<g transform="translate(${half} ${half}) scale(${unitS})">${body}</g>`;
  }
  return head + inner + "</svg>";
}

// ── hit test and self-observation ─────────────────────────────────────────────

function inside(pts, x, y) {
  let inn = false;
  const n = pts.length;
  for (let i = 0; i < n; i += 1) {
    const [x1, y1] = pts[i];
    const [x2, y2] = pts[(i + 1) % n];
    if (y1 > y !== y2 > y && x < x1 + (y - y1) * (x2 - x1) / (y2 - y1)) inn = !inn;
  }
  return inn;
}

function bezAt(c, t) {
  const u = 1 - t;
  if (c.length === 3) return u * u * c[0] + 2 * u * t * c[1] + t * t * c[2];
  return u * u * u * c[0] + 3 * u * u * t * c[1] + 3 * u * t * t * c[2] + t * t * t * c[3];
}

// Parameters in (0, 1) where the curve's y turns, so the pieces between them are monotone in y.
function bezYTurns(ys) {
  let roots;
  if (ys.length === 3) {
    const den = ys[0] - 2 * ys[1] + ys[2];
    roots = den === 0 ? [] : [(ys[0] - ys[1]) / den];
  } else {
    const a = -ys[0] + 3 * ys[1] - 3 * ys[2] + ys[3];
    const b = 2 * (ys[0] - 2 * ys[1] + ys[2]);
    const c = ys[1] - ys[0];
    if (a === 0) roots = b === 0 ? [] : [-c / b];
    else {
      const disc = b * b - 4 * a * c;
      roots = disc < 0 ? [] : [(-b - Math.sqrt(disc)) / (2 * a), (-b + Math.sqrt(disc)) / (2 * a)];
    }
  }
  return [...new Set(roots.filter((r) => r > 0 && r < 1))].sort((p, q) => p - q);
}

// Crossings of the ray from (x, y) toward +x with the true curve (not a polyline), same half-open rule as lines.
function curveCrossings(xs, ys, x, y) {
  const ts = [0, ...bezYTurns(ys), 1];
  let count = 0;
  for (let i = 0; i < ts.length - 1; i += 1) {
    let lo = ts[i];
    let hi = ts[i + 1];
    const above = bezAt(ys, lo) > y;
    if (above === (bezAt(ys, hi) > y)) continue;
    for (let k = 0; k < 60; k += 1) { // bisection: only +, *, / on floats, so Python and Node agree bit for bit
      const mid = (lo + hi) / 2;
      if ((bezAt(ys, mid) > y) === above) lo = mid;
      else hi = mid;
    }
    if (x < bezAt(xs, (lo + hi) / 2)) count += 1;
  }
  return count;
}

// Even-odd fill of a closed path with exact quadratic and cubic segments, as the SVG renders it.
function pathHit(path, x, y) {
  let count = 0;
  let sx = 0, sy = 0, cx = 0, cy = 0;
  for (const cmd of [...path, ["Z"]]) {
    const nums = cmd.slice(1).map((v) => v / 10000);
    if ((cmd[0] === "M" || cmd[0] === "Z") && (cx !== sx || cy !== sy)) {
      if ((cy > y) !== (sy > y) && x < cx + (y - cy) * (sx - cx) / (sy - cy)) count += 1;
    }
    if (cmd[0] === "M") {
      sx = cx = nums[0];
      sy = cy = nums[1];
    } else if (cmd[0] === "L") {
      if ((cy > y) !== (nums[1] > y) && x < cx + (y - cy) * (nums[0] - cx) / (nums[1] - cy)) count += 1;
      cx = nums[0];
      cy = nums[1];
    } else if (cmd[0] === "Q" || cmd[0] === "C") {
      const xs = [cx, ...nums.filter((_, i) => i % 2 === 0)];
      const ys = [cy, ...nums.filter((_, i) => i % 2 === 1)];
      count += curveCrossings(xs, ys, x, y);
      cx = xs[xs.length - 1];
      cy = ys[ys.length - 1];
    }
  }
  return count % 2 === 1;
}

function shapeHit(s, x, y) {
  if (s.kind === "ellipse") {
    const dx = (x - s.cx / 10000) / (s.rx / 10000);
    const dy = (y - s.cy / 10000) / (s.ry / 10000);
    return dx * dx + dy * dy <= 1;
  }
  return pathHit(s.path, x, y);
}

function local(mat, x, y) {
  const [a, b, c, d, e, f] = mat.map((v) => v / 10000);
  const det = a * d - b * c;
  if (det === 0) return null;
  const px = x - e;
  const py = y - f;
  return [(d * px - c * py) / det, (a * py - b * px) / det];
}

function layerHit(layer, x, y) {
  const p = local(layer.matrix, x, y);
  return p !== null && layer.shapes.some((s) => shapeHit(s, p[0], p[1]));
}

function contourPts(gem) {
  const n = gem.contour.length;
  const out = [];
  for (let k = 0; k < n; k += 1) {
    const [px, py] = polarPt(gem.contour[k], TAU * k / n);
    out.push([px / 10000, py / 10000]);
  }
  return out;
}

const hit = (part, { assetId = null, eyeIndex = null, layerIndex = null } = {}) => ({ asset_id: assetId, eye_index: eyeIndex, layer_index: layerIndex, part });

// Inside the bean capsule of half-height h shrunk by insetQ (q4): the same shape as beanSvg's rect(t).
function inCapsule(ex, ey, h, insetQ) {
  const r = 1 - insetQ / 10000;
  const yy = Math.abs(ey) - (h - 1);
  return Math.abs(ex) <= r && (yy <= 0 || ex * ex + yy * yy <= r * r);
}

export function hitTestIrisProjection(frame, x, y) {
  if (typeof x !== "number" || typeof y !== "number" || !(x >= -1.0 && x <= 1.0 && y >= -1.0 && y <= 1.0)) {
    throw new Error("hit test point must be numbers in [-1, 1]");
  }
  const xq = q4(x) / 10000;
  const yq = -q4(y) / 10000;
  if (frame.target === "projected_2d") {
    const px = xq * UNITS;
    const py = yq * UNITS;
    const eyes = new Map(frame.eyes.map((e) => [e.eye_index, e]));
    for (let i = frame.layers.length - 1; i >= 0; i -= 1) {
      const layer = frame.layers[i];
      if (layer.kind !== "eye") {
        if (layerHit(layer, px, py)) return hit("asset", { assetId: layer.asset_id, layerIndex: layer.layer_index });
        continue;
      }
      const eye = eyes.get(layer.eye_index);
      const p = local(layer.matrix, px, py);
      if (p === null || eye.bean === null) continue;
      const [ex, ey] = p;
      const h = eye.bean.aspect / 10000;
      if (inCapsule(ex, ey, h, 0)) {
        // Lens layers are drawn clipped to the inset capsule (beanSvg), so only points inside it can reach them.
        const lensReach = inCapsule(ex, ey, h, eye.bean.inset);
        for (let j = lensReach ? eye.optical_layers.length - 1 : -1; j >= 0; j -= 1) {
          const ol = eye.optical_layers[j];
          if (layerHit(ol, ex * 100, ey * 100 / h)) return hit("optical_asset", { assetId: ol.asset_id, eyeIndex: eye.eye_index, layerIndex: ol.layer_index });
        }
        return hit("eye", { eyeIndex: eye.eye_index });
      }
    }
    return null;
  }
  const eye = frame.eyes[0];
  let ux = xq / 0.92;
  let uy = yq / 0.92;
  if (frame.target === "hardware_round_oled") {
    const phys = frame.physical;
    if (ux * ux + uy * uy > 0.962 * 0.962) return ux * ux + uy * uy <= 0.998 * 0.998 ? hit("bezel", { eyeIndex: eye.eye_index }) : null;
    ux = (ux - q4(0.16 * phys.gaze_dx / 10000) / 10000) / 0.915;
    uy = (uy - q4(-0.16 * phys.gaze_dy / 10000) / 10000) / 0.915;
  }
  if (ux * ux + uy * uy > 1) return null;
  if (eye.gem === null || eye.gem === undefined) return hit("shell", { eyeIndex: eye.eye_index });
  for (let j = eye.optical_layers.length - 1; j >= 0; j -= 1) {
    const ol = eye.optical_layers[j];
    if (layerHit(ol, ux * 100, uy * 100)) return hit("optical_asset", { assetId: ol.asset_id, eyeIndex: eye.eye_index, layerIndex: ol.layer_index });
  }
  return hit(inside(contourPts(eye.gem), ux, uy) ? "pupil" : "iris", { eyeIndex: eye.eye_index });
}

function lensEyes(m) {
  const eyes = new Set(m.optical ? m.eye_targets || [] : []);
  for (const layer of m.layers) for (const e of layer.eye_targets || []) eyes.add(e);
  return [...eyes].sort((a, b) => a - b);
}

export function buildIrisSelfObservation(state, physicalState = null, recentEvents = []) {
  const norm = normalize(state);
  const phys = validateOpticalState(physicalState);
  const frame = frameWithoutHash(norm, phys);
  frame.projection_hash = hashFrame(frame);
  const events = Array.from(recentEvents, (e) => validatePhysicalEvent(e)).slice(-RECENT_INTERACTIONS_MAX);
  const interactions = events.map((ev) => ({ hit: hitTestIrisProjection(frame, ev.x, ev.y), kind: ev.kind, timestamp: q4(ev.timestamp), x: q4(ev.x), y: q4(ev.y) }));
  const mounts = [...norm.mounts].sort((a, b) => cmpStr(a.asset_id, b.asset_id)).map((m) => ({
    asset_id: m.asset_id, blend_mode: m.blend_mode, content_hash: m.content_hash, eye_targets: m.eye_targets, frame_name: m.frame_name,
    layer_count: m.layers.length, lens_eyes: lensEyes(m), opacity: m.opacity, optical: m.optical, owner_pubkey: m.owner_pubkey, recipe: m.recipe,
  }));
  const worn = [...new Set(mounts.flatMap((m) => m.lens_eyes))].sort((a, b) => a - b);
  return {
    eyes: frame.eyes.map((e) => ({ aperture_px: e.aperture_px, eye_index: e.eye_index, lod: e.lod })),
    iris_genome: frame.genome,
    lens_eyes: worn,
    mounts,
    physical_state: { ...phys },
    projection_hash: frame.projection_hash,
    recent_interactions: interactions,
    schema: IRIS_SELF_OBS_SCHEMA,
    skin_hash: norm.skin_hash,
    tier: norm.tier,
  };
}
