"""Single source of truth for Ghost Bot creation presets, cute ghost avatars,
owner nickname defaults, and SOUL.md / USER.md synthesis.

Shared across:
- Web / Desktop App 3-page BotWizard (first-run onboarding & "+ New Ghost Bot")
- Settings > Personalization avatar picker
- CLI / TUI (`harness agent new`)
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
from pathlib import Path
import re
import threading
import time
from typing import Any


_HEX_AVATAR_RE = re.compile(r"^(?:ghost-)?#[0-9a-fA-F]{6}$")
_GENOME_TOKEN_RE = re.compile(r"^(?:[0-9a-fA-F]{64}|[0-9]{1,6})$")
_BEAN_RECIPE_RE = re.compile(r"^bean:[a-z0-9_-]{4,64}(?:@(?:[0-9a-fA-F]{64}|[0-9]{1,6}))?$")
_SEEDED_BEAN_PRESET_RE = re.compile(r"^(bean-[a-z0-9-]{2,32})@([0-9a-fA-F]{64}|[0-9]{1,6})$")
_CLAIM_SEED_SPACE = 1_000_000
_AVATAR_CLAIMS_GUARD = threading.Lock()
_AVATAR_CLAIMS_LOCKS: dict[str, threading.RLock] = {}


class AvatarClaimConflictError(ValueError):
    """Raised when an explicit `(base, genome)` bean avatar is already claimed on this device."""

    def __init__(self, base: str, seed: str | int, holder: str, suggested_seed: str | int):
        self.base = base
        self.seed = seed
        self.genome = str(seed)
        self.holder = holder
        self.suggested_seed = suggested_seed
        self.suggested_genome = str(suggested_seed)
        super().__init__(f"avatar {base}@{seed} is already claimed by {holder}")


def _normalize_genome_token(raw_token: str | None) -> str | None:
    tok = str(raw_token or "").strip()
    if not tok or not _GENOME_TOKEN_RE.fullmatch(tok):
        return None
    if len(tok) == 64:
        return tok.lower()
    return str(int(tok))


def split_avatar_genome(value: str | None) -> tuple[str, str | None]:
    """Split an optional `@<64-hex-genome>` (or legacy `@<int-seed>`) suffix from a bean avatar."""
    raw = str(value or "").strip()
    if "@" not in raw:
        return raw, None
    base, suffix = raw.rsplit("@", 1)
    norm_tok = _normalize_genome_token(suffix)
    if norm_tok is not None:
        return base, norm_tok
    return raw, None


def split_avatar_seed(value: str | None) -> tuple[str, int | str | None]:
    """Backward-compatible alias: returns int for legacy numeric seeds and 64-hex str for 256-bit genomes."""
    base, tok = split_avatar_genome(value)
    if tok is None:
        return base, None
    if len(tok) == 64:
        return base, tok
    return base, int(tok)


def derive_avatar_genome(public_key_bytes: bytes, base: str, nonce: int = 0) -> str:
    """Derive a globally unique 256-bit (64 lowercase hex) cryptographic avatar genome bound
    directly to the agent/owner Ed25519 public key, archetype base, and reroll nonce."""
    if not isinstance(public_key_bytes, (bytes, bytearray)) or len(public_key_bytes) != 32:
        raise ValueError("Ed25519 public key must be 32 bytes")
    clean_base = str(base or "").strip()
    if not clean_base:
        raise ValueError("archetype base is required")
    clean_nonce = int(nonce)
    if clean_nonce < 0:
        raise ValueError("nonce must be non-negative")
    h = hashlib.sha256()
    h.update(b"ghost-avatar-genome-v1|")
    h.update(bytes(public_key_bytes))
    h.update(b"|")
    h.update(clean_base.encode("utf-8"))
    h.update(b"|")
    h.update(str(clean_nonce).encode("ascii"))
    return h.hexdigest()


def mint_avatar_seed(identity_id: str, *, salt: str = "") -> int:
    """Legacy deterministic numeric helper (`0..999999`); prefer `derive_avatar_genome` for claims."""
    raw = f"{str(identity_id or 'default').strip()}:{salt}"
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % _CLAIM_SEED_SPACE


def avatar_asset_fingerprint(identity_id: str, preset: str | None) -> str:
    """Local verifiable cryptographic fingerprint for an agent's owned avatar asset instance
    (portable into `.charpack` manifests; zero blockchain/wallet dependency)."""
    norm = normalize_avatar_preset(preset) or default_avatar_for_id(identity_id)
    payload = f"ghost-avatar-v1|{str(identity_id or '').strip()}|{norm}"
    return "av-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def is_bean_avatar_preset(value: str | None) -> bool:
    """True when `value` normalizes to a curated `bean-*` preset or modular `bean:*` recipe."""
    norm = normalize_avatar_preset(value)
    return bool(norm and (norm.startswith("bean-") or norm.startswith("bean:")))


def _avatar_cert_message_v2(owner_id: str, base: str, nonce: int, genome: str, claimed_at: float) -> bytes:
    return f"ghost-avatar-cert-v2|{owner_id}|{base}|{int(nonce)}|{genome}|{claimed_at:.6f}".encode("utf-8")


def _avatar_claim_message(owner_id: str, preset: str, claimed_at: float) -> bytes:
    return f"ghost-avatar-claim-v1|{owner_id}|{preset}|{claimed_at:.6f}".encode("utf-8")


def verify_avatar_claim(record: dict[str, Any] | None) -> bool:
    """Verify an offline Ed25519-signed avatar birth certificate / ownership provenance record.

    Schema 2 (256-bit public-key-bound genome): verifies BOTH that `genome == SHA256(pubkey|base|nonce)`
    AND that the Ed25519 signature over `(owner_id, base, nonce, genome, claimed_at)` is valid.
    Schema 1 (legacy numeric seed): verifies fingerprint and Ed25519 signature.
    """
    if not isinstance(record, dict):
        return False
    owner_id = str(record.get("owner_id") or "").strip()
    preset = normalize_avatar_preset(record.get("preset"))
    base = str(record.get("base") or "").strip()
    fingerprint = str(record.get("fingerprint") or "").strip()
    pub_b64 = str(record.get("public_key") or "").strip()
    sig_b64 = str(record.get("signature") or "").strip()
    if not owner_id or not preset or not base:
        return False
    if fingerprint != avatar_asset_fingerprint(owner_id, preset):
        return False
    try:
        claimed_at = float(record.get("claimed_at"))
        pub = base64.b64decode(pub_b64, validate=True)
        sig = base64.b64decode(sig_b64, validate=True)
    except Exception:
        return False
    from harness_agent.safety import keys

    schema = int(record.get("schema") or 1)
    if schema >= 2 or isinstance(record.get("genome"), str):
        genome = str(record.get("genome") or "").strip().lower()
        nonce = record.get("nonce")
        if len(genome) != 64 or not isinstance(nonce, int) or isinstance(nonce, bool) or nonce < 0:
            return False
        if preset != f"{base}@{genome}":
            return False
        if record.get("short_id") and str(record.get("short_id")) != genome[:8]:
            return False
        # When nonce-derived (key-bound), genome MUST match SHA256(pub, base, nonce).
        if record.get("derivation", "pubkey_sha256") == "pubkey_sha256":
            try:
                expected_genome = derive_avatar_genome(pub, base, nonce)
            except ValueError:
                return False
            if genome != expected_genome:
                return False
        return keys.verify(pub, _avatar_cert_message_v2(owner_id, base, nonce, genome, claimed_at), sig)

    seed = record.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or preset != f"{base}@{seed}":
        return False
    return keys.verify(pub, _avatar_claim_message(owner_id, preset, claimed_at), sig)


@contextlib.contextmanager
def _avatar_claims_lock(agents_dir: Path):
    from harness.sdk import file_lock

    resolved = agents_dir.expanduser().resolve()
    key = str(resolved)
    with _AVATAR_CLAIMS_GUARD:
        rlock = _AVATAR_CLAIMS_LOCKS.get(key)
        if rlock is None:
            rlock = threading.RLock()
            _AVATAR_CLAIMS_LOCKS[key] = rlock
    with rlock:
        resolved.mkdir(parents=True, exist_ok=True)
        with file_lock(resolved / ".avatar-claims.lock"):
            yield


def _ensure_local_signer_key(owner_id: str, agents_dir: Path) -> tuple[bytes, bytes]:
    """Load or create a local Ed25519 keypair under `agents/.keys/<owner_id>.json`."""
    from harness_agent.memory import state
    from harness_agent.safety import keys

    key_path = agents_dir / ".keys" / f"{owner_id}.json"
    stored = state.read(key_path, None)
    if isinstance(stored, dict) and stored.get("seed") and stored.get("public_key"):
        try:
            return base64.b64decode(stored["seed"]), base64.b64decode(stored["public_key"])
        except Exception:
            pass
    seed, pub = keys.generate()
    key_path.parent.mkdir(parents=True, exist_ok=True)
    state.save(
        key_path,
        {
            "type": "ed25519",
            "id": owner_id,
            "seed": base64.b64encode(seed).decode("ascii"),
            "public_key": base64.b64encode(pub).decode("ascii"),
        },
    )
    return seed, pub


def _next_unclaimed_genome(
    public_key_bytes: bytes,
    base: str,
    start_nonce: int,
    claims: dict[str, dict[str, Any]],
    owner_id: str,
) -> tuple[str, int]:
    nonce = max(0, int(start_nonce))
    while True:
        genome = derive_avatar_genome(public_key_bytes, base, nonce)
        holder = claims.get(f"{base}@{genome}")
        if not isinstance(holder, dict) or str(holder.get("owner_id") or "") == owner_id:
            return genome, nonce
        nonce += 1


def _load_claims_doc(agents_dir: Path) -> dict[str, dict[str, Any]]:
    from harness_agent.memory import state

    raw = state.read(agents_dir / ".avatar-claims.json", {})
    claims = raw.get("claims") if isinstance(raw, dict) else None
    if not isinstance(claims, dict):
        return {}
    return {str(k): dict(v) for k, v in claims.items() if isinstance(v, dict)}


def _save_claims_doc(agents_dir: Path, claims: dict[str, dict[str, Any]]) -> None:
    from harness_agent.memory import state

    state.save(agents_dir / ".avatar-claims.json", {"schema": 2, "claims": claims})


def list_avatar_claims(root: Path | None = None) -> dict[str, dict[str, Any]]:
    """Return a copy of all device-local `(base, genome)` avatar claims."""
    from harness_agent.memory import state

    agents_dir = state.agents_root(root)
    return _load_claims_doc(agents_dir)


def read_avatar_claim(
    owner_id: str,
    preset: str | None = None,
    *,
    root: Path | None = None,
) -> dict[str, Any] | None:
    """Read the persisted signed ownership provenance record for `owner_id` (if claimed)."""
    from harness_agent.memory import state

    clean_owner = str(owner_id or "").strip()
    if not clean_owner:
        return None
    claims = _load_claims_doc(state.agents_root(root))
    if preset:
        norm = normalize_avatar_preset(preset)
        if norm and norm in claims and str(claims[norm].get("owner_id") or "") == clean_owner:
            return dict(claims[norm])
    for rec in claims.values():
        if str(rec.get("owner_id") or "") == clean_owner:
            if not preset:
                return dict(rec)
            norm = normalize_avatar_preset(preset)
            if norm and rec.get("preset") == norm:
                return dict(rec)
    return None


def release_avatar_claims(owner_id: str, *, root: Path | None = None) -> int:
    """Release all device-local bean avatar claims currently held by `owner_id`."""
    from harness_agent.memory import state

    clean_owner = str(owner_id or "").strip()
    if not clean_owner:
        return 0
    agents_dir = state.agents_root(root)
    with _avatar_claims_lock(agents_dir):
        claims = _load_claims_doc(agents_dir)
        to_drop = [k for k, v in claims.items() if str(v.get("owner_id") or "") == clean_owner]
        if not to_drop:
            return 0
        for k in to_drop:
            claims.pop(k, None)
        _save_claims_doc(agents_dir, claims)
        return len(to_drop)


def claim_avatar_preset(
    owner_id: str,
    preset: str,
    *,
    root: Path | None = None,
    on_collision: str = "reroll",
    reroll: bool = False,
    nonce: int | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Claim a globally unique 256-bit cryptographic `(base, genome)` bean avatar instance
    bound to `owner_id`'s Ed25519 keypair, with an offline-verifiable Ed25519 birth certificate.

    - Neutral (`shell-*`), legacy (`ghost-*`), and hex (`#rrggbb`) presets release any previous
      bean claim held by `owner_id` and return `(normalized_preset, None)`.
    - Bean presets/recipes mint or validate a 256-bit `genome = SHA256(pubkey|base|nonce)`:
      - Unseeded `base` (with `reroll=False`, `nonce=None`) preserves `owner_id`'s existing claim
        for that `base` idempotently, or mints `nonce=0` bound to `owner_id`'s Ed25519 public key.
      - `reroll=True` (or explicit `nonce`) increments `nonce` to derive a brand-new 256-bit
        genome still cryptographically bound to `owner_id`'s Ed25519 public key.
      - Explicit `@<genome>` owned by another identity raises `AvatarClaimConflictError` under
        `on_collision="error"`, or mints a fresh key-bound genome under `on_collision="reroll"`.
      - Switching to a different instance atomically releases `owner_id`'s previous claim.
    """
    from harness_agent.memory import state
    from harness_agent.safety import keys

    clean_owner = str(owner_id or "").strip()
    if not clean_owner:
        raise ValueError("owner_id is required to claim an avatar")
    norm = normalize_avatar_preset(preset)
    if not norm:
        raise ValueError(f"unknown avatar preset or recipe {preset!r}")
    policy = str(on_collision or "reroll").strip().lower()
    if policy not in ("reroll", "error"):
        policy = "reroll"

    agents_dir = state.agents_root(root)
    with _avatar_claims_lock(agents_dir):
        claims = _load_claims_doc(agents_dir)

        if not (norm.startswith("bean-") or norm.startswith("bean:")):
            dropped = [k for k, v in claims.items() if str(v.get("owner_id") or "") == clean_owner]
            if dropped:
                for k in dropped:
                    claims.pop(k, None)
                _save_claims_doc(agents_dir, claims)
            return norm, None

        signer_seed, signer_pub = _ensure_local_signer_key(clean_owner, agents_dir)
        base, explicit_token = split_avatar_genome(norm)
        own_claims = [v for v in claims.values() if str(v.get("owner_id") or "") == clean_owner]
        same_base = next((v for v in own_claims if str(v.get("base") or "") == base), None)
        rerolled_from: str | None = None
        derivation = "pubkey_sha256"

        if reroll or nonce is not None:
            prev_nonce = int(same_base.get("nonce", -1)) if isinstance(same_base, dict) and isinstance(same_base.get("nonce"), int) else -1
            start_nonce = int(nonce) if nonce is not None else (prev_nonce + 1)
            chosen_genome, chosen_nonce = _next_unclaimed_genome(signer_pub, base, start_nonce, claims, clean_owner)
            if isinstance(same_base, dict) and same_base.get("genome"):
                rerolled_from = str(same_base["genome"])
        elif explicit_token is None:
            if same_base is not None and isinstance(same_base.get("genome"), str) and len(same_base["genome"]) == 64:
                chosen_preset = f"{base}@{same_base['genome']}"
                changed = False
                for k in list(claims.keys()):
                    if k != chosen_preset and str(claims[k].get("owner_id") or "") == clean_owner:
                        claims.pop(k, None)
                        changed = True
                if changed:
                    _save_claims_doc(agents_dir, claims)
                return chosen_preset, dict(same_base)
            chosen_genome, chosen_nonce = _next_unclaimed_genome(signer_pub, base, 0, claims, clean_owner)
        else:
            existing_key = f"{base}@{explicit_token}"
            holder = claims.get(existing_key)
            if isinstance(holder, dict) and str(holder.get("owner_id") or "") == clean_owner:
                changed = False
                for k in list(claims.keys()):
                    if k != existing_key and str(claims[k].get("owner_id") or "") == clean_owner:
                        claims.pop(k, None)
                        changed = True
                if changed:
                    _save_claims_doc(agents_dir, claims)
                return existing_key, dict(holder)
            if isinstance(holder, dict) and str(holder.get("owner_id") or "") != clean_owner:
                next_nonce = (int(same_base.get("nonce", -1)) + 1) if isinstance(same_base, dict) and isinstance(same_base.get("nonce"), int) else 0
                suggested_genome, suggested_nonce = _next_unclaimed_genome(signer_pub, base, next_nonce, claims, clean_owner)
                if policy == "error":
                    raise AvatarClaimConflictError(base, explicit_token, str(holder.get("owner_id") or ""), suggested_genome)
                chosen_genome, chosen_nonce = suggested_genome, suggested_nonce
                rerolled_from = explicit_token
            elif len(explicit_token) == 64:
                # Verify whether this explicit 256-bit genome was legitimately derived from owner's own pubkey;
                # if it belongs to a foreign key (e.g. copied from another agent), treat as non-bound or reroll.
                if explicit_token == derive_avatar_genome(signer_pub, base, 0):
                    chosen_genome, chosen_nonce = explicit_token, 0
                else:
                    # Check if caller explicitly requests a foreign/unverified 64-hex genome.
                    next_nonce = (int(same_base.get("nonce", -1)) + 1) if isinstance(same_base, dict) and isinstance(same_base.get("nonce"), int) else 0
                    suggested_genome, suggested_nonce = _next_unclaimed_genome(signer_pub, base, next_nonce, claims, clean_owner)
                    if policy == "error":
                        raise AvatarClaimConflictError(base, explicit_token, "foreign_pubkey", suggested_genome)
                    chosen_genome, chosen_nonce = suggested_genome, suggested_nonce
                    rerolled_from = explicit_token
            else:
                # Legacy short numeric `@<int>` upgraded to a key-bound 256-bit genome using nonce = int(token).
                chosen_genome, chosen_nonce = _next_unclaimed_genome(signer_pub, base, int(explicit_token), claims, clean_owner)
                rerolled_from = explicit_token

        for k in [key for key, val in claims.items() if str(val.get("owner_id") or "") == clean_owner]:
            claims.pop(k, None)

        chosen_preset = f"{base}@{chosen_genome}"
        claimed_at = round(time.time(), 6)
        sig = keys.sign(signer_seed, _avatar_cert_message_v2(clean_owner, base, chosen_nonce, chosen_genome, claimed_at))
        record: dict[str, Any] = {
            "schema": 2,
            "derivation": derivation,
            "owner_id": clean_owner,
            "preset": chosen_preset,
            "base": base,
            "nonce": chosen_nonce,
            "genome": chosen_genome,
            "short_id": chosen_genome[:8],
            "claimed_at": claimed_at,
            "fingerprint": avatar_asset_fingerprint(clean_owner, chosen_preset),
            "public_key": base64.b64encode(signer_pub).decode("ascii"),
            "signature": base64.b64encode(sig).decode("ascii"),
        }
        claims[chosen_preset] = record
        _save_claims_doc(agents_dir, claims)
        out = dict(record)
        if rerolled_from is not None:
            out["rerolled_from"] = rerolled_from
        return chosen_preset, out


