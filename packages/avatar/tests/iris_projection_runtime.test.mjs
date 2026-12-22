import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { inflateSync } from "node:zlib";

import {
  ATLAS_ID,
  ATLAS_SPEC,
  ATLAS_SPEC_SHA256,
  IRIS_SELF_OBS_SCHEMA,
  IRIS_TARGETS,
  TRIG_LUT_SHA256,
  atlasSpecSha256,
  buildIrisSelfObservation,
  composeFrameTransforms,
  evalIrisSample,
  hitTestIrisProjection,
  lutSin,
  projectIrisEmbodiment,
  renderIrisSvg,
  sampleNaturalAtlasRgb,
  trigLutSha256,
} from "../runtime/iris_projection_runtime.mjs";
import { canonicalJson } from "../runtime/embodiment_runtime.mjs";

// Fixtures mirror tests/test_iris_projection.py; GOLDEN hashes were produced by the Python implementation
// (harness_avatar/iris_projection.py), so these assertions pin cross-language parity even when only Node runs.
const GENOMES = [{"tilt": -0.09135498046875, "core": 0.28625475311279297, "aspect": 0.9746546041871488, "lift": 0.00403699309850088, "slant": 0.00022681116274439147, "inward": 0.015010419495860308, "outward": 0.006474066191504238, "neck": 2.686859130859375, "lip": 6.19378662109375, "foot": 4.7555908203125, "a3": 1.3478418066556428, "b3": 0.0035077887548306225, "a4": 2.66188809907818, "b4": 0.005548380187778913, "a5": 0.8686645580398658, "b5": 0.003672421761164247, "a6": 1.0129546259003588, "b6": 0.008846684791432568, "warp": -0.08414985656738282, "edge": 0.7676172637939453, "longitude": 0.7702178955078125, "v": 0.946136474609375, "turn": 3.517034451424804, "span": 0.04408633422851563, "phase": 1.3477938697560214, "curl": -0.025960693359375002, "haze": 0.5648956298828125, "grain": 0.5752716064453125, "cut": 0.3140716552734375, "mist": 0.15185546875, "mineral": 0.3992156982421875, "growth": 0.702850341796875, "stain": 0.986114501953125, "salt": 1819550564, "bloom": 0.13824462890625, "rare": false, "heart": false, "label": "圆椭圆", "m": 0.03849527573058902, "u": 0.7702178955078125, "s": 0.04408637282909386, "drift": 6.344694789631102e-07}, {"tilt": -0.04202880859375, "core": 0.3031901779174805, "aspect": 0.9312115098024869, "lift": 0.025287840093736087, "slant": -0.008118405517117856, "inward": 0.1091785355673442, "outward": 0.05407028501445281, "neck": 1.552301025390625, "lip": 9.01715087890625, "foot": 2.3533935546875, "a3": 2.3163589266069398, "b3": 0.0030858275935482264, "a4": 1.1270444469993535, "b4": 0.004981208400615763, "a5": 3.950431960902119, "b5": 0.0031492143659350305, "a6": 3.3775860104260746, "b6": 0.0057042203063000715, "warp": 0.04601127624511719, "edge": 1.0012187957763672, "longitude": 0.94537353515625, "v": 0.107513427734375, "turn": 4.959743382431249, "span": 0.042381561279296875, "phase": 2.316310989707318, "curl": -0.10901519775390625, "haze": 0.029754638671875, "grain": 0.20184326171875, "cut": 0.81109619140625, "mist": 0.9269561767578125, "mineral": 0.75213623046875, "growth": 0.2301177978515625, "stain": 0.2354278564453125, "salt": 770416884, "bloom": 0.62872314453125, "rare": false, "heart": false, "label": "圆椭圆", "m": 0.08698070081174464, "u": 0.94537353515625, "s": 0.042381976524880294, "drift": 7.099846905089343e-06}, {"tilt": -0.01032958984375, "core": 0.31805330657958986, "aspect": 1.0168692119959246, "lift": 0.004593259615438702, "slant": 0.0008867928173798872, "inward": 0.012814207957401269, "outward": 0.007492113467519261, "neck": 1.586541748046875, "lip": 5.48638916015625, "foot": 2.2188720703125, "a3": 2.9387716312915386, "b3": 0.0037877557532765165, "a4": 1.0983781810257405, "b4": 0.005335838219766812, "a5": 4.230383454691248, "b5": 0.004043940394982464, "a6": 5.452870268836861, "b6": 0.006082563458982372, "warp": -0.09252845764160156, "edge": 0.821906509399414, "longitude": 0.0976409912109375, "v": 0.7869110107421875, "turn": 2.6615525407808303, "span": 0.046769317626953126, "phase": 2.9387236943919173, "curl": -0.11056640625000001, "haze": 0.7882080078125, "grain": 0.9733734130859375, "cut": 0.4295806884765625, "mist": 0.504730224609375, "mineral": 0.310791015625, "growth": 0.244384765625, "stain": 0.193389892578125, "salt": 750824540, "bloom": 0.67327880859375, "rare": false, "heart": false, "label": "圆椭圆", "m": 0.03528585141225361, "u": 0.0976409912109375, "s": 0.046769345640356855, "drift": 4.340360079730414e-07}, {"tilt": 0.07791259765625, "core": 0.323102897644043, "aspect": 0.952823316315784, "lift": 0.003755227540861901, "slant": -0.0010751214554943682, "inward": 0.01691557651388268, "outward": 0.008076055621305492, "neck": 3.246649169921875, "lip": 7.09613037109375, "foot": 2.2729736328125, "a3": 4.6714029312083705, "b3": 0.0033737791321133623, "a4": 5.251727038025357, "b4": 0.00553869201598147, "a5": 1.6972059310965977, "b5": 0.0030509086823904703, "a6": 6.1579261884687995, "b6": 0.0058140070032583, "warp": -0.0018134307861328125, "edge": 0.965855484008789, "longitude": 0.485107421875, "v": 0.4609832763671875, "turn": 2.9137965065887754, "span": 0.023341934204101564, "phase": 4.671354994308749, "curl": 0.11418243408203126, "haze": 0.1454315185546875, "grain": 0.3574981689453125, "cut": 0.7358551025390625, "mist": 0.643096923828125, "mineral": 0.5120086669921875, "growth": 0.93609619140625, "stain": 0.210296630859375, "salt": 3589883174, "bloom": 0.270111083984375, "rare": false, "heart": false, "label": "圆椭圆", "m": 0.03162829223975202, "u": 0.485107421875, "s": 0.04736295318096024, "drift": 0.7457194994328572}, {"tilt": -0.11779052734375, "core": 0.32314203643798833, "aspect": 1.1874148059994192, "lift": 0.2733001003332188, "slant": -0.06786905862416366, "inward": 1.346058301972937, "outward": 0.42397980815869213, "neck": 3.165826416015625, "lip": 8.01995849609375, "foot": 2.1255126953125, "a3": 0.8287810575548391, "b3": 0.0036588232692287134, "a4": 4.466137127029423, "b4": 0.0036514625437855763, "a5": 3.4980035022750977, "b5": 0.0034061468349248086, "a6": 6.163390995025642, "b6": 0.006127414160819674, "warp": 0.08877113342285156, "edge": 0.7559131622314453, "longitude": 0.9271697998046875, "v": 0.8818511962890625, "turn": 0.7709212197117775, "span": 0.031074905395507814, "phase": 0.8287331206552176, "curl": 0.07167205810546876, "haze": 0.1475372314453125, "grain": 0.9064483642578125, "cut": 0.2891693115234375, "mist": 0.363433837890625, "mineral": 0.6274871826171875, "growth": 0.9024200439453125, "stain": 0.164215087890625, "salt": 3052899973, "bloom": 0.5567169189453125, "rare": true, "heart": true, "label": "爱心", "m": 0.949190488072191, "u": 0.9271697998046875, "s": 0.03107492736825923, "drift": 5.123839777792072e-07}, {"tilt": -0.08808837890625, "core": 0.32173166656494145, "aspect": 1.1231138776522192, "lift": 0.2673841972255772, "slant": 0.05701323663140705, "inward": 1.1765593709531517, "outward": 0.43943221423920653, "neck": 2.103924560546875, "lip": 9.93853759765625, "foot": 3.7511474609375, "a3": 1.4119813783491113, "b3": 0.003875755846122261, "a4": 4.5244283969690775, "b4": 0.004463530177145682, "a5": 5.39064817312825, "b5": 0.004897536783224819, "a6": 5.966466211380823, "b6": 0.004764177968743661, "warp": 0.09463615417480468, "edge": 0.7515384674072265, "longitude": 0.57318115234375, "v": 0.7485198974609375, "turn": 5.6730444487980725, "span": 0.04301351928710938, "phase": 1.4119334414494897, "curl": 0.07482635498046876, "haze": 0.8431549072265625, "grain": 0.5177001953125, "cut": 0.2798614501953125, "mist": 0.631927490234375, "mineral": 0.8673095703125, "growth": 0.4599609375, "stain": 0.6722259521484375, "salt": 3092765602, "bloom": 0.857940673828125, "rare": true, "heart": true, "label": "爱心", "m": 0.6997589134185347, "u": 0.57318115234375, "s": 0.04301354283416578, "drift": 3.9669119456102246e-07}, {"tilt": 0.07603759765625, "core": 0.30821779632568364, "aspect": 0.9299633942464207, "lift": 0.013786402794116335, "slant": 0.0037237147792349543, "inward": 0.05450613452073292, "outward": 0.019066174984041895, "neck": 3.387091064453125, "lip": 4.15008544921875, "foot": 3.1704833984375003, "a3": 4.634587392299115, "b3": 0.010334909994689282, "a4": 0.9541839869644902, "b4": 0.003720615144413856, "a5": 3.882265689640451, "b5": 0.1738166175999711, "a6": 4.079573968482241, "b6": 0.004438202617690847, "warp": 0.010081863403320313, "edge": 1.033613052368164, "longitude": 0.2826385498046875, "v": 0.58001708984375, "turn": 4.748533402699245, "span": 0.04414593505859375, "phase": 4.634539455399493, "curl": -0.11836914062500001, "haze": 0.893768310546875, "grain": 0.1907806396484375, "cut": 0.8800201416015625, "mist": 0.2509918212890625, "mineral": 0.1437530517578125, "growth": 0.9946136474609375, "stain": 0.4907684326171875, "salt": 652254765, "bloom": 0.6178741455078125, "rare": true, "heart": false, "label": "五星", "m": 0.5761989978475824, "u": 0.2826385498046875, "s": 0.04433307852199531, "drift": 0.0030718843124165045}, {"tilt": 0.08901611328125, "core": 0.2853435745239258, "aspect": 1.0671264599494323, "lift": 0.14619775767556561, "slant": -0.01646429599851309, "inward": 0.7221910052479746, "outward": 0.2871982731278623, "neck": 3.2714416503906247, "lip": 5.25262451171875, "foot": 2.2316162109375, "a3": 4.889419950686617, "b3": 0.003531680628585297, "a4": 3.1332995699552866, "b4": 0.003681359296019284, "a5": 2.7378201480785194, "b5": 0.003960641349153946, "a6": 0.8857300943050935, "b6": 0.0031605992964036113, "warp": 0.06590248107910156, "edge": 0.8555342864990234, "longitude": 0.003631591796875, "v": 0.753204345703125, "turn": 3.153481004695907, "span": 0.0262183837890625, "phase": 4.889372013786995, "curl": -0.00045135498046875003, "haze": 0.3487548828125, "grain": 0.9023590087890625, "cut": 0.501129150390625, "mist": 0.6278076171875, "mineral": 0.2815704345703125, "growth": 0.9464263916015625, "stain": 0.1973724365234375, "salt": 2141810572, "bloom": 0.43572998046875, "rare": true, "heart": false, "label": "双瓣", "m": 0.5161928620477158, "u": 0.003631591796875, "s": 0.026218444822787547, "drift": 1.6868826601726034e-06}, {"tilt": 0.02617919921875, "core": 0.28879671478271485, "aspect": 0.9416904719124577, "lift": 0.00395753860270665, "slant": 0.00028007915746620715, "inward": 0.015489761541959557, "outward": 0.007843093893428747, "neck": 1.717535400390625, "lip": 9.88507080078125, "foot": 4.0192138671875, "a3": 3.6556200282303473, "b3": 0.005212590285518169, "a4": 5.865798722175827, "b4": 0.003419958952632201, "a5": 2.3854839358610365, "b5": 0.0038584700639405682, "a6": 1.3678794306973991, "b6": 0.0048205250098334, "warp": -0.031379165649414065, "edge": 0.8550179290771485, "longitude": 0.3859710693359375, "v": 0.338836669921875, "turn": 5.075463058117372, "span": 0.03883909606933594, "phase": 3.655572091330726, "curl": 0.1474114990234375, "haze": 0.592529296875, "grain": 0.2513885498046875, "cut": 0.500030517578125, "mist": 0.5994415283203125, "mineral": 0.860626220703125, "growth": 0.2989654541015625, "stain": 0.7559967041015625, "salt": 4009648433, "bloom": 0.3796539306640625, "rare": false, "heart": false, "label": "圆椭圆", "m": 0.03538966723745054, "u": 0.3859710693359375, "s": 0.038840854570220955, "drift": 3.2809105581600724e-05}, {"tilt": -0.09135498046875, "core": 0.28625475311279297, "aspect": 0.9746546041871488, "lift": 0.00403699309850088, "slant": 0.00022681116274439147, "inward": 0.015010419495860308, "outward": 0.006474066191504238, "neck": 2.686859130859375, "lip": 6.19378662109375, "foot": 4.7555908203125, "a3": 1.3478418066556428, "b3": 0.0035077887548306225, "a4": 2.66188809907818, "b4": 0.005548380187778913, "a5": 0.8686645580398658, "b5": 0.003672421761164247, "a6": 1.0129546259003588, "b6": 0.008846684791432568, "warp": -0.08414985656738282, "edge": 0.7676172637939453, "longitude": 0.5625, "v": 0.7578125, "turn": 3.517034451424804, "span": 0.004, "phase": 1.3477938697560214, "curl": -0.025960693359375002, "haze": 0.5648956298828125, "grain": 0.5752716064453125, "cut": 0.3140716552734375, "mist": 0.15185546875, "mineral": 0.3992156982421875, "growth": 0.702850341796875, "stain": 0.986114501953125, "salt": 1819550564, "bloom": 0.13824462890625, "rare": false, "heart": false, "label": "圆椭圆", "m": 0.03849527573058902, "u": 0.5625, "s": 0.004, "drift": 0.0}];
const GOLDEN = [{"build": "regular", "phys": {"target": "iris_disc", "viewport_px": 24, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "e3cc4327373cfefe07d4109fe9f6449691f9e2c07a20e715c52d2166c4acb5ec", "svg": "e5a5c52a437257c7dea3c1dff6b3247c657969f3ca1eefa13eae2bfce9fec475", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 1, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}]}, {"build": "regular", "phys": {"target": "iris_disc", "viewport_px": 128, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "c2ff4fdd7050f6afe40689d6b3e8fc6edbd0650294c2cb6987d983c958db01d4", "svg": "e9920eca2403c5860dce81b7a308c7c8d7b31d47034c3f93fa824f351ec90be1", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "regular", "phys": {"target": "hardware_round_oled", "viewport_px": 24, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "cbb00987a40d316c1c26197f309985704655aa808ae2d015300f51fdbec61462", "svg": "b277713d9204f917959a50433c4207a465d948c1f95c3bc3deca408050de3292", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 1, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "bezel"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}]}, {"build": "regular", "phys": {"target": "hardware_round_oled", "viewport_px": 128, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "ef8de1baa3fbc9b7d25f0c30f3a1bb566e8c53bb077c45a800b14788e581ad50", "svg": "90572e5a6d9c0498d0e71f7d10bffb7cda443e16f5e4f753eab46c7dac86756a", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "bezel"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "regular", "phys": {"target": "projected_2d", "viewport_px": 24, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "f30d687b5b84b7a56729728573c367a36883732495cd1f86525e164b66cefe8e", "svg": "e41198e9afd726f2b52c033203bef0e4e42f7e8d37747d75f9e985a9e3ba077c", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [null, null, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "eye"}, null, null]}, {"build": "regular", "phys": {"target": "projected_2d", "viewport_px": 128, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "f9e711d6500b72fdda73581dee6259a202326fe56177a1eff13048c672579e1a", "svg": "ca0033756d6cc8c1e062f2d7fc313c0283be1ff5f096b4753197f60e0c08c1b5", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [null, null, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "eye"}, null, null]}, {"build": "regular", "phys": {"target": "descriptor_3d", "viewport_px": 24, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "abcf542aba325299970def3abc9c96fb8ab37b73f72527689b98f5d387e59288", "svg": "0e3cb1285fa9f0032902adf31d9a12903dadb2a8715115df5bf6d88378aee9b3", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "regular", "phys": {"target": "descriptor_3d", "viewport_px": 128, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "f1de09aa0c49b82f5cd58f6c23e89a4bdccf71e355207863cc57c86126668733", "svg": "2a8554533d34ae77aef6c44cd6641a2dcbe96427c853dfcf3b000a92148d1b22", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "heart_worn", "phys": {"target": "iris_disc", "viewport_px": 24, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "50940c0c0e3eab359a8129ce422a2a98c6d04112b88a90f39cdd49daa9e2e61c", "svg": "84f1b01aa63c9ceca73fd5ac83e9582d628caac94fa460ae93cd2b23a11314c0", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": "ice_lens", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": "ice_lens", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}]}, {"build": "heart_worn", "phys": {"target": "iris_disc", "viewport_px": 128, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "a4fe87b1c0580dafe44e168d640ee174fda4c16c59b35e453ebf5942eccc4420", "svg": "2fe034a31949cc5d03f1e612424cdfba5976d8f82c48654a6814d239e71fc07a", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}]}, {"build": "heart_worn", "phys": {"target": "hardware_round_oled", "viewport_px": 24, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "01d1e8261eb3a8dce0307f03633e0a72327528ec2eed2b38fd339c4927c199ab", "svg": "83b9429d65c77b8b7c5984b0b76457f98734eea52d2be0d8fd09bd153368e554", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": "ice_lens", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "bezel"}, {"asset_id": "ice_lens", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}]}, {"build": "heart_worn", "phys": {"target": "hardware_round_oled", "viewport_px": 128, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "d848a2ec4f0925394b91851572735b46f5cca1ac1995c2bb3d9a541f9008485b", "svg": "f3c6d06799e0da82004fa4a65eb4877f3f67af1ea6aa06a20f77b411d1717f60", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "bezel"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}]}, {"build": "heart_worn", "phys": {"target": "projected_2d", "viewport_px": 24, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "382b45531e982b9f387857e553af99d4d6e6a87e841beb4398ff27ff8032fbea", "svg": "3bc991b92922c6bf907a27db6fcf683509e7c986dc51954efde1dd9c715fe8a1", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": "hair", "eye_index": null, "layer_index": 0, "part": "asset"}, {"asset_id": "hair", "eye_index": null, "layer_index": 0, "part": "asset"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, null, {"asset_id": "hair", "eye_index": null, "layer_index": 1, "part": "asset"}]}, {"build": "heart_worn", "phys": {"target": "projected_2d", "viewport_px": 128, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "c88b78b55f5361c02290352b556aff6d9f03a50ad30b2bc5f91a1b908e06ee21", "svg": "a97566600dc53123a74a477e3a30f41fd63bf8480b65f4b0522792e4c907069f", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": "hair", "eye_index": null, "layer_index": 0, "part": "asset"}, {"asset_id": "hair", "eye_index": null, "layer_index": 0, "part": "asset"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, null, {"asset_id": "hair", "eye_index": null, "layer_index": 1, "part": "asset"}]}, {"build": "heart_worn", "phys": {"target": "descriptor_3d", "viewport_px": 24, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "7d7bbe9f4906522737a9caacbe46ecba435dbe5a97b64d3399228982527fa6ce", "svg": "a012823bed9a7efc18e3535ce28ff89df79b90a48d8759ab1faadddd0b598592", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}]}, {"build": "heart_worn", "phys": {"target": "descriptor_3d", "viewport_px": 128, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "ff030a7a1604c21c9b118fb0dfeb9f4b7bc0b7ab738846981be795405f06ebb5", "svg": "126954ded54bdb6e91b855e642b325ead98a439717ba45e550222f804fb7d022", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": "ice_lens", "eye_index": 0, "layer_index": 0, "part": "optical_asset"}]}, {"build": "off_axis_monocle", "phys": {"target": "iris_disc", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "68d99fb9354c5935f0289747d7b1df928fed8493b68521edf5bb9f186e00c89d", "svg": "f3c7405ad688248cb13de9f4df85f0ac8ad1d9f009d6c8686ad875d2791f2003", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": "monocle", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "monocle", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "monocle", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": "monocle", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}]}, {"build": "off_axis_monocle", "phys": {"target": "iris_disc", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "329c580f2a1653f3afa8d98b929170d71ed6d52ff19a08bccbcdf56acf2740ca", "svg": "8b181aa7142d3c1718c10b8894e2c696107091a9e868cc49d798149b2ab49254", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "off_axis_monocle", "phys": {"target": "hardware_round_oled", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "66b54f42702242c864620f2f4c221ba7253d7f52d5e5defc632763af139784d5", "svg": "5e3aede9b07507c0459ea1e685d54b6a8bbdb96a23849d35e7584e327600b592", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": "monocle", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "monocle", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": "monocle", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "bezel"}, {"asset_id": "monocle", "eye_index": 1, "layer_index": 0, "part": "optical_asset"}]}, {"build": "off_axis_monocle", "phys": {"target": "hardware_round_oled", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "3b3a549e341ff8b7df67d0217f4e7a30f417fcf368a4033092869c4f989045c3", "svg": "909d604749c79d99c0df4298055a0897acc5ad09aa3362628bb7bde1e602827b", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "bezel"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "off_axis_monocle", "phys": {"target": "projected_2d", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "92484788489e924e74e182bb9883742ec162ffd67a9fc89285a8c33747b6376f", "svg": "5c5c7a24d403e2d4ca6d94a12b95c1715587c8b331560fb1acae3af4fc3d4385", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [null, null, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "eye"}, null, null]}, {"build": "off_axis_monocle", "phys": {"target": "projected_2d", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "cd8acba830bd76a789446b74509fcb413fc8d0790663501e8a4b04dc16c65d22", "svg": "b4ce8f3c91144069cfc9e2520a151903f6a883efe4965faf1073745126e418be", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [null, null, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "eye"}, null, null]}, {"build": "off_axis_monocle", "phys": {"target": "descriptor_3d", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "053fedefc110e14a8859a5e0ce0ec6f8b462958566c82ca81fcd27594833bb05", "svg": "e0b1727e765aef9e79144826070b1a1f0eb954629a555ce74dfea08baf868cff", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "off_axis_monocle", "phys": {"target": "descriptor_3d", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "4184d2c2e36a1e429df1bcd9aacbdb0cb629909a2a1a8fa81e014d75c318a208", "svg": "d617280a36876506d81a3361254968263d1402c7387fd45e8e469aaad507221a", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "star", "phys": {"target": "iris_disc", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "002ddc5123cfa75dffd0ca6a99498ed033cfdb073da9614ea070c9af05c5d9d9", "svg": "67529c1346de84c81c256f13a8f834a6e442bfe3ea3af789ce2a2060bba13493", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 1, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}]}, {"build": "star", "phys": {"target": "iris_disc", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "f06dddccb322a77cc462047007757c99ce6034ad6b729a8cb8d3f6f07cbbcc76", "svg": "205ae21518ab6121cb4ad8033fe69723d2c894a7238d9097ebae6987bf72837b", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "star", "phys": {"target": "hardware_round_oled", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "31f644c2af7e9fcf5264da1d17eba9fd11bf472d71cd4a53721bfef547d2c793", "svg": "8e0d61d8fb8e14ef82f1b10e7ce3cff59d0e0065a43bf404973109a28e04b48c", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 1, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "bezel"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}]}, {"build": "star", "phys": {"target": "hardware_round_oled", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "bc3bb17f2fd0fb892de3632158329e47dbca29315cdf82c4589b306f420f50ab", "svg": "8903ad5e72fab15cdf947d84bb76401ae9857ec4f727ccaab2c3900dd4a5d2f1", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "bezel"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "star", "phys": {"target": "projected_2d", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "8909c20fd075024657aaa5207afc2b468b0e799a5dd91c0846c244b58c3cba65", "svg": "bffac9cb4731ab571b73f0ee7746c1f91a6fc1a97285848539a027f91bce5a90", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [null, null, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "eye"}, null, null]}, {"build": "star", "phys": {"target": "projected_2d", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "4f3ae7e19c6ad1333c6a6bbc2d02079c02152d4edec79939a97c3c3b1058a720", "svg": "89d4b2b7fe097bc422a9a962d06646053007208b55c7cb4ccd15ffc0595cce5f", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [null, null, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "eye"}, null, null]}, {"build": "star", "phys": {"target": "descriptor_3d", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "647187c96a7f85116fe030f50ec980ad5b625ff4d5c75e0539e03ba6e2f4ee34", "svg": "0fade43529b85e368ee39b5bdececde0058c86ef16f548f4dbbab5f3faecc5c4", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "star", "phys": {"target": "descriptor_3d", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "66c53ee5210a1ef7f019cd7a243cd5442aed66a0600f3fb93e16e0d12aa4c58d", "svg": "5ca95170d2c6d1b81f681eec9fba7494a3c22398ed3cd7dbced5ef7053b01172", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "silver", "phys": {"target": "iris_disc", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "6091172dde86af442e3c1911424ad956a330b3e6650e7bd9f5fad75f27fc670c", "svg": "2953355783b21bc110ccf59165eddb328fe2a855bd0d951d29b8be3563d70ea8", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 1, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}]}, {"build": "silver", "phys": {"target": "iris_disc", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "1950d04b9abfbbc886c6c770a9c4ea72ff154364b539e01778501222badf3108", "svg": "bfcf070e4395e8ac508d63df80e6043032cd50a6931724a9e9bd27229268dc78", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "silver", "phys": {"target": "hardware_round_oled", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "93170a29fb8af83d8cc01352425a4a4d497c31f032fe0908c4d7f365988555d1", "svg": "cf8a01cf262cea042811267b517a406160ad3f37554be61544842631a986681d", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 1, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "bezel"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "iris"}]}, {"build": "silver", "phys": {"target": "hardware_round_oled", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "06d3de0d832afd555c9da9453c552dccb97df08bc736c9ca19985b9b2e10469c", "svg": "abcf62f9f14a1f8472028fcd5593c3b1ed3ebafcbef316b6063c54eb6d72a91c", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "bezel"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "silver", "phys": {"target": "projected_2d", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "6eee6fd0e2f3f42f5efcffad0653a58fc4140b67516e971b9dc22fa868f29f49", "svg": "1fae05922a70db1bfc6ebdef75d57d4e131995d159345cba1ea77ce700266950", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [null, null, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "eye"}, null, null]}, {"build": "silver", "phys": {"target": "projected_2d", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "2143a43841039b1e2eabafcee2fc8b2d84fcdac123bbc9546f029c42cd6ad62b", "svg": "8bfae299cc72304fed64ee5ccd5e7ff48f45dd0d7ae0186999dee39a922c5bb2", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [null, null, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "eye"}, null, null]}, {"build": "silver", "phys": {"target": "descriptor_3d", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "e5ab5f46d6f2615c8224d8f825c9a1193692200214d89f20a94648db519afa02", "svg": "ee6d47ad5b0b2e4892f8059a1428c6a5eb797eac23bb7c42617adc5648d993f9", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "silver", "phys": {"target": "descriptor_3d", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "df1a335497bc74713d0665cdd3c3dc8ff0b062ad424ff112dde51221d66d1a4b", "svg": "7a6a4bcce5846acb0997feb1a97f729deffd91dc193ba544dd8d7953f0dbf26f", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "pupil"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "iris"}]}, {"build": "no_genome", "phys": {"target": "iris_disc", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "2c7305847a080087be2a12a5a89594e28a4c45b3ec58671fc990103a29347645", "svg": "b847ae4fe766071b1fa60dbb39ca227306bae7cf812fd7ec990e3e152a939724", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 1, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "shell"}]}, {"build": "no_genome", "phys": {"target": "iris_disc", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "e9c24e341a37e1859970f7ae2522ca11633b864c2c437cd0bc07eaa59ee3bddc", "svg": "6c6a8b919fc3c92e697fc6b581abf6adc9cf0efb19918179c6447257e0c042f5", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}]}, {"build": "no_genome", "phys": {"target": "hardware_round_oled", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "c7cdf4227460754f7594df146d7bda48f9cde0ed47d7d722fdbf2594f4864d9f", "svg": "6b0349e9af998082f1765655400814ff16d703b4454b91081b37f2600594ebb5", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 1, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "bezel"}, {"asset_id": null, "eye_index": 1, "layer_index": null, "part": "shell"}]}, {"build": "no_genome", "phys": {"target": "hardware_round_oled", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "87c31798b19d54240b73d7de6b1bb565ef1632456acfaf80ec42816c3b2f5497", "svg": "9e710c9a69fb62a3deab7c56d4145c9c73a81258d573aabaaabebd278c8394fe", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "bezel"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}]}, {"build": "no_genome", "phys": {"target": "projected_2d", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "b042efe7e6dc79758961fe159729024249290a604b9d4638af06d2d51a53b98b", "svg": "6f7fc63b9da483c335b9444bd7e9f3e4e04f3a1a1d95f29d01edfd774c22cc8f", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [null, null, null, null, null]}, {"build": "no_genome", "phys": {"target": "projected_2d", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "c6aaec785c379efe60b509dd12f3cae4414ea558567fd80c9f5afeeb748b3ad1", "svg": "4badea254650524dcf0cfba904309e898d3c0648614b03ad3914e774fc6c5e01", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [null, null, null, null, null]}, {"build": "no_genome", "phys": {"target": "descriptor_3d", "viewport_px": 34, "theme": "light", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 1}, "hash": "6bdc2bb688e0a69ab23a82644bc1d24165eb1a5d68334b4594cb2139ef317aeb", "svg": "38d1d3f7b153bb0d7eef71957b862d0a668f46550225951f0c24875ebb0d5475", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}]}, {"build": "no_genome", "phys": {"target": "descriptor_3d", "viewport_px": 96, "theme": "dark", "gaze_dx": 0.3, "gaze_dy": -0.6, "ambient_lux": 0.4, "eye_index": 0}, "hash": "03faadb3554085a39879d6688c8afce48cc545b9ac3f40cef88f40eca85d71c3", "svg": "a1a5382bdce7ae729c3f1b409c672cd535e39d398a7a6f94a9c52c17e6e03620", "pts": [[0.0, 0.0], [0.5, 0.1], [-0.2735, 0.0], [0.0, 0.905], [0.0, 0.5]], "hits": [{"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}, {"asset_id": null, "eye_index": 0, "layer_index": null, "part": "shell"}]}];
const REGULAR = 0, OFF_AXIS = 3, HEART = 4, STAR = 6, SILVER = 9;
const H = (c) => c.repeat(32);
const sha = (s) => createHash("sha256").update(s, "utf8").digest("hex");
const clone = (v) => JSON.parse(JSON.stringify(v));
const SKELETON = { frames: [{ name: "head", y: 0.05, rz_deg: 4.0, scale: 1.05 }, { name: "iris.0", parent: "head", x: -0.27, y: 0.04 },
  { name: "iris.1", parent: "head", x: 0.27, y: 0.04 }] };
const ellipse = (cx, cy, rx, ry, fill = "#c0566e") => ({ kind: "ellipse", fill, cx, cy, rx, ry });
const bezier = (fill = "#27262a") => ({ kind: "bezier", fill, start: [-118, -22], segments: [
  { op: "cubic", c1: [-128, 96], c2: [-46, 108], to: [0, 108] }, { op: "quad", c1: [70, 108], to: [118, -22] }, { op: "line", to: [0, -90] }] });
function asset(id, layers, eyeTargets = null, seed = H("5e")) {
  const descriptor = { layers };
  if (eyeTargets !== null) descriptor.eye_targets = eyeTargets;
  return { schema: "digital-asset-v1", asset_id: id, instance_seed: seed, owner_pubkey: H("b2"), content_hash: H("d4"), descriptor };
}
const mount = (a, m = {}) => ({ asset: a, mount: { asset_id: a.asset_id, ...m } });
const HAIR = asset("hair", [{ z: 20, shapes: [bezier()], jitter: { x: 6, turn: 4 } },
  { z: -30, opacity: 0.8, shapes: [ellipse(0, -40, 120, 90, "#3a2f45")], transform: { y: -10, scale: 1.1 } }]);
const LENS = asset("ice_lens", [{ z: 60, eye_targets: [0, 1], shapes: [ellipse(0, 0, 74, 74, "#9fd8ff")], opacity: 0.7 }]);
const MONOCLE = asset("monocle", [{ z: 70, shapes: [ellipse(0, 0, 80, 80, "#d4af37")] }], [1]);
function skin(i = REGULAR, { skeleton = null, withGenome = true } = {}) {
  const s = { schema: "iris-skin-v2", pubkey_hex: H("a1"), seed_hex: H("3f"), skin_hash: H("c7") };
  if (withGenome) s.iris_genome = clone(GENOMES[i]);
  if (skeleton !== null) s.skeleton_3d = clone(skeleton);
  return s;
}
const state = (i = REGULAR, mounts = [], opts = {}) => ({ schema: "skin-mount-v2", skin: skin(i, opts), mounts: clone(mounts) });
const project = (st, phys) => projectIrisEmbodiment(st, phys);
const BUILD = {
  regular: () => state(REGULAR),
  heart_worn: () => state(HEART, [mount(LENS), mount(HAIR, { frame_name: "head" })], { skeleton: SKELETON }),
  off_axis_monocle: () => state(OFF_AXIS, [mount(MONOCLE)]),
  star: () => state(STAR),
  silver: () => state(SILVER),
  no_genome: () => state(REGULAR, [], { withGenome: false }),
};

function pngPixels(b64) {
  const data = Buffer.from(b64, "base64");
  assert.deepEqual([...data.subarray(0, 8)], [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  let pos = 8, n = 0;
  const idat = [];
  while (pos < data.length) {
    const len = data.readUInt32BE(pos);
    const kind = data.subarray(pos + 4, pos + 8).toString("latin1");
    const body = data.subarray(pos + 8, pos + 8 + len);
    if (kind === "IHDR") n = body.readUInt32BE(0);
    if (kind === "IDAT") idat.push(body);
    pos += 12 + len;
  }
  const raw = inflateSync(Buffer.concat(idat));
  const px = Buffer.alloc(4 * n * n);
  for (let j = 0; j < n; j += 1) raw.copy(px, 4 * n * j, j * (4 * n + 1) + 1, (j + 1) * (4 * n + 1));
  return [n, px];
}

function assertCleanSvg(svg) {
  const low = svg.toLowerCase();
  for (const bad of ["<script", "javascript:", "<foreignobject", "<iframe", "onload", "onerror", "onclick", "data:text", 'href="http']) {
    assert.equal(low.includes(bad), false, bad);
  }
  for (const [, href] of svg.matchAll(/href="([^"]*)"/g)) assert.ok(href.startsWith("data:image/png;base64,") || /^[A-Za-z0-9._\-/]+$/.test(href));
  const ids = new Set([...svg.matchAll(/id="([^"]+)"/g)].map((m) => m[1]));
  for (const [, ref] of svg.matchAll(/url\(#([^)]+)\)/g)) assert.ok(ids.has(ref), ref);
}

test("shared tables and the atlas spec hash to the pinned constants", () => {
  assert.equal(trigLutSha256(), TRIG_LUT_SHA256);
  assert.equal(TRIG_LUT_SHA256, "a27c332f93dac7313e2e0ec04c25edbb1198e028f962645bb1daefa8ae3ffd4e");
  assert.equal(ATLAS_SPEC_SHA256, "ccef2b4eb61f478448fe5321af908127933727f8cee98bc6e34ed6c34dba7eb3");
  assert.equal(atlasSpecSha256(), ATLAS_SPEC_SHA256);
  assert.equal(sha(canonicalJson(ATLAS_SPEC)), ATLAS_SPEC_SHA256);
  assert.equal(Math.abs(lutSin(Math.PI / 2) - 1) < 1e-7, true);
});

test("golden projection, SVG and self-observation hashes equal the Python implementation", () => {
  assert.ok(GOLDEN.length >= 40);
  for (const g of GOLDEN) {
    const st = BUILD[g.build]();
    const f = project(st, g.phys);
    assert.equal(f.projection_hash, g.hash, `${g.build} ${JSON.stringify(g.phys)}`);
    assert.equal(sha(renderIrisSvg(f)), g.svg, `${g.build} svg`);
    assert.equal(buildIrisSelfObservation(st, g.phys).projection_hash, g.hash);
    assert.deepEqual(g.pts.map(([x, y]) => hitTestIrisProjection(f, x, y)), g.hits);
  }
});

test("natural prior: mostly warm, a cool ribbon, a rare tail, on a torus", () => {
  let warm = 0, cool = 0, n = 0;
  for (let i = 0; i < 64; i += 1) {
    for (let j = 0; j < 64; j += 1) {
      const [r, g, b] = sampleNaturalAtlasRgb((i + 0.5) / 64, (j + 0.5) / 64);
      n += 1;
      if (r > b + 6 && r >= g - 4) warm += 1;
      else if (b > r + 6 || g > r + 6) cool += 1;
    }
  }
  assert.ok(warm / n >= 0.72 && warm / n <= 0.88, String(warm / n));
  assert.ok(cool / n >= 0.08 && cool / n <= 0.24, String(cool / n));
  assert.deepEqual(sampleNaturalAtlasRgb(0.25, 0.5), sampleNaturalAtlasRgb(1.25, -0.5));
  const s = evalIrisSample(clone(GENOMES[REGULAR]), 1.0, 0.5);
  assert.deepEqual(Object.keys(s).sort(), ["edge", "f", "rgb", "theta", "u", "v"]);
});

test("one state drives all four targets; input untouched; SVG clean", () => {
  const st = BUILD.heart_worn();
  const before = clone(st);
  const hashes = new Set();
  for (const target of IRIS_TARGETS) {
    for (const v of [24, 34, 128, 256]) {
      for (const theme of ["light", "dark"]) {
        const f = project(st, { target, viewport_px: v, theme });
        assert.equal(f.tier, "procedural_iris");
        assert.equal(f.lod, v < 48 ? "compact" : "full");
        hashes.add(f.projection_hash);
        assertCleanSvg(renderIrisSvg(f));
      }
    }
  }
  assert.equal(hashes.size, 32);
  assert.deepEqual(st, before);
});

test("round screen keeps silver neutral; disc keeps the true rare pupil", () => {
  const oled = project(BUILD.silver(), { target: "hardware_round_oled", viewport_px: 96 });
  const flat = project(BUILD.silver(), { target: "iris_disc", viewport_px: 96 });
  const [n, lit] = pngPixels(oled.eyes[0].gem.png_base64);
  const [, base] = pngPixels(flat.eyes[0].gem.png_base64);
  assert.equal(n, 96);
  for (let k = 0; k < lit.length; k += 4) {
    if (base[k + 3] < 255) continue;
    assert.ok(lit[k + 1] - Math.max(lit[k], lit[k + 2]) <= 2);
    const c = (p) => Math.max(p[k], p[k + 1], p[k + 2]) - Math.min(p[k], p[k + 1], p[k + 2]);
    assert.ok(c(lit) - c(base) <= 8);
  }
  const heart = project(state(HEART), { target: "iris_disc", viewport_px: 256 });
  assert.equal(heart.genome.label, "爱心");
  assert.equal(heart.eyes[0].gem.raster_px, 128);
  assert.equal(createHash("sha256").update(Buffer.from(heart.eyes[0].gem.png_base64, "base64")).digest("hex"), heart.eyes[0].gem.png_sha256);
});

test("projected_2d bean eye: flat, no white highlight, one geometry for every pupil shape", () => {
  const geometry = new Set();
  for (const i of [REGULAR, HEART, STAR, SILVER]) {
    const f = project(state(i), { target: "projected_2d", viewport_px: 128 });
    for (const e of f.eyes) {
      geometry.add(`${e.bean.aspect}/${e.bean.inset}`);
      for (const key of ["rim", "upper", "lower"]) assert.notEqual(e.bean[key], "#ffffff");
    }
    const svg = renderIrisSvg(f);
    const body = svg.slice(svg.indexOf('<g transform="translate'));
    assert.equal(body.includes("#ffffff"), false);
    assert.equal(body.includes("<circle"), false);
    assert.equal(body.includes("<image"), false);
  }
  assert.equal(geometry.size, 1);
});

test("contact lens is reversible and targets its eyes", () => {
  for (const target of ["projected_2d", "iris_disc", "hardware_round_oled"]) {
    const base = project(state(), { target, viewport_px: 34 });
    const worn = project(state(REGULAR, [mount(LENS)]), { target, viewport_px: 34 });
    assert.notEqual(worn.projection_hash, base.projection_hash);
    assert.ok(worn.eyes.every((e) => e.optical_layers.length > 0));
    assert.equal(project(state(REGULAR, []), { target, viewport_px: 34 }).projection_hash, base.projection_hash);
  }
  const mono = project(state(REGULAR, [mount(MONOCLE)]), { target: "projected_2d", viewport_px: 128 });
  assert.deepEqual(mono.eyes.map((e) => e.optical_layers.length > 0), [false, true]);
  const obs = buildIrisSelfObservation(state(REGULAR, [mount(LENS), mount(HAIR, { frame_name: "head" })]), { target: "projected_2d" });
  assert.deepEqual(obs.lens_eyes, [0, 1]);
  assert.equal(obs.schema, IRIS_SELF_OBS_SCHEMA);
});

test("slice A witness_ext is accepted and never projected; unknown skin keys and inline media still fail", () => {
  const plain = state(REGULAR, [mount(LENS)]);
  const witnessed = clone(plain);
  witnessed.skin.witness_ext = { seen_by: ["k1", "k2"], weight: 0.5, nested: { ok: [1, null, true] } };
  for (const target of ["iris_disc", "hardware_round_oled", "projected_2d", "descriptor_3d"]) {
    assert.equal(project(witnessed, { target, viewport_px: 34 }).projection_hash, project(plain, { target, viewport_px: 34 }).projection_hash);
  }
  const bound = clone(plain);
  bound.skin.bound_asset_opt = { render: { mime: "image/png", sha256: "ab".repeat(32), uri: "a/eye.png" } };
  assert.equal(project(bound, { target: "iris_disc", viewport_px: 34 }).tier, "bound_asset");
  for (const [k, v] of [["extra", 1], ["witness_ext", [1]], ["witness_ext", "x"]]) {
    const bad = clone(plain);
    bad.skin[k] = v;
    assert.throws(() => project(bad, { target: "iris_disc", viewport_px: 34 }));
  }
  const accessor = clone(plain);
  accessor.skin.witness_ext = {};
  Object.defineProperty(accessor.skin.witness_ext, "w", { enumerable: true, get: () => 1 });
  assert.throws(() => project(accessor, { target: "iris_disc", viewport_px: 34 }));
  const inline = clone(bound);
  inline.skin.bound_asset_opt.render.inline = "x";
  assert.throws(() => project(inline, { target: "iris_disc", viewport_px: 34 }));
});

test("lens hits only inside its clip; the rim between clip and capsule is the eye", () => {
  const frames = [["root", null, 0], ["iris.0", "root", -0.2735], ["iris.1", "root", 0.2735]].map(([name, parent, x]) => ({ name, parent, x, y: 0 }));
  const lens = asset("IceLens", [{ z: 56, opacity: 0.32, eye_targets: [1], shapes: [ellipse(0, 0, 160, 160, "#5477ee")] }]);
  const f = project(state(REGULAR, [mount(lens)], { skeleton: { frames, optical_frames: ["iris.0", "iris.1"] } }), { target: "projected_2d", viewport_px: 128 });
  const hits = [0.30, 0.33, 0.35].map((x) => hitTestIrisProjection(f, x, 0));
  assert.deepEqual(hits.map((h) => h && [h.part, h.asset_id]), [["optical_asset", "IceLens"], ["eye", null], null]);
  assert.equal(hitTestIrisProjection(f, -0.33, 0).part, "eye");
});

test("curve hits follow the true bezier, not a polyline", () => {
  const quad = { kind: "bezier", fill: "#6ce4fa", start: [-125, 36], segments: [
    { op: "quad", c1: [0, 103], to: [125, 36] }, { op: "line", to: [125, 110] }, { op: "line", to: [-125, 110] }] };
  const cubic = { kind: "bezier", fill: "#335577", start: [-120, 0], segments: [
    { op: "cubic", c1: [-40, 80], c2: [40, -80], to: [120, 0] }, { op: "line", to: [120, 100] }, { op: "line", to: [-120, 100] }] };
  const cases = [["moon", quad, 125, [1 / 16, 3 / 16, 5 / 16, 7 / 16], (s) => 36 + 134 * s - 134 * s * s],
    ["wave", cubic, 120, [1 / 16, 5 / 16, 11 / 16, 15 / 16], (s) => 240 * s * (1 - s) * (1 - 2 * s)]];
  const r4 = (v) => Math.round(v * 10000) / 10000;
  for (const [name, shape, half, ts, curveY] of cases) {
    const f = project(state(REGULAR, [mount(asset(name, [{ z: 80, shapes: [shape] }]))]), { target: "projected_2d", viewport_px: 128 });
    for (const t of ts) {
      const ax = Math.round(half * (2 * t - 1) / 0.02) * 0.02;
      const y = curveY((ax / half + 1) / 2);
      for (const [dy, inside] of [[-0.12, false], [0.12, true]]) {
        const hit = hitTestIrisProjection(f, r4(ax / 200), r4(-(y + dy) / 200));
        assert.equal(Boolean(hit) && hit.asset_id === name, inside, `${name} t=${t} dy=${dy}`);
      }
    }
  }
});

test("bound medium uri is a string or absent, never truthiness", () => {
  const withUri = (uri) => {
    const st = state(REGULAR);
    st.skin.bound_asset_opt = { render: { mime: "image/png", sha256: "ab".repeat(32), ...uri } };
    return st;
  };
  for (const ok of [{}, { uri: null }, { uri: "" }, { uri: "a/eye.png" }]) {
    assert.equal(project(withUri(ok), { target: "iris_disc", viewport_px: 34 }).tier, "bound_asset");
  }
  for (const bad of [[], {}, 0, false, 7]) assert.throws(() => project(withUri({ uri: bad }), { target: "iris_disc", viewport_px: 34 }));
});

test("rejections fail closed: markup, unknown keys, prototypes, accessors, sparse arrays, budgets, forbidden fields", () => {
  const layer = (extra = {}) => ({ z: 0, shapes: [ellipse(0, 0, 1, 1)], ...extra });
  const badLayers = [
    [{ z: 0, shapes: ["<svg onload=alert(1)>"] }],
    [{ z: 0, shapes: [{ kind: "path", fill: "#000000", d: "M0 0L1 1Z" }] }],
    [{ z: 0, shapes: [{ ...ellipse(0, 0, 1, 1), d: "M0 0" }] }],
    [{ z: 0, shapes: [ellipse(0, 0, 0, 1)] }],
    [{ z: 0, shapes: [ellipse(0, 0, 1, 1, "red")] }],
    [layer({ eye_targets: [2] })], [layer({ eye_targets: [0, 0] })], [layer({ eye_targets: [] })],
    [layer({ opacity: 1.5 })], [layer({ jitter: { x: 61 } })], [layer({ style: "x" })],
    JSON.parse('[{"z":0,"shapes":[{"kind":"ellipse","fill":"#000000","cx":0,"cy":0,"rx":1,"ry":1}],"__proto__":{"polluted":true}}]'),
    Array.from({ length: 33 }, () => layer()),
    [{ z: 0, shapes: Array.from({ length: 257 }, () => ellipse(0, 0, 1, 1)) }],
    [{ z: 0, shapes: Array.from({ length: 200 }, () => ellipse(0, 0, 1, 1)) }, { z: 1, shapes: Array.from({ length: 57 }, () => ellipse(0, 0, 1, 1)) }],
    [{ z: 0, shapes: [{ kind: "bezier", fill: "#000000", start: [0, 0], segments: Array.from({ length: 129 }, () => ({ op: "line", to: [1, 1] })) }] }],
  ];
  const getter = layer();
  Object.defineProperty(getter, "z", { get: () => 0, enumerable: true });
  badLayers.push([getter]);
  const sparse = [ellipse(0, 0, 1, 1)];
  sparse[2] = ellipse(0, 0, 1, 1);
  badLayers.push([{ z: 0, shapes: sparse }]);
  badLayers.push([Object.assign(Object.create({ inherited: 1 }), layer())]);
  for (const layers of badLayers) {
    const st = state();
    st.mounts = [mount(asset("bad", layers))];  // no JSON clone: accessors, holes and prototypes must reach the validator
    assert.throws(() => project(st, { target: "projected_2d" }), Error);
  }
  for (const patch of [{ atlas_spec_sha256: H("00") }, { atlas_id: "atlas-gem-v5" }, { salt: -1 }, { mood: "happy" }, { label: "<script>x</script>" }]) {
    const st = state();
    Object.assign(st.skin.iris_genome, patch);
    assert.throws(() => project(st, { target: "iris_disc", viewport_px: 24 }), Error);
  }
  for (const phys of [{ mood: "x" }, { emotion: 1 }, { target: "hologram" }, { viewport_px: 15 }, { viewport_px: 2049 }, { eye_index: 2 }]) {
    assert.throws(() => project(state(), phys), Error);
  }
});

test("hit test, frame cascade, descriptor_3d", () => {
  const bare = project(state(STAR), { target: "iris_disc", viewport_px: 128 });
  assert.equal(hitTestIrisProjection(bare, 0, 0).part, "pupil");
  assert.equal(hitTestIrisProjection(bare, 0.7, 0).part, "iris");
  assert.equal(hitTestIrisProjection(bare, 0.99, 0.99), null);
  const p2d = project(state(REGULAR, [mount(HAIR, { frame_name: "head" }), mount(LENS)]), { target: "projected_2d", viewport_px: 128 });
  assert.equal(hitTestIrisProjection(p2d, -0.2735, 0).part, "optical_asset");
  assert.equal(hitTestIrisProjection(p2d, 0, 0.5).asset_id, "hair");
  const w = composeFrameTransforms(SKELETON, "iris.1", { x: 0.1 });
  assert.equal(w.frame_found, true);
  const d3 = project(state(OFF_AXIS, [mount(HAIR, { frame_name: "head" }), mount(MONOCLE)], { skeleton: SKELETON }), { target: "descriptor_3d", viewport_px: 34 });
  assert.equal(d3.scene_3d.atlas_id, ATLAS_ID);
  assert.deepEqual(d3.scene_3d.frames.map((f) => f.name), ["head", "iris.0", "iris.1"]);
  assert.equal(d3.scene_3d.iris_materials.length, 2);
});

test("float sums run left to right (Python 3.12+ sum() would compensate)", () => {
  const f = project({ schema: "skin-mount-v2", skin: { iris_genome: {"tilt":0.13068115234375,"core":0.312457145690918,"aspect":0.9269559260123174,"lift":0.003622889455914231,"slant":0.000359929883093338,"inward":0.015346583563711382,"outward":0.007573263541740864,"neck":2.8558288574218746,"lip":8.94525146484375,"foot":3.5249755859375003,"a3":5.707511079625878,"b3":0.0035801902425533134,"a4":2.7833602027188746,"b4":0.003193008216769283,"a5":1.2188915466740062,"b5":0.004860252941398768,"a6":4.671498805007613,"b6":0.004173205918504058,"warp":-0.036209182739257814,"edge":1.0785863494873047,"longitude":0.7584381103515625,"v":0.934722900390625,"turn":3.824597599395875,"span":0.032344970703125,"phase":5.707463142726256,"curl":-0.019387512207031252,"haze":0.618255615234375,"grain":0.14227294921875,"cut":0.9757080078125,"mist":0.5370635986328125,"mineral":0.7431488037109375,"growth":0.77325439453125,"stain":0.6015472412109375,"salt":1902588329,"bloom":0.1939849853515625,"rare":false,"heart":false,"label":"圆椭圆","m":0.023848486063635908,"u":0.7584381103515625,"s":0.032345796717932244,"drift":1.8505549441369375e-05} }, mounts: [] }, {"target":"projected_2d","viewport_px":24,"theme":"light","gaze_dx":-0.743,"gaze_dy":-0.407,"ambient_lux":0.232,"eye_index":1});
  assert.equal(f.eyes[0].bean.mean, "#4c342f");
});

test("runtime source has no platform math, clock or randomness", () => {
  const src = readFileSync(new URL("../runtime/iris_projection_runtime.mjs", import.meta.url), "utf8");
  for (const bad of ["Math.sin(", "Math.cos(", "Math.tan(", "Math.exp(", "Math.atan", "Math.hypot", "Math.pow(", "Math.log", "Math.random",
    "Date.now", "new Date", "eval(", "Function("]) assert.equal(src.includes(bad), false, bad);
});
