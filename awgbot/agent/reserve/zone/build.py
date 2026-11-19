"""build.py — сборка гостевой зоны (`zone`): `Zone` на хосте резерва и доля `routing.Spare` гостевого экземпляра.

    zone = reserve.zone.build.build(host, settings, resolver, telegram, configs, peers_st,
                                    state=…, events=…, listening=…, released=…)
    spare = reserve.zone.build.guest_spare(hosted, probe_via, settings)

Аргументы `build` — по договору: `host` — `zone.api.ZoneHost` (у сервера — `zone._host.core.Core(клиент службы
хоста)`); `settings` — `kernel.conf.Conf` (читаются `reserve.model.ZONE_CIDR`, `ZONE_RF_CIDR`, `ZONE_TG_CIDR`,
`ZONE_POOL`, `RSV_CIDRS`, порт гостевого канала `slots.model.CHANNEL_PORT`, таблица РФ-доступа `routing.model.TABLE`
— на каждый вызов); `resolver` — `admin()` (действиям подпакета не нужен, держится для договора); `telegram` —
`networks()` (`core` и `learned` — пул вебхука гостя и файл `tg_pool.json`, `out` — раздел `ZoneTg`), `pool()`;
`configs` — `own_host()`, `keepalive()`; `peers_st() -> St | None` — последнее `st` второй стороны (её `ports`).
Ответ исполняет `zone.api.Zone`.

Сверх договора (ключевые):
- `state` — `kernel.state.State` таблицы `st_reserve` (обязателен: ключ `rsv_guest_links` — стороны и исходы действий);
- `events` — выпуск событий ядра (обязателен: срыв фоновой установки пакетов — `evt_reservePair_zone_tools_failed`
  с `reason` — код исполнителя (`pkg_install`, `timeout`) или отказа службы хоста (`apt`, `failed`…) и `os`);
- `listening() -> Iterable[int]` — порты, которые уже слушает хост (интерфейсы AWG сервера и линки слотов):
  обязателен, новая сторона берёт порт мимо них, мимо портов других сторон и `st.ports` второй стороны;
- `released() -> bytes | None` — снимок, принятый словом `released` (обязателен): содержимое `ZoneGuestPut(rep.bin)`;
  `None` или пусто — исход `effect:zone_failed{op: guest_put, end: refused, why: no_replica}` без вызова хоста;
- `memory() -> int | None` — доступная память хоста, байт (`health.memory`); не задан или `None` — `lack` памятью не
  отказывает; сравнивается `memory // 2**20` с `core.zone.model.guest_need_mb(db_bytes)`;
- `fw_sync()` — пересобрать таблицу файервола: зовётся `shell_ensure`, поднявшим оболочку заново; не задан — не
  зовётся (после `links_put` таблицу пересобирает вызывающий, как в договоре);
- `keypair() -> (закрытый, открытый)` (по умолчанию `kernel.wgkeys.keypair`) и `rand(n) -> int` в `[0, n)` (по
  умолчанию `secrets.randbelow`) — ключи, порт и параметры протокола новой стороны.

Что нужно знать сверх договора:
- `links_put`: сторона — интерфейс `awglink` (слот 1) / `awglinkN`, конфиг вида `link` одной `[Interface]`
  (`Address` — первый адрес /30 с `/30`, `ListenPort`, `PrivateKey`, `Jc`…`H4`) и одним `[Peer]` (`PublicKey`,
  `PresharedKey` шлюза, `AllowedIPs = 0.0.0.0/0`, `PersistentKeepalive` — `configs.keepalive()`); `link_put` — на
  каждую сторону перечня, в его порядке; сторона без слота в перечне — `link_del` (отказ — строка журнала); ответ — в
  порядке перечня; пустой перечень без сторон — `()` без `shell`; порт за `PORT_TRIES` попыток не нашёлся —
  `links.NoFreePort` (запись не меняется); отказ `link_put` — `HostRefused` как есть;
- `sides()` — по возрастанию слота; `link_ports()` — порты сторон по возрастанию слота; запись не по форме —
  `FactsUnknown`;
- `link_rx(slot)` без стороны в записи — `None` без вызова хоста;
- `execute(op, key)`: исход каждого действия, кроме `ZoneLinksDrop`, запоминается в записи до ответа (последние 32
  ключа); повтор того же ключа отдаёт его без вызова хоста; `ZoneLinksDrop` снимает стороны и ключ целиком, его повтор
  сторон не находит и хост не зовёт; `ZoneGuestStart` — `fit(db_bytes)` (`guest_sizes`, `store_mount`, `guest_mem`),
  затем `guest_start`; `ZoneGuestPut(tg_pool.json)` — `{"pool": [...]}` из `telegram.networks()` без пересечений,
  `tg_take` — `b"1"`; `ZoneTools` — только пакеты, которых нет по `plan`, нечего ставить — `zone_ok` без вызова;
  тело `zone_failed`: отказ скрипта — `end` его (`refused`/`timeout`), `why` — код; отказ службы хоста — `end=host`,
  `code`, `why`, `detail`;
- `tools_install` — фоновый поток (вторая установка, пока идёт первая, не начинается); удачная — без события;
- `shell_ensure`: сторон нет — `False` без вызовов; `live()` не прочитана — `False`, ничего не поднимается;
  пространство есть — `True`; нет — `shell`, затем `fw_sync`;
- `fw_zone`: фаза `taking`/`serving` — порты клонов, veth `awggv-h`, второй адрес и сеть `zone_cidr` состояния
  (нет — настройки), блоки `netmap`, `awggr-h` со вторым адресом `zone_rf_cidr`; `serving` — ещё порт вебхука и пул
  Telegram; `relay` — порты клонов и «адрес:порт» пересылки (при портах клонов); `fw_tg` — `awggx-h` с сетью
  `zone_tg_cidr`, когда `tg` и `out` не пуст.

`guest_spare(hosted, probe_via, settings, *, monotonic, rnd)` — доля `routing.Spare` гостевого экземпляра:
`hosted() -> HostedState | None` (последнее состояние от бота резерва); `probe_via(link, mark, standby)` —
`routing.probe_via`; `settings` — `Conf` гостя (`routing.model.PROBE_SECONDS` × `PROBE_IDLE` — срок замера несущего
трафик, `STANDBY_PROBE` минут — вне его; 0 — замер каждый вызов); `monotonic` (по умолчанию `time.monotonic`) и
`rnd() -> [0, 1)` (по умолчанию `random.random`) — срок и сдвиг ± `SPARE_JITTER`. Несущий трафик меряется без метки
(путь пользователей), вне его — меткой `1 << RF_SPARE_ID`, коротким замером.
"""
from __future__ import annotations