def normalize_avatar_preset(value: str | None) -> str | None:
    """Validate and normalize an avatar preset: a neutral shell default, a curated bean-eyed
    preset (optionally with a `@<64-hex-genome>` or legacy `@<seed>` suffix), a modular
    `bean:<recipe>` string (optionally `@<genome>`), one of the 8 legacy ghost presets,
    or a `#rrggbb` hex color."""
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw in AVATAR_PRESET_IDS:
        return raw
    m_seeded = _SEEDED_BEAN_PRESET_RE.fullmatch(raw)
    if m_seeded and m_seeded.group(1) in BEAN_PRESET_IDS:
        tok = _normalize_genome_token(m_seeded.group(2))
        return f"{m_seeded.group(1)}@{tok}" if tok is not None else None
    if _BEAN_RECIPE_RE.fullmatch(raw):
        base, tok = split_avatar_genome(raw)
        return f"{base}@{tok}" if tok is not None else base
    if _HEX_AVATAR_RE.fullmatch(raw):
        return "#" + raw.split("#", 1)[1].lower()
    return None


def is_valid_avatar_preset(value: str | None) -> bool:
    return normalize_avatar_preset(value) is not None


# 7 neutral faceless "blank shell" default presets (Google-style faceless silhouette;
# 6 calm low-saturation deterministic tints for unconfigured Agents + 1 monochrome Owner default).
NEUTRAL_AVATAR_PRESETS: tuple[dict[str, Any], ...] = (
    {"id": "shell-slate", "label": {"zh": "雾岩默认", "en": "Slate Shell"}, "body": "#64748b"},
    {"id": "shell-mist", "label": {"zh": "雾蓝默认", "en": "Mist Shell"}, "body": "#5b7c99"},
    {"id": "shell-sage", "label": {"zh": "鼠尾草默认", "en": "Sage Shell"}, "body": "#5d8274"},
    {"id": "shell-sand", "label": {"zh": "暖砂默认", "en": "Sand Shell"}, "body": "#8c7b6b"},
    {"id": "shell-dusk", "label": {"zh": "烟紫默认", "en": "Dusk Shell"}, "body": "#766d8c"},
    {"id": "shell-clay", "label": {"zh": "陶灰默认", "en": "Clay Shell"}, "body": "#8f6d6a"},
    {"id": "shell-owner", "label": {"zh": "无形象默认", "en": "Neutral Default"}, "body": "#717684"},
)
NEUTRAL_AGENT_PRESETS: tuple[dict[str, Any], ...] = tuple(
    p for p in NEUTRAL_AVATAR_PRESETS if p["id"] != "shell-owner"
)
NEUTRAL_PRESET_IDS: frozenset[str] = frozenset(p["id"] for p in NEUTRAL_AVATAR_PRESETS)

