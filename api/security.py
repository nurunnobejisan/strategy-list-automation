from __future__ import annotations

"""SSRF protection and URL sanitization helpers."""

import ipaddress
import socket
from urllib.parse import urlparse


ALLOWED_SCHEMES = {"http", "https"}


def is_private_or_reserved_ip(ip_str: str) -> bool:
    """Return True if the IP address is private, loopback, link-local, or reserved."""
    try:
        ip = ipaddress.ip_address(ip_str)
        return (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        )
    except ValueError:
        return True


def validate_public_url(url: str) -> tuple[bool, str]:
    """Validate that a URL uses http/https and does not resolve to a private/reserved IP."""
    if not url or not isinstance(url, str):
        return False, "Empty URL"
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        return False, f"Disallowed scheme: {parsed.scheme}"
    host = parsed.hostname
    if not host:
        return False, "Missing hostname"
    if host.lower() in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        return False, "Localhost is blocked"

    # If host is already an IP literal, check directly
    try:
        ipaddress.ip_address(host)
        if is_private_or_reserved_ip(host):
            return False, f"Blocked private/reserved IP: {host}"
        return True, ""
    except ValueError:
        pass

    # Resolve DNS and verify all returned IPs are public
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip_str = info[4][0]
            if is_private_or_reserved_ip(ip_str):
                return False, f"Hostname resolves to private/reserved IP: {ip_str}"
    except socket.gaierror:
        # Allow DNS failure to be handled by the HTTP client's normal error path
        return True, ""

    return True, ""


def sanitize_spreadsheet_cell(val: object) -> str:
    """Prevent CSV/Excel formula injection by prefixing leading =, +, -, @ with a single quote."""
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@"):
        return "'" + s
    return s
