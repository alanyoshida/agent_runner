"""Autenticação do servidor de execuções (design D9, spec operator-auth).

Dois caminhos levam à mesma identidade:
- **Painel:** Authorization Code com PKCE (Authlib). Depois do retorno do provedor, a sessão fica do lado
  do servidor e o navegador recebe só um cookie `HttpOnly` com um identificador opaco.
- **Scripts:** `Authorization: Bearer <token de acesso>` do mesmo provedor.

Nos dois, o token de acesso precisa ter assinatura do provedor, emissor, audiência e validade corretos e
trazer o papel de cliente configurado. Não existe modo sem autenticação: toda rota passa por
`IdentityMiddleware`, e as únicas abertas são a saúde e as do próprio login.

Segredo do cliente, tokens, código de autorização e identificador de sessão nunca vão para o log.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, Protocol
from urllib.parse import urlencode

import httpx
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.starlette_client import OAuth
from joserfc import jwt
from joserfc.errors import InvalidKeyIdError, JoseError
from joserfc.jwk import KeySet
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from factory.config import ServerSettings
from factory.server.store import Identity

log = logging.getLogger("factory.server.auth")

SESSION_COOKIE = "factory_session"
LOGIN_STATE_COOKIE = "factory_login"
PANEL_HEADER = "x-factory-panel"
OPEN_PATHS = frozenset({"/health", "/auth/login", "/auth/callback", "/auth/logged-out"})
API_PREFIXES = ("/threads", "/agents", "/runs", "/api", "/auth")
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Só algoritmos assimétricos: um token assinado com segredo compartilhado ou sem assinatura nunca é aceito.
ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"]
JWKS_MIN_REFRESH_S = 30.0


class AuthError(Exception):
    """Requisição recusada. 401 é "não autenticado"; 403 é identidade válida sem permissão."""

    def __init__(self, status: int, message: str, code: str = "unauthenticated") -> None:
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


class AuthSetupError(RuntimeError):
    """O provedor OIDC não pôde ser consultado ou respondeu algo inconsistente: o servidor não sobe."""


class SessionStore(Protocol):
    def create_session(self, who: Identity, ttl_s: int) -> str: ...
    def get_session(self, session_id: str) -> Identity | None: ...
    def delete_session(self, session_id: str) -> bool: ...


def unauthenticated(message: str = "não autenticado") -> AuthError:
    return AuthError(401, message)


class Auth:
    def __init__(self, settings: ServerSettings, sessions: SessionStore, *,
                 clock: Callable[[], float] = time.time) -> None:
        self.settings = settings
        self.sessions = sessions
        self.clock = clock
        self._metadata: dict[str, Any] = {}
        self._keys: KeySet | None = None
        self._keys_at = 0.0
        self._oauth = OAuth()
        client_kwargs: dict[str, Any] = {"scope": "openid", "code_challenge_method": "S256", "timeout": 15}
        self._oauth.register(
            "oidc",
            server_metadata_url=f"{settings.oidc_issuer}/.well-known/openid-configuration",
            client_id=settings.oidc_client_id,
            client_secret=settings.oidc_client_secret,
            client_kwargs=client_kwargs,
        )

    # --- provedor -------------------------------------------------------------------------------
    @property
    def redirect_uri(self) -> str:
        return f"{self.settings.public_url}/auth/callback"

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=10)

    async def load(self) -> None:
        """Lê o documento de descoberta e as chaves públicas. Falha aqui impede a subida do servidor."""
        url = f"{self.settings.oidc_issuer}/.well-known/openid-configuration"
        try:
            async with self._http() as client:
                resp = await client.get(url)
                resp.raise_for_status()
                metadata = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AuthSetupError(f"o provedor OIDC não respondeu em {url}: {type(exc).__name__}: {exc}") from None
        if str(metadata.get("issuer", "")).rstrip("/") != self.settings.oidc_issuer:
            raise AuthSetupError(
                f"o provedor em {url} se identifica como {metadata.get('issuer')!r}, diferente de FACTORY_OIDC_ISSUER "
                f"({self.settings.oidc_issuer!r}): o servidor e o navegador precisam usar o mesmo endereço do realm")
        missing = [k for k in ("authorization_endpoint", "token_endpoint", "jwks_uri") if not metadata.get(k)]
        if missing:
            raise AuthSetupError(f"o documento de descoberta em {url} não traz: {', '.join(missing)}")
        self._metadata = metadata
        await self._refresh_keys()

    async def _refresh_keys(self) -> None:
        try:
            async with self._http() as client:
                resp = await client.get(self._metadata["jwks_uri"])
                resp.raise_for_status()
                self._keys = KeySet.import_key_set(resp.json())
        except (httpx.HTTPError, ValueError, JoseError) as exc:
            raise AuthSetupError(f"não consegui ler as chaves públicas do provedor OIDC: {type(exc).__name__}") from None
        self._keys_at = self.clock()

    # --- token ----------------------------------------------------------------------------------
    async def validate_access_token(self, token: str) -> Identity:
        """Valida um token de acesso e devolve a identidade. Levanta `AuthError` (401 ou 403)."""
        if self._keys is None:
            raise unauthenticated("o servidor ainda não leu as chaves do provedor")
        try:
            try:
                claims = jwt.decode(token, self._keys, algorithms=ALGORITHMS).claims
            except InvalidKeyIdError:
                # Chave nova no provedor (rotação): relê uma vez, com intervalo mínimo entre leituras.
                if self.clock() - self._keys_at < JWKS_MIN_REFRESH_S:
                    raise
                await self._refresh_keys()
                claims = jwt.decode(token, self._keys, algorithms=ALGORITHMS).claims
        except (JoseError, AuthSetupError, ValueError, TypeError):
            raise unauthenticated("token inválido") from None
        now = self.clock()
        if claims.get("iss") != self.settings.oidc_issuer:
            raise unauthenticated("token de outro emissor")
        audience = claims.get("aud")
        if self.settings.oidc_client_id not in (audience if isinstance(audience, list) else [audience]):
            raise unauthenticated("token de outra audiência")
        try:
            expired = float(claims["exp"]) <= now
            premature = "nbf" in claims and float(claims["nbf"]) > now + 30
        except (KeyError, TypeError, ValueError):
            raise unauthenticated("token sem validade") from None
        if expired or premature:
            raise unauthenticated("token expirado")
        sub = claims.get("sub")
        if not sub:
            raise unauthenticated("token sem identificador de usuário")
        client = self.settings.oidc_client_id
        roles = ((claims.get("resource_access") or {}).get(client) or {}).get("roles") or []
        if self.settings.oidc_role not in roles:
            raise AuthError(403, f"falta o papel {self.settings.oidc_role!r} no cliente {client!r}", "permission_denied")
        return Identity(str(sub), str(claims.get("preferred_username") or sub), tuple(str(r) for r in roles))

    # --- identidade da requisição ---------------------------------------------------------------
    async def identify(self, request: Request) -> tuple[Identity, str]:
        """Identidade de uma requisição e por onde ela veio ("bearer" ou "cookie")."""
        header = request.headers.get("authorization", "")
        if header:
            scheme, _, token = header.partition(" ")
            if scheme.lower() != "bearer" or not token.strip():
                raise unauthenticated("use Authorization: Bearer <token>")
            return await self.validate_access_token(token.strip()), "bearer"
        session_id = request.cookies.get(SESSION_COOKIE)
        if session_id:
            identity = await _in_thread(self.sessions.get_session, session_id)
            if identity is not None:
                return identity, "cookie"
        raise unauthenticated()

    # --- rotas do login -------------------------------------------------------------------------
    async def login(self, request: Request) -> Response:
        try:
            return await self._oauth.oidc.authorize_redirect(request, self.redirect_uri)
        except (httpx.HTTPError, OAuthError) as exc:
            log.error("login: o provedor OIDC não respondeu (%s)", type(exc).__name__)
            return _page(502, "O provedor de login não respondeu", "Tente de novo em instantes.")

    async def callback(self, request: Request) -> Response:
        try:
            token = await self._oauth.oidc.authorize_access_token(request)
        except OAuthError as exc:
            # Só o código do erro: a descrição, a URL e o corpo podem trazer o código de autorização.
            log.warning("login: o retorno do provedor foi recusado (%s)", _safe_code(exc.error))
            return _page(400, "O login não foi concluído", "Abra o painel de novo para tentar outra vez.", retry=True)
        except (httpx.HTTPError, JoseError, KeyError, ValueError) as exc:
            log.warning("login: a troca do código falhou (%s)", type(exc).__name__)
            return _page(400, "O login não foi concluído", "Abra o painel de novo para tentar outra vez.", retry=True)
        try:
            identity = await self.validate_access_token(str(token.get("access_token") or ""))
        except AuthError as exc:
            if exc.status == 403:
                log.warning("login: identidade sem o papel exigido (%s)", self.settings.oidc_role)
                return _page(403, "Acesso recusado",
                             f"Sua conta não tem o papel {self.settings.oidc_role!r} no cliente "
                             f"{self.settings.oidc_client_id!r}. Peça o papel a quem administra o provedor de login.")
            log.warning("login: o token devolvido pelo provedor não é válido para este servidor (%s)", exc.message)
            return _page(400, "O login não foi concluído", "O provedor devolveu um token que este servidor não aceita.")
        session_id = await _in_thread(self.sessions.create_session, identity, self.settings.session_ttl_s)
        log.info("login: sessão criada para %s", identity.username)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(SESSION_COOKIE, session_id, max_age=self.settings.session_ttl_s, path="/", httponly=True,
                            samesite="lax", secure=self.settings.public_https)
        return response

    async def logout(self, request: Request) -> Response:
        session_id = request.cookies.get(SESSION_COOKIE)
        if session_id:
            await _in_thread(self.sessions.delete_session, session_id)
        body: dict[str, Any] = {"ok": True}
        end_session = self._metadata.get("end_session_endpoint")
        if end_session:
            # Encerra também a sessão no provedor; sem isso, abrir o painel de novo entraria direto.
            body["sso_logout_url"] = end_session + "?" + urlencode({
                "client_id": self.settings.oidc_client_id,
                "post_logout_redirect_uri": f"{self.settings.public_url}/auth/logged-out"})
        response = JSONResponse(body)
        response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=self.settings.public_https)
        return response

    async def logged_out(self, request: Request) -> Response:
        return _page(200, "Você saiu", "A sessão do painel foi encerrada.", retry=True, retry_label="Entrar de novo")


async def _in_thread(fn: Callable[..., Any], *args: Any) -> Any:
    from starlette.concurrency import run_in_threadpool

    return await run_in_threadpool(fn, *args)


def _safe_code(value: Any) -> str:
    text = str(value or "erro")
    return text if text.replace("_", "").isalnum() and len(text) <= 40 else "erro"


def _page(status: int, title: str, text: str, *, retry: bool = False, retry_label: str = "Tentar de novo") -> HTMLResponse:
    """Página mínima das rotas de login: sem script, sem recurso externo."""
    from html import escape

    link = f'<p><a href="/auth/login">{escape(retry_label)}</a></p>' if retry else ""
    body = (f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>{escape(title)}</title>'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            "<style>body{font:16px/1.5 system-ui,sans-serif;max-width:34rem;margin:15vh auto;padding:0 1rem;color:#1c1e21}"
            "h1{font-size:1.3rem}</style></head>"
            f"<body><h1>{escape(title)}</h1><p>{escape(text)}</p>{link}</body></html>")
    return HTMLResponse(body, status_code=status, headers={
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'", "Cache-Control": "no-store"})


class IdentityMiddleware:
    """Exige identidade em toda requisição, menos nas rotas abertas, e a põe em `request.state.identity`.

    É um middleware, e não uma dependência por rota, para que nenhuma rota (nem arquivo do painel) fique
    de fora por esquecimento.
    """

    def __init__(self, app: ASGIApp, auth: Auth) -> None:
        self.app, self.auth = app, auth

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":  # não há WebSocket no recorte: recusa sem chegar à aplicação
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        path = scope["path"]
        if path in OPEN_PATHS:
            return await self.app(scope, receive, send)
        request = Request(scope)
        try:
            identity, via = await self.auth.identify(request)
            if via == "cookie" and request.method not in SAFE_METHODS and request.headers.get(PANEL_HEADER) != "1":
                raise AuthError(403, f"requisição com cookie que altera estado precisa do cabeçalho {PANEL_HEADER}: 1",
                                "permission_denied")
        except AuthError as exc:
            wants_page = (exc.status == 401 and request.method == "GET" and not path.startswith(API_PREFIXES)
                          and "text/html" in request.headers.get("accept", ""))
            response: Response = (RedirectResponse("/auth/login", status_code=302) if wants_page else JSONResponse(
                {"type": "error", "id": None, "error": exc.code, "message": exc.message}, status_code=exc.status,
                headers={"WWW-Authenticate": "Bearer"} if exc.status == 401 else None))
            return await response(scope, receive, send)
        scope.setdefault("state", {})["identity"] = identity
        scope["state"]["identity_via"] = via
        await self.app(scope, receive, send)


def identity_of(request: Request) -> Identity:
    """Identidade posta pelo middleware. Sem ela, a requisição não deveria ter chegado até aqui."""
    identity = getattr(request.state, "identity", None)
    if identity is None:
        raise RuntimeError("rota alcançada sem identidade: o IdentityMiddleware não está instalado")
    return identity


class AccessLogFilter(logging.Filter):
    """Tira a query das linhas do log de acesso do uvicorn.

    O retorno do login chega como `/auth/callback?code=...&state=...`, e o código de autorização não pode
    ficar em log. Nenhuma rota do servidor depende da query para diagnóstico, então ela sai de todas.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and "?" in args[2]:
            record.args = (*args[:2], args[2].split("?", 1)[0], *args[3:])
        return True


# Bibliotecas que registram, em INFO ou DEBUG, URLs de requisição, cabeçalhos ou o verificador do PKCE.
NOISY_LOGGERS = ("authlib", "httpx", "httpx2", "httpcore", "httpcore2")


def install_log_filters() -> None:
    """Deixa os logs sem segredo: tira a query do log de acesso e cala o detalhe das bibliotecas de HTTP e OIDC.

    A Authlib registra o `code_verifier` em DEBUG, e os clientes HTTP registram a URL de cada requisição.
    """
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, AccessLogFilter) for f in access.filters):
        access.addFilter(AccessLogFilter())
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
