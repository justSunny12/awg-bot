"""
chankeys.py — ключ из закрытого ключа (или PSK) линка и ключи подписи каналов
пары серверов и гостевого канала резерва; обе роли.

derive_key выводит 32-байтовый ключ из ТЕКУЩЕГО закрытого ключа линка: его
знают обе стороны и он никогда не ездил через чат. На нём стоят ключ канала
шлюза (`util/gwlink.channel_key`), подписи заявок (`util/gwsign`) и ключи
каналов ниже; строка персонализации — прежняя, иначе ключи разошлись бы с уже
выданными. Примитив — libsodium (PyNaCl): BLAKE2b как KDF.

В ядре агента, а не в common: нужен PyNaCl, а в common сторонних пакетов нет.
Прежние имена — реэкспорт тех же объектов: `awgbot.util.bundlecrypt.derive_key`,
`awgbot.util.pairproto.pair_key` и `guest_key`.
"""
from __future__ import annotations

import base64
import hashlib

_PERSON = b"awg-gw-bundle-v1"
_PAIR_TAG = b"awgbot-pair-v1"
_GUEST_TAG = b"awgbot-rsvlink-v1"


def derive_key(privkey_b64: str) -> bytes:
    """32-байтовый ключ из приватного ключа линка (base64 из conf)."""
    from nacl.hash import blake2b
    from nacl.encoding import RawEncoder
    raw = base64.b64decode(privkey_b64.strip())
    if len(raw) != 32:
        raise ValueError("приватный ключ линка должен быть 32 байта")
    return blake2b(raw, digest_size=32, person=_PERSON, encoder=RawEncoder)


def pair_key(pair_privkey_b64: str) -> bytes:
    """Ключ подписи канала пары (HMAC) — из общего секрета линка пары: PSK после
    сопряжения, закрытый ключ стороны принявшего — до него (он в приглашении и у
    пригласившего). Ключ у обеих сторон один и тот же (runtime/pairlink/common)."""
    return hashlib.sha256(_PAIR_TAG + derive_key(pair_privkey_b64)).digest()


def guest_key(link_psk_b64: str) -> bytes:
    """Ключ подписи гостевого канала — из PSK постоянного линка шлюза к резерву."""
    return hashlib.sha256(_GUEST_TAG + derive_key(link_psk_b64)).digest()