import random
import secrets
import time
from typing import Callable

from awgbot.agent.kernel import wgkeys
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.zone import api
from awgbot.agent.reserve.zone.links import Keypair, RandBelow
from awgbot.agent.reserve.zone.needs import (Configs, FwSync, Listening, Memory, PeerSt, Released, Resolver,
                                             Telegram)
from awgbot.agent.reserve.zone.record import Store
from awgbot.agent.reserve.zone.spare import GuestSpareBody, Hosted, ProbeVia
from awgbot.agent.reserve.zone.zone import ZoneBody


def build(host: api.ZoneHost, settings: Conf, resolver: Resolver, telegram: Telegram, configs: Configs,
          peers_st: PeerSt, *, state: State, events: Emitter, listening: Listening, released: Released,
          memory: Memory | None = None, fw_sync: FwSync | None = None, keypair: Keypair = wgkeys.keypair,
          rand: RandBelow = secrets.randbelow) -> api.Zone:
    return ZoneBody(host, settings, resolver, telegram, configs, peers_st, store=Store(state), events=events,
                    listening=listening, released=released, memory=memory, fw_sync=fw_sync, keypair=keypair,
                    rand=rand)


def guest_spare(hosted: Hosted, probe_via: ProbeVia, settings: Conf, *,
                monotonic: Callable[[], float] = time.monotonic,
                rnd: Callable[[], float] = random.random) -> api.GuestSpare:
    return GuestSpareBody(hosted, probe_via, settings, monotonic=monotonic, rnd=rnd)


__all__ = ["build", "guest_spare"]
