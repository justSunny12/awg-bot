"""wgkeys.py — новые ключи WireGuard: пара ключей и общий ключ (PSK), без `awg genkey`; параметры протокола AmneziaWG
нового интерфейса.

Одно место агента, где рождаются ключи: устройства, линки слотов и пары, смена ключей шлюза, зонды кворума —
все берут их здесь. Curve25519 — та же математика, что у WireGuard (открытый ключ из закрытого — умножение
базовой точки с тем же прижатием), запись — base64, как в конфигах. Источник случайности — система.
Ключи каналов, выведенные из ключей линков, — не здесь (`agent/wire/keys.py`): их не генерируют, а выводят.
"""
from __future__ import annotations

import base64
import secrets
from typing import Callable, Final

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


OBF_KEYS: Final = ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4")


def obfuscation(rand: Callable[[int], int] = secrets.randbelow) -> tuple[tuple[str, str], ...]:
    """Параметры протокола нового интерфейса (`Jc`…`H4` в порядке `OBF_KEYS`, строками, как в конфиге) — так же, как
    их выбирают скрипты поставки: `S1 + 56 ≠ S2` (иначе заголовки двух видов пакетов совпадут по длине), диапазоны
    `H1`…`H4` — в своих четвертях без пересечений. `rand(n)` — число из `[0, n)` (шов случайности для тестов)."""
    def rnd(lo: int, hi: int) -> int:
        return lo + rand(hi - lo + 1)

    def h_range(lo: int, hi: int) -> str:
        start = rnd(lo, hi - 200000)
        return f"{start}-{start + rnd(50000, 150000)}"

    s1, s2 = rnd(15, 150), rnd(15, 150)
    while s1 + 56 == s2:
        s2 = rnd(15, 150)
    values = (str(rnd(3, 10)), str(rnd(8, 15)), str(rnd(40, 70)), str(s1), str(s2), str(rnd(15, 150)),
              str(rnd(15, 150)), h_range(5, 500000000), h_range(500000001, 1000000000),
              h_range(1000000001, 1500000000), h_range(1500000001, 2000000000))
    return tuple(zip(OBF_KEYS, values))


__all__ = ["KEY_BYTES", "OBF_KEYS", "keypair", "obfuscation", "psk"]
