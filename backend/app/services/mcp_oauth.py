"""Sign in to connected apps ("Sign in with Google" for Gmail / Calendar / Drive / Docs / Sheets MCP servers, and any
MCP server that publishes OAuth sign-in).

Flow (OAuth 2.1 authorization code + PKCE, as the MCP authorization spec describes):
1. On refresh, `mcp.discover_auth` reads the server's protected-resource metadata (RFC 9728): which sign-in server.
2. `start` reads that server's metadata (RFC 8414 / OpenID), gets a client (Google: the founder's own Google Cloud OAuth
   client from .env, since Google has no dynamic registration; others: dynamic client registration, RFC 7591) and
   returns the consent URL.
3. The provider redirects the browser to `/api/mcp/oauth/callback`; `finish` swaps the code for tokens.
4. `auth_headers` adds `Authorization: Bearer …` to every call, refreshing the access token when it expires.

Tokens never leave the server: they are stored encrypted (Fernet; key from APP_ENCRYPTION_KEY, else derived from
SESSION_SECRET), never logged and never returned by the API. Changing that key just means signing in again.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings
from app.db.base import utcnow
from app.db.session import sessionmaker
from app.models import McpServer

log = logging.getLogger(__name__)

CALLBACK_PATH = "/api/mcp/oauth/callback"
STATE_TTL_S = 600
HTTP_TIMEOUT_S = 15
_pending: dict[str, dict[str, Any]] = {}  # state → the sign-in in progress (API process memory, ten minutes)


class OAuthError(Exception):
    """Sign-in failed; the message is for the founder."""


def redirect_uri() -> str:
    return get_settings().public_url.rstrip("/") + CALLBACK_PATH


def is_google(issuer: str | None) -> bool:
    return bool(issuer) and urlsplit(issuer or "").hostname == "accounts.google.com"


def provider_name(issuer: str | None) -> str:
    if is_google(issuer):
        return "Google"
    host = urlsplit(issuer or "").hostname or "the app"
    return host.removeprefix("auth.").removeprefix("accounts.").split(".")[0].capitalize()


def ready(server: McpServer) -> tuple[bool, str]:
    """Can 'Sign in' work right now? (False, what to set up) when not."""
    issuer = (server.auth or {}).get("issuer")
    if not issuer:
        return False, "This app doesn't use sign-in."
    if is_google(issuer):
        s = get_settings()
        if not (s.google_oauth_client_id and s.google_oauth_client_secret):
            return False, "Google sign-in needs a one-time setup: add GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET to .env."
    return True, ""


# --- encrypted token storage -----------------------------------------------------------------------------------------


def _fernet() -> Fernet:
    s = get_settings()
    secret = (s.app_encryption_key or s.session_secret).encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"la-agent-hq/mcp-oauth/" + secret).digest()))


def seal(data: dict[str, Any]) -> str:
    return _fernet().encrypt(json.dumps(data).encode()).decode()


def unseal(text: str | None) -> dict[str, Any] | None:
    if not text:
        return None
    try:
        return json.loads(_fernet().decrypt(text.encode()))
    except (InvalidToken, ValueError):
        return None  # the key changed: sign in again


# --- the flow ----------------------------------------------------------------------------------------------------------


async def _metadata(issuer: str) -> dict[str, Any]:
    """Authorization server metadata (RFC 8414, then OpenID discovery)."""
    parts = urlsplit(issuer.rstrip("/"))
    root, path = f"{parts.scheme}://{parts.netloc}", parts.path
    candidates = [f"{root}/.well-known/oauth-authorization-server{path}", f"{root}/.well-known/openid-configuration{path}",
                  f"{issuer.rstrip('/')}/.well-known/openid-configuration"]  # fmt: skip
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as client:
        for url in candidates:
            try:
                r = await client.get(url, headers={"Accept": "application/json"})
                data = r.json() if r.status_code == 200 else None
            except (httpx.HTTPError, ValueError):
                continue
            if isinstance(data, dict) and data.get("authorization_endpoint") and data.get("token_endpoint"):
                return data
    raise OAuthError(f"Couldn't reach the sign-in server ({urlsplit(issuer).hostname}). Try again in a minute.")


async def _client_for(server: McpServer, meta: dict[str, Any]) -> tuple[str, str | None]:
    """(client_id, client_secret): Google → the founder's OAuth client; others → dynamic registration (kept)."""
    issuer = (server.auth or {}).get("issuer")
    s = get_settings()
    if is_google(issuer):
        return s.google_oauth_client_id, s.google_oauth_client_secret
    saved = unseal((server.auth or {}).get("client"))
    if saved and saved.get("redirect_uri") == redirect_uri():
        return saved["client_id"], saved.get("client_secret")
    endpoint = meta.get("registration_endpoint")
    if not endpoint:
        raise OAuthError(f"{provider_name(issuer)} needs an OAuth client set up for LA Agent HQ; it can't register one automatically.")
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as client:
        r = await client.post(endpoint, json={"client_name": "LA Agent HQ", "redirect_uris": [redirect_uri()], "grant_types": ["authorization_code", "refresh_token"],
                                              "response_types": ["code"], "token_endpoint_auth_method": "none"})  # fmt: skip
    if r.status_code not in (200, 201) or "client_id" not in r.json():
        raise OAuthError(f"{provider_name(issuer)} refused to register LA Agent HQ (HTTP {r.status_code}).")
    reg = r.json()
    server.auth = {**(server.auth or {}), "client": seal({"client_id": reg["client_id"], "client_secret": reg.get("client_secret"),
                                                          "redirect_uri": redirect_uri()})}  # fmt: skip
    return reg["client_id"], reg.get("client_secret")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


