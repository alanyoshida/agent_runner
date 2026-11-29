"""Autenticação do servidor de execuções (spec operator-auth; tarefas 5.1 a 5.5), com um emissor OIDC falso."""

import asyncio
import logging
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from joserfc import jwt
from joserfc.jwk import OctKey, RSAKey
from starlette.testclient import TestClient

from factory.config import ConfigError
from factory.server import startup
from factory.server.app import ServerContext, create_app
from factory.server.auth import PANEL_HEADER, SESSION_COOKIE, AccessLogFilter, Auth, AuthError, AuthSetupError
from factory.server.executor import Executor
from factory.server.repos import Repos
from factory.server.store import Identity

from support import CLIENT_ID, CLIENT_SECRET, ROLE, MemorySessions

HTML = {"Accept": "text/html"}
PANEL = {PANEL_HEADER: "1"}


class StubStore(MemorySessions):
    """Só o que a subida da aplicação usa; nenhuma rota de dados é alcançada nestes testes."""

    def running_runs(self):
        return []

    def purge_events(self, days):
        return 0

    def purge_sessions(self):
        return 0


@pytest.fixture
def auth(issuer):
    a = Auth(issuer.settings(), MemorySessions())
    asyncio.run(a.load())
    return a


def validate(auth, token):
    return asyncio.run(auth.validate_access_token(token))


@pytest.fixture
def site(tmp_path, issuer):
    """Aplicação inteira, com o emissor falso e sessões em memória, e um navegador (cliente com cookies)."""
    sessions = StubStore()

    def build(**overrides):
        cfg = issuer.settings(panel_dist=tmp_path / "dist", repos_file=tmp_path / "repos.toml", **overrides)
        auth = Auth(cfg, sessions)
        asyncio.run(auth.load())
        ctx = ServerContext(settings=cfg, store=sessions, auth=auth, agents={}, executor=Executor({}, sessions),
                            repos=Repos(cfg.repos_file))
        app = create_app(ctx)
        return app, TestClient(app, base_url=cfg.public_url, follow_redirects=False)

    return issuer, sessions, build


def login(client, issuer, username="ana", roles=(ROLE,)):
    """Percorre o login como um navegador. Devolve todas as respostas que o navegador recebeu."""
    first = client.get("/auth/login")
    assert first.status_code == 302
    back = urlsplit(issuer.authorize(first.headers["location"], username, roles))
    second = client.get(f"{back.path}?{back.query}")
    return first, second


# --- token Bearer (5.1) -----------------------------------------------------------------------------

def test_valid_token_gives_identity(auth, issuer):
    who = validate(auth, issuer.access_token("ana", roles=(ROLE, "outro")))
    assert who == Identity("id-ana", "ana", (ROLE, "outro"))
    assert validate(auth, issuer.access_token("ana", aud=["account", CLIENT_ID])).username == "ana"


@pytest.mark.parametrize("label, make", [
    ("expirado", lambda i: i.access_token(exp_in=-5)),
    ("outro emissor", lambda i: i.access_token(iss="https://outro.exemplo/realms/x")),
    ("outra audiência", lambda i: i.access_token(aud="outro-cliente")),
    ("sem audiência", lambda i: i.access_token(aud=None)),
    ("assinado por outra chave", lambda i: i.access_token(key=RSAKey.generate_key(2048, parameters={"kid": "chave-1"}))),
    ("segredo compartilhado", lambda i: jwt.encode({"alg": "HS256", "kid": "chave-1"}, {"iss": i.issuer, "aud": CLIENT_ID,
                                                   "sub": "x", "exp": int(time.time()) + 60}, OctKey.import_key("s" * 32))),
    ("sem validade", lambda i: i.sign({"iss": i.issuer, "aud": CLIENT_ID, "sub": "x",
                                       "resource_access": {CLIENT_ID: {"roles": [ROLE]}}})),
    ("sem usuário", lambda i: i.sign({"iss": i.issuer, "aud": CLIENT_ID, "exp": int(time.time()) + 60,
                                      "resource_access": {CLIENT_ID: {"roles": [ROLE]}}})),
    ("lixo", lambda i: "isto.nao.e-um-token"),
    ("vazio", lambda i: ""),
])
def test_bad_tokens_are_unauthenticated(label, make, auth, issuer):
    with pytest.raises(AuthError) as exc:
        validate(auth, make(issuer))
    assert exc.value.status == 401, label


