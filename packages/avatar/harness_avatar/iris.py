"""Offline native iris: shared trigonometry, the continuous polar genome, and the signed skin.

Pure Python 3.11+ standard library. Every angle that reaches a contour, a ray or an atlas
coordinate goes through one 4096-entry sine table shared bit for bit with the JavaScript
runtime, so no platform `libm` enters a value that two runtimes must agree on.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import math
import re
import struct
from typing import Any

from .embodiment import SAFE_ASSET_MIMES, derive_birth_seed, ed25519_sign, ed25519_verify, public_key_from_seed

TAU = 2.0 * math.pi
TRIG_N = 4096
TRIG_SCALE = 1 << 24
TRIG_LUT_SHA256 = "a27c332f93dac7313e2e0ec04c25edbb1198e028f962645bb1daefa8ae3ffd4e"

# sin(2*pi*i/4096) in units of 2**-24, rounded half up. The entry closest to a rounding
# boundary sits 7e-5 of a unit away from it, about four orders of magnitude more than a
# double-precision `sin` can be off by, so the table does not depend on the platform.
SIN_LUT: tuple[int, ...] = tuple(
    int(math.floor(math.sin(2 * math.pi * i / 4096) * 16777216 + 0.5)) for i in range(TRIG_N)
)
if hashlib.sha256(struct.pack("<4096i", *SIN_LUT)).hexdigest() != TRIG_LUT_SHA256:  # pragma: no cover
    raise RuntimeError("TRIG_LUT_4096 does not match its locked digest on this platform")


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{label} must be a finite number")
    return out


def _lut_index(theta: float) -> int:
    return math.floor((_number(theta, "theta") / TAU) * TRIG_N + 0.5) & (TRIG_N - 1)


def lut_sin(theta: float) -> float:
    """sin(theta) from the shared table: nearest entry, period 2*pi."""
    return SIN_LUT[_lut_index(theta)] / TRIG_SCALE


def lut_cos(theta: float) -> float:
    """cos(theta) from the same table, a quarter turn ahead."""
    return SIN_LUT[(_lut_index(theta) + TRIG_N // 4) & (TRIG_N - 1)] / TRIG_SCALE


def quantize_u6(value: float) -> int:
    """Half-up quantization to an integer count of 1e-6 units."""
    return math.floor(_number(value, "value") * 1000000.0 + 0.5)


def snap_u6(value: float) -> float:
    """`value` moved onto the 1e-6 grid. Signed structures hold only grid numbers, so that the
    integer counts a digest is taken over say everything about them."""
    return quantize_u6(value) / 1000000.0


def sin_pi_exact(x: float) -> float:
    """|sin(pi*x)| up to sign, from IEEE-754 arithmetic alone (degree-17 Horner form).

    `x` is reduced to u = x - floor(x + 0.5) in [-0.5, 0.5]; the sign of the integer part is
    dropped, which is right only for callers that square the result (the contour amplitude).
    The nearest-entry table is useless here: within 1/4096 of an integer it returns zero.
    """
    x = _number(x, "x")
    u = x - math.floor(x + 0.5)
    t = math.pi * u
    t2 = t * t
    return t * (1 - t2 / 6 * (1 - t2 / 20 * (1 - t2 / 42 * (1 - t2 / 72 * (1 - t2 / 110 * (
        1 - t2 / 156 * (1 - t2 / 210 * (1 - t2 / 272))))))))


def prf_unit(seed_hex: str, tag: str) -> float:
    """A uniform value in [0, 1) bound to `seed_hex` and `tag`."""
    if not isinstance(seed_hex, str) or not isinstance(tag, str):
        raise ValueError("seed_hex and tag must be strings")
    digest = hashlib.sha256(f"{seed_hex}:{tag}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


# ---------------------------------------------------------------------------
# Reference frames
# ---------------------------------------------------------------------------

_FRAME_KEYS = ("name", "parent", "x", "y", "z", "rx_deg", "ry_deg", "rz_deg", "scale")
_FRAME_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
_HEX64_RE = re.compile(r"[0-9a-f]{64}")
_HEX128_RE = re.compile(r"[0-9a-f]{128}")
MAX_FRAMES = 64

OPTICAL_FRAME_NAMES = ("iris.0", "iris.1")
_DEFAULT_FRAMES = (
    ("root", None, 0.0, 1.0),
    ("iris.0", "root", -0.2735, 1.0),
    ("iris.1", "root", 0.2735, 1.0),
)
_FRAME_RANGES = (("x", 1.0), ("y", 1.0), ("z", 1.0), ("rx_deg", 360.0), ("ry_deg", 360.0), ("rz_deg", 360.0))


def _plain(value: Any, kind: type, label: str) -> Any:
    if type(value) is not kind:
        raise ValueError(f"{label} must be a plain {kind.__name__}")
    return value


def _clean(value: float) -> float:
    return 0.0 if value == 0.0 else value


@dataclass(frozen=True)
class ReferenceFrame3D:
    """A tree of named frames; each frame is a similarity transform relative to its parent."""

    frames: tuple[tuple[Any, ...], ...]
    optical_frames: tuple[str, ...]

    def __post_init__(self) -> None:
        frames = tuple(tuple(frame) for frame in self.frames)
        if not 1 <= len(frames) <= MAX_FRAMES:
            raise ValueError(f"skeleton_3d holds 1..{MAX_FRAMES} frames")
        seen: list[str] = []
        clean: list[tuple[Any, ...]] = []
        for frame in frames:
            if len(frame) != len(_FRAME_KEYS):
                raise ValueError("a frame is (name, parent, x, y, z, rx_deg, ry_deg, rz_deg, scale)")
            name, parent = frame[0], frame[1]
            if not isinstance(name, str) or not _FRAME_NAME_RE.fullmatch(name):
                raise ValueError(f"invalid frame name {name!r}")
            if name in seen:
                raise ValueError(f"duplicate frame {name!r}")
            if parent is None:
                if seen:
                    raise ValueError("only the first frame is the root")
            elif parent not in seen:
                raise ValueError(f"frame {name!r} names a parent that does not come before it")
            numbers = tuple(snap_u6(_number(value, f"frame {name}.{key}"))
                            for key, value in zip(_FRAME_KEYS[2:], frame[2:]))
            for (key, limit), value in zip(_FRAME_RANGES, numbers):
                if abs(value) > limit:
                    raise ValueError(f"frame {name!r} {key} must lie within +/-{limit}")
            if not 0.0001 <= numbers[-1] <= 4.0:
                raise ValueError(f"frame {name!r} scale must lie in [0.0001, 4]")
            seen.append(name)
            clean.append((name, parent, *numbers))
        optical = tuple(self.optical_frames)
        if len(optical) > 2 or len(set(optical)) != len(optical) or any(name not in seen for name in optical):
            raise ValueError("optical_frames names the frame of eye 0 and of eye 1, each an existing frame")
        object.__setattr__(self, "frames", tuple(clean))
        object.__setattr__(self, "optical_frames", optical)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(frame[0] for frame in self.frames)

    def to_dict(self) -> dict[str, Any]:
        return {
            "frames": [dict(zip(_FRAME_KEYS, frame)) for frame in self.frames],
            "optical_frames": list(self.optical_frames),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "ReferenceFrame3D":
        raw = _plain(raw, dict, "skeleton_3d")
        if set(raw) != {"frames", "optical_frames"}:
            raise ValueError("skeleton_3d holds exactly frames and optical_frames")
        frames = []
        for item in _plain(raw["frames"], list, "skeleton_3d.frames"):
            item = _plain(item, dict, "a frame")
            if set(item) != set(_FRAME_KEYS):
                raise ValueError(f"a frame holds exactly {', '.join(_FRAME_KEYS)}")
            frames.append(tuple(item[key] for key in _FRAME_KEYS))
        optical = _plain(raw["optical_frames"], list, "skeleton_3d.optical_frames")
        return cls(frames=tuple(frames), optical_frames=tuple(optical))


def default_reference_frame() -> ReferenceFrame3D:
    """A root and one frame per eye, the eyes where the frozen portrait puts them."""
    return ReferenceFrame3D(
        frames=tuple((name, parent, x, 0.0, 0.0, 0.0, 0.0, 0.0, scale) for name, parent, x, scale in _DEFAULT_FRAMES),
        optical_frames=OPTICAL_FRAME_NAMES,
    )


# ---------------------------------------------------------------------------
# Genome
# ---------------------------------------------------------------------------

GENOME_SCHEMA = "iris-genome-v2"
ATLAS_ID = "atlas-natural-v7"
# SHA-256 of the canonical atlas spec document (`atlas-natural-v7.spec.json`, 720 bytes) that the
# projection slice derives from the frozen `atlas.mjs`; both of its runtimes export the same value.
ATLAS_SPEC_SHA256 = "ccef2b4eb61f478448fe5321af908127933727f8cee98bc6e34ed6c34dba7eb3"


def _seed_words(seed_hex: str) -> tuple[int, ...]:
    if not isinstance(seed_hex, str) or not _HEX64_RE.fullmatch(seed_hex):
        raise ValueError("seed_hex must be 64 lowercase hex characters")
    return tuple(int(seed_hex[4 * i:4 * i + 4], 16) for i in range(16))


def _unit(x: float) -> float:
    return min(1.0, max(0.0, x))


CONTOUR_KEYS = ("tilt", "core", "aspect", "lift", "slant", "inward", "outward", "neck", "lip", "foot",
                "a3", "b3", "a4", "b4", "a5", "b5", "a6", "b6", "warp", "edge")
SAMPLE_KEYS = ("longitude", "v", "turn", "span", "phase", "curl", "haze", "grain", "cut", "mist", "mineral",
               "growth", "stain", "salt", "bloom")
MEASURE_KEYS = ("rare", "heart", "label", "m")
DRIFT_KEYS = ("u", "s", "drift")
GENE_KEYS = CONTOUR_KEYS + SAMPLE_KEYS + MEASURE_KEYS + DRIFT_KEYS
_LOBE_LABELS = ("", "", "", "三叶", "四芒", "五星", "六瓣")
LABEL_REGULAR, LABEL_HEART, LABEL_PAIRED = "圆椭圆", "爱心", "双瓣"


def _contour(seed_hex: str) -> dict[str, float]:
    """The frozen `contour(seed)`: every coefficient takes part in every outline.

    Each circular seed coordinate is a translated fraction modulo one; its chord length gives a
    regularized inverse-square-root amplitude with a long continuum of intermediate values. There
    is no winner, no shape index and no shape-dependent path.
    """
    v = tuple((word + 0.5) / 65536 for word in _seed_words(seed_hex))

    def amp(j: int, k: int, c: float) -> float:
        x = v[j] + v[k] / 65536 + v[14] + (j - 8) * v[15]
        d = sin_pi_exact(x) / math.pi
        return c / math.sqrt(c * c + math.sqrt(d * d + 1e-20))

    p, b, c = amp(8, 9, 0.0082), amp(9, 10, 0.0068), amp(10, 11, 0.0068)
    d, e = amp(11, 12, 0.0068), amp(12, 13, 0.0068)
    return {
        "tilt": (v[13] - 0.5) * 0.32, "core": 0.279 + 0.045 * v[6],
        "aspect": 0.91 + 0.11 * v[7] + p * (-0.08 + 0.38 * v[14]),
        "lift": p * (0.22 + 0.13 * v[15]), "slant": p * (v[4] - 0.5) * 0.206,
        "inward": p * (0.85 + 0.61 * v[5]), "outward": p * (0.33 + 0.34 * v[9]),
        "neck": 1 + 2.4 * v[11], "lip": 3 + 8 * v[10], "foot": 1.6 + 3.2 * v[12],
        "a3": TAU * v[13], "b3": b * (0.20 + 0.10 * v[7]), "a4": TAU * v[14], "b4": c * (0.24 + 0.11 * v[15]),
        "a5": TAU * v[15], "b5": d * (0.23 + 0.13 * v[4]), "a6": TAU * v[6], "b6": e * (0.20 + 0.12 * v[14]),
        "warp": 0.19 * (v[5] - 0.5), "edge": 0.62 + 0.47 * v[8],
    }


def _radius(g: Mapping[str, Any], t: float) -> float:
    """The frozen `radius(g, t)` on the shared table: one smooth closed curve, positive for every coefficient."""
    a = t + TAU / 4 - g["tilt"]
    x, y = lut_cos(a), lut_sin(a)
    # Opposing curvature terms use chord length in the local polar frame.
    u, v = 1 - x, 1 + x
    axis = (g["lift"] * x + g["slant"] * 2 * x * y
            - g["inward"] / (1 + g["neck"] * math.sqrt(2 * u + 0.0001) + g["lip"] * u)
            + g["outward"] / (1 + g["foot"] * math.sqrt(2 * v + 0.0004) + 2 * v))
    q = a + g["warp"] * 2 * x * y
    f = (g["b3"] * lut_cos(3 * q + g["a3"]) + g["b4"] * lut_cos(4 * q + g["a4"])
         + g["b5"] * lut_cos(5 * q + g["a5"]) + g["b6"] * lut_cos(6 * q + g["a6"]))
    h = axis + f + g["edge"] * f * f
    # The smooth radial bound stays positive even with all modes aligned.
    return g["core"] * (1 + h / math.sqrt(1 + 1.6 * h * h)) / math.sqrt(x * x + y * y / (g["aspect"] * g["aspect"]))


def _describe(g: Mapping[str, Any]) -> dict[str, Any]:
    """The frozen `describe(g)`: measure the drawn contour only. Nothing measured here feeds back into `_radius`."""
    mean = power = left = right = tip = 0.0
    cleft = math.inf
    cos_sum = [0.0] * 7
    sin_sum = [0.0] * 7
    for i in range(64):
        a = TAU * i / 64
        r = _radius(g, TAU * (i / 64 - 0.25))
        height = r * lut_cos(a)
        mean += r
        power += r * r
        for k in range(2, 7):
            cos_sum[k] += r * lut_cos(k * a)
            sin_sum[k] += r * lut_sin(k * a)
        if i <= 2 or i >= 62:
            cleft = min(cleft, height)
        if 3 <= i <= 13:
            right = max(right, height)
        if 51 <= i <= 61:
            left = max(left, height)
        if 29 <= i <= 35:
            tip = max(tip, -height)
    norm = mean / 64
    residual = math.sqrt(max(0.0, 2 * (64 * power / (mean * mean) - 1)
                             - 4 * (cos_sum[2] * cos_sum[2] + sin_sum[2] * sin_sum[2]) / (mean * mean)))
    lobes = 3
    for k in range(4, 7):
        if cos_sum[k] * cos_sum[k] + sin_sum[k] * sin_sum[k] > cos_sum[lobes] * cos_sum[lobes] + sin_sum[lobes] * sin_sum[lobes]:
            lobes = k
    # Refine both axial extrema, so that a tilted cusp between samples does not read shallower than the same cusp straight on.
    for i in range(-8, 9):
        if i % 4:
            a = TAU * i / 256
            cleft = min(cleft, _radius(g, a - TAU / 4) * lut_cos(a))
            tip = max(tip, _radius(g, a + TAU / 4) * lut_cos(a))
    notch = (min(left, right) - cleft) / norm
    narrow = math.sqrt(cos_sum[lobes] * cos_sum[lobes] + sin_sum[lobes] * sin_sum[lobes]) * 2 / mean
    paired = notch > 0.15 and (lobes == 3 or narrow < 0.79 * residual)
    heart = paired and notch > 0.275 and tip > 0.99 * norm and abs(left - right) < 0.21 * norm
    strength = max(residual / 0.15, notch / 0.229)
    rare = strength >= 1
    label = LABEL_HEART if heart else LABEL_REGULAR if not rare else LABEL_PAIRED if paired else _LOBE_LABELS[lobes]
    return {"rare": rare, "heart": heart, "label": label, "m": _unit(strength * 0.5)}


def _gene(seed_hex: str) -> dict[str, Any]:
    """The frozen `gene(seed)`: contour, sampling parameters, the contour's measurements, the off-axis drift."""
    words = _seed_words(seed_hex)
    p = tuple(word / 65536 for word in words)
    g: dict[str, Any] = dict(_contour(seed_hex))
    g.update({
        "longitude": p[0], "v": p[1], "turn": TAU * p[2], "span": 0.021 + 0.031 * p[3],
        "phase": TAU * p[13], "curl": 0.34 * (p[14] - 0.5), "haze": p[4], "grain": p[7], "cut": p[8],
        "mist": p[9], "mineral": p[10], "growth": p[11], "stain": p[12],
        "salt": int(seed_hex[-8:], 16), "bloom": p[15],
    })
    g.update(_describe(g))
    drift = _unit(1 / (1 + ((p[5] - 0.5) / 0.0125) ** 4))
    g.update({"u": g["longitude"], "s": g["span"] * (1 + 1.38 * drift), "drift": drift})
    return g


