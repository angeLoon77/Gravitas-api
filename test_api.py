import os
import sys
import uuid

if not os.environ.get("TEST_DATABASE_URL"):
    sys.exit("Defina TEST_DATABASE_URL com um banco de TESTE (nunca o de produção).")
os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]

from itsdangerous import URLSafeTimedSerializer

import api as api_module
import app as site
import database as db
import login

failures = []


def check(label, ok):
    print(f"{'OK    ' if ok else 'FALHOU'}  {label}")
    if not ok:
        failures.append(label)


tag = uuid.uuid4().hex[:8]
ana_name, bia_name = f"t_ana_{tag}", f"t_bia_{tag}"

try:
    app = site.create_app(secret_key="chave-so-de-teste")
    ana, bia, anon = app.test_client(), app.test_client(), app.test_client()

    # --- a raiz e a API
    r = anon.get("/")
    check("GET / responde o JSON de status (este repo é só a API)",
          r.status_code == 200 and r.get_json() == {"service": "Gravitas API"})
    check("arquivo que não existe -> 404", anon.get("/nada.js").status_code == 404)
    check("arquivo escondido -> 404", anon.get("/.env").status_code == 404)

    saved = {k: os.environ.pop(k, None) for k in ("FICHA_SECRET_KEY", "FICHA_HTTPS")}
    os.environ["FICHA_HTTPS"] = "1"
    try:
        site.create_app()
        check("produção sem FICHA_SECRET_KEY não sobe", False)
    except RuntimeError:
        check("produção sem FICHA_SECRET_KEY não sobe", True)
    finally:
        os.environ.pop("FICHA_HTTPS", None)
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v

    r = anon.get("/api/sheets")
    check("sem login: 401 em JSON",
          r.status_code == 401 and r.get_json() == {"error": "Login required."})
    check("/api/me sem login devolve username null",
          anon.get("/api/me").get_json() == {"username": None})
    r = anon.get("/api/nao-existe")
    check("rota inexistente da API: 404 em JSON", r.status_code == 404 and "error" in r.get_json())
    r = anon.delete("/api/me")
    check("método errado na API: 405 em JSON", r.status_code == 405 and "error" in r.get_json())

    # --- conta
    r = ana.post("/api/register", json={"username": f" {ana_name.upper()} ", "password": "senha-da-ana-123"})
    check("cadastro: 201, username normalizado e token",
          r.status_code == 201 and r.get_json()["username"] == ana_name
          and isinstance(r.get_json().get("token"), str))
    r2 = bia.post("/api/register", json={"username": ana_name, "password": "outra-senha-123"})
    check("cadastro repetido: 400", r2.status_code == 400 and r2.get_json() == {"error": "Username already taken"})
    cookie = r.headers.get("Set-Cookie", "")
    check("cookie de sessão: HttpOnly e SameSite=Lax", "HttpOnly" in cookie and "SameSite=Lax" in cookie)
    check("/api/me depois de entrar", ana.get("/api/me").get_json() == {"username": ana_name})

    # --- ficha e inventário
    r = ana.post("/api/sheets", json={"name": "Ficha da Ana"})
    sheet = r.get_json()
    id_ = sheet["id"]
    check("criar ficha: 201 com o nome", r.status_code == 201 and sheet["name"] == "Ficha da Ana")

    r = ana.post(f"/api/sheets/{id_}/inventory/add", json={"name": "Potion", "quantity": 2})
    check("adicionar item",
          r.status_code == 200
          and r.get_json()["inventory"]["items"] == [{"name": "potion", "quantity": 2}])

    r = ana.post(f"/api/sheets/{id_}/inventory/add", json={"name": "sword", "quantity": 5})
    check("passar do limite: 400 com a mensagem do inventário",
          r.status_code == 400 and "Cannot add" in r.get_json()["error"])

    r = ana.put(f"/api/sheets/{id_}/conditions/poisoned", json={"active": True})
    check("ligar condição", r.status_code == 200
          and [c["active"] for c in r.get_json()["conditions"] if c["key"] == "poisoned"] == [True])

    r = ana.get(f"/api/sheets/{id_}")
    check("tudo persiste no banco (inventário e condição na releitura)",
          r.get_json()["inventory"]["total"] == 2
          and any(c["active"] for c in r.get_json()["conditions"]))

    r = ana.get("/api/sheets/zzzzzzzz")
    check("id inválido: 404 em JSON", r.status_code == 404 and "error" in r.get_json())

    # --- cada conta só enxerga as próprias fichas
    bia_token = bia.post("/api/register",
                         json={"username": bia_name, "password": "senha-da-bia-123"}).get_json()["token"]
    check("outra conta não vê a ficha", bia.get("/api/sheets").get_json() == [])
    check("outra conta não abre: 404", bia.get(f"/api/sheets/{id_}").status_code == 404)
    check("outra conta não apaga: 404", bia.delete(f"/api/sheets/{id_}").status_code == 404)
    check("a ficha continua com a dona", ana.get(f"/api/sheets/{id_}").status_code == 200)

    # --- segurança
    r = ana.post(f"/api/sheets/{id_}/vitals", json={"hp": -1},
                 headers={"Origin": "http://site-malicioso.example"})
    check("POST vindo de outro site: 403", r.status_code == 403)
    r = ana.post(f"/api/sheets/{id_}/vitals", json={"hp": -1}, headers={"Origin": "http://localhost"})
    check("POST da própria origem passa", r.status_code == 200)
    check("API responde com Cache-Control: no-store",
          ana.get("/api/sheets").headers.get("Cache-Control") == "no-store")
    check("nosniff também no site",
          anon.get("/").headers.get("X-Content-Type-Options") == "nosniff")

    # --- login e logout
    r = anon.post("/api/login", json={"username": ana_name, "password": "senha-errada-123"})
    check("senha errada: 401 com mensagem única",
          r.status_code == 401 and r.get_json() == {"error": "Invalid username or password"})
    r = anon.post("/api/login", json={"username": ana_name, "password": "senha-da-ana-123"})
    check("login certo: 200", r.status_code == 200)
    ana.post("/api/logout")
    check("depois do logout: 401", ana.get("/api/sheets").status_code == 401)

    # --- login por token (front hospedado em outro endereço, sem cookie nenhum)
    r = anon.post("/api/login", json={"username": ana_name, "password": "senha-da-ana-123"})
    token = r.get_json()["token"]
    bearer = {"Authorization": f"Bearer {token}"}
    nocookie = app.test_client()
    check("token: /api/me", nocookie.get("/api/me", headers=bearer).get_json() == {"username": ana_name})
    check("token: lista as fichas", nocookie.get("/api/sheets", headers=bearer).status_code == 200)
    check("token: abre a ficha da dona", nocookie.get(f"/api/sheets/{id_}", headers=bearer).status_code == 200)
    check("token de outra conta não abre a ficha: 404",
          nocookie.get(f"/api/sheets/{id_}", headers={"Authorization": f"Bearer {bia_token}"}).status_code == 404)
    check("token adulterado: 401",
          nocookie.get("/api/sheets", headers={"Authorization": f"Bearer {token}x"}).status_code == 401)
    forged = URLSafeTimedSerializer("outra-chave", salt="gravitas-api-token").dumps(
        {"id": "x", "username": "x"})
    check("token assinado com outra chave: 401",
          nocookie.get("/api/sheets", headers={"Authorization": f"Bearer {forged}"}).status_code == 401)
    check("cabeçalho que não é Bearer: 401",
          nocookie.get("/api/sheets", headers={"Authorization": "Basic abc"}).status_code == 401)
    check("cookie válido funciona", anon.get("/api/sheets").status_code == 200)
    check("token ruim não cai de volta no cookie",
          anon.get("/api/sheets", headers={"Authorization": "Bearer lixo"}).status_code == 401)
    check("/api/me com token ruim: username null",
          nocookie.get("/api/me", headers={"Authorization": "Bearer lixo"}).get_json() == {"username": None})
    old_age = api_module.TOKEN_MAX_AGE
    api_module.TOKEN_MAX_AGE = -1
    try:
        check("token vencido: 401", nocookie.get("/api/sheets", headers=bearer).status_code == 401)
    finally:
        api_module.TOKEN_MAX_AGE = old_age

    # --- CORS: só os fronts liberados em FICHA_ALLOWED_ORIGINS
    os.environ["FICHA_ALLOWED_ORIGINS"] = "https://gravitas-api-6vxc.onrender.com, http://localhost:8080/"
    try:
        front = site.create_app(secret_key="chave-so-de-teste").test_client()
    finally:
        os.environ.pop("FICHA_ALLOWED_ORIGINS", None)
    good = {"Origin": "https://gravitas-api-6vxc.onrender.com"}
    evil = {"Origin": "https://site-malicioso.example"}
    r = front.options("/api/sheets", headers={**good, "Access-Control-Request-Method": "POST",
                                              "Access-Control-Request-Headers": "authorization,content-type"})
    check("CORS: preflight de origem liberada",
          r.status_code in (200, 204) and r.headers.get("Access-Control-Allow-Origin") == good["Origin"]
          and "Authorization" in r.headers.get("Access-Control-Allow-Headers", ""))
    check("CORS: sem Allow-Credentials (cookie de outro site nunca vale)",
          "Access-Control-Allow-Credentials" not in r.headers)
    r = front.options("/api/sheets", headers={**evil, "Access-Control-Request-Method": "POST"})
    check("CORS: origem não liberada não recebe cabeçalhos", "Access-Control-Allow-Origin" not in r.headers)
    r = front.get("/api/me", headers={**good, **bearer})
    check("CORS: GET de origem liberada traz Allow-Origin",
          r.headers.get("Access-Control-Allow-Origin") == good["Origin"] and r.get_json() == {"username": ana_name})
    check("CORS: origem liberada com barra no fim da configuração",
          front.get("/api/me", headers={"Origin": "http://localhost:8080"}
                    ).headers.get("Access-Control-Allow-Origin") == "http://localhost:8080")
    r = front.post(f"/api/sheets/{id_}/vitals", json={"hp": 0}, headers={**good, **bearer})
    check("CORS: POST de origem liberada, com token, passa", r.status_code == 200)
    r = front.post(f"/api/sheets/{id_}/vitals", json={"hp": 0}, headers={**evil, **bearer})
    check("POST de origem não liberada: 403 mesmo com token válido", r.status_code == 403)
finally:
    for name in (ana_name, bia_name):
        login.delete_user(name)
    db.close()

print()
if failures:
    print(f"{len(failures)} teste(s) falharam.")
    raise SystemExit(1)
print("Tudo certo.")