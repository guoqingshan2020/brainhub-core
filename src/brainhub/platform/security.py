"""Password and opaque-session primitives. No credentials are logged."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets

SCRYPT_N = 32768
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")


def hash_password(password: str) -> str:
    if not 8 <= len(password) <= 128:
        raise ValueError("password must contain 8 to 128 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=8,
        p=1,
        dklen=32,
        maxmem=64 * 1024 * 1024,
    )
    return f"scrypt${SCRYPT_N}$8$1${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, n, r, p, salt_hex, expected_hex = encoded.split("$")
        if (algorithm, n, r, p) != ("scrypt", str(SCRYPT_N), "8", "1"):
            return False
        if len(salt_hex) != 32 or len(expected_hex) != 64 or len(password) > 128:
            return False
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(expected_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=SCRYPT_N,
            r=8,
            p=1,
            dklen=32,
            maxmem=64 * 1024 * 1024,
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, UnicodeError):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("invalid session token")
    return hashlib.sha256(token.encode("ascii")).hexdigest()


# Same work factor for unknown/disabled accounts; never a usable account password.
DUMMY_HASH = hash_password(secrets.token_urlsafe(32))
