"""Versioned MMSManager transport and private Telegram link-token store.

Neither this module nor the connected UI imports standalone providers.
The panel is the authorization authority; the bot never fabricates permissions.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import stat
import ssl
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp


PAIR_CODE = re.compile(r"[A-Za-z0-9_-]{32}\Z")
RESPONSE_LIMIT = 1_048_576


class PanelError(Exception):
    """Sanitized protocol error: never retain request headers/body in the exception."""

    def __init__(self, code: str, *, uncertain: bool = False):
        super().__init__(code)
        self.code = code
        self.uncertain = uncertain


def uuid7() -> str:
    """RFC 9562 UUIDv7 (Python 3.11+); panel requires fresh UUIDv7 for console/player writes."""
    timestamp = int(time.time() * 1000) & ((1 << 48) - 1)
    random_a, random_b = secrets.randbits(12), secrets.randbits(62)
    value = (timestamp << 80) | (7 << 76) | (random_a << 64) | (2 << 62) | random_b
    return str(uuid.UUID(int=value))


def _id(value: str) -> str:
    try:
        if not isinstance(value, str) or str(uuid.UUID(value)) != value:
            raise ValueError
        return value
    except (ValueError, AttributeError, TypeError):
        raise PanelError("INVALID_RESPONSE") from None


def _text(payload: dict, key: str) -> str:
    result = payload.get(key)
    if not isinstance(result, str) or not result:
        raise PanelError("INVALID_RESPONSE")
    return result


@dataclass(frozen=True)
class ConnectedSettings:
    url: str
    app_token: str
    state_dir: Path
    ca_file: str | None = None

    def ssl_context(self):
        return ssl.create_default_context(cafile=self.ca_file)

    @classmethod
    def from_env(cls, root: Path) -> ConnectedSettings:
        url = os.getenv("MMSMANAGER_URL", "").strip()
        app_token = os.getenv("MMSMANAGER_APP_TOKEN", "").strip()
        if not app_token or len(app_token) < 32 or len(app_token) > 1024 or any(c.isspace() or not c.isascii() for c in app_token):
            raise RuntimeError("MMSMANAGER_APP_TOKEN must be the dedicated panel application token")
        path = Path(os.getenv("MMSMANAGER_STATE_DIR", ".mmsmanager")).expanduser()
        if not path.is_absolute():
            path = root / path
        return cls(validate_url(url), app_token, path, os.getenv("MMSMANAGER_CA_FILE", "").strip() or None)


def validate_url(url: str) -> str:
    try:
        p = urlsplit(url)
        if p.username is not None or p.password is not None or p.query or p.fragment or p.path not in ("", "/"):
            raise ValueError
        if not p.hostname or p.port == 0:
            raise ValueError
        if p.scheme != "https" and not (p.scheme == "http" and p.hostname in {"127.0.0.1", "::1"}):
            raise ValueError
        if any(c.isspace() or ord(c) < 33 for c in url):
            raise ValueError
    except (ValueError, TypeError):
        raise RuntimeError("MMSMANAGER_URL must be an HTTPS panel origin, or HTTP on literal loopback") from None
    return url.rstrip("/")


class LinkStore:
    """Small persistent token store; no user permissions or panel credentials cached."""

    def __init__(self, directory: Path) -> None:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        mode = directory.lstat()
        if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.getuid() or mode.st_mode & 0o077:
            raise RuntimeError("MMSMANAGER_STATE_DIR must be a non-symlink private directory (0700)")
        self.path = directory / "links.sqlite3"
        self._ensure_file()
        with self._connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS links (telegram_id TEXT PRIMARY KEY, token TEXT NOT NULL)")

    def _ensure_file(self) -> None:
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                raise RuntimeError("MMSManager link database must be a private regular file (0600)")
        finally:
            os.close(fd)

    def _connect(self):
        # The private directory prevents access by other accounts.
        # Each operation commits atomically; no long lived network transaction.
        return _ClosedConnection(self.path)

    def get(self, telegram_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT token FROM links WHERE telegram_id=?", (telegram_id,)).fetchone()
        return row[0] if row else None

    def put(self, telegram_id: str, token: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO links VALUES (?, ?) ON CONFLICT(telegram_id) DO UPDATE SET token=excluded.token", (telegram_id, token))

    def remove(self, telegram_id: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM links WHERE telegram_id=?", (telegram_id,))


class _ClosedConnection:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        # Reclaim deleted link-token pages instead of retaining old free pages.
        self.db.execute("PRAGMA secure_delete=ON")

    def __enter__(self):
        return self.db

    def __exit__(self, kind, value, trace):
        try:
            self.db.__exit__(kind, value, trace)
        finally:
            self.db.close()


class MMSClient:
    PREFIX = "/api/external/v1"

    def __init__(self, session: aiohttp.ClientSession, settings: ConnectedSettings) -> None:
        self.session = session
        self.settings = settings

    async def request(self, method: str, path: str, *, link: str | None = None, body: dict | None = None,
                      key: str | None = None, expected_generation: str | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self.settings.app_token}", "Accept": "application/json"}
        if link:
            headers["X-MMS-Link-Token"] = link
        if key:
            headers["Idempotency-Key"] = key
        if expected_generation is not None:
            headers["X-MMS-Expected-Generation"] = expected_generation
        try:
            async with self.session.request(
                method, self.settings.url + self.PREFIX + path, headers=headers,
                json=body, allow_redirects=False,
            ) as response:
                if 300 <= response.status < 400:
                    raise PanelError("REDIRECT_REFUSED", uncertain=method != "GET")
                chunks = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    chunks.extend(chunk)
                    if len(chunks) > RESPONSE_LIMIT:
                        raise PanelError("RESPONSE_TOO_LARGE", uncertain=method != "GET")
                try:
                    data = json.loads(chunks)
                except (ValueError, UnicodeError):
                    raise PanelError("INVALID_RESPONSE", uncertain=method != "GET") from None
                if not isinstance(data, dict):
                    raise PanelError("INVALID_RESPONSE", uncertain=method != "GET")
                if not 200 <= response.status < 300:
                    # Only a short protocol identifier, no arbitrary backend text.
                    err = data.get("error")
                    code = err.get("code") if isinstance(err, dict) else None
                    allowed = {
                        "APP_UNAUTHORIZED", "LINK_UNAUTHORIZED", "EXTERNAL_SCOPE_REQUIRED",
                        "REMOTE_SERVER_NOT_FOUND", "PAIRING_INVALID", "NODE_OFFLINE",
                        "LINK_ALREADY_EXISTS", "WORKSPACE_UNAVAILABLE", "STATE_CHANGED", "COMMAND_NOT_FOUND",
                    }
                    raise PanelError(code if isinstance(code, str) and code in allowed else f"HTTP_{response.status}",
                                     uncertain=method != "GET" and response.status >= 500)
                return data
        except (aiohttp.ClientError, TimeoutError, OSError):
            raise PanelError("PANEL_UNAVAILABLE", uncertain=method != "GET") from None

    async def pair(self, user: str, code: str) -> str:
        data = await self.request("POST", "/pair", body={"externalUserId": user, "code": code})
        token = _text(data, "linkToken")
        if len(token) > 1024 or any(c.isspace() or not c.isascii() for c in token):
            raise PanelError("INVALID_RESPONSE", uncertain=True)
        try:
            await self.me(token, user)
        except PanelError as exc:
            raise PanelError(exc.code, uncertain=True) from None
        return token

    async def me(self, link: str, user: str) -> dict:
        data = await self.request("GET", "/me", link=link)
        if data.get("externalUserId") != user:
            raise PanelError("LINK_UNAUTHORIZED")
        return data

    async def unlink(self, link: str) -> dict:
        return await self.request("DELETE", "/link", link=link)

    async def nodes(self, link: str) -> list:
        nodes = (await self.request("GET", "/nodes", link=link)).get("nodes")
        if not isinstance(nodes, list):
            raise PanelError("INVALID_RESPONSE")
        for node in nodes:
            if not isinstance(node, dict) or not isinstance(node.get("name"), str) or not isinstance(node.get("online"), bool) or not isinstance(node.get("servers"), list):
                raise PanelError("INVALID_RESPONSE")
            _id(node.get("id"))
            for server in node["servers"]:
                self.validate_server(server)
        return nodes

    @staticmethod
    def validate_server(server):
        if not isinstance(server, dict) or not isinstance(server.get("name"), str) or not isinstance(server.get("state"), str) or not isinstance(server.get("managed"), bool) or not isinstance(server.get("operations"), list):
            raise PanelError("INVALID_RESPONSE")
        _id(server.get("id"))

    @staticmethod
    def server_path(node: str, server: str) -> str:
        return f"/nodes/{_id(node)}/servers/{_id(server)}"

    async def status(self, link: str, node: str, server: str) -> dict:
        data = await self.request("GET", self.server_path(node, server) + "/status", link=link)
        self.validate_server(data)
        return data

    async def metrics(self, link: str, node: str, server: str) -> dict:
        return await self.request("GET", self.server_path(node, server) + "/metrics", link=link)

    async def console(self, link: str, node: str, server: str, after: int = 0) -> dict:
        if not isinstance(after, int) or isinstance(after, bool) or after < 0:
            raise PanelError("INVALID_RESPONSE")
        return await self.request("GET", self.server_path(node, server) + f"/console?after={after}", link=link)

    async def players(self, link: str, node: str, server: str) -> dict:
        return await self.request("GET", self.server_path(node, server) + "/players", link=link)

    async def lists(self, link: str, node: str, server: str) -> dict:
        return await self.request("GET", self.server_path(node, server) + "/lists", link=link)

    async def log_sessions(self, link: str, node: str, server: str) -> dict:
        return await self.request("GET", self.server_path(node, server) + "/logs/sessions", link=link)

    async def logs(self, link: str, node: str, server: str, session: str, after: int = 0) -> dict:
        if not isinstance(after, int) or isinstance(after, bool) or after < 0:
            raise PanelError("INVALID_RESPONSE")
        session_id = "legacy" if session == "legacy" else _id(session)
        return await self.request("GET", self.server_path(node, server) + f"/logs?sessionId={session_id}&after={after}&limit=5", link=link)

    async def command(self, link: str, node: str, payload: dict, key: str, *, generation: str | None = None) -> dict:
        if payload.get("type") in {"start", "stop", "restart"}:
            if not isinstance(generation, str) or not generation or len(generation) > 128 or any(c.isspace() or not c.isascii() for c in generation):
                raise PanelError("STALE_TARGET")
            expected = generation
        else:
            expected = None
        return await self.request("POST", f"/nodes/{_id(node)}/commands", link=link, body=payload, key=key, expected_generation=expected)

    async def receipt(self, link: str, node: str, command_id: str) -> dict:
        return await self.request("GET", f"/nodes/{_id(node)}/commands/{_id(command_id)}", link=link)
