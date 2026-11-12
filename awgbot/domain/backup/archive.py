"""
archive.py — часть пакета backup (см. __init__): состав копии сервера AWG,
сборка архива и запись шифрованного файла — прежние имена над модулем копий
агента (`agent/backups/_archive.py`; там же — что в копии и почему).

`_strip_foreign_share(con)` — тот же вход, что зовёт откат на прежний выпуск
(`install/lib/prevhost.sh`): вырезка того, что в копию не идёт, на одном
соединении.
"""
from __future__ import annotations

from awgbot.agent.backups import _archive
from awgbot.agent.backups._archive import KEEP_BACKUPS, META_NAME, PARTIAL_MARK
from awgbot.agent.backups.ops import Backups

__all__ = ["BackupArchiveMixin", "_strip_foreign_share"]


def _strip_foreign_share(con) -> None:
    """Вырезка пакета второй стороны, снимков списков, журнала данных и кворума."""
    from awgbot.infra.db import listsnap
    _archive.strip_foreign_share(con, listsnap.PREFIX)


class BackupArchiveMixin:
    META_NAME = META_NAME
    KEEP_BACKUPS = KEEP_BACKUPS
    PARTIAL_MARK = PARTIAL_MARK

    @staticmethod
    def backup_role() -> str:
        """Роль в метке: копии бывают только у сервера AWG."""
        return Backups.role()

    @staticmethod
    def db_snapshot_bytes(path) -> bytes | None:
        """Содержимое БД целиком, включая незачекпоинченный WAL (backup API
        SQLite); нет файла — None."""
        from awgbot.infra.db import listsnap
        return Backups.db_snapshot(path, listsnap.PREFIX)

    def backup_extra(self) -> list[tuple[str, bytes]]:
        """Что кладём в копию сверх БД/conf/env."""
        return self.agent.backups.extra()

    def build_backup_archive(self, extra: list[tuple[str, bytes]] | None = None) -> bytes:
        return self.agent.backups.build_archive(extra)

    def write_backup_archive(self, tag: str, extra: list[tuple[str, bytes]] | None = None) -> list[str]:
        """Собрать архив, зашифровать и положить в BACKUP_DIR; без секрета —
        BackupKeyMissing. Возвращает список из одного пути."""
        return self.agent.backups.write_archive(tag, extra)

    @classmethod
    def _rotate_backups(cls) -> None:
        """В каталоге копий — последние KEEP_BACKUPS снятых ботом."""
        from awgbot.common import config
        from awgbot.domain.services.agentports_backups import Files
        Backups.rotate(Files(), config.BACKUP_DIR)