def test_token_without_the_role_is_refused_naming_the_role(auth, issuer):
    for token in (issuer.access_token(roles=()), issuer.access_token(roles=("leitor",)),
                  issuer.access_token(resource_access={"outro-cliente": {"roles": [ROLE]}}),
                  issuer.access_token(realm_access={"roles": [ROLE]}, roles=())):
        with pytest.raises(AuthError) as exc:
            validate(auth, token)
        assert exc.value.status == 403 and ROLE in exc.value.message and CLIENT_ID in exc.value.message


def test_public_keys_are_cached_and_unknown_key_rereads_at_most_once_per_interval(auth, issuer):
    assert issuer.jwks_fetches == 1
    for _ in range(5):
        validate(auth, issuer.access_token())
    assert issuer.jwks_fetches == 1
    stranger = issuer.access_token(key=RSAKey.generate_key(2048, parameters={"kid": "desconhecida"}))
    for _ in range(3):
        with pytest.raises(AuthError):
            validate(auth, stranger)
    assert issuer.jwks_fetches == 1  # dentro do intervalo mínimo: não relê
    auth.clock = lambda: time.time() + 60
    with pytest.raises(AuthError):
        validate(auth, stranger)
    assert issuer.jwks_fetches == 2


def test_rotated_key_is_accepted_after_reread(auth, issuer):
    issuer.key = RSAKey.generate_key(2048, parameters={"kid": "chave-2", "use": "sig", "alg": "RS256"})
    auth.clock = lambda: time.time() + 60
    assert validate(auth, issuer.access_token("ana", exp_in=600)).username == "ana"


# --- login do painel (5.2) ----------------------------------------------------------------------------

def test_first_access_goes_to_the_provider_and_comes_back_with_a_session(site):
    issuer, sessions, build = site
    _, browser = build()
    opened = browser.get("/", headers=HTML)
    assert opened.status_code == 302 and opened.headers["location"] == "/auth/login"

    to_provider, back = login(browser, issuer)
    q = {k: v[0] for k, v in parse_qs(urlsplit(to_provider.headers["location"]).query).items()}
    assert q["redirect_uri"] == "http://127.0.0.1:4420/auth/callback" and q["code_challenge_method"] == "S256"
    assert len(q["code_challenge"]) >= 43 and q["state"] and q["nonce"] and "openid" in q["scope"]
    assert "code_verifier" in issuer.token_requests[0]  # o emissor falso conferiu o PKCE antes de emitir

    assert back.status_code == 303 and back.headers["location"] == "/"
    cookie = next(h for h in back.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE + "="))
    flags = cookie.lower()
    assert "httponly" in flags and "samesite=lax" in flags and "secure" not in flags and "path=/" in flags
    assert len(sessions.rows) == 1
    me = browser.get("/api/me")
    assert me.status_code == 200 and me.json() == {"sub": "id-ana", "username": "ana", "roles": [ROLE]}
    assert browser.get("/", headers=HTML).status_code == 200  # a página de instrução (painel não construído)


def test_cookie_is_secure_when_the_public_address_is_https(site):
    issuer, _, build = site
    _, browser = build(public_url="https://fabrica.exemplo")
    _, back = login(browser, issuer)
    cookie = next(h for h in back.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE + "="))
    assert "secure" in cookie.lower() and "httponly" in cookie.lower()
    assert browser.get("/api/me").json()["username"] == "ana"


