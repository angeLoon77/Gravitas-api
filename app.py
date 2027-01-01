import os
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

import api

FRONTEND = Path(__file__).resolve().parent / "frontend"


def _secret_key() -> str:
    """A chave que assina o cookie. Nunca fica escrita no código."""
    from_env = os.environ.get("FICHA_SECRET_KEY")
    if from_env:
        return from_env
    if os.environ.get("FICHA_HTTPS") == "1":
        # em produção o disco do servidor é temporário: uma chave guardada nele mudaria a
        # cada reinício e deslogaria todo mundo. Melhor não subir do que subir assim.
        raise RuntimeError("Set FICHA_SECRET_KEY in production (FICHA_HTTPS=1).")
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


def _allowed_origins() -> set:
    raw = os.environ.get("FICHA_ALLOWED_ORIGINS", "")
    return {origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()}


def create_app(secret_key: Optional[str] = None) -> Flask:
    """Monta o servidor. A chave secreta só é lida/criada aqui, não ao importar o arquivo."""
    app = Flask(__name__, static_folder=None)    # o site é entregue pelas rotas abaixo
    app.config.update(
        SECRET_KEY=secret_key or _secret_key(),
        SESSION_COOKIE_HTTPONLY=True,          # o JavaScript da página não consegue ler o cookie
        SESSION_COOKIE_SAMESITE="Lax",         # outro site não consegue mandar o cookie junto
        SESSION_COOKIE_SECURE=os.environ.get("FICHA_HTTPS") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    )
    app.register_blueprint(api.bp)
    api_prefix = api.PREFIX + "/"
    allowed = _allowed_origins()

    @app.before_request
    def _mesma_origem():
        """Pedidos que mudam algo só valem se vierem desta própria página."""
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return None
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host and origin not in allowed:
            return jsonify(error="Cross-site request blocked."), 403
        return None

    @app.after_request
    def _cabecalhos(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.path.startswith(api_prefix):
            response.headers["Cache-Control"] = "no-store"   # dados do usuário não ficam em cache
            origin = request.headers.get("Origin")
            if origin in allowed:                            # CORS só para os fronts liberados
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers.add("Vary", "Origin")
                if request.method == "OPTIONS":              # o "pode?" que o navegador faz antes
                    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
                    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
                    response.headers["Access-Control-Max-Age"] = "600"
        return response

    @app.errorhandler(HTTPException)
    def _erro_http(err):
        """404, 405 etc.: na API viram JSON (a tela lê o campo error); no site, a página padrão."""
        if request.path.startswith(api_prefix):
            return jsonify(error=err.name), err.code
        return err

    # ------------------------------------------------------------------ site
    @app.get("/")
    def index():
        if not (FRONTEND / "index.html").is_file():
            return jsonify(service="Gravitas API")      # instalação só com a API, sem site
        return send_from_directory(FRONTEND, "index.html")

    @app.get("/<path:filename>")
    def site_file(filename):
        """CSS, JS, imagens... Qualquer arquivo da pasta frontend/, menos os escondidos."""
        if any(part.startswith(".") for part in Path(filename).parts):
            abort(404)
        return send_from_directory(FRONTEND, filename)

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)