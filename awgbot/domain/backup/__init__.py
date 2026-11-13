"""
backup/ — резервная копия сервера AWG (у шлюза копий нет — его настройки
лежат в ней же, domain/gwkeep): тела — модулем копий агента (`agent/backups/`),
здесь — прежние имена над ним: секрет шифрования (crypto), состав и сборка
шифрованного архива (archive), разбор присланной в чат копии (inspect),
подготовка и запуск `awg-bot restore` и его маркеры (restore); план
восстановления (plan) и передача копии через шлюз (relay) — тот же модуль, что
у агента. Метка схемы 2 с описью шлюзов и её сторожа (meta) — здесь же, телом;
слияние с текущим и возврата с резерва (его исполняет tools/restore_merge) — модуль
агента (`agent/backups/merge/`), его соседи над прежним слоем — `mergeports`.

Части — миксины сервисного слоя по смыслу; BackupMixin собирает их для
Services. Снимку `awg-bot backup` (tools/snapshot.py) нужны только сборщик и
секрет — он берёт BackupArchiveMixin и BackupCryptoMixin напрямую.
"""
from __future__ import annotations

from .archive import BackupArchiveMixin
from .crypto import BackupCryptoMixin
from .inspect import BackupInspectMixin
from .restore import BackupRestoreMixin


class BackupMixin(BackupCryptoMixin, BackupArchiveMixin, BackupInspectMixin, BackupRestoreMixin):
    """Секрет, сборка, осмотр и восстановление копии — одним миксином."""


__all__ = ["BackupMixin"]
