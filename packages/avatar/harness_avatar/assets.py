"""Unique open digital assets and what a skin wears.

Pure Python 3.11+ standard library. An asset is structured geometry (layers of closed
ellipses and beziers) signed by whoever made it and handed on by signed transfers. There is
no list of categories or slots: a contact lens, a hat and a tattoo are the same kind of
thing, told apart only by their geometry and by where they are mounted. Wearing never
touches the skin: mounts live beside it, so taking everything off gives back the native iris.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import re
from typing import Any

from .embodiment import ed25519_sign, ed25519_verify, public_key_from_seed
from .iris import IrisSkin, quantize_u6, snap_u6, verify_iris_skin

ASSET_SCHEMA = "digital-asset-v1"
MOUNT_STATE_SCHEMA = "skin-mount-v2"

MAX_LAYERS = 32
MAX_SHAPES = 256
MAX_SEGMENTS = 128
COORD_LIMIT = 600.0
MAX_PAYLOADS = 16
MAX_RECIPE_PARAMS = 64
MAX_TRANSFERS = 1024
MAX_MOUNTS = 64

_MINT_DOMAIN = b"ghost-bot-v2:avatar:asset:mint:v1:"
_TRANSFER_DOMAIN = b"ghost-bot-v2:avatar:asset:transfer:v1:"
_INSTANCE_DOMAIN = b"ghost-bot-v2:avatar:asset:instance:v1:"

_HEX64_RE = re.compile(r"[0-9a-f]{64}")
_HEX128_RE = re.compile(r"[0-9a-f]{128}")
_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}")
_NONCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,127}")
# Names a renderer written in JavaScript would resolve on every object; an asset is never called one of them.
RESERVED_IDS = frozenset({
    "__proto__", "constructor", "prototype", "toString", "valueOf", "hasOwnProperty", "isPrototypeOf",
    "propertyIsEnumerable", "toLocaleString", "__defineGetter__", "__defineSetter__", "__lookupGetter__",
    "__lookupSetter__",
})
BLEND_MODES = ("normal", "tint", "screen", "multiply", "overlay", "replace")
_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
_VERSION_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z_.-]{0,31}")
_FILL_RE = re.compile(r"#[0-9a-fA-F]{6}")
_TEXT_RE = re.compile(r"[A-Za-z0-9_.:@#+\- ]{0,128}")
_PATH_DATA_RE = re.compile(r"\s*[MmLlHhVvCcSsQqTtAaZz]\s*[-+.0-9]")
_POLLUTION_KEYS = frozenset({"__proto__", "constructor", "prototype"})

_LAYER_KEYS = frozenset({"z", "shapes", "opacity", "eye_targets", "transform", "jitter"})
_PLACEMENT_KEYS = ("x", "y", "turn", "scale")
_TRANSFORM_RANGE = {"x": (-600.0, 600.0), "y": (-600.0, 600.0), "turn": (-360.0, 360.0), "scale": (0.01, 8.0)}
_JITTER_RANGE = {"x": (0.0, 60.0), "y": (0.0, 60.0), "turn": (0.0, 45.0), "scale": (0.0, 0.5)}
_SEGMENT_POINTS = {"line": (), "quad": ("c1",), "cubic": ("c1", "c2")}
_DESCRIPTOR_KEYS = frozenset({"layers", "recipe", "eye_targets"})
_RECIPE_KEYS = frozenset({"recipe_id", "recipe_version", "spec_hash", "params", "derived_from"})
_ASSET_KEYS = frozenset({
    "schema", "asset_id", "creator_pubkey", "owner_pubkey", "instance_seed", "content_hash",
    "mint_sig", "transfer_chain", "descriptor", "payloads",
})
_TRANSFER_KEYS = frozenset({"step", "from_pubkey", "to_pubkey", "prev_sig", "nonce", "sig"})
_SIM3_KEYS = ("x", "y", "z", "rx_deg", "ry_deg", "rz_deg", "scale")
_MOUNT_KEYS = frozenset({"asset_id", "frame_name", "transform", "blend_mode", "opacity"})


class AssetError(ValueError):
    """An asset, a transfer or a mount that does not hold."""


class LedgerConflict(AssetError):
    """A claim about an asset that contradicts what the ledger already holds."""


# ---------------------------------------------------------------------------
# Structured geometry
# ---------------------------------------------------------------------------


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("utf-8")


def _counts(value: Any) -> Any:
    """`value` with every float as its count of 1e-6 units: the form digests are taken over."""
    if type(value) is float:
        return quantize_u6(value)
    if type(value) is list:
        return [_counts(item) for item in value]
    if type(value) is dict:
        return {key: _counts(item) for key, item in value.items()}
    return value


def _mapping(value: Any, label: str, allowed: frozenset[str] | None = None,
             required: frozenset[str] = frozenset()) -> dict[str, Any]:
    if type(value) is not dict:
        raise AssetError(f"{label} must be a plain object")
    for key in value:
        if type(key) is not str:
            raise AssetError(f"{label} has a key that is not a string")
        if key in _POLLUTION_KEYS:
            raise AssetError(f"{label} has the forbidden key {key!r}")
        if allowed is not None and key not in allowed:
            raise AssetError(f"{label} has the unknown key {key!r}")
    missing = sorted(required - set(value))
    if missing:
        raise AssetError(f"{label} lacks {', '.join(missing)}")
    return value


def _sequence(value: Any, label: str, least: int, most: int) -> list[Any]:
    if type(value) not in (list, tuple):
        raise AssetError(f"{label} must be a list")
    if not least <= len(value) <= most:
        raise AssetError(f"{label} holds {least}..{most} entries, got {len(value)}")
    return list(value)


def _num(value: Any, label: str, low: float, high: float, *, open_low: bool = False) -> float:
    if type(value) not in (int, float):
        raise AssetError(f"{label} must be a number")
    try:
        out = snap_u6(value)
    except (ValueError, OverflowError) as exc:
        raise AssetError(f"{label} must be a finite number") from exc
    if out < low or out > high or (open_low and out <= low):
        bound = f"({low}, {high}]" if open_low else f"[{low}, {high}]"
        raise AssetError(f"{label} must lie in {bound}")
    return out


def _text(value: Any, label: str, pattern: re.Pattern[str] = _TEXT_RE) -> str:
    """A short identifier-like string. Markup, script and path data have no place in an asset."""
    if type(value) is not str or not pattern.fullmatch(value):
        raise AssetError(f"{label} is not an accepted string")
    if _PATH_DATA_RE.match(value) and pattern is _TEXT_RE:
        raise AssetError(f"{label} looks like raw path data")
    return value


def _hex(value: Any, label: str, pattern: re.Pattern[str] = _HEX64_RE) -> str:
    if type(value) is not str or not pattern.fullmatch(value):
        raise AssetError(f"{label} must be lowercase hex of the right length")
    return value


def _point(value: Any, label: str) -> list[float]:
    pair = _sequence(value, label, 2, 2)
    return [_num(pair[0], f"{label}[0]", -COORD_LIMIT, COORD_LIMIT),
            _num(pair[1], f"{label}[1]", -COORD_LIMIT, COORD_LIMIT)]


def _eye_targets(value: Any, label: str) -> list[int]:
    eyes = _sequence(value, label, 1, 2)
    if any(type(eye) is not int or eye not in (0, 1) for eye in eyes) or len(set(eyes)) != len(eyes):
        raise AssetError(f"{label} must name eye 0, eye 1 or both, each once")
    return sorted(eyes)


def _placement(value: Any, label: str, ranges: dict[str, tuple[float, float]]) -> dict[str, float]:
    raw = _mapping(value, label, frozenset(_PLACEMENT_KEYS))
    return {key: _num(raw[key], f"{label}.{key}", *ranges[key]) for key in _PLACEMENT_KEYS if key in raw}


def _shape(value: Any, label: str) -> dict[str, Any]:
    raw = _mapping(value, label, required=frozenset({"kind", "fill"}))
    kind = raw["kind"]
    if kind == "ellipse":
        _mapping(raw, label, frozenset({"kind", "fill", "cx", "cy", "rx", "ry"}),
                 frozenset({"cx", "cy", "rx", "ry"}))
        out: dict[str, Any] = {
            "kind": "ellipse", "fill": _text(raw["fill"], f"{label}.fill", _FILL_RE),
            "cx": _num(raw["cx"], f"{label}.cx", -COORD_LIMIT, COORD_LIMIT),
            "cy": _num(raw["cy"], f"{label}.cy", -COORD_LIMIT, COORD_LIMIT),
            "rx": _num(raw["rx"], f"{label}.rx", 0.0, COORD_LIMIT, open_low=True),
            "ry": _num(raw["ry"], f"{label}.ry", 0.0, COORD_LIMIT, open_low=True),
        }
        return out
    if kind == "bezier":
        _mapping(raw, label, frozenset({"kind", "fill", "start", "segments"}), frozenset({"start", "segments"}))
        segments = []
        for index, item in enumerate(_sequence(raw["segments"], f"{label}.segments", 1, MAX_SEGMENTS)):
            where = f"{label}.segments[{index}]"
            seg = _mapping(item, where, required=frozenset({"op", "to"}))
            if type(seg["op"]) is not str or seg["op"] not in _SEGMENT_POINTS:
                raise AssetError(f"{where}.op must be line, quad or cubic")
            controls = _SEGMENT_POINTS[seg["op"]]
            _mapping(seg, where, frozenset({"op", "to", *controls}), frozenset(controls))
            entry: dict[str, Any] = {"op": seg["op"]}
            for control in controls:
                entry[control] = _point(seg[control], f"{where}.{control}")
            entry["to"] = _point(seg["to"], f"{where}.to")
            segments.append(entry)
        return {"kind": "bezier", "fill": _text(raw["fill"], f"{label}.fill", _FILL_RE),
                "start": _point(raw["start"], f"{label}.start"), "segments": segments}
    raise AssetError(f"{label}.kind must be ellipse or bezier")


def _layer(value: Any, label: str) -> dict[str, Any]:
    raw = _mapping(value, label, _LAYER_KEYS, frozenset({"z", "shapes"}))
    out: dict[str, Any] = {"z": _num(raw["z"], f"{label}.z", -100.0, 200.0)}
    if "opacity" in raw:
        out["opacity"] = _num(raw["opacity"], f"{label}.opacity", 0.0, 1.0)
    if "eye_targets" in raw:
        out["eye_targets"] = _eye_targets(raw["eye_targets"], f"{label}.eye_targets")
    if "transform" in raw:
        out["transform"] = _placement(raw["transform"], f"{label}.transform", _TRANSFORM_RANGE)
    if "jitter" in raw:
        out["jitter"] = _placement(raw["jitter"], f"{label}.jitter", _JITTER_RANGE)
    out["shapes"] = [_shape(item, f"{label}.shapes[{index}]")
                     for index, item in enumerate(_sequence(raw["shapes"], f"{label}.shapes", 1, MAX_SHAPES))]
    return out


def _asset_id(value: Any, label: str) -> str:
    """A short name that starts with a letter: the one form every renderer of the frozen look accepts."""
    name = _text(value, label, _ID_RE)
    if name in RESERVED_IDS:
        raise AssetError(f"{label} is a reserved name")
    return name


def _derived_from(value: Any, label: str) -> dict[str, str]:
    raw = _mapping(value, label, frozenset({"asset_id", "content_hash"}), frozenset({"asset_id", "content_hash"}))
    return {"asset_id": _asset_id(raw["asset_id"], f"{label}.asset_id"),
            "content_hash": _hex(raw["content_hash"], f"{label}.content_hash")}


def _recipe(value: Any, label: str) -> dict[str, Any]:
    raw = _mapping(value, label, _RECIPE_KEYS, frozenset({"recipe_id", "recipe_version"}))
    version = raw["recipe_version"]
    if type(version) is int:
        if abs(version) >= 2**31:
            raise AssetError(f"{label}.recipe_version is out of range")
    else:
        version = _text(version, f"{label}.recipe_version", _VERSION_RE)
    out: dict[str, Any] = {"recipe_id": _text(raw["recipe_id"], f"{label}.recipe_id", _NAME_RE), "recipe_version": version}
    if "spec_hash" in raw:
        out["spec_hash"] = _hex(raw["spec_hash"], f"{label}.spec_hash")
    if "derived_from" in raw:
        out["derived_from"] = _derived_from(raw["derived_from"], f"{label}.derived_from")
    if "params" in raw:
        params = _mapping(raw["params"], f"{label}.params")
        if len(params) > MAX_RECIPE_PARAMS:
            raise AssetError(f"{label}.params holds at most {MAX_RECIPE_PARAMS} entries")
        clean: dict[str, Any] = {}
        for key in sorted(params):
            where = f"{label}.params.{key}"
            _text(key, f"{where} (name)", _NAME_RE)
            item = params[key]
            if type(item) is bool:
                clean[key] = item
            elif type(item) is str:
                clean[key] = _text(item, where)
            else:
                clean[key] = _num(item, where, -1e9, 1e9)
        out["params"] = clean
    return out


def validate_structured_geometry(descriptor: Any) -> dict[str, Any]:
    """Check an asset descriptor and return its normalized copy, or raise AssetError.

    A descriptor is `layers` (1..32) of closed shapes (at most 256 in all; a bezier has at most
    128 segments and closes on its start), plus an optional `recipe` (which may say what the
    asset was `derived_from`) and optional `eye_targets`. Every key that is not named here is
    refused, and so is every string that is not a short identifier: there is no way to carry
    markup, script or raw path data.
    """
    raw = _mapping(descriptor, "descriptor", _DESCRIPTOR_KEYS, frozenset({"layers"}))
    layers = [_layer(item, f"descriptor.layers[{index}]")
              for index, item in enumerate(_sequence(raw["layers"], "descriptor.layers", 1, MAX_LAYERS))]
    shapes = sum(len(layer["shapes"]) for layer in layers)
    if shapes > MAX_SHAPES:
        raise AssetError(f"descriptor holds {shapes} shapes; the budget is {MAX_SHAPES}")
    out: dict[str, Any] = {"layers": layers}
    if "recipe" in raw:
        out["recipe"] = _recipe(raw["recipe"], "descriptor.recipe")
    if "eye_targets" in raw:
        out["eye_targets"] = _eye_targets(raw["eye_targets"], "descriptor.eye_targets")
    return out


def _payloads(value: Any) -> dict[str, str]:
    """Named content digests. An asset points at bytes kept elsewhere; it never carries them."""
    raw = _mapping({} if value is None else value, "payloads")
    if len(raw) > MAX_PAYLOADS:
        raise AssetError(f"payloads holds at most {MAX_PAYLOADS} entries")
    return {_text(key, "payloads (name)", _NAME_RE): _hex(raw[key], f"payloads.{key}") for key in sorted(raw)}


def _content_hash(descriptor: dict[str, Any], payloads: dict[str, str]) -> str:
    return hashlib.sha256(_canonical({"descriptor": _counts(descriptor), "payloads": payloads})).hexdigest()


# ---------------------------------------------------------------------------
# Assets: mint, transfer, verify
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TransferStep:
    """One signed hand-over: the owner so far gives the asset to `to_pubkey`."""

    step: int
    from_pubkey: str
    to_pubkey: str
    prev_sig: str
    nonce: str
    sig: str

    def to_dict(self) -> dict[str, Any]:
        return {"step": self.step, "from_pubkey": self.from_pubkey, "to_pubkey": self.to_pubkey,
                "prev_sig": self.prev_sig, "nonce": self.nonce, "sig": self.sig}


@dataclass(frozen=True)
class UniqueDigitalAsset:
    """One instance of a made thing: who made it, who holds it, what it is."""

    asset_id: str
    creator_pubkey: str
    owner_pubkey: str
    instance_seed: str
    content_hash: str
    mint_sig: str
    descriptor: dict[str, Any]
    payloads: dict[str, str]
    transfer_chain: tuple[TransferStep, ...] = ()
    schema: str = ASSET_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema, "asset_id": self.asset_id, "creator_pubkey": self.creator_pubkey,
            "owner_pubkey": self.owner_pubkey, "instance_seed": self.instance_seed,
            "content_hash": self.content_hash, "mint_sig": self.mint_sig,
            "transfer_chain": [step.to_dict() for step in self.transfer_chain],
            "descriptor": json.loads(json.dumps(self.descriptor)), "payloads": dict(self.payloads),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "UniqueDigitalAsset":
        """Rebuild an asset from its dict form and verify it; raises AssetError on anything that does not hold."""
        raw = _mapping(raw, "asset", _ASSET_KEYS, _ASSET_KEYS)
        chain = []
        for index, item in enumerate(_sequence(raw["transfer_chain"], "asset.transfer_chain", 0, MAX_TRANSFERS)):
            step = _mapping(item, f"asset.transfer_chain[{index}]", _TRANSFER_KEYS, _TRANSFER_KEYS)
            chain.append(TransferStep(**{key: step[key] for key in _TRANSFER_KEYS}))
        asset = cls(
            asset_id=raw["asset_id"], creator_pubkey=raw["creator_pubkey"], owner_pubkey=raw["owner_pubkey"],
            instance_seed=raw["instance_seed"], content_hash=raw["content_hash"], mint_sig=raw["mint_sig"],
            descriptor=raw["descriptor"], payloads=raw["payloads"], transfer_chain=tuple(chain),
            schema=raw["schema"],
        )
        problem = _asset_problem(asset)
        if problem is not None:
            raise AssetError(problem)
        return replace(asset, descriptor=validate_structured_geometry(asset.descriptor))

    @property
    def uid(self) -> str:
        """What tells this asset from every other: the digest of the statement its maker signed.

        The `asset_id` is a name. Two makers, or one maker twice, may give the same name (and
        the same drawing) to different assets; their uids differ.
        """
        return hashlib.sha256(
            _mint_message(self.asset_id, self.creator_pubkey, self.instance_seed, self.content_hash)
        ).hexdigest()

    def mount_input(self) -> dict[str, Any]:
        """What a renderer needs to draw the asset: its id, its instance seed and its layers."""
        return {"id": self.asset_id, "instance_seed": self.instance_seed,
                "layers": json.loads(json.dumps(self.descriptor["layers"]))}


def _mint_message(asset_id: str, creator_pubkey: str, instance_seed: str, content_hash: str) -> bytes:
    return _MINT_DOMAIN + _canonical({
        "schema": ASSET_SCHEMA, "asset_id": asset_id, "creator_pubkey": creator_pubkey,
        "instance_seed": instance_seed, "content_hash": content_hash,
    })


def _transfer_message(asset: UniqueDigitalAsset, step: int, from_pubkey: str, to_pubkey: str,
                      prev_sig: str, nonce: str) -> bytes:
    return _TRANSFER_DOMAIN + _canonical({
        "asset_id": asset.asset_id, "content_hash": asset.content_hash, "instance_seed": asset.instance_seed,
        "step": step, "from_pubkey": from_pubkey, "to_pubkey": to_pubkey, "prev_sig": prev_sig, "nonce": nonce,
    })


def mint_asset(
    creator_seed: bytes,
    *,
    asset_id: str,
    descriptor: Any,
    payloads: Any = None,
    instance_seed: str | None = None,
) -> UniqueDigitalAsset:
    """Make one asset, signed by its maker, who is its first owner."""
    creator = public_key_from_seed(creator_seed).hex()
    asset_id = _asset_id(asset_id, "asset_id")
    clean = validate_structured_geometry(descriptor)
    held = _payloads(payloads)
    content_hash = _content_hash(clean, held)
    if instance_seed is None:
        instance_seed = hashlib.sha256(
            _INSTANCE_DOMAIN + bytes.fromhex(creator) + asset_id.encode() + bytes.fromhex(content_hash)
        ).hexdigest()
    instance_seed = _hex(instance_seed, "instance_seed")
    mint_sig = ed25519_sign(creator_seed, _mint_message(asset_id, creator, instance_seed, content_hash)).hex()
    return UniqueDigitalAsset(
        asset_id=asset_id, creator_pubkey=creator, owner_pubkey=creator, instance_seed=instance_seed,
        content_hash=content_hash, mint_sig=mint_sig, descriptor=clean, payloads=held,
    )


def transfer_asset(asset: UniqueDigitalAsset, owner_seed: bytes, to_pubkey: str, *, nonce: str) -> UniqueDigitalAsset:
    """Hand `asset` on to `to_pubkey`. Only its current owner's key produces a transfer that verifies."""
    problem = _asset_problem(asset)
    if problem is not None:
        raise AssetError(problem)
    sender = public_key_from_seed(owner_seed).hex()
    if sender != asset.owner_pubkey:
        raise AssetError("only the current owner transfers an asset")
    to_pubkey = _hex(to_pubkey, "to_pubkey")
    if to_pubkey == sender:
        raise AssetError("an asset is not transferred to its own owner")
    nonce = _text(nonce, "nonce", _NONCE_RE)
    if any(step.nonce == nonce for step in asset.transfer_chain):
        raise AssetError("this asset has already used that nonce")
    if len(asset.transfer_chain) >= MAX_TRANSFERS:
        raise AssetError(f"an asset changes hands at most {MAX_TRANSFERS} times")
    prev_sig = asset.transfer_chain[-1].sig if asset.transfer_chain else asset.mint_sig
    number = len(asset.transfer_chain) + 1
    sig = ed25519_sign(owner_seed, _transfer_message(asset, number, sender, to_pubkey, prev_sig, nonce)).hex()
    step = TransferStep(step=number, from_pubkey=sender, to_pubkey=to_pubkey, prev_sig=prev_sig, nonce=nonce, sig=sig)
    return replace(asset, owner_pubkey=to_pubkey, transfer_chain=(*asset.transfer_chain, step))


