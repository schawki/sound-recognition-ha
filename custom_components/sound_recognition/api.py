"""Async client for the Sound Recognition service API."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp


class SoundRecError(Exception):
    """Base error."""


class CannotConnect(SoundRecError):
    """The service cannot be reached."""


class InvalidAuth(SoundRecError):
    """The token was refused."""


class InvalidConfig(SoundRecError):
    """The service rejected a configuration; .errors lists the reasons."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


class SoundRecClient:
    def __init__(self, session: aiohttp.ClientSession, host: str, port: int, token: str) -> None:
        self._session = session
        self._base = f"http://{host}:{port}/api/v1"
        self._headers = {"Authorization": f"Bearer {token}"}

    async def _request(self, method: str, path: str, *, json: Any = None, params: dict | None = None, auth: bool = True) -> Any:
        try:
            async with self._session.request(
                method, f"{self._base}{path}", json=json, params=params,
                headers=self._headers if auth else None, timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status == 401:
                    raise InvalidAuth
                if resp.status == 422:
                    raise InvalidConfig((await resp.json()).get("errors", []))
                if resp.status >= 400:
                    raise SoundRecError(f"HTTP {resp.status} on {path}")
                return await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise CannotConnect(str(err)) from err

    async def health(self) -> dict:
        return await self._request("GET", "/health", auth=False)

    async def update_status(self) -> dict:
        return await self._request("GET", "/update")

    async def update_start(self) -> dict:
        """Asks the service to update itself; raises SoundRecError when the installation cannot (HTTP 501) or is busy (409)."""
        return await self._request("POST", "/update")

    async def sources(self) -> list[dict]:
        return (await self._request("GET", "/sources"))["sources"]

    async def warnings(self, lang: str, overrides: bool = True) -> list[dict]:
        params = {"lang": lang} if overrides else {"lang": lang, "overrides": "0"}
        return (await self._request("GET", "/warnings", params=params))["warnings"]

    async def catalog(self, lang: str) -> dict:
        return await self._request("GET", "/catalog", params={"lang": lang})

    async def get_config(self) -> dict:
        return await self._request("GET", "/config")

    async def get_config_effective(self) -> dict:
        """The configuration with the presets folded in (what the service actually runs on)."""
        try:
            return await self._request("GET", "/config/effective")
        except SoundRecError as err:
            if "HTTP 404" not in str(err):
                raise
            return await self.get_config()      # a service older than API level 10: the integration must still load, so it can offer the update

    async def put_config(self, cfg: dict, lang: str) -> dict:
        return await self._request("PUT", "/config", json=cfg, params={"lang": lang})

    async def validate_config(self, cfg: dict, lang: str) -> dict:
        return await self._request("POST", "/config/validate", json=cfg, params={"lang": lang})

    async def events(self, lang: str, **query: Any) -> list[dict]:
        params = {"lang": lang, **{k: v for k, v in query.items() if v is not None}}
        return (await self._request("GET", "/events", params=params))["events"]

    async def storage(self) -> dict:
        """What the clips take, the free space, the growth and the two limits of the administrator."""
        return await self._request("GET", "/storage")

    async def storage_move(self, path: str) -> dict:
        """Asks the service to move the clips to another folder (API level 11: 404 on an older service, 422 {errors} when the folder cannot be used)."""
        return await self._request("POST", "/storage/move", json={"path": path})

    async def storage_old_delete(self, path: str) -> dict:
        """Asks the service to have the clips left in a folder kept after a move deleted (API level 11; 404 when the folder is not one of those)."""
        return await self._request("POST", "/storage/old/delete", json={"path": path})

    async def noise(self) -> dict:
        """The noise measured on each source and the minimum volume it suggests (API level 13)."""
        return await self._request("GET", "/noise")

    async def delete_noise(self, source: str | None = None) -> dict:
        """Forgets the noise measurements of a source, or of all of them (API level 13)."""
        return await self._request("POST", "/noise/delete", json={} if source is None else {"source": source})

    async def rotate_token(self) -> str:
        """Asks the service for a new token (the old one still works for a minute) and returns it."""
        return (await self._request("POST", "/token/rotate"))["token"]

    async def clips(self, lang: str, **query: Any) -> dict:
        """Clips kept with their size, filtered (source, mid, usage, since, until) and paged; with totals and disk usage."""
        params = {"lang": lang, **{k: v for k, v in query.items() if v is not None}}
        return await self._request("GET", "/clips", params=params)

    async def delete_clips(self, ids: list[str] | None = None, flt: dict | None = None, dry_run: bool = False) -> dict:
        """Deletes clips by event ids or by filter (an empty filter = all); dry_run only counts them."""
        body: dict = {"ids": ids} if ids is not None else {"filter": flt or {}}
        if dry_run:
            body["dry_run"] = True
        return await self._request("POST", "/clips/delete", json=body)

    async def recommendations(self, lang: str) -> list[dict]:
        return (await self._request("GET", "/recommendations", params={"lang": lang}))["recommendations"]

    async def stats(self, hours: int = 24) -> dict:
        return await self._request("GET", "/stats", params={"hours": hours})

    async def event_feedback(self, event_id: str, value: bool, kind: str = "false") -> dict:
        """kind "false": mark wrong; kind "good": confirm. value False clears that verdict."""
        return await self._request("POST", f"/events/{event_id}/feedback", json={kind: value})

    async def delete_clipless(self, flt: dict | None = None, dry_run: bool = False) -> dict:
        """Deletes the detections with no clip and no verdict; dry_run only counts them."""
        return await self._request("POST", "/events/delete_clipless", json={"filter": flt or {}, "dry_run": dry_run})

    async def set_external(self, sid: str, offset: float, reasons: list[str], detail: list[dict], ttl_s: float = 60) -> dict:
        """Threshold increase computed by the integration for a source; the service forgets it after ttl_s seconds."""
        return await self._request("PUT", f"/sources/{sid}/external",
                                   json={"offset": offset, "reasons": reasons, "detail": detail, "ttl_s": ttl_s})

    async def set_conditions(self, states: dict[str, str], ttl_s: float = 120) -> dict:
        """States of the Home Assistant entities the conditions read (service API level 12); the service forgets them after ttl_s seconds."""
        return await self._request("PUT", "/conditions", json={"states": states, "ttl_s": ttl_s})

    async def set_place(self, sid: str, environment: str | None, ttl_s: float = 60) -> dict:
        """Kind of place deduced from Home Structure for a source (None clears it); the service forgets it after ttl_s seconds."""
        return await self._request("PUT", f"/sources/{sid}/place", json={"environment": environment, "ttl_s": ttl_s})

    async def restart_source(self, sid: str) -> dict:
        """Reconnects one source without touching the others (service API level 15)."""
        return await self._request("POST", f"/sources/{sid}/restart")

    async def resolved(self, source: str, mid: str) -> dict:
        return await self._request("GET", "/resolved", params={"source": source, "class": mid})

    async def clip(self, rel: str) -> bytes | None:
        try:
            async with self._session.get(f"{self._base}/clips/{rel}", headers=self._headers,
                                         timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status == 404:
                    return None
                if resp.status == 401:
                    raise InvalidAuth
                resp.raise_for_status()
                return await resp.read()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise CannotConnect(str(err)) from err

    async def listen(self, lang: str, handler: Callable[[dict], Awaitable[None]]) -> None:
        """Receive live messages until the connection drops (the caller reconnects)."""
        try:
            async with self._session.ws_connect(f"{self._base}/ws", params={"lang": lang}, headers=self._headers,
                                                heartbeat=20, timeout=aiohttp.ClientWSTimeout(ws_close=10)) as ws:
                async for msg in ws:
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        await handler(msg.json())
                    elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                        break
        except aiohttp.WSServerHandshakeError as err:
            if err.status == 401:
                raise InvalidAuth from err
            raise CannotConnect(str(err)) from err
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise CannotConnect(str(err)) from err
