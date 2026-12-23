"""Explicit external origin configuration; never infer authority from proxy headers."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit


def public_origin(value):
    if value is None:
        return None
    if not isinstance(value, str) or not value.isascii() or any(c.isspace() for c in value):
        raise ValueError("Public origin must be an explicit ASCII HTTPS origin")
    try:
        parsed = urlsplit(value)
        port = parsed.port
        hostname = parsed.hostname or ""
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or parsed.netloc.endswith(":")
            or not hostname
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise ValueError
        try:
            address = ipaddress.ip_address(hostname)
            host = f"[{address}]" if address.version == 6 else str(address)
        except ValueError:
            if len(hostname) > 253 or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in hostname.split(".")
            ):
                raise ValueError from None
            host = hostname
    except ValueError:
        raise ValueError(
            "Public origin must be an explicit HTTPS origin without credentials or path"
        ) from None
    return "https://" + host + (f":{port}" if port is not None and port != 443 else "")