def _asset_problem(asset: Any) -> str | None:
    """Why `asset` does not hold, or None when every field is what its signatures say."""
    try:
        if not isinstance(asset, UniqueDigitalAsset):
            return "not an asset"
        if asset.schema != ASSET_SCHEMA:
            return f"schema must be {ASSET_SCHEMA!r}"
        _asset_id(asset.asset_id, "asset_id")
        for label in ("creator_pubkey", "owner_pubkey", "instance_seed", "content_hash"):
            _hex(getattr(asset, label), label)
        _hex(asset.mint_sig, "mint_sig", _HEX128_RE)
        clean = validate_structured_geometry(asset.descriptor)
        if clean != asset.descriptor:
            return "descriptor is not in normalized form (unsorted eye targets or a number off the 1e-6 grid)"
        held = _payloads(asset.payloads)
        if held != asset.payloads:
            return "payloads are not in normalized form"
        if _content_hash(clean, held) != asset.content_hash:
            return "content_hash does not match the descriptor and payloads"
        message = _mint_message(asset.asset_id, asset.creator_pubkey, asset.instance_seed, asset.content_hash)
        if not ed25519_verify(bytes.fromhex(asset.creator_pubkey), message, bytes.fromhex(asset.mint_sig)):
            return "mint_sig is not the creator's signature"
        if type(asset.transfer_chain) is not tuple or len(asset.transfer_chain) > MAX_TRANSFERS:
            return "transfer_chain is not a bounded sequence"
        owner, prev_sig, nonces = asset.creator_pubkey, asset.mint_sig, set()
        for number, step in enumerate(asset.transfer_chain, start=1):
            if not isinstance(step, TransferStep) or type(step.step) is not int or step.step != number:
                return f"transfer {number} is out of order"
            _hex(step.from_pubkey, "from_pubkey")
            _hex(step.to_pubkey, "to_pubkey")
            _hex(step.prev_sig, "prev_sig", _HEX128_RE)
            _hex(step.sig, "sig", _HEX128_RE)
            _text(step.nonce, "nonce", _NONCE_RE)
            if step.from_pubkey != owner or step.to_pubkey == owner:
                return f"transfer {number} is not made by the owner at that point"
            if step.prev_sig != prev_sig:
                return f"transfer {number} does not follow the signature before it"
            if step.nonce in nonces:
                return f"transfer {number} reuses a nonce"
            message = _transfer_message(asset, number, step.from_pubkey, step.to_pubkey, step.prev_sig, step.nonce)
            if not ed25519_verify(bytes.fromhex(step.from_pubkey), message, bytes.fromhex(step.sig)):
                return f"transfer {number} is not signed by its sender"
            owner, prev_sig = step.to_pubkey, step.sig
            nonces.add(step.nonce)
        if asset.owner_pubkey != owner:
            return "owner_pubkey is not where the transfer chain ends"
        return None
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError) as exc:
        return str(exc) or type(exc).__name__