@dataclass(frozen=True)
class IrisGenome:
    """Everything an iris is, as a pure function of its 256-bit seed.

    `gene` holds the frozen look's keys (`GENE_KEYS`); `to_dict()` lays them flat beside the
    schema, the seed and the digests of the atlas and of the trig table they were derived with.
    """

    seed_hex: str
    gene: dict[str, Any]
    atlas_id: str = ATLAS_ID
    atlas_spec_sha256: str = ATLAS_SPEC_SHA256
    trig_lut_sha256: str = TRIG_LUT_SHA256
    schema: str = GENOME_SCHEMA

    def __getitem__(self, key: str) -> Any:
        return self.gene[key]

    @property
    def label(self) -> str:
        return self.gene["label"]

    @property
    def rare(self) -> bool:
        return self.gene["rare"]

    @property
    def heart(self) -> bool:
        return self.gene["heart"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema, "seed_hex": self.seed_hex, "atlas_id": self.atlas_id,
            "atlas_spec_sha256": self.atlas_spec_sha256, "trig_lut_sha256": self.trig_lut_sha256,
            **{key: self.gene[key] for key in GENE_KEYS},
        }


def derive_iris_genome(seed_hex: str) -> IrisGenome:
    """The genome of `seed_hex`: one smooth polar contour, what it measures as, and the iris sampling parameters."""
    return IrisGenome(seed_hex=seed_hex, gene=_gene(seed_hex))


