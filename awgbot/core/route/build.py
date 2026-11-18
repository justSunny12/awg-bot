"""build.py — сборка модуля route: таблица транзита, политика маршрутизации, списки доменов
резолвера, адреса в туннеле, зонды, маршруты шлюза, развёртывание обвязки заданием.

Что сборка берёт из `Base`: хост, хранилище принятых образов (`route.table`, `route.policy`,
`route.domains`, `route.lanmap`), реестр заданий (развёртывание — заданием `routeprov`),
пути (`paths.state` — снимок наученных адресов транзита; нет каталога или сборка зоны — снимок в
памяти процесса;
`paths.dnsmasq_conf`, `paths.dnsmasq_unit` — файл списков и служба резолвера пользователей;
`paths.dns_reload` — как применяются списки; `paths.scripts` — скрипты развёртывания) и
множитель сроков (`scale`: ожидание факта перезапуска резолвера зоны). Шаги жизни:
`restore` — принятые таблица, политика и адреса в туннеле в ядро, наученное — в наборы;
`check` — сверка ядра и файла списков с принятым, снимок наученного; `stop` — снимок
наученного.

В сборке гостевой зоны (`base.zone`: `dns_reload="watch"`, скриптов нет) списки ждут
отметку перезапуска резолвера зоны в каталоге её состояния (`paths.dns_applied`, без него —
`ValueError` сборки); операции вне перечня `core/guest.py` там не исполняются.
"""
from __future__ import annotations

from awgbot.core.os.base import Base, Built
from awgbot.core.route import api
from awgbot.core.route._res import LEARNED, ZONE_APPLIED
from awgbot.core.route.lists import Lists
from awgbot.core.route.ops import Route
from awgbot.core.route.provision import Provision
from awgbot.core.route.zonelists import ZoneApply


def build(base: Base) -> Built:
    p = base.paths
    zone = None
    if p.dns_reload == "watch":
        if p.dns_applied is None:
            raise ValueError("списки зоны применяются наблюдением за файлом — нужен каталог отметки (dns_applied)")
        zone = ZoneApply(base.host, conf=p.dnsmasq_conf, applied=f"{p.dns_applied.rstrip('/')}/{ZONE_APPLIED}",
                         scale=base.scale)
    lists = Lists(base.host, base.desired, conf=p.dnsmasq_conf, unit=p.dnsmasq_unit, reload=p.dns_reload, zone=zone)
    # у зоны каталог состояния — сам каталог образов: снимку там не место, он держится в памяти процесса
    learned = None if p.state is None or base.zone else f"{str(p.state).rstrip('/')}/{LEARNED}"
    route = Route(base.host, base.desired, learned=learned, lists=lists,
                  provision=Provision(base.host, base.jobs, p.scripts))
    return Built("route", api.Api, route, restore=route.restore, check=route.check, stop=route.stop)
