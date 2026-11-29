"""
Cryptographic Wallet Signature Verification for Gno.land (Adena / Tendermint Secp256k1).
Verifies that a base64 secp256k1 public key derives the claimed g1... bech32 address
and that the signature was produced by its private key over a server-issued nonce.
"""

import base64
import hashlib
import json
from typing import Any

import ecdsa
from ecdsa.util import sigdecode_string

BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _bech32_polymod(values: list[int]) -> int:
    generator = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for value in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ value
        for i in range(5):
            chk ^= generator[i] if ((top >> i) & 1) else 0
    return chk


def _bech32_hrp_expand(hrp: str) -> list[int]:
    return [ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp]


def _convertbits(data: bytes, frombits: int, tobits: int, pad: bool = True) -> list[int]:
    acc = 0
    bits = 0
    ret = []
    maxv = (1 << tobits) - 1
    max_acc = (1 << (frombits + tobits - 1)) - 1
    for value in data:
        acc = ((acc << frombits) | value) & max_acc
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            ret.append((acc >> bits) & maxv)
    if pad and bits:
        ret.append((acc << (tobits - bits)) & maxv)
    return ret


def pubkey_to_gno_address(compressed_pubkey: bytes) -> str:
    """Derives a Gno bech32 address (g1...) from a 33-byte compressed secp256k1 public key."""
    sha = hashlib.sha256(compressed_pubkey).digest()
    ripe = hashlib.new("ripemd160", sha).digest()
    data = _convertbits(ripe, 8, 5, pad=True)
    hrp = "g"
    values = _bech32_hrp_expand(hrp) + data
    polymod = _bech32_polymod([*values, 0, 0, 0, 0, 0, 0]) ^ 1
    checksum = [(polymod >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(BECH32_CHARSET[d] for d in (data + checksum))


def verify_wallet_signature(
    address: str,
    nonce: str,
    pub_key_b64: str,
    signature_b64: str,
    sign_doc: Any = None,
) -> bool:
    """
    Verifies:
    1. pub_key_b64 is a valid 33-byte compressed secp256k1 key matching `address`.
    2. `nonce` is bound to the signed payload (either inside canonical `sign_doc` or raw nonce bytes).
    3. `signature_b64` is a valid 64-byte secp256k1 signature over SHA-256 of the payload.
    """
    if not address or not nonce or not pub_key_b64 or not signature_b64:
        return False

    try:
        pub_bytes = base64.b64decode(pub_key_b64, validate=True)
        sig_bytes = base64.b64decode(signature_b64, validate=True)
        if len(pub_bytes) != 33 or len(sig_bytes) != 64:
            return False

        derived_addr = pubkey_to_gno_address(pub_bytes)
        if derived_addr != address:
            return False

        if sign_doc is not None:
            if isinstance(sign_doc, str):
                canonical_bytes = sign_doc.encode("utf-8")
            else:
                canonical_bytes = json.dumps(sign_doc, separators=(",", ":"), sort_keys=True).encode("utf-8")

            nonce_bytes = nonce.encode("utf-8")
            nonce_bound = nonce_bytes in canonical_bytes
            if not nonce_bound and isinstance(sign_doc, dict):
                # Adena SignArbitrary wraps authMsg as base64 inside msgs[0].value.data (ADR-036)
                for msg in sign_doc.get("msgs") or []:
                    if isinstance(msg, dict) and msg.get("type") == "sign/MsgSignData":
                        raw_data_b64 = (msg.get("value") or {}).get("data") or ""
                        try:
                            if nonce_bytes in base64.b64decode(raw_data_b64):
                                nonce_bound = True
                                break
                        except Exception:
                            pass
            if not nonce_bound:
                return False
            digest = hashlib.sha256(canonical_bytes).digest()
        else:
            digest = hashlib.sha256(nonce.encode("utf-8")).digest()

        vk = ecdsa.VerifyingKey.from_string(pub_bytes, curve=ecdsa.SECP256k1)
        return vk.verify_digest(sig_bytes, digest, sigdecode=sigdecode_string)
    except Exception:
        return False
