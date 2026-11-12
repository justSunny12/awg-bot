"""
_crypto.py — копии (см. __init__): секрет шифрования копий.

Только парольная фраза, и только через чат: админ придумывает её сам и держит
вне хоста; бот принимает сообщением, удаляет его и никогда не показывает фразу
обратно — иначе она легла бы в тот же канал, куда приезжают копии, и
шифрование потеряло бы смысл. Хранение — в БД, как креды почты: на живом
хосте фраза защищена теми же правами, что и сама БД, а внутри копии она
зашифрована сама собой.

restore_backup.py на другом хосте снимает шифрование той же фразой.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from awgbot.agent.backups.ops import Backups


class BackupKeyMissing(RuntimeError):
    """Ключевая фраза не задана: открытых копий нет, копия не снимается."""


MIN_PASSPHRASE_LEN = 8
PASSPHRASE_KEY = "backup_passphrase"


def enc_kwargs(m: Backups) -> dict[str, Any] | None:
    """kwargs для шифрования или None — фраза не задана. Только фраза: случайный
    ключ прежней схемы шифрованием не считается, копии того режима и так ниже
    версии совместимости."""
    phrase = m.store.get(PASSPHRASE_KEY) or ""
    return {"passphrase": phrase} if phrase else None


def encryption_enabled(m: Backups) -> bool:
    return enc_kwargs(m) is not None


def encryption_mode(m: Backups) -> str:
    """"passphrase" | "" — для экрана."""
    return "passphrase" if m.store.get(PASSPHRASE_KEY) else ""


def phrase_set(m: Backups, phrase: str) -> None:
    phrase = (phrase or "").strip()
    if len(phrase) < MIN_PASSPHRASE_LEN:
        raise ValueError(f"ключевая фраза короче {MIN_PASSPHRASE_LEN} символов")
    m.store.put(PASSPHRASE_KEY, phrase)
