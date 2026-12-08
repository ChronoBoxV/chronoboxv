"""Preserve WeChat uint64 server IDs across SQLite's signed INTEGER boundary.

These helpers normalize database values, not untrusted server acknowledgements.
Protocol adapters must retain their existing strict positive uint64 validation.
"""
from __future__ import annotations

_MASK = (1 << 64) - 1


def server_id_unsigned(value) -> int:
    if type(value) is str:
        if not value or not value.isascii() or not value.isdecimal():
            raise ValueError("Invalid decimal server ID")
        value = int(value)
        if not 0 <= value <= _MASK:
            raise ValueError("Server ID exceeds uint64")
    elif type(value) is not int or not -(1 << 63) <= value <= _MASK:
        raise ValueError("Invalid stored server ID")
    return value & _MASK


def server_id_sqlite(value) -> int:
    value = server_id_unsigned(value)
    return value if value < (1 << 63) else value - (1 << 64)


def server_id_decimal(value) -> str:
    if value is None or value == "":
        return ""
    value = server_id_unsigned(value)
    return str(value) if value else ""