def verify_asset(asset: Any) -> bool:
    """True only if `asset` (or its dict form) is exactly what its maker and its owners signed. Never raises."""
    if type(asset) is dict:
        try:
            UniqueDigitalAsset.from_dict(asset)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
            return False
        return True
    return _asset_problem(asset) is None


# ---------------------------------------------------------------------------
# Ledger: every asset has exactly one owner
# ---------------------------------------------------------------------------


class AssetLedger:
    """What is known about who holds what. It only ever learns a longer history of the same asset.

    An asset is known by its `uid`: any number of assets may share an `asset_id`, as the
    parts of different outfits do. Where a uid is asked for, the name of exactly one known
    asset is taken as well (a name has at most 48 characters, a uid has 64); a name that
    several assets carry is refused. A history that departs from the one already held (the
    same asset given to two people) is refused as a conflict; a history shorter than the
    one held is refused as stale.
    """

    def __init__(self) -> None:
        self._assets: dict[str, UniqueDigitalAsset] = {}

    def __len__(self) -> int:
        return len(self._assets)

    def __contains__(self, uid: object) -> bool:
        return uid in self._assets

    def get(self, uid: str) -> UniqueDigitalAsset:
        """The asset with this uid, or the only known asset of this name."""
        if uid in self._assets:
            return self._assets[uid]
        namesakes = self.named(uid)
        if len(namesakes) > 1:
            raise AssetError(f"{len(namesakes)} assets are named {uid!r}: say which by uid")
        if not namesakes:
            raise AssetError(f"unknown asset {uid!r}")
        return self._assets[namesakes[0]]

    def owner_of(self, uid: str) -> str:
        return self.get(uid).owner_pubkey

    def named(self, asset_id: str) -> tuple[str, ...]:
        """The uids of every known asset that carries this name."""
        return tuple(sorted(uid for uid, asset in self._assets.items() if asset.asset_id == asset_id))

    def assets_of(self, owner_pubkey: str) -> tuple[str, ...]:
        return tuple(sorted(uid for uid, asset in self._assets.items() if asset.owner_pubkey == owner_pubkey))

    def holdings(self) -> dict[str, tuple[str, ...]]:
        owners = sorted({asset.owner_pubkey for asset in self._assets.values()})
        return {owner: self.assets_of(owner) for owner in owners}

    def accept(self, asset: UniqueDigitalAsset) -> UniqueDigitalAsset:
        """Take in an asset, or a longer history of one already held."""
        problem = _asset_problem(asset)
        if problem is not None:
            raise AssetError(problem)
        uid = asset.uid
        held = self._assets.get(uid)
        if held is not None:
            known = len(held.transfer_chain)
            if asset.transfer_chain[:known] != held.transfer_chain:
                if held.transfer_chain[:len(asset.transfer_chain)] == asset.transfer_chain:
                    raise AssetError(f"stale history of {asset.asset_id!r} ({uid[:12]})")
                raise LedgerConflict(f"{asset.asset_id!r} ({uid[:12]}) was already handed on differently")
        self._assets[uid] = asset
        return asset

    register = accept

    def transfer(self, uid: str, owner_seed: bytes, to_pubkey: str, *, nonce: str) -> UniqueDigitalAsset:
        """Hand an asset on and record it; the asset leaves its owner and reaches exactly one other."""
        return self.accept(transfer_asset(self.get(uid), owner_seed, to_pubkey, nonce=nonce))

    def to_dict(self) -> dict[str, Any]:
        return {"assets": [self._assets[uid].to_dict() for uid in sorted(self._assets)]}

    @classmethod
    def from_dict(cls, raw: Any) -> "AssetLedger":
        raw = _mapping(raw, "ledger", frozenset({"assets"}), frozenset({"assets"}))
        ledger = cls()
        for item in _sequence(raw["assets"], "ledger.assets", 0, 1 << 20):
            ledger.accept(UniqueDigitalAsset.from_dict(item))
        return ledger