def test_no_response_to_the_browser_carries_a_token(site):
    issuer, sessions, build = site
    _, browser = build()
    responses = [*login(browser, issuer), browser.get("/api/me"), browser.get("/", headers=HTML)]
    issued = issuer.issued
    assert len(issued) == 3
    for response in responses:
        seen = response.text + "\n".join(f"{k}: {v}" for k, v in response.headers.multi_items())
        assert not any(token in seen for token in issued)
        assert "access_token" not in seen and "refresh_token" not in seen and "id_token" not in seen
        for cookie in response.headers.get_list("set-cookie"):  # nenhum cookie carrega um JWT
            value = cookie.split(";")[0].split("=", 1)[1]
            assert not any(part.startswith("eyJhbGciOi") for part in value.split("."))
    (session_id,) = sessions.rows
    assert not any(token in session_id for token in issued)


def test_person_without_the_role_gets_no_session_and_sees_the_role(site):
    issuer, sessions, build = site
    _, browser = build()
    _, back = login(browser, issuer, "bruno", roles=())
    assert back.status_code == 403 and ROLE in back.text and CLIENT_ID in back.text
    assert not any(h.startswith(SESSION_COOKIE + "=") for h in back.headers.get_list("set-cookie"))
    assert sessions.rows == {} and browser.get("/api/me").status_code == 401


def test_logout_ends_the_session_and_the_old_cookie_is_refused(site):
    issuer, sessions, build = site
    _, browser = build()
    login(browser, issuer)
    old_cookie = browser.cookies.get(SESSION_COOKIE)
    out = browser.post("/auth/logout", headers=PANEL)
    assert out.status_code == 200 and sessions.rows == {}
    assert out.json()["sso_logout_url"].startswith(f"{issuer.issuer}/logout?client_id=factory&post_logout_redirect_uri=")
    assert browser.get("/api/me").status_code == 401
    replay = browser.get("/api/me", headers={"Cookie": f"{SESSION_COOKIE}={old_cookie}"})
    assert replay.status_code == 401 and replay.json()["message"] == "não autenticado"
    assert browser.get("/auth/logged-out").status_code == 200


def test_expired_session_is_refused(site):
    issuer, sessions, build = site
    _, browser = build(session_ttl_s=600)
    login(browser, issuer)
    assert browser.get("/api/me").status_code == 200
    sessions.now = lambda: time.time() + 601
    assert browser.get("/api/me").status_code == 401
    refused = browser.post("/threads", json={}, headers=PANEL)  # uma resposta enviada com a sessão vencida
    assert refused.status_code == 401 and refused.json()["message"] == "não autenticado"


def test_callback_with_forged_state_creates_no_session(site):
    issuer, sessions, build = site
    _, browser = build()
    first = browser.get("/auth/login")
    back = urlsplit(issuer.authorize(first.headers["location"]))
    code = parse_qs(back.query)["code"][0]
    forged = browser.get(f"/auth/callback?code={code}&state=estado-forjado")
    assert forged.status_code == 400 and sessions.rows == {} and issuer.token_requests == []
    other_browser = TestClient(browser.app, base_url="http://127.0.0.1:4420", follow_redirects=False)
    stolen = other_browser.get(f"{back.path}?{back.query}")  # o retorno aberto em outro navegador
    assert stolen.status_code == 400 and sessions.rows == {}


# --- toda rota exige identidade (5.3) -----------------------------------------------------------------

OPEN = {"/health", "/auth/login", "/auth/callback", "/auth/logged-out"}


def routes_of(app):
    for route in app.routes:
        path = getattr(route, "path", None)
        if path is None:
            continue
        concrete = path.replace("{thread_id}", "t-12345678").replace("{run_id}", "r-1").replace("{agent_id}", "frente")
        concrete = concrete.replace("{path:path}", "assets/app.js")
        for method in sorted(getattr(route, "methods", None) or {"GET"}):
            if method != "HEAD":
                yield method, path, concrete


