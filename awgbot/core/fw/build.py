"""build.py — сборка модуля fw: таблица файервола хоста с пробой, блокировки адресов, учёт
РФ-трафика, таблицы и локальные настройки шлюза.

Что сборка берёт из `Base`: хост, хранилище принятых образов (`fw.drop`, `fw.host`),
каталог состояния (`paths.state`: в нём отметка «шла проба» таблицы хоста), множитель
сроков (`scale`: срок пробы идёт в нём, остаток пробы в `host_state` — в секундах
договора). Шаги жизни: `restore` — принятые блокировки и таблица хоста в ядро (и
возврат принятой после оборванной пробы), `check` — сверка ядра и файла загрузки с
принятым, `stop` — идущая проба кончается возвратом принятой.
"""
from __future__ import annotations

from awgbot.core.fw import api
from awgbot.core.fw._res import TRIAL_MARK
from awgbot.core.fw.host.guard import RESOURCE
from awgbot.core.fw.ops import Fw
from awgbot.core.os.base import Base, Built


def build(base: Base) -> Built:
    state = None if base.paths.state is None else str(base.paths.state).rstrip("/")
    # образы службы хоста — в `desired/` её каталога состояния
    images = None if state is None else f"{state}/desired"
    fw = Fw(base.host, base.desired, mark=None if state is None else f"{state}/{TRIAL_MARK}",
            image_path=f"{images}/{RESOURCE}.json" if images is not None else RESOURCE, scale=base.scale)
    return Built("fw", api.Api, fw, restore=fw.restore, check=fw.check, stop=fw.stop)
