import hashlib
import hmac
import re
import secrets
import uuid
import psycopg

import database as db

USERNAME_RE = re.compile(r"[a-z0-9_]{3,20}")
MIN_PASSWORD = 8
MAX_PASSWORD = 32
ITERATIONS = 600_000
INVALID_LOGIN = "Invalid username or password"


def _normalize(username: str) -> str:
    username = username.strip().lower()
    if not USERNAME_RE.fullmatch(username):
        raise ValueError(
            "Username must have 3-20 characters: letters, numbers or underscore")
    return username


def _hash_password(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def register_user(username: str, password: str) -> str:
    """Cria a conta e devolve o id do usuário (é esse id que vira o dono das fichas)."""
    username = _normalize(username)

    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError(
            f"Password must have {MIN_PASSWORD}-{MAX_PASSWORD} characters")

    salt = secrets.token_bytes(16)
    user_id = uuid.uuid4().hex
    password_hash = _hash_password(password, salt, ITERATIONS).hex()

    def insert(conn):
        conn.execute(
            "INSERT INTO users (id, username, salt, hash, iterations) VALUES (%s, %s, %s, %s, %s)",
            (user_id, username, salt.hex(), password_hash, ITERATIONS))

    try:
        db.run(insert)       # o UNIQUE do banco decide quem ganha se dois cadastros colidirem
    except psycopg.errors.UniqueViolation:
        raise ValueError("Username already taken") from None
    return user_id


def login_user(username: str, password: str) -> str:
    try:
        username = _normalize(username)
    except ValueError:
        raise ValueError(INVALID_LOGIN) from None

    row = db.run(lambda conn: conn.execute(
        "SELECT id, salt, hash, iterations FROM users WHERE username = %s",
        (username,)).fetchone())

    if row is None:
        # gasta o mesmo tempo de um login real, para não revelar se o usuário existe
        _hash_password(password, b"\x00" * 16, ITERATIONS)
        raise ValueError(INVALID_LOGIN)

    try:
        salt = bytes.fromhex(row["salt"])
        expected = bytes.fromhex(row["hash"])
        iterations = int(row["iterations"])
    except ValueError:
        raise ValueError(INVALID_LOGIN) from None

    candidate = _hash_password(password, salt, iterations)
    if not hmac.compare_digest(candidate, expected):
        raise ValueError(INVALID_LOGIN)
    return row["id"]


def delete_user(username: str) -> None:
    username = _normalize(username)
    db.run(lambda conn: conn.execute("DELETE FROM users WHERE username = %s", (username,)))