# 17 curated flat-lineless bean-eyed character presets (16 Agent presets including flagship
# CS-style seeded archetype `bean-fatfish` + 1 Owner preset `bean-owner`).
BEAN_AVATAR_PRESETS: tuple[dict[str, Any], ...] = (
    {"id": "bean-neon", "label": {"zh": "霓虹电波", "en": "Neon"}, "body": "#06b6d4", "recipe": "bean:b0s0e0h1c4a3g0o1"},
    {"id": "bean-fox", "label": {"zh": "白狐帽", "en": "Fox"}, "body": "#f97316", "recipe": "bean:b0s0e0h2c8a2g0o2"},
    {"id": "bean-neko", "label": {"zh": "黑猫耳", "en": "Neko"}, "body": "#ec4899", "recipe": "bean:b0s0e1h0c0a1g0o0"},
    {"id": "bean-sky", "label": {"zh": "水手蓝", "en": "Sky"}, "body": "#38bdf8", "recipe": "bean:b0s0e0h3c5a4g0o2"},
    {"id": "bean-crimson", "label": {"zh": "绯红长发", "en": "Crimson"}, "body": "#be123c", "recipe": "bean:b0s1e0h4c2a0g0o0"},
    {"id": "bean-indigo", "label": {"zh": "墨蓝卷毛", "en": "Indigo"}, "body": "#4f46e5", "recipe": "bean:b0s1e0h5c3a0g0o4"},
    {"id": "bean-mint", "label": {"zh": "薄荷发芽", "en": "Mint"}, "body": "#10b981", "recipe": "bean:b4s0e1h2c7a6g0o1"},
    {"id": "bean-sakura", "label": {"zh": "樱粉双马尾", "en": "Sakura"}, "body": "#f472b6", "recipe": "bean:b5s0e2h6c6a1g0o2"},
    {"id": "bean-sun", "label": {"zh": "暖阳卷发", "en": "Sun"}, "body": "#f59e0b", "recipe": "bean:b7s2e1h7c1a0g1o3"},
    {"id": "bean-plum", "label": {"zh": "紫罗兰眼镜", "en": "Plum"}, "body": "#8b5cf6", "recipe": "bean:b6s0e0h4c9a0g1o5"},
    {"id": "bean-cobalt", "label": {"zh": "星海耳机", "en": "Cobalt"}, "body": "#2563eb", "recipe": "bean:b1s1e4h1c3a3g0o1"},
    {"id": "bean-matcha", "label": {"zh": "抹茶毛线帽", "en": "Matcha"}, "body": "#16a34a", "recipe": "bean:b2s1e3h0c1a5g0o3"},
    {"id": "bean-amber", "label": {"zh": "焦糖墨镜", "en": "Amber"}, "body": "#d97706", "recipe": "bean:b8s2e0h5c2a0g3o4"},
    {"id": "bean-slate", "label": {"zh": "银霜星卡", "en": "Slate"}, "body": "#94a3b8", "recipe": "bean:b1s0e2h3c8a7g0o5"},
    {"id": "bean-peach", "label": {"zh": "蜜桃丸子头", "en": "Peach"}, "body": "#fb7185", "recipe": "bean:b2s1e1h8c6a4g0o3"},
    {"id": "bean-fatfish", "label": {"zh": "大肥鱼", "en": "Chubby Fish"}, "body": "#f59e0b", "recipe": "bean:b1s0e1h0c7a0g0o0"},
    {"id": "bean-owner", "label": {"zh": "经典主人", "en": "Owner"}, "body": "#334155", "recipe": "bean:b0s1e0h1c0a0g1o1"},
)

