"""sign.py — токен пометки `GW1:`: шлюз просит сервер признать своё устройство шлюзом (слово `claim`).

Формат строкой: `GW1:<base64url(JSON)>.<base64url(HMAC-SHA256[:20])>`,
JSON: `{"act": "claim", "pub": <ключ аплинка>, "ts": <unix>, "nonce": <hex 8 байт>, "host": <имя машины>}`.
Ключ HMAC — `wire.keys.derive_key` от закрытого ключа линка (свой домен — не ключ канала: пересланный `claim`
не скормить каналу, слово канала — не выдать за `claim`). Подпись покрывает всё тело; лишние поля проверке не
мешают, читаются только нужные. Повтор нонса отсекает сервер (`slots`, ключ `gw_claim_nonces`) — не здесь.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass
from typing import Final, Literal

from awgbot.agent.wire.envelope import b64u, unb64u
from awgbot.agent.wire.keys import derive_key

PREFIX: Final = "GW1:"
MAX_AGE_SECONDS: Final = 7 * 24 * 3600          # токен старше — просрочен
FUTURE_SECONDS: Final = 3600                     # токен из будущего дальше часа — просрочен
HOST_MAX: Final = 64
_TOKEN_RE: Final = re.compile(r"GW1:([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]+)")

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


def sign(link_privkey_b64: str, pub: str, host: str = "", *, now: float) -> str:
    """Токен пометки на стороне шлюза (`act` — всегда `claim`); `now` — время шлюза в секундах unix (часы читает
    вызывающий), в теле — целым."""
    body = {"act": "claim", "pub": pub, "ts": int(now), "nonce": os.urandom(8).hex(), "host": host[:HOST_MAX]}
    payload = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode()
    mac = hmac.new(_key(link_privkey_b64), payload, hashlib.sha256).digest()[:20]
    return PREFIX + b64u(payload) + "." + b64u(mac)


def verify(link_privkey_b64: str, token: str, now: float) -> Claim:
    """Разобрать и проверить токен; отказ — `SignError` с кодом."""
    m = _TOKEN_RE.search(token or "")
    if not m:
        raise SignError("absent")
    try:
        payload = unb64u(m.group(1))
        mac = unb64u(m.group(2))
    except (ValueError, TypeError) as e:
        raise SignError("damaged") from e
    want = hmac.new(_key(link_privkey_b64), payload, hashlib.sha256).digest()[:20]
    if not hmac.compare_digest(mac, want):
        raise SignError("signature")
    try:
        data = json.loads(payload.decode())
    except (ValueError, UnicodeDecodeError) as e:
        raise SignError("damaged") from e
    if not isinstance(data, dict):
        raise SignError("damaged")
    pub, nonce = data.get("pub"), data.get("nonce")
    if data.get("act") != "claim" or not pub or not nonce or not isinstance(pub, str) or not isinstance(nonce, str):
        raise SignError("incomplete")
    try:
        ts = int(data.get("ts") or 0)
    except (TypeError, ValueError, OverflowError) as e:
        raise SignError("damaged") from e
    if not now - MAX_AGE_SECONDS <= ts <= now + FUTURE_SECONDS:
        raise SignError("stale")
    host = data.get("host")
    return Claim(pub=pub, ts=ts, nonce=nonce, host=host[:HOST_MAX] if isinstance(host, str) else "")


def _key(link_privkey_b64: str) -> bytes:
    """Свой домен поверх ключа линка: не ключ канала (`envelope.channel_key`)."""
    return hashlib.sha256(b"awgbot-gwsign-v1" + derive_key(link_privkey_b64)).digest()
