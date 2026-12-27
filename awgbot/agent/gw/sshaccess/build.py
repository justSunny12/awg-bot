"""build.py — сборка модуля gw.sshaccess: SSH-доступ шлюза. Отдаёт кортеж из трёх собранных — свой договор и два
общих договора сервера, которые модуль исполняет на шлюзе:

    built = gwsshaccess_build.build(base, host=gwsshaccess_core.Core(host), gwhost=gw_host.api,
                                    names=gwsshaccess_names.Dns())
    # built == (Built «gw.sshaccess», Built «sshaccess», Built «firewall») — в этом порядке

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста: `host.sshd_listening`, `sshd_owner`,
  `omv_firewall_rules`, `port_busy`, запуск `sshd_port_put`, ожидание задания до `core.host.model.PORT_PUT_S` и
  `port_put_result`, `job.running`, `fw_rivals`; `fw.gw_local`, `gw_local_put`, `gw_set_put`; у `Core` есть `monotonic` — часы
  срока ожидания задания; тестам — по протоколу `_host.Host`);
- `gwhost` — договор `gw.host`: `env()` (адреса администратора из документа, подсети других шлюзов, подсеть
  пользователей сервера), `link()` (свой адрес линка — его /30 входит в подсети туннеля), `link_peer()` (хост
  сервера: адрес второй стороны в ядре; секретный конфиг линка модуль не читает), `plumbing()`
  (`link_host` — запасной хост сервера: хост `Endpoint` стоящего конфига линка по последнему обходу, `None` — не
  прочитан, набор `server4` не трогается;
  `installed` — без юнита такт ничего не пишет; `lan_nets`, `lan_nets6` — подсети локальной сети для наборов
  `lan4`, `lan6` и для `always()`:
  `follow` монитор зовёт сразу после `gw.host.observed`, поля — того же такта; `lan_nets` не узнать — `always()`
  отказывает общей формой службы хоста с операцией `route.link_routes`), `table()` — таблица обвязки живьём, когда
  её нет в памяти такта, `reassert(why, throttled)` — единственный
  путь к перевыставлению обвязки;
- `names` — порт сети: разрешение имён списка входа и хоста сервера (`names.Dns()` — каждое имя своим потоком, не
  дольше `model.RESOLVE_S`; тестам — по протоколу `common/names.Names`: `resolve(name) -> list[str]`, DNS не ответил —
  `OSError`). Память ответов (`common/names.TTL`, 15 мин)
  и «DNS молчит — прежний ответ» — у модуля;
- `monotonic` — монотонные часы памяти ответов, памяти владельца конфига (`model.OWNER_CACHE_S`) и повтора
  перевыставления, пока таблица не на порту sshd (`follow.RETRY_S`, 10 мин).

Свой такт — `gw.sshaccess.change` (`OnStart` и побудка приёма смены порта: доводит запись до одного исхода, в том
числе после перезапуска агента; ждёт задание без замка модуля, судит под ним — замок берёт без ожидания, занят —
ход позже). Задач и шагов старта нет. `follow` — шаг такта монитора (`gw.mon` зовёт его до сбора проверок и
отдаёт таблицу, снятую своим обходом, — второго чтения нет; вид обвязки по ней модуль помнит в памяти процесса:
`new` — есть цепочка `ssh_in`, `old` — таблица без неё, `none` — таблицы нет; по нему `always().plumbing` и включение
фильтра; до первого такта или при непрочитанной таблице — одно живое чтение `gw.host.table()` с запоминанием до
следующего такта; не прочиталась и им — «не узнать»: отказ общей формы службы хоста с операцией `fw.gw_table`, а не
`old_plumbing` или `no_plumbing`); `forget_static` —
«Статус» монитора сбрасывает память владельца конфига sshd. Логическое имя «уже сказано» —
`gw.sshaccess.port_told`; ключи состояния — `st_gw_sshaccess` (`port_seen`, `port_change`). Все записи файла и
таблицы — под одним замком модуля: такты и действия из чата и терминала друг друга не обгоняют.

Исход смены порта — событие `evt_gateway_ssh_port_change`: `failed` несёт `reason` (`sshaccess.model.PutHow` по
причине исполнителя задания; снято по сроку — `slow`; причина без своего слова — `program`; итог не узнан, а sshd на
прежнем — `interrupted`) и `os` — файл, на котором задание остановилось, и хвост вывода одной строкой.

Отказы сверх названных в договорах: перевыставление обвязки при смене порта, включении и выключении фильтра и
`ssh_port_put` не прошло — файл возвращён (кроме срока у фильтра: `failed{why: timeout, on}`), отказ общей формы
службы хоста с операцией `link.gw_reassert` (`code` — `failed` либо `timeout`, `why` — код причины обвязки);
обвязка занята — отказ `busy` `gw.host` как есть. `firewall.allow_add`/`allow_remove`/`gw.sshaccess.saved_put` —
запись не по форме: `failed{why: entry, entry, shape}` у списка и `invalid{field, path, why: shape}` у копии (`field` — поле `Saved`, `path` — место значения в нём).
"""
from __future__ import annotations

import time
from typing import Callable, Final

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.sshaccess._host import Host
from awgbot.agent.gw.sshaccess.api import Api
from awgbot.agent.gw.sshaccess.change import JOB as CHANGE_JOB
from awgbot.agent.gw.sshaccess.change import Change
from awgbot.agent.gw.sshaccess.ctx import Ctx
from awgbot.agent.gw.sshaccess.entry import Entry
from awgbot.agent.gw.sshaccess.events import ONCE
from awgbot.agent.gw.sshaccess.ops import GwSsh
from awgbot.agent.gw.sshaccess.port import PortOps
from awgbot.agent.gw.sshaccess.store import MODULE, Store
from awgbot.agent.kernel.sched import Job, OnStart
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.common.names import Names, Remembered

NAME: Final = MODULE
SSHACCESS: Final = "sshaccess"
FIREWALL: Final = "firewall"


def build(base: Base, *, host: Host, gwhost: gwhost_api.Api, names: Names,
          monotonic: Callable[[], float] = time.monotonic
          ) -> tuple[Built[Api], Built[sshaccess_api.Api], Built[firewall_api.Inbound]]:
    ctx = Ctx(host=host, gwhost=gwhost, store=Store(base.kernel, clock=base.clock, strict=base.strict),
              events=base.events, names=Remembered(names, monotonic=monotonic), monotonic=monotonic)
    change = Change(ctx, timer=base.timer, clock=base.clock)
    return (Built[Api](NAME, Api, GwSsh(ctx), once=ONCE,
                       jobs=(Job(CHANGE_JOB, OnStart(), change.tick, late="run", acts="host"),)),
            Built[sshaccess_api.Api](SSHACCESS, sshaccess_api.Api, PortOps(ctx, change)),
            Built[firewall_api.Inbound](FIREWALL, firewall_api.Inbound, Entry(ctx)))


__all__ = ["CHANGE_JOB", "FIREWALL", "NAME", "SSHACCESS", "build"]
