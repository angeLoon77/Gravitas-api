"""API da ficha: só rotas JSON, nenhuma página HTML.

É um Blueprint do Flask que o app.py monta em /api. Aqui entram só pedidos HTTP,
traduzidos em chamadas ao login.py (contas) e ao service.py (fichas). Nenhuma
regra de jogo mora aqui, e nada deste arquivo sabe que existe um site: quem
entrega a página é o app.py.

Como o login funciona (dois jeitos, e as rotas aceitam qualquer um):
  - TOKEN: login e cadastro devolvem um token assinado, que o front manda em cada
    pedido no cabeçalho "Authorization: Bearer <token>". É o jeito para um front
    hospedado em outro endereço (precisa de FICHA_ALLOWED_ORIGINS no app.py).
  - COOKIE: o Flask também guarda o id do usuário num cookie ASSINADO (a "sessão"),
    para um site servido pelo mesmo endereço da API.
Nos dois, as rotas de ficha usam o id do usuário como dono. A senha nunca é guardada.
"""
from typing import Optional

from flask import Blueprint, abort, current_app, jsonify, request, session
from itsdangerous import BadData, URLSafeTimedSerializer

import database as db
import login as auth
import service

PREFIX = "/api"
bp = Blueprint("api", __name__, url_prefix=PREFIX)

TOKEN_MAX_AGE = 7 * 24 * 3600      # 7 dias, igual à duração da sessão por cookie
_TOKEN_SALT = "gravitas-api-token"


def _json() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=_TOKEN_SALT)


def _make_token(user_id: str, username: str) -> str:
    return _serializer().dumps({"id": user_id, "username": username})


def _read_token(token: str) -> Optional[dict]:
    """O que o token diz, ou None se estiver adulterado ou vencido."""
    try:
        data = _serializer().loads(token, max_age=TOKEN_MAX_AGE)
    except BadData:
        return None
    if (isinstance(data, dict) and isinstance(data.get("id"), str) and data["id"]
            and isinstance(data.get("username"), str)):
        return data
    return None


def _identity() -> Optional[dict]:
    """Quem está pedindo: o token (se veio o cabeçalho Authorization) ou o cookie de sessão."""
    header = request.headers.get("Authorization")
    if header is not None:
        scheme, _, token = header.partition(" ")
        # cabeçalho presente mas inválido = não autenticado (não cai no cookie)
        return _read_token(token.strip()) if scheme.lower() == "bearer" else None
    user_id = session.get("user_id")
    if isinstance(user_id, str) and user_id:
        return {"id": user_id, "username": session.get("username", "")}
    return None


def _owner() -> str:
    """Id do usuário logado, ou resposta 401 (a tela volta para o login)."""
    identity = _identity()
    if identity is None:
        abort(401)
    return identity["id"]


@bp.errorhandler(ValueError)
def _erro(err):
    """Qualquer ValueError das regras vira uma resposta JSON que a tela mostra."""
    texto = str(err)
    return jsonify(error=texto), (404 if "not found" in texto else 400)


@bp.errorhandler(401)
def _sem_login(_err):
    return jsonify(error="Login required."), 401


@bp.errorhandler(auth.TooManyAttempts)
def _muitas_tentativas(err):
    """Erros demais no login: 429, com quantos segundos esperar no corpo e em Retry-After."""
    response = jsonify(error=str(err), retry_after=err.retry_after)
    response.status_code = 429
    response.headers["Retry-After"] = str(err.retry_after)
    return response


@bp.get("/health")
def health():
    """Para conferir o deploy: a API respondeu e o banco atendeu? Não pede login."""
    try:
        db.ping()
    except Exception:
        current_app.logger.exception("health: o banco não respondeu")     # o detalhe fica só no log
        return jsonify(api="ok", db="error"), 503
    return jsonify(api="ok", db="ok")


# ------------------------------------------------------------------- conta
def _credentials() -> tuple:
    body = _json()
    username, password = body.get("username"), body.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        raise ValueError("Username and password are required.")
    return username, password


def _start_session(user_id: str, username: str) -> None:
    session.clear()                 # começa uma sessão nova (nada da anterior sobra)
    session.permanent = True
    session["user_id"] = user_id
    session["username"] = username


@bp.post("/register")
def register():
    username, password = _credentials()
    user_id = auth.register_user(username, password)
    _start_session(user_id, username.strip().lower())
    return jsonify(username=session["username"],
                   token=_make_token(user_id, session["username"])), 201


@bp.post("/login")
def login():
    username, password = _credentials()
    try:
        user_id = auth.login_user(username, password)
    except auth.TooManyAttempts:
        raise                                      # vira 429 no handler acima
    except ValueError as err:
        return jsonify(error=str(err)), 401        # mensagem igual para qualquer falha
    _start_session(user_id, username.strip().lower())
    return jsonify(username=session["username"],
                   token=_make_token(user_id, session["username"]))


@bp.post("/logout")
def logout():
    """Encerra a sessão por cookie. O token é stateless: quem usa token "sai" apagando-o no front."""
    session.clear()
    return jsonify(ok=True)


@bp.get("/me")
def me():
    """Quem está logado. Sem login NÃO é erro: devolve username null (a tela mostra o login)."""
    identity = _identity()
    if identity is None:
        return jsonify(username=None)
    return jsonify(username=identity["username"])


# ------------------------------------------------------------------ fichas
@bp.get("/sheets")
def list_sheets():
    return jsonify(service.list_sheets(_owner()))


@bp.post("/sheets")
def create_sheet():
    owner = _owner()
    id_ = service.create(owner, _json().get("name"))
    return jsonify(service.view(owner, id_)), 201


@bp.get("/sheets/<id_>")
def get_sheet(id_):
    return jsonify(service.view(_owner(), id_))


@bp.patch("/sheets/<id_>")
def update_sheet(id_):
    owner, body = _owner(), _json()
    service.update_profile(owner, id_, name=body.get("name"), level=body.get("level"),
                           points=body.get("points"))
    return jsonify(service.view(owner, id_))


@bp.post("/sheets/<id_>/vitals")
def vitals(id_):
    owner, body = _owner(), _json()
    service.change_vitals(owner, id_, body.get("hp", 0), body.get("mp", 0))
    return jsonify(service.view(owner, id_))


@bp.put("/sheets/<id_>/conditions/<key>")
def condition(id_, key):
    owner = _owner()
    service.set_condition(owner, id_, key, _json().get("active"))
    return jsonify(service.view(owner, id_))


@bp.post("/sheets/<id_>/inventory/add")
def inventory_add(id_):
    owner, body = _owner(), _json()
    service.add_item(owner, id_, body.get("name"), body.get("quantity", 1))
    return jsonify(service.view(owner, id_))


@bp.post("/sheets/<id_>/inventory/remove")
def inventory_remove(id_):
    owner, body = _owner(), _json()
    service.remove_item(owner, id_, body.get("name"), body.get("quantity", 1))
    return jsonify(service.view(owner, id_))


@bp.delete("/sheets/<id_>")
def delete_sheet(id_):
    service.delete(_owner(), id_)
    return jsonify(ok=True)