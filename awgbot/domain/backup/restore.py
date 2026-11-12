"""
restore.py — часть пакета backup (см. __init__): копия из чата — на диск
шифрованной, запуск `awg-bot restore` службой хоста и маркер его итога —
прежние имена над модулем копий агента (`agent/backups/_restore.py`; там же —
почему файл вопроса на диске, а не в данных диалога).
"""
from __future__ import annotations

from awgbot.agent.backups import _restore
from awgbot.agent.backups.ops import Backups

__all__ = ["BackupRestoreMixin"]


def _files():
    from awgbot.domain.services.agentports_backups import Files
    return Files()


class BackupRestoreMixin:
    RESTORE_PENDING = _restore.RESTORE_PENDING
    RESTORE_DONE = _restore.RESTORE_DONE
    RESTORE_PLAN = _restore.RESTORE_PLAN
    RESTORE_STASH_DIR = _restore.RESTORE_STASH_DIR
    RESTORE_STASH_TTL = _restore.RESTORE_STASH_TTL
    RESTORE_FAILED = _restore.RESTORE_FAILED
    RESTORE_PRUNE = _restore.RESTORE_PRUNE

    @staticmethod
    def _restore_stash_dir():
        from awgbot.common import config
        return Backups.stash_dir(config.BACKUP_DIR)

    def restore_stash(self, fp: str, blob: bytes, plan: dict | None, created_at: str) -> None:
        """Отложить файл вопроса под отпечатком (0600); прежние вопросы — прочь."""
        self.agent.backups.stash(fp, blob, plan, created_at)

    def restore_stashed(self, fp: str) -> dict | None:
        """Отложенный файл по отпечатку: {blob, plan, created_at}; нет или старше
        часа (тогда он удаляется) — None."""
        return self.agent.backups.stashed(fp)

    def restore_unstash(self, fp: str) -> None:
        self.agent.backups._unstash(fp)

    def prepare_restore(self, blob: bytes, plan: dict | None = None) -> str:
        """Шифрованный файл из чата — на диск, рядом — план из вопроса."""
        return self.agent.backups.prepare_file(blob, plan)

    def prepare_restore_release(self, plan: dict | None) -> str:
        """Версия бэкапа другая — выпуск бэкапа с GitHub до запуска restore:
        путь к архиву; та же версия — пусто. Сеть или sha256 — UpdateError."""
        return self.agent.backups.prepare_release(plan)

    @staticmethod
    def launch_restore(path: str, release: str = "") -> None:
        """awg-bot restore --yes — ВНЕ групп процессов частей, его ставит служба
        хоста; release — выпуск бэкапа, уже скачанный. Отказ — `UpdateError`
        словами."""
        from awgbot.domain.services.agentports_backups import Host
        Backups.launch(Host(), path, release)

    @staticmethod
    def restore_declined(error: BaseException) -> str | None:
        """Слова отказа, если запуск восстановления не принят службой хоста
        (`launch_restore` ответил `UpdateError`: ничего не запущено, сервис
        работает как прежде); иной сбой — `None`: исход неизвестен."""
        from awgbot.infra.updates import UpdateError
        return str(error) if isinstance(error, UpdateError) else None

    @staticmethod
    def restore_done_pending() -> bool:
        """Этот старт — первый после восстановления или после отката прерванного."""
        from awgbot.common import config
        return Backups.done_pending(_files(), config.DATA_DIR)

    @staticmethod
    def pop_restore_failed_info() -> dict:
        """Отказ восстановления из чата: {"failed", "release", "from"}; нет — пусто."""
        from awgbot.common import config
        return Backups.failed_pop(_files(), config.DATA_DIR)

    @staticmethod
    def pop_restore_done() -> dict | None:
        """Маркер завершённого восстановления — прочитать и убрать."""
        from awgbot.common import config
        return Backups.done_pop(_files(), config.DATA_DIR)
