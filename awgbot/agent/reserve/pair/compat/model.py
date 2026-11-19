"""model.py — типы совместимости сторон пары (`pair/compat`): сторона, как её видит матрица направлений, сроки
и порядок причин.

Матрица направлений считает правило, а не перечень совместимых выпусков: одинаковые выпуски — оба направления,
разные — «новый принимает старого». Выпуск и линия совместимости второй стороны — из первого слова её сессии
(`hello`/`pair_hello`); остальное — из её последнего `st`. Своя линия — `proto.release.LINE`, свой выпуск —
`proto.release.VERSION`. Прежней формы канала нет: возможностей (`caps`), пола пары и урезанного `st` у сторон нет.
Ответ направления — `res.model.Direction` (причина кодом и её данные).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final

from awgbot.agent.reserve.model import PeerName, Version
from awgbot.agent.reserve.res.model import DirWhy
from awgbot.agent.reserve.zone.model import Shortage
from awgbot.proto.types import Max, Port

ZONE_CACHE_S: Final = 600                # нехватка зоны (план — скрипт службы хоста, память) — не чаще; причина не
                                         # мигает на каждом `st` у порога памяти
# порядок причин направления (первая выполненная — ответ): выпуск не назван раньше всего; другая линия — раньше
# готовности (чинить нужно выпуск, а не тумблер); готовность отдающей, затем принимающей стороны; нехватка зоны
# принимающей; шлюз отдающей; принимающая младше отдающей (по X.Y.Z); поколения AWG; порт AWG занят на обеих;
# данные для переезда устарели
ORDER: Final[tuple[DirWhy, ...]] = ("version_unread", "release", "not_ready", "zone", "no_gateway", "older_reserve",
                                    "awg_gen", "port_clash", "pkg_stale")


@dataclass(frozen=True)
class Side:
    """Сторона пары глазами матрицы. `me` — своя (имена серверов могут совпадать: «здесь» решается признаком, не
    именем); `version`, `line` — выпуск и линия (пусто — вторая сторона ещё не назвала); `ready` — «Готов быть
    резервом»; `gw` — есть шлюз своей линии (`Slot.usable`), который поведёт кворум и линк к зоне второго сервера;
    `gen` — поколение AmneziaWG (0 — не узнать: по нему не судим); `ports` — порты AWG пользователей; `zone` — чего
    не хватает гостевой зоне этой стороны, чтобы принять пользователей второй (`None` — хватает или не узнать)."""
    me: bool
    name: PeerName
    version: Version
    line: Version
    ready: bool
    gw: bool
    gen: Annotated[int, Max(255)]
    ports: Annotated[tuple[Port, ...], Max(4)]
    zone: Shortage | None = None


__all__ = ["ORDER", "Side", "ZONE_CACHE_S"]