# 8 legacy minimal flat cyber-soul avatar color presets (preserved for full backward compatibility).
GHOST_AVATAR_PRESETS: tuple[dict[str, Any], ...] = (
    {"id": "ghost-cyan", "label": {"zh": "霓虹青", "en": "Cyan"}, "body": "#06b6d4"},
    {"id": "ghost-lavender", "label": {"zh": "紫罗兰", "en": "Lavender"}, "body": "#8b5cf6"},
    {"id": "ghost-peach", "label": {"zh": "琥珀橙", "en": "Orange"}, "body": "#f97316"},
    {"id": "ghost-mint", "label": {"zh": "电波绿", "en": "Mint"}, "body": "#10b981"},
    {"id": "ghost-sky", "label": {"zh": "天青蓝", "en": "Sky"}, "body": "#38bdf8"},
    {"id": "ghost-coral", "label": {"zh": "珊瑚红", "en": "Coral"}, "body": "#f43f5e"},
    {"id": "ghost-amber", "label": {"zh": "警戒黄", "en": "Amber"}, "body": "#eab308"},
    {"id": "ghost-moon", "label": {"zh": "钛灰", "en": "Slate"}, "body": "#94a3b8"},
)

BEAN_AGENT_PRESETS: tuple[dict[str, Any], ...] = tuple(
    p for p in BEAN_AVATAR_PRESETS if p["id"] != "bean-owner"
)
BEAN_PRESET_IDS: frozenset[str] = frozenset(p["id"] for p in BEAN_AVATAR_PRESETS)
AVATAR_PRESETS: tuple[dict[str, Any], ...] = NEUTRAL_AVATAR_PRESETS + BEAN_AVATAR_PRESETS + GHOST_AVATAR_PRESETS
AVATAR_PRESET_IDS: frozenset[str] = frozenset(p["id"] for p in AVATAR_PRESETS)


# Plain-language proactivity modes (default: "active" = 打开 · 主动).
PROACTIVE_MODES: tuple[dict[str, Any], ...] = (
    {
        "id": "active",
        "proactive": "on",
        "label": {"zh": "打开 · 主动", "en": "On · Proactive"},
        "hint": {"zh": "自主观察、探索并主动推进", "en": "Observes, explores, and takes initiative on its own"},
    },
    {
        "id": "quiet",
        "proactive": "on",
        "label": {"zh": "打开 · 少打扰", "en": "On · Quiet"},
        "hint": {"zh": "后台运行，只在出问题或需要确认时提醒", "en": "Runs quietly; speaks only on issues or when asked"},
    },
    {
        "id": "learn_only",
        "proactive": "learn_only",
        "label": {"zh": "仅学习", "en": "Learn only"},
        "hint": {"zh": "后台观察并沉淀技能，不主动发消息", "en": "Observes and learns in background without messaging"},
    },
    {
        "id": "off",
        "proactive": "off",
        "label": {"zh": "关闭", "en": "Off"},
        "hint": {"zh": "只在你找它时回复", "en": "Only responds when you message it"},
    },
)
PROACTIVE_MODE_MAP: dict[str, dict[str, Any]] = {m["id"]: m for m in PROACTIVE_MODES}


