from __future__ import annotations

import asyncio
import json
import os
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlsplit

import httpx


class BridgeError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class BridgeClient:
    """One pooled HTTP client. Token files reload without restarting the MCP process."""

    def __init__(self, config_path: str | Path | None = None, transport=None):
        self.config_path = Path(config_path or os.environ.get("KSP_BRIDGE_CONFIG", "settings.local.json")).expanduser()
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(8, connect=3), limits=httpx.Limits(max_connections=4),
                                      transport=transport, follow_redirects=False, trust_env=False)
        self._cache: OrderedDict[str, tuple[str, dict]] = OrderedDict()
        self._lock = asyncio.Lock()
        self._origin: tuple[str, str] | None = None

    def configuration(self) -> tuple[str, str]:
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise BridgeError("configuration_required", f"Create connection JSON at {self.config_path} with url and token from the game's KSP Bridge window.") from exc
        url = os.environ.get("KSP_BRIDGE_URL", config.get("url", "")).rstrip("/")
        token = os.environ.get("KSP_BRIDGE_TOKEN", config.get("token", ""))
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
            raise BridgeError("invalid_configuration", "url must be an http(s) origin without credentials, path or query.")
        if not isinstance(token, str) or not 32 <= len(token) <= 128 or any(c.isspace() for c in token):
            raise BridgeError("configuration_required", "A 32..128 character bridge token is required. Copy connection JSON from the game or Windows installer.")
        return url, token

    async def get(self, route: str, **params) -> dict:
        if not route or ".." in route or route.startswith("/"):
            raise ValueError("Invalid internal API route")
        url, token = self.configuration()
        query = {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in params.items() if v is not None}
        key = route + "?" + str(sorted(query.items()))
        # Bounded, conditional cache; serializes bridge calls rather than duplicating expensive large responses.
        async with self._lock:
            if self._origin != (url, token):
                self._cache.clear()
                self._origin = (url, token)
            headers = {"Authorization": f"Bearer {token}"}
            if key in self._cache:
                headers["If-None-Match"] = self._cache[key][0]
            try:
                response = await self.http.get(url + "/api/v1/" + route, params=query, headers=headers)
            except httpx.HTTPError as exc:
                raise BridgeError("connection_failed", "Cannot reach the game bridge. Check KSP is running, the listen address, Windows firewall and LAN connection.") from exc
            if response.status_code == 304 and key in self._cache:
                return self._cache[key][1]
            if response.status_code == 401:
                raise BridgeError("unauthorized", "The bridge token was rejected. Update the connection JSON.")
            if response.status_code in {429, 503}:
                raise BridgeError("not_ready", "Bridge is busy or this snapshot has not been captured. Wait briefly or switch to the relevant game scene.")
            if response.status_code != 200:
                raise BridgeError("http_error", f"Bridge returned HTTP {response.status_code}.")
            if len(response.content) > 16 * 1024 * 1024:
                raise BridgeError("response_too_large", "Bridge response exceeds 16 MiB. Use catalog pagination.")
            try:
                data = response.json()
            except ValueError as exc:
                raise BridgeError("invalid_response", "Bridge returned invalid JSON.") from exc
            if not isinstance(data, dict):
                raise BridgeError("invalid_response", "Expected a JSON object.")
            if data.get("schema_version", data.get("api_version", 1)) != 1:
                raise BridgeError("schema_mismatch", "Unsupported bridge schema version.")
            etag = response.headers.get("etag")
            if etag:
                self._cache[key] = (etag, data)
                self._cache.move_to_end(key)
                while len(self._cache) > 32:
                    self._cache.popitem(last=False)
            return data

    async def document(self, route: str, **params) -> dict:
        result = await self.get(route, **params)
        if result.get("available") is False:
            raise BridgeError("scene_unavailable", "; ".join(result.get("warnings", [])) or "Snapshot is unavailable in this scene.")
        return result

    async def close(self):
        await self.http.aclose()
