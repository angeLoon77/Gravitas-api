"""Regras da ficha para o site. Não usa Flask, então dá para testar sozinho.

O site (app.py) só traduz pedidos HTTP em chamadas destas funções. As regras de
jogo vêm do SEU attributes.py (dados, PV, PM, defesas, condições); guardar e
ler é com o storage.py; o limite de itens é do seu inventory.py.

Toda função recebe o `owner` (id do usuário logado) como PRIMEIRO parâmetro e o
repassa ao storage, que só deixa mexer nas fichas desse dono. Como não tem valor
padrão, esquecer de passar o dono dá erro na hora, em vez de abrir fichas alheias.
"""
from typing import Any, Dict, List, Optional, Tuple

import storage
from attributes import (calc_debuffs, default_player_attributes,
                        dice_calculator, player_stats)
from inventory import max_items, Inventory
from storage import ID_RE, Sheet

# Mesmas regras do choose_player_attributes(): de 1 a 4 pontos por atributo.
MIN_POINTS, MAX_POINTS = 1, 4

# Posição de cada atributo na tupla attrs: (level, vigor, dexterity, might, willpower, dice)
POSICAO = {"vigor": 1, "dexterity": 2, "might": 3, "willpower": 4}

# (chave, rótulo na tela, ícone). A chave é a do dice_calculator/calc_debuffs.
ATRIBUTOS = [("vigor", "Vigor", "💪"), ("dexterity", "Destreza", "🦶"),
             ("might", "Might", "✊"), ("willpower", "Vontade", "🧠")]

# Os mesmos nomes que o calc_debuffs reconhece (ele ignora qualquer outro).
CONDICOES = [("slowed", "Lento"), ("shaken", "Abalado"), ("knocked", "Nocauteado"),
             ("weakened", "Enfraquecido"), ("enraged", "Enfurecido"),
             ("poisoned", "Envenenado")]


# ----------------------------------------------------------------- validações
def _id(id_: Any) -> str:
    """O id vem da URL e vira nome de arquivo: só o formato do storage.new_id()."""
    if not isinstance(id_, str) or not ID_RE.fullmatch(id_):
        raise ValueError(f"Sheet '{id_}' not found.")
    return id_


def _owner(owner: Any) -> str:
    """Sem dono o storage não filtra nada (owner=None vale para 'todas'), então o
    service recusa dono vazio: é a última barreira contra abrir fichas alheias."""
    if not isinstance(owner, str) or not owner:
        raise ValueError("An owner is required.")
    return owner


def _int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be a whole number.")
    return value


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} cannot be empty.")
    return value.strip()


def _current(saved: Optional[int], maximum: int) -> int:
    """None = cheio. Nunca passa do máximo (ele pode ter diminuído)."""
    return maximum if saved is None else min(saved, maximum)


def _to_store(value: int, maximum: int) -> Optional[int]:
    """Cheio é guardado como None, para acompanhar o máximo se ele aumentar."""
    return None if value >= maximum else value


def _with_points(attrs: Tuple[int, ...], key: str, points: int) -> Tuple[int, ...]:
    lista = list(attrs)
    lista[POSICAO[key]] = points
    return tuple(lista)


# ------------------------------------------------------------------- leitura
def list_sheets(owner: str) -> List[Dict[str, str]]:
    return [{"id": i, "name": n} for i, n in storage.list_sheets(_owner(owner))]


def view(owner: str, id_: str) -> Dict[str, Any]:
    """Tudo o que a tela precisa, já calculado pelo seu attributes.py."""
    owner, id_ = _owner(owner), _id(id_)
    sheet = storage.load_sheet(id_, owner)
    health, mana, armor, magic_armor = player_stats(sheet.attrs)
    now = calc_debuffs(sheet.attrs, sheet.conditions)
    hp = _current(sheet.hp, health)
    mp = _current(sheet.mp, mana)
    crisis = health // 2

    attributes = []
    for key, label, icon in ATRIBUTOS:
        dice_key = f"{key}_dice"
        attributes.append({
            "key": key, "label": label, "icon": icon,
            "points": sheet.attrs[POSICAO[key]],
            "base": dice_calculator(dice_key, sheet.attrs),
            "current": now[key],
            "options": [{"points": n,
                         "die": dice_calculator(dice_key, _with_points(sheet.attrs, key, n))}
                        for n in range(MIN_POINTS, MAX_POINTS + 1)],
        })

    items = [{"name": n, "quantity": q} for n, q in Inventory.from_dict(sheet.inventory).list_items()]
    return {
        "id": id_,
        "name": sheet.name,
        "level": sheet.attrs[0],
        "attributes": attributes,
        "stats": {"hp": hp, "hp_max": health, "mp": mp, "mp_max": mana,
                  "crisis": crisis, "in_crisis": hp <= crisis,
                  "armor": armor, "magic_armor": magic_armor},
        "conditions": [{"key": k, "label": label, "active": k in sheet.conditions}
                       for k, label in CONDICOES],
        "inventory": {"items": items, "total": sum(i["quantity"] for i in items),
                      "max": max_items},
    }