def _gene_of(genome: Any) -> Mapping[str, Any]:
    if isinstance(genome, IrisGenome):
        return genome.gene
    if isinstance(genome, Mapping):
        return genome
    raise ValueError("genome must be an IrisGenome or its dict form")


def eval_pupil_radius(genome: Any, theta: float) -> float:
    """Pupil radius at polar angle `theta` (iris radius 1), evaluated through the shared trig table."""
    return _radius(_gene_of(genome), _number(theta, "theta"))


def describe_pupil_contour(genome: Any) -> dict[str, Any]:
    """`rare`, `heart`, `label` and strength `m` of the contour as drawn. A measurement, never an input."""
    return _describe(_gene_of(genome))


def _random2(i: int, j: int, s: int) -> float:
    """The frozen integer hash (`Math.imul` arithmetic) as a fraction in [0, 1)."""
    a = ((i * 0x7FEB352D) ^ (j * 0x846CA68B) ^ s) & 0xFFFFFFFF
    a = ((a ^ (a >> 16)) * 0x9E3779B1) & 0xFFFFFFFF
    return (a ^ (a >> 13)) / 4294967296


def _value(t: float, n: int, s: int) -> float:
    """Periodic value noise with `n` cells per turn."""
    x = t * n
    i = math.floor(x)
    a = x - i
    w = a * a * (3 - 2 * a)
    return _random2(i % n, n, s) * (1 - w) + _random2((i + 1) % n, n, s) * w


