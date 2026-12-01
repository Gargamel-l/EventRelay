"""Outbound address checks must not depend on external DNS or network access."""

import asyncio
import socket

import pytest

from eventrelay.security import validate_target

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/hook",
        "http://10.1.2.3/hook",
        "http://172.16.0.1/hook",
        "http://192.168.1.1/hook",
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost/hook",
        "http://localhost.localdomain/hook",
        "http://[::1]/hook",
        "http://[::ffff:127.0.0.1]/hook",
        "http://0.0.0.0/hook",
        "http://224.0.0.1/hook",
        "file:///etc/passwd",
        "ftp://93.184.216.34/hook",
        "http://user:pass@93.184.216.34/hook",
        "http://93.184.216.34/hook#fragment",
        "http://93.184.216.34:99999/hook",
    ],
)
async def test_private_reserved_and_unsupported_targets_are_rejected(url):
    with pytest.raises(ValueError):
        await validate_target(url, allow_private=False)


async def test_global_literal_target_is_allowed_without_dns():
    await validate_target("https://93.184.216.34/hook", allow_private=False)
    await validate_target("https://[2606:4700:4700::1111]/hook", allow_private=False)


async def test_hostname_with_mixed_public_private_answers_is_blocked(monkeypatch):
    loop = asyncio.get_running_loop()

    async def resolve(*_args, **_kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.2", 443)),
        ]

    monkeypatch.setattr(loop, "getaddrinfo", resolve)
    with pytest.raises(ValueError, match="blocked"):
        await validate_target("https://mixed.example/hook", allow_private=False)


async def test_unresolvable_hostname_is_validation_error(monkeypatch):
    async def fail(*_args, **_kwargs):
        raise socket.gaierror("synthetic DNS error")

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", fail)
    with pytest.raises(ValueError, match="resolved"):
        await validate_target("https://unresolved.example/hook", allow_private=False)


async def test_registration_rejects_private_target_in_strict_mode(harness_factory):
    async with harness_factory(allow_private_urls=False) as harness:
        project = await harness.project()
        response = await harness.client.post(
            "/api/v1/endpoints",
            headers=harness.admin,
            json={
                "project_id": project["id"],
                "name": "Metadata",
                "url": "http://169.254.169.254/",
            },
        )
        assert response.status_code == 422 and "blocked" in response.json()["detail"]


async def test_private_override_does_not_allow_credentials_or_non_http():
    await validate_target("http://127.0.0.1/hook", allow_private=True)
    for url in ["file:///etc/passwd", "http://user:pass@127.0.0.1/hook"]:
        with pytest.raises(ValueError):
            await validate_target(url, allow_private=True)
