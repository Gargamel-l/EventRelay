"""API credentials, signatures and outbound target checks.

Preflight DNS validation is defense in depth, NOT a DNS-pinning transport.
Deploy with network-level private-address egress denial for untrusted tenants.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import secrets
import socket
from urllib.parse import urlsplit


def make_api_key() -> str:
    return "er_" + secrets.token_urlsafe(32)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def sign_payload(secret: str, timestamp: str, body: bytes) -> str:
    value = timestamp.encode() + b"." + body
    return "v1=" + hmac.new(secret.encode(), value, hashlib.sha256).hexdigest()


async def validate_target(url: str, allow_private: bool = False) -> None:
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Endpoint must be an absolute HTTP(S) URL")
        if parsed.username or parsed.password or parsed.fragment:
            raise ValueError("URL credentials and fragments are not supported")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if allow_private:
            return
        if parsed.hostname.lower() in {"localhost", "localhost.localdomain"}:
            raise ValueError("Private and local targets are blocked")
        try:
            addresses = [ipaddress.ip_address(parsed.hostname)]
        except ValueError:
            loop = asyncio.get_running_loop()
            try:
                results = await asyncio.wait_for(
                    loop.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM), timeout=5
                )
            except (OSError, TimeoutError) as exc:
                raise ValueError("Endpoint hostname could not be resolved") from exc
            addresses = [ipaddress.ip_address(item[4][0]) for item in results]
        if not addresses or any(
            not address.is_global
            or address.is_multicast
            or address.is_unspecified
            or (isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None
                and not address.ipv4_mapped.is_global)
            for address in addresses
        ):
            raise ValueError("Private, reserved and local targets are blocked")
    except (TypeError, UnicodeError) as exc:
        raise ValueError("Invalid endpoint URL") from exc

