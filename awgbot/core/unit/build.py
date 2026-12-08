"""build.py — сборка модуля unit: юниты из перечня договора и адаптер части бота.

Что сборка берёт из `Base`: хост (`systemctl`, файлы), `paths.core_conf` — каталог настроек
службы хоста (root, 0700), где лежит файл окружения юнита части бота (адаптер), и множитель
сроков `scale` (ожидание замка адаптера). Шагов жизни нет."""
from __future__ import annotations

from awgbot.core.os.base import Base, Built
from awgbot.core.unit import api
from awgbot.core.unit.ops import Units


def build(base: Base) -> Built:
    return Built("unit", api.Api, Units(base.host, core_conf=base.paths.core_conf, scale=base.scale),
                 staged=base.dirs(base.paths.core_conf), served=api.SERVED)
