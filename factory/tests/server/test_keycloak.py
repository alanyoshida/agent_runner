"""Login contra o Keycloak de desenvolvimento, com o realm de exemplo (tarefa 5.6).

Precisa do Keycloak no ar (`factory keycloak up`, em 127.0.0.1:4430) e do Postgres de teste:

    FACTORY_TEST_DATABASE_URL=... uv run --project factory pytest factory -m keycloak
"""

import html
import http.cookiejar
import json
import os
import re
import urllib.request

import httpx
import pytest

from factory.config import DOCKER_DIR

pytestmark = [pytest.mark.keycloak, pytest.mark.postgres]

REALM = json.loads((DOCKER_DIR / "keycloak" / "factory-dev-realm.json").read_text())
ISSUER = os.environ.get("FACTORY_TEST_KEYCLOAK_ISSUER", f"http://127.0.0.1:4430/realms/{REALM['realm']}")
CLIENT = REALM["clients"][0]
PASSWORDS = {u["username"]: u["credentials"][0]["value"] for u in REALM["users"]}  # só de desenvolvimento


@pytest.fixture
def site(live, issuer):
    try:
        httpx.get(f"{ISSUER}/.well-known/openid-configuration", timeout=3).raise_for_status()
    except httpx.HTTPError as exc:
        pytest.skip(f"Keycloak de desenvolvimento fora do ar em {ISSUER}: {exc}")
    return live({}, oidc_issuer=ISSUER, oidc_client_id=CLIENT["clientId"], oidc_client_secret=CLIENT["secret"])


def loopback_cookies(client: httpx.Client, url: str) -> str:
    """O Keycloak marca os cookies como `Secure` mesmo em http; um navegador os devolve em loopback, o httpx não."""
    jar = http.cookiejar.CookieJar(policy=http.cookiejar.DefaultCookiePolicy(secure_protocols=("https", "wss", "http")))
    for cookie in client.cookies.jar:
        jar.set_cookie(cookie)
    request = urllib.request.Request(url, method="POST")
    jar.add_cookie_header(request)
    return request.get_header("Cookie") or ""


def browser_login(site, username):
    """Abre o painel como um navegador sem sessão e preenche a tela de login do Keycloak."""
    # O endereço público do servidor de teste é fixo (127.0.0.1:4420); o retorno do login é reescrito para a porta dele.
    browser = httpx.Client(base_url=site.url, follow_redirects=False, timeout=20, headers={"Accept": "text/html"})
    opened = browser.get("/")
    assert opened.status_code == 302 and opened.headers["location"] == "/auth/login"
    to_provider = browser.get("/auth/login")
    assert to_provider.headers["location"].startswith(f"{ISSUER}/protocol/openid-connect/auth?")
    page = browser.get(to_provider.headers["location"])
    action = html.unescape(re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page.text).group(1))
    posted = browser.post(action, data={"username": username, "password": PASSWORDS[username], "credentialId": ""},
                          headers={"Cookie": loopback_cookies(browser, action)})
    assert posted.status_code == 302, posted.text[:300]
    callback = posted.headers["location"]
    assert callback.startswith(site.ctx.settings.public_url + "/auth/callback?")
    return browser, browser.get(callback.replace(site.ctx.settings.public_url, site.url))


def test_user_with_the_role_logs_in_and_user_without_it_is_refused(site):
    browser, back = browser_login(site, "ana")
    assert back.status_code == 303 and back.headers["location"] == "/"
    me = browser.get("/api/me")
    assert me.status_code == 200 and me.json()["username"] == "ana" and "factory-operator" in me.json()["roles"]
    assert "eyJ" not in me.text

    other, refused = browser_login(site, "bruno")
    assert refused.status_code == 403 and "factory-operator" in refused.text
    assert other.get("/api/me", headers={"Accept": "application/json"}).status_code == 401


def test_bearer_token_from_the_realm_is_accepted(site):
    def token(username):
        response = httpx.post(f"{ISSUER}/protocol/openid-connect/token", data={
            "grant_type": "password", "client_id": CLIENT["clientId"], "client_secret": CLIENT["secret"],
            "username": username, "password": PASSWORDS[username]}, timeout=10)
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    assert httpx.get(f"{site.url}/api/me", headers=token("ana")).json()["username"] == "ana"
    denied = httpx.get(f"{site.url}/api/me", headers=token("bruno"))
    assert denied.status_code == 403 and "factory-operator" in denied.json()["message"]
