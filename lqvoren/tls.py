"""HTTPS through Windows' own certificate verification.

Python's ssl module only sees the root certificates already in the local Windows store; Windows itself fetches
missing roots when it verifies (GitHub's Sectigo E46 root was missing on this machine, so plain urllib failed while curl
worked). `truststore` makes Python verify through the operating system instead. Verification is never turned off.
"""
from __future__ import annotations

import ssl
import urllib.request


def _context() -> tuple[ssl.SSLContext, str]:
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT), "truststore"
    except ImportError:
        pass
    try:                                    # pip bundles it (pip >= 24.2)
        from pip._vendor import truststore as pip_truststore
        return pip_truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT), "truststore (pip)"
    except Exception:                       # noqa: BLE001
        pass
    return ssl.create_default_context(), "python ssl"


CONTEXT, SOURCE = _context()


def urlopen(req, timeout: float = 30):
    return urllib.request.urlopen(req, timeout=timeout, context=CONTEXT)


def read_capped(resp, limit: int) -> bytes:
    """A response body, refusing one larger than `limit` bytes (a broken or hostile server must not fill the memory)."""
    data = resp.read(limit + 1)
    if len(data) > limit:
        raise OSError(f"The server's answer is larger than {limit >> 20} MiB; refused")
    return data
