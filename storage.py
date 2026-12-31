import re
import uuid
from typing import Dict, List, NamedTuple, Optional, Tuple

import psycopg
from psycopg.types.json import Jsonb

import database as db

fields = ("level", "vigor", "dexterity", "might", "willpower", "dice")

Attrs = tuple[int, ...]

ID_RE = re.compile(r"[0-9a-f]{8}")


class Sheet(NamedTuple):
    name: str
    attrs: Attrs
    inventory: Dict[str, int]
    conditions: List[str]
    hp: Optional[int] = None    # PV atual; None = cheio (acompanha o máximo)
    mp: Optional[int] = None    # PM atual; None = cheio


def _check_id(id_: str) -> str:
    # só aceita ids no formato do new_id(); o id vem da URL
    if not isinstance(id_, str) or not ID_RE.fullmatch(id_):
        raise ValueError(f"invalid sheet id: {id_!r}")
    return id_


def new_id() -> str:
    # 8 caracteres aleatórios; se, por azar, o código já existir, sorteia outro
    while True:
        id_ = uuid.uuid4().hex[:8]
        found = db.run(lambda conn: conn.execute(
            "SELECT 1 FROM sheets WHERE id = %s", (id_,)).fetchone())
        if found is None:
            return id_


def _check_conditions(data: object) -> List[str]:
    """Condições: uma lista de textos. Normaliza (minúsculas), tira repetidas e ordena."""
    if not isinstance(data, list):
        raise ValueError("conditions must be a list")
    names = set()
    for item in data:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("condition names must be non-empty text")
        names.add(item.strip().lower())
    return sorted(names)


def _check_vital(value: object, label: str) -> Optional[int]:
    """PV/PM atuais: None (cheio) ou um inteiro >= 0. O máximo quem calcula é o
    attributes.py, então o limite superior é aplicado por quem usa a ficha."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be null or an integer >= 0")
    return value


def _check_inventory(data: object) -> Dict[str, int]:
    """Inventário: {nome: quantidade}, com quantidades inteiras >= 0."""
    if not isinstance(data, dict):
        raise ValueError("inventory must be an object")
    clean = {}
    for item, qtd in data.items():
        if not isinstance(item, str) or not item.strip():
            raise ValueError("item names must be non-empty text")
        if isinstance(qtd, bool) or not isinstance(qtd, int) or qtd < 0:
            raise ValueError("item quantities must be integers >= 0")
        clean[item] = qtd
    return clean


UPSERT = """
INSERT INTO sheets AS s (id, owner, name, attrs, inventory, conditions, hp, mp)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (id) DO UPDATE SET
    owner = EXCLUDED.owner, name = EXCLUDED.name, attrs = EXCLUDED.attrs,
    inventory = EXCLUDED.inventory, conditions = EXCLUDED.conditions,
    hp = EXCLUDED.hp, mp = EXCLUDED.mp, updated_at = now()
WHERE s.owner IS NULL OR s.owner = EXCLUDED.owner
"""


def save_sheet(id_: str, sheet: Sheet, owner: Optional[str] = None) -> None:
    """Salva (ou sobrescreve) a ficha 'id_' inteira."""
    id_ = _check_id(id_)
    if sheet.attrs is None or len(sheet.attrs) != len(fields):
        raise ValueError(f"attrs must have {len(fields)} values: {fields}")

    # Valida ANTES de gravar: dado inválido nunca chega ao banco.
    inventory = _check_inventory(sheet.inventory)
    conditions = _check_conditions(sheet.conditions)
    hp = _check_vital(sheet.hp, "hp")
    mp = _check_vital(sheet.mp, "mp")
    attrs = {name: int(value) for name, value in zip(fields, sheet.attrs)}

    def upsert(conn):
        return conn.execute(UPSERT, (id_, owner, sheet.name, Jsonb(attrs), Jsonb(inventory),
                                     Jsonb(conditions), hp, mp)).rowcount

    try:
        changed = db.run(upsert)
    except psycopg.errors.ForeignKeyViolation:
        raise ValueError("Unknown owner.") from None

    # 0 linhas = a ficha já existe e tem OUTRO dono (a regra está no WHERE do UPSERT,
    # então a checagem e a gravação acontecem juntas, sem brecha entre uma e outra)
    if changed == 0:
        raise ValueError(f"sheet '{id_}' not found")


def load_sheet(id_: str, owner: Optional[str] = None) -> Sheet:
    id_ = _check_id(id_)
    row = db.run(lambda conn: conn.execute(
        "SELECT owner, name, attrs, inventory, conditions, hp, mp FROM sheets WHERE id = %s",
        (id_,)).fetchone())

    # se foi informado um dono, a ficha precisa ser dele. Isso é checado antes de
    # ler os campos: quem não é o dono recebe "not found", nunca o erro interno.
    if row is None or (owner is not None and row["owner"] != owner):
        raise ValueError(f"sheet '{id_}' not found")

    try:
        attrs = tuple(int(row["attrs"][field]) for field in fields)
        inventory = {str(item): int(qtd) for item, qtd in row["inventory"].items()}
        conditions = _check_conditions(row["conditions"])
        hp = _check_vital(row["hp"], "hp")
        mp = _check_vital(row["mp"], "mp")
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError(f"Sheet '{id_}' is corrupted") from None

    return Sheet(row["name"], attrs, inventory, conditions, hp, mp)


def list_sheets(owner: Optional[str] = None) -> List[Tuple[str, str]]:
    "Devolve [(id, nome), ...] ordenado por nome. Com owner, só as fichas dele."
    rows = db.run(lambda conn: conn.execute(
        "SELECT id, name FROM sheets WHERE (%(owner)s::text IS NULL OR owner = %(owner)s) "
        "ORDER BY lower(name), id", {"owner": owner}).fetchall())
    return [(row["id"], row["name"]) for row in rows]


def delete_sheet(id_: str, owner: Optional[str] = None) -> None:
    id_ = _check_id(id_)

    def delete(conn):
        if owner is None:
            return conn.execute("DELETE FROM sheets WHERE id = %s", (id_,)).rowcount
        return conn.execute("DELETE FROM sheets WHERE id = %s AND owner = %s",
                            (id_, owner)).rowcount

    deleted = db.run(delete)
    if owner is not None and deleted == 0:
        raise ValueError(f"sheet '{id_}' not found")