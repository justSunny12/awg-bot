"""sign.py — токен пометки `GW1:`: шлюз просит сервер признать своё устройство шлюзом (слово `claim`).

Формат строкой: `GW1:<base64url(JSON)>.<base64url(HMAC-SHA256[:20])>`,
JSON: `{"act": "claim", "pub": <ключ аплинка>, "ts": <unix>, "nonce": <hex 8 байт>, "host": <имя машины>}`.
Ключ HMAC — `wire.keys.derive_key` от закрытого ключа линка (свой домен — не ключ канала: пересланный `claim`
не скормить каналу, слово канала — не выдать за `claim`). Подпись покрывает всё тело; лишние поля проверке не
мешают, читаются только нужные. Повтор нонса отсекает сервер (`slots`, ключ `gw_claim_nonces`) — не здесь.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

PREFIX: Final = "GW1:"
MAX_AGE_SECONDS: Final = 7 * 24 * 3600          # токен старше — просрочен
FUTURE_SECONDS: Final = 3600                     # токен из будущего дальше часа — просрочен
HOST_MAX: Final = 64

# absent — в тексте нет токена; damaged — не разбирается; signature — подпись не сходится (не этот шлюз или
# другой ключ линка); incomplete — нет `act=claim`, `pub` или `nonce`; stale — просрочен
SignWhy = Literal["absent", "damaged", "signature", "incomplete", "stale"]


class SignError(ValueError):
    def __init__(self, why: SignWhy) -> None:
        super().__init__(why)
        self.why: SignWhy = why


@dataclass(frozen=True)
class Claim:
    """Проверенный токен пометки."""
    pub: str                                     # открытый ключ аплинка — устройство администратора
    ts: int
    nonce: str
    host: str


def sign(link_privkey_b64: str, pub: str, host: str = "") -> str:
    """Токен пометки на стороне шлюза (`act` — всегда `claim`)."""
    ...


def verify(link_privkey_b64: str, token: str, now: float) -> Claim:
    """Разобрать и проверить токен; отказ — `SignError` с кодом."""
    ...
