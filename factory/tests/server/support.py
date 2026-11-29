"""Apoio dos testes do servidor: um emissor OIDC falso, com chave local, e sessões em memória.

O emissor falso é um servidor HTTP de verdade em 127.0.0.1, numa porta livre: documento de descoberta,
chaves públicas e o endpoint de token (com conferência do PKCE e do segredo do cliente). Assim o servidor
da fábrica roda nos testes o mesmo código de rede da produção. Nenhum teste desliga a checagem de
identidade; todos passam por um token assinado ou por uma sessão criada pelo login.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from joserfc import jwt
from joserfc.jwk import RSAKey

from factory.config import ServerSettings
from factory.server.store import Identity

CLIENT_ID = "factory"
CLIENT_SECRET = "segredo-do-cliente-de-teste"
ROLE = "factory-operator"
REALM_PATH = "/realms/fabrica"
_KEY = RSAKey.generate_key(2048, parameters={"kid": "chave-1", "use": "sig", "alg": "RS256"})


class FakeIssuer:
    def __init__(self, key: RSAKey = _KEY) -> None:
        self.key = key
        self.codes: dict[str, dict[str, Any]] = {}
        self.token_requests: list[dict[str, str]] = []
        self.issued: list[str] = []  # todos os tokens que o endpoint de token entregou
        self.fail_token: tuple[int, dict[str, str]] | None = None
        self.jwks_fetches = 0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _reply(self, status: int, body: dict[str, Any]) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self._reply(*outer._get(self.path))

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                self._reply(*outer._post(self.path, body, self.headers.get("Authorization") or ""))

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.issuer = f"http://127.0.0.1:{self._server.server_address[1]}{REALM_PATH}"
        self.metadata_issuer = self.issuer
        threading.Thread(target=self._server.serve_forever, daemon=True, name="emissor-falso").start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def settings(self, **overrides: Any) -> ServerSettings:
        base = dict(oidc_issuer=self.issuer, oidc_client_id=CLIENT_ID, oidc_client_secret=CLIENT_SECRET, oidc_role=ROLE,
                    public_url="http://127.0.0.1:4420", session_key="chave-das-sessoes-de-teste-" + "x" * 32,
                    database_url="postgresql://nao-usado", max_active_fronts=4, session_ttl_s=3600)
        return ServerSettings(**{**base, **overrides})

    # --- tokens ---------------------------------------------------------------------------------
    def sign(self, claims: dict[str, Any], key: RSAKey | None = None) -> str:
        key = key or self.key
        return jwt.encode({"alg": "RS256", "kid": key.kid}, claims, key)

    def access_token(self, username: str = "ana", *, roles: tuple[str, ...] = (ROLE,), exp_in: float = 300,
                     iss: str | None = None, aud: Any = CLIENT_ID, key: RSAKey | None = None, **extra: Any) -> str:
        now = int(time.time())
        claims = {"iss": iss or self.issuer, "aud": aud, "sub": f"id-{username}", "preferred_username": username,
                  "iat": now, "exp": now + int(exp_in), "resource_access": {CLIENT_ID: {"roles": list(roles)}}, **extra}
        return self.sign(claims, key)

    def bearer(self, username: str = "ana", **kw: Any) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token(username, **kw)}"}

    # --- navegador ------------------------------------------------------------------------------
    def authorize(self, location: str, username: str = "ana", roles: tuple[str, ...] = (ROLE,)) -> str:
        """Faz o papel da tela de login: recebe o redirecionamento do servidor e devolve a URL de retorno."""
        url = urlsplit(location)
        assert f"{url.scheme}://{url.netloc}{url.path}" == f"{self.issuer}/auth", location
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        assert q["response_type"] == "code" and q["client_id"] == CLIENT_ID and q["code_challenge_method"] == "S256"
        code = "codigo-" + secrets.token_urlsafe(16)
        self.codes[code] = {"challenge": q["code_challenge"], "nonce": q.get("nonce"), "redirect_uri": q["redirect_uri"],
                            "username": username, "roles": roles}
        return q["redirect_uri"] + "?" + urlencode({"code": code, "state": q["state"]})

    # --- HTTP -----------------------------------------------------------------------------------
    def _get(self, path: str) -> tuple[int, dict[str, Any]]:
        path = path.removeprefix(REALM_PATH)
        if path == "/.well-known/openid-configuration":
            return 200, {
                "issuer": self.metadata_issuer, "authorization_endpoint": f"{self.issuer}/auth",
                "token_endpoint": f"{self.issuer}/token", "jwks_uri": f"{self.issuer}/certs",
                "end_session_endpoint": f"{self.issuer}/logout", "response_types_supported": ["code"],
                "subject_types_supported": ["public"], "id_token_signing_alg_values_supported": ["RS256"],
                "code_challenge_methods_supported": ["S256"]}
        if path == "/certs":
            self.jwks_fetches += 1
            return 200, {"keys": [self.key.as_dict(private=False)]}
        return 404, {"error": "not_found"}

    def _post(self, path: str, body: str, authorization: str) -> tuple[int, dict[str, Any]]:
        if path.removeprefix(REALM_PATH) != "/token":
            return 404, {"error": "not_found"}
        form = {k: v[0] for k, v in parse_qs(body).items()}
        self.token_requests.append(form)
        if self.fail_token:
            return self.fail_token
        secret = form.get("client_secret")
        if authorization.lower().startswith("basic "):
            secret = base64.b64decode(authorization.split(" ", 1)[1]).decode().split(":", 1)[1]
        grant = self.codes.pop(form.get("code", ""), None)
        if secret != CLIENT_SECRET or grant is None or form.get("redirect_uri") != grant["redirect_uri"]:
            return 400, {"error": "invalid_grant", "error_description": "Code not valid"}
        challenge = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
        if challenge != grant["challenge"]:
            return 400, {"error": "invalid_grant", "error_description": "PKCE verification failed"}
        now = int(time.time())
        tokens = {
            "access_token": self.access_token(grant["username"], roles=grant["roles"]),
            "id_token": self.sign({"iss": self.issuer, "aud": CLIENT_ID, "sub": f"id-{grant['username']}", "iat": now,
                                   "exp": now + 300, "nonce": grant["nonce"]}),
            "refresh_token": "renovacao-" + secrets.token_urlsafe(24)}
        self.issued.extend(tokens.values())
        return 200, {**tokens, "token_type": "Bearer", "expires_in": 300}


class MemorySessions:
    """Sessões em memória com a mesma interface do `Store`, para testar a autenticação sem banco."""

    def __init__(self) -> None:
        self.rows: dict[str, tuple[Identity, float]] = {}
        self.now = time.time

    def create_session(self, who: Identity, ttl_s: int) -> str:
        session_id = secrets.token_urlsafe(32)
        self.rows[session_id] = (who, self.now() + ttl_s)
        return session_id

    def get_session(self, session_id: str) -> Identity | None:
        row = self.rows.get(session_id)
        return row[0] if row and row[1] > self.now() else None

    def delete_session(self, session_id: str) -> bool:
        return self.rows.pop(session_id, None) is not None


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