# ---------------------------------------------------------------------------
# Mounting
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Sim3Transform:
    """A similarity transform in frame units: translation within +/-2, rotation in degrees about x, y, z, one scale up to 4."""

    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    rx_deg: float = 0.0
    ry_deg: float = 0.0
    rz_deg: float = 0.0
    scale: float = 1.0

    def __post_init__(self) -> None:
        for key in _SIM3_KEYS[:3]:
            object.__setattr__(self, key, _num(getattr(self, key), f"transform.{key}", -2.0, 2.0))
        for key in _SIM3_KEYS[3:6]:
            object.__setattr__(self, key, _num(getattr(self, key), f"transform.{key}", -360.0, 360.0))
        object.__setattr__(self, "scale", _num(self.scale, "transform.scale", 0.0, 4.0, open_low=True))

    def to_dict(self) -> dict[str, float]:
        return {key: getattr(self, key) for key in _SIM3_KEYS}

    @classmethod
    def from_dict(cls, raw: Any) -> "Sim3Transform":
        raw = _mapping(raw, "transform", frozenset(_SIM3_KEYS), frozenset(_SIM3_KEYS))
        return cls(**{key: raw[key] for key in _SIM3_KEYS})


@dataclass(frozen=True)
class MountSpec:
    """Where an asset sits: a frame of the skin's skeleton and a transform within that frame."""

    asset_id: str
    frame_name: str
    transform: Sim3Transform = Sim3Transform()
    opacity: float = 1.0
    blend_mode: str = "normal"

    def __post_init__(self) -> None:
        _asset_id(self.asset_id, "mount.asset_id")
        _text(self.frame_name, "mount.frame_name", _NAME_RE)
        if not isinstance(self.transform, Sim3Transform):
            raise AssetError("mount.transform must be a Sim3Transform")
        if type(self.blend_mode) is not str or self.blend_mode not in BLEND_MODES:
            raise AssetError(f"mount.blend_mode must be one of {', '.join(BLEND_MODES)}")
        object.__setattr__(self, "opacity", _num(self.opacity, "mount.opacity", 0.0, 1.0))

    def to_dict(self) -> dict[str, Any]:
        return {"asset_id": self.asset_id, "frame_name": self.frame_name, "transform": self.transform.to_dict(),
                "blend_mode": self.blend_mode, "opacity": self.opacity}

    @classmethod
    def from_dict(cls, raw: Any) -> "MountSpec":
        raw = _mapping(raw, "mount", _MOUNT_KEYS, _MOUNT_KEYS)
        return cls(asset_id=raw["asset_id"], frame_name=raw["frame_name"],
                   transform=Sim3Transform.from_dict(raw["transform"]), opacity=raw["opacity"],
                   blend_mode=raw["blend_mode"])