# ------------------------------------------------------------------ mudanças
def create(owner: str, name: Any) -> str:
    nome = name.strip() if isinstance(name, str) and name.strip() else "Novo jogador"
    sheet = Sheet(nome, default_player_attributes(), {}, [])
    id_ = storage.new_id()
    owner = _owner(owner)
    storage.save_sheet(id_, sheet, owner)
    return id_


def update_profile(owner: str, id_: str, name: Any = None, level: Any = None,
                   points: Any = None) -> None:
    owner, id_ = _owner(owner), _id(id_)
    sheet = storage.load_sheet(id_, owner)
    attrs = list(sheet.attrs)

    if name is not None:
        sheet = sheet._replace(name=_text(name, "Name"))
    if level is not None:
        attrs[0] = _int(level, "Level")
    if points is not None:
        if not isinstance(points, dict):
            raise ValueError("points must be an object.")
        for key, value in points.items():
            if key not in POSICAO:
                raise ValueError(f"Invalid attribute: {key}")
            attrs[POSICAO[key]] = _int(value, key)

    # As mesmas regras (e mensagens) do seu choose_player_attributes()
    pontos = [attrs[i] for i in POSICAO.values()]
    if attrs[0] < 1:
        raise ValueError("Level must be at least 1.")
    if any(p > MAX_POINTS for p in pontos):
        raise ValueError("You can only assign a maximum of 4 points to each attribute.")
    if any(p < MIN_POINTS for p in pontos):
        raise ValueError("You must assign at least 1 point to each attribute.")

    novo = tuple(attrs)
    health, mana, _, _ = player_stats(novo)
    # Se o máximo diminuiu, o PV/PM atual acompanha (nunca passa do máximo)
    sheet = sheet._replace(
        attrs=novo,
        hp=None if sheet.hp is None else _to_store(min(sheet.hp, health), health),
        mp=None if sheet.mp is None else _to_store(min(sheet.mp, mana), mana))
    storage.save_sheet(id_, sheet, owner)


def change_vitals(owner: str, id_: str, hp: Any = 0, mp: Any = 0) -> None:
    """hp e mp são VARIAÇÕES (ex.: -5 tira 5 de PV). O resultado fica entre 0 e o máximo."""
    owner, id_ = _owner(owner), _id(id_)
    sheet = storage.load_sheet(id_, owner)
    health, mana, _, _ = player_stats(sheet.attrs)
    novo_hp = max(0, min(health, _current(sheet.hp, health) + _int(hp, "hp")))
    novo_mp = max(0, min(mana, _current(sheet.mp, mana) + _int(mp, "mp")))
    storage.save_sheet(id_, sheet._replace(hp=_to_store(novo_hp, health),
                                           mp=_to_store(novo_mp, mana)), owner)


def set_condition(owner: str, id_: str, key: str, active: Any) -> None:
    owner, id_ = _owner(owner), _id(id_)
    if key not in {k for k, _ in CONDICOES}:
        raise ValueError(f"Invalid condition: {key}")
    if not isinstance(active, bool):
        raise ValueError("active must be true or false.")
    sheet = storage.load_sheet(id_, owner)
    ligadas = set(sheet.conditions)
    if active:
        ligadas.add(key)
    else:
        ligadas.discard(key)
    storage.save_sheet(id_, sheet._replace(conditions=sorted(ligadas)), owner)


def add_item(owner: str, id_: str, name: Any, quantity: Any = 1) -> None:
    owner, id_ = _owner(owner), _id(id_)
    sheet = storage.load_sheet(id_, owner)
    inventory = Inventory.from_dict(sheet.inventory)       # o limite de 6 é do add_item
    inventory.add_item(_text(name, "Item name"), _int(quantity, "Quantity"))
    storage.save_sheet(id_, sheet._replace(inventory=inventory.to_dict()), owner)


def remove_item(owner: str, id_: str, name: Any, quantity: Any = 1) -> None:
    owner, id_ = _owner(owner), _id(id_)
    sheet = storage.load_sheet(id_, owner)
    inventory = Inventory.from_dict(sheet.inventory)
    inventory.remove_item(_text(name, "Item name"), _int(quantity, "Quantity"))
    storage.save_sheet(id_, sheet._replace(inventory=inventory.to_dict()), owner)


def delete(owner: str, id_: str) -> None:
    storage.delete_sheet(_id(id_), _owner(owner))
