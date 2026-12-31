import os
import secrets
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, render_template, request, session

import login as auth
import service


def _secret_key() -> str:
    """A chave que assina o cookie. Nunca fica escrita no código."""
    from_env = os.environ.get("FICHA_SECRET_KEY")
    if from_env:
        return from_env
    path = Path(__file__).resolve().parent / "instance" / "secret_key"
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        pass
    path.parent.mkdir(exist_ok=True)
    key = secrets.token_hex(32)
    try:
        # O_EXCL: se dois processos criarem ao mesmo tempo, só um vence. 0o600: só o dono lê.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text(encoding="utf-8").strip()
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(key)
    return key


app = Flask(__name__)
app.config.update(
    SECRET_KEY=_secret_key(),
    SESSION_COOKIE_HTTPONLY=True,          # o JavaScript da página não consegue ler o cookie
    SESSION_COOKIE_SAMESITE="Lax",         # outro site não consegue mandar o cookie junto
    SESSION_COOKIE_SECURE=os.environ.get("FICHA_HTTPS") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
)


def _json() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _owner() -> str:
    """Id do usuário logado, ou resposta 401 (a tela volta para o login)."""
    user_id = session.get("user_id")
    if not isinstance(user_id, str) or not user_id:
        abort(401)
    return user_id


@app.errorhandler(ValueError)
def _erro(err):
    """Qualquer ValueError das regras vira uma resposta JSON que a tela mostra."""
    texto = str(err)
    return jsonify(error=texto), (404 if "not found" in texto else 400)


@app.errorhandler(401)
def _sem_login(_err):
    return jsonify(error="Login required."), 401


@app.before_request
def _mesma_origem():
    """Pedidos que mudam algo só valem se vierem desta própria página."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc != request.host:
        return jsonify(error="Cross-site request blocked."), 403
    return None


@app.after_request
def _cabecalhos(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"     # dados do usuário não ficam em cache
    return response


@app.get("/")
def index():
    return render_template("ficha.html")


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


@app.post("/api/register")
def register():
    username, password = _credentials()
    user_id = auth.register_user(username, password)
    _start_session(user_id, username.strip().lower())
    return jsonify(username=session["username"]), 201


@app.post("/api/login")
def login():
    username, password = _credentials()
    try:
        user_id = auth.login_user(username, password)
    except ValueError as err:
        return jsonify(error=str(err)), 401        # mensagem igual para qualquer falha
    _start_session(user_id, username.strip().lower())
    return jsonify(username=session["username"])


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
def me():
    """Quem está logado. Sem login NÃO é erro: devolve username null (a tela mostra o login)."""
    if not session.get("user_id"):
        return jsonify(username=None)
    return jsonify(username=session.get("username", ""))


# ------------------------------------------------------------------ fichas
@app.get("/api/sheets")
def list_sheets():
    return jsonify(service.list_sheets(_owner()))


@app.post("/api/sheets")
def create_sheet():
    owner = _owner()
    id_ = service.create(owner, _json().get("name"))
    return jsonify(service.view(owner, id_)), 201


@app.get("/api/sheets/<id_>")
def get_sheet(id_):
    return jsonify(service.view(_owner(), id_))


@app.patch("/api/sheets/<id_>")
def update_sheet(id_):
    owner, body = _owner(), _json()
    service.update_profile(owner, id_, name=body.get("name"), level=body.get("level"),
                           points=body.get("points"))
    return jsonify(service.view(owner, id_))


@app.post("/api/sheets/<id_>/vitals")
def vitals(id_):
    owner, body = _owner(), _json()
    service.change_vitals(owner, id_, body.get("hp", 0), body.get("mp", 0))
    return jsonify(service.view(owner, id_))


@app.put("/api/sheets/<id_>/conditions/<key>")
def condition(id_, key):
    owner = _owner()
    service.set_condition(owner, id_, key, _json().get("active"))
    return jsonify(service.view(owner, id_))


@app.post("/api/sheets/<id_>/inventory/add")
def inventory_add(id_):
    owner, body = _owner(), _json()
    service.add_item(owner, id_, body.get("name"), body.get("quantity", 1))
    return jsonify(service.view(owner, id_))


@app.post("/api/sheets/<id_>/inventory/remove")
def inventory_remove(id_):
    owner, body = _owner(), _json()
    service.remove_item(owner, id_, body.get("name"), body.get("quantity", 1))
    return jsonify(service.view(owner, id_))


@app.delete("/api/sheets/<id_>")
def delete_sheet(id_):
    service.delete(_owner(), id_)
    return jsonify(ok=True)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
