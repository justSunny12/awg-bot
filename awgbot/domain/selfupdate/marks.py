"""Прежний путь меток установки — тот же модуль, что `awgbot/agent/updates/self/marks.py`,
а не копия: импорт отсюда отдаёт его, и подмены атрибутов модуля (`_alive_done`,
`_commit_now`, `revert_check`, `install_busy`, `guard_minutes`, `mark_alive`)
доходят до тела.

Здесь — то, чего модулю агента иметь нельзя: файлы каталога данных, настройки
установки, часы показа и служба хоста прежнего слоя. Порт ставится модулю при
импорте; каждая операция берёт модуль прежнего слоя в момент вызова, как прежние
функции, — подмены `config.DB_PATH`, `settings`, `timeutil.now`, `jsonfile.write`
в тестах доходят до тела.
"""
from __future__ import annotations

import os
import sys
from typing import Any

from awgbot.agent.updates.self import _markhost
from awgbot.agent.updates.self import marks as _same


class _Files:
    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def read_text(self, path: str) -> str:
        with open(path, encoding="utf-8") as f:
            return f.read()

    def read_dict(self, path: str) -> dict:
        from awgbot.util import jsonfile
        return jsonfile.read_dict(path)

    def load(self, path: str) -> Any:
        from awgbot.util import jsonfile
        return jsonfile.load(path)

    def write_json(self, path: str, value: dict) -> None:
        from awgbot.util import jsonfile
        jsonfile.write(path, value)

    def write_atomic(self, path: str, text: str) -> None:
        from awgbot.util import fsatomic
        fsatomic.write_atomic(path, text)

    def remove(self, path: str) -> None:
        os.remove(path)

    def signal0(self, pid: int) -> None:
        os.kill(pid, 0)


class _Conf:
    def db_path(self) -> str:
        from awgbot.common import config
        return str(config.DB_PATH)

    def installed(self) -> str:
        from awgbot.common import config
        return config.INSTALLED_VERSION

    def setting(self, key: str) -> Any:
        from awgbot.common import settings
        return settings.get(key)

    def now_iso(self) -> str:
        from awgbot.util import timeutil
        return timeutil.now_iso()


class _Core:
    """Служба хоста — прежними именами установки (`domain/updinstall`): отказ — `UpdateError` его словами."""

    def alive(self) -> None:
        from awgbot.domain import updinstall
        updinstall.alive()

    def revert_ready(self) -> bool:
        from awgbot.domain import updinstall
        return updinstall.revert_ready()


_markhost.wire(_markhost.Host(files=_Files(), conf=_Conf(), core=_Core()))
sys.modules[__name__] = _same
