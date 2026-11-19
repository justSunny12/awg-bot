"""build.py — сборка модуля gw.reserve (только шлюз).

    reserve = reserve_build.build(base, host=reserve_host.Core(host), gwhost=gwhost.api, channel=channel.api,
                                  telegram=telegram.api)
    …
    channel_parts.put((…, reserve_serves.Part(reserve.api), …))      # порт `gw.channel.Part`, в порядке слоёв

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.Core` над клиентом службы хоста; тестам — по протоколу `_host.Host`):
  `link.gw_rsv_state`, `gw_rsv_transfer`, `gw_rsv_up`, `gw_rsv_put`, `gw_rsv_tg`; `zone.quo_state`, `quo_up`, `quo_down`,
  `quo_wipe` (сторона зондов `gateway`); `net.socket(quo_probe)` и `net.socket(uplink_dns)` — только через `net` ниже;
- `gwhost` — договор `gw.host` (`env`, `uplink` — Endpoint аплинка для панели, `uplink_peer` — рукопожатие аплинка
  живьём для обхода Telegram, `uplink_conf`, `uplink_follow`, `link_peer`, `link_peer_put`); `channel` — договор
  `gw.channel` (`send` — слово `qview` своему серверу); `telegram` — договор `channels.telegram` (`networks().out` —
  сети, куда бот ходит сам: путь наружу, а не источники пересылки; `adapter().connects` — счёт подключений
  интерфейса: сменился, пока обход включён, — метка Bot API ставится заново сразу);
- `dns` — чтение записи у авторитетного сервера зоны мимо кэшей (`record.Authority`: `addrs(name)`, не прочиталась —
  `OSError`/`ValueError`). Не назван — `record.AuthDns` над `common/dnsauth.Names` (весь поход ≤ 10 с);
- `net` — шов сети (`_net.Net`): сокет зонда (`probe(addr)` → `Datagram` с `send`, `recv` без ожидания, `close`;
  отказ — `OSError` либо `HostRefused`, слово `EADDRNOTAVAIL` в `detail` — один повтор сразу), ожидание ответов
  (`wait(socks, timeout_s)` → готовые к чтению; тест отвечает сразу либо ждёт своё событие, а не часы), соединение
  гостевого канала (`dial(host, port, timeout_s)` → `Stream` с `readline(limit, timeout_s)` — `None` по сроку, `b""` —
  конец; `write(data, timeout_s)`; `close()`), проба аплинка (`uplink_dns(iface, resolver, timeout_s)` → ответил ли),
  разрешение имени (`resolve4(host, timeout_s)` → IPv4 или пусто). Не назван — `_net.Real` над `host` (имя разрешает
  `common/dnsauth`: своего запроса к DNS у модуля нет, кроме пробы аплинка — она проверяет путь, а не имя);
- `monotonic` — монотонные часы (живость резерва, сроки голосующего и проб, подсказка адреса, кэш факта записи, повторы
  подъёма линка, перерезолва и обхода); тестам — `FakeClock.monotonic`;
- `spread` — источник разброса сроков (`random.uniform(a, b)`): интервал пробы голосующего, кэш факта записи, повтор
  перерезолва, проба аплинка во время обхода, пауза переподключения гостевого канала — все ± 40 %; тесту — своё.
Из `base`: ядро (состояние `st_gw_reserve`: `section`, `progress`, `tgvia`, `quorum`, `votes`), часы (моменты в
состоянии и событиях; поле `ts` конверта гостевого канала), настройки `model.SETTINGS`, выпуск событий `events.EMITS`.

Модуль объявляет ядру такты `gw.reserve.tick` и `gw.reserve.quorum` и долгие задачи `gw.reserve.guest`,
`gw.reserve.probes` (`jobs.py`; тест исполняет такт `st.tick(…)`, задачу — `run(stop)` в своём потоке над своим
`net`). Своих тактов не будит: коммит записи состояния будит такт снимка `gw.mon.push`. Шагов старта, замечаний,
действий «после доставки» и отметок «один раз» нет. Исполнение порта `gw.channel.Part` (`serves.Part`) строится над
`Built.api` этой сборки (исполнитель чужой сборки — `AssemblyError`).
"""
from __future__ import annotations

import random
import time
from typing import Callable

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.reserve._ctx import Ctx
from awgbot.agent.gw.reserve._host import Host
from awgbot.agent.gw.reserve._net import Net, Real
from awgbot.agent.gw.reserve.api import Api
from awgbot.agent.gw.reserve.events import ONCE
from awgbot.agent.gw.reserve.jobs import declare
from awgbot.agent.gw.reserve.ops import Reserve, assemble
from awgbot.agent.gw.reserve.record import AuthDns, Authority
from awgbot.agent.gw.reserve.store import MODULE, Store
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.quorum.api import Spread
from awgbot.common import dnsauth

NAME = MODULE


def build(base: Base, *, host: Host, gwhost: gwhost_api.Api, channel: channel_api.Api, telegram: telegram_api.Api,
          dns: Authority | None = None, net: Net | None = None, monotonic: Callable[[], float] = time.monotonic,
          spread: Spread = random.uniform) -> Built[Api]:
    store = Store(base.kernel, strict=base.strict, clock=base.clock)
    names = dnsauth.Names()                       # имена и запись у авторитетного сервера — общим помощником
    ctx = Ctx(store=store, host=host, net=net if net is not None else Real(host, names, monotonic=monotonic),
              gwhost=gwhost, channel=channel, telegram=telegram, events=base.events, clock=base.clock, conf=base.conf,
              mono=monotonic, spread=spread)
    parts = assemble(ctx, dns if dns is not None else AuthDns(names))
    jobs, tasks = declare(ctx, parts)
    return Built[Api](NAME, Api, Reserve(ctx, parts), jobs=jobs, tasks=tasks, once=ONCE)


__all__ = ["NAME", "build"]
