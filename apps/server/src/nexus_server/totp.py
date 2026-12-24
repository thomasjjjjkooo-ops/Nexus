"""Pure-Python RFC 6238 TOTP and one-time recovery code helpers."""

import base64
import hashlib
import hmac
import secrets
import struct
from time import time
from urllib.parse import quote


def generate_secret() -> str:
    """Return an unpadded Base32-encoded 160-bit TOTP secret."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    padding = "=" * ((8 - len(cleaned) % 8) % 8)
    return base64.b32decode(cleaned + padding, casefold=True)


def totp_code(
    secret: str,
    *,
    for_time: int | None = None,
    step: int = 30,
    digits: int = 6,
) -> str:
    """Compute a 6-digit RFC 6238 HMAC-SHA1 TOTP code."""
    timestamp = int(time()) if for_time is None else int(for_time)
    counter = timestamp // step
    key = _decode_secret(secret)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(binary % (10**digits)).zfill(digits)


def verify_totp(
    secret: str,
    code: str,
    *,
    for_time: int | None = None,
    step: int = 30,
    digits: int = 6,
    window: int = 1,
) -> bool:
    """Verify a TOTP code within +/- `window` time steps using constant-time comparison."""
    normalized = code.strip().replace(" ", "").replace("-", "")
    if (
        len(normalized) != digits
        or not normalized.isascii()
        or not normalized.isdigit()
    ):
        return False
    base_time = int(time()) if for_time is None else int(for_time)
    matched = False
    for offset in range(-window, window + 1):
        timestamp = base_time + offset * step
        if timestamp < 0:
            continue
        expected = totp_code(secret, for_time=timestamp, step=step, digits=digits)
        if hmac.compare_digest(expected, normalized):
            matched = True
    return matched


def provisioning_uri(secret: str, username: str, issuer: str = "Nexus") -> str:
    """Return a standard otpauth://totp/ URI compatible with authenticator apps."""
    label = f"{quote(issuer)}:{quote(username)}"
    return (
        f"otpauth://totp/{label}?secret={secret}"
        f"&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"
    )


def hash_recovery_code(code: str) -> str:
    normalized = code.strip().upper().replace("-", "").replace(" ", "")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def generate_recovery_codes(count: int = 8) -> tuple[list[str], list[str]]:
    """Generate human-readable one-time recovery codes and their SHA-256 digests."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    codes: list[str] = []
    hashes: list[str] = []
    for _ in range(count):
        part_a = "".join(secrets.choice(alphabet) for _ in range(4))
        part_b = "".join(secrets.choice(alphabet) for _ in range(4))
        code = f"{part_a}-{part_b}"
        codes.append(code)
        hashes.append(hash_recovery_code(code))
    return codes, hashes