def eval_iris_ray(genome: Any, theta: float) -> dict[str, float]:
    """The frozen `ray(g, t)`: what one radial line of the iris carries from the pupil edge to the limb."""
    g = _gene_of(genome)
    t = _number(theta, "theta")
    a = t + g["phase"]
    q = a / TAU + 0.018 * lut_sin(3 * a + g["turn"]) + 0.008 * lut_sin(5 * a)
    salt = g["salt"]
    wide, slim = _value(q, 13, salt), _value(q, 45, salt)
    cut, grain = _value(q, 105, salt), _value(q, 211, salt)
    return {
        "t": t, "edge": _radius(g, t), "k": 0.041 * lut_sin(5 * a) + 0.019 * lut_sin(9 * a + g["turn"]),
        "twist": g["curl"] + 0.028 * lut_sin(4 * a), "q": q, "wide": wide, "slim": slim, "cut": cut, "grain": grain,
        "tip": 0.18 + 0.34 * g["growth"] + 0.19 * wide + 0.093 * (slim - 0.5) + 0.037 * (cut - 0.5),
        "tint": lut_sin(2 * a + 0.72 * lut_sin(3 * a) + g["turn"]),
    }


def eval_atlas_uv(genome: Any, line: Mapping[str, float], f: float) -> tuple[float, float]:
    """The frozen `uv(g, line, f)`: where on the atlas the point a fraction `f` along `line` takes its dye."""
    g = _gene_of(genome)
    f = _number(f, "f")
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