@dataclass(frozen=True)
class SkinMountState:
    """A skin and what it wears, in the order it was put on. The skin itself is never changed."""

    skin: IrisSkin
    mounts: tuple[tuple[UniqueDigitalAsset, MountSpec], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.skin, IrisSkin) or not verify_iris_skin(self.skin):
            raise AssetError("the skin does not verify")
        mounts = tuple(tuple(pair) for pair in self.mounts)
        if len(mounts) > MAX_MOUNTS:
            raise AssetError(f"a skin wears at most {MAX_MOUNTS} assets")
        seen: set[str] = set()
        for pair in mounts:
            if len(pair) != 2 or not isinstance(pair[1], MountSpec):
                raise AssetError("a mount is an asset and its MountSpec")
            asset, mount = pair
            problem = _asset_problem(asset)
            if problem is not None:
                raise AssetError(f"mounted asset: {problem}")
            if asset.owner_pubkey != self.skin.pubkey_hex:
                raise AssetError(f"{asset.asset_id!r} does not belong to this skin's key")
            if mount.asset_id != asset.asset_id:
                raise AssetError("a MountSpec names the asset it places")
            if asset.asset_id in seen:
                raise AssetError(f"{asset.asset_id!r} is already worn")
            if mount.frame_name not in self.skin.skeleton_3d.names:
                raise AssetError(f"the skin has no frame {mount.frame_name!r}")
            optical = self.skin.skeleton_3d.optical_frames
            eyes = asset.descriptor.get("eye_targets")
            if eyes is not None and mount.frame_name in optical and set(eyes) != {optical.index(mount.frame_name)}:
                raise AssetError(f"{asset.asset_id!r} covers eyes {eyes}; frame {mount.frame_name!r} is one eye")
            seen.add(asset.asset_id)
        object.__setattr__(self, "mounts", mounts)

    @property
    def skin_hash(self) -> str:
        return self.skin.skin_hash

    def mounted_ids(self) -> tuple[str, ...]:
        return tuple(asset.asset_id for asset, _ in self.mounts)

    def eye_assets(self, eye_index: int) -> tuple[str, ...]:
        """The worn assets that cover eye `eye_index` (a lens, say), in the order they were put on."""
        out = []
        for asset, _ in self.mounts:
            targets = set(asset.descriptor.get("eye_targets", ()))
            for layer in asset.descriptor["layers"]:
                targets |= set(layer.get("eye_targets", ()))
            if eye_index in targets:
                out.append(asset.asset_id)
        return tuple(out)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": MOUNT_STATE_SCHEMA, "skin": self.skin.to_dict(),
            "mounts": [{"asset": asset.to_dict(), "mount": mount.to_dict()} for asset, mount in self.mounts],
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "SkinMountState":
        raw = _mapping(raw, "state", frozenset({"schema", "skin", "mounts"}), frozenset({"schema", "skin", "mounts"}))
        if raw["schema"] != MOUNT_STATE_SCHEMA:
            raise AssetError(f"state.schema must be {MOUNT_STATE_SCHEMA!r}")
        mounts = []
        for index, item in enumerate(_sequence(raw["mounts"], "state.mounts", 0, MAX_MOUNTS)):
            pair = _mapping(item, f"state.mounts[{index}]", frozenset({"asset", "mount"}), frozenset({"asset", "mount"}))
            mounts.append((UniqueDigitalAsset.from_dict(pair["asset"]), MountSpec.from_dict(pair["mount"])))
        try:
            skin = IrisSkin.from_dict(raw["skin"])
        except AssetError:
            raise
        except ValueError as exc:
            raise AssetError(str(exc)) from exc
        return cls(skin=skin, mounts=tuple(mounts))


