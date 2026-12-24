"""pubkey.py — открытый ключ интерфейса из закрытого в процессе службы хоста, без запуска `awg pubkey`.

Математика та же, что у `awg pubkey`: X25519 — умножение базовой точки на закрытый ключ с тем же прижатием битов.
Программа на каждый `iface.params` (у шлюза — каждым тактом монитора) — лишний запуск, и закрытый ключ уходил бы во
ввод чужого процесса. Ключ принимается по правилам самой программы (`key_from_base64` и чтение ввода у wireguard-tools):
ввод — ключ и перевод строки, ровно 44 знака base64 с `=` на конце и нулевыми лишними битами последнего знака,
после них — только пробельные; иначе — отказ кодом.
"""
from __future__ import annotations

import base64
import binascii
import re
from typing import Final

from nacl.public import PrivateKey

from awgbot.proto.errors import ApiError
from awgbot.proto.types import WgKey

_LEN: Final = 44                                    # знаков base64 ключа, которые программа читает со ввода
_B64: Final = re.compile(rb"[A-Za-z0-9+/]{43}=")
_SPACE: Final = b" \t\n\v\f\r\0"                    # после ключа программа пропускает пробельные и нули


def pub_of(priv: str) -> WgKey:
    """Открытый ключ к закрытому `priv` (как в конфиге: base64). Не ключ — `failed{why: output, program: awg}`."""
    data = (priv + "\n").encode()
    head, rest = data[:_LEN], data[_LEN:]
    key = _key(head) if not rest.strip(_SPACE) else None
    if key is None:
        raise ApiError("failed", {"why": "output", "program": "awg"})
    return WgKey(base64.b64encode(bytes(PrivateKey(key).public_key)).decode())


def _key(text: bytes) -> bytes | None:
    """32 байта ключа; не base64 ключа или лишние биты последнего знака не нулевые — `None`."""
    if _B64.fullmatch(text) is None:
        return None
    try:
        raw = base64.b64decode(text, validate=True)
    except binascii.Error:
        return None
    return raw if base64.b64encode(raw) == text else None


__all__ = ["pub_of"]
