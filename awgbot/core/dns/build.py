"""build.py — сборка модуля dns: перехват DNS пользователей, резолверы пользователей и
администратора, записи резолвера администратора, вопросы своему резолверу, обзор mDNS.

Что сборка берёт из `Base`: хост, хранилище принятых образов (`dns.records`), реестр
заданий (резолвер пользователей — заданием `usersdns`), пути (`paths.scripts` — скрипты
резолверов и генератор обвязки; `paths.state` — каталог состояния: отметка хода
постановки записей; служба резолвера пользователей — константа `_res.USERS_UNIT`). Шаги жизни:
`settle` — таблица перехвата, если ей положено стоять, а её нет (генератор идёт до
минуты — после открытия сокета); `check` — то же тактом и возврат файла записей.
Установка резолвера администратора и постановка его записей идут под одним замком;
ожидание замка — в множителе сроков `base.scale`.
"""
from __future__ import annotations

from awgbot.core.dns import api
from awgbot.core.dns._res import RECORDS_DIR, RECORDS_MARK, USERS_UNIT
from awgbot.core.dns.ops import Dns, Values
from awgbot.core.dns.records import Records
from awgbot.core.dns.setup import Setup
from awgbot.core.dns.state import Resolvers
from awgbot.core.os.base import Base, Built
from awgbot.core.os.gate import Gate


def build(base: Base, *, values: Values | None = None) -> Built:
    """`values` — принятые значения обвязки хоста (их держит `route`; отдаёт сборка службы хоста)."""
    p = base.paths
    mark = None if p.state is None else f"{str(p.state).rstrip('/')}/{RECORDS_MARK}"
    admin = Gate("dns.admin")                    # ожидание называет каждый ход сам (`within`)
    dns = Dns(base.host, setup=Setup(base.host, base.jobs, p.scripts, admin_lock=admin, scale=base.scale),
              records=Records(base.host, base.desired, mark=mark, lock=admin, scale=base.scale),
              resolvers=Resolvers(base.host, users_unit=USERS_UNIT), values=values)
    return Built("dns", api.Api, dns, settle=dns.settle, check=dns.check, staged=base.dirs(RECORDS_DIR, p.state),
                 served=api.SERVED)
