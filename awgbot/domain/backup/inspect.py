"""
inspect.py — часть пакета backup (см. __init__): разбор копии, присланной в
чат, и план восстановления для вопроса — прежние имена над модулем копий агента
(`agent/backups/_inspect.py`; там же — что принимается и почему).
"""
from __future__ import annotations

from awgbot.agent.backups import _inspect
from awgbot.agent.backups._inspect import NOT_BACKUP, OPEN_REFUSAL, RANDOM_KEY, SUFFIXES, TERMINAL, TOO_BIG

__all__ = ["BackupInspectMixin", "recognize", "NOT_BACKUP", "OPEN_REFUSAL", "RANDOM_KEY", "SUFFIXES", "TERMINAL",
           "TOO_BIG"]


def recognize(name: str, blob: bytes | None = None) -> str:
    """Чей это бэкап: "main" | "gw" | "any" (шифрованный, роль внутри) | ""
    — не бэкап. По имени или, когда содержимое есть, по нему."""
    from awgbot.domain.backup import meta
    from awgbot.util import secrets_util
    return _inspect.recognize(name, blob, magic=secrets_util.MAGIC, read_label=meta.read)


class BackupInspectMixin:
    def inspect_backup(self, blob: bytes, filename: str = "") -> dict:
        """Расшифровать, прочитать метку, проверить сторожа и построить план.
        {ok, created_at, plan (dict), error}."""
        return self.agent.backups._inspect_dict(blob, filename)
