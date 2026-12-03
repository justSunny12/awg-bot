"""build.py — сборка модуля fw: таблица файервола хоста, блокировки адресов, учёт РФ-трафика,
таблицы и локальные настройки шлюза.

Что сборка берёт из `Base`: хост, хранилище принятых образов (`fw.drop`, `fw.host`),
каталог состояния (`paths.state`: в его `desired/` — образы принятых). Шаги жизни:
`restore` — принятые блокировки и таблица хоста в ядро, `check` — сверка ядра и файла
загрузки с принятым.
"""
from __future__ import annotations

import posixpath

from awgbot.core.fw import api
from awgbot.core.fw._res import GW_LOCAL, MAIN_CONF, RULES_DIR
from awgbot.core.fw.host.guard import RESOURCE
from awgbot.core.fw.ops import Fw
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    state = None if base.paths.state is None else str(base.paths.state).rstrip("/")
    # образы службы хоста — в `desired/` её каталога состояния
    images = None if state is None else f"{state}/desired"
    fw = Fw(base.host, base.desired, image_path=f"{images}/{RESOURCE}.json" if images is not None else RESOURCE)
    staged = base.dirs(RULES_DIR, posixpath.dirname(MAIN_CONF), posixpath.dirname(GW_LOCAL))
    return Built("fw", api.Api, fw, restore=fw.restore, check=fw.check, staged=staged)
