"""Outbound URL guard for fetches the app makes on an agent's or user's behalf (watchers).

Only public internet addresses: no localhost, private networks (the app's own Postgres/Redis, the office LAN),
link-local/cloud metadata (169.254.169.254) or other reserved ranges. Every redirect hop is checked again.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit


class BlockedURL(ValueError):
    """The URL points somewhere the app must not fetch; the message is user-facing."""


async def resolve(host: str) -> list[str]:
    """All addresses a host name resolves to (tests replace this; they have no network)."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


async def check_public_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BlockedURL("The address must start with https:// (or http://) and name a website.")
    host = parts.hostname
    try:
        addresses = [str(ipaddress.ip_address(host))]  # an IP address written in the URL
    except ValueError:
        try:
            addresses = await resolve(host)
        except (socket.gaierror, OSError) as exc:
            raise BlockedURL(f"Couldn't find the website {host}.") from exc
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global or ip.is_multicast:
            raise BlockedURL(f"{host} points to a private or internal address ({ip}); only public websites can be watched.")
