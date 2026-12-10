"""build.py — сборка модуля route: таблица транзита, политика маршрутизации, списки доменов
резолвера, адреса в туннеле, зонды, маршруты шлюза, значения обвязки хоста, развёртывание
обвязки заданием.

Что сборка берёт из `Base`: хост, хранилище принятых образов (`route.table`, `route.policy`,
`route.domains`, `route.lanmap`, `route.host`), реестр заданий (развёртывание — заданием
`routeprov`), пути (`paths.state` — снимок наученных адресов транзита; нет каталога — снимок в
памяти процесса; файл списков и служба резолвера пользователей — константы `_res`;
`paths.scripts` — скрипты развёртывания; `paths.core_conf` — каталог файла окружения юнита
закрепления обвязки; `paths.awg_dir` — каталог конфигов AWG скрипту линка).
Значения обвязки (`hostenv`) сборка службы хоста заводит одни на `route` и `dns`: таблицу
перехвата DNS ставит `dns` по ним же. Шаги жизни: `restore` — принятые таблица, политика и адреса
в туннеле в ядро, наученное — в наборы; `check` — сверка ядра, файла списков и файла окружения
обвязки с принятым, снимок наученного; `stop` — снимок наученного.
"""
from __future__ import annotations

from awgbot.core.os.base import Base, Built
from awgbot.core.route import api
from awgbot.core.route._res import LEARNED, LISTS_CONF, RESOLVER_UNIT
from awgbot.core.route.hostenv import ENV_FILE, HostEnv
from awgbot.core.route.lists import Lists
from awgbot.core.route.ops import Route
from awgbot.core.route.provision import Provision


def hostenv(base: Base) -> HostEnv:
    """Значения обвязки хоста над `base`: образ `route.host` и файл окружения в `paths.core_conf`."""
    return HostEnv(base.host, base.desired, path=f"{str(base.paths.core_conf).rstrip('/')}/{ENV_FILE}")


def build(base: Base, *, values: HostEnv | None = None) -> Built:
    """`values` — значения обвязки, общие с `dns` (нет — свои над `base`)."""
    p = base.paths
    env = values if values is not None else hostenv(base)
    lists = Lists(base.host, base.desired, conf=LISTS_CONF, unit=RESOLVER_UNIT, scale=base.scale)
    learned = None if p.state is None else f"{str(p.state).rstrip('/')}/{LEARNED}"
    route = Route(base.host, base.desired, learned=learned, lists=lists, hostenv=env,
                  provision=Provision(base.host, base.jobs, p.scripts, values=env.env, awg_dir=p.awg_dir))
    # каталог настроек резолвера — общий (там же файлы других программ): уборке — только свой файл списков
    return Built("route", api.Api, route, restore=route.restore, check=route.check, stop=route.stop,
                 staged=base.dirs(p.core_conf, p.state), owned=base.own(LISTS_CONF), served=api.SERVED)