# ---------------------------------------------------------------------------
# Skin: the signed, immutable base of one identity
# ---------------------------------------------------------------------------

SKIN_SCHEMA = "iris-skin-v2"
_SKIN_SIGN_DOMAIN = b"ghost-bot-v2:avatar:iris-skin:v2:"
_SKIN_KEYS = frozenset({
    "schema", "pubkey_hex", "seed_hex", "iris_genome", "skeleton_3d", "bound_asset_opt",
    "witness_ext", "skin_hash", "signature_hex",
})
_MAX_EXT_BYTES = 16384


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("utf-8")


def _json_tree(value: Any, label: str, depth: int = 0) -> Any:
    """A copy of `value` if it is plain JSON (dict, list, str, int, float, bool, None), floats on the 1e-6 grid."""
    if depth > 16:
        raise ValueError(f"{label} is nested too deeply")
    if value is None or type(value) in (bool, str):
        return value
    if type(value) is int:
        return value
    if type(value) is float:
        return snap_u6(_number(value, label))
    if type(value) is list:
        return [_json_tree(item, label, depth + 1) for item in value]
    if type(value) is dict:
        out = {}
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError(f"{label} keys must be strings")
            out[key] = _json_tree(item, f"{label}.{key}", depth + 1)
        return out
    raise ValueError(f"{label} must be plain JSON, not {type(value).__name__}")


