"""Explicit public origin plus same-origin private-network workspace access."""

from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit

from nexus.schemas import origin

PRIVATE_NETWORKS = tuple(
    map(
        ip_network,
        (
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "127.0.0.0/8",
            "::1/128",
            "fc00::/7",
        ),
    )
)


def private_origin(value: str) -> bool:
    try:
        if origin(value) != value:
            return False
        hostname = urlsplit(value).hostname
        if hostname == "localhost":
            return True
        address = ip_address(hostname)
    except (ValueError, TypeError):
        return False
    return any(address in network for network in PRIVATE_NETWORKS)


def service_origin_allowed(config, value: str) -> bool:
    return value == config.app_origin or (config.allow_lan_access and private_origin(value))


def wopi_message_origin(config, value: str) -> str:
    # CODE 26.04 WopiStorage.cpp upgrades lowercase http:// when TLS terminates
    # at a proxy, even for a separate HTTP host page. URI schemes are case-insensitive.
    if (
        config.allow_lan_access
        and config.code_public_url.startswith("https://")
        and value.startswith("http://")
        and private_origin(value)
    ):
        return "HTTP" + value[4:]
    return value


def request_origin(request) -> str | None:
    try:
        return origin(f"{request.url.scheme}://{request.headers.get('host', '')}")
    except ValueError:
        return None


def workspace_request_origin(config, request) -> str | None:
    incoming = request.headers.get("origin")
    if config.code_public_url == "self":
        return incoming if incoming == request_origin(request) else None
    if incoming == config.app_origin:
        return incoming
    if not incoming or not config.allow_lan_access or not private_origin(incoming):
        return None
    return incoming if incoming == request_origin(request) else None
