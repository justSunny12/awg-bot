"""build.py — сборка модуля route: таблица транзита, политика маршрутизации, списки доменов
резолвера, адреса в туннеле, зонды, маршруты шлюза, развёртывание обвязки заданием.

Что сборка берёт из `Base`: хост, хранилище принятых образов (`route.table`, `route.policy`,
`route.domains`, `route.lanmap`), реестр заданий (развёртывание — заданием `routeprov`),
пути (`paths.state` — снимок наученных адресов транзита; нет каталога — снимок в памяти процесса;
`paths.dnsmasq_conf`, `paths.dnsmasq_unit` — файл списков и служба резолвера пользователей;
`paths.scripts` — скрипты развёртывания). Шаги жизни:
`restore` — принятые таблица, политика и адреса в туннеле в ядро, наученное — в наборы;
`check` — сверка ядра и файла списков с принятым, снимок наученного; `stop` — снимок
наученного.
"""
from __future__ import annotations

from awgbot.core.os.base import Base, Built
from awgbot.core.route import api
from awgbot.core.route._res import LEARNED
from awgbot.core.route.lists import Lists
from awgbot.core.route.ops import Route
from awgbot.core.route.provision import Provision


def build(base: Base) -> Built:
    p = base.paths
    lists = Lists(base.host, base.desired, conf=p.dnsmasq_conf, unit=p.dnsmasq_unit)
    learned = None if p.state is None else f"{str(p.state).rstrip('/')}/{LEARNED}"
    route = Route(base.host, base.desired, learned=learned, lists=lists,
                  provision=Provision(base.host, base.jobs, p.scripts))
    return Built("route", api.Api, route, restore=route.restore, check=route.check, stop=route.stop)
