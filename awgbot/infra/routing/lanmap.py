"""lanmap.py — таблица `inet awg_lan_map`: перевод адресов в туннеле локальных
сетей шлюзов в настоящие и обратно (схема и формулы — util/lanspace).

Таблицу держит исполнитель слоя (`backend.get()`): на хосте — core, которому
уходят записи, пространство и префиксы слотов, а текст таблицы он собирает и
ставит сам (`core/route/lanmap.py` — устройство таблицы и рендер там); у
гостя — сам процесс в сетевом пространстве зоны, тем же рендером. Здесь —
записи для домена, рендер для экранов и тестов и две команды: `put` (образ
целиком; записей нет — таблица снимается) и `present`.

Файла в /etc/nftables.d у таблицы нет: без политики слотов она была бы
половиной механизма — на хосте её ставит старт core вместе с политикой и
возвращает такт; у гостя — сверка домена.
"""
from __future__ import annotations

from typing import Iterable, Sequence

from awgbot.core.route import lanmap as core_lanmap
from awgbot.core.route.lanmap import TABLE, TABLE_FAMILY, TABLE_NAME, zone
from awgbot.core.route.model import LanEntry as Entry

from . import backend, base

LOG_PREFIX = "адреса в туннеле:"   # метка строк журнала, по ней ищет подсказка карточки


def render(entries: Iterable[Entry], space: str, prefixes: dict[int, str]) -> str:
    """Полный текст таблицы тем же рендером, что у core; записей нет — пусто.
    Имя линка не по форме — `RoutingError` (у гостя оно — из базы второй стороны)."""
    try:
        return core_lanmap.render(entries, space, prefixes)
    except ValueError as e:
        raise base.RoutingError(str(e)) from None


def put(entries: Sequence[Entry], space: str, prefixes: dict[int, str]) -> bool:
    """Таблица — по образу целиком: записи, пространство, префиксы слотов.
    True — образ изменился (таблица поставлена заново или снята); тот же —
    хост не трогается. Отказ ядра или значение не по форме — `RoutingError`."""
    return backend.get().lanmap_put(list(entries), space, dict(prefixes))


def present() -> bool:
    """Стоит ли таблица в ядре — по списку таблиц, без её содержимого."""
    return backend.get().lanmap_present()


__all__ = ["TABLE", "TABLE_FAMILY", "TABLE_NAME", "Entry", "zone", "render", "put", "present", "LOG_PREFIX"]
