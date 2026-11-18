"""_keys.py — пара ключей устройства без `awg genkey`: Curve25519 (та же математика, что у WireGuard;
открытый ключ из закрытого — умножение базовой точки с тем же прижатием), base64, как в конфигах.
Общий ключ (PSK) у пира — ключ интерфейса: его даёт порт `Peering.psk`."""
from __future__ import annotations

import base64

from nacl.public import PrivateKey

from awgbot.proto.types import WgKey, WgPriv


def keypair() -> tuple[WgPriv, WgKey]:
    """(закрытый, открытый)."""
    key = PrivateKey.generate()
    return (WgPriv(base64.b64encode(bytes(key)).decode()),
            WgKey(base64.b64encode(bytes(key.public_key)).decode()))


__all__ = ["keypair"]
