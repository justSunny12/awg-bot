"""callers.py — кто на том конце сокета core по юниту systemd его процесса.

Класс клиента core решает сам (`server.classify`): по юниту процесса, а где
юнит класса не решает — по uid. Клиент же должен назваться в привете частью,
которую core его классу разрешает (`server.PARTS`), — иначе отказ `denied`.
Чтобы обе стороны не разошлись, правило «юнит → класс» живёт здесь одно: core
по нему выдаёт класс, клиент (`infra/coreclient.py`) по нему выбирает часть.
Право от этого у клиента не появляется: часть, названная не по классу, — тот
же отказ; класс core считает по юниту, который назвало ядро, а не клиент.

Модуль лёгкий (только стандартная библиотека): его импортирует процесс агента,
которому исполнение core не нужно.
"""
from __future__ import annotations

import os
from typing import Callable, Final, TextIO

# Юниты, чьим процессам на сокете core делать нечего: гостевой экземпляр резерва (бот
# второй стороны в зоне — от своего пользователя, не root) и его резолвер (стартует от root).
# Он обрабатывает данные второй стороны пары и заперт в песочнице без прав на сеть
# хоста; команды core над хостом сняли бы эту границу. Каталог сокета ему закрыт и
# самим юнитом — здесь второй рубеж. Процесс открытия резерва — не чужой: он класс
# `open` с ровно теми командами, которыми поднимают зону (хранилище, клон).
FOREIGN_UNITS: Final = ("awg-bot-guest",)
OPEN_UNITS: Final = ("awg-bot-rsvopen",)      # процесс открытия резерва — класс `open` (по юниту; пользователь — этап 6)

FOREIGN: Final = "-"                           # юнит класса не даёт вовсе (не имя класса core)


def unit_of(pid: int, *, opener: Callable[..., TextIO] = open) -> str | None:
    """Юнит systemd процесса — по его контрольной группе. `None` — узнать негде
    (нет /proc: не Linux); пустая строка — процесс есть, а юнита не видно."""
    try:
        with opener(f"/proc/{pid}/cgroup", encoding="ascii", errors="replace") as src:
            text = src.read()
    except FileNotFoundError:
        return None if not os.path.isdir("/proc/self") else ""
    except OSError:
        return ""
    for line in text.splitlines():
        # Юнит — первое от корня звено пути с именем службы, а не последнее: процесс от root
        # может завести внутри группы своего юнита вложенную и перейти в неё, и последним
        # звеном стало бы имя, которое он выбрал сам.
        for part in line.split(":", 2)[-1].split("/"):
            if part.endswith((".service", ".scope")):
                return part
    return ""


def unit_class(name: str | None) -> str:
    """Что юнит процесса говорит о классе клиента: `FOREIGN` — класса нет вовсе,
    имя класса (`open`) — этот класс, пусто — юнит класса не решает (класс по uid)."""
    if name is None:
        return ""
    if name.startswith(FOREIGN_UNITS):
        return FOREIGN
    if name.startswith(OPEN_UNITS):
        return "open"
    return ""
