"""wgkeys.py — новые ключи WireGuard: пара ключей и общий ключ (PSK), без `awg genkey`.

Одно место агента, где рождаются ключи: устройства, линки слотов и пары, смена ключей шлюза, зонды кворума —
все берут их здесь. Curve25519 — та же математика, что у WireGuard (открытый ключ из закрытого — умножение
базовой точки с тем же прижатием), запись — base64, как в конфигах. Источник случайности — система.
Ключи каналов, выведенные из ключей линков, — не здесь (`agent/wire/keys.py`): их не генерируют, а выводят.
"""
from __future__ import annotations

import base64
import secrets

from nacl.public import PrivateKey

from awgbot.proto.types import WgKey, WgPriv

KEY_BYTES = 32


def keypair() -> tuple[WgPriv, WgKey]:
    """(закрытый, открытый)."""
    key = PrivateKey.generate()
    return (WgPriv(base64.b64encode(bytes(key)).decode()),
            WgKey(base64.b64encode(bytes(key.public_key)).decode()))


def psk() -> WgPriv:
    """Общий ключ: 32 случайных байта."""
    return WgPriv(base64.b64encode(secrets.token_bytes(KEY_BYTES)).decode())


__all__ = ["KEY_BYTES", "keypair", "psk"]