def _quantized(value: Any) -> Any:
    """`value` with every float replaced by its count of 1e-6 units, so a digest of it reads the same anywhere."""
    if type(value) is float:
        return quantize_u6(value)
    if type(value) is list:
        return [_quantized(item) for item in value]
    if type(value) is dict:
        return {key: _quantized(item) for key, item in value.items()}
    return value


_MEDIUM_URI_RE = re.compile(r"(?:https://[A-Za-z0-9._~:/?#@!$&()*+,;=%\-]{1,480}|[A-Za-z0-9._\-/]{1,256})")


def _bound_asset(raw: Any) -> dict[str, dict[str, str]] | None:
    """A custom likeness bound to the identity: named media, each a mime type and the digest of its bytes.

    The bytes live elsewhere (`uri` is optional and never inline); the skin signs their digests.
    """
    if raw is None:
        return None
    raw = _plain(raw, dict, "bound_asset_opt")
    if not 1 <= len(raw) <= 8:
        raise ValueError("bound_asset_opt holds 1..8 named media")
    out: dict[str, dict[str, str]] = {}
    for name in sorted(raw):
        if type(name) is not str or not _FRAME_NAME_RE.fullmatch(name):
            raise ValueError(f"bound_asset_opt has an unusable medium name {name!r}")
        medium = _plain(raw[name], dict, f"bound_asset_opt.{name}")
        if not {"mime", "sha256"} <= set(medium) <= {"mime", "sha256", "uri"}:
            raise ValueError(f"bound_asset_opt.{name} holds mime, sha256 and optionally uri")
        if type(medium["mime"]) is not str or medium["mime"] not in SAFE_ASSET_MIMES:
            raise ValueError(f"bound_asset_opt.{name}.mime is not an accepted image type")
        if type(medium["sha256"]) is not str or not _HEX64_RE.fullmatch(medium["sha256"]):
            raise ValueError(f"bound_asset_opt.{name}.sha256 must be 64 lowercase hex characters")
        entry = {"mime": medium["mime"], "sha256": medium["sha256"]}
        if "uri" in medium:
            if type(medium["uri"]) is not str or not _MEDIUM_URI_RE.fullmatch(medium["uri"]):
                raise ValueError(f"bound_asset_opt.{name}.uri must be a relative path or an https URL")
            entry["uri"] = medium["uri"]
        out[name] = entry
    return out


