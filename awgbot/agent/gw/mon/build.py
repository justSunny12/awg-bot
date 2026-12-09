"""build.py — сборка модуля gw.mon: монитор шлюза — верх области (только роль шлюза).

    mon = gwmon_build.build(base, host=gwmon_core.Core(host), gwhost=gw_host.api, channel=gw_channel.api,
                            sshaccess=gw_sshaccess.api, lan=gw_lan.api, own=gw_own.api, svc=gw_svc.api,
                            cfg=gw_cfg.api, keep=gw_keep.api, health=health.api,
                            updates=updates.api, eventq=eventq.api, telegram=telegram.api, identity=identity.api)
    egress.put(gwmon_serves.Egress(mon.api))         # порт `notify.mail.Egress`
    presence.put(gwmon_serves.Presence(mon.api))     # порт `notify.eventq.Presence`

Ответ — один `Built` (`gw.mon`, договор `api.Api`, исполнитель `ops.Mon`). Порты нижних модулей исполняет
`serves.py` — классы строятся только над `Api` этой сборки (над чужим объектом — `AssemblyError`). Своих портов у
модуля нет.

Аргументы (договор сборки сверх общего вида):
- `host` — сторона хоста (`_host.core.Core` над клиентом службы хоста: `host.awg_gen` — тег собранного модуля AWG;
  тестам — по протоколу `_host.Host`);
- договоры нижних: `gwhost` (`unit` — первый такт после старта, `probe`, `observed`, `heal`, `reassert("repair")`,
  `env`, `plumbing` — с ним
  штамп договора линка `contract` для снимка, `link`), `channel` (`traffic`, `server`, `snapshot_put`),
  `sshaccess` (`follow`, `forget_static`), `lan` (`observe`), `own` (`observe`, `tick`), `svc` (`observe`, `scan`),
  `cfg` (`prints`, `tick`), `keep` (`tick`), `health` (`hardware`, `awg_module`, `alert_streak`,
  `boot`), `updates` (`installed`), `eventq` (`waiting_count`), `telegram` (`adapter`, `adapter_up`), `identity` (`admin`);
  секретных чтений `gwhost` (`link_conf`) модуль не делает;
- `dial` — сеть наружу пробы выхода: TCP-соединение `(адрес, порт, срок в секундах)`, не вышло — `OSError`; срок —
  `model.EGRESS_PROBE_S`; к нескольким целям — разом (потоками), ответ — первая удачная; по умолчанию —
  `_dial`: только IPv4 (`common/net4.resolve4`, разрешение имени — в пределах того же срока), по попытке
  `socket.create_connection` на адрес через маршрут по умолчанию (канал шлюза, не туннель), соединение сразу закрывается;
- `monotonic` — монотонные часы: срок ожидания обвязки первым тактом, мс пробы, срок следующего зонда в простое
  (улики, `wire/live/evidence`), срок кэша
  статики железа — модуль AWG, ядра, SMART (`hw.STATIC_TTL_S`); тестам — `FakeClock.monotonic`;
- `hostname` — имя машины (железо, поле `host` отбоев выхода наружу и VPN-транзита);
- `spread` — сдвиг срока зонда выхода наружу в простое (`common.backoff.jitter`: срок ± 40 %); тестам — свой.

Время моментов (замер, железо, возраст замера для `state` и вердикта выхода наружу в снимке) — часы ядра `base.clock`.
Настройки — `model.SETTINGS` (`base.conf`); длина серий обвязки, VPN-транзита, ядер и температуры —
`health.alert_streak()`.

Модуль объявляет ядру:
- такт `gw.mon.tick` — `Every(app.gateway.monitor_minutes × 60)` (функцией над настройкой, `rethink` — она же), сдвиг
  `JITTER_SHARE` периода на момент сборки (не меньше 1 с), первый — сразу на старте (`at_start`), сетевой
  (`network=True`), действует над хостом (`acts="host"`). Шаги подряд, без общей транзакции базы (каждый сосед
  пишет своей короткой транзакцией, следующий видит его факты): `gw.host.probe()` → `gw.host.observed(probe)` →
  `gw.sshaccess.follow(probe)` → `gw.lan.observe(probe)` → `gw.svc.observe(probe)` → `gw.own.observe(probe)` →
  `health.hardware()` (статика — из кэша) → проба выхода наружу (улики по счётчикам линка
  из `observed` за вычетом `gw.channel.traffic()`; счётчики не прочитаны — улики не трогаются) → одной транзакцией в
  конце: запись `health` (только при изменении чем-то кроме момента), серии тревог и их события (обращений к
  службе хоста и сети внутри неё нет); замер целиком и железо — в память процесса после фиксации.
  После замера и при любом его исходе — при включённом адаптере бота его переспрос `adapter_up()` (слово бота о
  связи с мессенджером едет в снимке), затем `gw.host.heal(probe.stale)` (обхода не было — нет; политика аплинка
  перевыставлена — `evt_gateway_tg_route_healed`), затем `gw.own.tick(lan_mode)` (режим VPN-транзита по обходу),
  `gw.cfg.tick()`, `gw.keep.tick()`; отказ одного шага — строка журнала, следующие идут; сорвавшийся замер уходит планировщику после них;
- такт `gw.mon.push` — снимок серверу: `OnDemand`, `wake` — `jobs.PUSH_WAKE`: модули, чьи факты несёт снимок, не чаще механизма ядра
  `MIN_WAKE_GAP_S` (= `model.PUSH_GAP_S`); замер (такт и «обновить сейчас») будит его сам в конце, при любом исходе,
  «🚑 Восстановить» — тоже сам (`Timer.wake`), в том числе при отказе.
  Свежий снимок — `gw.channel.snapshot_put` (пустая дельта не уходит — решает канал);
- действия после доставки `gw.mon.streak_armed` / `gw.mon.streak_disarmed` (оба `Ack.eager`);
- реакции на ключи с `keep` (`monitor_minutes`, `link_alert_loud`, `temp_alert_c`) — `gw.keep.tick()`.
Шагов старта, долгих задач и замечаний нет.

Ключи состояния — `st_gw_mon` (`health`, `series:<серия>`). Память процесса — улики выхода наружу, кэш статики
железа, последний замер и железо, последние удачно прочитанные поля снимка, замок замера (такт и `refresh` — по
одному).
"""
from __future__ import annotations

