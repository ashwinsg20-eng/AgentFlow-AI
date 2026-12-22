"""Local authentication: scrypt password hashes, server-side sessions, login throttling.

Session tokens are random 256-bit values sent only in an HttpOnly, SameSite=Strict cookie; the
database stores their SHA-256, so a leaked database does not yield usable sessions.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import threading
import time
import uuid

from fastapi import HTTPException, Request

from . import config, db

COOKIE = "agentflow_session"
_N, _R, _P = 2 ** 14, 8, 1
_ip_fail: dict[str, list[float]] = {}
_ip_lock = threading.Lock()
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")


# ------------------------------------------------------------------ passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return f"scrypt${_N}${_R}${_P}${b(salt)}${b(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                              dklen=len(base64.b64decode(dk)))
        return hmac.compare_digest(calc, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


_DUMMY = hash_password(secrets.token_hex(8))  # equalises timing for unknown usernames


def check_password_policy(password: str, username: str = "") -> None:
    if len(password) < config.MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {config.MIN_PASSWORD_LEN} characters")
    if len(password) > 256:
        raise HTTPException(400, "Password is too long")
    if username and username.lower() in password.lower():
        raise HTTPException(400, "Password must not contain the username")
    if len(set(password)) < 5:
        raise HTTPException(400, "Password is too simple")


# ------------------------------------------------------------------ users
def public(u: dict) -> dict:
    return {k: u[k] for k in ("id", "username", "role", "created_at", "disabled")}


def user_count() -> int:
    return (db.query_one("SELECT COUNT(*) AS n FROM users") or {}).get("n", 0)


def create_user(username: str, password: str, role: str = "user") -> dict:
    if not USERNAME_RE.match(username):
        raise HTTPException(400, "Username: 3-32 characters, letters, digits, . _ -")
    check_password_policy(password, username)
    if db.query_one("SELECT id FROM users WHERE lower(username)=lower(?)", (username,)):
        raise HTTPException(409, "Username already exists")
    uid = uuid.uuid4().hex[:12]
    db.insert("users", {"id": uid, "username": username, "password_hash": hash_password(password), "role": role,
                        "created_at": time.time(), "failed_logins": 0, "locked_until": 0, "disabled": 0})
    return db.query_one("SELECT * FROM users WHERE id=?", (uid,))


def setup_first_admin(username: str, password: str) -> dict:
    """First run only: create the admin and give them all data created before accounts existed."""
    with db._lock:
        if user_count():
            raise HTTPException(409, "Setup already completed")
        u = create_user(username, password, "admin")
        for t in ("runs", "benchmarks"):
            db.execute(f"UPDATE {t} SET user_id=? WHERE user_id IS NULL", (u["id"],))
        # memories are re-indexed so their Qdrant payload carries the owner (used as a search filter)
        db.execute("UPDATE memories SET user_id=?, indexed=0 WHERE user_id IS NULL", (u["id"],))
    return u


# ------------------------------------------------------------------ throttling
def _ip_blocked(ip: str) -> bool:
    now = time.time()
    with _ip_lock:
        recent = [t for t in _ip_fail.get(ip, []) if now - t < config.LOGIN_LOCK_S]
        _ip_fail[ip] = recent
        return len(recent) >= config.LOGIN_MAX_FAILURES * 4


def _ip_failed(ip: str) -> None:
    with _ip_lock:
        _ip_fail.setdefault(ip, []).append(time.time())


def login(username: str, password: str, ip: str) -> dict:
    if _ip_blocked(ip):
        raise HTTPException(429, "Too many failed logins from this address; try again later")
    u = db.query_one("SELECT * FROM users WHERE lower(username)=lower(?)", (username,))
    now = time.time()
    if u and u["locked_until"] and u["locked_until"] > now:
        raise HTTPException(429, f"Account temporarily locked; try again in {int(u['locked_until'] - now) + 1} s")
    ok = verify_password(password, u["password_hash"] if u else _DUMMY)
    if not u or not ok or u["disabled"]:
        _ip_failed(ip)
        if u:
            fails = (u["failed_logins"] or 0) + 1
            lock = now + config.LOGIN_LOCK_S if fails >= config.LOGIN_MAX_FAILURES else 0
            db.update("users", u["id"], {"failed_logins": 0 if lock else fails, "locked_until": lock})
        raise HTTPException(401, "Invalid username or password")
    db.update("users", u["id"], {"failed_logins": 0, "locked_until": 0})
    return u


# ------------------------------------------------------------------ sessions
def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(user_id: str, ip: str, ua: str) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.insert("sessions", {"id": _digest(token), "user_id": user_id, "created_at": now, "last_seen": now,
                           "expires_at": now + config.SESSION_TTL_S, "ip": ip[:64], "user_agent": ua[:200]})
    db.execute("DELETE FROM sessions WHERE expires_at < ? OR last_seen < ?", (now, now - config.SESSION_IDLE_S))
    return token


def revoke(token: str) -> None:
    db.execute("DELETE FROM sessions WHERE id=?", (_digest(token),))


def revoke_all(user_id: str) -> None:
    db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))


def session_user(token: str | None) -> dict | None:
    if not token or len(token) > 100:
        return None
    s = db.query_one("SELECT * FROM sessions WHERE id=?", (_digest(token),))
    now = time.time()
    if not s:
        return None
    if s["expires_at"] < now or s["last_seen"] < now - config.SESSION_IDLE_S:
        db.execute("DELETE FROM sessions WHERE id=?", (s["id"],))
        return None
    u = db.query_one("SELECT * FROM users WHERE id=?", (s["user_id"],))
    if not u or u["disabled"]:
        return None
    if now - s["last_seen"] > 60:  # sliding idle window, written at most once a minute
        db.execute("UPDATE sessions SET last_seen=? WHERE id=?", (now, s["id"]))
    return u


def set_cookie(response, token: str) -> None:
    response.set_cookie(COOKIE, token, max_age=config.SESSION_TTL_S, httponly=True, samesite="strict",
                        secure=config.COOKIE_SECURE, path="/api")


def clear_cookie(response) -> None:
    response.delete_cookie(COOKIE, path="/api", httponly=True, samesite="strict", secure=config.COOKIE_SECURE)


# ------------------------------------------------------------------ FastAPI dependencies
def current_user(request: Request) -> dict:
    u = session_user(request.cookies.get(COOKIE))
    if not u:
        raise HTTPException(401, "Not signed in")
    return u


def require_admin(request: Request) -> dict:
    u = current_user(request)
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator only")
    return u


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"
