"""
crypto.py — часть пакета backup (см. __init__): секрет шифрования копий —
прежние имена над модулем копий агента (`agent/backups/_crypto.py`; там же —
зачем фраза и почему её не показывают обратно).
"""
from __future__ import annotations

from awgbot.agent.backups._crypto import MIN_PASSPHRASE_LEN, BackupKeyMissing

__all__ = ["BackupCryptoMixin", "BackupKeyMissing", "MIN_PASSPHRASE_LEN"]


class BackupCryptoMixin:
    def backup_enc_kwargs(self) -> dict | None:
        """kwargs для secrets_util.encrypt или None — фраза не задана."""
        return self.agent.backups.enc_kwargs()

    def backup_encryption_enabled(self) -> bool:
        return self.agent.backups.encryption_enabled()

    def backup_encryption_mode(self) -> str:
        """"passphrase" | "" — для экрана."""
        return self.agent.backups.encryption_mode()

    def backup_set_passphrase(self, phrase: str) -> None:
        self.agent.backups._phrase_put(phrase)