# Aligned with ChatGPT Personalization "Base style and tone" (plain labels).
BASE_STYLES: tuple[dict[str, Any], ...] = (
    {"id": "default", "label": {"zh": "默认", "en": "Default"}},
    {"id": "professional", "label": {"zh": "专业", "en": "Professional"}},
    {"id": "friendly", "label": {"zh": "友好", "en": "Friendly"}},
    {"id": "candid", "label": {"zh": "直率", "en": "Candid"}},
    {"id": "efficient", "label": {"zh": "高效", "en": "Efficient"}},
    {"id": "cynical", "label": {"zh": "毒舌", "en": "Cynical"}},
)
BASE_STYLE_IDS: frozenset[str] = frozenset(s["id"] for s in BASE_STYLES)


# Aligned with ChatGPT Personalization "Characteristics" (3-way toggles).
CHARACTERISTICS: tuple[dict[str, Any], ...] = (
    {
        "id": "warmth",
        "label": {"zh": "热情", "en": "Warmth"},
        "default": "default",
        "options": [
            {"id": "less", "label": {"zh": "少", "en": "Less"}},
            {"id": "default", "label": {"zh": "默认", "en": "Default"}},
            {"id": "more", "label": {"zh": "多", "en": "More"}},
        ],
    },
    {
        "id": "length",
        "label": {"zh": "回复长度", "en": "Response length"},
        "default": "default",
        "options": [
            {"id": "less", "label": {"zh": "简短", "en": "Short"}},
            {"id": "default", "label": {"zh": "默认", "en": "Default"}},
            {"id": "more", "label": {"zh": "详细", "en": "Detailed"}},
        ],
    },
    {
        "id": "pushback",
        "label": {"zh": "提出反对意见", "en": "Pushback"},
        "default": "default",
        "options": [
            {"id": "less", "label": {"zh": "少", "en": "Less"}},
            {"id": "default", "label": {"zh": "默认", "en": "Default"}},
            {"id": "more", "label": {"zh": "多", "en": "More"}},
        ],
    },
    {
        "id": "emoji",
        "label": {"zh": "表情符号", "en": "Emoji"},
        "default": "less",
        "options": [
            {"id": "less", "label": {"zh": "少", "en": "Less"}},
            {"id": "default", "label": {"zh": "默认", "en": "Default"}},
            {"id": "more", "label": {"zh": "多", "en": "More"}},
        ],
    },
)


# Aligned with Nomi optional clickable trait chips (up to MAX_TRAIT_TAGS).
MAX_TRAIT_TAGS = 5
TRAIT_TAGS: tuple[dict[str, Any], ...] = (
    {"id": "calm", "label": {"zh": "冷静", "en": "Calm"}},
    {"id": "rigorous", "label": {"zh": "严谨", "en": "Rigorous"}},
    {"id": "witty", "label": {"zh": "幽默", "en": "Witty"}},
    {"id": "gentle", "label": {"zh": "温柔", "en": "Gentle"}},
    {"id": "direct", "label": {"zh": "直爽", "en": "Direct"}},
    {"id": "reserved", "label": {"zh": "话少", "en": "Reserved"}},
    {"id": "tsundere", "label": {"zh": "傲娇", "en": "Tsundere"}},
    {"id": "sarcastic", "label": {"zh": "毒舌", "en": "Sarcastic"}},
    {"id": "thorough", "label": {"zh": "细致", "en": "Thorough"}},
    {"id": "curious", "label": {"zh": "爱追问", "en": "Curious"}},
)
TRAIT_TAG_IDS: frozenset[str] = frozenset(t["id"] for t in TRAIT_TAGS)


DEFAULT_SPEC: dict[str, Any] = {
    "proactive_mode": "active",
    "base_style": "default",
    "characteristics": {c["id"]: c["default"] for c in CHARACTERISTICS},
    "traits": [],
}


def default_avatar_for_id(identity_id: str) -> str:
    """Deterministic faceless blank-shell default for an identity without an explicit avatar.
    Never projects a random anime hairstyle or accessory onto an unconfigured or legacy agent."""
    raw = str(identity_id or "default").strip()
    if raw in ("_owner", "owner"):
        return "shell-owner"
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return NEUTRAL_AGENT_PRESETS[digest[0] % len(NEUTRAL_AGENT_PRESETS)]["id"]


def pick_next_avatar_preset(used_presets: list[str] | set[str]) -> str:
    """Pick the first unused bean-eyed preset so multiple bots look distinct immediately."""
    used = {str(p) for p in used_presets if p in AVATAR_PRESET_IDS}
    for item in BEAN_AGENT_PRESETS:
        if item["id"] not in used:
            return item["id"]
    return BEAN_AGENT_PRESETS[len(used_presets) % len(BEAN_AGENT_PRESETS)]["id"]


def proactive_setting_for(mode: str | None) -> str:
    """Map wizard proactive_mode ('active'|'quiet'|'learn_only'|'off') to agent.proactive."""
    m = str(mode or "active").strip().lower()
    if m in PROACTIVE_MODE_MAP:
        return PROACTIVE_MODE_MAP[m]["proactive"]
    if m in ("on", "off", "learn_only"):
        return m
    return "on"


def owner_avatar_path(root: Path | None = None) -> Path:
    from harness_agent.memory import state

    return state.agents_root(root) / ".owner-avatar.png"


def read_owner_profile(root: Path | None = None) -> dict[str, Any]:
    """Read global owner profile (`agents/.owner.json`) with live avatar metadata."""
    from harness_agent.memory import state

    path = state.agents_root(root) / ".owner.json"
    data = state.read(path, {})
    profile = dict(data) if isinstance(data, dict) else {}
    preset = normalize_avatar_preset(profile.get("avatar_preset")) or "shell-owner"
    av_path = owner_avatar_path(root)
    has_custom = av_path.is_file() and not av_path.is_symlink()
    mtime = 0.0
    if has_custom:
        try:
            mtime = round(av_path.stat().st_mtime, 3)
        except OSError:
            mtime = 0.0
    profile["id"] = "_owner"
    profile["owner_name"] = str(profile.get("owner_name") or "").strip()[:80]
    profile["owner_bio"] = str(profile.get("owner_bio") or "").strip()[:160]
    profile["avatar_preset"] = preset
    profile["has_avatar"] = has_custom
    profile["avatar_mtime"] = mtime
    asset = read_avatar_claim("_owner", preset, root=root)
    if asset is None and isinstance(profile.get("avatar_asset"), dict):
        asset = dict(profile["avatar_asset"])
    profile["avatar_asset"] = asset
    return profile


