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

import hashlib
import hmac
import json
from typing import Final, Literal

from nacl import bindings
from nacl.exceptions import CryptoError
from nacl.public import PrivateKey
from nacl.secret import SecretBox

ALPHABET: Final = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
LENGTH: Final = 6
JOIN_SAS_TAG: Final = b"awgbot-join-sas-v1"       # подключение шлюза
JOIN_KEY_TAG: Final = b"awgbot-join-key-v1"
PAIR_SAS_TAG: Final = b"awgbot-pair-sas-v1"       # сопряжение серверов пары
PAIR_KEY_TAG: Final = b"awgbot-pair-key-v1"

Json = None | bool | int | str | list["Json"] | dict[str, "Json"]
SealWhy = Literal["key", "form"]                  # чужой ключ или порча / расшифровалось, но не словарь
_DROP: Final = str.maketrans("", "", " \t-._")
_FIX: Final = str.maketrans({"O": "0", "I": "1", "L": "1"})


class SealError(ValueError):
    """Ящик не открылся: `why` — код."""

    def __init__(self, why: SealWhy) -> None:
        super().__init__(why)
        self.why: SealWhy = why


def new_pair() -> tuple[bytes, bytes]:
    """Эфемерная пара (закрытый, открытый) — 32 байта каждый."""
    k = PrivateKey.generate()
    return bytes(k), bytes(k.public_key)


def shared(priv: bytes, peer_pub: bytes) -> bytes:
    """K = X25519(свой закрытый, чужой открытый); ключ не 32 байта — `ValueError`."""
    if len(priv) != 32 or len(peer_pub) != 32:
        raise ValueError("key")
    return bytes(bindings.crypto_scalarmult(priv, peer_pub))


def code(join_id: str, slot: int | None, gw_eph: bytes, srv_eph: bytes, k: bytes, tag: bytes = JOIN_SAS_TAG) -> str:
    """Код подтверждения: 30 бит → 6 знаков алфавита. `slot` `None` — без байта слота (пара серверов)."""
    slot_b = b"" if slot is None else bytes([int(slot) & 0xFF])
    d = hashlib.blake2b(tag + bytes.fromhex(join_id) + slot_b + gw_eph + srv_eph + k, digest_size=16).digest()
    n = int.from_bytes(d[:4], "big") >> 2           # 30 бит
    out = []
    for _ in range(LENGTH):
        out.append(ALPHABET[n & 31])
        n >>= 5
    return "".join(reversed(out))


def pair_key(join_id: str, k: bytes, tag: bytes = JOIN_KEY_TAG) -> bytes:
    """Kp — ключ ящика сопряжения (32 байта)."""
    return hashlib.blake2b(tag + bytes.fromhex(join_id) + k, digest_size=32).digest()


def show(c: str) -> str:
    """«K7F2QX» → «K7F-2QX»."""
    return f"{c[:3]}-{c[3:]}" if len(c) == LENGTH else c


def normalize(text: str) -> str | None:
    """Ввод человека → 6 знаков алфавита; не тот формат — `None`."""
    s = str(text or "").upper().translate(_DROP).translate(_FIX)
    if len(s) != LENGTH or any(ch not in ALPHABET for ch in s):
        return None
    return s


def same(a: str, b: str) -> bool:
    """Сравнение кодов за постоянное время."""
    return hmac.compare_digest(str(a).encode(), str(b).encode())


def seal(key: bytes, data: dict[str, Json]) -> str:
    """Секреты после кода — под SecretBox(Kp), hex-строкой (поле `box` слов `join_ok`, `link_next`)."""
    return bytes(SecretBox(key).encrypt(json.dumps(data, separators=(",", ":")).encode())).hex()


def unseal(key: bytes, blob: str) -> dict[str, Json]:
    """Открыть ящик; чужой ключ или порча — `SealError("key")`, не словарь — `SealError("form")`."""
    try:
        raw = SecretBox(key).decrypt(bytes.fromhex(str(blob or "")))
    except (CryptoError, ValueError, TypeError) as e:
        raise SealError("key") from e
    try:
        data = json.loads(raw.decode())
    except (ValueError, UnicodeDecodeError) as e:
        raise SealError("form") from e
    if not isinstance(data, dict):
        raise SealError("form")
    return data
