"""Conexão com o Postgres (Neon) e criação das tabelas.

A string de conexão vem da variável de ambiente DATABASE_URL. No Neon, use no app
a string "pooled" (o host tem -pooler no nome).

O que este módulo resolve:
  - um pool de conexões por processo (o gunicorn cria um por worker);
  - tentar de novo quando a conexão cai: no plano gratuito o Neon suspende o banco
    depois de alguns minutos parado, e o primeiro acesso depois disso pode falhar
    ou demorar;
  - criar as tabelas se ainda não existirem, com uma trava para que os workers
    não briguem ao subir ao mesmo tempo.
"""
import atexit
import logging
import os
import threading
import time

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

log = logging.getLogger("gravitas.db")

# Quanto esperar pelo banco. O pior caso de uma chamada é (RETRIES + 1) x POOL_TIMEOUT mais as
# pausas entre tentativas: 3 x 12 + 1,5 = 37,5 s. Isso PRECISA ficar abaixo dos 60 s do gunicorn
# e do cliente, senão a tela fica parada em "Conectando..." em vez de mostrar um erro.
RETRIES = 2            # tentativas extras depois da primeira (pausas de 0,5 s e 1 s)
CONNECT_TIMEOUT = 10   # segundos para o banco atender uma conexão nova
POOL_TIMEOUT = 12      # segundos esperando uma conexão do pool ficar disponível
LOCK_ID = 727_274      # número qualquer, só para a trava do CREATE TABLE

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          text PRIMARY KEY,
    username    text NOT NULL UNIQUE,
    salt        text NOT NULL,
    hash        text NOT NULL,
    iterations  integer NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sheets (
    id          text PRIMARY KEY,
    owner       text REFERENCES users (id) ON DELETE CASCADE,
    name        text NOT NULL,
    attrs       jsonb NOT NULL,
    inventory   jsonb NOT NULL DEFAULT '{}'::jsonb,
    conditions  jsonb NOT NULL DEFAULT '[]'::jsonb,
    hp          integer CHECK (hp IS NULL OR hp >= 0),
    mp          integer CHECK (mp IS NULL OR mp >= 0),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS sheets_owner_idx ON sheets (owner);

CREATE TABLE IF NOT EXISTS login_failures (
    id        bigserial PRIMARY KEY,
    username  text NOT NULL,
    at        timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS login_failures_username_at_idx ON login_failures (username, at);
"""

_lock = threading.Lock()
_pool = None
_ready = False


def _retry(action):
    delay = 0.5
    for attempt in range(RETRIES + 1):
        try:
            return action()
        except psycopg.OperationalError as err:
            log.warning("banco indisponível (tentativa %s de %s): %s", attempt + 1, RETRIES + 1, err)
            if attempt == RETRIES:
                raise
            time.sleep(delay)
            delay *= 2


def _make_pool() -> ConnectionPool:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    pool = ConnectionPool(
        url,
        min_size=0,                           # sem conexão parada: o Neon pode suspender
        max_size=int(os.environ.get("DB_POOL_MAX", "5")),
        timeout=POOL_TIMEOUT,                 # espera máxima por uma conexão (o padrão é 30 s)
        max_idle=240,                         # fecha conexões ociosas antes dos 5 min do Neon
        check=ConnectionPool.check_connection,   # descarta conexão morta antes de entregar
        kwargs={
            "row_factory": dict_row,
            "prepare_threshold": None,        # necessário atrás do pooler (PgBouncer) do Neon
            "connect_timeout": CONNECT_TIMEOUT,
        },
        open=False,
    )
    pool.open()
    return pool


def _ready_pool() -> ConnectionPool:
    """O pool, com as tabelas já criadas. Uma tentativa por chamada: quem repete é o run()."""
    global _pool, _ready
    if _ready:
        return _pool
    with _lock:                        # a trava cobre só a criação do pool (rápida)...
        if _pool is None:
            _pool = _make_pool()
        pool = _pool
    # ...e NÃO a espera pelo banco: threads em paralelo não formam fila, e quem serializa a
    # criação das tabelas é o próprio Postgres (a trava abaixo vale entre threads e workers)
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
        conn.execute(SCHEMA)
    _ready = True
    return pool


def run(action):
    """Executa action(conn) numa conexão do pool e devolve o resultado.

    Dá commit se tudo certo e rollback se der erro. Se a conexão cair (Neon
    acordando, por exemplo), tenta de novo algumas vezes antes de desistir.
    """
    def attempt():
        with _ready_pool().connection() as conn:
            return action(conn)
    return _retry(attempt)


def ping() -> None:
    """Testa a conexão com o banco, sem pool e sem tentar de novo (usado em /api/health)."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    with psycopg.connect(url, connect_timeout=CONNECT_TIMEOUT) as conn:
        conn.execute("SELECT 1")


def close() -> None:
    global _pool, _ready
    with _lock:
        if _pool is not None:
            _pool.close()
        _pool, _ready = None, False


atexit.register(close)