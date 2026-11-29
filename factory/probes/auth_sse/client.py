"""Cliente da sonda 1.5: faz o login no Keycloak de desenvolvimento como um navegador faria (segue os
redirecionamentos e envia o formulário de login) e mede o atraso dos eventos do SSE.

As senhas vêm do realm de exemplo (`factory/docker/keycloak/factory-dev-realm.json`), que só existe
para desenvolvimento.

    python client.py https://localhost:4443 [caminho-do-certificado-raiz-do-proxy]
"""

from __future__ import annotations

import html
import http.cookiejar
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import httpx

REALM = json.loads((Path(__file__).resolve().parents[2] / "docker" / "keycloak" / "factory-dev-realm.json").read_text())
PASSWORDS = {u["username"]: u["credentials"][0]["value"] for u in REALM["users"]}


def loopback_cookies(client: httpx.Client, url: str) -> str:
    """Cabeçalho Cookie para `url`, devolvendo também os cookies `Secure` por http em loopback.

    O Keycloak marca os cookies dele como `Secure; SameSite=None` mesmo servido por http. Um navegador
    trata 127.0.0.1 e localhost como contexto seguro e os devolve; o cookiejar do Python não, e o httpx
    recria o jar com a política padrão a cada requisição. Por isso o cabeçalho é montado à mão aqui.
    """
    assert urllib.parse.urlsplit(url).hostname in ("127.0.0.1", "localhost", "::1"), "só para loopback"
    jar = http.cookiejar.CookieJar(policy=http.cookiejar.DefaultCookiePolicy(secure_protocols=("https", "wss", "http")))
    for cookie in client.cookies.jar:
        jar.set_cookie(cookie)
    request = urllib.request.Request(url, method="POST")
    jar.add_cookie_header(request)
    return request.get_header("Cookie") or ""


def login(base: str, user: str, verify) -> tuple[httpx.Client, httpx.Response]:
    client = httpx.Client(verify=verify, follow_redirects=True, timeout=30)
    page = client.get(f"{base}/login")
    match = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page.text)
    if not match:
        raise SystemExit(f"não achei o formulário de login (status {page.status_code}, url {page.url})")
    action = html.unescape(match.group(1))
    resp = client.post(action, data={"username": user, "password": PASSWORDS[user], "credentialId": ""},
                       headers={"Cookie": loopback_cookies(client, action)})
    return client, resp


def main() -> int:
    base = sys.argv[1].rstrip("/")
    verify = sys.argv[2] if len(sys.argv) > 2 else True
    ok = True

    anon = httpx.post(f"{base}/sse", verify=verify, timeout=10)
    print(f"sem sessão: POST /sse -> {anon.status_code}")
    ok &= anon.status_code == 401

    client, resp = login(base, "bruno", verify)
    print(f"bruno (sem o papel): callback -> {resp.status_code} {resp.text[:90]}")
    ok &= resp.status_code == 403 and client.get(f"{base}/me").status_code == 401

    client, resp = login(base, "ana", verify)
    me = client.get(f"{base}/me")
    print(f"ana: callback -> {resp.status_code} em {resp.url} | /me -> {me.status_code} {me.text[:120]}")
    ok &= me.status_code == 200 and me.json()["usuario"] == "ana"
    cookie = next(iter(client.cookies.jar), None)
    print(f"cookie de sessão: secure={bool(cookie and cookie.secure)} httponly={bool(cookie and any(k.lower() == 'httponly' for k in cookie._rest))}"
          f" | algum token no corpo de /me: {'access_token' in me.text or 'eyJ' in me.text}")

    delays, arrivals = [], []
    with client.stream("POST", f"{base}/sse", params={"n": 10, "intervalo": 0.5}) as stream:
        for line in stream.iter_lines():
            if line.startswith("data: "):
                now = time.time()
                delays.append(now - json.loads(line[6:])["enviado"])
                arrivals.append(now)
    gaps = [b - a for a, b in zip(arrivals, arrivals[1:])]
    print(f"SSE: {len(delays)} eventos | atraso máx {max(delays):.3f}s | intervalo entre chegadas "
          f"mín {min(gaps):.3f}s máx {max(gaps):.3f}s (enviados a cada 0,5 s)")
    ok &= len(delays) == 10 and max(delays) < 0.25 and min(gaps) > 0.3
    print("RESULTADO:", "ok" if ok else "FALHOU")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
