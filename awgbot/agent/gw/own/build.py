"""build.py — сборка модуля gw.own: свои списки шлюза, общие для всех шлюзов сервера.

    own = gwown_build.build(base, host=gwown_core.Core(host), gwhost=gw_host.api, channel=gw_channel.api)
    parts — (…, gwown_serves.Part(own.api), …)              # порт `gw.channel.Part`, в порядке слоёв

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста: `lan.domain_edit` с ожиданием задания до
  `core.lan.model.DOMAIN_S` и `lan.domain_result`, `lan.domain_list`, `lan.domain_sync` (до `DOMAIN_S`),
  `lan.domain_fill` (до `FILL_S`), `lan.domain_print` (отпечаток и признаки наличия файлов), `lan.lists_state`
  (счётчики своих списков, умеет ли помощник полный список); у `Core` есть `monotonic` — часы срока ожидания задания; тестам — по протоколу
  `_host.Host`);
- `gwhost` — договор `gw.host`: `env().lan_mode` (без VPN-транзита синхронизации нет), `reassert("own_lists",
  throttled=True)` — помощник старого образца;
- `channel` — договор `gw.channel`: `state().online`, `server().standby` (сервер сказал, что других шлюзов нет, —
  хвоста итога правки нет), `send` (`own_ev`, `own_ack`), `retry_note("own", broken)` после каждого применения
  канона (поломка записи входного файла помощнику — её код; файлов своих списков нет — `no_helper`; служба хоста
  не ответила на чтение юнита обвязки или помощника — `io`, повтор по сроку; прочее и успех — пусто),
  `retry_due("own")` шагом после такта (при `no_helper` — только когда файлы легли); просьба прислать канон снова —
  `own_ev` без правок.

Модуль объявляет ядру долгую задачу `gw.own.fill` (догрузка адресов новых доменов «в туннель», задания по одному);
своих тактов нет — состояние и проверка идут шагом такта монитора (`observe`), сверка файлов, отправка правок,
отложенный канон и повторы — шагом после такта монитора (`tick`). Ключи состояния — `st_gw_own`
(`base`, `pending`, `files_print`, `error`, `rejected`, `deferred`, `seen`). Метка запуска для номеров своих правок —
одна на процесс (память сборки). Порт `gw.channel.Part` исполняет `serves.Part` — строится только над `Api` этой
сборки. Файлов своих списков «нет» — когда VPN-транзит выключен по юниту обвязки или службы хоста говорит, что нет
хотя бы одного из двух файлов (`lan.domain_print`: признаки `vpn`, `ru`): отсутствие файла удалением не считается.
"""
from __future__ import annotations

import threading
from functools import partial
from typing import Final

from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.own import fill
from awgbot.agent.gw.own._host import Host
from awgbot.agent.gw.own.api import Api
from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.gw.own.ops import OwnLists
from awgbot.agent.gw.own.store import MODULE, Store
from awgbot.agent.kernel.sched import Task
from awgbot.agent.kernel.wiring import Base, Built

NAME: Final = MODULE
FILL_TASK: Final = "gw.own.fill"


def build(base: Base, *, host: Host, gwhost: gwhost_api.Api, channel: channel_api.Api) -> Built[Api]:
    ctx = Ctx(host=host, gwhost=gwhost, channel=channel,
              store=Store(base.kernel, clock=base.clock, strict=base.strict), clock=base.clock)

    def run_fill(stop: threading.Event) -> None:
        fill.run(ctx, stop)

    return Built[Api](NAME, Api, OwnLists(ctx), tasks=(Task(FILL_TASK, run_fill, wake=partial(fill.poke, ctx)),))


__all__ = ["FILL_TASK", "NAME", "build"]