def _witness(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    out = _json_tree(_plain(raw, dict, "witness_ext"), "witness_ext")
    if len(_canonical(_quantized(out))) > _MAX_EXT_BYTES:
        raise ValueError(f"witness_ext is larger than {_MAX_EXT_BYTES} bytes")
    return out


@dataclass(frozen=True)
class IrisSkin:
    """The base an identity is born with: its key, its seed, the iris that follows from the seed, its frames.

    Nothing worn is part of it. `skin_hash` covers every field but the genome's numbers, which
    are recomputed from `seed_hex` on verification; `signature_hex` is the key's signature over it.
    """

    pubkey_hex: str
    seed_hex: str
    iris_genome: IrisGenome
    skeleton_3d: ReferenceFrame3D
    bound_asset_opt: dict[str, dict[str, str]] | None
    skin_hash: str
    signature_hex: str
    witness_ext: dict[str, Any] | None = None
    schema: str = SKIN_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        out = {
            "schema": self.schema, "pubkey_hex": self.pubkey_hex, "seed_hex": self.seed_hex,
            "iris_genome": self.iris_genome.to_dict(), "skeleton_3d": self.skeleton_3d.to_dict(),
            "bound_asset_opt": None if self.bound_asset_opt is None else _bound_asset(self.bound_asset_opt),
            "skin_hash": self.skin_hash, "signature_hex": self.signature_hex,
        }
        if self.witness_ext is not None:  # the extension slot appears only when it is used
            out["witness_ext"] = _json_tree(self.witness_ext, "witness_ext")
        return out

    @classmethod
    def from_dict(cls, raw: Any) -> "IrisSkin":
        """Rebuild a skin from its dict form and verify it; raises ValueError on anything that does not hold."""
        raw = _plain(raw, dict, "skin")
        if not _SKIN_KEYS - {"witness_ext"} <= set(raw) <= _SKIN_KEYS:
            raise ValueError("skin holds " + ", ".join(sorted(_SKIN_KEYS)) + " (witness_ext only when used)")
        for key, pattern in (("pubkey_hex", _HEX64_RE), ("seed_hex", _HEX64_RE), ("skin_hash", _HEX64_RE),
                             ("signature_hex", _HEX128_RE)):
            if type(raw[key]) is not str or not pattern.fullmatch(raw[key]):
                raise ValueError(f"skin.{key} is not lowercase hex of the right length")
        if raw["schema"] != SKIN_SCHEMA:
            raise ValueError(f"skin.schema must be {SKIN_SCHEMA!r}")
        genome = derive_iris_genome(raw["seed_hex"])
        skin = cls(
            pubkey_hex=raw["pubkey_hex"], seed_hex=raw["seed_hex"], iris_genome=genome,
            skeleton_3d=ReferenceFrame3D.from_dict(raw["skeleton_3d"]),
            bound_asset_opt=_bound_asset(raw["bound_asset_opt"]), witness_ext=_witness(raw.get("witness_ext")),
            skin_hash=raw["skin_hash"], signature_hex=raw["signature_hex"],
        )
        if skin.to_dict() != raw:
            raise ValueError("skin carries a genome that is not its seed's, or a number off the 1e-6 grid")
        if not verify_iris_skin(skin):
            raise ValueError("skin does not verify")
        return skin


def _skin_hash(pubkey_hex: str, seed_hex: str, genome: IrisGenome, skeleton: ReferenceFrame3D,
               bound: dict[str, dict[str, str]] | None, witness: dict[str, Any] | None) -> str:
    body = {
        "schema": SKIN_SCHEMA, "pubkey_hex": pubkey_hex, "seed_hex": seed_hex,
        "genome": {"schema": genome.schema, "atlas_id": genome.atlas_id,
                   "atlas_spec_sha256": genome.atlas_spec_sha256, "trig_lut_sha256": genome.trig_lut_sha256},
        "skeleton_3d": _quantized(skeleton.to_dict()), "bound_asset_opt": bound,
        "witness_ext": _quantized(witness),
    }
    return hashlib.sha256(_canonical(body)).hexdigest()


def create_iris_skin(
    private_seed: bytes,
    *,
    skeleton_3d: ReferenceFrame3D | None = None,
    bound_asset_opt: dict[str, dict[str, str]] | None = None,
    witness_ext: dict[str, Any] | None = None,
) -> IrisSkin:
    """Issue the skin of the key behind `private_seed`, offline: no server, no chain, no clock."""
    pubkey = public_key_from_seed(private_seed)
    seed_hex = derive_birth_seed(pubkey)
    genome = derive_iris_genome(seed_hex)
    skeleton = default_reference_frame() if skeleton_3d is None else skeleton_3d
    if not isinstance(skeleton, ReferenceFrame3D):
        raise ValueError("skeleton_3d must be a ReferenceFrame3D")
    bound = _bound_asset(bound_asset_opt)
    witness = _witness(witness_ext)
    skin_hash = _skin_hash(pubkey.hex(), seed_hex, genome, skeleton, bound, witness)
    signature = ed25519_sign(private_seed, _SKIN_SIGN_DOMAIN + bytes.fromhex(skin_hash))
    return IrisSkin(
        pubkey_hex=pubkey.hex(), seed_hex=seed_hex, iris_genome=genome, skeleton_3d=skeleton,
        bound_asset_opt=bound, witness_ext=witness, skin_hash=skin_hash, signature_hex=signature.hex(),
    )


def verify_iris_skin(skin: Any) -> bool:
    """True only if every field of `skin` is what its key signed. Accepts an IrisSkin or its dict form; never raises."""
    try:
        if type(skin) is dict:
            IrisSkin.from_dict(skin)
            return True
        if not isinstance(skin, IrisSkin) or skin.schema != SKIN_SCHEMA:
            return False
        for value, pattern in ((skin.pubkey_hex, _HEX64_RE), (skin.seed_hex, _HEX64_RE),
                               (skin.skin_hash, _HEX64_RE), (skin.signature_hex, _HEX128_RE)):
            if type(value) is not str or not pattern.fullmatch(value):
                return False
        pubkey = bytes.fromhex(skin.pubkey_hex)
        if derive_birth_seed(pubkey) != skin.seed_hex:
            return False
        if not isinstance(skin.iris_genome, IrisGenome) or skin.iris_genome != derive_iris_genome(skin.seed_hex):
            return False
        if not isinstance(skin.skeleton_3d, ReferenceFrame3D):
            return False
        skeleton = ReferenceFrame3D(frames=skin.skeleton_3d.frames, optical_frames=skin.skeleton_3d.optical_frames)
        bound = _bound_asset(skin.bound_asset_opt)
        witness = _witness(skin.witness_ext)
        if skeleton != skin.skeleton_3d or bound != skin.bound_asset_opt or witness != skin.witness_ext:
            return False
        if _skin_hash(skin.pubkey_hex, skin.seed_hex, skin.iris_genome, skeleton, bound, witness) != skin.skin_hash:
            return False
        return ed25519_verify(pubkey, _SKIN_SIGN_DOMAIN + bytes.fromhex(skin.skin_hash),
                              bytes.fromhex(skin.signature_hex))
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return False