def test_every_route_but_health_and_login_demands_an_identity(site):
    _, _, build = site
    app, browser = build()
    seen = []
    for method, path, concrete in routes_of(app):
        if path in OPEN:
            continue
        response = browser.request(method, concrete, json={} if method == "POST" else None)
        assert response.status_code == 401, (method, path)
        assert response.json() == {"type": "error", "id": None, "error": "unauthenticated", "message": "não autenticado"}
        assert response.headers["www-authenticate"] == "Bearer"
        seen.append(path)
    # O sweep cobre o fluxo de eventos, os comandos, o cancelamento e os arquivos do painel.
    assert {"/threads/{thread_id}/stream", "/threads/{thread_id}/commands", "/runs/{run_id}/cancel",
            "/api/pending", "/api/threads/{thread_id}/report", "/{path:path}", "/auth/logout"} <= set(seen)
    assert browser.get("/caminho/que/nao/existe").status_code == 401
    assert browser.get("/threads/x/history").status_code == 401  # rota do protocolo fora do recorte


def test_health_only_says_the_server_is_up(site):
    _, _, build = site
    _, browser = build()
    response = browser.get("/health")
    assert response.status_code == 200 and response.json() == {"ok": True}


def test_bearer_identity_reaches_the_routes(site):
    issuer, _, build = site
    _, client = build()
    assert client.get("/api/me", headers=issuer.bearer("ana")).json()["username"] == "ana"
    assert client.get("/api/me", headers=issuer.bearer("ana", exp_in=-1)).status_code == 401
    assert client.get("/api/me", headers=issuer.bearer("ana", iss="https://outro.exemplo")).status_code == 401
    denied = client.get("/api/me", headers=issuer.bearer("bruno", roles=()))
    assert denied.status_code == 403 and ROLE in denied.json()["message"]
    assert client.get("/api/me", headers={"Authorization": "Basic YTpi"}).status_code == 401
    # Um token inválido não cai para o cookie: quem manda Authorization é julgado por ele.
    login(client, issuer)
    assert client.get("/api/me", headers={"Authorization": "Bearer lixo"}).status_code == 401


def test_cookie_request_that_changes_state_needs_the_panel_header(site):
    issuer, sessions, build = site
    _, browser = build()
    login(browser, issuer)
    forged = browser.post("/threads", json={})  # formulário de outro site: tem o cookie, não tem o cabeçalho
    assert forged.status_code == 403 and PANEL_HEADER in forged.json()["message"]
    assert browser.post("/auth/logout").status_code == 403 and len(sessions.rows) == 1
    assert browser.get("/api/me").status_code == 200  # leitura não precisa do cabeçalho


# --- subida fechada (5.4) -----------------------------------------------------------------------------

@pytest.fixture
def no_port(monkeypatch):
    """Registra qualquer tentativa de abrir a porta do servidor."""
    import uvicorn

    opened = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: opened.append((a, kw)))
    return opened


@pytest.mark.parametrize("overrides, expected", [
    ({"oidc_issuer": ""}, "FACTORY_OIDC_ISSUER"),
    ({"oidc_client_id": ""}, "FACTORY_OIDC_CLIENT_ID"),
    ({"oidc_client_secret": ""}, "FACTORY_OIDC_CLIENT_SECRET"),
    ({"database_url": ""}, "FACTORY_DB_PASSWORD"),
    ({"session_key": ""}, "FACTORY_SESSION_KEY"),
    ({"public_url": "http://fabrica.exemplo"}, "https"),
    ({"host": "0.0.0.0"}, "0.0.0.0"),
])
def test_incomplete_configuration_stops_the_startup(overrides, expected, issuer, no_port, capsys):
    with pytest.raises(ConfigError, match=expected):
        startup.check_settings(issuer.settings(**overrides))
    assert startup.serve(settings=issuer.settings(**overrides)) == 2
    assert expected in capsys.readouterr().err and no_port == []


def test_default_listens_only_on_loopback(issuer, no_port, monkeypatch):
    """Sem configuração de rede, a porta é aberta só em 127.0.0.1 e o cabeçalho do proxy só vale vindo de lá."""
    monkeypatch.setattr(startup, "build_context", lambda settings, deps=None: settings)
    monkeypatch.setattr(startup, "create_app", lambda ctx: ctx)
    assert startup.serve(settings=issuer.settings()) == 0
    (args, kwargs), = no_port
    assert kwargs["host"] == "127.0.0.1" and kwargs["port"] == issuer.settings().port
    assert kwargs["forwarded_allow_ips"] == "127.0.0.1"
    assert args[0].host == "127.0.0.1"  # a configuração que chegou à aplicação é a mesma