def mount_asset(
    state: SkinMountState,
    asset: UniqueDigitalAsset,
    mount: MountSpec | None = None,
    *,
    ledger: AssetLedger | None = None,
) -> SkinMountState:
    """Put `asset` on. With a ledger, the ledger must agree that this skin's key holds exactly this asset."""
    if not isinstance(asset, UniqueDigitalAsset):
        raise AssetError("only an asset is worn")
    if ledger is not None and (_asset_problem(asset) is not None or asset.uid not in ledger
                               or ledger.get(asset.uid) != asset):
        raise AssetError(f"the ledger does not hold {asset.asset_id!r} in this form")
    if mount is None:  # on the root frame; which eyes an asset covers is said by its eye_targets, not by where it hangs
        mount = MountSpec(asset_id=asset.asset_id, frame_name=state.skin.skeleton_3d.names[0])
    return SkinMountState(skin=state.skin, mounts=(*state.mounts, (asset, mount)))


def transform_mount(state: SkinMountState, asset_id: str, transform: Sim3Transform) -> SkinMountState:
    """Move a worn asset within its frame. Nothing else about the state changes."""
    if asset_id not in state.mounted_ids():
        raise AssetError(f"{asset_id!r} is not worn")
    return SkinMountState(skin=state.skin, mounts=tuple(
        (asset, replace(mount, transform=transform) if asset.asset_id == asset_id else mount)
        for asset, mount in state.mounts
    ))


