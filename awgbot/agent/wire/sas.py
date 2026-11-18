"""sas.py — код подтверждения сопряжения (SAS) и ключ сопряжения: подключение шлюза командой и сопряжение
серверов пары (свои домены — тот же вход даёт другой код).

Обе стороны держат эфемерную пару X25519 только в памяти процесса и обмениваются открытыми ключами внутри
линка на ключах токена (`hello{eph}` и `join_eph{eph}` канала шлюза; слова пары — `wire/pair`). Общий
секрет K = X25519(свой закрытый, чужой открытый):

    SAS = BLAKE2b(тег кода ‖ id ‖ слот? ‖ eph шлюза ‖ eph сервера ‖ K)[:30 бит]
    Kp  = BLAKE2b(тег ключа ‖ id ‖ K)            — ключ SecretBox сопряжения

Код — 6 знаков Crockford base32, показ «K7F-2QX». Ввод прощает руки: регистр, пробелы, дефисы, точки,
подчёркивания не важны, O → 0, I/L → 1; не 6 знаков алфавита — `None` (это не попытка). Сравнение — за
постоянное время. Домены не меняются с 4.2.0.
"""
from __future__ import annotations

from typing import Final, Literal

ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
LENGTH: Final = 6
JOIN_SAS_TAG: Final = b"awgbot-join-sas-v1"       # подключение шлюза
JOIN_KEY_TAG: Final = b"awgbot-join-key-v1"
PAIR_SAS_TAG: Final = b"awgbot-pair-sas-v1"       # сопряжение серверов пары
PAIR_KEY_TAG: Final = b"awgbot-pair-key-v1"

Json = None | bool | int | str | list["Json"] | dict[str, "Json"]
SealWhy = Literal["key", "form"]                  # чужой ключ или порча / расшифровалось, но не словарь


class SealError(ValueError):
    """Ящик не открылся: `why` — код."""

    def __init__(self, why: SealWhy) -> None:
        super().__init__(why)
        self.why: SealWhy = why


def new_pair() -> tuple[bytes, bytes]:
    """Эфемерная пара (закрытый, открытый) — 32 байта каждый."""
    ...


def shared(priv: bytes, peer_pub: bytes) -> bytes:
    """K = X25519(свой закрытый, чужой открытый); ключ не 32 байта — `ValueError`."""
    ...


def code(join_id: str, slot: int | None, gw_eph: bytes, srv_eph: bytes, k: bytes, tag: bytes = JOIN_SAS_TAG) -> str:
    """Код подтверждения: 30 бит → 6 знаков алфавита. `slot` `None` — без байта слота (пара серверов)."""
    ...


def pair_key(join_id: str, k: bytes, tag: bytes = JOIN_KEY_TAG) -> bytes:
    """Kp — ключ ящика сопряжения (32 байта)."""
    ...


def show(c: str) -> str:
    """«K7F2QX» → «K7F-2QX»."""
    ...


def normalize(text: str) -> str | None:
    """Ввод человека → 6 знаков алфавита; не тот формат — `None`."""
    ...


def same(a: str, b: str) -> bool:
    """Сравнение кодов за постоянное время."""
    ...


def seal(key: bytes, data: dict[str, Json]) -> str:
    """Секреты после кода — под SecretBox(Kp), hex-строкой (поле `box` слов `join_ok`, `link_next`)."""
    ...


def unseal(key: bytes, blob: str) -> dict[str, Json]:
    """Открыть ящик; чужой ключ или порча — `SealError("key")`, не словарь — `SealError("form")`."""
    ...