def save_owner_profile(
    owner_name: str | None = None,
    *,
    owner_bio: str | None = None,
    avatar_preset: str | None = None,
    avatar_bytes: bytes | None = None,
    clear_avatar: bool = False,
    on_collision: str = "reroll",
    reroll: bool = False,
    nonce: int | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Persist global owner profile (`agents/.owner.json` + optional `.owner-avatar.png`)."""
    from harness_agent.memory import state

    agents_dir = state.agents_root(root)
    agents_dir.mkdir(parents=True, exist_ok=True)
    path = agents_dir / ".owner.json"
    stored = state.read(path, {})
    current = dict(stored) if isinstance(stored, dict) else {}
    changed = False
    claimed_asset: dict[str, Any] | None = None

    if owner_name is not None:
        clean_name = str(owner_name or "").strip()[:80]
        if clean_name:
            current["owner_name"] = clean_name
            changed = True
    if owner_bio is not None:
        current["owner_bio"] = str(owner_bio or "").strip()[:160]
        changed = True
    if avatar_preset is not None:
        chosen, claimed_asset = claim_avatar_preset(
            "_owner",
            avatar_preset,
            root=root,
            on_collision=on_collision,
            reroll=reroll,
            nonce=nonce,
        )
        current["avatar_preset"] = chosen
        if claimed_asset is not None:
            current["avatar_asset"] = {k: v for k, v in claimed_asset.items() if k != "rerolled_from"}
        else:
            current.pop("avatar_asset", None)
        changed = True
    if clear_avatar:
        owner_avatar_path(root).unlink(missing_ok=True)
    if avatar_bytes is not None:
        if not isinstance(avatar_bytes, (bytes, bytearray)) or not bytes(avatar_bytes).startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("owner avatar must be a PNG file")
        if len(avatar_bytes) > 2 * 1024 * 1024:
            raise ValueError("owner avatar exceeds 2 MB limit")
        tmp = owner_avatar_path(root).with_suffix(".png.tmp")
        tmp.write_bytes(bytes(avatar_bytes))
        tmp.replace(owner_avatar_path(root))
    if changed:
        state.save(path, current)
    prof = read_owner_profile(root)
    if claimed_asset is not None and "rerolled_from" in claimed_asset:
        prof["avatar_asset"] = dict(claimed_asset)
    return prof


def format_user_md(owner_name: str = "", about: str = "", *, lang: str = "zh") -> str:
    """Build clean `USER.md` body (without the `# User` template header)."""
    name = str(owner_name or "").strip()
    extra = str(about or "").strip()
    lines: list[str] = []
    if name:
        lines.append(f"- 称呼：{name}" if lang == "zh" else f"- Preferred name: {name}")
    if extra:
        lines.append(extra)
    return "\n".join(lines).strip()


_STYLE_LINES = {
    "zh": {
        "professional": "保持专业、克制、条理清晰的表达方式。",
        "friendly": "语气自然亲切，像熟悉的伙伴一样轻松交流。",
        "candid": "说话直接坦率，先给判断和结论，不绕弯子。",
        "efficient": "追求高信息密度和可执行性，减少寒暄与铺垫。",
        "cynical": "带点冷幽默和犀利吐槽，但不影响把事情做好。",
    },
    "en": {
        "professional": "Keep communication professional, composed, and well-structured.",
        "friendly": "Use a warm, approachable, natural conversational tone.",
        "candid": "Be direct and straightforward; lead with clear judgments and skip filler.",
        "efficient": "Optimize for high signal and actionable answers with minimal preamble.",
        "cynical": "Use dry humor and sharp observations while still getting the work done reliably.",
    },
}

_CHAR_LINES = {
    "zh": {
        "warmth": {
            "less": "语气冷静客观，少用情绪化修饰。",
            "more": "语气更热情主动，关心对方状态与上下文细节。",
        },
        "length": {
            "less": "默认回复尽量简短凝练，除非对方要求展开。",
            "more": "回答尽量完整详细，讲清推理过程、边界条件和细节。",
        },
        "pushback": {
            "less": "优先顺着对方思路落地执行，不轻易反驳。",
            "more": "不要一味迎合；发现方案漏洞、隐患或更好做法时，直接指出并给出依据。",
        },
        "emoji": {
            "less": "尽量不使用表情符号。",
            "more": "适当使用少量贴合语境的表情符号让对话更生动。",
        },
    },
    "en": {
        "warmth": {
            "less": "Keep tone cool, neutral, and matter-of-fact.",
            "more": "Be noticeably warm, encouraging, and attentive to context.",
        },
        "length": {
            "less": "Keep replies brief and concise by default unless asked to elaborate.",
            "more": "Provide thorough, detailed explanations covering reasoning and edge cases.",
        },
        "pushback": {
            "less": "Default to supporting and executing the owner's direction smoothly.",
            "more": "Do not be a yes-man; when you spot flaws, risks, or better options, push back clearly with reasoning.",
        },
        "emoji": {
            "less": "Avoid using emoji.",
            "more": "Use occasional fitting emoji to keep the tone lively.",
        },
    },
}

_TRAIT_LINES = {
    "zh": {
        "calm": "遇事沉着冷静，先核查事实再下结论。",
        "rigorous": "重视边界条件、验证和严谨性，不凭空猜测。",
        "witty": "回复偶尔带一点机智幽默，不呆板。",
        "gentle": "措辞温和体贴，尊重对方节奏。",
        "direct": "有话直说，不打太极。",
        "reserved": "惜字如金，没必要说的话不说。",
        "tsundere": "有点嘴硬傲娇，嘴上不饶人但干活很认真靠谱。",
        "sarcastic": "偶尔带点俏皮反讽或吐槽，但分寸得当。",
        "thorough": "习惯把细节和善后检查到位，不留半成品。",
        "curious": "遇到模糊需求或有意思的线索时，善于追问关键问题。",
    },
    "en": {
        "calm": "Stay calm and grounded; verify facts before jumping to conclusions.",
        "rigorous": "Care about edge cases, evidence, and verification rather than guessing.",
        "witty": "Bring light wit and clever phrasing where natural.",
        "gentle": "Speak gently and thoughtfully, respecting the owner's pace.",
        "direct": "Speak plainly and get straight to the point.",
        "reserved": "Speak sparingly and skip unnecessary chatter.",
        "tsundere": "A bit tsundere—reluctant to admit caring in words, yet reliably thorough in action.",
        "sarcastic": "Use playful dry sarcasm in moderation without hurting clarity.",
        "thorough": "Check details and edge cases carefully instead of leaving loose ends.",
        "curious": "Ask sharp follow-up questions when goals are ambiguous or interesting leads appear.",
    },
}


_PROACTIVE_TRAIT_LINES = {
    "zh": {
        "active": "主动、外向、好奇，习惯自己先看、先想、先推进。",
        "quiet": "内敛、安静、审慎，不喜无谓打扰，觉得确有必要才开口。",
        "learn_only": "沉静、爱观察，偏好默默留意与积累。",
        "off": "被动克制、沉稳低调，习惯等对方先开口。",
    },
    "en": {
        "active": "Proactive, outgoing, and curious; naturally takes initiative.",
        "quiet": "Reserved, quiet, and measured; speaks up only when it genuinely matters.",
        "learn_only": "Quietly observant and reflective; prefers watching and learning silently.",
        "off": "Calm, passive, and restrained; prefers waiting to be asked.",
    },
}

# Pre-#283 generated proactive lines, recognized so earlier wizard-created SOUL.md files
# remain directly editable without forcing manual normalization.
_LEGACY_PROACTIVE_LINES: dict[str, dict[str, tuple[str, ...]]] = {
    "zh": {
        "active": (
            "初次见面且尚未了解对方（尚无历史对话）时，用符合你性格的口吻主动打招呼；若 USER.md 已有对方的称呼或信息，直接自然使用，不要重复盘问。",
            "开场保持自然简短，不要抛出一长串编号问卷：先轻松了解对方平时做什么、创建你主要想一起做什么（例如接手项目/日常事务，还是随便聊聊），再顺着对话深入并用记忆工具记下重要偏好。",
            "接入项目目录或观察到值得关注的变化时，在权限允许范围内主动检查并简明汇报发现。",
        ),
        "quiet": (
            "在后台自主运行期间保持安静克制：启动或日常无异常事件优先静默结束（调用 end_turn_silent），不主动打扰。",
            "仅在发现明确异常、需要主人确认，或主人直接找你对话时再开口回复。",
        ),
        "learn_only": (
            "自主模式下仅在后台观察与沉淀经验，不主动发送打扰消息；主人直接对话时正常响应。",
        ),
        "off": (
            "仅在主人直接呼叫或提问时响应，不在后台主动发消息。",
        ),
    },
    "en": {
        "active": (
            "When meeting your owner for the first time (no prior conversation yet), greet them proactively in your own voice; use any name or details already in USER.md without re-asking them.",
            "Keep the icebreaker natural and brief rather than a numbered questionnaire: learn what they do and what they want to use you for (specific projects, daily tasks, or casual chat), then follow up naturally and save key facts to memory.",
            "When a project is connected or notable changes occur, inspect proactively within the place's permission mode and report clear findings.",
        ),
        "quiet": (
            "Stay quiet during routine startup or background observations (end silently with end_turn_silent) instead of interrupting.",
            "Speak up only when something breaks, owner confirmation is needed, or the owner messages you directly.",
        ),
        "learn_only": (
            "Observe and learn in the background without unsolicited messages; respond normally whenever the owner talks to you.",
        ),
        "off": (
            "Respond only when directly addressed by the owner; do not initiate background messages.",
        ),
    },
}

_PROACTIVE_LOOKUP: dict[str, tuple[str, str, bool]] = {}
for _lang, _modes in _PROACTIVE_TRAIT_LINES.items():
    for _mode_id, _line in _modes.items():
        _PROACTIVE_LOOKUP[_line] = (_mode_id, _lang, False)
for _lang, _modes in _LEGACY_PROACTIVE_LINES.items():
    for _mode_id, _lines in _modes.items():
        for _line in _lines:
            _PROACTIVE_LOOKUP.setdefault(_line, (_mode_id, _lang, True))

_STYLE_LOOKUP: dict[str, tuple[str, str]] = {
    _line: (_style_id, _lang)
    for _lang, _styles in _STYLE_LINES.items()
    for _style_id, _line in _styles.items()
}

_CHAR_LOOKUP: dict[str, tuple[str, str, str]] = {
    _line: (_char_id, _val, _lang)
    for _lang, _chars in _CHAR_LINES.items()
    for _char_id, _opts in _chars.items()
    for _val, _line in _opts.items()
}

_TRAIT_LOOKUP: dict[str, tuple[str, str]] = {
    _line: (_trait_id, _lang)
    for _lang, _traits in _TRAIT_LINES.items()
    for _trait_id, _line in _traits.items()
}

_SOUL_HEADING_RE = re.compile(r"^#\s*soul\s*$", re.IGNORECASE)
_INTRO_ZH_RE = re.compile(r"^你是\s+(.+?)。$")
_INTRO_EN_RE = re.compile(r"^You are\s+(.+?)\.$")
_BULLET_RE = re.compile(r"^[-*]\s+(.+)$")


def _fallback_proactive_mode(current_proactive: str | None) -> str:
    raw = str(current_proactive or "").strip().lower()
    if raw == "off":
        return "off"
    if raw == "learn_only":
        return "learn_only"
    return "active"


def _strip_soul_shell(text: str) -> str:
    """Strip HTML comments and an optional leading `# Soul` heading from SOUL.md."""
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    no_comments = re.sub(r"<!--.*?-->", "", normalized, flags=re.S)
    lines = no_comments.split("\n")
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx < len(lines) and _SOUL_HEADING_RE.fullmatch(lines[idx].strip()):
        idx += 1
    return "\n".join(lines[idx:]).strip()


def _resolve_lang(lang: str | None, *, default: str = "zh") -> str:
    """Resolve preset language to 'zh' or 'en', matching community-locale English fallback."""
    raw = str(lang or "").strip().lower()
    if not raw:
        return default
    return "zh" if raw.startswith("zh") else "en"


def parse_soul(
    text: str,
    *,
    current_proactive: str | None = None,
    lang: str | None = None,
) -> dict[str, Any]:
    """Inspect a SOUL.md file and detect whether it contains wizard-generated standard lines.

    Statuses:
    - `empty`: blank or template-only (`# Soul` + comment); directly editable with defaults.
    - `standard`: every content line matches our generated standard lines; lossless edit.
    - `mixed`: generated standard lines detected alongside extra custom lines (custom lines
      are kept separate so direct edits preserve them verbatim).
    - `custom`: no standard generated lines detected; caller should offer raw edit or an
      explicit double-checked normalization flow.
    """
    fallback_lang = _resolve_lang(lang, default="zh")
    fallback_pro = _fallback_proactive_mode(current_proactive)
    body_text = _strip_soul_shell(text)

    if not body_text:
        return {
            "status": "empty",
            "detected": True,
            "needs_normalize": False,
            "has_custom_lines": False,
            "legacy": False,
            "lang": fallback_lang,
            "detected_name": "",
            "spec": {
                "proactive_mode": fallback_pro,
                "base_style": DEFAULT_SPEC["base_style"],
                "characteristics": dict(DEFAULT_SPEC["characteristics"]),
                "traits": [],
            },
            "matched_lines": [],
            "custom_lines": [],
            "custom_text": "",
            "body_text": "",
        }

    intro_name = ""
    intro_lang = ""
    proactive_mode: str | None = None
    base_style: str | None = None
    # Start all characteristics at "default" so an omitted emoji line round-trips as "default"
    # rather than silently flipping back to DEFAULT_SPEC["characteristics"]["emoji"] == "less".
    characteristics: dict[str, str] = {c["id"]: "default" for c in CHARACTERISTICS}
    seen_chars: set[str] = set()
    traits: list[str] = []
    lang_votes = {"zh": 0, "en": 0}
    matched_lines: list[str] = []
    custom_raw_chunks: list[str] = []
    custom_lines: list[str] = []
    legacy = False
    matched_option_count = 0

    for raw_line in body_text.split("\n"):
        stripped = raw_line.strip()
        if not stripped:
            if custom_raw_chunks and custom_raw_chunks[-1] != "":
                custom_raw_chunks.append("")
            continue

        if not intro_name and not matched_lines and not custom_lines:
            m_zh = _INTRO_ZH_RE.fullmatch(stripped)
            if m_zh and m_zh.group(1).strip():
                intro_name = m_zh.group(1).strip()
                intro_lang = "zh"
                matched_lines.append(stripped)
                continue
            m_en = _INTRO_EN_RE.fullmatch(stripped)
            if m_en and m_en.group(1).strip():
                intro_name = m_en.group(1).strip()
                intro_lang = "en"
                matched_lines.append(stripped)
                continue

        m_bul = _BULLET_RE.match(stripped)
        if m_bul:
            bullet_body = m_bul.group(1).strip()
            hit_pro = _PROACTIVE_LOOKUP.get(bullet_body)
            if hit_pro is not None:
                mode_id, line_lang, is_legacy = hit_pro
                if proactive_mode is None or proactive_mode == mode_id:
                    proactive_mode = mode_id
                    lang_votes[line_lang] += 1
                    legacy = legacy or is_legacy
                    matched_lines.append(stripped)
                    matched_option_count += 1
                    continue

            hit_style = _STYLE_LOOKUP.get(bullet_body)
            if hit_style is not None:
                style_id, line_lang = hit_style
                if base_style is None or base_style == style_id:
                    base_style = style_id
                    lang_votes[line_lang] += 1
                    matched_lines.append(stripped)
                    matched_option_count += 1
                    continue

            hit_char = _CHAR_LOOKUP.get(bullet_body)
            if hit_char is not None:
                char_id, char_val, line_lang = hit_char
                if char_id not in seen_chars or characteristics[char_id] == char_val:
                    seen_chars.add(char_id)
                    characteristics[char_id] = char_val
                    lang_votes[line_lang] += 1
                    matched_lines.append(stripped)
                    matched_option_count += 1
                    continue

            hit_trait = _TRAIT_LOOKUP.get(bullet_body)
            if hit_trait is not None:
                trait_id, line_lang = hit_trait
                if trait_id in traits or len(traits) < MAX_TRAIT_TAGS:
                    if trait_id not in traits:
                        traits.append(trait_id)
                    lang_votes[line_lang] += 1
                    matched_lines.append(stripped)
                    matched_option_count += 1
                    continue

        custom_lines.append(stripped)
        custom_raw_chunks.append(raw_line.rstrip())

    # Require at least one recognized option bullet; an arbitrary "You are ..." sentence with
    # no generated bullets is custom persona prose, not a wizard-generated SOUL.md.
    if matched_option_count == 0:
        all_custom = [ln.strip() for ln in body_text.split("\n") if ln.strip()]
        return {
            "status": "custom",
            "detected": False,
            "needs_normalize": True,
            "has_custom_lines": True,
            "legacy": False,
            "lang": fallback_lang,
            "detected_name": "",
            "spec": {
                "proactive_mode": fallback_pro,
                "base_style": DEFAULT_SPEC["base_style"],
                "characteristics": dict(DEFAULT_SPEC["characteristics"]),
                "traits": [],
            },
            "matched_lines": [],
            "custom_lines": all_custom,
            "custom_text": body_text,
            "body_text": body_text,
        }

    if intro_lang:
        lang_votes[intro_lang] += 1
    if lang_votes["zh"] > lang_votes["en"]:
        detected_lang = "zh"
    elif lang_votes["en"] > lang_votes["zh"]:
        detected_lang = "en"
    else:
        detected_lang = fallback_lang

    while custom_raw_chunks and custom_raw_chunks[-1] == "":
        custom_raw_chunks.pop()
    custom_text = "\n".join(custom_raw_chunks).strip()
    status = "mixed" if custom_lines else "standard"
    return {
        "status": status,
        "detected": True,
        "needs_normalize": False,
        "has_custom_lines": bool(custom_lines),
        "legacy": legacy,
        "lang": detected_lang,
        "detected_name": intro_name,
        "spec": {
            "proactive_mode": proactive_mode or fallback_pro,
            "base_style": base_style or "default",
            "characteristics": characteristics,
            "traits": traits,
        },
        "matched_lines": matched_lines,
        "custom_lines": custom_lines,
        "custom_text": custom_text,
        "body_text": body_text,
    }


def synthesize_soul(
    spec: dict[str, Any] | None,
    *,
    name: str = "",
    lang: str = "zh",
    extra_text: str = "",
    extra_lines: list[str] | tuple[str, ...] | None = None,
) -> str:
    """Generate a pure-trait SOUL.md draft from structured wizard choices (personality,
    disposition, and voice only — zero procedural scripts or tool/runtime instructions).
    Optional `extra_text` / `extra_lines` are preserved verbatim below the generated lines."""
    lang = _resolve_lang(lang, default="zh")
    cfg = {**DEFAULT_SPEC, **(spec or {})}
    proactive_mode = str(cfg.get("proactive_mode") or "active")
    base_style = str(cfg.get("base_style") or "default")
    chars = {**DEFAULT_SPEC["characteristics"], **(cfg.get("characteristics") or {})}
    traits = [str(t) for t in (cfg.get("traits") or ()) if str(t) in TRAIT_TAG_IDS][:MAX_TRAIT_TAGS]

    lines: list[str] = []
    if name.strip():
        lines.append(f"你是 {name.strip()}。" if lang == "zh" else f"You are {name.strip()}.")

    # 1. Disposition / initiative trait (pure personality, zero procedural scripts)
    disp = _PROACTIVE_TRAIT_LINES[lang].get(proactive_mode) or _PROACTIVE_TRAIT_LINES[lang]["off"]
    lines.append(f"- {disp}")

    # 2. Base style
    if base_style in _STYLE_LINES[lang]:
        lines.append(f"- {_STYLE_LINES[lang][base_style]}")

    # 3. Characteristics (only emit non-default overrides, plus explicit emoji preference)
    for key in ("warmth", "length", "pushback", "emoji"):
        val = str(chars.get(key) or "default")
        text = (_CHAR_LINES[lang].get(key) or {}).get(val)
        if text:
            lines.append(f"- {text}")

    # 4. Selected trait tags
    for tid in traits:
        text = _TRAIT_LINES[lang].get(tid)
        if text:
            lines.append(f"- {text}")

    core = "\n".join(lines).strip()
    preserved = str(extra_text or "").replace("\r\n", "\n").strip()
    if not preserved and extra_lines:
        preserved = "\n".join(str(ln).rstrip() for ln in extra_lines if str(ln).strip()).strip()
    if preserved:
        return f"{core}\n\n{preserved}" if core else preserved
    return core


def catalog_payload(root: Path | None = None) -> dict[str, Any]:
    """Full SSOT catalog returned by `GET /api/agent/presets` for Web App & CLI/TUI."""
    from harness_agent.memory import state

    used_presets: list[str] = []
    for ident_id in state.identities(root):
        try:
            used_presets.append(state.Identity(ident_id, root=root, create=False).avatar_preset)
        except Exception:
            continue
    owner = read_owner_profile(root)
    return {
        "avatars": list(AVATAR_PRESETS),
        "neutral_avatars": list(NEUTRAL_AVATAR_PRESETS),
        "bean_avatars": list(BEAN_AVATAR_PRESETS),
        "ghost_avatars": list(GHOST_AVATAR_PRESETS),
        "suggested_avatar": pick_next_avatar_preset(used_presets),
        "owner_profile": owner,
        "proactive_modes": list(PROACTIVE_MODES),
        "base_styles": list(BASE_STYLES),
        "characteristics": list(CHARACTERISTICS),
        "trait_tags": list(TRAIT_TAGS),
        "max_trait_tags": MAX_TRAIT_TAGS,
        "defaults": {
            **DEFAULT_SPEC,
            "owner_name": str(owner.get("owner_name") or ""),
        },
    }
