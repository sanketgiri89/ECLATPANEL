"""Minimal RFC 6238 TOTP (Google Authenticator compatible), no dependencies."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def code_at(secret, t):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    h = hmac.new(key, struct.pack(">Q", int(t // 30)), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"


def verify(secret, code, window=1):
    code = "".join(c for c in str(code or "") if c.isdigit())
    if len(code) != 6 or not secret:
        return False
    now = time.time()
    return any(hmac.compare_digest(code_at(secret, now + i * 30), code) for i in range(-window, window + 1))


def uri(secret, account, issuer="Eclatrecon Panel"):
    return f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}&issuer={quote(issuer)}"
