"""keys.py — ключи каналов, выведенные из ключей линков: у обеих сторон линка они есть, сами ключи по
каналу не ездят.

Ключ канала конфигурации шлюза и подписи токена `GW1` (`gwchan/sign.py`) — из закрытого ключа линка слота
(прежняя строка персонализации BLAKE2b). Строка домена не меняется с 4.2.0 (эталоны провода сверяют).
Генерации пар ключей, PSK и обфускации здесь нет — это не провод (её делают скрипты поставки через службу
хоста и владельцы устройств). Ключ не по форме (не base64 от 32 байт) — `ValueError`.
"""
from __future__ import annotations

import base64
from typing import Final

from nacl.encoding import RawEncoder
from nacl.hash import blake2b
from nacl.public import PrivateKey

KEY_BYTES: Final = 32
PERSON_LINK: Final = b"awg-gw-bundle-v1"         # канал конфигурации шлюза


def derive_key(link_privkey_b64: str) -> bytes:
    """Ключ канала конфигурации и подписи `GW1` из закрытого ключа линка слота (любой из двух сторон —
    у сервера закрытый ключ шлюзовой стороны лежит в её конфиге)."""
    raw = base64.b64decode(str(link_privkey_b64).strip())
    if len(raw) != KEY_BYTES:
        raise ValueError("key")
    return bytes(blake2b(raw, digest_size=KEY_BYTES, person=PERSON_LINK, encoder=RawEncoder))


def read_privkey(conf_lines: object) -> str:
    """`PrivateKey` секции `[Interface]` из строк конфига (`core.link.model.Conf`); нет — пусто."""
    lines = getattr(conf_lines, "lines", None)
    if lines is None:
        return ""
    for line in lines:
        if getattr(line, "section", "") == "Interface" and str(getattr(line, "key", "")).lower() == "privatekey":
            return str(getattr(line, "value", "")).strip()
    return ""


def pubkey_of(priv_b64: str) -> str:
    """Открытый ключ WireGuard из закрытого (X25519): проверка аплинка и смены ключей на обоих концах."""
    raw = base64.b64decode(str(priv_b64 or "").strip(), validate=True)
    if len(raw) != KEY_BYTES:
        raise ValueError("key")
    return base64.b64encode(bytes(PrivateKey(raw).public_key)).decode()