def test_access_log_filter_is_installed_with_the_application(site):
    _, _, build = site
    access = logging.getLogger("uvicorn.access")
    for f in [f for f in access.filters if isinstance(f, AccessLogFilter)]:
        access.removeFilter(f)
    build()
    assert any(isinstance(f, AccessLogFilter) for f in access.filters)
    assert logging.getLogger("authlib").level >= logging.WARNING  # o DEBUG da Authlib registra o verificador do PKCE


def test_host_outside_loopback_is_accepted_only_with_https(issuer):
    startup.check_settings(issuer.settings(host="0.0.0.0", public_url="https://fabrica.exemplo"))
    startup.check_settings(issuer.settings(public_url="http://localhost:4420"))


def test_unreachable_provider_stops_the_startup(issuer, no_port, capsys):
    cfg = issuer.settings()
    issuer.close()  # nada mais escuta no endereço do emissor
    with pytest.raises(AuthSetupError, match="não respondeu"):
        startup.build_context(cfg)
    assert startup.serve(settings=cfg) == 2
    err = capsys.readouterr().err
    assert "o provedor OIDC não respondeu" in err and CLIENT_SECRET not in err and no_port == []


def test_provider_that_names_another_issuer_stops_the_startup(issuer, no_port):
    issuer.metadata_issuer = "https://outro.exemplo/realms/fabrica"
    with pytest.raises(AuthSetupError, match="FACTORY_OIDC_ISSUER"):
        startup.build_context(issuer.settings())
    assert startup.serve(settings=issuer.settings()) == 2 and no_port == []


# --- segredos fora dos logs (5.5) ----------------------------------------------------------------------

def test_failed_code_exchange_logs_no_secret(site, caplog):
    issuer, sessions, build = site
    _, browser = build()
    caplog.set_level(logging.DEBUG)  # tudo o que o servidor não calou de propósito aparece aqui
    first = browser.get("/auth/login")
    q = {k: v[0] for k, v in parse_qs(urlsplit(first.headers["location"]).query).items()}
    back = urlsplit(issuer.authorize(first.headers["location"]))
    code = parse_qs(back.query)["code"][0]
    issuer.fail_token = (400, {"error": "invalid_grant", "error_description": f"Code not valid: {code}"})
    response = browser.get(f"{back.path}?{back.query}")
    assert response.status_code == 400 and sessions.rows == {}
    assert code not in response.text
    verifier = issuer.token_requests[0]["code_verifier"]
    log_text = caplog.text
    assert "invalid_grant" in log_text  # o erro foi registrado
    for secret in (code, CLIENT_SECRET, verifier, q["state"]):
        assert secret not in log_text


def test_successful_login_logs_no_token_or_session_id(site, caplog):
    issuer, sessions, build = site
    _, browser = build()
    caplog.set_level(logging.DEBUG)
    login(browser, issuer)
    (session_id,) = sessions.rows
    assert len(issuer.issued) == 3
    for secret in (session_id, CLIENT_SECRET, *issuer.issued):
        assert secret not in caplog.text
    assert "sessão criada para ana" in caplog.text


def test_access_log_drops_the_query_string():
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:5", "GET", "/auth/callback?code=CODIGO&state=ESTADO", "1.1", 303), None)
    assert AccessLogFilter().filter(record) is True
    message = record.getMessage()
    assert message == '127.0.0.1:5 - "GET /auth/callback HTTP/1.1" 303'
    plain = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                              ("127.0.0.1:5", "GET", "/api/me", "1.1", 200), None)
    AccessLogFilter().filter(plain)
    assert plain.getMessage().endswith('"GET /api/me HTTP/1.1" 200')
