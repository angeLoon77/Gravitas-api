from flask import Blueprint, abort, jsonify, request, session

import login as auth
import service

PREFIX = "/api"
bp = Blueprint("api", __name__, url_prefix=PREFIX)

def _json() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}

def _owner() -> str:
    user_id = session.get("user_id")
    if not isinstance(user_id, str) or not user_id:
        abort(401)
    return user_id

@bp.errorhandler(ValueError)
def _error(err):
    texto = str(err)
    return jsonify(error=texto), (404 if "not found" in texto else 400)

@bp.errorhandler(401)
def _no_login(_err):
    return jsonify(error="Login required."), 401

def _credentials() -> tuple:
    body = _json()
    username, password = body.get("username"), body.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        raise ValueError("Username and password are required.")
    return username, password

def _start_session(user_id: str, username: str) -> None:
    session.clear()                 
    session.permanent = True
    session["user_id"] = user_id
    session["username"] = username


@bp.post("/register")
def register():
    username, password = _credentials()
    user_id = auth.register_user(username, password)
    _start_session(user_id, username.strip().lower())
    return jsonify(username=session["username"]), 201

@bp.post("/login")
def login():
    username, password = _credentials()
    try:
        user_id = auth.login_user(username, password)
    except ValueError as err:
        return jsonify(error=str(err)), 401        
    _start_session(user_id, username.strip().lower())
    return jsonify(username=session["username"])

@bp.post("/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@bp.get("/me")
def me():
    if not session.get("user_id"):
        return jsonify(username=None)
    return jsonify(username=session.get("username", ""))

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