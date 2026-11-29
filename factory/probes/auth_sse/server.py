"""Servidor mínimo da sonda 1.5 (change add-run-server-and-panel): login OIDC com a Authlib e uma rota
de eventos (SSE) protegida por sessão em cookie.

Não é o servidor da fábrica: a sessão aqui fica num cookie assinado, e no desenho (D9) ela fica em
Postgres. O que a sonda mede é se a Authlib conclui o Authorization Code com PKCE no Python 3.14, se o
papel de cliente chega no token de acesso e se o SSE atravessa o proxy sem ficar retido.

    uv run --project factory --with fastapi --with uvicorn --with authlib --with joserfc --with itsdangerous \
        uvicorn --app-dir factory/probes/auth_sse server:app --host 127.0.0.1 --port 4420 \
        --proxy-headers --forwarded-allow-ips 127.0.0.1
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time

from authlib.integrations.starlette_client import OAuth
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from joserfc import jwt
from joserfc.jwk import KeySet
from starlette.middleware.sessions import SessionMiddleware

ISSUER = os.environ.get("PROBE_OIDC_ISSUER", "http://127.0.0.1:4430/realms/factory-dev")
CLIENT_ID = os.environ.get("PROBE_OIDC_CLIENT_ID", "factory")
CLIENT_SECRET = os.environ["PROBE_OIDC_CLIENT_SECRET"]
ROLE = os.environ.get("PROBE_OIDC_ROLE", "factory-operator")
HTTPS_ONLY = os.environ.get("PROBE_HTTPS_ONLY", "") == "1"

app = FastAPI()
app.add_middleware(SessionMiddleware, secret_key=secrets.token_urlsafe(32), same_site="lax", https_only=HTTPS_ONLY)

oauth = OAuth()
oauth.register(
    "kc",
    server_metadata_url=f"{ISSUER}/.well-known/openid-configuration",
    client_id=CLIENT_ID,
    client_secret=CLIENT_SECRET,
    client_kwargs={"scope": "openid", "code_challenge_method": "S256"},
)


def operator(request: Request) -> dict:
    user = request.session.get("user")
    if not user:
        raise HTTPException(401, "não autenticado")
    return user


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/login")
async def login(request: Request):
    return await oauth.kc.authorize_redirect(request, str(request.url_for("callback")))


@app.get("/auth/callback", name="callback")
async def callback(request: Request):
    token = await oauth.kc.authorize_access_token(request)
    keys = KeySet.import_key_set(await oauth.kc.fetch_jwk_set())
    claims = jwt.decode(token["access_token"], keys).claims
    aud = claims.get("aud")
    if claims.get("iss") != ISSUER or CLIENT_ID not in (aud if isinstance(aud, list) else [aud]):
        raise HTTPException(401, "token de outro emissor ou de outra audiência")
    if claims.get("exp", 0) < time.time():
        raise HTTPException(401, "token expirado")
    roles = ((claims.get("resource_access") or {}).get(CLIENT_ID) or {}).get("roles") or []
    if ROLE not in roles:
        return JSONResponse({"erro": f"falta o papel {ROLE!r} no cliente {CLIENT_ID!r}"}, status_code=403)
    request.session["user"] = {"sub": claims["sub"], "usuario": claims.get("preferred_username"), "papeis": roles}
    return RedirectResponse("/")


@app.get("/me")
async def me(request: Request):
    return operator(request)


async def _events(n: int, interval: float):
    for i in range(n):
        yield f"id: {i}\nevent: tick\ndata: {json.dumps({'i': i, 'enviado': time.time()})}\n\n"
        await asyncio.sleep(interval)


@app.post("/sse")
async def sse(request: Request, n: int = 10, intervalo: float = 0.5):
    operator(request)
    return StreamingResponse(_events(n, intervalo), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})


PAGE = """<!doctype html><meta charset="utf-8"><title>sonda 1.5</title>
<h1>sonda 1.5</h1><p id="quem"></p><pre id="log">aguardando...</pre>
<script>
(async () => {
  const me = await fetch('/me');
  if (me.status === 401) { location.href = '/login'; return; }
  document.getElementById('quem').textContent = 'logado: ' + JSON.stringify(await me.json());
  const log = document.getElementById('log'); log.textContent = '';
  const resp = await fetch('/sse?n=10&intervalo=0.5', {method: 'POST', headers: {'X-Factory-Panel': '1'}});
  const reader = resp.body.getReader(); const dec = new TextDecoder(); const atrasos = [];
  let buf = '';
  for (;;) {
    const {value, done} = await reader.read(); if (done) break;
    buf += dec.decode(value, {stream: true});
    let idx;
    while ((idx = buf.indexOf('\\n\\n')) >= 0) {
      const bloco = buf.slice(0, idx); buf = buf.slice(idx + 2);
      const data = JSON.parse(bloco.split('\\n').find(l => l.startsWith('data: ')).slice(6));
      const atraso = Date.now() / 1000 - data.enviado; atrasos.push(atraso);
      log.textContent += 'evento ' + data.i + ' atraso ' + atraso.toFixed(3) + 's\\n';
    }
  }
  log.textContent += 'FIM eventos=' + atrasos.length + ' atraso_max=' + Math.max(...atrasos).toFixed(3) + 's\\n';
})();
</script>"""


@app.get("/")
async def index():
    return HTMLResponse(PAGE)
