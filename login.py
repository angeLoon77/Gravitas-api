"""Contas e senhas, no Postgres (tabelas `users` e `login_failures`).

A senha nunca é guardada: fica só um hash (PBKDF2) com um salt aleatório por usuário.

Limite de tentativas: MAX_FAILURES erros seguidos para o MESMO usuário bloqueiam novos
logins desse usuário (até com a senha certa) por até FAILURE_WINDOW segundos. A conta é o
que se protege, e não o endereço IP, porque atrás do proxy do Render não dá para saber o IP
do jogador com segurança. Usuário que não existe é limitado igual, para não revelar quem
tem conta. Custo: quem erra de propósito o login de alguém consegue travar essa conta por
alguns minutos (mas nunca entrar nela).
"""
import hashlib
import hmac
import math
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

MAX_FAILURES = 5         # erros seguidos que bloqueiam
FAILURE_WINDOW = 600     # em segundos (10 minutos)


class TooManyAttempts(ValueError):
    """Login bloqueado por erros demais. `retry_after` é quantos segundos esperar."""

    def __init__(self, retry_after: int):
        minutes = math.ceil(retry_after / 60)
        super().__init__(f"Too many failed attempts. Try again in {minutes} minute(s).")
        self.retry_after = retry_after


def _normalize(username: str) -> str:
    username = username.strip().lower()
    if not USERNAME_RE.fullmatch(username):
        raise ValueError(
            "Username must have 3-20 characters: letters, numbers or underscore")
    return username


def _hash_password(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def _check_throttle(username: str) -> None:
    """Lança TooManyAttempts se este usuário já errou demais na janela. Roda ANTES do hash."""
    row = db.run(lambda conn: conn.execute(
        "SELECT count(*) AS n, COALESCE(extract(epoch FROM now() - min(at)), 0) AS age "
        "FROM login_failures "
        "WHERE username = %s AND at > now() - %s::double precision * interval '1 second'",
        (username, FAILURE_WINDOW)).fetchone())
    if row["n"] >= MAX_FAILURES:
        # quando o erro mais antigo sair da janela, o contador cai abaixo do limite
        raise TooManyAttempts(max(1, math.ceil(FAILURE_WINDOW - float(row["age"]))))


def _record_failure(username: str) -> None:
    def insert(conn):
        conn.execute("INSERT INTO login_failures (username) VALUES (%s)", (username,))
        conn.execute("DELETE FROM login_failures WHERE at < now() - interval '1 hour'")
    db.run(insert)


def _clear_failures(username: str) -> None:
    db.run(lambda conn: conn.execute(
        "DELETE FROM login_failures WHERE username = %s", (username,)))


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
    """Confere usuário e senha e devolve o id do usuário. Erro igual para qualquer falha."""
    try:
        username = _normalize(username)
    except ValueError:
        raise ValueError(INVALID_LOGIN) from None

    _check_throttle(username)        # bloqueado? nem gasta tempo calculando o hash

    row = db.run(lambda conn: conn.execute(
        "SELECT id, salt, hash, iterations FROM users WHERE username = %s",
        (username,)).fetchone())

    if row is None:
        # gasta o mesmo tempo de um login real, para não revelar se o usuário existe
        _hash_password(password, b"\x00" * 16, ITERATIONS)
        _record_failure(username)
        raise ValueError(INVALID_LOGIN)

    try:
        salt = bytes.fromhex(row["salt"])
        expected = bytes.fromhex(row["hash"])
        iterations = int(row["iterations"])
    except ValueError:
        _record_failure(username)
        raise ValueError(INVALID_LOGIN) from None

    candidate = _hash_password(password, salt, iterations)
    if not hmac.compare_digest(candidate, expected):
        _record_failure(username)
        raise ValueError(INVALID_LOGIN)

    _clear_failures(username)        # acertou: o contador de erros recomeça do zero
    return row["id"]


def delete_user(username: str) -> None:
    """Apaga a conta e, em cascata, as fichas dela."""
    username = _normalize(username)
    db.run(lambda conn: conn.execute("DELETE FROM users WHERE username = %s", (username,)))