def unmount_asset(state: SkinMountState, asset_id: str) -> SkinMountState:
    """Take a worn asset off. What was worn before it and after it stays as it was."""
    if asset_id not in state.mounted_ids():
        raise AssetError(f"{asset_id!r} is not worn")
    return SkinMountState(skin=state.skin, mounts=tuple(
        pair for pair in state.mounts if pair[0].asset_id != asset_id
    ))


def clear_mounts(state: SkinMountState) -> SkinMountState:
    """Take everything off: the skin as it was issued."""
    return SkinMountState(skin=state.skin)


# ---------------------------------------------------------------------------
# A contact lens is an asset like any other
# ---------------------------------------------------------------------------


def create_contact_lens_asset(
    creator_seed: bytes,
    *,
    asset_id: str = "IceLens",
    tint: str = "#5477ee",
    sheen: str = "#6ce4fa",
    eye_targets: tuple[int, ...] = (0, 1),
    instance_seed: str | None = None,
) -> UniqueDigitalAsset:
    """Mint the frozen look's ice lens: a tinted disc over the eye and a paler crescent across its lower half.

    An unedited skin shows its native iris. Changing the eye colour is wearing one of these:
    mounted it covers the named eyes, taken off the native iris is back, and the skin was never touched.
    """
    eyes = list(eye_targets)
    descriptor = {
        "eye_targets": eyes,
        "recipe": {"recipe_id": "contact_lens", "recipe_version": 1},
        "layers": [
            {"z": 56, "eye_targets": eyes, "opacity": 0.32,
             "shapes": [{"kind": "ellipse", "fill": tint, "cx": 0, "cy": 0, "rx": 160, "ry": 160}]},
            {"z": 57, "eye_targets": eyes, "opacity": 0.64, "jitter": {"y": 6},
             "shapes": [{"kind": "bezier", "fill": sheen, "start": [-125, 36], "segments": [
                 {"op": "quad", "c1": [0, 103], "to": [125, 36]}, {"op": "line", "to": [125, 110]},
                 {"op": "line", "to": [-125, 110]}]}]},
        ],
    }
    return mint_asset(creator_seed, asset_id=asset_id, descriptor=descriptor, instance_seed=instance_seed)