import socket
import time
from typing import Callable

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.gw.cfg import api as cfg_api
from awgbot.agent.gw.channel import api as channel_api
from awgbot.agent.gw.host import api as gwhost_api
from awgbot.agent.gw.keep import api as keep_api
from awgbot.agent.gw.lan import api as lan_api
from awgbot.agent.gw.mon import events as mon_events
from awgbot.agent.gw.mon._host import Host
from awgbot.agent.gw.mon.api import Api
from awgbot.agent.gw.mon.ctx import Ctx, Near
from awgbot.agent.gw.mon.egress import Dial, Egress
from awgbot.agent.gw.mon.hw import Static
from awgbot.agent.gw.mon.jobs import jobs, keep_tick
from awgbot.agent.gw.mon.model import LINK_ALERT_LOUD, MONITOR_MINUTES, TEMP_ALERT_C
from awgbot.agent.gw.mon.ops import Mon
from awgbot.agent.gw.mon.store import MODULE, Store
from awgbot.agent.gw.own import api as own_api

from awgbot.agent.gw.sshaccess import api as sshaccess_api
from awgbot.agent.gw.svc import api as svc_api
from awgbot.agent.health import api as health_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.wiring import Base, Built
from awgbot.agent.notify.eventq import api as eventq_api
from awgbot.agent.updates import api as updates_api
from awgbot.common import net4
from awgbot.common.backoff import jitter

NAME = MODULE


def _dial(host: str, port: int, timeout: float) -> None:
    # Попытка на адрес — одна и со сроком пробы, как у прежнего `create_connection((host, port))`: повтор
    # по адресам (`net4.connect4`) дал бы пробе второй коннект после быстрого отказа и сдвинул её замер.
    last: OSError = OSError(f"у {host} нет IPv4-адреса")
    for sa in net4.resolve4(host, port, timeout):
        try:
            socket.create_connection(sa, timeout=timeout).close()
            return
        except OSError as e:
            last = e
    raise last


def build(base: Base, *, host: Host, gwhost: gwhost_api.Api, channel: channel_api.Api,
          sshaccess: sshaccess_api.Api, lan: lan_api.Api, own: own_api.Api, svc: svc_api.Api,
          cfg: cfg_api.Api, keep: keep_api.Api, health: health_api.Api,
          updates: updates_api.Api, eventq: eventq_api.Api, telegram: telegram_api.Api, identity: identity_api.Api,
          dial: Dial = _dial, monotonic: Callable[[], float] = time.monotonic,
          hostname: Callable[[], str] = socket.gethostname,
          spread: Callable[[float], float] = jitter) -> Built[Api]:
    store = Store(base.kernel, clock=base.clock, strict=base.strict)
    near = Near(gwhost=gwhost, channel=channel, sshaccess=sshaccess, lan=lan, own=own, svc=svc,
                cfg=cfg, keep=keep, health=health, updates=updates, eventq=eventq, telegram=telegram,
                identity=identity)
    ctx = Ctx(near=near, host=host, store=store, conf=base.conf, clock=base.clock, events=base.events,
              timer=base.timer, egress=Egress(conf=base.conf, dial=dial, monotonic=monotonic, spread=spread),
              static=Static(host=host, health=health, monotonic=monotonic), hostname=hostname)

    def react() -> None:
        keep_tick(ctx)

    return Built[Api](NAME, Api, Mon(ctx), jobs=jobs(ctx, monotonic=monotonic), acks=mon_events.acks(store),
                      setting_reacts={MONITOR_MINUTES.key: react, LINK_ALERT_LOUD.key: react,
                                      TEMP_ALERT_C.key: react})


__all__ = ["NAME", "build"]