async def start(db: Any, server: McpServer, user_id: int) -> str:
    """The consent URL to send the browser to. Caller commits (a dynamic registration is kept on the server)."""
    ok, why = ready(server)
    if not ok:
        raise OAuthError(why)
    issuer = server.auth["issuer"]
    meta = await _metadata(issuer)
    client_id, client_secret = await _client_for(server, meta)
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(24)
    for old in [k for k, v in _pending.items() if time.monotonic() - v["at"] > STATE_TTL_S]:
        _pending.pop(old, None)
    _pending[state] = {"server_id": server.id, "user_id": user_id, "verifier": verifier, "at": time.monotonic(), "client_id": client_id,
                       "client_secret": client_secret, "token_endpoint": meta["token_endpoint"], "google": is_google(issuer)}  # fmt: skip
    scopes = list((server.auth or {}).get("scopes") or [])
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri(), "state": state,
              "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256"}  # fmt: skip
    if is_google(issuer):  # offline access = a refresh token, so agents keep working after an hour
        params |= {"scope": " ".join(["openid", "email", *scopes]), "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"}
    else:
        params |= {"resource": server.url or ""} | ({"scope": " ".join(scopes)} if scopes else {})
    return f"{meta['authorization_endpoint']}?{urlencode(params)}"


def _email_from(id_token: str | None) -> str | None:
    """Who signed in (display only; the token came straight from the provider over TLS)."""
    try:
        payload = id_token.split(".")[1]  # type: ignore[union-attr]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("email")
    except Exception:  # noqa: BLE001
        return None


async def finish(db: Any, state: str, code: str, user_id: int) -> McpServer:
    pending = _pending.pop(state, None)
    if pending is None or time.monotonic() - pending["at"] > STATE_TTL_S or pending["user_id"] != user_id:
        raise OAuthError("That sign-in link expired or wasn't started here. Press Sign in again.")
    server = await db.get(McpServer, pending["server_id"])
    if server is None:
        raise OAuthError("That app was removed.")
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(), "client_id": pending["client_id"],
            "code_verifier": pending["verifier"]}  # fmt: skip
    if pending["client_secret"]:
        data["client_secret"] = pending["client_secret"]
    if not pending["google"] and server.url:
        data["resource"] = server.url
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as client:
        r = await client.post(pending["token_endpoint"], data=data, headers={"Accept": "application/json"})
    tokens = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200 or "access_token" not in tokens:
        raise OAuthError(f"Sign-in didn't finish ({tokens.get('error_description') or tokens.get('error') or f'HTTP {r.status_code}'}).")
    server.oauth_secret = seal({
        "access_token": tokens["access_token"], "refresh_token": tokens.get("refresh_token"),
        "expires_at": time.time() + int(tokens.get("expires_in") or 3600) - 60, "token_endpoint": pending["token_endpoint"],
        "client_id": pending["client_id"], "client_secret": pending["client_secret"], "google": pending["google"],
    })  # fmt: skip
    server.auth = {**(server.auth or {}), "account": _email_from(tokens.get("id_token")), "signed_in_at": utcnow().isoformat()}
    return server


async def auth_headers(server: McpServer) -> dict[str, str]:
    """`Authorization` for a signed-in app (refreshing an expired access token, which is saved again). {} if not signed in."""
    data = unseal(server.oauth_secret)
    if not data:
        return {}
    if time.time() >= float(data.get("expires_at") or 0) and data.get("refresh_token"):
        form = {"grant_type": "refresh_token", "refresh_token": data["refresh_token"], "client_id": data["client_id"]}
        if data.get("client_secret"):
            form["client_secret"] = data["client_secret"]
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as client:
                r = await client.post(data["token_endpoint"], data=form, headers={"Accept": "application/json"})
            fresh = r.json() if r.status_code == 200 else {}
        except (httpx.HTTPError, ValueError):
            fresh = {}
        if "access_token" in fresh:
            data |= {"access_token": fresh["access_token"], "expires_at": time.time() + int(fresh.get("expires_in") or 3600) - 60}
            if fresh.get("refresh_token"):
                data["refresh_token"] = fresh["refresh_token"]
            server.oauth_secret = seal(data)
            async with sessionmaker()() as db:  # keep the new access token
                row = await db.get(McpServer, server.id, execution_options={"all_companies": True})
                if row is not None:
                    row.oauth_secret = server.oauth_secret
                    await db.commit()
        else:
            log.warning("couldn't refresh the sign-in for %s; using the old token", server.slug)
    return {"Authorization": f"Bearer {data['access_token']}"}


async def sign_out(server: McpServer) -> None:
    """Forget the tokens (and ask Google to revoke them; best effort)."""
    data = unseal(server.oauth_secret)
    if data and data.get("google"):
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as client:
                await client.post("https://oauth2.googleapis.com/revoke", data={"token": data.get("refresh_token") or data["access_token"]})
        except httpx.HTTPError:
            pass
    server.oauth_secret = None
    server.auth = {k: v for k, v in (server.auth or {}).items() if k not in ("account", "signed_in_at")}
