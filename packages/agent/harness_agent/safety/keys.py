"""An identity's key pair: Ed25519 (RFC 8032) forwarded from `harness.sdk.ed25519`.

The shared pure-stdlib implementation lives in `src/harness/core/ed25519.py` so both
the session host authentication layer and package identities share a single SSOT.
"""

from harness.sdk import ed25519 as _ed25519

public_key = _ed25519.public_key
sign = _ed25519.sign
verify = _ed25519.verify
generate = _ed25519.generate
fingerprint = _ed25519.fingerprint

__all__ = ["generate", "public_key", "sign", "verify", "fingerprint"]
