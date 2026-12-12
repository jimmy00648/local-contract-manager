"""本地单机安全服务：PBKDF2 密码哈希、签名 Cookie 会话、本地 API Key 加密与脱敏。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time

from app.config import ensure_data_dirs, get_secret_key_path

SESSION_COOKIE_NAME = "lcm_session"


def _get_or_create_secret_key() -> bytes:
    ensure_data_dirs()
    key_path = get_secret_key_path()
    if key_path.exists():
        raw = key_path.read_text(encoding="utf-8").strip()
        if len(raw) >= 32:
            return bytes.fromhex(raw)
    key = secrets.token_bytes(32)
    key_path.write_text(key.hex(), encoding="utf-8")
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return key


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(plain: str) -> str:
    """使用本地密钥对 API Key 做认证加密存储（纯标准库，零额外依赖）。"""
    if not plain:
        return ""
    key = _get_or_create_secret_key()
    nonce = secrets.token_bytes(16)
    data = plain.encode("utf-8")
    stream = _keystream(key, nonce, len(data))
    ct = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
    token = base64.urlsafe_b64encode(nonce + tag + ct).decode("ascii")
    return f"enc:v1:{token}"


def decrypt_secret(stored: str) -> str:
    if not stored:
        return ""
    if not stored.startswith("enc:v1:"):
        return stored
    try:
        raw = base64.urlsafe_b64decode(stored[7:].encode("ascii"))
        nonce, tag, ct = raw[:16], raw[16:32], raw[32:]
        key = _get_or_create_secret_key()
        expected_tag = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(tag, expected_tag):
            return ""
        stream = _keystream(key, nonce, len(ct))
        pt = bytes(a ^ b for a, b in zip(ct, stream))
        return pt.decode("utf-8")
    except Exception:
        return ""


def mask_api_key(plain: str) -> str:
    if not plain:
        return ""
    if len(plain) <= 8:
        return "*" * len(plain)
    return f"{plain[:3]}***{plain[-4:]}"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return f"pbkdf2:sha256:{salt.hex()}:{dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash or not stored_hash.startswith("pbkdf2:sha256:"):
        return False
    parts = stored_hash.split(":")
    if len(parts) != 4:
        return False
    salt = bytes.fromhex(parts[2])
    expected = bytes.fromhex(parts[3])
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return hmac.compare_digest(actual, expected)


def create_session_token(ttl_hours: int = 12) -> str:
    key = _get_or_create_secret_key()
    exp = int(time.time()) + ttl_hours * 3600
    nonce = secrets.token_hex(8)
    payload = f"{exp}.{nonce}"
    sig = hmac.new(key, payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_token(token: str | None) -> bool:
    if not token:
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    exp_str, nonce, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    key = _get_or_create_secret_key()
    expected = hmac.new(key, f"{exp_str}.{nonce}".encode("ascii"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)
