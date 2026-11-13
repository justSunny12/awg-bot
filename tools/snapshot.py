#!/usr/bin/env python3
"""
snapshot.py — `awg-bot backup`: бэкап сервера AWG одним шифрованным архивом,
тем же составом, что копия из чата: БД, следы интерфейса бота, conf/*.yaml, env, конфиги
awg-интерфейсов, линки слотов и выданные шлюзовые стороны (root/gw-*.conf),
метка схемы 2 с описью шлюзов. Сборщик один на все случаи: БД снимается через
backup API SQLite — согласованно и на работающем боте (cp терял WAL).

Открытых бэкапов нет: шифрование — ключевой фразой из базы; без неё отказ и
файла нет. Снятый в каталог бэкапов — с ротацией: там последние 5, как у
бота. На шлюзе бэкапов нет вовсе (их настройки — в бэкапе сервера AWG).

Запуск:  python -m tools.snapshot --out /path/to/awg-bot-backup-….tgz.enc
Коды выхода: 0 — снят; 1 — не снят (причина в stderr).
"""
from __future__ import annotations

import argparse
import functools
import os
import sys

from awgbot.common import config
from awgbot.domain.backup.archive import BackupArchiveMixin
from awgbot.domain.backup.crypto import BackupCryptoMixin

NO_PHRASE = ("без ключевой фразы бэкап не сделать: открытых бэкапов нет. Задай фразу в боте "
             "сервера AWG: «💾 Бэкапы» → «🔐 Шифрование»")
ON_GATEWAY = ("на шлюзе бэкапов нет: настройки шлюза — в бэкапе сервера AWG. Новое устройство подключается "
              "командой из бота сервера AWG («🛰 Шлюзы» → «🛰 Подключить шлюз»), остальное довезёт канал "
              "конфигурации")


class _Snapshot(BackupCryptoMixin, BackupArchiveMixin):
    """Ровно то, что нужно сборщику: база (секрет, опись шлюзов) и роль."""

    def __init__(self, db) -> None:
        self.db = db

    @functools.cached_property
    def agent(self):
        """Модуль копий над этой базой — без остальных модулей агента."""
        from awgbot.domain.services import agentports_backups
        return agentports_backups.alone(self)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="бэкап сервера AWG (шифрованный tgz)")
    ap.add_argument("--out", required=True, help="куда положить архив")
    args = ap.parse_args(argv)
    if config.ROLE == "gateway":
        print(ON_GATEWAY, file=sys.stderr)
        return 1
    db = None
    try:
        if not os.path.exists(config.DB_PATH):
            print(NO_PHRASE, file=sys.stderr)
            return 1
        from awgbot.infra.db import Database
        import awgbot.bot.store  # noqa: F401 — хранилище бота рядом с базой: следы интерфейса — в копию, как из чата
        db = Database(config.DB_PATH)
        db.init_schema()              # база прежней схемы — отказ: шаги схемы исполняет только старт службы
        snap = _Snapshot(db)
        kw = snap.backup_enc_kwargs()
        if kw is None:
            print(NO_PHRASE, file=sys.stderr)
            return 1
        raw = snap.build_backup_archive(snap.backup_extra())
        from awgbot.util import secrets_util
        blob = secrets_util.encrypt(raw, **kw)
    except Exception as e:                            # noqa: BLE001
        print(f"бэкап не снялся: {e}", file=sys.stderr)
        return 1
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:                         # noqa: BLE001
                pass
    from awgbot.util import fsatomic
    try:
        fsatomic.write_atomic(args.out, blob, 0o600)   # временный рядом убирается и при сбое
        if os.path.dirname(os.path.abspath(args.out)) == os.path.abspath(str(config.BACKUP_DIR)):
            _Snapshot._rotate_backups()                # в каталоге бэкапов — последние 5, как у бота
    except OSError as e:
        print(f"бэкап не записан: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
